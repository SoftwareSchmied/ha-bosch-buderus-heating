"""Answers from outside for the chaos tests: JSON shapes, raw bodies and a
local HTTP server that answers with whatever a test sets.

Everything here is synthetic. The marker texts stand for a token, a password
or a name inside an answer: no error text and no log line may repeat them.
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any

from aiohttp import web
from hypothesis import strategies as st

from tests.helpers.chaos_logs import bounded_log_capture

# A text an answer may carry that must never reach an error text or the log.
# Long and opaque like a real token, code or key: a short word-like text in
# a refusal's description is kept as its readable reason.
SECRET = "synthetic-secret-token-7f3a9c2e4b6d"

# The loggers of the integration (its PointT, Bacon and local parts included).
LOGGER = "custom_components.bosch_buderus_heating"


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextmanager
def captured_logs() -> Iterator[list[logging.LogRecord]]:
    """Every log record of the integration while the block runs, debug
    included (one example at a time; caplog would collect across examples).
    pytest's own capture stays bounded meanwhile: it shows the last records
    of the last failing example only (``bounded_log_capture``)."""
    handler = _Records()
    logger = logging.getLogger(LOGGER)
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        with bounded_log_capture(replace=True):
            yield handler.records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


def tracebacks(records: list[logging.LogRecord]) -> list[str]:
    """Records with a traceback or of level ERROR and above."""
    return [
        record.getMessage()
        for record in records
        if record.exc_info is not None or record.levelno >= logging.ERROR
    ]


# Keys of the real answers, so that random objects often hit a known field.
KEYS = st.sampled_from(
    [
        "id",
        "type",
        "value",
        "values",
        "unitOfMeasure",
        "writeable",
        "references",
        "allowedValues",
        "minValue",
        "maxValue",
        "stepSize",
        "state",
        "used",
        "available",
        "gatewayId",
        "resourcePaths",
        "resourcePath",
        "serverStatus",
        "gatewayResponse",
        "status",
        "payload",
        "deviceId",
        "deviceType",
        "recording",
        "timestamp",
        "online",
        "error",
        "data",
        "items",
        "access_token",
        "refresh_token",
        "expires_in",
    ]
) | st.text(max_size=8)

# Numbers at and beyond the edges: the end of the float range, integers too
# large for a float, NaN and infinite numbers.
EDGE_NUMBERS = st.sampled_from(
    [
        0,
        -1,
        2**63,
        -(2**63) - 1,
        10**308,
        10**309,
        -(10**400),
        1e308,
        -1e308,
        5e-324,
        float("nan"),
        float("inf"),
        float("-inf"),
    ]
)

SCALARS = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**70), max_value=2**70)
    | st.floats(allow_nan=False, allow_infinity=False)
    | EDGE_NUMBERS
    | st.text(max_size=12)
    | st.sampled_from(["", "-1", "NaN", "on", "off", "true", "°C", "kWh", SECRET])
)

# Any JSON value Python can write (NaN and infinite numbers included).
JSON = st.recursive(
    SCALARS,
    lambda children: (
        st.lists(children, max_size=5) | st.dictionaries(KEYS, children, max_size=6)
    ),
    max_leaves=30,
)


def _nodes(document: Any) -> list[tuple[Any, Any, Any]]:
    """Every (parent, key, value) of a document; the root has no parent."""
    found: list[tuple[Any, Any, Any]] = []
    pending: list[tuple[Any, Any, Any]] = [(None, None, document)]
    while pending:
        parent, key, value = pending.pop()
        found.append((parent, key, value))
        if isinstance(value, dict):
            pending.extend((value, k, v) for k, v in value.items())
        elif isinstance(value, list):
            pending.extend((value, i, v) for i, v in enumerate(value))
    return found


@st.composite
def mutated(draw: st.DrawFn, base: Any, steps: int = 4) -> Any:
    """A real answer with a few parts replaced, removed, wrapped or repeated."""
    document = copy.deepcopy(base)
    for _ in range(draw(st.integers(1, steps))):
        nodes = _nodes(document)
        parent, key, value = nodes[draw(st.integers(0, len(nodes) - 1))]
        action = draw(st.sampled_from(("replace", "remove", "wrap", "repeat")))
        if parent is None:
            document = [document] if action == "wrap" else draw(JSON)
        elif action == "replace":
            parent[key] = draw(JSON)
        elif action == "remove":
            del parent[key]
        elif action == "wrap":
            parent[key] = [value]
        elif isinstance(parent, list):
            parent.append(copy.deepcopy(value))
        else:
            parent[draw(KEYS)] = copy.deepcopy(value)
    return document


def to_wire(resource: Any) -> dict[str, Any]:
    """A parsed resource as the cloud sends it (the fields the parser reads)."""
    meta = resource.metadata
    wire: dict[str, Any] = {"id": resource.path}
    if meta.resource_type is not None:
        wire["type"] = meta.resource_type
    if resource.has_value:
        wire["value"] = resource.value
    if resource.has_values:
        wire["values"] = list(resource.values)
    if meta.unit is not None:
        wire["unitOfMeasure"] = meta.unit
    if not meta.allowed_values_missing:
        wire["allowedValues"] = list(meta.allowed_values)
    for key, number in (("minValue", meta.minimum), ("maxValue", meta.maximum)):
        if number is not None:
            wire[key] = number
    if meta.step_size is not None:
        wire["stepSize"] = meta.step_size
    wire["writeable"] = int(meta.writable)
    for key, flag in (("used", meta.used), ("available", meta.available)):
        if flag is not None:
            wire[key] = flag
    states = [{"invalid": number} for number in meta.numeric_error_values]
    states += [{"off": number} for number in meta.off_values]
    if states:
        wire["state"] = states
    if resource.references:
        wire["references"] = [
            {"id": item.path, **({"name": item.name} if item.name else {})}
            for item in resource.references
        ]
    if resource.info_text is not None:
        wire["infoText"] = resource.info_text
    wire.update(copy.deepcopy(resource.program_fields))
    return wire


def json_text(value: Any) -> bytes:
    """A document as JSON text; NaN and infinite numbers as Python writes them."""
    return json.dumps(value).encode()


def nested(depth: int, *, closed: bool = True) -> bytes:
    """Arrays nested ``depth`` deep; open ones end before they close."""
    return b"[" * depth + (b"]" * depth if closed else b"")


# Bodies that are no usable answer or push a parser to its limits.
EDGE_BODIES = st.sampled_from(
    [
        b"",
        b" ",
        b"null",
        b"{",
        b'{"value": ',
        b"\xef\xbb\xbf{}",
        b"\xff\xfe\x00{",
        b"<html><body>" + SECRET.encode() + b"</body></html>",
        b'{"value": NaN}',
        b'{"value": 1e400}',
        b'{"value": ' + b"9" * 5000 + b"}",
        b'{"value": 1' + b"0" * 400 + b"}",
        nested(1500),
        nested(200_000),
        nested(200_000, closed=False),
    ]
)


@st.composite
def truncated(draw: st.DrawFn, documents: st.SearchStrategy[Any]) -> bytes:
    """The start of a JSON text: an answer cut off on its way."""
    text = json_text(draw(documents))
    return text[: draw(st.integers(0, max(0, len(text) - 1)))]


def bodies(documents: st.SearchStrategy[Any] = JSON) -> st.SearchStrategy[bytes]:
    """Raw answer bodies: JSON texts, cut-off ones, edge cases, random bytes."""
    return (
        documents.map(json_text)
        | truncated(documents)
        | EDGE_BODIES
        | st.binary(max_size=200)
    )


_STATUS_CODES = (
    "200 201 204 301 302 307 400 401 403 404 405 406 408 409 418 423 428 429"
)
STATUSES = st.sampled_from(
    [int(code) for code in (_STATUS_CODES + " 499 500 502 503 504").split()]
) | st.integers(200, 599)

HEADERS = st.fixed_dictionaries(
    {},
    optional={
        "Retry-After": st.sampled_from(
            ["0", "1", "2.5", "-5", "1e400", "nan", "later", SECRET, "Wed, 21 Oct 2015"]
        ),
        "Content-Type": st.sampled_from(
            [
                "application/json",
                "application/json; charset=utf-8",
                "application/json; charset=latin-1",
                "text/html",
                "text/plain",
                "application/octet-stream",
            ]
        ),
        "Location": st.just("http://127.0.0.1:9/elsewhere"),
    },
)


@dataclass(frozen=True, slots=True)
class Answer:
    """One HTTP answer of the local server."""

    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


def answers(
    documents: st.SearchStrategy[Any] = JSON,
) -> st.SearchStrategy[Answer]:
    """Answers with any status, some headers and any body."""
    return st.builds(Answer, STATUSES, HEADERS, bodies(documents))


class _Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def read(self, size: int = -1) -> bytes:
        size = len(self._body) if size < 0 else size
        chunk, self._body = self._body[:size], self._body[size:]
        return chunk


class _Reply:
    def __init__(self, answer: Answer) -> None:
        self.status = answer.status
        self.headers = answer.headers
        self.content = _Content(answer.body)

    async def __aenter__(self) -> _Reply:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None


class AnswerSession:
    """An HTTP session without a network for the PointT transport: every
    request gets what §answer§ returns for (method, path, JSON body)."""

    _middlewares: tuple[object, ...] = ()

    def __init__(self, answer: Callable[[str, str, Any], Answer]) -> None:
        self.answer = answer
        self.requests: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> _Reply:
        path = url.split("://", 1)[-1].partition("/")[2]
        self.requests.append((method, path))
        return _Reply(self.answer(method, path, kwargs.get("json")))


@dataclass(slots=True)
class AnswerServer:
    """What the local server answers next, and every request it got."""

    url: str = ""
    answer: Answer | Callable[[str, str], Answer] = field(default_factory=Answer)
    requests: list[tuple[str, str]] = field(default_factory=list)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        await request.read()
        self.requests.append((request.method, request.path))
        answer = self.answer
        if callable(answer):
            answer = answer(request.method, request.path)
        return web.Response(
            status=answer.status, headers=answer.headers, body=answer.body
        )


@asynccontextmanager
async def answer_server() -> AsyncIterator[AnswerServer]:
    """A local HTTP server for every path and method."""
    server = AnswerServer()
    app = web.Application(client_max_size=4 * 1024 * 1024)
    app.router.add_route("*", "/{tail:.*}", server.handle)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    assert site._server is not None
    port = site._server.sockets[0].getsockname()[1]
    server.url = f"http://127.0.0.1:{port}"
    try:
        yield server
    finally:
        await runner.cleanup()
