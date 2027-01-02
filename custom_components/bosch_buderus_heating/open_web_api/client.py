"""The client of the Open Web API (Plan 3.3, 3.8, 3.12; package OA-1).

One client per access (one key). It sends through the shared cloud
transport (cloud_http.py) with the rules of the Open Web API: the key only in
the header ``x-api-key`` (never in a URL, a query, a body, a log line or an
error), no brake (every pause belongs to the request gate, INV-33), a write
sent at most once, the error of each answer classified once
(open_web_api/errors.py) and fixed time limits (connect 10 s, read 60 s,
write 30 s, as for the app). A path the positive list does not hold is
refused before anything is sent (``PathNotOffered``, INV-22); the positive
list comes in from outside (the pinned specification, package OA-1b).

- ``query`` reads at most 10 paths in one request (``GET /gateway/query``),
  never a recording and never ``/system/basicInfo`` (always 403 there); the
  entries are matched by their ``id``, never by their position, and an entry
  ``statusCode`` is never a reading.
- A burst 429 (only the rule per second broken) is sent once more after its
  wait, a PUT as well (a 429 means "not carried out"); any other 429 is
  raised as it is.
- Every request carries the key epoch it was sent with: a 401 is raised as
  ``ApiKeyRejected`` with that epoch, and only a 401 of the current epoch
  counts (``is_current``).
- The answer headers of each request reach the request gate as
  ``listener(scope, headers, status)`` (scope: the gateway or "platform"); the
  client keeps the last usable rate limit state per gateway for its
  diagnostics, which hold no key, no gateway ID and no request ID.
- The list of gateways is read page by page only when the answer shows more
  pages and the name of the page parameter is known (the pinned gateway
  specifications do not describe ``GET /gateways``); a following page is
  taken only when it answers with the number asked for. Otherwise the first
  page stands and the diagnostics say "more pages" (Plan 3.9).

Imports neither Home Assistant nor aiohttp itself (R-3, R-15).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final

from ..cloud_http import (
    CloudHttpTransport,
    ErrorAnswer,
    HeaderObserver,
    HttpSession,
    LimitedScope,
    SecretValue,
    TransportRules,
    build_query,
    encode_gateway_id,
    encode_path,
)
from ..pointt.exceptions import (
    ApiKeyRejected,
    GatewayRateLimited,
    InvalidPayload,
    PathNotOffered,
    PointTError,
    ProtocolError,
    ResourceOmitted,
)
from ..pointt.metrics import RequestMetrics
from ..pointt.models import BatchItemResult, JsonValue, Resource
from ..pointt.redaction import diagnostic_resource_path
from ..pointt.transport import WRITE_TRANSACTION_SCOPE, RetryPolicy
from ._spec_catalog import GATEWAY_LIST_PAGE_PARAMETER
from .errors import (
    BURST_DEFAULT_WAIT,
    MAX_BURST_WAIT,
    BurstLimited,
    classify,
    entry_error,
    problem_category,
)
from .headers import RateLimits, parse_rate_limits
from .values import to_resource

_LOGGER = logging.getLogger(__name__)

# The server of the pinned specification (``servers``: .../gateways/{gatewayId}).
OPEN_WEB_API_BASE_URL: Final = "https://api.bosch-homecomfortgroup.com"
GATEWAY_PATH_TEMPLATE: Final = "/gateways/{gatewayId}"
GATEWAYS_PATH: Final = "/gateways"
QUERY_PATH: Final = "/gateway/query"
BASIC_INFO_PATH: Final = "/system/basicInfo"
RECORDINGS_PATH: Final = "/recordings"
CREDENTIAL_HEADER: Final = "x-api-key"
# The endpoints of the platform (no gateway): kept by hand (Plan 3.6).
PLATFORM_PATHS: Final = frozenset({GATEWAYS_PATH})
PLATFORM_SCOPE: Final = "platform"
# The specification allows 10 paths per bulk query (not MAX_BULK_PATHS = 30).
MAX_QUERY_PATHS: Final = 10
# A list of gateways is read up to this many pages.
MAX_GATEWAY_PAGES: Final = 20
# The product in the User-Agent; with the version of the integration and no
# personal data (not the app identifier of pointt/const.py).
PRODUCT: Final = "ha-bosch-buderus-heating"
_VERSION: Final = re.compile(r"[0-9A-Za-z.+-]{1,32}")

# (method, path) -> whether the positive list holds the path for the method.
type PathCheck = Callable[[str, str], bool]
# Hears the answer headers of every request: (scope, headers, status).
type HeaderListener = Callable[[str, Mapping[str, str], int], None]
# The request guard of the gate (``RequestGate.require_ticket``): it gets
# the mark of the request on its way, so one ticket covers one request.
type RequestGuard = Callable[[object | None], None]
# The ticket of the request of one page of GET /gateways (page 0 first).
type PageTicket = Callable[[int], AbstractAsyncContextManager[object]]

# The scope of the running request (a gateway ID or PLATFORM_SCOPE).
_SCOPE: ContextVar[str | None] = ContextVar("open_web_api_scope", default=None)
# The mark of the request on its way (one per attempt, for the request guard).
_ATTEMPT: ContextVar[object | None] = ContextVar("open_web_api_attempt", default=None)


def user_agent(version: str) -> str:
    """The User-Agent: product and version of the integration only."""
    shown = version if _VERSION.fullmatch(version) else "unknown"
    return f"{PRODUCT}/{shown}"


class GatewayKind(StrEnum):
    """What the gateway type of the list means for the Open Web API."""

    K40 = "k40"
    K30 = "k30"
    ICOM = "icom"
    UNKNOWN = "unknown"


# The kinds the Open Web API serves (FR-52); iCom and unknown types never,
# and a K21 is an unknown type.
OFFERED_KINDS: Final = frozenset({GatewayKind.K40, GatewayKind.K30})


def gateway_kind(gateway_type: object) -> GatewayKind:
    """The kind of a ``gatewayType`` of ``GET /gateways`` (measured: "k40")."""
    if not isinstance(gateway_type, str):
        return GatewayKind.UNKNOWN
    text = gateway_type.strip().casefold()
    for kind in (GatewayKind.K40, GatewayKind.K30, GatewayKind.ICOM):
        if text.startswith(kind.value):
            return kind
    return GatewayKind.UNKNOWN


@dataclass(frozen=True, slots=True)
class GatewayEntry:
    """One gateway of ``GET /gateways``."""

    gateway_id: str = field(repr=False)
    gateway_type: str
    kind: GatewayKind

    @property
    def offered(self) -> bool:
        """Whether the Open Web API serves this gateway."""
        return self.kind in OFFERED_KINDS


@dataclass(frozen=True, slots=True)
class TimeLimits:
    """The time limits of a request in seconds (Plan 3.7)."""

    connect: float = 10.0
    read: float = 60.0
    write: float = 30.0


def open_web_api_rules(
    *,
    header_observer: HeaderObserver | None,
    error_factory: Callable[[ErrorAnswer], PointTError],
    limits: TimeLimits | None = None,
) -> TransportRules:
    """The transport rules of the Open Web API: the key header, no brake
    (the request gate owns every pause), no retry by the transport, a write
    sent once, the error factory and the time limits."""
    limits = limits or TimeLimits()
    return TransportRules(
        status_table={},
        retry=RetryPolicy(attempts=1),
        brake=None,
        scope=LimitedScope(
            WRITE_TRANSACTION_SCOPE,
            connect=limits.connect,
            read=limits.read,
            write=limits.write,
        ),
        credential_header=CREDENTIAL_HEADER,
        header_observer=header_observer,
        write_once=True,
        error_factory=error_factory,
    )


def path_not_offered(path: str) -> PathNotOffered:
    """The refusal of a path outside the positive list; nothing was sent."""
    error = PathNotOffered(path, 0)
    error.args = ("The path is not offered by the Open Web API",)
    return error


class OpenWebApiClient:
    """Requests of one Open Web API access (see the module docstring)."""

    def __init__(
        self,
        session: HttpSession,
        key: SecretValue,
        *,
        allowed: PathCheck,
        user_agent: str,
        epoch: int = 0,
        base_url: str = OPEN_WEB_API_BASE_URL,
        header_listener: HeaderListener | None = None,
        key_expired: Callable[[], bool] = lambda: False,
        limits: TimeLimits | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        wall_clock: Callable[[], float] = time.time,
        metrics: RequestMetrics | None = None,
        request_guard: RequestGuard | None = None,
        page_parameter: str | None = GATEWAY_LIST_PAGE_PARAMETER,
    ) -> None:
        if not isinstance(key, SecretValue):
            raise TypeError("The key of an access is a SecretValue")
        self._key = key
        self._page_parameter = page_parameter
        self._epoch = epoch
        self._allowed = allowed
        self._header_listener = header_listener
        self._key_expired = key_expired
        self._sleep = sleep
        self._wall_clock = wall_clock
        self._transport = CloudHttpTransport(
            session,
            open_web_api_rules(
                header_observer=self._observe_headers,
                error_factory=self._classify,
                limits=limits,
            ),
            base_url=base_url,
            user_agent=user_agent,
            sleep=sleep,
            metrics=metrics,
            request_guard=None if request_guard is None else self._guard,
        )
        self._request_guard = request_guard
        self._gateway_numbers: dict[str, int] = {}
        # The last list of gateways had pages that were not read.
        self._more_pages = False
        self._budget: dict[int, RateLimits] = {}
        self._errors: Counter[str] = Counter()
        self._last_error: str | None = None
        self._unusable_headers = 0

    def __repr__(self) -> str:
        return f"<OpenWebApiClient epoch={self._epoch}>"

    # ------------------------------------------------------------ the key
    @property
    def epoch(self) -> int:
        """The epoch of the current key."""
        return self._epoch

    @property
    def transport(self) -> CloudHttpTransport:
        """The shared transport with the rules of the Open Web API."""
        return self._transport

    def replace_key(self, key: SecretValue, epoch: int) -> None:
        """Send with a new key (and its epoch) from now on."""
        if not isinstance(key, SecretValue):
            raise TypeError("The key of an access is a SecretValue")
        self._key = key
        self._epoch = epoch

    def is_current(self, error: ApiKeyRejected) -> bool:
        """Whether a 401 belongs to the current key (Plan 3.12): one of an
        older epoch does not count."""
        return error.epoch == self._epoch

    # ------------------------------------------------------------ requests
    async def list_gateways(
        self, *, ticket: PageTicket | None = None
    ) -> tuple[GatewayEntry, ...]:
        """The gateways the key sees (``GET /gateways``): the first page, and
        the following ones only as the answers show them (module docstring).
        ``ticket(page)`` gives the ticket of each page's request (one ticket,
        one request); without it the caller holds the ticket of the first."""
        entries: list[GatewayEntry] = []
        seen: set[str] = set()
        page, more = 0, False
        while True:
            parameter = self._page_parameter
            query = build_query({parameter: page}) if page and parameter else ""
            async with ticket(page) if ticket else contextlib.nullcontext():
                answer = await self._send(
                    "GET", None, GATEWAYS_PATH, query=query, request_type="gateways"
                )
            found, pages, number = _gateway_page(answer)
            if page and number != page:
                more = True  # the page parameter was not understood
                break
            for entry in found:
                if entry.gateway_id not in seen:
                    seen.add(entry.gateway_id)
                    entries.append(entry)
            page += 1
            if page >= pages:
                break
            if self._page_parameter is None or page >= MAX_GATEWAY_PAGES:
                more = True
                break
        self._more_pages = more
        return tuple(entries)

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        fallback_reason: str | None = None,
    ) -> Resource:
        """One resource of a gateway."""
        answer = await self._send(
            "GET",
            gateway_id,
            path,
            request_type="single",
            fallback_reason=fallback_reason,
        )
        return to_resource(answer, path=path)

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        request_type: str | None = "bulk",
    ) -> tuple[BatchItemResult, ...]:
        """Up to 10 resources in one request, matched by their ``id``."""
        wanted = list(dict.fromkeys(paths))
        if not wanted or len(wanted) > MAX_QUERY_PATHS:
            raise ValueError(f"A bulk query takes 1 to {MAX_QUERY_PATHS} paths")
        for path in wanted:
            if not in_bulk_query(path):
                raise ValueError("This path is never read in a bulk query")
            self._check_path("GET", path)
        query = build_query(
            [(f"uri{index}", path) for index, path in enumerate(wanted, start=1)]
        )
        answer = await self._send(
            "GET", gateway_id, QUERY_PATH, query=query, request_type=request_type
        )
        return _entries(gateway_id, wanted, answer)

    async def get_resources_bulk(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        chunk_size: int = MAX_QUERY_PATHS,
        retryable: bool = False,
        request_type: str | None = None,
    ) -> tuple[BatchItemResult, ...]:
        """Any number of resources in bulk queries of at most 10 paths
        (``retryable`` is ignored: the Open Web API repeats nothing itself)."""
        del retryable
        wanted = list(dict.fromkeys(paths))
        size = max(1, min(chunk_size, MAX_QUERY_PATHS))
        results: list[BatchItemResult] = []
        for start in range(0, len(wanted), size):
            results.extend(
                await self.query(
                    gateway_id,
                    wanted[start : start + size],
                    request_type=request_type or "bulk",
                )
            )
        return tuple(results)

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> Resource | None:
        """Write one value with one PUT; the answer (204) has no resource."""
        await self._send(
            "PUT", gateway_id, path, body={"value": value}, request_type="write"
        )
        return None

    async def get_recording(
        self,
        gateway_id: str,
        path: str,
        interval: str,
        *,
        start: date | None = None,
        end: date | None = None,
    ) -> JsonValue:
        """One recording (always its own request): ``interval`` is the
        ``sampleRate`` (PT1H, P1D, P1M, all); both days or none."""
        if not _is_recording(path):
            raise path_not_offered(path)
        parameters = [("sampleRate", interval)]
        if start is not None and end is not None:
            parameters += [
                ("startDate", start.isoformat()),
                ("endDate", end.isoformat()),
            ]
        return await self._send(
            "GET",
            gateway_id,
            path,
            query=build_query(parameters),
            request_type="recording",
        )

    # ------------------------------------------------------------ diagnostics
    def diagnostics(self) -> dict[str, object]:
        """Categories, counts and the rate limit state per gateway (as a
        running number); never the key, a gateway ID or a request ID."""
        return {
            "errors": dict(sorted(self._errors.items())),
            "last_error": self._last_error,
            "rate_headers_unusable": self._unusable_headers,
            "gateway_list_more_pages": self._more_pages,
            "gateways": [
                {"gateway": number, **_budget_view(limits)}
                for number, limits in sorted(self._budget.items())
            ],
        }

    # ------------------------------------------------------------ internals
    def _check_path(self, method: str, path: str) -> None:
        """Refuse a path outside the positive list before anything is sent."""
        segments = path.split("/")[1:]
        if (
            not path.startswith("/")
            or "?" in path
            or "#" in path
            or any(segment in ("", ".", "..") for segment in segments)
            or not self._allowed(method, path)
        ):
            raise path_not_offered(path)

    def _number(self, gateway_id: str) -> int:
        """The running number of a gateway in the diagnostics (no ID)."""
        return self._gateway_numbers.setdefault(
            gateway_id, len(self._gateway_numbers) + 1
        )

    def _guard(self) -> None:
        """The request guard of the transport: the gate's, with the mark of
        the request on its way (the transport checks several times)."""
        guard = self._request_guard
        if guard is not None:
            guard(_ATTEMPT.get())

    def _classify(self, answer: ErrorAnswer) -> PointTError:
        category = problem_category(answer.status)
        self._errors[category] += 1
        self._last_error = category
        return classify(answer, now=self._wall_clock(), key_expired=self._key_expired())

    def _observe_headers(self, status: int, headers: Mapping[str, str]) -> None:
        scope = _SCOPE.get()
        if scope is None:
            return
        if scope != PLATFORM_SCOPE:
            limits = parse_rate_limits(headers)
            if limits is None:
                # Plan 3.7 judges the headers of successful answers only.
                if 200 <= status < 300:
                    self._unusable_headers += 1
            else:
                self._budget[self._number(scope)] = limits
        if self._header_listener is not None:
            self._header_listener(scope, headers, status)

    async def _send(
        self,
        method: str,
        gateway_id: str | None,
        path: str,
        *,
        query: str = "",
        body: JsonValue = None,
        request_type: str | None = None,
        fallback_reason: str | None = None,
    ) -> JsonValue:
        if gateway_id is None:
            if path not in PLATFORM_PATHS:
                raise path_not_offered(path)
            target, scope = path.lstrip("/"), PLATFORM_SCOPE
        else:
            self._check_path(method, path)
            target = f"gateways/{encode_gateway_id(gateway_id)}/{encode_path(path)}"
            scope = gateway_id
        if query:
            target = f"{target}?{query}"
        sent_key, sent_epoch = self._key, self._epoch
        token = _SCOPE.set(scope)
        try:
            for attempt in (1, 2):
                mark = _ATTEMPT.set(object())
                try:
                    answer, _sequence = await self._transport.request(
                        method,
                        target,
                        sent_key,
                        json_body=body,
                        resource_path=path,
                        request_type=request_type,
                        fallback_reason=fallback_reason,
                    )
                except BurstLimited as err:
                    if attempt == 2:
                        raise GatewayRateLimited(err.retry_after) from None
                    wait = min(err.retry_after or BURST_DEFAULT_WAIT, MAX_BURST_WAIT)
                    await self._sleep(wait)
                    continue
                except ApiKeyRejected as err:
                    raise ApiKeyRejected(err.category, epoch=sent_epoch) from None
                except PointTError as err:
                    _LOGGER.debug(
                        "Open Web API %s %s failed (%s)",
                        method,
                        diagnostic_resource_path(path),
                        type(err).__name__,
                    )
                    raise
                finally:
                    _ATTEMPT.reset(mark)
                return answer
            raise AssertionError("unreachable")  # pragma: no cover
        finally:
            _SCOPE.reset(token)


def _is_recording(path: str) -> bool:
    return path == RECORDINGS_PATH or path.startswith(RECORDINGS_PATH + "/")


def in_bulk_query(path: str) -> bool:
    """Whether a path may be read in a bulk query (``/query``). The pinned
    specification answers ``/system/basicInfo`` only alone (403 inside a
    bulk query) and ``/recordings`` with its series only per request with
    their interval; ``/query`` itself is no resource."""
    return not (path in (BASIC_INFO_PATH, QUERY_PATH) or _is_recording(path))


def _gateway_page(answer: JsonValue) -> tuple[list[GatewayEntry], int, int | None]:
    """The gateways of one page of ``GET /gateways``, the number of pages and
    the number of this page (None when the answer names none)."""
    rows = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(answer, dict) or not isinstance(rows, list):
        raise InvalidPayload("Open Web API gateway list had no data")
    entries: list[GatewayEntry] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        gateway_id, gateway_type = row.get("gatewayId"), row.get("gatewayType")
        if not isinstance(gateway_id, str) or not gateway_id.strip():
            continue
        if not gateway_id.isprintable():
            continue
        shown_type = gateway_type if isinstance(gateway_type, str) else ""
        entries.append(GatewayEntry(gateway_id, shown_type, gateway_kind(shown_type)))
    page = answer.get("page")
    pages = page.get("totalPages") if isinstance(page, dict) else None
    number = page.get("number") if isinstance(page, dict) else None
    return (
        entries,
        pages if type(pages) is int and pages > 0 else 1,
        number if type(number) is int else None,
    )


def _entries(
    gateway_id: str, wanted: list[str], answer: JsonValue
) -> tuple[BatchItemResult, ...]:
    """Each wanted path with its entry of the bulk answer, matched by ``id``;
    an entry that is missing, doubled with another content or a ``statusCode``
    is an error of its path and never a reading."""
    references = answer.get("references") if isinstance(answer, dict) else None
    if not isinstance(references, list):
        raise InvalidPayload("Open Web API bulk answer had no entries")
    wanted_set = set(wanted)
    found: dict[str, dict[str, JsonValue]] = {}
    doubled: set[str] = set()
    for item in references:
        if not isinstance(item, dict):
            continue
        ident = item.get("id")
        if not isinstance(ident, str) or ident not in wanted_set:
            continue
        if ident in found:
            if found[ident] != item:
                doubled.add(ident)
            continue
        found[ident] = item
    results: list[BatchItemResult] = []
    for path in wanted:
        item = found.get(path)
        if path in doubled:
            error: PointTError = InvalidPayload(
                "Open Web API bulk answer doubled a path"
            )
            results.append(BatchItemResult(gateway_id, path, None, error=error))
        elif item is None:
            error = ResourceOmitted("Open Web API bulk answer left out a path")
            results.append(BatchItemResult(gateway_id, path, None, error=error))
        elif item.get("type") == "statusCode":
            code = item.get("value")
            status = code if type(code) is int and 100 <= code <= 599 else None
            error = (
                entry_error(path, status)
                if status is not None
                else InvalidPayload("Open Web API bulk entry had no status")
            )
            results.append(BatchItemResult(gateway_id, path, status, error=error))
        else:
            try:
                resource = to_resource(item, path=path)
            except ProtocolError as err:
                results.append(BatchItemResult(gateway_id, path, None, error=err))
                continue
            results.append(BatchItemResult(gateway_id, path, 200, resource=resource))
    return tuple(results)


def _budget_view(limits: RateLimits) -> dict[str, object]:
    """The rate limit state of one gateway for the diagnostics."""
    view: dict[str, object] = {}
    for name, rule in sorted(limits.rules.items()):
        policy = limits.policies.get(name)
        view[name] = {
            "available": rule.available,
            "wait": rule.wait,
            "quota": policy.quota if policy else None,
            "window": policy.window if policy else None,
        }
    return view
