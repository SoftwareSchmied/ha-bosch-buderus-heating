"""Bounded local GETs sharing gateway admission, pacing and durable pauses."""

from __future__ import annotations

import asyncio
import logging
import math
import socket
from collections import Counter, deque
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from time import monotonic
from types import SimpleNamespace
from typing import Self

import aiohttp
from yarl import URL

from . import local_transport as transport
from .local_api.catalog import ReadRequest, response_schema
from .local_api.decoder import decode_resource
from .local_api.errors import LocalResourceError
from .local_api.json import DEFAULT_LIMITS, JsonLimits
from .local_api.models import DataIssue, LocalObservation
from .local_budget import (
    MINIMUM_RETRY_SECONDS,
    BudgetDeferred,
    BudgetLease,
    LocalBudgetError,
    LocalReadBudget,
    ReadTrack,
    track_for,
)
from .local_credentials import validate_local_token
from .local_keepalive import ConnectionKind, ConnectionReuse, ReuseFailure
from .local_probe import ProbeContext, TransportFailure
from .local_transport import (
    CertificateBinding,
    FailureStage,
    PortRole,
    StaleLocalRequest,
)

DEFAULT_FAILURE_PAUSE = 60.0
# #186: a separate certificate inspection gets the time of a new connection;
# the read's deadline then allows for it and this margin (the one of the
# setup), and the request after it has the full time of a read again.
INSPECTION_MARGIN = transport.INSPECTION_MARGIN
# A resolved address list is used again for this long (O48). Every new
# resolution runs the address checks; a connection failure resolves anew.
RESOLVE_REUSE_SECONDS = 60.0
# Response times of the most recent reads kept for the diagnostics (O93).
RESPONSE_SAMPLES = 256
# T6: the phases of a read in the diagnostics: the connection set-up (address
# check, certificate inspection, a new TCP/TLS connection) until the request
# headers are sent, the wait for the response headers, and reading and
# decoding the body.
RESPONSE_PHASES = ("connection_setup", "gateway_wait", "body_and_decode")
# LAT01: the list of the controller signals, measured on its own.
SIGNAL_LIST = "/signals"
# T8: the budget manager closed, because Home Assistant stops.
BUDGET_CLOSED = "local_budget_closed"
# An answer the decoder could not handle; a path error of that path. Each
# path template and error type is reported as a warning once, for at most
# this many combinations.
DECODE_FAILED = "local_decode_failed"
DECODE_WARNINGS = 64
# P80 (#168): some gateways answer a path they do not support with a server
# error (5xx) instead of 404. A server error of a path that never gave a value
# (a search read) is therefore an error of that path only, unless the answer
# before it was a server error as well: two server errors in a row, whatever
# the paths, and every server error of a path that gave a value still pause
# the whole access. A path whose server error in this run paused only itself
# is known for it: its next server errors neither pause the access nor count
# towards two in a row (at most this many paths are remembered), so two such
# paths that are due together pause the access at most once. Such a path
# pauses only itself also when the gateway asks for a pause (503 with
# Retry-After): the next read, mostly of a path that gave a value, keeps that
# request. The diagnostics count server errors per path template, for at most
# this many templates (the rest under "other").
SERVER_ERROR_PATHS = 64
SERVER_ERROR_TEMPLATES = 32
# #186: the last failed connections kept for the diagnostics, with their stage.
FAILURE_CASES = 10
_LOGGER = logging.getLogger(__name__)


class _TracedSocket(socket.socket):
    """A socket that notes whether its TCP connection stood when it closed.

    #186: a read that fails before its request tells a TCP connection that
    never came up from a TLS handshake that did not complete, from the
    socket alone and without any further packet.
    """

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.tcp_seen: bool | None = None

    def _peer(self) -> bool:
        try:
            self.getpeername()
        except OSError:
            return False
        return True

    def tcp_connected(self) -> bool:
        """Whether the TCP connection stood (when it closed, if it did)."""
        if self.tcp_seen is not None:
            return self.tcp_seen
        return self.fileno() != -1 and self._peer()

    def close(self) -> None:
        if self.tcp_seen is None and self.fileno() != -1:
            self.tcp_seen = self._peer()
        super().close()


# The read whose new connection is being opened (a read runs in a task of its
# own, so the context belongs to that read only).
_CONNECTING: ContextVar[_Attempt | None] = ContextVar(
    "local_read_connecting", default=None
)


def _traced_socket(address: tuple[object, ...]) -> socket.socket:
    """The socket factory of the read sessions (aiohttp's address info)."""
    family, kind, protocol = address[0], address[1], address[2]
    sock = _TracedSocket(family=family, type=kind, proto=protocol)
    if (attempt := _CONNECTING.get()) is not None:
        attempt.socket = sock
    return sock


def _budget_problem(error: LocalBudgetError) -> str:
    """The fixed code a budget problem is reported with (T8)."""
    if str(error) == BUDGET_CLOSED:
        return BUDGET_CLOSED
    return "local_budget_storage_failed"


def _phase_times(samples: deque[float]) -> dict[str, object]:
    """Number, median, 95th percentile and maximum in milliseconds."""
    ordered = sorted(samples)
    result: dict[str, object] = {"samples": len(ordered)}
    if ordered:
        result |= {
            "median_ms": round(ordered[(len(ordered) - 1) // 2], 1),
            "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 1),
            "maximum_ms": round(ordered[-1], 1),
        }
    return result


class ReadState(StrEnum):
    SUCCESS = "success"
    PATH_ERROR = "path_error"
    ACCESS_ERROR = "access_error"
    DEFERRED = "deferred"


class ReadProblem(StrEnum):
    BUSY = "busy"
    PAUSED = "paused"
    AUTH_REQUIRED = "auth_required"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    NOT_ACCEPTABLE = "not_acceptable"
    # 409: the gateway knows the path but its function is switched off (for
    # example the tariff feature); not an error of the access.
    CONFLICT = "conflict"
    RATE_LIMITED = "rate_limited"
    SERVICE_UNAVAILABLE = "service_unavailable"
    HTTP_ERROR = "http_error"
    # A kept connection was closed before any answer (G4): read again later.
    REUSED_CONNECTION_CLOSED = "reused_connection_closed"
    # X75: a kept connection broke off within the answer: read again at once
    # over a new connection, the value read before stays.
    REUSED_CONNECTION_CUT = "reused_connection_cut"


@dataclass(frozen=True, slots=True)
class LocalReadLimits:
    """Transport bounds, separate from future polling and history policies.

    #186: like the vendor apps, a read has ``timeout`` seconds in all (10)
    and a new connection, its TCP connection and TLS handshake, ``connect``
    seconds of them (6); formerly 5 seconds in all, which a slow handshake
    on a weak Wi-Fi link exceeded. A separate certificate inspection has the
    time of a new connection.
    """

    # The same values as the setup (local_transport), one source for both.
    timeout: float = transport.REQUEST_TIMEOUT
    json: JsonLimits = DEFAULT_LIMITS
    connect: float = transport.CONNECT_TIMEOUT

    def __post_init__(self) -> None:
        values = (self.timeout, self.connect)
        if any(
            type(value) not in {int, float} or not math.isfinite(value) or value <= 0
            for value in values
        ) or not isinstance(self.json, JsonLimits):
            raise ValueError("invalid_local_read_limits")

    @property
    def connect_seconds(self) -> float:
        """The time of a new connection, never more than that of the read."""
        return min(self.connect, self.timeout)


DEFAULT_READ_LIMITS = LocalReadLimits()


@dataclass(frozen=True, slots=True)
class ReadMetrics:
    calls: int = 0
    tls_inspections: int = 0
    http_requests: int = 0
    http_responses: int = 0
    successes: int = 0
    deferred: int = 0


@dataclass(frozen=True, slots=True)
class ReadResult:
    request: ReadRequest = field(repr=False)
    state: ReadState
    status: int | None = None
    problem: str | None = None
    observation: LocalObservation | None = field(default=None, repr=False)
    http_requests: int = 0
    retry_after_seconds: float | None = None
    response_bytes: int = 0
    # #186: the answer broke off within its body (not an answer of another
    # form, which is the same problem code).
    broke_off: bool = False

    @property
    def stop_access(self) -> bool:
        return self.state in {ReadState.ACCESS_ERROR, ReadState.DEFERRED}


def _failure_class(result: ReadResult) -> str | None:
    """The class of a failed read for the diagnostics; None for a success."""
    if result.state is ReadState.SUCCESS:
        return None
    problem, status = result.problem, result.status
    if problem == TransportFailure.TIMEOUT:
        return "timeout"
    if problem in {TransportFailure.TLS, TransportFailure.TLS_CHANGED}:
        return "tls"
    if status == 404:
        return "not_found"
    if status is not None and 400 <= status < 500:
        return "http_4xx"
    if status is not None and status >= 500:
        return "http_5xx"
    if problem in {
        TransportFailure.CONNECT,
        TransportFailure.DNS,
        TransportFailure.INTERFACE,
    }:
        return "connection"
    return "other"


def _stage(attempt: _Attempt, problem: str, stage: FailureStage | None) -> FailureStage:
    """Where a read failed (#186), from what it had reached."""
    if problem == TransportFailure.TLS_CHANGED:
        return FailureStage.CERTIFICATE
    if attempt.inspecting is not None:
        return stage or attempt.inspecting
    if attempt.status is not None:
        return FailureStage.RESPONSE
    if attempt.headers or attempt.connected:
        return (
            FailureStage.REQUEST_TIMEOUT
            if problem == TransportFailure.TIMEOUT
            else FailureStage.RESPONSE
        )
    if problem == TransportFailure.TLS or (
        attempt.socket is not None and attempt.socket.tcp_connected()
    ):
        return FailureStage.TLS_HANDSHAKE
    return FailureStage.TCP_CONNECT


@dataclass(slots=True)
class _Attempt:
    lease: BudgetLease
    headers: int = 0
    status: int | None = None
    # Whether the request went over a new or a kept connection (G4).
    connection: ConnectionKind | None = None
    # How long the request waited for the spacing between request headers;
    # our own wait, never part of a response time (T1).
    paced: float = 0.0
    # T6: when the request headers were sent, the response headers received
    # and the read was complete (body read and decoded, or the error answer
    # closed), all monotonic.
    sent: float | None = None
    answered: float | None = None
    done: float | None = None
    # P80: the path never gave a value (a search read), and whether the
    # answer before this one was a server error.
    unconfirmed: bool = False
    after_server_error: bool = False
    # #186: the deadline of the read, moved for a certificate inspection;
    # whether the read went to the only address of the endpoint, inspected
    # before (then a timeout keeps it).
    limit: asyncio.Timeout | None = None
    sole_peer: bool = False
    # #186: the stage of a failure: whether the certificate inspection runs
    # and its step, whether a new connection completed, the socket of a new
    # connection and when the read began (loop time).
    inspecting: FailureStage | None = None
    connected: bool = False
    socket: _TracedSocket | None = None
    begun: float = 0.0


class LocalReadClient:
    """Own a credentialed session with explicit full-leaf certificate binding."""

    def __init__(
        self,
        context: ProbeContext,
        token: str,
        binding: CertificateBinding,
        *,
        budget: LocalReadBudget,
        is_current: Callable[[], bool],
        limits: LocalReadLimits = DEFAULT_READ_LIMITS,
    ) -> None:
        if binding.context != context:
            raise StaleLocalRequest()
        if binding.role != PortRole.RESOURCES:
            raise ValueError("resource_certificate_binding_required")
        budget.check_scope(context)
        self._token = validate_local_token(token)
        self._context = context
        self._binding = binding
        self._budget = budget
        self._is_current = is_current
        self._limits = limits
        # One pin object per client: aiohttp keeps connections per ``ssl``
        # argument, so only connections checked against it are used again.
        self._pin = aiohttp.Fingerprint(binding.sha256)
        # The kept-alive session, and the one opening a connection per read
        # while the gateway does not keep connections reliably (G4).
        self._session: aiohttp.ClientSession | None = None
        self._fallback_session: aiohttp.ClientSession | None = None
        self._reuse = ConnectionReuse()
        self._active: set[asyncio.Task[ReadResult]] = set()
        self._close_task: asyncio.Task[None] | None = None
        self._closed = False
        self._halted: str | None = None
        # The last inspected peer whose certificate matched the binding.
        self._peer: str | None = None
        # The endpoint's checked addresses and when they were resolved.
        self._resolved: tuple[tuple[str, ...], float] | None = None
        self._metrics = ReadMetrics()
        self._durations: deque[float] = deque(maxlen=RESPONSE_SAMPLES)
        # T6: the same reads split into their phases (milliseconds).
        self._phases: dict[str, deque[float]] = {
            phase: deque(maxlen=RESPONSE_SAMPLES) for phase in RESPONSE_PHASES
        }
        # LAT01: the gateway times per read track, and those of the signal
        # list on their own (milliseconds).
        self._gateway_by_track: dict[ReadTrack, deque[float]] = {
            track: deque(maxlen=RESPONSE_SAMPLES) for track in ReadTrack
        }
        self._signal_list: deque[float] = deque(maxlen=RESPONSE_SAMPLES)
        self._failure_classes: Counter[str] = Counter()
        self._deferred_reasons: Counter[str] = Counter()
        # Readings of a value the pinned schema does not list yet.
        self._undeclared_values = 0
        # Path templates and error types already reported as a warning.
        self._decode_warned: set[tuple[str, str]] = set()
        # P80: whether the last answer of the gateway was a server error, and
        # the server errors per path template (no IDs, no values).
        self._server_error_last = False
        self._server_errors: Counter[str] = Counter()
        # P80: paths without a value so far that answered a server error.
        self._server_error_paths: set[str] = set()
        # RV5: the path whose server error paused the reads last; its next
        # server error is no second one in a row of other paths.
        self._paused_by: str | None = None
        # #186: failed connections per stage and the last ones with their
        # time (fixed codes, no address, no value).
        self._stages: Counter[str] = Counter()
        self._failure_cases: deque[dict[str, object]] = deque(maxlen=FAILURE_CASES)

    @property
    def metrics(self) -> ReadMetrics:
        return self._metrics

    def health(self) -> dict[str, object]:
        """Failure classes, response times and deferral reasons (O93).

        Fixed codes, durations and path templates only: no addresses, IDs or
        values.
        """
        durations = sorted(self._durations)
        times: dict[str, object] = {"samples": len(durations)}
        if durations:
            times |= {
                "average_ms": round(sum(durations) / len(durations), 1),
                "p95_ms": round(durations[math.ceil(0.95 * len(durations)) - 1], 1),
                "maximum_ms": round(durations[-1], 1),
            }
        return {
            "failures_by_class": dict(sorted(self._failure_classes.items())),
            "response_times": times,
            "response_phases": {
                phase: _phase_times(samples) for phase, samples in self._phases.items()
            },
            # LAT01: the gateway time per read track and of the signal list.
            "gateway_wait_by_track": {
                track.value: _phase_times(samples)
                for track, samples in self._gateway_by_track.items()
            },
            "signal_list_gateway_wait": _phase_times(self._signal_list),
            "deferred_reasons": dict(sorted(self._deferred_reasons.items())),
            # #186: where failed connections failed, and the last cases.
            "failure_stages": dict(sorted(self._stages.items())),
            "recent_failures": list(self._failure_cases),
            **(
                {"undeclared_values": self._undeclared_values}
                if self._undeclared_values
                else {}
            ),
            **(
                {"server_errors_by_template": dict(sorted(self._server_errors.items()))}
                if self._server_errors
                else {}
            ),
        }

    def connection_reuse(self) -> dict[str, object]:
        """Keep-alive counts and fallback state (G4, O56), fixed codes only."""
        return self._reuse.diagnostics(self._metrics.tls_inspections)

    def _record(self, result: ReadResult, started: float, attempt: _Attempt) -> None:
        if result.state is ReadState.DEFERRED:
            self._deferred_reasons[str(result.problem or "unknown")] += 1
            return
        # T8: one definition of the response time everywhere: from the start
        # of the read until it is complete, without our own wait for the
        # header spacing and without saving a pause afterwards.
        end = attempt.done if attempt.done is not None else monotonic()
        total = max(0.0, end - started - attempt.paced)
        if result.http_requests:
            duration = total * 1000
            self._durations.append(duration)
            if attempt.connection is not None and attempt.status is not None:
                self._reuse.timed(attempt.connection, duration)
        gateway = None
        if attempt.sent is not None and attempt.answered is not None:
            gateway = max(0.0, attempt.answered - attempt.sent)
            setup = max(0.0, attempt.sent - started - attempt.paced)
            self._phases["connection_setup"].append(setup * 1000)
            self._phases["gateway_wait"].append(gateway * 1000)
            self._gateway_by_track[attempt.lease.track or ReadTrack.DATA_POINTS].append(
                gateway * 1000
            )
            if result.request.path == SIGNAL_LIST:
                self._signal_list.append(gateway * 1000)
            if attempt.done is not None:
                body = max(0.0, attempt.done - attempt.answered)
                self._phases["body_and_decode"].append(body * 1000)
        if (failure := _failure_class(result)) is not None:
            self._failure_classes[failure] += 1
        # The latency brake (T1, T6, T7). A timeout on a kept connection is
        # most likely a connection the gateway dropped: it only counts for the
        # keep-alive fallback. Answers add their gateway time only, so the
        # connection set-up (also a TLS handshake in the fallback), the body,
        # decoding and other work of Home Assistant never slow the reads.
        # LAT01: the brake holds for both tracks; a gateway time counts for the
        # track of the read only.
        if result.problem == TransportFailure.TIMEOUT and attempt.status != 408:
            if attempt.connection is not ConnectionKind.REUSED:
                self._budget.brake("timeout")
        elif attempt.status is not None and attempt.status >= 500:
            self._budget.brake("server_error")
        elif gateway is not None:
            self._budget.observe(
                gateway, track=attempt.lease.track or ReadTrack.DATA_POINTS
            )

    def _decode_failed(self, request: ReadRequest, error: Exception) -> None:
        """Report an undecodable answer once per path template and error
        type: the template and the type only, never a value."""
        key = (request.definition.template, type(error).__name__)
        if key not in self._decode_warned and len(self._decode_warned) < (
            DECODE_WARNINGS
        ):
            self._decode_warned.add(key)
            _LOGGER.warning(
                "A local answer of %s could not be decoded (%s); the value "
                "stays unavailable until a readable answer",
                *key,
            )
        # The details only at debug level: an error text can quote the value.
        _LOGGER.debug(
            "A local answer of %s could not be decoded (%s)", *key, exc_info=error
        )

    def _count(self, **increments: int) -> None:
        self._metrics = replace(
            self._metrics,
            **{
                key: getattr(self._metrics, key) + value
                for key, value in increments.items()
            },
        )

    def _current(self) -> None:
        if self._closed:
            raise StaleLocalRequest()
        transport._current(self._is_current)

    async def _headers_sent(
        self,
        session: aiohttp.ClientSession,
        trace: SimpleNamespace,
        params: aiohttp.TraceRequestHeadersSentParams,
    ) -> None:
        self._current()
        attempt = trace.trace_request_ctx
        assert isinstance(attempt, _Attempt)
        if attempt.headers:
            raise transport._RepeatBlocked()
        waiting = monotonic()
        await self._budget.start_http(
            attempt.lease, lambda: not self._closed and self._is_current()
        )
        attempt.sent = monotonic()
        attempt.paced += attempt.sent - waiting
        attempt.headers += 1
        self._count(http_requests=1)

    async def _connection_created(
        self,
        session: aiohttp.ClientSession,
        trace: SimpleNamespace,
        params: aiohttp.TraceConnectionCreateStartParams,
    ) -> None:
        self._connected(trace, ConnectionKind.NEW)

    async def _connection_reused(
        self,
        session: aiohttp.ClientSession,
        trace: SimpleNamespace,
        params: aiohttp.TraceConnectionReuseconnParams,
    ) -> None:
        self._connected(trace, ConnectionKind.REUSED)

    def _connected(self, trace: SimpleNamespace, kind: ConnectionKind) -> None:
        attempt = trace.trace_request_ctx
        assert isinstance(attempt, _Attempt)
        attempt.connection = kind
        attempt.connected = kind is ConnectionKind.REUSED
        self._reuse.connected(kind)

    async def _connection_ready(
        self,
        session: aiohttp.ClientSession,
        trace: SimpleNamespace,
        params: aiohttp.TraceConnectionCreateEndParams,
    ) -> None:
        attempt = trace.trace_request_ctx
        assert isinstance(attempt, _Attempt)
        attempt.connected = True

    def _get_session(self, keep_alive: bool = True) -> aiohttp.ClientSession:
        session = self._session if keep_alive else self._fallback_session
        if session is None:
            trace = aiohttp.TraceConfig()
            trace.on_request_headers_sent.append(self._headers_sent)
            trace.on_connection_create_start.append(self._connection_created)
            trace.on_connection_reuseconn.append(self._connection_reused)
            trace.on_connection_create_end.append(self._connection_ready)
            session = transport.create_local_session(
                trace_configs=[trace],
                maximum_connections=2,
                keep_alive=keep_alive,
                socket_factory=_traced_socket,
            )
            if keep_alive:
                self._session = session
            else:
                self._fallback_session = session
        return session

    async def _access_error(
        self,
        request: ReadRequest,
        attempt: _Attempt,
        problem: str,
        delay: float | None = None,
    ) -> ReadResult:
        if problem not in {ReadProblem.RATE_LIMITED, ReadProblem.SERVICE_UNAVAILABLE}:
            # The next read resolves the address again. It inspects the
            # certificate again (another address, a restarted gateway) unless
            # the gateway did not answer in time or refused the connection at
            # its only address and still has that address (#186): the request
            # pins the same full-certificate SHA-256 before it sends anything,
            # so the inspection would only add a handshake on a weak link. An
            # endpoint with several addresses inspects again, so that another
            # address can answer. An answered request keeps the peer.
            if not (
                problem in {TransportFailure.TIMEOUT, TransportFailure.CONNECT}
                and attempt.sole_peer
            ):
                self._peer = None
            self._resolved = None
        if problem in {ReadProblem.AUTH_REQUIRED, TransportFailure.TLS_CHANGED}:
            self._halted = problem
        else:
            await self._budget.pause(
                DEFAULT_FAILURE_PAUSE if delay is None else delay,
                problem
                if problem
                in {ReadProblem.RATE_LIMITED, ReadProblem.SERVICE_UNAVAILABLE}
                else "connection",
            )
        return ReadResult(
            request,
            ReadState.ACCESS_ERROR,
            attempt.status,
            problem,
            http_requests=attempt.headers,
            retry_after_seconds=self._budget.remaining_seconds,
        )

    async def _http_error(
        self, request: ReadRequest, attempt: _Attempt, delay: float | None
    ) -> ReadResult:
        status = attempt.status
        assert status is not None
        if status == 401:
            return await self._access_error(request, attempt, ReadProblem.AUTH_REQUIRED)
        if status == 429:
            return await self._access_error(
                request, attempt, ReadProblem.RATE_LIMITED, delay
            )
        if status >= 500:
            template = request.definition.template
            if (
                template not in self._server_errors
                and len(self._server_errors) >= SERVER_ERROR_TEMPLATES
            ):
                template = "other"
            self._server_errors[template] += 1
            known = request.target in self._server_error_paths
            if attempt.unconfirmed and (known or not attempt.after_server_error):
                # P80: a path that never gave a value: no pause of the access.
                # The latency brake still widens the spacing (``_record``).
                if not known and len(self._server_error_paths) < SERVER_ERROR_PATHS:
                    self._server_error_paths.add(request.target)
                _LOGGER.debug(
                    "Local server error %s for %s, a path without a value so "
                    "far: only this path waits",
                    status,
                    request.definition.template,
                )
                return ReadResult(
                    request,
                    ReadState.PATH_ERROR,
                    status,
                    ReadProblem.SERVICE_UNAVAILABLE,
                    http_requests=attempt.headers,
                )
            _LOGGER.debug(
                "Local server error %s for %s; the local reads pause",
                status,
                request.definition.template,
            )
            self._paused_by = request.target
            return await self._access_error(
                request, attempt, ReadProblem.SERVICE_UNAVAILABLE, delay
            )
        if status == 408:
            # X75: "request timeout" (a server closing an idle kept connection)
            # is no answer in time, like a timeout: the value read before stays
            # and it counts against the kept connection.
            self._reuse_failed(attempt, ReuseFailure.TIMEOUT)
            return ReadResult(
                request,
                ReadState.PATH_ERROR,
                status,
                TransportFailure.TIMEOUT,
                http_requests=attempt.headers,
            )
        problem = {
            403: ReadProblem.FORBIDDEN,
            404: ReadProblem.NOT_FOUND,
            406: ReadProblem.NOT_ACCEPTABLE,
            409: ReadProblem.CONFLICT,
        }.get(status, ReadProblem.HTTP_ERROR)
        if 300 <= status < 400:
            return ReadResult(
                request,
                ReadState.PATH_ERROR,
                status,
                TransportFailure.REDIRECT,
                http_requests=attempt.headers,
            )
        return ReadResult(
            request,
            ReadState.PATH_ERROR,
            status,
            problem,
            http_requests=attempt.headers,
        )

    async def _peer_for(self, attempt: _Attempt) -> str:
        """The address to read from, inspected only when it is not known yet.

        The address checks run for every read. The separate certificate
        inspection is skipped while the inspected peer is still one of the
        endpoint's addresses: the request pins the same SHA-256 fingerprint,
        and aiohttp compares it right after the handshake, before any request
        line or header (and so the token) is written. A mismatch is reported
        as a changed certificate, as the inspection would.
        """

        def is_current() -> bool:
            return not self._closed and self._is_current()

        peer = self._peer
        if peer is not None:
            transport._current(is_current)
            peers = await self._resolve()
            await self._budget.bind_peers(peers)
            self._budget.check_lease(attempt.lease)
            if peer in peers:
                attempt.sole_peer = peers == (peer,)
                return peer
            self._peer = None
            self._resolved = None
        self._count(tls_inspections=1)
        # #186: the inspection has the time of a new connection (formerly two
        # seconds, which a slow handshake on a weak link exceeded); the
        # request after it then has the full time of a read again.
        self._extend(attempt, INSPECTION_MARGIN, self._limits.connect_seconds)
        attempt.inspecting = FailureStage.TCP_CONNECT

        def step(stage: FailureStage) -> None:
            attempt.inspecting = stage

        observation = await transport._inspect(
            self._context,
            PortRole.RESOURCES,
            is_current,
            self._binding.sha256,
            budget=self._budget,
            lease=attempt.lease,
            shared_seconds=self._limits.connect_seconds,
            stage=step,
        )
        attempt.inspecting = None
        self._extend(attempt)
        self._peer = observation.peer
        # #186: the addresses of the inspection, no further resolution.
        attempt.sole_peer = observation.peers == (observation.peer,)
        return observation.peer

    def _extend(
        self, attempt: _Attempt, margin: float = 0.0, seconds: float | None = None
    ) -> None:
        """Give the read ``seconds`` (by default the time of a read) and
        ``margin`` from now on."""
        if attempt.limit is not None:
            attempt.limit.reschedule(
                asyncio.get_running_loop().time()
                + (self._limits.timeout if seconds is None else seconds)
                + margin
            )

    async def _resolve(self) -> tuple[str, ...]:
        """The endpoint's checked addresses, resolved at most once a minute."""
        resolved = self._resolved
        now = monotonic()
        if resolved is not None and 0 <= now - resolved[1] < RESOLVE_REUSE_SECONDS:
            return resolved[0]
        peers = await transport._resolve(self._context.endpoint)
        self._resolved = (peers, now)
        return peers

    async def _get(self, request: ReadRequest, attempt: _Attempt) -> ReadResult:
        peer = await self._peer_for(attempt)
        self._current()
        origin = URL.build(scheme="https", host=peer, port=PortRole.RESOURCES.port)
        url = URL(str(origin) + request.target, encoded=True)
        keep_alive = self._reuse.keep_alive
        # #186: a new connection's socket belongs to this read.
        _CONNECTING.set(attempt)
        async with self._get_session(keep_alive).get(
            url,
            ssl=self._pin,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept-Encoding": "identity",
            },
            server_hostname=self._context.endpoint.host.partition("%")[0],
            allow_redirects=False,
            # #186: a new connection (TCP and TLS) has its own, shorter time.
            timeout=aiohttp.ClientTimeout(
                total=self._limits.timeout, connect=self._limits.connect_seconds
            ),
            middlewares=(
                transport.single_attempt(
                    lambda: not self._closed and self._is_current()
                ),
            ),
            trace_request_ctx=attempt,
        ) as response:
            attempt.answered = monotonic()
            attempt.status = response.status
            # RV5: the path that paused the reads ends their series for itself:
            # its own next server error (after the pause) is an error of this
            # path; one of any other path still pauses, as P80 wants for an
            # overloaded gateway.
            attempt.after_server_error = (
                self._server_error_last and request.target != self._paused_by
            )
            if request.target == self._paused_by:
                # Only its next answer after the pause.
                self._paused_by = None
            if not (
                response.status >= 500
                and attempt.unconfirmed
                and request.target in self._server_error_paths
            ):
                # P80: a server error of a path known for it counts neither
                # way; any other answer starts or ends a series.
                self._server_error_last = response.status >= 500
            self._count(http_responses=1)
            if keep_alive:
                self._reuse.answered(
                    closes="close" in response.headers.get("Connection", "").lower()
                )
            delay = (
                transport._retry_after(response.headers.get("Retry-After"))
                if response.status in {429, 503}
                else None
            )
            if response.status != 200:
                # Without reading the error body. aiohttp has already kept the
                # connection when the answer was complete; any other is closed.
                response.close()
                attempt.done = monotonic()
                result = await self._http_error(request, attempt, delay)
                # Preserve an already observed gateway pause even after a change.
                self._current()
                return result
            self._current()
            body = await transport.read_response_body(
                response,
                self._limits.json.bytes,
                lambda: not self._closed and self._is_current(),
            )
        self._current()
        try:
            observation = decode_resource(
                request,
                body,
                context=self._context.identity,
                observed_at=datetime.now(UTC),
                observed_monotonic=monotonic(),
                limits=self._limits.json,
            )
        except LocalResourceError:
            raise
        except (ValueError, KeyError, TypeError) as error:
            # An answer the schema accepts but the decoder cannot handle (for
            # example a new firmware): a problem of this path only, never a
            # pause of every local read.
            attempt.done = monotonic()
            self._decode_failed(request, error)
            return ReadResult(
                request,
                ReadState.PATH_ERROR,
                attempt.status,
                DECODE_FAILED,
                http_requests=attempt.headers,
            )
        attempt.done = monotonic()
        if DataIssue.UNDECLARED_VALUE in getattr(observation.data, "issues", ()):
            self._undeclared_values += 1
        await asyncio.sleep(0)  # Deliver cancellation/expiry before publishing.
        self._current()
        return ReadResult(
            request,
            ReadState.SUCCESS,
            200,
            observation=observation,
            http_requests=attempt.headers,
            response_bytes=len(body),
        )

    async def read(
        self, request: ReadRequest, *, unconfirmed: bool = False, borrow: bool = False
    ) -> ReadResult:
        """Read once or report deferral immediately. Never queue or retry here.

        ``unconfirmed``: the path never gave a value (a search read of the
        polling service); a single server error is then an error of this path
        only (P80). ``borrow``: the polling service knows the signal track has
        no work; a data point read may then use its slot (LAT01).
        """
        self._current()
        self._count(calls=1)
        response_schema(request)  # Validate the complete request before any I/O.
        if self._halted is not None:
            return ReadResult(request, ReadState.ACCESS_ERROR, problem=self._halted)
        # LAT01: a signal waits only for the previous signal, any other
        # reading only for the previous one of its own track.
        track = track_for(request.definition.template)
        busy = self._budget.busy_for(track, borrow=borrow)
        try:
            lease = self._budget.claim(track=track, borrow=borrow)
        except BudgetDeferred:
            lease = None
        except LocalBudgetError as error:
            return ReadResult(
                request, ReadState.ACCESS_ERROR, problem=_budget_problem(error)
            )
        if lease is None:
            self._count(deferred=1)
            problem = ReadProblem.BUSY if busy else ReadProblem.PAUSED
            self._deferred_reasons[problem.value] += 1
            return ReadResult(
                request,
                ReadState.DEFERRED,
                problem=problem,
                retry_after_seconds=max(
                    MINIMUM_RETRY_SECONDS, self._budget.remaining_for(track)
                ),
            )
        if self._active:
            self._reuse.overlapping()
        task = asyncio.create_task(self._execute(request, lease, unconfirmed))
        self._active.add(task)
        task.add_done_callback(lambda done: self._finished(done, lease))
        return await task

    def _finished(self, task: asyncio.Task[ReadResult], lease: BudgetLease) -> None:
        self._active.discard(task)
        self._budget.release(lease)

    async def _execute(
        self, request: ReadRequest, lease: BudgetLease, unconfirmed: bool = False
    ) -> ReadResult:
        started = monotonic()
        attempt = _Attempt(lease, unconfirmed=unconfirmed)
        result = await self._execute_counted(request, attempt)
        self._record(result, started, attempt)
        return result

    def _reuse_failed(self, attempt: _Attempt, failure: ReuseFailure) -> bool:
        """Count a failure of a kept connection; True when it was one."""
        if attempt.connection is not ConnectionKind.REUSED:
            return False
        self._reuse.failed(failure)
        return True

    async def _execute_counted(
        self, request: ReadRequest, attempt: _Attempt
    ) -> ReadResult:
        try:
            return await self._execute_admitted(request, attempt)
        except BudgetDeferred as error:
            self._count(deferred=1)
            return ReadResult(
                request,
                ReadState.DEFERRED,
                attempt.status,
                problem=ReadProblem.PAUSED,
                http_requests=attempt.headers,
                retry_after_seconds=error.seconds,
            )
        except LocalBudgetError as error:
            return ReadResult(
                request,
                ReadState.ACCESS_ERROR,
                attempt.status,
                problem=_budget_problem(error),
                http_requests=attempt.headers,
            )

    async def _execute_admitted(
        self, request: ReadRequest, attempt: _Attempt
    ) -> ReadResult:
        attempt.begun = asyncio.get_running_loop().time()
        deadline = attempt.begun + self._limits.timeout
        try:
            async with asyncio.timeout_at(deadline) as limit:
                attempt.limit = limit
                try:
                    result = await self._get(request, attempt)
                    if result.state is ReadState.SUCCESS:
                        if asyncio.get_running_loop().time() >= (
                            limit.when() or deadline
                        ):
                            raise TimeoutError
                        self._count(successes=1)
                    return result
                except LocalResourceError as error:
                    self._current()
                    return ReadResult(
                        request,
                        ReadState.PATH_ERROR,
                        attempt.status,
                        error.problem,
                        http_requests=attempt.headers,
                    )
        except transport.LocalTransportError as error:
            self._current()
            if error.failure in {
                TransportFailure.BODY_TOO_LARGE,
                TransportFailure.INVALID_RESPONSE,
            }:
                return ReadResult(
                    request,
                    ReadState.PATH_ERROR,
                    attempt.status,
                    error.failure,
                    http_requests=attempt.headers,
                )
            self._failed(request, attempt, error.failure, error.stage)
            return await self._access_error(request, attempt, error.failure)
        except aiohttp.ServerFingerprintMismatch:
            self._current()
            self._failed(request, attempt, TransportFailure.TLS_CHANGED)
            return await self._access_error(
                request, attempt, TransportFailure.TLS_CHANGED
            )
        except aiohttp.ClientConnectorCertificateError, aiohttp.ClientConnectorSSLError:
            self._current()
            self._failed(request, attempt, TransportFailure.TLS)
            return await self._access_error(request, attempt, TransportFailure.TLS)
        except TimeoutError, aiohttp.ServerTimeoutError:
            self._current()
            self._failed(request, attempt, TransportFailure.TIMEOUT)
            if attempt.status is None:
                # Only no answer in time says something about a kept
                # connection; a slow body or an answer complete just after
                # the deadline (a busy Home Assistant) does not.
                self._reuse_failed(attempt, ReuseFailure.TIMEOUT)
            if attempt.headers:
                return ReadResult(
                    request,
                    ReadState.PATH_ERROR,
                    attempt.status,
                    TransportFailure.TIMEOUT,
                    http_requests=attempt.headers,
                )
            return await self._access_error(request, attempt, TransportFailure.TIMEOUT)
        except aiohttp.ClientPayloadError:
            self._current()
            if self._reuse_failed(attempt, ReuseFailure.INVALID_RESPONSE):
                # X75: a kept connection that broke off within the answer is
                # a failure of that connection, not of the data: like one
                # closed before the answer, the read is due again at once
                # over a new connection and the value read before stays.
                self._count(deferred=1)
                return ReadResult(
                    request,
                    ReadState.DEFERRED,
                    problem=ReadProblem.REUSED_CONNECTION_CUT,
                    http_requests=attempt.headers,
                    retry_after_seconds=MINIMUM_RETRY_SECONDS,
                )
            self._failed(request, attempt, TransportFailure.INVALID_RESPONSE)
            return ReadResult(
                request,
                ReadState.PATH_ERROR,
                attempt.status,
                TransportFailure.INVALID_RESPONSE,
                http_requests=attempt.headers,
                broke_off=True,
            )
        except aiohttp.ClientError, OSError, transport._RepeatBlocked:
            self._current()
            if (
                self._reuse_failed(attempt, ReuseFailure.CLOSED)
                and attempt.status is None
            ):
                # A kept connection the gateway closed or reset before any
                # answer: no sign of an unavailable gateway, so no pause and
                # no new certificate inspection. The read is not repeated
                # here; it is due again at once and opens a new connection.
                self._count(deferred=1)
                return ReadResult(
                    request,
                    ReadState.DEFERRED,
                    problem=ReadProblem.REUSED_CONNECTION_CLOSED,
                    http_requests=attempt.headers,
                    retry_after_seconds=MINIMUM_RETRY_SECONDS,
                )
            self._failed(request, attempt, TransportFailure.CONNECT)
            return await self._access_error(request, attempt, TransportFailure.CONNECT)

    def _failed(
        self,
        request: ReadRequest,
        attempt: _Attempt,
        problem: str,
        stage: FailureStage | None = None,
    ) -> None:
        """Count where a connection failed and keep the case (#186).

        Fixed codes, the time and the duration only; logged at debug level
        with the path template (never an ID, address or value).
        """
        found = _stage(attempt, problem, stage)
        self._stages[found.value] += 1
        if (
            found in {FailureStage.TCP_CONNECT, FailureStage.TLS_HANDSHAKE}
            and problem in {TransportFailure.TIMEOUT, TransportFailure.CONNECT}
            and attempt.connection is not ConnectionKind.REUSED
        ):
            # #186: a new connection failed: a weak link, not keep-alive.
            self._reuse.link_failed()
        elapsed = asyncio.get_running_loop().time() - attempt.begun
        case: dict[str, object] = {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "stage": found.value,
            "failure": str(problem),
            "connection": attempt.connection.value
            if attempt.connection is not None
            else None,
            "inspection": attempt.inspecting is not None,
            "after_ms": round(max(0.0, elapsed) * 1000),
        }
        self._failure_cases.append(case)
        _LOGGER.debug(
            "Local read of %s failed at stage %s (%s) after %d ms%s",
            request.definition.template,
            found.value,
            problem,
            case["after_ms"],
            " in the certificate inspection" if case["inspection"] else "",
        )

    async def __aenter__(self) -> Self:
        self._current()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()

    async def _close(self) -> None:
        tasks = tuple(self._active)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.gather(
                *(
                    session.close()
                    for session in (self._session, self._fallback_session)
                    if session is not None
                )
            )
        finally:
            self._token = ""

    async def close(self) -> None:
        self._closed = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
            self._close_task.add_done_callback(
                lambda task: task.exception() if not task.cancelled() else None
            )
        await asyncio.shield(self._close_task)
