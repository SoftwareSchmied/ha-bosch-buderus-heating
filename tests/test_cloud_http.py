"""R6: the shared cloud transport and its rules per cloud (Plan 3.8).

The rules of a cloud (``TransportRules``) say how its credential travels,
whether it has a brake, who sees the answer headers and whether a write may
be repeated; the rest is the same for every cloud. Every case sends real
requests to a loopback server: a dropped connection is a server that closes
the connection after it read the request, so the write may have been applied.
"""

from __future__ import annotations

import asyncio
import json
import logging
import pickle
import traceback
from collections import Counter
from collections.abc import Mapping
from contextlib import AsyncExitStack, suppress
from dataclasses import replace
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.cloud_http import (
    MAX_PROBLEM_BYTES,
    REDACTED,
    CloudHttpTransport,
    ErrorAnswer,
    ProblemDetails,
    SecretValue,
    TransportRules,
    build_query,
    encode_gateway_id,
    encode_path,
    raise_http_error,
)
from custom_components.bosch_buderus_heating.pointt import (
    PointTError,
    RateLimited,
    RetryPolicy,
    ServiceUnavailable,
    UnexpectedHttpStatus,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import ResourceNotFound
from custom_components.bosch_buderus_heating.pointt.models import AuthTokens
from custom_components.bosch_buderus_heating.pointt.redaction import safe_log_line
from custom_components.bosch_buderus_heating.pointt.session_manager import (
    RefreshAttempt,
    TokenManager,
)
from custom_components.bosch_buderus_heating.pointt.transport import (
    HTTP_STATUS_ERRORS,
    WRITE_TRANSACTION_SCOPE,
    PointTTransport,
    RateLimitBackoff,
)
from tests.test_cloud_http_characterization import loopback

pytestmark = pytest.mark.usefixtures("socket_enabled")

SECRET = "synthetic-key-r6-0123456789"


async def no_sleep(_delay: float) -> None:
    return None


def other_cloud(**changes: Any) -> TransportRules:
    """The rules of a cloud like the Open Web API: a key header, no brake."""
    rules = TransportRules(
        status_table={},
        retry=RetryPolicy(),
        brake=None,
        scope=WRITE_TRANSACTION_SCOPE,
        credential_header="x-api-key",
    )
    return replace(rules, **changes)


def transport_for(
    session: aiohttp.ClientSession, url: str, rules: TransportRules
) -> CloudHttpTransport:
    return CloudHttpTransport(
        session, rules, base_url=url, user_agent="synthetic-agent/1", sleep=no_sleep
    )


class DroppingServer:
    """Reads each request whole, counts it per method, then drops the
    connection without an answer (the request may have been applied)."""

    def __init__(self, *, answer_reads: bool = False) -> None:
        self.received: Counter[str] = Counter()
        self.answer_reads = answer_reads

    async def __call__(self, request: web.Request) -> web.StreamResponse:
        self.received[request.method] += 1
        await request.read()
        if self.answer_reads and request.method == "GET":
            return web.json_response({"value": 1})
        assert request.transport is not None
        request.transport.close()
        return web.Response(status=204)


# ------------------------------------------------------------ rules per cloud


async def test_another_cloud_sends_its_key_in_its_own_header_only() -> None:
    """R6-S05: the credential travels only in the header of the rules."""
    seen: list[web.Request] = []
    bodies: list[bytes] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        seen.append(request)
        bodies.append(await request.read())
        return web.json_response({"value": 1})

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(session, url, other_cloud())
        answer, _sequence = await transport.request(
            "PUT",
            "gateways/1/resource/a?x=1",
            SecretValue(SECRET),
            json_body={"value": 2},
        )
    assert answer == {"value": 1}
    (request,) = seen
    assert request.headers.get("x-api-key") == SECRET
    assert "Authorization" not in request.headers
    assert request.headers["User-Agent"] == "synthetic-agent/1"
    assert SECRET not in request.raw_path
    assert SECRET.encode() not in bodies[0]


async def test_the_app_rules_keep_the_app_header_table_and_brake() -> None:
    """R6-S06: the app transport is the shared one with the app's rules."""
    backoff = RateLimitBackoff()
    async with aiohttp.ClientSession() as session:
        transport = PointTTransport(session, backoff=backoff)
        rules = transport.rules
    assert isinstance(transport, CloudHttpTransport)
    assert rules.credential_header == "Authorization"
    assert rules.credential_scheme == "Bearer "
    assert rules.brake is backoff is transport.backoff
    assert rules.status_table is HTTP_STATUS_ERRORS
    assert rules.scope is WRITE_TRANSACTION_SCOPE
    assert rules.header_observer is None


@pytest.mark.parametrize("brake", [False, True])
async def test_a_rate_limit_starts_the_brake_only_where_the_rules_have_one(
    brake: bool,
) -> None:
    """R6-S07: with a brake the next request waits for the pause without a
    request; without one (the Open Web API, M-55) it is sent."""
    hits = 0

    async def handler(request: web.Request) -> web.StreamResponse:
        nonlocal hits
        hits += 1
        if hits == 1:
            return web.Response(status=429, headers={"Retry-After": "600"})
        return web.json_response({"value": 1})

    backoff = RateLimitBackoff()
    rules = other_cloud(
        status_table=HTTP_STATUS_ERRORS, brake=backoff if brake else None
    )
    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(session, url, rules)
        with pytest.raises(RateLimited):
            await transport.request("GET", "a", SecretValue(SECRET))
        if brake:
            with pytest.raises(RateLimited):
                await transport.request("GET", "a", SecretValue(SECRET))
            assert backoff.remaining > 500
        else:
            assert (await transport.request("GET", "a", SecretValue(SECRET)))[0] == {
                "value": 1
            }
            assert backoff.remaining == 0
    assert hits == (1 if brake else 2)


async def test_the_header_observer_sees_every_answer_before_its_error() -> None:
    """R6-S08: the observer gets status and headers of each answer, also of
    an error; a request that got no answer reports nothing."""
    statuses = iter([200, 404, 429, 503])
    observed: list[tuple[int, str | None]] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        status = next(statuses)
        return web.Response(
            status=status,
            headers={"RateLimit": f'"default";a={status};w=1'},
            body=b"{}" if status == 200 else None,
            content_type="application/json",
        )

    def observe(status: int, headers: Mapping[str, str]) -> None:
        observed.append((status, headers.get("ratelimit")))

    rules = other_cloud(status_table=HTTP_STATUS_ERRORS, header_observer=observe)
    async with aiohttp.ClientSession() as session:
        async with loopback(handler) as url:
            transport = transport_for(session, url, rules)
            for _ in range(4):
                with suppress(PointTError):
                    await transport.request("GET", "g/resource/a", SecretValue(SECRET))
        with pytest.raises(ServiceUnavailable):
            await transport.request("GET", "g/resource/a", SecretValue(SECRET))
    assert observed == [
        (200, '"default";a=200;w=1'),
        (404, '"default";a=404;w=1'),
        (429, '"default";a=429;w=1'),
        (503, '"default";a=503;w=1'),
    ]


# --------------------------------------------------------- writes are sent once


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_a_dropped_write_reaches_the_server_once(method: str) -> None:
    """R6-S09 (OA-6 transport rule): the connection drops after the server
    read the write; the server got it exactly once, even with retries asked
    for and on a connection that was used before."""
    server = DroppingServer(answer_reads=True)
    async with aiohttp.ClientSession() as session, loopback(server) as url:
        transport = transport_for(session, url, other_cloud())
        # A read first, so the write goes over a kept-alive connection.
        await transport.request("GET", "a", SecretValue(SECRET))
        with pytest.raises(ServiceUnavailable) as caught:
            await transport.request(
                method,
                "gateways/1/resource/a",
                SecretValue(SECRET),
                json_body={"value": 1} if method == "PUT" else None,
                retryable=True,
            )
        metrics = transport.metrics.snapshot()
    assert server.received[method] == 1
    assert caught.value.request_sent is None  # sent, the outcome is unknown
    assert metrics["requests_by_method"] == {"GET": 1, method: 1}
    assert metrics["retry_attempts"] == 0


@pytest.mark.parametrize("answer", ["drop", 503])
async def test_the_app_never_repeats_a_write_even_when_asked(answer: str | int) -> None:
    """R6-S16 (BA-4 proposal): the app rules send a write once too, also when
    a caller asks for retries; a dropped connection or a server error after
    the write is reported, never repeated."""
    received = 0

    async def handler(request: web.Request) -> web.StreamResponse:
        nonlocal received
        received += 1
        await request.read()
        if answer == "drop":
            assert request.transport is not None
            request.transport.close()
            return web.Response(status=204)
        return web.Response(status=int(answer))

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = PointTTransport(session, base_url=url, sleep=no_sleep)
        with pytest.raises(ServiceUnavailable):
            await transport.request_json(
                "PUT", "a", "synthetic", json_body={"value": 1}, retryable=True
            )
    assert received == 1
    assert transport.rules.write_once


@pytest.mark.parametrize("status", [500, 503, 504])
async def test_a_write_with_a_server_error_is_not_repeated(status: int) -> None:
    """R6-S10: with ``write_once`` a server error after a write is reported,
    never repeated by the own retry loop, whatever the caller asks."""
    received = 0

    async def handler(request: web.Request) -> web.StreamResponse:
        nonlocal received
        received += 1
        await request.read()
        return web.Response(status=status)

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(session, url, other_cloud())
        with pytest.raises(ServiceUnavailable):
            await transport.request(
                "PUT", "a", SecretValue(SECRET), json_body={"v": 1}, retryable=True
            )
    assert received == 1


async def test_a_dropped_read_is_repeated_by_the_own_loop_only() -> None:
    """R6-S11: a retryable read is repeated once by the counted loop; the
    bulk read counts as a read."""
    server = DroppingServer()
    async with aiohttp.ClientSession() as session, loopback(server) as url:
        transport = transport_for(session, url, other_cloud())
        with pytest.raises(ServiceUnavailable):
            await transport.request("GET", "a", SecretValue(SECRET), retryable=True)
        with pytest.raises(ServiceUnavailable):
            await transport.request(
                "POST", "bulk", SecretValue(SECRET), json_body=[], retryable=True
            )
        metrics = transport.metrics.snapshot()
    assert server.received == {"GET": 2, "POST": 2}
    assert metrics["retry_attempts"] == 2


async def test_the_http_library_alone_would_send_a_dropped_write_twice() -> None:
    """R6-S12: why the rule exists. aiohttp 3.14 sends PUT again after a
    dropped connection when nothing stops it; through the transport the same
    server gets it once."""
    alone = DroppingServer()
    async with aiohttp.ClientSession() as session, loopback(alone) as url:
        with pytest.raises(aiohttp.ServerDisconnectedError):
            async with session.put(f"{url}/a", json={"value": 1}):
                pass
    shared = DroppingServer()
    async with aiohttp.ClientSession() as session, loopback(shared) as url:
        with pytest.raises(ServiceUnavailable):
            await transport_for(session, url, other_cloud()).request(
                "PUT", "a", SecretValue(SECRET), json_body={"value": 1}
            )
    assert alone.received["PUT"] == 2
    assert shared.received["PUT"] == 1


# ------------------------------------------------------------- query and path


def test_queries_and_paths_are_built_by_pure_functions() -> None:
    """R6-S13: every name and value of a query is encoded (``..``, ``/``,
    ``%2F``, ``&``, ``=``); a path is encoded segment by segment."""
    assert build_query({"next": "../x/%2F y"}) == "next=..%2Fx%2F%252F+y"
    assert build_query({"a": "1&b=2"}) == "a=1%26b%3D2"
    assert build_query([("b", "2"), ("a", "1")]) == "b=2&a=1"
    assert build_query({"i": "2026-12-24T00:00:00/x"}, safe=":/") == (
        "i=2026-12-24T00:00:00/x"
    )
    assert encode_path("/a b/c%2Fd/..") == "a%20b/c%252Fd/.."
    assert encode_gateway_id(" g w/1 ") == "g%20w%2F1"
    for bad in ("", " ", ".", "..", "a\x00b"):
        with pytest.raises(ValueError):
            encode_gateway_id(bad)


# -------------------------------------------------- AR-11: no secret anywhere


def test_a_hidden_value_never_shows_in_a_text() -> None:
    """AR-11: repr, str, formatting and containers show ``<redacted>``;
    pickling is refused; only reveal() gives the secret."""
    secret = SecretValue(SECRET)
    texts = [
        repr(secret),
        str(secret),
        f"{secret}",
        f"{secret!r}",
        f"{secret:>40}",
        "%s %r" % (secret, secret),  # noqa: UP031 - the old formatting too
        "{}".format(secret),  # noqa: UP032 - str.format too
        repr([secret, {"key": secret}]),
    ]
    assert all(SECRET not in text for text in texts)
    assert repr(secret) == REDACTED
    assert secret.reveal() == SECRET
    with pytest.raises(TypeError):
        pickle.dumps(secret)
    with pytest.raises(TypeError):
        SecretValue(b"bytes")  # type: ignore[arg-type]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("cloud", ["app", "other"])
@pytest.mark.parametrize("method", ["GET", "PUT"])
async def test_no_redirect_is_followed_so_the_key_stays_home(
    status: int, cloud: str, method: str
) -> None:
    """AR-11 (M-R6): a redirect to another address is an error; the other
    address gets no request and the credential stays at home."""
    elsewhere: list[web.Request] = []

    async def other(request: web.Request) -> web.StreamResponse:
        elsewhere.append(request)
        return web.json_response({"value": "elsewhere"})

    async with loopback(other) as other_url:

        async def handler(request: web.Request) -> web.StreamResponse:
            await request.read()
            return web.Response(status=status, headers={"Location": f"{other_url}/x"})

        async with aiohttp.ClientSession() as session, loopback(handler) as url:
            body = {"value": 1} if method == "PUT" else None
            with pytest.raises(UnexpectedHttpStatus) as caught:
                if cloud == "app":
                    await PointTTransport(session, base_url=url).request_json(
                        method, "a", SECRET, json_body=body
                    )
                else:
                    await transport_for(session, url, other_cloud()).request(
                        method, "a", SecretValue(SECRET), json_body=body
                    )
    assert caught.value.status == status
    assert elsewhere == []


def test_a_redirect_is_an_error_whatever_the_status_table_says() -> None:
    """AR-11: the redirect lock is central, not a line of a status table."""
    table = {302: lambda status, headers, path: RateLimited(1.0)}
    with pytest.raises(PointTError) as caught:
        raise_http_error(table, 302, {"Location": "/x"}, None)  # type: ignore[dict-item]
    assert type(caught.value) is UnexpectedHttpStatus


def _all_texts(err: BaseException) -> str:
    """Everything a log or a debugger could show of an error and its causes."""
    parts = traceback.format_exception(err)
    seen: BaseException | None = err
    while seen is not None:
        parts += [repr(seen), str(seen), repr(getattr(seen, "__dict__", ""))]
        seen = seen.__cause__ or seen.__context__
    return "\n".join(parts)


@pytest.mark.parametrize("answer", [401, 403, 429, 500, "drop", "refused"])
async def test_no_key_in_an_error_or_a_log(
    answer: int | str, caplog: pytest.LogCaptureFixture
) -> None:
    """AR-11: neither the error (with its causes) nor any log record at
    DEBUG level of any logger shows the credential."""
    caplog.set_level(logging.DEBUG)

    async def handler(request: web.Request) -> web.StreamResponse:
        await request.read()
        if answer == "drop":
            assert request.transport is not None
            request.transport.close()
            return web.Response(status=204)
        return web.Response(status=int(answer), headers={"Retry-After": "60"})

    errors: list[BaseException] = []
    async with aiohttp.ClientSession() as session, AsyncExitStack() as stack:
        if answer == "refused":
            async with loopback(handler) as closed:
                target = closed
        else:
            target = await stack.enter_async_context(loopback(handler))
        rules = other_cloud(status_table=HTTP_STATUS_ERRORS)
        with pytest.raises(PointTError) as caught:
            await transport_for(session, target, rules).request(
                "PUT", "a", SecretValue(SECRET), json_body={"v": 1}
            )
        errors.append(caught.value)
        with pytest.raises(PointTError) as caught:
            await PointTTransport(session, base_url=target).request_json(
                "PUT", "a", SECRET, json_body={"v": 1}
            )
        errors.append(caught.value)
    assert all(SECRET not in _all_texts(err) for err in errors)
    assert all(SECRET not in record.getMessage() for record in caplog.records)
    assert SECRET not in caplog.text


@pytest.mark.parametrize("cloud", ["app", "other"])
async def test_an_unreadable_answer_leaves_no_key_behind(cloud: str) -> None:
    """AR-11: an answer the HTTP library cannot read raises an error that
    holds the request headers; the transport's error neither keeps it as its
    cause nor as its context."""
    received = 0

    async def answer(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal received
        received += 1
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 abc Broken\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(answer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    try:
        async with aiohttp.ClientSession() as session:
            with pytest.raises(ServiceUnavailable) as caught:
                if cloud == "app":
                    await PointTTransport(session, base_url=url).request_json(
                        "GET", "a", SECRET
                    )
                else:
                    await transport_for(session, url, other_cloud()).request(
                        "GET", "a", SecretValue(SECRET)
                    )
    finally:
        server.close()
        await server.wait_closed()
    assert received == 1
    assert caught.value.request_sent is None
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert SECRET not in _all_texts(caught.value)


@pytest.mark.parametrize(
    "line",
    [
        "x-api-key: plainvalue",
        'headers {"x-api-key": "plainvalue"}',
        "X-Api-Key=plainvalue sent",
        "api_key=plainvalue",
        "apiKey 'plainvalue'",
        "API key plainvalue rejected",
    ],
    ids=["header", "json", "equals", "snake", "quoted", "words"],
)
def test_the_key_of_an_interface_in_a_log_line_is_hidden(line: str) -> None:
    """AR-11 (Plan 3.19): the value after an API key name goes, also in the
    forms ``x-api-key``, ``api_key`` and with quotes, even when it looks
    like a plain word."""
    shown = safe_log_line(f"update {line} done")
    assert shown is not None
    assert "plainvalue" not in shown
    assert "[id]" in shown
    assert shown.startswith("update ")


# ------------------------------------ hooks for the backup access (OA-RES)


def test_the_rest_of_the_app_pause_is_readable_and_heard_by_each_listener(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """R6-S14 (OA-RES T3): ``remaining`` tells the rest of the pause; every
    start or extension reaches the store's ``on_change`` and each listener,
    a shorter pause none; a pause restored after a restart reaches each
    listener but not the store (OA-1, RV-R6 K3); a failing listener changes
    nothing."""
    now = [1000.0]
    backoff = RateLimitBackoff(clock=lambda: now[0])
    calls: list[str] = []
    backoff.on_change = lambda: calls.append("store")

    def broken() -> None:
        calls.append("broken")
        raise RuntimeError("listener failed")

    backoff.add_listener(lambda: calls.append(f"a:{round(backoff.remaining)}"))
    backoff.add_listener(broken)
    remove_b = backoff.add_listener(lambda: calls.append("b"))
    caplog.set_level(logging.DEBUG)

    backoff.activate(1800)
    assert backoff.remaining == 1800
    assert calls == ["store", "a:1800", "broken", "b"]
    assert "A listener of the cloud pause failed" in caplog.text

    calls.clear()
    now[0] += 600
    assert backoff.remaining == 1200
    backoff.activate(100)  # shorter than what is left: no change
    assert calls == []
    backoff.restore(600)  # loaded from storage, shorter than what is left
    assert calls == []
    backoff.restore(7200)  # loaded from storage: the listeners hear it
    assert calls == ["a:7200", "broken", "b"]
    assert backoff.restored
    assert round(backoff.remaining) == 7200

    calls.clear()

    remove_b()
    remove_b()  # removing twice is harmless
    backoff.activate(9000)
    assert calls == ["store", "a:9000", "broken"]


async def test_a_rate_limit_of_the_app_reaches_the_pause_listeners() -> None:
    """R6-S14 (OA-RES T3), over a real request: the 429 of the app cloud
    starts the brake and its listeners read the rest of the pause."""
    heard: list[float] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        return web.Response(status=429, headers={"Retry-After": "1800"})

    backoff = RateLimitBackoff()
    backoff.add_listener(lambda: heard.append(backoff.remaining))
    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        with pytest.raises(RateLimited):
            await PointTTransport(session, base_url=url, backoff=backoff).request_json(
                "GET", "a", "synthetic"
            )
    assert len(heard) == 1
    assert 1790 < heard[0] <= 1800


class _Refresh:
    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)

    async def refresh(self, refresh_token: str, **_: object) -> AuthTokens:
        if self.errors:
            raise self.errors.pop(0)
        return AuthTokens("fresh", "rotated", expires_at=5000.0)


async def test_each_renewal_attempt_reaches_the_listeners_next_to_the_observer() -> (
    None
):
    """R6-S15 (OA-RES T4): every finished renewal attempt reaches the one
    diagnostics observer and each listener; a failing listener changes
    nothing, a removed one and a closed manager hear nothing."""
    observed: list[RefreshAttempt] = []
    heard: list[str] = []
    waited = [0.0]
    manager = TokenManager(
        _Refresh(ServiceUnavailable(503)),
        AuthTokens("old", "refresh", expires_at=1000.0),
        lambda tokens: None,
        clock=lambda: 1000.0,
        observer=observed.append,
        retry_clock=lambda: waited[0],
        sleep=no_sleep,
    )

    def broken(_attempt: RefreshAttempt) -> None:
        raise RuntimeError("listener failed")

    manager.add_refresh_listener(lambda attempt: heard.append(attempt.outcome))
    manager.add_refresh_listener(broken)
    with pytest.raises(PointTError):
        await manager.get_access_token()
    assert [attempt.outcome for attempt in observed] == heard
    assert heard and heard[-1] != "success"

    observed.clear()
    heard.clear()
    waited[0] += 3600  # the wait after the failure is over
    assert await manager.get_access_token() == "fresh"
    assert [attempt.outcome for attempt in observed] == heard == ["success"]

    remove = manager.add_refresh_listener(lambda attempt: heard.append("removed"))
    remove()
    manager.close()
    assert heard == ["success"]


async def test_a_listener_works_without_the_diagnostics_observer() -> None:
    """R6-S15 (OA-RES T4): a listener alone gets the attempts too."""
    heard: list[str] = []
    manager = TokenManager(
        _Refresh(),
        AuthTokens("old", "refresh", expires_at=1000.0),
        lambda tokens: None,
        clock=lambda: 1000.0,
    )
    manager.add_refresh_listener(lambda attempt: heard.append(attempt.outcome))
    assert await manager.get_access_token() == "fresh"
    assert heard == ["success"]


# ------------------------------------------------- OA-1: problem+json, observer


def _problem_answer(body: bytes | None, *, content_type: str, headers=None):
    async def handler(_request: web.Request) -> web.StreamResponse:
        return web.Response(
            status=404, body=body, headers=headers or {}, content_type=content_type
        )

    return handler


async def test_the_problem_details_reach_the_error_factory_without_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-1-S01 (Plan 3.12, 3.19): with an error factory the transport reads
    status, type and request ID of a problem+json body (the ID also from
    x-request-id); detail and title reach neither the error nor a log line,
    the request ID shows only masked at DEBUG."""
    caplog.set_level(logging.DEBUG)
    seen: list[ErrorAnswer] = []

    def factory(answer: ErrorAnswer) -> PointTError:
        seen.append(answer)
        return UnexpectedHttpStatus(answer.status)

    request_id = "a" * 32
    body = json.dumps(
        {
            "type": "about:blank",
            "title": "synthetic-title-text",
            "status": 404,
            "detail": "synthetic-detail-text",
            "requestId": request_id,
        }
    ).encode()
    cases = [
        (body, "application/problem+json", None),
        (
            b"<html>synthetic-detail-text</html>",
            "text/html",
            {"x-request-id": "b" * 32},
        ),
        (b"x" * (MAX_PROBLEM_BYTES + 1), "application/problem+json", None),
        (b"{broken", "application/json", None),
    ]
    async with aiohttp.ClientSession() as session:
        for raw, content_type, headers in cases:
            handler = _problem_answer(raw, content_type=content_type, headers=headers)
            async with loopback(handler) as url:
                transport = transport_for(
                    session, url, other_cloud(error_factory=factory)
                )
                with pytest.raises(UnexpectedHttpStatus) as caught:
                    await transport.request(
                        "put", "g/resource/a", SecretValue(SECRET), resource_path="/a"
                    )
                assert "synthetic-" not in _all_texts(caught.value)
    assert [answer.method for answer in seen] == ["PUT"] * 4
    assert [answer.path for answer in seen] == ["/a"] * 4
    assert seen[0].problem == ProblemDetails(404, "about:blank", request_id)
    assert seen[1].problem == ProblemDetails(None, None, "b" * 32)
    assert seen[2].problem is None and seen[3].problem is None
    assert seen[0].headers["Content-Type"].startswith("application/problem+json")
    assert "synthetic-detail-text" not in caplog.text
    assert "synthetic-title-text" not in caplog.text
    assert request_id not in caplog.text and "b" * 32 not in caplog.text
    assert caplog.text.count("Cloud answer HTTP 404, request [") == 2


async def test_the_app_rules_keep_their_status_table() -> None:
    """OA-1-S01: without an error factory (the app cloud) the status table
    decides as before, whatever problem body the answer has."""
    reads: list[int] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        reads.append(1)
        return web.Response(
            status=404, body=b'{"detail": "x"}', content_type="application/problem+json"
        )

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(
            session, url, other_cloud(status_table=HTTP_STATUS_ERRORS)
        )
        with pytest.raises(PointTError) as caught:
            await transport.request("GET", "g/resource/a", SecretValue(SECRET))
    assert type(caught.value) is ResourceNotFound
    assert reads == [1]


async def test_a_failing_header_observer_never_stops_a_request(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-1-S02 (RV-R6): an exception of the header observer is caught and
    logged at DEBUG with its type only; the answer is used."""
    caplog.set_level(logging.DEBUG)

    async def handler(_request: web.Request) -> web.StreamResponse:
        return web.json_response({"value": 7})

    def observe(_status: int, _headers: Mapping[str, str]) -> None:
        raise RuntimeError("synthetic-observer-failure")

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(session, url, other_cloud(header_observer=observe))
        try:
            answer, _sequence = await transport.request(
                "GET", "g/resource/a", SecretValue(SECRET)
            )
        except RuntimeError:
            pytest.fail("the error of the observer stopped the request")
    assert answer == {"value": 7}
    assert "observer of the answer headers failed (RuntimeError)" in caplog.text
    assert "synthetic-observer-failure" not in caplog.text


async def test_a_problem_body_in_several_chunks_is_read_whole() -> None:
    """OA-1-S01: a problem+json body that comes in several chunks is read
    up to its end (or the limit), not only its first chunk."""
    seen: list[ErrorAnswer] = []

    def factory(answer: ErrorAnswer) -> PointTError:
        seen.append(answer)
        return UnexpectedHttpStatus(answer.status)

    body = json.dumps(
        {"type": "about:blank", "status": 404, "requestId": "c" * 32, "pad": "x" * 2000}
    ).encode()

    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(
            status=404, headers={"Content-Type": "application/problem+json"}
        )
        await response.prepare(request)
        for start in range(0, len(body), 500):
            await response.write(body[start : start + 500])
            await asyncio.sleep(0.01)
        await response.write_eof()
        return response

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = transport_for(session, url, other_cloud(error_factory=factory))
        with pytest.raises(UnexpectedHttpStatus):
            await transport.request("GET", "g/resource/a", SecretValue(SECRET))
    assert seen[0].problem == ProblemDetails(404, "about:blank", "c" * 32)
