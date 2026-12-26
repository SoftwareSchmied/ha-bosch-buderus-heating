"""A simulated Open Web API: a real HTTP server on 127.0.0.1 (plan 8.1).

SimulatedOpenWebApi is built like SimulatedIcomGateway: an aiohttp server on
port 0 that the network lock of tests/conftest.py lets through. One engine
serves three profiles from the pinned contracts (tests/helpers/
open_web_api_spec.py): "k40-web", "k30-web" (Open Web API, x-api-key) and
"k40-local" (the local interface: no gateway prefix, bearer token, no
quota).

Calibrated to the measurement of 2026-12-25 (synthetic values in
tests/fixtures/contracts/open-web-api/capture-2026-12-25.json):

- GET /gateways carries no RateLimit header and costs nothing;
- every gateway request that reaches the gateway costs one token of
  "default", also a 404, and the 404 carries RateLimit and RateLimit-Policy;
- "default" is a GCRA bucket per gateway: it starts full and refills
  steadily by one token every window/quota seconds (86.4 s); "w" in
  RateLimit is the number of seconds until the next token (rounded up);
- a bulk query with n paths costs n tokens of "burst" (10 per second);
- /system/basicInfo inside a bulk query is an entry with statusCode 403;
  folders (refEnum) are allowed in a bulk query; the entries come in
  another order than the request;
- recordings: y is the sum of c single values; only completed hourly slots
  and months; P1D also lists the running day; "all" for one day gives the
  groups PT1H and P1D; without dates P1D covers the whole history;
  endTime is the start of the last slot (local time of the plant);
- answers have no "detail" in problem+json; allowedValues are per plant.

Everything else is switchable per test (see the attributes of
SimulatedOpenWebApi and SimGateway): key states, routes, the daily-reset
robustness profile, foreign consumption, header variants, 429 with and
without headers, 403/404/422 (temporary or permanent), bulk answers that
are mixed, missing, duplicated or carry statusCode, a delayed take-over and
a lost answer after a PUT, hanging, aborted connections, 5xx/504, 3xx and
broken bodies. The open question Q12 (writing) is an assumption variant:
WRITE_SPEC (as the specification says) or WRITE_ALT (see WriteAssumption).

Every request is kept in "journal". In the mode "spec" (default) each 2xx
answer is checked against the schema of the specification (extra fields
allowed); problems are collected in "schema_problems" and fail the test
through the fixture. The mode "real" (for the measured shapes) checks no
schema. Time comes from an injected SteadyClock; nothing waits for real.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import json
import math
import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from typing import Any, SupportsIndex
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

from aiohttp import web

from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_spec import CONTRACTS, Contract, load_contract

CAPTURE = CONTRACTS / "capture-2026-12-25.json"
DEFAULT_KEY = "owa-test-key-7f3a9c"
QUERY = "/gateway/query"
BASIC_INFO = "/system/basicInfo"
GATEWAYS = "/gateways"
PAGE_SIZE = 10
MAX_BULK = 10
MAX_BODY = 1024
# Header names of a gateway answer (measured, lower case, one line each);
# aiohttp adds content-length, date and connection itself.
_COMMON_HEADERS = {
    "vary": "Origin",
    "x-xss-protection": "0",
    "cache-control": "no-cache, no-store, max-age=0, must-revalidate",
    "pragma": "no-cache",
    "expires": "0",
    "x-frame-options": "DENY",
    "strict-transport-security": "max-age=31536000 ; includeSubDomains",
    "x-content-type-options": "nosniff",
    "content-security-policy": "default-src 'none'",
}
KEY_STATES = ("valid", "expired", "revoked", "read_only", "other_account")
HEADER_MODES = ("full", "missing", "broken", "unordered", "split", "upper", "unknown")
BULK_ORDERS = ("shuffled", "request", "reversed")


def capture() -> dict[str, Any]:
    return json.loads(CAPTURE.read_text(encoding="utf-8"))


def _seconds(value: float) -> Fraction:
    return Fraction(round(value * 1_000_000), 1_000_000)


def _ceil(value: Fraction) -> int:
    return max(0, math.ceil(value))


class Bucket:
    """GCRA mirror of one server rule: starts full, refills steadily."""

    def __init__(self, name: str, quota: int, window: int, now: float) -> None:
        self.name = name
        self.quota = quota
        self.window = window
        self.interval = Fraction(window, quota)
        self.tat = _seconds(now)

    def state(self, now: float) -> tuple[int, int]:
        """(available tokens, seconds until the next token)."""
        t = _seconds(now)
        used = max(Fraction(0), self.tat - t)
        whole = math.ceil(used / self.interval)
        available = self.quota - whole
        if whole == 0:
            return self.quota, 0
        wait = used - (whole - 1) * self.interval
        return available, _ceil(wait)

    def can_take(self, now: float, count: int = 1) -> bool:
        t = _seconds(now)
        tat = max(self.tat, t) + self.interval * count
        return tat - t <= self.window

    def take(self, now: float, count: int = 1) -> None:
        t = _seconds(now)
        self.tat = max(self.tat, t) + self.interval * count

    def retry_after(self, now: float, count: int = 1) -> int:
        """Seconds until count tokens are there."""
        t = _seconds(now)
        tat = max(self.tat, t) + self.interval * count
        return max(1, _ceil(tat - t - self.window))

    def consume_foreign(self, now: float, count: int) -> None:
        self.take(now, count)


class DailyBucket(Bucket):
    """Robustness profile: a counter that resets at midnight UTC."""

    def __init__(
        self, name: str, quota: int, window: int, now: float, clock: SteadyClock
    ) -> None:
        super().__init__(name, quota, window, now)
        self.clock = clock
        self.used = 0
        self.day = clock.now().date()

    def _roll(self) -> None:
        today = self.clock.now().date()
        if today != self.day:
            self.day, self.used = today, 0

    def _to_midnight(self) -> int:
        now = self.clock.now()
        midnight = datetime.combine(
            now.date() + timedelta(days=1), datetime.min.time(), UTC
        )
        return _ceil(_seconds((midnight - now).total_seconds()))

    def state(self, now: float) -> tuple[int, int]:
        self._roll()
        return self.quota - self.used, self._to_midnight()

    def can_take(self, now: float, count: int = 1) -> bool:
        self._roll()
        return self.used + count <= self.quota

    def take(self, now: float, count: int = 1) -> None:
        self._roll()
        self.used += count

    def retry_after(self, now: float, count: int = 1) -> int:
        return max(1, self._to_midnight())


@dataclass(frozen=True, slots=True)
class WriteAssumption:
    """Open question Q12 (Phase 0b): how the server treats a PUT."""

    name: str
    counts_default: bool = True
    headers_on_204: bool = True
    write_rule_in_headers: bool = True
    read_only_status: int = 403
    apply_delay: float = 0.0
    write_429_blocks_reads: bool = False


# As the specification describes it: 204 with RateLimit (including the
# write rule of the path), one token of "default", a write bucket per path.
WRITE_SPEC = WriteAssumption("spec")
# The other reading: 204 without headers, a PUT costs no "default" token,
# the new value shows up 3 s later.
WRITE_ALT = WriteAssumption(
    "alt",
    counts_default=False,
    headers_on_204=False,
    write_rule_in_headers=False,
    apply_delay=3.0,
)


@dataclass(slots=True)
class JournalEntry:
    method: str
    path: str
    query: tuple[tuple[str, str], ...]
    raw_query: str
    headers: dict[str, str]
    body: bytes
    monotonic: float
    wall: float
    gateway_id: str | None = None
    template: str | None = None
    offered: bool = False
    counted: bool = False
    status: int | None = None
    paths: tuple[str, ...] = ()
    # The path below the gateway (web) or the server (local).
    resource: str | None = None
    # The connection was cut instead of answered (the client sees no status).
    aborted: bool = False


def _raw_status(status: int) -> int:
    """status_next is a raw transport answer before any routing: no count,
    no RateLimit header. That fits only 3xx, 5xx and 429; a path error (404,
    403, ...) counts and carries RateLimit on the server, use
    SimGateway.fail() for it."""
    if not (300 <= status < 400 or 500 <= status < 600 or status == 429):
        raise ValueError(
            f"status_next takes 3xx, 5xx or 429, not {status}; "
            "use gateway.fail(path, status) for a path error"
        )
    return status


class _RawStatuses(list[int]):
    """The list of status_next; refuses statuses the calibration forbids."""

    def __init__(self, items: Iterable[int] = ()) -> None:
        super().__init__(_raw_status(item) for item in items)

    def append(self, item: int) -> None:
        super().append(_raw_status(item))

    def extend(self, items: Iterable[int]) -> None:
        super().extend(_raw_status(item) for item in items)

    def insert(self, index: SupportsIndex, item: int) -> None:
        super().insert(index, _raw_status(item))


@dataclass
class SimGateway:
    """One gateway of the simulated account."""

    gateway_id: str
    gateway_type: str = "k40"
    documents: dict[str, dict[str, Any]] = field(default_factory=dict)
    missing: set[str] = field(default_factory=set)
    recordings: dict[str, dict[str, str]] = field(default_factory=dict)
    recording_folders: dict[str, list[str]] = field(default_factory=dict)
    history_start: date = date(2026, 7, 27)
    time_zone: str = "Europe/Berlin"
    online: bool = True
    # Per path: the status of the next answers (count, status); count None
    # means every answer (a permanent state).
    path_status: dict[str, list[tuple[int | None, int]]] = field(default_factory=dict)
    # Per path inside a bulk query: a statusCode entry, an omitted entry or
    # a duplicated entry.
    entry_status: dict[str, int] = field(default_factory=dict)
    bulk_missing: set[str] = field(default_factory=set)
    bulk_duplicate: set[str] = field(default_factory=set)
    # (recording path, slot start in UTC ISO form) -> c of that hourly slot.
    recording_gaps: dict[tuple[str, str], int] = field(default_factory=dict)
    buckets: dict[str, Bucket] = field(default_factory=dict)
    write_buckets: dict[str, Bucket] = field(default_factory=dict)
    pending: list[tuple[float, str, Any]] = field(default_factory=list)

    def value(self, path: str, value: Any) -> None:
        self.documents[path] = {**copy.deepcopy(self.documents[path]), "value": value}

    def drop(self, *paths: str) -> None:
        for path in paths:
            self.documents.pop(path, None)
            self.missing.add(path)

    def add(self, document: Mapping[str, Any]) -> None:
        self.documents[document["id"]] = copy.deepcopy(dict(document))
        self.missing.discard(document["id"])

    def fail(self, path: str, status: int, times: int | None = 1) -> None:
        """The next "times" answers for path (None: all) get this status."""
        self.path_status.setdefault(path, []).append((times, status))


def default_gateway(
    gateway_id: str | None = None, gateway_type: str = "k40"
) -> SimGateway:
    """A synthetic K40 heat pump in the measured shapes (capture fixture)."""
    data = capture()
    gateway_id = gateway_id or data["gateway"]["gatewayId"]
    documents = {item["id"]: copy.deepcopy(item) for item in data["resources"]}
    documents[BASIC_INFO]["gatewayId"] = gateway_id
    return SimGateway(
        gateway_id,
        gateway_type,
        documents,
        set(data["missing"]),
        copy.deepcopy(data["recordings"]),
        copy.deepcopy(data["recording_folders"]),
        date.fromisoformat(data["history_start"]),
        data["time_zone"],
    )


def _problem(status: int, title: str, request_id: str) -> dict[str, Any]:
    return {
        "type": "about:blank",
        "title": title,
        "status": status,
        "requestId": request_id,
    }


_TITLES = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


class SimulatedOpenWebApi:
    """The Open Web API (or the local interface) of one simulated account."""

    def __init__(
        self,
        *,
        profile: str = "k40-web",
        clock: SteadyClock | None = None,
        gateways: Iterable[SimGateway] | None = None,
        keys: Mapping[str, str] | None = None,
        mode: str = "spec",
        write: WriteAssumption = WRITE_SPEC,
        quota: str = "steady",
    ) -> None:
        if mode not in ("spec", "real"):
            raise ValueError(mode)
        if quota not in ("steady", "daily"):
            raise ValueError(quota)
        self.profile = profile
        self.contract: Contract = load_contract(profile)
        self.local = profile == "k40-local"
        self.clock = clock or SteadyClock()
        self.mode = mode
        self.write = write
        self.quota_profile = quota
        kind = "k30" if profile == "k30-web" else "k40"
        self.gateways: dict[str, SimGateway] = {}
        for gateway in (
            gateways if gateways is not None else [default_gateway(gateway_type=kind)]
        ):
            self.add_gateway(gateway)
        self.keys: dict[str, str] = (
            dict(keys) if keys is not None else {DEFAULT_KEY: "valid"}
        )
        # Which gateways a key sees (default: all gateways of the account).
        self.key_gateways: dict[str, set[str]] = {}
        self.journal: list[JournalEntry] = []
        self.schema_problems: list[str] = []
        # Behaviours of the next answers; empty means normal answers.
        self.header_mode = "full"
        self.bulk_order = "shuffled"
        self._status_next = _RawStatuses()
        self.platform_status_next: list[int] = []
        self.hang = False
        self.hang_next = 0
        self.abort_next = 0
        self.broken_body_next = 0
        self.lose_put_answer_next = 0
        self.latency = 0.0
        self.unknown_gateway_status = 403
        self.unsupported_gateway_status = 422
        self.redirect_to = "http://other-host.invalid/elsewhere"
        self.concurrent = 0
        self.max_concurrent = 0
        # Exchanges of clients with a counted session (counted_session), from
        # sending to the end of the answer, and the requests held on purpose
        # (hang, hang_next): LoopBridge waits while busy().
        self.in_flight = 0
        self.held = 0
        # The open_web_api fixture checks the positive list after the test.
        self.check_paths = True
        self._ids = itertools.count(1)
        self._random = random.Random(20261225)
        self._runner: web.AppRunner | None = None
        self._released = asyncio.Event()
        self.port = 0

    # ------------------------------------------------------------ set-up
    def add_gateway(self, gateway: SimGateway) -> SimGateway:
        now = self.clock.monotonic()
        for name, (quota_count, window) in self.contract.rate_limits.items():
            if self.quota_profile == "daily" and name == "default":
                gateway.buckets[name] = DailyBucket(
                    name, quota_count, window, now, self.clock
                )
            else:
                gateway.buckets[name] = Bucket(name, quota_count, window, now)
        self.gateways[gateway.gateway_id] = gateway
        return gateway

    @property
    def gateway(self) -> SimGateway:
        """The first gateway (most tests have one)."""
        return next(iter(self.gateways.values()))

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def gateway_url(self, gateway_id: str | None = None) -> str:
        if self.local:
            return self.base_url
        return f"{self.base_url}{GATEWAYS}/{gateway_id or self.gateway.gateway_id}"

    def set_key(self, key: str, state: str) -> None:
        if state not in KEY_STATES:
            raise ValueError(state)
        self.keys[key] = state

    def consume_foreign(self, count: int, gateway_id: str | None = None) -> None:
        """Requests of another program with its own key at the same gateway."""
        gateway = self.gateways[gateway_id or self.gateway.gateway_id]
        gateway.buckets["default"].consume_foreign(self.clock.monotonic(), count)

    def default_state(self, gateway_id: str | None = None) -> tuple[int, int]:
        gateway = self.gateways[gateway_id or self.gateway.gateway_id]
        return gateway.buckets["default"].state(self.clock.monotonic())

    def release(self) -> None:
        """End every hanging request."""
        self._released.set()

    # ------------------------------------------------------------ journal
    def requests(self, gateway_id: str | None = None) -> list[JournalEntry]:
        return [
            e for e in self.journal if gateway_id is None or e.gateway_id == gateway_id
        ]

    def counted(self, gateway_id: str | None = None) -> int:
        return sum(e.counted for e in self.requests(gateway_id))

    def count(self, path: str) -> int:
        return sum(path == e.resource or path in e.paths for e in self.journal)

    def assert_secret_only_in_header(self, secret: str) -> None:
        """The key is never in a URL, a query or a body (INV, NFR-SI-01)."""
        found = [
            e.method + " " + e.path
            for e in self.journal
            if secret in e.path or secret in e.raw_query or secret.encode() in e.body
        ]
        assert not found, f"secret outside the header in {len(found)} request(s)"

    def assert_only_offered_paths(self) -> None:
        """Only paths of the positive list reached the server (INV-22)."""
        found = sorted({e.method + " " + e.path for e in self.journal if not e.offered})
        assert not found, f"paths outside the positive list: {found}"

    # ------------------------------------------------------------ server
    async def start(self) -> int:
        app = web.Application(client_max_size=MAX_BODY * 4)
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._released.clear()
        self._runner = web.AppRunner(app, handler_cancellation=True)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0, shutdown_timeout=0.05)
        await site.start()
        sockets = site._server.sockets  # type: ignore[union-attr]
        self.port = sockets[0].getsockname()[1]
        return self.port

    async def stop(self) -> None:
        self._released.set()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    async def __aenter__(self) -> SimulatedOpenWebApi:
        await self.start()
        return self

    # ------------------------------------------------------------ in flight
    def counted_session(self, session: Any) -> Any:
        """The session of a client of this simulator: every exchange with it
        counts in in_flight from sending to the end of the answer."""
        return _CountedSession(session, self)

    def busy(self) -> bool:
        """A request is in flight that the simulator does not hold on purpose
        (a check for LoopBridge)."""
        return self.in_flight > self.held

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()

    # ------------------------------------------------------------ answers
    def _request_id(self) -> str:
        return f"{next(self._ids):032x}"

    def _json(
        self,
        status: int,
        body: Any,
        headers: Mapping[str, str] | None = None,
        *,
        problem: bool = False,
    ) -> web.Response:
        all_headers = {
            "x-request-id": self._request_id(),
            **_COMMON_HEADERS,
            **(headers or {}),
        }
        return web.Response(
            status=status,
            text=json.dumps(body),
            content_type="application/problem+json" if problem else "application/json",
            headers=all_headers,
        )

    def _error(
        self, status: int, headers: Mapping[str, str] | None = None
    ) -> web.Response:
        return self._json(
            status,
            _problem(status, _TITLES.get(status, "Error"), self._request_id()),
            headers,
            problem=True,
        )

    def _rate_headers(
        self, gateway: SimGateway, write_path: str | None = None
    ) -> dict[str, str]:
        if self.local or self.header_mode == "missing":
            return {}
        now = self.clock.monotonic()
        rules = []
        policies = []
        for name in ("default", "burst"):
            bucket = gateway.buckets.get(name)
            if bucket is None:
                continue
            available, wait = bucket.state(now)
            rules.append(f'"{name}";a={available};w={wait}')
            policies.append(f'"{name}";q={bucket.quota};w={bucket.window}')
        if write_path is not None and write_path in gateway.write_buckets:
            bucket = gateway.write_buckets[write_path]
            available, wait = bucket.state(now)
            rules.append(f'"write";a={available};w={wait}')
            policies.append(f'"write";q={bucket.quota};w={bucket.window}')
        if self.header_mode == "unknown":
            # Well-formed, but no rule the client knows (plan 8.1).
            return {
                "ratelimit": '"other";a=5;w=1',
                "ratelimit-policy": '"other";q=5;w=1',
            }
        if self.header_mode == "broken":
            return {
                "ratelimit": '"default";a=x;w=-1, burst;;',
                "ratelimit-policy": "q=;w",
            }
        if self.header_mode == "unordered":
            rules.reverse()
            policies.reverse()
            rules = [
                rule.replace('"', "", 2) if index % 2 else rule
                for index, rule in enumerate(rules)
            ]
        if self.header_mode == "split":
            return {"ratelimit": rules, "ratelimit-policy": policies}  # type: ignore[dict-item]
        names = (
            ("RateLimit", "RateLimit-Policy")
            if self.header_mode == "upper"
            else ("ratelimit", "ratelimit-policy")
        )
        return {names[1]: ", ".join(policies), names[0]: ", ".join(rules)}

    def _respond(
        self, response: web.Response, headers: Mapping[str, Any]
    ) -> web.Response:
        for name, value in headers.items():
            if isinstance(value, list):
                for item in value:
                    response.headers.add(name, item)
            else:
                response.headers[name] = value
        return response

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        body = await request.read()
        entry = JournalEntry(
            request.method,
            request.path,
            tuple(parse_qsl(request.query_string, keep_blank_values=True)),
            request.query_string,
            {name.lower(): value for name, value in request.headers.items()},
            body,
            self.clock.monotonic(),
            self.clock.time(),
        )
        self.journal.append(entry)
        self.concurrent += 1
        self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            response = await self._answer(request, entry)
            if response is None:
                return web.Response(status=500)
            entry.status = None if entry.aborted else response.status
            return response
        finally:
            self.concurrent -= 1

    @property
    def status_next(self) -> list[int]:
        """Raw transport answers of the next requests: 3xx, 5xx or 429 only
        (see _raw_status)."""
        return self._status_next

    @status_next.setter
    def status_next(self, items: Iterable[int]) -> None:
        self._status_next = _RawStatuses(items)

    async def _hold(self) -> None:
        """Hold a request until release() (or stop); counted in held."""
        self.held += 1
        try:
            await self._released.wait()
        finally:
            self.held -= 1

    async def _faults(
        self, request: web.Request, entry: JournalEntry
    ) -> web.StreamResponse | None:
        if self.hang_next > 0:
            self.hang_next -= 1
            await self._hold()
        if self.hang:
            await self._hold()
        if self.latency:
            await self.clock.sleep(self.latency)
        if self.abort_next > 0:
            self.abort_next -= 1
            return self._abort(request, entry)
        return None

    def _abort(self, request: web.Request, entry: JournalEntry) -> web.Response:
        entry.aborted = True
        transport = request.transport
        if transport is not None:
            transport.abort() if hasattr(transport, "abort") else transport.close()
        return web.Response(status=500)

    async def _answer(
        self, request: web.Request, entry: JournalEntry
    ) -> web.StreamResponse | None:
        fault = await self._faults(request, entry)
        if fault is not None:
            return fault
        if self.status_next:
            status = self.status_next.pop(0)
            if 300 <= status < 400:
                return web.Response(
                    status=status, headers={"Location": self.redirect_to}
                )
            return self._error(status)
        if self.broken_body_next > 0:
            self.broken_body_next -= 1
            return web.Response(
                status=200,
                text='{"id": "/broken", "value": ',
                content_type="application/json",
            )
        if self.local:
            return await self._local(request, entry)
        path = request.path
        if path == GATEWAYS:
            return self._platform(request, entry)
        prefix = GATEWAYS + "/"
        if not path.startswith(prefix):
            return self._error(404)
        gateway_id, _, rest = path[len(prefix) :].partition("/")
        entry.gateway_id = gateway_id
        entry.resource = "/" + rest
        return await self._gateway_request(request, entry, gateway_id, "/" + rest)

    # -- the key
    def _key_state(self, request: web.Request) -> str | None:
        if self.local:
            header = request.headers.get("Authorization", "")
            key = (
                header.removeprefix("Bearer ") if header.startswith("Bearer ") else None
            )
        else:
            key = request.headers.get("x-api-key")
        if key is None:
            return None
        return self.keys.get(key)

    def _visible(self, request: web.Request) -> set[str]:
        key = request.headers.get("x-api-key", "")
        if self.keys.get(key) == "other_account":
            return set()
        return self.key_gateways.get(key, set(self.gateways))

    # -- GET /gateways (platform, no quota, no RateLimit header)
    def _platform(self, request: web.Request, entry: JournalEntry) -> web.Response:
        entry.offered = request.method == "GET"
        state = self._key_state(request)
        if state in (None, "expired", "revoked"):
            return self._error(401)
        if self.platform_status_next:
            return self._error(self.platform_status_next.pop(0))
        if request.method != "GET":
            return self._error(405)
        visible = [
            g for g in self.gateways.values() if g.gateway_id in self._visible(request)
        ]
        try:
            number = int(request.query.get("page", "0"))
        except ValueError:
            return self._error(400)
        pages = max(1, math.ceil(len(visible) / PAGE_SIZE))
        part = visible[number * PAGE_SIZE : (number + 1) * PAGE_SIZE]
        body = {
            "data": [
                {"gatewayId": g.gateway_id, "gatewayType": g.gateway_type} for g in part
            ],
            "page": {
                "size": PAGE_SIZE,
                "number": number,
                "totalElements": len(visible),
                "totalPages": pages,
            },
        }
        return self._json(200, body)

    # -- a gateway request
    async def _gateway_request(
        self, request: web.Request, entry: JournalEntry, gateway_id: str, path: str
    ) -> web.StreamResponse | None:
        state = self._key_state(request)
        method = request.method
        entry.template = self._template(method, path)
        entry.offered = self._offered(method, path, entry)
        if state in (None, "expired", "revoked"):
            return self._error(401)
        gateway = self.gateways.get(gateway_id)
        if gateway is None or gateway_id not in self._visible(request):
            return self._error(self.unknown_gateway_status)
        if (
            gateway.gateway_type.casefold().startswith("icom")
            or gateway.gateway_type == "unsupported"
        ):
            return self._error(self.unsupported_gateway_status)
        if not gateway.online:
            return self._error(504)
        self._apply_pending(gateway)
        if method == "GET":
            return self._get(request, entry, gateway, path)
        if method == "PUT":
            return await self._put(request, entry, gateway, path, state)
        return self._error(405)

    def _template(self, method: str, path: str) -> str | None:
        if path == QUERY:
            return QUERY
        found = (
            self.contract.match(path, method.lower())
            if method in ("GET", "PUT")
            else None
        )
        return found.template if found else None

    def _offered(self, method: str, path: str, entry: JournalEntry) -> bool:
        if method == "GET" and path == QUERY:
            uris = self._uris(entry.query)
            entry.paths = tuple(uris)
            return (
                bool(uris)
                and len(uris) <= MAX_BULK
                and all(
                    "?" not in uri
                    and not uri.startswith("/recordings")
                    and self.contract.match(uri) is not None
                    for uri in uris
                )
            )
        return entry.template is not None

    @staticmethod
    def _uris(query: Iterable[tuple[str, str]]) -> list[str]:
        found = {}
        for name, value in query:
            if name.startswith("uri") and name[3:].isdigit():
                found[int(name[3:])] = value
        return [found[index] for index in sorted(found)]

    def _charge(
        self, gateway: SimGateway, burst: int, default: int = 1
    ) -> web.Response | None:
        """Take the tokens or answer 429 (a refused request costs nothing)."""
        now = self.clock.monotonic()
        bucket = gateway.buckets.get("default")
        if default and bucket is not None and not bucket.can_take(now, default):
            return self._too_many(gateway, bucket.retry_after(now, default))
        burst_bucket = gateway.buckets.get("burst")
        if burst and burst_bucket is not None and not burst_bucket.can_take(now, burst):
            return self._too_many(gateway, burst_bucket.retry_after(now, burst))
        if default and bucket is not None:
            bucket.take(now, default)
        if burst and burst_bucket is not None:
            burst_bucket.take(now, burst)
        return None

    def _too_many(
        self, gateway: SimGateway, retry_after: int, write_path: str | None = None
    ) -> web.Response:
        headers = dict(self._rate_headers(gateway, write_path))
        headers["Retry-After"] = str(retry_after)
        return self._respond(self._error(429), headers)

    def _forced(self, gateway: SimGateway, path: str) -> int | None:
        rules = gateway.path_status.get(path)
        if not rules:
            return None
        times, status = rules[0]
        if times is not None:
            if times <= 1:
                rules.pop(0)
            else:
                rules[0] = (times - 1, status)
        return status

    def _get(
        self, request: web.Request, entry: JournalEntry, gateway: SimGateway, path: str
    ) -> web.Response:
        if path == QUERY:
            return self._bulk(entry, gateway)
        refused = self._charge(gateway, burst=1)
        if refused is not None:
            return refused
        entry.counted = True
        headers = self._rate_headers(gateway)
        forced = self._forced(gateway, path)
        if forced is not None:
            # A server error carries no RateLimit header (plan 3.7).
            return self._respond(self._error(forced), headers if forced < 500 else {})
        if path.startswith("/recordings/") and path in gateway.recordings:
            answer = self._recording(entry, gateway, path)
            if isinstance(answer, int):
                return self._respond(self._error(answer), headers)
            return self._respond(self._checked(200, path, answer), headers)
        document = self._document(gateway, path)
        if document is None:
            return self._respond(self._error(404), headers)
        return self._respond(self._checked(200, path, document), headers)

    def _checked(self, status: int, path: str, body: Any) -> web.Response:
        if self.mode == "spec" and entry_template_known(self.contract, path):
            self.schema_problems.extend(self.contract.answer_problems(path, body))
        return self._json(status, body)

    def _document(self, gateway: SimGateway, path: str) -> dict[str, Any] | None:
        if path in gateway.missing:
            return None
        if path in gateway.documents:
            return copy.deepcopy(gateway.documents[path])
        children = self._children(gateway, path)
        if children:
            return {
                "id": path,
                "type": "refEnum",
                "references": [
                    {"id": child, "uri": "{baseUrl}" + child} for child in children
                ],
            }
        return None

    def _children(self, gateway: SimGateway, path: str) -> list[str]:
        if path in gateway.recording_folders:
            return list(gateway.recording_folders[path])
        found = self.contract.match(path)
        if found is None:
            return []
        operation = self.contract.operation(found.template)
        if operation is None or not _is_ref_enum(self.contract, operation.schema):
            return []
        prefix = path.rstrip("/") + "/"
        names = []
        for known in itertools.chain(gateway.documents, gateway.recordings):
            if known.startswith(prefix) and known not in gateway.missing:
                child = prefix + known[len(prefix) :].split("/", 1)[0]
                if child not in names:
                    names.append(child)
        return names

    def _bulk(self, entry: JournalEntry, gateway: SimGateway) -> web.Response:
        uris = self._uris(entry.query)
        if (
            not uris
            or len(uris) > MAX_BULK
            or any("?" in uri or not uri.startswith("/") for uri in uris)
        ):
            refused = self._charge(gateway, burst=1)
            if refused is not None:
                return refused
            entry.counted = True
            return self._respond(self._error(400), self._rate_headers(gateway))
        refused = self._charge(gateway, burst=len(uris))
        if refused is not None:
            return refused
        entry.counted = True
        headers = self._rate_headers(gateway)
        forced = self._forced(gateway, QUERY)
        if forced is not None:
            return self._respond(self._error(forced), headers if forced < 500 else {})
        references: list[dict[str, Any]] = []
        for uri in uris:
            if uri in gateway.bulk_missing:
                continue
            item = self._entry(gateway, uri)
            references.append(item)
            if uri in gateway.bulk_duplicate:
                references.append(copy.deepcopy(item))
        if self.bulk_order == "shuffled" and len(references) > 1:
            before = list(references)
            self._random.shuffle(references)
            if references == before:
                references.append(references.pop(0))
        elif self.bulk_order == "reversed":
            references.reverse()
        body = {
            "id": QUERY + "?" + entry.raw_query,
            "type": "query",
            "writeable": 0,
            "references": references,
        }
        if self.mode == "spec":
            self.schema_problems.extend(self.contract.answer_problems(QUERY, body))
            for item in references:
                if item.get("type") != "statusCode" and entry_template_known(
                    self.contract, item["id"]
                ):
                    self.schema_problems.extend(
                        self.contract.answer_problems(item["id"], item)
                    )
        return self._respond(self._json(200, body), headers)

    def _entry(self, gateway: SimGateway, uri: str) -> dict[str, Any]:
        def status(code: int) -> dict[str, Any]:
            return {"id": uri, "type": "statusCode", "value": code}

        if uri in gateway.entry_status:
            return status(gateway.entry_status[uri])
        if uri == BASIC_INFO:
            return status(403)
        if uri.startswith("/recordings"):
            return status(400)
        document = self._document(gateway, uri)
        return document if document is not None else status(404)

    # -- PUT
    async def _put(
        self,
        request: web.Request,
        entry: JournalEntry,
        gateway: SimGateway,
        path: str,
        state: str | None,
    ) -> web.StreamResponse | None:
        found = self.contract.match(path, "put")
        if found is None:
            refused = self._charge(gateway, burst=1)
            if refused is not None:
                return refused
            entry.counted = True
            exists = self.contract.match(path, "get") is not None
            return self._respond(
                self._error(405 if exists else 404), self._rate_headers(gateway)
            )
        limit = self.contract.write_limit(path)
        if limit is not None and path not in gateway.write_buckets:
            gateway.write_buckets[path] = Bucket(
                "write", limit[0], limit[1], self.clock.monotonic()
            )
        write_path = path if self.write.write_rule_in_headers else None
        now = self.clock.monotonic()
        bucket = gateway.write_buckets.get(path)
        if bucket is not None and not bucket.can_take(now):
            return self._too_many(gateway, bucket.retry_after(now), write_path)
        refused = self._charge(
            gateway, burst=1, default=1 if self.write.counts_default else 0
        )
        if refused is not None:
            return refused
        entry.counted = self.write.counts_default
        if bucket is not None:
            bucket.take(now)
        headers = (
            self._rate_headers(gateway, write_path) if self.write.headers_on_204 else {}
        )
        if state == "read_only":
            return self._respond(self._error(self.write.read_only_status), headers)
        forced = self._forced(gateway, path)
        if forced is not None:
            return self._respond(self._error(forced), headers)
        if request.content_type != "application/json":
            return self._respond(self._error(415), headers)
        if len(entry.body) > MAX_BODY:
            return self._respond(self._error(413), headers)
        document = self._document(gateway, path)
        if document is None:
            return self._respond(self._error(404), headers)
        try:
            value = json.loads(entry.body)["value"]
        except ValueError, KeyError, TypeError:
            return self._respond(self._error(400), headers)
        if not _acceptable(document, value):
            return self._respond(self._error(400), headers)
        if self.write.apply_delay > 0:
            gateway.pending.append((now + self.write.apply_delay, path, value))
        else:
            gateway.value(path, value)
        if self.lose_put_answer_next > 0:
            self.lose_put_answer_next -= 1
            return self._abort(request, entry)
        return self._respond(
            web.Response(
                status=204,
                headers={"x-request-id": self._request_id(), **_COMMON_HEADERS},
            ),
            headers,
        )

    def _apply_pending(self, gateway: SimGateway) -> None:
        now = self.clock.monotonic()
        due = [item for item in gateway.pending if item[0] <= now]
        gateway.pending[:] = [item for item in gateway.pending if item[0] > now]
        for _at, path, value in due:
            gateway.value(path, value)

    # -- recordings
    def _recording(
        self, entry: JournalEntry, gateway: SimGateway, path: str
    ) -> dict[str, Any] | int:
        query = dict(entry.query)
        rate = query.get("sampleRate")
        if rate not in ("PT1H", "P1D", "P1M", "all"):
            return 400
        zone = ZoneInfo(gateway.time_zone)
        now = self.clock.now()
        today = now.astimezone(zone).date()
        try:
            start = (
                date.fromisoformat(query["startDate"]) if "startDate" in query else None
            )
            end = date.fromisoformat(query["endDate"]) if "endDate" in query else None
        except ValueError:
            return 400
        if (start is None) != (end is None) or (start and end and end < start):
            return 400
        if start is None or end is None:
            start, end = gateway.history_start, today
        end = min(end, today)
        rates = ["PT1H", "P1D", "P1M"] if rate == "all" else [rate]
        if "PT1H" in rates and (end - start).days + 1 > MAX_HOURLY_DAYS:
            return 400
        series = gateway.recordings[path]
        groups = []
        for item in rates:
            group = _group(series, path, gateway, item, start, end, zone, now)
            if group is not None or rate != "all":
                groups.append(group or _empty(item, start, zone))
        recorded = path.removeprefix("/recordings")
        return {
            "id": entry.path.removeprefix(GATEWAYS + "/" + gateway.gateway_id)
            + ("?" + entry.raw_query if entry.raw_query else ""),
            "type": "yRecordingExtended",
            "writeable": 0,
            "recordingType": "actual",
            "unitOfMeasure": series.get("unit", ""),
            "recordedResource": {"id": recorded, "uri": "{baseUrl}" + recorded},
            "values": groups,
        }

    # -- the local profile (k40-local): no gateway prefix, no quota
    async def _local(
        self, request: web.Request, entry: JournalEntry
    ) -> web.StreamResponse | None:
        gateway = self.gateway
        entry.gateway_id = gateway.gateway_id
        entry.resource = request.path
        entry.template = self._template(request.method, request.path)
        entry.offered = self._offered(request.method, request.path, entry)
        if self._key_state(request) in (None, "expired", "revoked"):
            return self._error(401)
        if request.method != "GET":
            return self._error(405)
        entry.counted = True
        forced = self._forced(gateway, request.path)
        if forced is not None:
            return self._error(forced)
        document = self._document(gateway, request.path)
        if document is None:
            return self._error(404)
        return self._checked(200, request.path, document)


MAX_HOURLY_DAYS = 7
_FULL_C = {"temperature": 60}


def entry_template_known(contract: Contract, path: str) -> bool:
    return contract.match(path) is not None


def _is_ref_enum(contract: Contract, schema: Any) -> bool:
    if not isinstance(schema, Mapping):
        return False
    if schema.get("$ref", "").endswith("/RefEnum"):
        return True
    return any(_is_ref_enum(contract, part) for part in schema.get("allOf", ()))


def _acceptable(document: Mapping[str, Any], value: Any) -> bool:
    kind = document.get("type")
    if kind == "floatValue" or kind == "integerValue":
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        low, high = document.get("minValue"), document.get("maxValue")
        return (low is None or value >= low) and (high is None or value <= high)
    if kind == "stringValue":
        allowed = document.get("allowedValues")
        return isinstance(value, str) and (not allowed or value in allowed)
    return True


def _hour_value(series: Mapping[str, str], slot: datetime) -> tuple[float, int]:
    """y and full c of one completed hourly slot (constructed values)."""
    kind = series.get("kind", "energy")
    hour = slot.hour
    index = int(slot.timestamp() // 3600)
    if kind == "temperature":
        mean = 4.0 + 0.5 * (hour % 12)
        return round(mean * 60, 2), 60
    if kind == "count":
        return float(index % 2), 1
    if kind == "duration":
        return float(1800 + 60 * (index % 5)), 1
    return round(0.2 + 0.05 * ((index * 7) % 11), 2), 1


def _slots(start: date, end: date, zone: ZoneInfo) -> list[datetime]:
    """Every hourly slot start (in UTC) of the local days start..end."""
    first = datetime.combine(start, datetime.min.time(), zone).astimezone(UTC)
    last = datetime.combine(
        end + timedelta(days=1), datetime.min.time(), zone
    ).astimezone(UTC)
    slots = []
    slot = first
    while slot < last:
        slots.append(slot)
        slot += timedelta(hours=1)
    return slots


def _hourly(
    series: Mapping[str, str],
    path: str,
    gateway: SimGateway,
    start: date,
    end: date,
    zone: ZoneInfo,
    now: datetime,
) -> list[tuple[datetime, float, int]]:
    rows = []
    for slot in _slots(start, end, zone):
        if slot + timedelta(hours=1) > now:
            break
        y, full = _hour_value(series, slot)
        c = gateway.recording_gaps.get((path, slot.isoformat()), full)
        if c <= 0:
            continue
        rows.append((slot, round(y * c / full, 2), c))
    return rows


def _iso(moment: datetime, zone: ZoneInfo) -> str:
    return moment.astimezone(zone).isoformat()


def _group(series, path, gateway, rate, start, end, zone, now):
    hourly = _hourly(series, path, gateway, start, end, zone, now)
    if rate == "PT1H":
        rows = [(slot, y, c) for slot, y, c in hourly]
    elif rate == "P1D":
        days: dict[date, list[float]] = {}
        for slot, y, c in hourly:
            day = slot.astimezone(zone).date()
            total = days.setdefault(day, [0.0, 0])
            total[0] += y
            total[1] += c
        rows = [
            (
                datetime.combine(day, datetime.min.time(), zone),
                round(total[0], 2),
                int(total[1]),
            )
            for day, total in days.items()
        ]
    else:
        months: dict[tuple[int, int], list[float]] = {}
        for slot, y, _c in hourly:
            local = slot.astimezone(zone)
            key = (local.year, local.month)
            next_month = date(local.year + local.month // 12, local.month % 12 + 1, 1)
            if datetime.combine(next_month, datetime.min.time(), zone) > now:
                continue
            if local.date().replace(day=1) < start.replace(day=1):
                continue
            months.setdefault(key, [0.0, 0])[0] += y
        rows = [
            (datetime(year, month, 1, tzinfo=zone), round(total[0], 2), 1)
            for (year, month), total in months.items()
        ]
        # A month only counts when the range covers all of it.
        rows = [row for row in rows if row[0].date() >= start]
    if not rows:
        return None
    return {
        "sampleRate": rate,
        "startTime": _iso(rows[0][0], zone),
        "endTime": _iso(rows[-1][0], zone),
        "recording": [{"y": y, "c": c} for _slot, y, c in rows],
    }


def _empty(rate: str, start: date, zone: ZoneInfo) -> dict[str, Any]:
    moment = datetime.combine(start, datetime.min.time(), zone).isoformat()
    return {"sampleRate": rate, "startTime": moment, "endTime": moment, "recording": []}


class _CountedRequest:
    """One exchange of a counted session (async context manager)."""

    def __init__(self, inner: Any, simulator: SimulatedOpenWebApi) -> None:
        self._inner = inner
        self._simulator = simulator

    async def __aenter__(self) -> Any:
        self._simulator.in_flight += 1
        try:
            return await self._inner.__aenter__()
        except BaseException:
            self._simulator.in_flight -= 1
            raise

    async def __aexit__(self, *exc: Any) -> Any:
        try:
            return await self._inner.__aexit__(*exc)
        finally:
            self._simulator.in_flight -= 1


class _CountedSession:
    """A client session that counts its exchanges with one simulator; every
    other attribute is that of the session."""

    def __init__(self, session: Any, simulator: SimulatedOpenWebApi) -> None:
        self._session = session
        self._simulator = simulator

    def request(self, method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        inner = self._session.request(method, url, *args, **kwargs)
        if not str(url).startswith(self._simulator.base_url):
            return inner
        return _CountedRequest(inner, self._simulator)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._session, name)
