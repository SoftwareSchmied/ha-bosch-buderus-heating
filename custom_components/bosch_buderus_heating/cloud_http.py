"""Shared HTTP transport of the cloud accesses (Plan 3.8).

One transport for every cloud, grown out of the hardened app transport:
bounded concurrency, fixed time limits, answers read with a size limit and
validated as JSON, no redirect and no request sent twice by the HTTP
library. What differs per cloud are its rules (``TransportRules``): the
status table, the retries of reads, the brake, the observer of the answer
headers and the header that carries the credential. The secret of an access
is a ``SecretValue``; only the transport reveals it, when it sets the
header.

Rules for every cloud, not configurable:

- No redirect is followed: a 3xx answer is an error, so the credential never
  goes to another address (AR-11, M-R6).
- An error of the HTTP library that holds the request (and with it the
  credential) is neither the cause nor the context of the transport's error.
- The HTTP library never sends a request again by itself. aiohttp 3.14
  repeats GET, PUT, DELETE and the other idempotent methods once after a
  dropped connection (``ServerDisconnectedError``, ``ClientOSError``),
  even when the server already applied a write; the per-request middleware
  ``_single_http_attempt`` turns that drop into an error of the one
  attempt. Only our own, counted retry loop repeats a request.

An error answer of a cloud whose rules give an ``error_factory`` is read up
to a small limit: of its RFC 9457 body (problem+json) only the status, the
type and the request ID are kept, never ``detail`` or ``title``; the request
ID shows only in a DEBUG line through ``safe_log_line``. The error itself is
built from the method, the status and the headers.

The module imports nothing from Home Assistant, and it may be the first
module of the integration that is imported: the leaf modules of the app
client it shares (``pointt.const``, ``exceptions``, ``metrics``, ``models``,
``redaction``) are imported at the end of this module, because loading them
runs ``pointt/__init__``, whose client and transport import the names defined
here (RV-W2).
"""

from __future__ import annotations

import asyncio
import logging
import math
import random
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Final, NoReturn, Protocol
from urllib.parse import quote, urlencode

import aiohttp
from aiohttp import (
    ClientHandlerType,
    ClientMiddlewareType,
    ClientRequest,
    ClientResponse,
)

from .json_answer import JsonAnswerError, load_answer

if TYPE_CHECKING:
    from .pointt.models import JsonValue

_LOGGER = logging.getLogger(__name__)

REDACTED: Final = "<redacted>"
# A redirect is never followed (see the module docstring).
FOLLOW_REDIRECTS: Final = False

# An HTTP error status and the error it raises: built from the status, the
# response headers and the resource path ("/" without one). A status that is
# not listed raises ServiceUnavailable from 500 on, else UnexpectedHttpStatus.
type HttpErrorFactory = Callable[[int, Mapping[str, str], str], PointTError]
# Called with the status and the headers of every answer (before an error
# status raises); the Open Web API feeds its request gate this way.
type HeaderObserver = Callable[[int, Mapping[str, str]], None]
# Builds the error of an answer that is no success from all the transport
# knows of it; for rules that give one (the Open Web API), instead of the
# status table.
type ErrorFactory = Callable[[ErrorAnswer], PointTError]
# The HTTP session the transport sends with (Home Assistant's shared one).
type HttpSession = aiohttp.ClientSession

# At most this much of an error answer is read for its problem details; a
# longer or unreadable body counts as none.
MAX_PROBLEM_BYTES: Final = 16384
_PROBLEM_TYPES: Final = ("application/problem+json", "application/json")
# A request ID is kept only in this form (measured: 32 hexadecimal digits).
_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_PROBLEM_TYPE: Final = re.compile(r"[A-Za-z0-9._:/#?=&%~+-]{1,200}")


@dataclass(frozen=True, slots=True)
class ProblemDetails:
    """What the transport keeps of an RFC 9457 error body (problem+json).

    Never ``detail`` or ``title``: errors are classified by the method, the
    status and the headers, never by a text of the server (Plan 3.12).
    ``request_id`` shows only in a DEBUG line through ``safe_log_line``, never
    in an error, a diagnosis or a store.
    """

    status: int | None = None
    problem_type: str | None = None
    request_id: str | None = None


@dataclass(frozen=True, slots=True)
class ErrorAnswer:
    """An answer that is no success, as the error factory of the rules sees it."""

    method: str
    status: int
    headers: Mapping[str, str]
    path: str
    problem: ProblemDetails | None = None


class SecretValue:
    """A secret of an access (a token, a key) that never shows in a text.

    ``repr``, ``str`` and formatting give ``<redacted>``, and it is not
    pickled. Only the transport calls ``reveal``, when it sets the header.
    """

    __slots__ = ("__value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("A secret is a text")
        self.__value = value

    def reveal(self) -> str:
        """The secret itself; for the header of a request only."""
        return self.__value

    def __repr__(self) -> str:
        return REDACTED

    def __str__(self) -> str:
        return REDACTED

    def __format__(self, format_spec: str) -> str:
        return REDACTED

    def __reduce__(self) -> NoReturn:
        raise TypeError("A secret is not pickled")


class Brake(Protocol):
    """The account brake of a cloud: it stops requests while a server pause
    lasts and starts with a rate limit."""

    def raise_if_active(self) -> None:
        """Raise ``RateLimited`` while the pause lasts."""
        ...

    def activate(self, retry_after: float | None) -> None:
        """Start or extend the pause after a rate limit."""
        ...


class RetryRule(Protocol):
    """How often and how far apart a temporary read failure is repeated."""

    @property
    def attempts(self) -> int: ...

    @property
    def base_delay(self) -> float: ...

    @property
    def maximum_delay(self) -> float: ...


class RequestScope(Protocol):
    """The context of the caller of one request: its time limit, the hook
    awaited before a repeated attempt and the record of the request."""

    def timeout(self, method: str, path: str) -> aiohttp.ClientTimeout:
        """The time limits of this request."""
        ...

    async def between_attempts(self) -> None:
        """Awaited before each repeated attempt of a request."""
        ...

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
        """One finished request, for the trace of the caller."""
        ...


class LimitedScope:
    """A request scope with fixed time limits of its own (connect, read,
    write) around another scope: a request gets the shorter of both limits,
    and the repeated attempts and the record stay with the inner scope (the
    write transaction of the app transport, for example)."""

    def __init__(
        self, inner: RequestScope, *, connect: float, read: float, write: float
    ) -> None:
        if min(connect, read, write) <= 0:
            raise ValueError("Time limits must be positive")
        self._inner = inner
        self._connect = connect
        self._read = read
        self._write = write

    def timeout(self, method: str, path: str) -> aiohttp.ClientTimeout:
        own = self._read if is_read_request(method, path) else self._write
        inner = self._inner.timeout(method, path)
        total = min(own, inner.total) if inner.total is not None else own
        connect = min(self._connect, total)
        if inner.connect is not None:
            connect = min(connect, inner.connect)
        return aiohttp.ClientTimeout(connect=connect, total=total)

    async def between_attempts(self) -> None:
        await self._inner.between_attempts()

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
        self._inner.record(
            method=method,
            category=category,
            resource_path=resource_path,
            status=status,
            outcome=outcome,
            duration_ms=duration_ms,
            attempt=attempt,
            bulk_size=bulk_size,
        )


def is_read_request(method: str, path: str) -> bool:
    """A GET or the bulk read (``POST bulk``); every other request writes."""
    verb = method.upper()
    return verb == "GET" or (verb == "POST" and path.strip("/") == "bulk")


@dataclass(frozen=True, slots=True)
class TransportRules:
    """What differs per cloud (Plan 3.8).

    ``brake`` is None for a cloud whose pauses another part owns (the Open
    Web API: its request gate). ``write_once``: a write (every request but
    a read) is sent at most once, also when the caller asks for retries; a
    dropped connection, a timeout or a server error after a write is
    reported, never repeated, because the cloud may have applied it.
    ``error_factory``: when given, it builds the error of every answer that
    is no success (a redirect stays ``UnexpectedHttpStatus``) and the
    transport reads the problem details of the answer for it; the status
    table is then not used.
    """

    status_table: Mapping[int, HttpErrorFactory]
    retry: RetryRule
    brake: Brake | None
    scope: RequestScope
    credential_header: str
    credential_scheme: str = ""
    header_observer: HeaderObserver | None = None
    write_once: bool = True
    error_factory: ErrorFactory | None = None

    def attempts(self, method: str, path: str, retryable: bool) -> int:
        """How often a request may be sent by the retry loop."""
        if not retryable:
            return 1
        if self.write_once and not is_read_request(method, path):
            return 1
        return self.retry.attempts


def raise_http_error(
    table: Mapping[int, HttpErrorFactory],
    status: int,
    headers: Mapping[str, str],
    resource_path: str | None,
    *,
    error_factory: ErrorFactory | None = None,
    method: str = "GET",
    problem: ProblemDetails | None = None,
) -> NoReturn:
    """Raise the error of a status that is no success.

    A redirect is an error whatever the table or the factory says: it is
    never followed. With an error factory, the factory builds every other
    error from the answer.
    """
    if 300 <= status < 400:
        raise UnexpectedHttpStatus(status)
    path = resource_path or "/"
    if error_factory is not None:
        raise error_factory(ErrorAnswer(method.upper(), status, headers, path, problem))
    error = table.get(status)
    if error is not None:
        raise error(status, headers, path)
    if status >= 500:
        raise ServiceUnavailable(status)
    raise UnexpectedHttpStatus(status)


def encode_gateway_id(gateway_id: str) -> str:
    """A gateway ID as one path segment of a request."""
    value = gateway_id.strip()
    if not value:
        raise ValueError("Gateway ID must not be empty")
    # quote() keeps dots, and the URL library resolves "." and ".." as path
    # steps: "gateways/../resource" would reach another endpoint with the
    # credential (D45). Control and other invisible characters are never an ID.
    if value in {".", ".."} or not value.isprintable():
        raise ValueError("Gateway ID is not a valid path segment")
    return quote(value, safe="")


def encode_path(path: str) -> str:
    """A resource path with each of its segments encoded."""
    return "/".join(quote(segment, safe="") for segment in path.lstrip("/").split("/"))


def build_query(
    parameters: Mapping[str, str | int] | Sequence[tuple[str, str]],
    *,
    safe: str = "",
) -> str:
    """The query of a request: every name and value encoded (``/``, ``%``,
    ``&`` and ``=`` too, unless named in ``safe``), in the given order."""
    return urlencode(parameters, safe=safe)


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


class CloudHttpTransport:
    """HTTP transport of a cloud with bounded concurrency and no sensitive
    error bodies; its rules say what differs per cloud."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        rules: TransportRules,
        *,
        base_url: str,
        user_agent: str,
        concurrency: int | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        random_value: Callable[[], float] = random.random,
        metrics: RequestMetrics | None = None,
        request_guard: Callable[[], None] | None = None,
        request_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        if concurrency is None:
            concurrency = DEFAULT_CONCURRENCY
        if concurrency < 1:
            raise ValueError("Transport concurrency must be positive")
        self._session = session
        self._rules = rules
        self._base_url = base_url.rstrip("/")
        self._user_agent = user_agent
        self._semaphore = (
            request_semaphore
            if request_semaphore is not None
            else asyncio.Semaphore(concurrency)
        )
        self._request_guard = request_guard or (lambda: None)
        self._sleep = sleep
        self._random_value = random_value
        self.metrics = metrics or RequestMetrics()

    @property
    def rules(self) -> TransportRules:
        """The rules of the cloud this transport sends to."""
        return self._rules

    def _observe(self, status: int, headers: Mapping[str, str]) -> None:
        """Hand the answer headers to the observer of the rules; its error is
        logged without the headers and never stops the request (RV-R6 K2)."""
        observer = self._rules.header_observer
        if observer is None:
            return
        try:
            observer(status, headers)
        except Exception as err:
            _LOGGER.debug(
                "The observer of the answer headers failed (%s)", type(err).__name__
            )

    async def request(
        self,
        method: str,
        path: str,
        credential: SecretValue,
        *,
        json_body: JsonValue = None,
        retryable: bool = False,
        resource_path: str | None = None,
        request_type: str | None = None,
        fallback_reason: str | None = None,
        attempt_offset: int = 0,
    ) -> tuple[JsonValue, int]:
        """Perform one JSON request, repeat a temporary read failure as the
        rules allow, and return the answer with its metrics sequence number."""
        attempts = self._rules.attempts(method, path, retryable)
        retry = self._rules.retry
        last_error: RequestTimeout | ServiceUnavailable | None = None
        for attempt in range(attempts):
            if attempt or attempt_offset:
                # U-07: a repeated attempt is a request of its own; a write
                # waiting for the polling cycle goes first.
                await self._rules.scope.between_attempts()
            try:
                self._request_guard()
                try:
                    result = await self._request_once(
                        method,
                        path,
                        credential,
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
                delay = min(retry.base_delay * (2**attempt), retry.maximum_delay)
                await self._sleep(delay + delay * self._random_value())
        if last_error is not None:  # pragma: no cover - loop always raises or returns
            raise last_error
        raise RuntimeError("Cloud retry loop did not execute")  # pragma: no cover

    async def _request_once(
        self,
        method: str,
        path: str,
        credential: SecretValue,
        *,
        json_body: JsonValue,
        resource_path: str | None,
        request_type: str | None,
        fallback_reason: str | None,
        attempt: int,
    ) -> tuple[JsonValue, int]:
        brake = self._rules.brake
        if brake is not None:
            brake.raise_if_active()
        waiting = monotonic()
        async with self._semaphore:
            self.metrics.record_slot_wait(monotonic() - waiting)
            self._request_guard()
            # A preceding request may have activated the brake while this waited.
            if brake is not None:
                brake.raise_if_active()
            return await self._request_once_locked(
                method,
                path,
                credential,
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
        credential: SecretValue,
        *,
        json_body: JsonValue,
        resource_path: str | None,
        request_type: str | None,
        fallback_reason: str | None,
        attempt: int,
    ) -> tuple[JsonValue, int]:
        rules = self._rules
        started = monotonic()
        status: int | None = None
        outcome = "success"
        result: JsonValue = None
        unreadable_answer = False
        raw = b""
        try:
            url = f"{self._base_url}/{path.lstrip('/')}"
            headers = {
                "Accept": "application/json",
                "Accept-Charset": "UTF-8",
                rules.credential_header: rules.credential_scheme + credential.reveal(),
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
                        timeout=rules.scope.timeout(method, path),
                        allow_redirects=FOLLOW_REDIRECTS,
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
                    self._observe(response.status, response.headers)
                    if not 200 <= response.status < 300:
                        problem = None
                        if rules.error_factory is not None:
                            problem = await _read_problem(response)
                            _log_problem(response.status, problem)
                        raise_http_error(
                            rules.status_table,
                            response.status,
                            response.headers,
                            resource_path,
                            error_factory=rules.error_factory,
                            method=method,
                            problem=problem,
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
            except aiohttp.ClientResponseError:
                # An unreadable answer. The error holds the request and its
                # headers (the credential): it is dropped here and the error
                # of the transport is raised below, outside this handler, so
                # it is neither the cause nor the context (AR-11).
                unreadable_answer = True
            except aiohttp.ClientError as err:
                raise ServiceUnavailable(
                    request_sent=(
                        False if isinstance(err, aiohttp.ClientConnectorError) else None
                    )
                ) from err
            if unreadable_answer:
                raise ServiceUnavailable()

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
            if rules.brake is not None:
                rules.brake.activate(err.retry_after)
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
            rules.scope.record(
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


async def _read_problem(response: aiohttp.ClientResponse) -> ProblemDetails | None:
    """The problem details of an error answer (RFC 9457), read up to
    ``MAX_PROBLEM_BYTES``; None for another, a longer or an unreadable body.

    Only the status, the type and the request ID are kept; the request ID
    also from the ``x-request-id`` header. A failed read leaves no error of
    the HTTP library behind (it holds the request headers).
    """
    header_id = response.headers.get("x-request-id")
    content_type = response.headers.get("Content-Type", "")
    body: bytes | None = None
    if content_type.split(";", 1)[0].strip().lower() in _PROBLEM_TYPES:
        try:
            body = await _read_problem_body(response)
        except aiohttp.ClientError, TimeoutError, ValueError:
            body = None
    parsed: object = None
    if body and len(body) <= MAX_PROBLEM_BYTES:
        try:
            parsed = load_answer(body)
        except JsonAnswerError:
            parsed = None
    data: Mapping[str, object] = parsed if isinstance(parsed, dict) else {}
    status = data.get("status")
    kind = data.get("type")
    request_id = data.get("requestId", header_id)
    if not data and header_id is None:
        return None
    return ProblemDetails(
        status=status if type(status) is int and 100 <= status <= 599 else None,
        problem_type=(
            kind if isinstance(kind, str) and _PROBLEM_TYPE.fullmatch(kind) else None
        ),
        request_id=(
            request_id
            if isinstance(request_id, str) and _REQUEST_ID.fullmatch(request_id)
            else None
        ),
    )


async def _read_problem_body(response: aiohttp.ClientResponse) -> bytes:
    """The body of an error answer up to one byte over ``MAX_PROBLEM_BYTES``,
    also when it comes in several chunks."""
    body = bytearray()
    while len(body) <= MAX_PROBLEM_BYTES and (
        chunk := await response.content.read(MAX_PROBLEM_BYTES + 1 - len(body))
    ):
        body.extend(chunk)
    return bytes(body)


def _log_problem(status: int, problem: ProblemDetails | None) -> None:
    """The request ID of an error answer, only at DEBUG and only through
    ``safe_log_line`` (Plan 3.19, B-004)."""
    if problem is None or problem.request_id is None:
        return
    _LOGGER.debug(
        "%s",
        safe_log_line(f"Cloud answer HTTP {status}, request {problem.request_id}"),
    )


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


# The shared leaf modules of the app client, imported last (see the module
# docstring): importing them runs pointt/__init__, whose client and transport
# import the names above, so cloud_http may be imported first.
from .pointt.const import DEFAULT_CONCURRENCY, MAX_RESPONSE_BYTES  # noqa: E402
from .pointt.exceptions import (  # noqa: E402
    AccessTokenRejected,
    InvalidPayload,
    PointTError,
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
    ServiceUnavailable,
    TransportError,
    UnexpectedHttpStatus,
)
from .pointt.metrics import (  # noqa: E402
    RequestMetrics,
    bulk_resource_count,
    request_category,
)
from .pointt.redaction import safe_log_line  # noqa: E402
