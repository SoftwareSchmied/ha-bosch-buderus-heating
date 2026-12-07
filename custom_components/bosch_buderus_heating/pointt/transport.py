"""Bounded, sanitized aiohttp transport for PointT requests."""

from __future__ import annotations

import asyncio
import math
import random
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from time import monotonic, time
from typing import Any

import aiohttp
from aiohttp import (
    ClientHandlerType,
    ClientMiddlewareType,
    ClientRequest,
    ClientResponse,
)

from ..json_answer import JsonAnswerError, load_answer
from .const import (
    DEFAULT_CONCURRENCY,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_USER_AGENT,
    MAX_RESPONSE_BYTES,
    POINTT_BASE_URL,
    READ_TOTAL_TIMEOUT,
    WRITE_TOTAL_TIMEOUT,
)
from .exceptions import (
    AccessTokenRejected,
    InvalidPayload,
    PointTError,
    RateLimited,
    RequestTimeout,
    ResourceError,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
    ServerTimeout,
    ServiceUnavailable,
    TransportError,
    UnexpectedHttpStatus,
)
from .metrics import RequestMetrics, bulk_resource_count, request_category
from .models import JsonValue
from .redaction import diagnostic_resource_path
from .retry_after import (
    MAX_CLOUD_PAUSE_SECONDS,
    bounded_cloud_pause,
    parse_retry_after,
)

# An HTTP error status and the error it raises: built from the status, the
# response headers and the resource path ("/" without one). A status that is
# not listed raises ServiceUnavailable from 500 on, else UnexpectedHttpStatus.
# A new status is one more line here; a new error goes at the end of
# exceptions.py.
type HttpErrorFactory = Callable[[int, Mapping[str, str], str], PointTError]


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


def _trace_request(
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
    the diagnostics; a bulk read gives only its size."""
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


def is_read_request(method: str, path: str) -> bool:
    """A GET or the bulk read (``POST bulk``); every other request writes."""
    verb = method.upper()
    return verb == "GET" or (verb == "POST" and path.strip("/") == "bulk")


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


async def _single_http_attempt(
    request: ClientRequest, handler: ClientHandlerType
) -> ClientResponse:
    """Keep connection retries in our measured, read-only retry loop."""
    try:
        return await handler(request)
    except aiohttp.ClientConnectorError as err:
        # P16c: the connection could not be made; the request never left.
        raise ServiceUnavailable(request_sent=False) from err
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as err:
        # aiohttp otherwise retries these errors internally, including PUT and
        # DELETE after the server may already have applied the operation.
        raise ServiceUnavailable() from err


def _session_middlewares(
    session: aiohttp.ClientSession,
) -> tuple[ClientMiddlewareType, ...]:
    """Return the shared session's own middleware chain (D14).

    Per-request middleware replaces the chain of the session, so the chain is
    carried over; it holds Home Assistant's URL checks. aiohttp offers no
    public accessor, and dropping the chain silently would drop those checks.
    A renamed attribute therefore stops the request with a clear error.
    """
    try:
        chain = session._middlewares
    except AttributeError as err:
        raise TransportError(
            "The HTTP session has no readable middleware chain; the cloud "
            "request is not sent without the session's own URL checks"
        ) from err
    return tuple(chain)


class RateLimitBackoff:
    """Stop all requests of one saved cloud access while a server pause lasts.

    A server-requested pause is honored in full up to the safety bound in
    ``retry_after``. Activations only extend the deadline. An optional change
    listener lets the integration persist the pause across restarts.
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


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Retry settings for idempotent reads."""

    attempts: int = 2
    base_delay: float = 0.25
    maximum_delay: float = 2.0

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError("Retry attempts must be positive")


class PointTTransport:
    """HTTP transport with bounded concurrency and no sensitive error bodies."""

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
        if concurrency < 1:
            raise ValueError("Transport concurrency must be positive")
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._semaphore = (
            request_semaphore
            if request_semaphore is not None
            else asyncio.Semaphore(concurrency)
        )
        self._request_guard = request_guard or (lambda: None)
        self._retry_policy = retry_policy or RetryPolicy()
        self._sleep = sleep
        self._random_value = random_value
        self.metrics = metrics or RequestMetrics()
        self.backoff = backoff if backoff is not None else RateLimitBackoff()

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
        attempts = self._retry_policy.attempts if retryable else 1
        last_error: RequestTimeout | ServiceUnavailable | None = None
        for attempt in range(attempts):
            if attempt or attempt_offset:
                # U-07: a repeated attempt is a request of its own; a write
                # waiting for the polling cycle goes first.
                hook = _BETWEEN_ATTEMPTS.get()
                if hook is not None:
                    await hook()
            try:
                self._request_guard()
                try:
                    result = await self._request_once(
                        method,
                        path,
                        access_token,
                        json_body=json_body,
                        resource_path=resource_path,
                        request_type=request_type,
                        fallback_reason=fallback_reason,
                        attempt=attempt_offset + attempt + 1,
                    )
                except Exception:
                    self._request_guard()
                    raise
                self._request_guard()
                return result
            except (RequestTimeout, ServiceUnavailable) as err:
                last_error = err
                if attempt + 1 == attempts:
                    raise
                delay = min(
                    self._retry_policy.base_delay * (2**attempt),
                    self._retry_policy.maximum_delay,
                )
                await self._sleep(delay + delay * self._random_value())
        if last_error is not None:  # pragma: no cover - loop always raises or returns
            raise last_error
        raise RuntimeError("PointT retry loop did not execute")  # pragma: no cover

    async def _request_once(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        json_body: JsonValue,
        resource_path: str | None,
        request_type: str | None,
        fallback_reason: str | None,
        attempt: int,
    ) -> tuple[JsonValue, int]:
        self.backoff.raise_if_active()
        waiting = monotonic()
        async with self._semaphore:
            self.metrics.record_slot_wait(monotonic() - waiting)
            self._request_guard()
            # A preceding request may have activated backoff while this waited.
            self.backoff.raise_if_active()
            return await self._request_once_locked(
                method,
                path,
                access_token,
                json_body=json_body,
                resource_path=resource_path,
                request_type=request_type,
                fallback_reason=fallback_reason,
                attempt=attempt,
            )

    async def _request_once_locked(
        self,
        method: str,
        path: str,
        access_token: str,
        *,
        json_body: JsonValue,
        resource_path: str | None,
        request_type: str | None,
        fallback_reason: str | None,
        attempt: int,
    ) -> tuple[JsonValue, int]:
        started = monotonic()
        status: int | None = None
        outcome = "success"
        result: JsonValue = None
        try:
            url = f"{self._base_url}/{path.lstrip('/')}"
            headers = {
                "Accept": "application/json",
                "Accept-Charset": "UTF-8",
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "User-Agent": self._user_agent,
            }
            try:
                async with (
                    self._session.request(
                        method,
                        url,
                        headers=headers,
                        json=json_body if json_body is not None else None,
                        timeout=request_timeout(method, path),
                        allow_redirects=False,
                        # Per-request middleware replaces the session chain.
                        # Preserve HA's middleware, including its URL checks,
                        # without changing the shared session's retry settings.
                        middlewares=(
                            *_session_middlewares(self._session),
                            _single_http_attempt,
                        ),
                    ) as response,
                ):
                    status = response.status
                    if not 200 <= response.status < 300:
                        self._raise_http_error(
                            response.status, response.headers, resource_path
                        )
                    if response.status == 204:
                        raw = b""
                    else:
                        raw = await _read_limited(response)
            except TimeoutError as err:
                # P16c: a timeout of the connection itself sent nothing.
                raise RequestTimeout(
                    "PointT request timed out",
                    request_sent=(
                        False
                        if isinstance(err, aiohttp.ConnectionTimeoutError)
                        else None
                    ),
                ) from err
            except aiohttp.ClientError as err:
                raise ServiceUnavailable(
                    request_sent=(
                        False if isinstance(err, aiohttp.ClientConnectorError) else None
                    )
                ) from err

            if raw:
                try:
                    parsed: object = load_answer(raw)
                except JsonAnswerError as err:
                    raise InvalidPayload("PointT response was not valid JSON") from err
                result = _validate_json(parsed)
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except AccessTokenRejected:
            outcome = "authentication_error"
            raise
        except RateLimited as err:
            self.backoff.activate(err.retry_after)
            outcome = "rate_limited"
            raise
        except RequestTimeout:
            outcome = "timeout"
            raise
        except ServiceUnavailable:
            outcome = "service_unavailable"
            raise
        except (
            ResourceForbidden,
            ResourceNotFound,
            ResourceNotAcceptable,
            ResourcePreconditionRequired,
            ResourcePasswordChanged,
        ):
            outcome = "resource_error"
            raise
        except InvalidPayload:
            outcome = "invalid_payload"
            raise
        except UnexpectedHttpStatus:
            outcome = "unexpected_http_status"
            raise
        except Exception:
            outcome = "internal_error"
            raise
        finally:
            duration_ms = (monotonic() - started) * 1000
            category = request_category(path)
            bulk_size = bulk_resource_count(json_body) if category == "bulk" else 0
            request_sequence = self.metrics.record_request(
                category=category,
                method=method,
                status=status,
                outcome=outcome,
                duration_ms=duration_ms,
                bulk_size=bulk_size,
                request_type=request_type,
                attempt=attempt,
                retry=attempt > 1,
                fallback_reason=fallback_reason,
                resource_path=resource_path,
            )
            _trace_request(
                method=method,
                category=category,
                resource_path=resource_path,
                status=status,
                outcome=outcome,
                duration_ms=duration_ms,
                attempt=attempt,
                bulk_size=bulk_size,
            )
        return result, request_sequence

    @staticmethod
    def _raise_http_error(
        status: int, headers: Mapping[str, str], resource_path: str | None
    ) -> None:
        path = resource_path or "/"
        error = HTTP_STATUS_ERRORS.get(status)
        if error is not None:
            raise error(status, headers, path)
        if status >= 500:
            raise ServiceUnavailable(status)
        raise UnexpectedHttpStatus(status)


async def _read_limited(response: aiohttp.ClientResponse) -> bytes:
    """Bound the decompressed response while reading, including chunked bodies."""
    body = bytearray()
    while chunk := await response.content.read(
        min(65536, MAX_RESPONSE_BYTES + 1 - len(body))
    ):
        body.extend(chunk)
        if len(body) > MAX_RESPONSE_BYTES:
            raise InvalidPayload("PointT response exceeded the size limit")
    return bytes(body)


def _validate_json(value: object) -> JsonValue:
    """The answer as plain JSON values.

    X60: a number no reading can have (NaN, an infinite number, or a whole
    number beyond the range of a float, which the reader makes infinite)
    voids only itself: it becomes null, so a value with it is no new reading
    and keeps the last good one, and a limit with it is not reported. The
    rest of the answer, also the other readings of a bulk answer, stays.
    """
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, list):
        return [_validate_json(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {str(key): _validate_json(item) for key, item in value.items()}
    raise InvalidPayload("PointT response contained an unsupported JSON value")
