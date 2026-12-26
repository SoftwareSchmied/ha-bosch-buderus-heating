"""The app cloud's transport: the shared cloud transport with the app's rules.

The rules of the app (PointT) are its status table, the retries of reads,
the account brake (``RateLimitBackoff``) and the access token as a bearer
header. The context of a write transaction (its send window, the trace of
its requests and the yield of a polling cycle to a waiting write) lives here
as well and is handed to the shared transport as its request scope.
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from time import monotonic, time
from typing import Any

import aiohttp

from ..cloud_http import (
    CloudHttpTransport,
    HttpErrorFactory,
    SecretValue,
    TransportRules,
    is_read_request,
    raise_http_error,
)
from .const import (
    DEFAULT_CONCURRENCY,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_USER_AGENT,
    POINTT_BASE_URL,
    READ_TOTAL_TIMEOUT,
    WRITE_TOTAL_TIMEOUT,
)
from .exceptions import (
    AccessTokenRejected,
    PointTError,
    RateLimited,
    ResourceError,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
    ServerTimeout,
)
from .metrics import RequestMetrics
from .models import JsonValue
from .redaction import diagnostic_resource_path
from .retry_after import (
    MAX_CLOUD_PAUSE_SECONDS,
    bounded_cloud_pause,
    parse_retry_after,
)

_LOGGER = logging.getLogger(__name__)

# The status table of the app (see HttpErrorFactory in cloud_http). A new
# status is one more line here; a new error goes at the end of exceptions.py.


def _resource_error(
    error: Callable[[str, int], ResourceError],
) -> HttpErrorFactory:
    """The error of one resource: its path and the status."""

    def build(status: int, headers: Mapping[str, str], path: str) -> PointTError:
        return error(path, status)

    return build


def _access_token_rejected(
    status: int, headers: Mapping[str, str], path: str
) -> PointTError:
    return AccessTokenRejected("PointT access token was rejected")


def _rate_limited(status: int, headers: Mapping[str, str], path: str) -> PointTError:
    return RateLimited(parse_retry_after(headers.get("Retry-After"), now=time()))


def _server_timeout(status: int, headers: Mapping[str, str], path: str) -> PointTError:
    return ServerTimeout(status)


HTTP_STATUS_ERRORS: dict[int, HttpErrorFactory] = {
    401: _access_token_rejected,
    403: _resource_error(ResourceForbidden),
    404: _resource_error(ResourceNotFound),
    406: _resource_error(ResourceNotAcceptable),
    428: _resource_error(ResourcePreconditionRequired),
    429: _rate_limited,
    # P03.2: no answer in time on the cloud side; a read is repeated once.
    408: _server_timeout,
    499: _server_timeout,
    423: _resource_error(ResourcePasswordChanged),
}


def running_task() -> asyncio.Task[Any] | None:
    """The task running now; None in a plain callback or without a loop."""
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


@dataclass(slots=True)
class WriteScope:
    """P03.1, D25: one running write transaction and the loop time by which
    its requests must end.

    Home Assistant plans timers, delayed calls and new tasks with a copy of
    the current context: the next polling cycle after a write published its
    readings, a follow-up read, a task a listener starts. The scope therefore
    applies only to the task that opened it and only until it ends; work
    planned meanwhile gets the normal limits.
    """

    deadline: float
    task: asyncio.Task[Any] | None = field(default_factory=running_task)
    ended: bool = False
    # X115: the requests of the transaction for its trace in the diagnostics
    # (fixed codes, a masked path, the status and the duration; never a
    # value, a gateway or an identifier); at most MAX_TRACE_STEPS.
    steps: list[dict[str, object]] = field(default_factory=list)
    steps_dropped: int = 0

    def applies(self) -> bool:
        """Whether a request started here belongs to this transaction."""
        return not self.ended and self.task is running_task()

    def record(self, step: dict[str, object]) -> None:
        """X115: one request of this transaction, for its trace."""
        if len(self.steps) >= MAX_TRACE_STEPS:
            self.steps_dropped += 1
            return
        self.steps.append(step)


# P03.1: the write transaction of the running task (its send window), or
# None outside one. Its reads then get the write limit, and at most the time
# the transaction has left.
_WRITE_DEADLINE: ContextVar[WriteScope | None] = ContextVar(
    "pointt_write_deadline", default=None
)
# U-07: called before each repeated attempt of a read inside a polling cycle,
# so that a waiting write goes first; None everywhere else.
_BETWEEN_ATTEMPTS: ContextVar[Callable[[], Awaitable[None]] | None] = ContextVar(
    "pointt_between_attempts", default=None
)
# The shortest limit a request of a write transaction gets near its end; the
# transaction's own deadline stops it in any case.
MIN_REQUEST_SECONDS = 1.0
# X115: the requests one write transaction keeps for its trace.
MAX_TRACE_STEPS = 40


@contextmanager
def write_deadline(deadline: float) -> Iterator[WriteScope]:
    """Requests of the running task belong to a write transaction that ends
    at loop time ``deadline``; nothing planned meanwhile does."""
    scope = WriteScope(deadline)
    token = _WRITE_DEADLINE.set(scope)
    try:
        yield scope
    finally:
        scope.ended = True
        _WRITE_DEADLINE.reset(token)


def trace_request(
    *,
    method: str,
    category: str,
    resource_path: str | None,
    status: int | None,
    outcome: str,
    duration_ms: float,
    attempt: int,
    bulk_size: int,
) -> None:
    """X115: add one request to the trace of the running task's write
    transaction; nothing outside one. The path is masked like every path of
    the diagnostics; a bulk read gives only its size. I194: the local way of
    an iCom gateway traces its requests the same way (``icom_write``)."""
    scope = _WRITE_DEADLINE.get()
    if scope is None or not scope.applies():
        return
    kind = (
        "bulk" if category == "bulk" else "read" if method.upper() == "GET" else "write"
    )
    step: dict[str, object] = {
        "type": kind,
        "method": method.upper(),
        "path": (
            diagnostic_resource_path(resource_path)
            if kind != "bulk" and resource_path
            else None
        ),
        "status": status if status is not None and 100 <= status <= 599 else None,
        "outcome": outcome,
        "ms": round(max(0.0, duration_ms)),
        "attempt": max(1, attempt),
    }
    if kind == "bulk":
        step["bulk_size"] = max(0, bulk_size)
    scope.record(step)


def current_write_deadline() -> float | None:
    """The deadline of the write transaction the running task is in."""
    scope = _WRITE_DEADLINE.get()
    if scope is None or not scope.applies():
        return None
    return scope.deadline


type BetweenAttemptsToken = Token[Callable[[], Awaitable[None]] | None]


def set_between_attempts(hook: Callable[[], Awaitable[None]]) -> BetweenAttemptsToken:
    """Await ``hook`` before each repeated attempt of a request in this
    context (a read after a timeout or a temporary server error) until
    ``reset_between_attempts``."""
    return _BETWEEN_ATTEMPTS.set(hook)


def reset_between_attempts(token: BetweenAttemptsToken) -> None:
    """End ``set_between_attempts``; in another context only clear it here."""
    try:
        _BETWEEN_ATTEMPTS.reset(token)
    except ValueError:
        _BETWEEN_ATTEMPTS.set(None)


async def between_requests() -> None:
    """Await the hook of ``set_between_attempts`` now, if there is one.

    For a client that reads one path after the other itself (the gateway
    tree of a system without a cloud): a waiting write goes first between
    two of its reads, as between two attempts. Nothing happens outside a
    polling cycle.
    """
    hook = _BETWEEN_ATTEMPTS.get()
    if hook is not None:
        await hook()


def request_timeout(method: str, path: str) -> aiohttp.ClientTimeout:
    """P03.1: 60 s for a read, 30 s for a write; inside a write transaction
    every request gets the write limit, at most the time it has left."""
    total = READ_TOTAL_TIMEOUT if is_read_request(method, path) else WRITE_TOTAL_TIMEOUT
    deadline = current_write_deadline()
    if deadline is not None:
        left = deadline - asyncio.get_running_loop().time()
        total = max(MIN_REQUEST_SECONDS, min(total, WRITE_TOTAL_TIMEOUT, left))
    return aiohttp.ClientTimeout(
        connect=min(DEFAULT_CONNECT_TIMEOUT, total), total=total
    )


class _WriteTransactionScope:
    """The request scope of the app transport: a request inside a write
    transaction gets its time limit and is traced; a repeated attempt of a
    read first lets a waiting write go (U-07)."""

    def timeout(self, method: str, path: str) -> aiohttp.ClientTimeout:
        return request_timeout(method, path)

    async def between_attempts(self) -> None:
        hook = _BETWEEN_ATTEMPTS.get()
        if hook is not None:
            await hook()

    def record(
        self,
        *,
        method: str,
        category: str,
        resource_path: str | None,
        status: int | None,
        outcome: str,
        duration_ms: float,
        attempt: int,
        bulk_size: int,
    ) -> None:
        trace_request(
            method=method,
            category=category,
            resource_path=resource_path,
            status=status,
            outcome=outcome,
            duration_ms=duration_ms,
            attempt=attempt,
            bulk_size=bulk_size,
        )


WRITE_TRANSACTION_SCOPE = _WriteTransactionScope()


class RateLimitBackoff:
    """Stop all requests of one saved cloud access while a server pause lasts.

    A server-requested pause is honored in full up to the safety bound in
    ``retry_after``. Activations only extend the deadline. An optional change
    listener lets the integration persist the pause across restarts; more
    parts follow a change through ``add_listener`` (R6, Fakt T3 of the
    backup access), and ``remaining`` tells the rest of the pause. A pause
    restored from storage after a restart reaches these listeners as well
    (RV-R6 K3), but not the store's ``on_change``: it is stored already.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = monotonic,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._clock = clock
        self._until = 0.0
        self.restored = False
        self.on_change = on_change
        self._listeners: list[Callable[[], None]] = []

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after every start or extension of the pause,
        after ``on_change``, and after a restored pause; returns the call that
        removes it again.

        A failing listener is logged and never stops the brake.
        """
        self._listeners.append(listener)

        def remove() -> None:
            with suppress(ValueError):
                self._listeners.remove(listener)

        return remove

    def activate(self, retry_after: float | None) -> None:
        """Extend the shared deadline without shortening an existing pause."""
        until = self._clock() + bounded_cloud_pause(retry_after)
        if until > self._until:
            self._until = until
            self._changed()

    def restore(self, remaining: float) -> None:
        """Resume a pause loaded from storage without shortening a current one."""
        if not math.isfinite(remaining) or remaining <= 0:
            return
        until = self._clock() + min(MAX_CLOUD_PAUSE_SECONDS, remaining)
        if until > self._until:
            self._until = until
            self.restored = True
            self._notify()

    @property
    def remaining(self) -> float:
        """Return the remaining pause in seconds, or zero."""
        return max(0.0, self._until - self._clock())

    def raise_if_active(self) -> None:
        """Reject a locally blocked request before it reaches the cloud."""
        remaining = self._until - self._clock()
        if remaining > 0:
            raise RateLimited(remaining)

    def _changed(self) -> None:
        self.restored = False
        if self.on_change is not None:
            self.on_change()
        self._notify()

    def _notify(self) -> None:
        for listener in tuple(self._listeners):
            try:
                listener()
            except Exception:
                _LOGGER.debug("A listener of the cloud pause failed", exc_info=True)


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Retry settings for idempotent reads."""

    attempts: int = 2
    base_delay: float = 0.25
    maximum_delay: float = 2.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("Retry attempts must be positive")


class PointTTransport(CloudHttpTransport):
    """The shared cloud transport with the rules of the app cloud."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        base_url: str = POINTT_BASE_URL,
        user_agent: str = DEFAULT_USER_AGENT,
        concurrency: int = DEFAULT_CONCURRENCY,
        retry_policy: RetryPolicy | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
        metrics: RequestMetrics | None = None,
        backoff: RateLimitBackoff | None = None,
        request_guard: Callable[[], None] | None = None,
        request_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self._backoff = backoff if backoff is not None else RateLimitBackoff()
        super().__init__(
            session,
            TransportRules(
                status_table=HTTP_STATUS_ERRORS,
                retry=retry_policy or RetryPolicy(),
                brake=self._backoff,
                scope=WRITE_TRANSACTION_SCOPE,
                credential_header="Authorization",
                credential_scheme="Bearer ",
            ),
            base_url=base_url,
            user_agent=user_agent,
            concurrency=concurrency,
            sleep=sleep,
            random_value=random_value,
            metrics=metrics,
            request_guard=request_guard,
            request_semaphore=request_semaphore,
        )

    @property
    def backoff(self) -> RateLimitBackoff:
        """The account brake of the app cloud."""
        return self._backoff

    async def request_json(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        json_body: JsonValue = None,
        retryable: bool = False,
        resource_path: str | None = None,
        request_type: str | None = None,
        fallback_reason: str | None = None,
        attempt_offset: int = 0,
    ) -> JsonValue:
        """Perform one JSON request and optionally retry temporary read failures."""
        payload, _request_sequence = await self.request_json_with_sequence(
            method,
            path,
            access_token,
            json_body=json_body,
            retryable=retryable,
            resource_path=resource_path,
            request_type=request_type,
            fallback_reason=fallback_reason,
            attempt_offset=attempt_offset,
        )
        return payload

    async def request_json_with_sequence(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        json_body: JsonValue = None,
        retryable: bool = False,
        resource_path: str | None = None,
        request_type: str | None = None,
        fallback_reason: str | None = None,
        attempt_offset: int = 0,
    ) -> tuple[JsonValue, int]:
        """Perform one JSON request and return its metrics sequence number."""
        return await self.request(
            method,
            path,
            SecretValue(access_token),
            json_body=json_body,
            retryable=retryable,
            resource_path=resource_path,
            request_type=request_type,
            fallback_reason=fallback_reason,
            attempt_offset=attempt_offset,
        )

    @staticmethod
    def _raise_http_error(
        status: int, headers: Mapping[str, str], resource_path: str | None
    ) -> None:
        raise_http_error(HTTP_STATUS_ERRORS, status, headers, resource_path)
