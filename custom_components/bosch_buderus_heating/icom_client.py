"""Serial requests of a local iCom gateway (HTTP port 80, encrypted answers).

One client belongs to one gateway. Its requests never overlap and keep a gap
between them: these gateways are slow, and a gateway that hangs only recovers
after a power interruption. Every client of the same gateway address takes
its turn from the same queue: the access of an entry that is reloaded and
the access of its new start, or a dialog that checks the address while the
access runs, never send at the same time either. The client reads (GET)
and, when a change takes the local way (P16.2, P16c), writes one value: the
encrypted document ``{"value": ...}`` is sent once, with the method of the
published protocol descriptions, and never repeated. A write goes before
reads that are still waiting. A failure is reported as one fixed category and
never with the text of an answer, a path, a value or a password. It decides
nothing about pauses: the source does.
"""

from __future__ import annotations

import asyncio
import json
import weakref
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic
from typing import Any, Final

import aiohttp
from yarl import URL

from .icom_crypto import IcomCryptoError, decrypt, derive_key, encrypt, reset_key
from .json_answer import load_answer

ICOM_PORT: Final = 80
# The client name some firmware versions expect.
USER_AGENT: Final = "TeleHeater/2.2.3"
REQUEST_TIMEOUT: Final = 10.0
CONNECT_TIMEOUT: Final = 5.0
# The gap after every request, answered or not.
REQUEST_GAP: Final = 1.0
MAX_BODY_BYTES: Final = 256 * 1024
MAX_RETRY_AFTER: Final = 3600.0
# P16.2: how a value is sent to the gateway (published protocol descriptions).
WRITE_METHOD: Final = "POST"
_CHUNK: Final = 16 * 1024


class IcomProblem(StrEnum):
    """Why a read gave no usable document."""

    CONNECT = "connection_failed"
    TIMEOUT = "request_timeout"
    # The answer is no encrypted JSON text of this gateway: a wrong password.
    UNDECRYPTABLE = "undecryptable"
    # No Base64 text, a redirect or an oversized body: not an iCom answer.
    INVALID_RESPONSE = "invalid_response"
    NOT_FOUND = "not_found"
    FORBIDDEN = "forbidden"
    BUSY = "service_unavailable"
    HTTP_ERROR = "http_error"
    # An answer without any text.
    EMPTY = "empty_answer"
    # A text of this gateway (the key fits) that is no JSON object: a list,
    # a single value or a cut-off text.
    UNUSABLE = "unusable_answer"


# Only these end a path without a failure of the gateway as a whole.
PATH_PROBLEMS: Final = frozenset({IcomProblem.NOT_FOUND, IcomProblem.FORBIDDEN})
# The gateway answered, but not usably for this path (a server error, an
# empty answer, a text that is no JSON object): a failure of this path only.
PATH_FAILURES: Final = frozenset(
    {IcomProblem.HTTP_ERROR, IcomProblem.EMPTY, IcomProblem.UNUSABLE}
)


class IcomFailure(StrEnum):
    """What a failed read says about the device at the address.

    One rule for the setup and the running access (failure_kind).
    """

    # The gateway does not offer the path: refused or missing (401, 403, 404).
    PATH_MISSING = "path_missing"
    # The gateway may only be busy: an overload answer (429, 503), a request
    # timeout (408), a server error (5xx) or an empty answer.
    BUSY = "busy"
    # Another refusal (for example 400, 409, 410 or 499): perhaps another
    # device answers at the address, or the address is not the gateway's.
    ADDRESS = "address"
    # No answer of a gateway: no connection, none in time, or an answer that
    # is no encrypted text at all (a redirect, an oversized answer).
    UNREACHABLE = "unreachable"
    # An answer that does not decrypt with the passwords.
    PASSWORDS = "passwords"
    # A text of the gateway that is no JSON object: the passwords fit.
    UNUSABLE = "unusable"


def failure_kind(error: IcomError) -> IcomFailure:
    """Sort a failed read: busy, a refusal naming the address, a path the
    gateway does not offer, the passwords, or no answer at all."""
    problem = error.problem
    if problem in PATH_PROBLEMS:
        return IcomFailure.PATH_MISSING
    if problem is IcomProblem.UNUSABLE:
        return IcomFailure.UNUSABLE
    if problem is IcomProblem.UNDECRYPTABLE:
        return IcomFailure.PASSWORDS
    if problem in (IcomProblem.BUSY, IcomProblem.EMPTY):
        return IcomFailure.BUSY
    if problem is IcomProblem.HTTP_ERROR:
        status = error.status or 0
        if status == 408 or status >= 500:
            return IcomFailure.BUSY
        return IcomFailure.ADDRESS
    return IcomFailure.UNREACHABLE


# A text counts as one of the gateway when it starts like a JSON document and
# at most this share of its characters is unreadable: a wrong key gives noise.
_UNREADABLE_SHARE: Final = 0.1


class IcomError(Exception):
    """A failed read with a fixed category (no answer text)."""

    def __init__(
        self,
        problem: IcomProblem,
        status: int | None = None,
        retry_after: float | None = None,
        *,
        answer: bytes | None = None,
        sent: bool | None = None,
    ) -> None:
        self.problem = problem
        self.status = status
        self.retry_after = retry_after
        # P16c: False when the request never left (the connection could not
        # be made); None when that is not known.
        self.sent = sent
        # The encrypted answer of an undecryptable read, so that other forms
        # of the private password can be checked offline with it (no further
        # request). Never part of the text of the error.
        self.answer = answer
        super().__init__(problem.value)


@dataclass(frozen=True, slots=True)
class IcomReply:
    """One decrypted answer: its JSON text and the parsed document."""

    body: bytes = field(repr=False)
    document: dict[str, Any] = field(repr=False)


def _readable(text: str) -> bool:
    """Whether a decrypted text that is no JSON object is still the
    gateway's own text: it starts like a JSON document and is readable."""
    content = text.lstrip()
    if not content.startswith(("{", "[")):
        return False
    unreadable = sum(
        1
        for character in content
        if character == "\ufffd"
        or (not character.isprintable() and character not in "\t\n\r")
    )
    return unreadable <= _UNREADABLE_SHARE * len(content)


def decode_answer(key: bytes, body: bytes) -> IcomReply:
    """Decrypt one answer of the gateway into its document.

    Raises IcomError: EMPTY for an answer without text, INVALID_RESPONSE for
    no encrypted text at all, UNUSABLE for a JSON text that is no object
    (null, a number, a text, a list) or a readable text that is no JSON (the
    key fits; only this answer is unusable), UNDECRYPTABLE (with the answer
    kept) when the key gives noise.
    """
    if not body.strip():
        raise IcomError(IcomProblem.EMPTY, 200)
    try:
        text = decrypt(key, body)
    except IcomCryptoError:
        raise IcomError(IcomProblem.INVALID_RESPONSE, 200) from None
    # A control character or a byte of another encoding inside a text is the
    # gateway's own content, not a sign of a wrong key.
    content = text.decode("utf-8", errors="replace")
    if not content.strip():
        raise IcomError(IcomProblem.EMPTY, 200)
    try:
        document = load_answer(content, strict=False)
    except ValueError:
        if _readable(content):
            raise IcomError(IcomProblem.UNUSABLE, 200) from None
        # Noise that is no JSON text: the key is wrong.
        raise IcomError(IcomProblem.UNDECRYPTABLE, 200, answer=body) from None
    if not isinstance(document, dict):
        # Noise is never a JSON text: the key fits, only this answer is
        # unusable.
        raise IcomError(IcomProblem.UNUSABLE, 200)
    return IcomReply(text, document)


# How the private password fits the gateway (diagnostics; never the password).
EXACT: Final = "exact"
TRIMMED: Final = "trimmed"
RESET: Final = "reset"


@dataclass(frozen=True, slots=True)
class OtherPrivatePassword:
    """A form of the private password that decrypted an answer offline."""

    variant: str
    private_password: str = field(repr=False)
    key: bytes = field(repr=False)
    reply: IcomReply = field(repr=False)


def other_private_password(
    gateway_password: str, private_password: str, answer: bytes
) -> OtherPrivatePassword | None:
    """Try other forms of the private password on an undecryptable answer.

    Offline, with the answer already received: first the password without
    spaces at its start and end (when that differs), then an empty one, the
    state of a gateway whose private password was reset. None when neither
    decrypts the answer.
    """
    trimmed = private_password.strip()
    candidates: list[tuple[str, str, bytes]] = []
    if trimmed and trimmed != private_password:
        candidates.append((TRIMMED, trimmed, derive_key(gateway_password, trimmed)))
    candidates.append((RESET, "", reset_key(gateway_password)))
    for variant, candidate, key in candidates:
        try:
            reply = decode_answer(key, answer)
        except IcomError:
            continue
        return OtherPrivatePassword(variant, candidate, key, reply)
    return None


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    if seconds != seconds or seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER)


@dataclass(slots=True)
class IcomMetrics:
    """Counts only, for the diagnostics."""

    requests: int = 0
    answered: int = 0
    # Answers that decrypted with the key: proof that the gateway at the
    # address is the one of the passwords (a write's answer proves nothing).
    decrypted: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    last_duration_ms: int | None = None

    def failed(self, problem: IcomProblem) -> None:
        self.failures[problem.value] = self.failures.get(problem.value, 0) + 1


def _no_writer() -> asyncio.Event:
    event = asyncio.Event()
    event.set()
    return event


@dataclass(eq=False)
class _Turns:
    """The queue of one gateway address, shared by all of its clients."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # P16.2: writes waiting for their turn; reads wait until none is left.
    writers: int = 0
    no_writer: asyncio.Event = field(default_factory=_no_writer)
    # When the next request may go out (the gap after the last one).
    earliest: float = 0.0


# Per event loop and address; a queue goes when its last client is gone.
_TURNS: weakref.WeakValueDictionary[
    tuple[asyncio.AbstractEventLoop | None, str, int], _Turns
] = weakref.WeakValueDictionary()


def _turns_of(host: str, port: int) -> _Turns:
    try:
        loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    key = (loop, host.strip("[]").lower(), port)
    turns = _TURNS.get(key)
    if turns is None:
        turns = _TURNS[key] = _Turns()
    return turns


class IcomClient:
    """GET requests of one gateway: serial, spaced, bounded."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        key: bytes,
        *,
        port: int = ICOM_PORT,
        gap: float | None = None,
        timeout: float | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._session = session
        self._host, self._port, self._key = host, port, key
        self._gap = REQUEST_GAP if gap is None else gap
        self._timeout = REQUEST_TIMEOUT if timeout is None else timeout
        self._sleep, self._clock = sleep, clock
        self._turns = _turns_of(host, port)
        self.metrics = IcomMetrics()

    def use_key(self, key: bytes) -> None:
        """Read on with another key (one proved on an answer of this gateway)."""
        self._key = key

    def _url(self, path: str) -> URL:
        return URL.build(
            scheme="http",
            host=self._host.strip("[]"),
            port=self._port,
            path=path,
            encoded=False,
        )

    async def get(self, path: str, *, first: bool = False) -> IcomReply:
        """Read one resource. Raises IcomError; never retries.

        ``first``: a read of a change (its checks right before and its
        read-back) goes before the reads that wait, like a write.
        """
        _check_path(path)
        if first:
            await self._writer_turn()
        else:
            await self._reader_turn()
        try:
            return await self._timed(lambda: self._read(path))
        finally:
            self._turns.lock.release()

    async def write(
        self, path: str, value: object, *, method: str = WRITE_METHOD
    ) -> int:
        """Send one value once (P16.2); returns the HTTP status of the answer.

        Raises IcomError for a refusal (a status other than 2xx, with the
        status), a timeout or a failed connection; it never sends again.
        Whether the value was applied is only known from a later read.
        ``method``: PUT only for the new private password (R-12).
        """
        _check_path(path)
        if method not in (WRITE_METHOD, "PUT"):
            raise ValueError("invalid_icom_method")
        body = encrypt(self._key, json.dumps({"value": value}).encode())
        await self._writer_turn()
        try:
            return await self._timed(lambda: self._send(path, body, method))
        finally:
            self._turns.lock.release()

    async def _writer_turn(self) -> None:
        """The lock for a write (or a read of a change), before the reads
        that wait."""
        turns = self._turns
        turns.writers += 1
        turns.no_writer.clear()
        try:
            await turns.lock.acquire()
        finally:
            turns.writers -= 1
            if not turns.writers:
                turns.no_writer.set()

    async def _reader_turn(self) -> None:
        """The lock for a read, after every write that is waiting."""
        turns = self._turns
        while True:
            await turns.no_writer.wait()
            await turns.lock.acquire()
            if not turns.writers:
                return
            turns.lock.release()

    async def _timed[T](self, request: Callable[[], Awaitable[T]]) -> T:
        """One request under the lock: the gap before it, metrics after it."""
        wait = self._turns.earliest - self._clock()
        if wait > 0:
            await self._sleep(wait)
        started = self._clock()
        self.metrics.requests += 1
        try:
            return await request()
        except IcomError as error:
            self.metrics.failed(error.problem)
            raise
        finally:
            self._turns.earliest = self._clock() + self._gap
            self.metrics.last_duration_ms = round((self._clock() - started) * 1000)

    async def _send(self, path: str, body: bytes, method: str = WRITE_METHOD) -> int:
        try:
            url = self._url(path)
        except ValueError:
            raise IcomError(IcomProblem.CONNECT, sent=False) from None
        try:
            async with self._session.request(
                method,
                url,
                data=body,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "User-Agent": USER_AGENT,
                },
                allow_redirects=False,
                skip_auto_headers=("Accept-Encoding",),
                timeout=aiohttp.ClientTimeout(
                    total=self._timeout, sock_connect=CONNECT_TIMEOUT
                ),
            ) as response:
                status = response.status
                response.close()
        except TimeoutError as err:
            # P16c: only a timeout of the connection itself sent nothing.
            raise IcomError(
                IcomProblem.TIMEOUT,
                sent=False if isinstance(err, aiohttp.ConnectionTimeoutError) else None,
            ) from None
        except aiohttp.ClientConnectorError:
            # The connection could not be made: the change never left.
            raise IcomError(IcomProblem.CONNECT, sent=False) from None
        except aiohttp.ClientError, OSError:
            raise IcomError(IcomProblem.CONNECT) from None
        if not 200 <= status < 300:
            raise IcomError(_status_problem(status), status)
        self.metrics.answered += 1
        return status

    async def _read(self, path: str) -> IcomReply:
        try:
            url = self._url(path)
        except ValueError:
            raise IcomError(IcomProblem.CONNECT) from None
        try:
            async with self._session.get(
                url,
                headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                allow_redirects=False,
                # The gateway's small web server is not asked for compression.
                skip_auto_headers=("Accept-Encoding",),
                timeout=aiohttp.ClientTimeout(
                    total=self._timeout, sock_connect=CONNECT_TIMEOUT
                ),
            ) as response:
                status = response.status
                if status != 200:
                    delay = (
                        _retry_after(response.headers.get("Retry-After"))
                        if status in (429, 503)
                        else None
                    )
                    response.close()
                    raise IcomError(_status_problem(status), status, delay)
                body = await _bounded(response)
        except IcomError:
            raise
        except TimeoutError:
            raise IcomError(IcomProblem.TIMEOUT) from None
        except aiohttp.ClientError, OSError:
            raise IcomError(IcomProblem.CONNECT) from None
        return self._decoded(body)

    def _decoded(self, body: bytes) -> IcomReply:
        try:
            reply = decode_answer(self._key, body)
        except IcomError as error:
            if error.problem is IcomProblem.UNUSABLE:
                # A text of this gateway that is no JSON object: the key
                # fits, only this answer cannot be used.
                self.metrics.answered += 1
                self.metrics.decrypted += 1
            raise
        self.metrics.answered += 1
        self.metrics.decrypted += 1
        return reply


def _check_path(path: str) -> None:
    if not path.startswith("/") or "?" in path or "#" in path:
        raise ValueError("invalid_icom_path")


def _status_problem(status: int) -> IcomProblem:
    if status in (404, 405, 406):
        return IcomProblem.NOT_FOUND
    if status in (401, 403):
        return IcomProblem.FORBIDDEN
    if status in (429, 503):
        return IcomProblem.BUSY
    if 300 <= status < 400:
        return IcomProblem.INVALID_RESPONSE
    return IcomProblem.HTTP_ERROR


async def _bounded(response: aiohttp.ClientResponse) -> bytes:
    """The body, read in parts; one over the limit is no answer."""
    declared = response.content_length
    if declared is not None and declared > MAX_BODY_BYTES:
        response.close()
        raise IcomError(IcomProblem.INVALID_RESPONSE, 200)
    parts: list[bytes] = []
    size = 0
    async for chunk in response.content.iter_chunked(_CHUNK):
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            response.close()
            raise IcomError(IcomProblem.INVALID_RESPONSE, 200)
        parts.append(chunk)
    return b"".join(parts)
