"""Write through the local access of an iCom gateway (P16.2, P16c; beta).

A change takes the way the readings take (P16c): with "local values for
existing entities" switched on and the local access ready, the local access
first; otherwise the cloud first. A cloud already known to be unusable
(paused, limited, waiting for a new sign-in, stopped or not answering in the
last cycle) is not tried: the local access takes the change at once. A system
without a cloud account writes only locally.

The other way takes over at most once per change, and only when nothing can
have arrived on the first one: the connection could not be made, the change
was refused before it was sent (a paused or unconfirmed local access, a
failed cloud sign-in) or the gateway or cloud refused it clearly (HTTP 4xx
other than 408 and 499). A change whose outcome is open (no answer after
sending, a lost connection after sending, a server error) is never sent
again on the other way; only the read-back on its own way decides.

The local way uses the same write transaction as the cloud
(``writes.WriteService``): the setting is read from the gateway right before,
checked against its own flags, options and limits, sent once and only
reported as done when a later reading shows the new value. This module only
adapts the gateway's answers to that transaction:

* a write while the access is paused, stopped, waiting for new passwords or
  not confirmed yet is refused at once, without a request; the requests of a
  change count for the pauses of the access like its own reads;
* the gateway's own settings (``/gateway/...``: passwords, firmware, network,
  clock) are never written locally;
* a refusal of the gateway (HTTP 4xx) is a refusal; a timeout, a lost
  connection or a server error leave the outcome to the read-back.

The counters in the diagnostics name no value, path, address or ID. I194:
the requests of a change (the reads before it, the request and the
read-backs) go into its trace in the diagnostics (``write_traces``) like the
cloud's, with the gateway's answer and the duration of each.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from . import icom_client
from .configuration import LOCAL_KIND, local_values_enabled
from .icom_access import is_icom_connection
from .icom_client import IcomClient, IcomError, IcomProblem
from .pointt.exceptions import (
    AuthenticationError,
    InvalidPayload,
    PointTError,
    ProtocolError,
    RateLimited,
    RequestTimeout,
    ResourceError,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    SourceStopped,
    TransportError,
    UnexpectedHttpStatus,
    WriteRefused,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import Resource
from .pointt.parsers import parse_resource
from .pointt.transport import trace_request

if TYPE_CHECKING:
    from .icom_source import IcomSource

# The gateway's own settings are never written through the local access.
_FORBIDDEN_PREFIX: Final = "/gateway"

# The ways of a change (diagnostics, ``last_write_route``).
WAY_LOCAL: Final = "local"
WAY_CLOUD: Final = "cloud"
# Why the first way was chosen (fixed codes).
FIRST_LOCAL_PREFERRED: Final = "local_preferred"
FIRST_CLOUD_PREFERRED: Final = "cloud_preferred"
FIRST_LOCAL_NOT_READY: Final = "local_not_ready"
FIRST_CLOUD_DOWN: Final = "cloud_down_known"
FIRST_NO_CLOUD: Final = "no_cloud"
# Why the other way took over (fixed codes).
FAILOVER_LOCAL_UNAVAILABLE: Final = "local_unavailable"
FAILOVER_CONNECT: Final = "connect_failed"
FAILOVER_SIGN_IN: Final = "sign_in"
FAILOVER_RATE_LIMITED: Final = "rate_limited"
FAILOVER_REFUSED: Final = "refused_4xx"
FAILOVER_READ: Final = "read_failed"
# Why a failed first way was not followed by the other one (fixed codes).
KEPT_OPEN_OUTCOME: Final = "outcome_open"
KEPT_NOT_ELIGIBLE: Final = "not_eligible"
KEPT_OTHER_WAY_DOWN: Final = "other_way_down"
# The last writes in the diagnostics.
RECENT_WRITES: Final = 10


class LocalWriteUnavailable(WriteValidationError):
    """The local way was chosen but cannot be used now; nothing was sent."""

    translation_key = "p16_local_write_failed"


def writable_locally(path: str) -> bool:
    """Whether a path may ever be written through the local access."""
    return not (path == _FORBIDDEN_PREFIX or path.startswith(_FORBIDDEN_PREFIX + "/"))


@dataclass(slots=True)
class LocalWriteStats:
    """Counts of the local writes for the diagnostics, never a value.

    P16c: ``mode`` is the first way of the last change (``local_first``,
    ``cloud_first`` or ``local_only``; ``none`` before the first one).
    ``first`` counts the first ways and ``first_reasons`` why they were
    chosen; ``failovers`` counts each change the other way took over, by
    direction and reason; ``kept`` each failed first way that was not
    followed by the other one, by reason; ``control_reads`` the readings of
    the controls through the local access while the cloud cannot be used.
    ``recent`` keeps the last changes with their way and reasons only.
    """

    mode: str = "none"
    sent: int = 0
    confirmed: int = 0
    not_confirmed: int = 0
    refused: int = 0
    unavailable: int = 0
    failed: dict[str, int] = field(default_factory=dict)
    first: dict[str, int] = field(default_factory=dict)
    first_reasons: dict[str, int] = field(default_factory=dict)
    failovers: dict[str, int] = field(default_factory=dict)
    kept: dict[str, int] = field(default_factory=dict)
    control_reads: dict[str, int] = field(default_factory=dict)
    recent: deque[dict[str, object]] = field(
        default_factory=lambda: deque(maxlen=RECENT_WRITES)
    )

    def chosen(self, route: WriteRoute) -> None:
        """A change starts on the first way of ``route``."""
        way = WAY_LOCAL if route.local_first else WAY_CLOUD
        self.mode = (
            "local_only"
            if not route.cloud
            else "local_first"
            if route.local_first
            else "cloud_first"
        )
        _count(self.first, way)
        _count(self.first_reasons, route.reason)

    def finished(
        self,
        route: WriteRoute,
        *,
        failover: str | None,
        kept: str | None,
        result: str,
    ) -> None:
        """A change ended; ``result`` is a fixed code of its outcome."""
        first = WAY_LOCAL if route.local_first else WAY_CLOUD
        if failover is not None:
            other = WAY_CLOUD if route.local_first else WAY_LOCAL
            _count(self.failovers, f"{first}_to_{other}:{failover}")
        if kept is not None:
            _count(self.kept, kept)
        self.recent.append(
            {
                "first": first,
                "reason": route.reason,
                "failover": failover,
                "kept": kept,
                "result": result,
            }
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "sent": self.sent,
            "confirmed": self.confirmed,
            "not_confirmed": self.not_confirmed,
            "refused": self.refused,
            "unavailable": self.unavailable,
            "failed": dict(sorted(self.failed.items())),
            "first": dict(sorted(self.first.items())),
            "first_reasons": dict(sorted(self.first_reasons.items())),
            "failovers": dict(sorted(self.failovers.items())),
            "kept": dict(sorted(self.kept.items())),
            "control_reads": dict(sorted(self.control_reads.items())),
            "recent": [dict(item) for item in self.recent],
        }


def _count(counts: dict[str, int], key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def _error(path: str, error: IcomError) -> Exception:
    """The write transaction's exception for a failed local request."""
    problem, status = error.problem, error.status
    if problem is IcomProblem.TIMEOUT:
        return RequestTimeout(request_sent=error.sent is not False)
    if problem is IcomProblem.CONNECT and error.sent is False:
        # P16c: the connection could not be made; nothing left.
        return ServiceUnavailable(request_sent=False)
    if problem is IcomProblem.BUSY:
        # Never the cloud's rate limit: the outcome is read back.
        return ServiceUnavailable(status)
    if problem is IcomProblem.NOT_FOUND:
        return ResourceNotFound(path, status or 404)
    if problem is IcomProblem.FORBIDDEN:
        return ResourceForbidden(path, status or 403)
    if status is not None and status != 200:
        return UnexpectedHttpStatus(status)
    return ServiceUnavailable(None)


def _outcome(error: BaseException | None) -> str:
    """I194: the fixed outcome of a local request in the trace of its change,
    with the codes of the cloud's requests."""
    if error is None:
        return "success"
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    if isinstance(error, RequestTimeout):
        return "timeout"
    if isinstance(error, ServiceUnavailable):
        return "service_unavailable"
    if isinstance(error, ResourceError):
        return "resource_error"
    if isinstance(error, InvalidPayload):
        return "invalid_payload"
    if isinstance(error, UnexpectedHttpStatus):
        return "unexpected_http_status"
    return "internal_error"


def _trace(
    method: str,
    path: str,
    started: float,
    *,
    status: int | None = None,
    error: BaseException | None = None,
) -> None:
    """I194: one request of the local way in the trace of its change (the
    requests, the answers and the read-backs, as on the cloud way); nothing
    outside a change. Never a value or an address."""
    trace_request(
        method=method,
        category="local",
        resource_path=path,
        status=status if status is not None else (200 if error is None else None),
        outcome=_outcome(error),
        duration_ms=(monotonic() - started) * 1000,
        attempt=1,
        bulk_size=0,
    )


class IcomWriteClient:
    """The part of the PointT client a write transaction uses, on the gateway.

    Bound to one running source; every request goes through its client, so
    the gap and the order of the access hold.
    """

    def __init__(self, source: IcomSource | None, mode: str = "local_first") -> None:
        self._source = source
        self.mode = mode
        self.stats = source.write_stats if source is not None else LocalWriteStats()

    def ready(self) -> bool:
        """Whether the local access can take a change now (P16c): running,
        recognised, neither paused nor waiting for new passwords."""
        source = self._source
        return source is not None and source.write_ready() is not None

    def _client(self) -> IcomClient:
        source = self._source
        client = source.write_ready() if source is not None else None
        if client is None:
            self.stats.unavailable += 1
            raise LocalWriteUnavailable("The local access cannot write now")
        return client

    @property
    def request_seconds(self) -> float:
        """D25: the time a change needs on this way besides its read-back
        waits (the gateway's own time limit, not the cloud's).

        The request: a read of the access already under way (T), the gap
        after it (G) and the request itself (T). Then one read-back: the gap
        (G) and the read (T); only with it can the change be confirmed. With
        T = 10 s and G = 1 s that is 3 T + 2 G = 32 s, and 42 s with the
        read-back waits of 10 s, out of the 60 s of a change. Even a read of
        the access that starts before the read-back then still fits as long
        as the gateway answers each request within 9.75 s.
        """
        timeout, gap = icom_client.REQUEST_TIMEOUT, icom_client.REQUEST_GAP
        return 3 * timeout + 2 * gap

    async def get_resource(self, gateway_id: str, path: str) -> Resource:
        """A reading of a change (its checks and its read-back): it goes
        before the access's own reads that wait, like the change itself."""
        client = self._client()
        started = monotonic()
        try:
            reply = await client.get(path, first=True)
        except IcomError as error:
            # X76: a failed reading counts for the pauses of the access.
            self._count(error, reading=True)
            converted = _error(path, error)
            _trace("GET", path, started, status=error.status, error=converted)
            raise converted from None
        except asyncio.CancelledError as error:
            _trace("GET", path, started, error=error)
            raise
        self._count(None, reading=True)
        try:
            resource = parse_resource(reply.document, path=path)
        except PointTError as error:
            _trace("GET", path, started, error=error)
            raise
        _trace("GET", path, started)
        return resource

    def _count(self, error: IcomError | None, *, reading: bool) -> None:
        source = self._source
        if source is not None:
            source.count_write_request(error, reading=reading)

    async def read_control(self, gateway_id: str, path: str) -> Resource:
        """P16c.3: a reading of a control while the cloud cannot be used.

        Through the access like one of its own reads: a failure counts for
        its pauses and its stop (review 6, H1). Raises LocalWriteUnavailable
        without a request while the access cannot read for it.
        """
        from .icom_source import IcomTreeUnavailable

        source = self._source
        if source is None:
            raise LocalWriteUnavailable("The local access cannot read now")
        try:
            reply = await source.control_read(path)
        except IcomTreeUnavailable:
            raise LocalWriteUnavailable("The local access cannot read now") from None
        except IcomError as error:
            raise _error(path, error) from None
        return parse_resource(reply.document, path=path)

    async def put_resource_value(
        self, gateway_id: str, path: str, value: Any
    ) -> Resource | None:
        if not writable_locally(path):
            raise LocalWriteUnavailable("The gateway's own settings stay unchanged")
        client = self._client()
        self.stats.sent += 1
        started = monotonic()
        try:
            await client.write(path, value)
        except asyncio.CancelledError as error:
            _trace("POST", path, started, error=error)
            raise
        except IcomError as error:
            # X76: a failed connection counts for the pauses of the access.
            self._count(error, reading=False)
            converted = _error(path, error)
            _trace("POST", path, started, status=error.status, error=converted)
            if refusal_from(converted) is not None:
                # Only a refusal that changed nothing (HTTP 4xx except 401,
                # 408, 429 and 499); a request timeout (408) or a closed
                # request (499) leaves the outcome to the read-back (X64).
                self.stats.refused += 1
            else:
                key = error.problem.value
                self.stats.failed[key] = self.stats.failed.get(key, 0) + 1
            raise converted from None
        _trace("POST", path, started)
        return None

    def confirmed(self) -> None:
        self.stats.confirmed += 1

    def not_confirmed(self) -> None:
        self.stats.not_confirmed += 1


@dataclass(frozen=True, slots=True)
class WriteRoute:
    """P16c: the ways of one change, in order.

    ``local``: the local way of the plant's iCom access; ``local_first``:
    whether it is tried first; ``cloud``: whether the plant has a cloud way
    at all; ``reason``: why the first way was chosen (a fixed code).
    """

    local: IcomWriteClient
    local_first: bool
    reason: str
    cloud: bool = True

    def ways(self) -> tuple[IcomWriteClient | None, ...]:
        """The ways in order; None is the cloud. At most two, each once."""
        if not self.cloud:
            return (self.local,)
        return (self.local, None) if self.local_first else (None, self.local)


def failover_reason(error: BaseException, *, sent: bool) -> str | None:
    """Why the other way may take a change the first way failed, else None.

    Only when nothing can have arrived on the first way: the local access
    could not take it (nothing was sent), the connection could not be made
    or the sign-in failed before sending, the request was refused clearly
    (HTTP 4xx other than 408 and 499, a rate limit or a refused sign-in), or
    a reading before the request failed (``sent`` false: no request of the
    change went out). A refusal of the change itself (not writable, outside
    the limits, a guard changed, a lock) is no matter of the way, and an
    open outcome never passes the change on.
    """
    from .writes import WriteNotSent

    if isinstance(error, LocalWriteUnavailable):
        return FAILOVER_LOCAL_UNAVAILABLE
    if isinstance(error, WriteNotSent):
        return FAILOVER_SIGN_IN if error.sign_in else FAILOVER_CONNECT
    if isinstance(error, WriteRefused | ResourceError):
        return FAILOVER_REFUSED
    if isinstance(error, AuthenticationError):
        return FAILOVER_SIGN_IN
    if isinstance(error, RateLimited):
        return FAILOVER_RATE_LIMITED
    if not sent and isinstance(error, SourceStopped):
        return FAILOVER_CONNECT
    if not sent and isinstance(error, TransportError | ProtocolError):
        return (
            FAILOVER_CONNECT
            if getattr(error, "request_sent", None) is False
            else FAILOVER_READ
        )
    return None


def kept_reason(error: BaseException, *, sent: bool) -> str:
    """Why a failed first way was not passed on (``failover_reason`` None)."""
    from .writes import WriteBusy

    if sent and not isinstance(error, WriteValidationError | WriteBusy):
        return KEPT_OPEN_OUTCOME
    return KEPT_NOT_ELIGIBLE


def icom_binding(runtime: object, target_id: str) -> tuple[str, str] | None:
    """(binding ID, connection ID) of the target's local iCom access; the
    reads of the plant (icom_plant) and the writes find it the same way."""
    snapshot = getattr(runtime, "snapshot", None)
    if snapshot is None:
        return None
    for binding_id, binding in snapshot.bindings.items():
        if binding.target_id != target_id or binding.adapter != LOCAL_KIND:
            continue
        connection = snapshot.connections.get(binding.connection_id)
        if connection is not None and is_icom_connection(connection.to_data()):
            return binding_id, binding.connection_id
    return None


def _local_values(runtime: object, target_id: str) -> bool:
    """The target's option "local values for existing entities"; on for a
    system with an iCom access unless a choice was saved."""
    snapshot = getattr(runtime, "snapshot", None)
    return snapshot is not None and local_values_enabled(snapshot, target_id)


def write_route(
    runtime: object, target_id: str, *, cloud_down: bool, cloud: bool = True
) -> WriteRoute | None:
    """P16c: the ways of a change of the target now; None without an iCom
    access (every other plant writes through the cloud as before).

    ``cloud_down``: the cloud is known to be unusable now; ``cloud``: the
    plant has a cloud way (False for a system without a cloud account).
    """
    found = icom_binding(runtime, target_id)
    if found is None:
        return None
    binding_id, connection_id = found
    driver = getattr(runtime, "connection_driver", lambda _key: None)(connection_id)
    sources = getattr(driver, "sources", None)
    source = sources.get(binding_id) if isinstance(sources, dict) else None
    local = IcomWriteClient(source)
    if not cloud:
        local.mode = "local_only"
        return WriteRoute(local, True, FIRST_NO_CLOUD, cloud=False)
    ready = local.ready()
    if cloud_down:
        # Both ways down: the cloud refuses as before, without a request.
        reason = FIRST_CLOUD_DOWN if ready else FIRST_LOCAL_NOT_READY
        return WriteRoute(local, ready, reason)
    if not _local_values(runtime, target_id):
        return WriteRoute(local, False, FIRST_CLOUD_PREFERRED)
    if ready:
        return WriteRoute(local, True, FIRST_LOCAL_PREFERRED)
    return WriteRoute(local, False, FIRST_LOCAL_NOT_READY)
