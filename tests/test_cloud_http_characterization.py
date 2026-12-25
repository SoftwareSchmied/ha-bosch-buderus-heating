"""R6-S01…S04: the app transport of today, recorded before the shared
CloudHttpTransport (Plan 3.8; R6 changes no behaviour).

Each case sends real requests to a loopback server and records what can be
seen from outside: the error and its fields, how often the server was
reached (also a redirect target), whether the account brake started, the
request metrics and the requests on the wire (method, path with query, the
headers the transport sets, the body). The answers were recorded with the
code before the refactor (tests/fixtures/characterization/r6_transport.json).
Recording again is a deliberate step: BBH_RECORD_R6=1 writes the file.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.pointt import (
    PointTClient,
    RetryPolicy,
)
from custom_components.bosch_buderus_heating.pointt.const import DEFAULT_USER_AGENT
from custom_components.bosch_buderus_heating.pointt.transport import (
    PointTTransport,
    RateLimitBackoff,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

ROOT = Path(__file__).resolve().parents[1]
RECORDED = ROOT / "tests" / "fixtures" / "characterization" / "r6_transport.json"
TOKEN = "synthetic-access-r6"
STATUSES = (
    200, 204, 301, 302, 307, 400, 401, 403, 404, 406, 408, 418, 423, 428, 429,
    499, 500, 502, 503, 504,
)  # fmt: skip
# (name, method, path, retryable, body)
REQUESTS = (
    ("read_retryable", "GET", "gateways/gw-1/resource/a/b", True, None),
    ("read_once", "GET", "gateways/gw-1/resource/a/b", False, None),
    ("bulk_retryable", "POST", "bulk", True, [{"gatewayId": "gw-1"}]),
    ("put", "PUT", "gateways/gw-1/resource/a/b", False, {"value": 1}),
    ("delete", "DELETE", "gateways/gw-1/resource/a/b", False, None),
    ("post", "POST", "gateways/gw-1/resource/a/b", False, {"value": 1}),
)
METRICS = (
    "requests_total",
    "requests_successful",
    "retry_attempts",
    "outcomes",
    "requests_by_method",
    "requests_by_category",
    "responses_by_status_class",
    "writes_by_path_category",
    "resource_errors_by_path_category",
    "rate_limit_events",
)

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@asynccontextmanager
async def loopback(handler: Handler) -> AsyncIterator[str]:
    """One loopback server that answers every path with ``handler``."""
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    assert site._server is not None
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        await runner.cleanup()


async def _no_sleep(_delay: float) -> None:
    return None


def _error(err: BaseException | None) -> dict[str, Any] | None:
    if err is None:
        return None
    retry_after = getattr(err, "retry_after", None)
    return {
        "type": type(err).__name__,
        "status": getattr(err, "status", None),
        "path": getattr(err, "path", None),
        "retry_after": None if retry_after is None else round(retry_after),
        "request_sent": getattr(err, "request_sent", "absent"),
    }


def _metrics(transport: PointTTransport) -> dict[str, Any]:
    snapshot = transport.metrics.snapshot()
    return {key: snapshot[key] for key in METRICS}


async def _status_case(
    session: aiohttp.ClientSession, request: tuple[Any, ...], status: int, variant: str
) -> dict[str, Any]:
    name, method, path, retryable, body = request
    hits: Counter[str] = Counter()

    async def handler(incoming: web.Request) -> web.StreamResponse:
        hits[incoming.path] += 1
        await incoming.read()
        if incoming.path == "/elsewhere":
            return web.json_response({"value": "redirected"})
        headers: dict[str, str] = {}
        if status in (301, 302, 307):
            headers["Location"] = "/elsewhere"
        if status == 429 and variant == "retry_after":
            headers["Retry-After"] = "120"
        if status == 200:
            if variant == "not_json":
                return web.Response(body=b"not-json", content_type="application/json")
            if variant == "empty":
                return web.Response(body=b"", content_type="application/json")
            return web.json_response({"value": 1})
        if status == 204:
            return web.Response(status=204)
        return web.Response(status=status, headers=headers, body=b'{"error": 1}')

    async with loopback(handler) as url:
        now = [1000.0]
        backoff = RateLimitBackoff(clock=lambda: now[0])
        transport = PointTTransport(
            session,
            base_url=url,
            retry_policy=RetryPolicy(),
            sleep=_no_sleep,
            backoff=backoff,
        )
        error: BaseException | None = None
        answer: Any = None
        try:
            answer, sequence = await transport.request_json_with_sequence(
                method,
                path,
                TOKEN,
                json_body=body,
                retryable=retryable,
                resource_path="/a/b" if "resource" in path else None,
            )
        except Exception as err:
            error = err
            sequence = None
    return {
        "case": f"{name}/{status}/{variant}",
        "answer": answer,
        "sequence": sequence,
        "error": _error(error),
        "hits": dict(sorted(hits.items())),
        "brake_seconds": round(backoff.remaining),
        "metrics": _metrics(transport),
    }


async def _status_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    async with aiohttp.ClientSession() as session:
        for request in REQUESTS:
            for status in STATUSES:
                variants = ["plain"]
                if status == 429:
                    variants.append("retry_after")
                if status == 200:
                    variants += ["not_json", "empty"]
                for variant in variants:
                    cases.append(await _status_case(session, request, status, variant))
    return cases


async def _disconnect_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    async with aiohttp.ClientSession() as session:
        for name, method, path, retryable, body in REQUESTS:
            hits = 0

            async def handler(incoming: web.Request) -> web.StreamResponse:
                nonlocal hits
                hits += 1
                await incoming.read()
                assert incoming.transport is not None
                incoming.transport.close()
                return web.Response(status=204)

            async with loopback(handler) as url:
                transport = PointTTransport(
                    session, base_url=url, retry_policy=RetryPolicy(), sleep=_no_sleep
                )
                error: BaseException | None = None
                try:
                    await transport.request_json(
                        method, path, TOKEN, json_body=body, retryable=retryable
                    )
                except Exception as err:
                    error = err
            cases.append(
                {
                    "case": f"{name}/disconnect",
                    "error": _error(error),
                    "hits": hits,
                    "metrics": _metrics(transport),
                }
            )
        # Nobody listens: the request never left.
        async with loopback(lambda _request: _never()) as url:
            closed = url
        transport = PointTTransport(
            session, base_url=closed, retry_policy=RetryPolicy(), sleep=_no_sleep
        )
        error = None
        try:
            await transport.request_json("PUT", "x", TOKEN, json_body={"value": 1})
        except Exception as err:
            error = err
        cases.append(
            {
                "case": "put/refused",
                "error": _error(error),
                "metrics": _metrics(transport),
            }
        )
    return cases


async def _never() -> web.StreamResponse:
    raise AssertionError("no request is expected")


async def _wire_cases() -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def handler(incoming: web.Request) -> web.StreamResponse:
        raw = await incoming.read()
        headers = incoming.headers
        seen.append(
            {
                "method": incoming.method,
                "raw_path": incoming.raw_path,
                "body": raw.decode(),
                "header_names": sorted({name.lower() for name in headers}),
                "accept": headers.get("Accept"),
                "accept_charset": headers.get("Accept-Charset"),
                "authorization_is_bearer_token": (
                    headers.get("Authorization") == f"Bearer {TOKEN}"
                ),
                "content_type": headers.get("Content-Type"),
                "user_agent_is_default": headers.get("User-Agent")
                == DEFAULT_USER_AGENT,
            }
        )
        return web.json_response({})

    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        transport = PointTTransport(session, base_url=url + "/")
        await transport.request_json("GET", "/gateways/", TOKEN)
        await transport.request_json(
            "PUT", "gateways/g/resource/a", TOKEN, json_body={"value": "ä"}
        )
        await transport.request_json("POST", "bulk", TOKEN, json_body=[])
        await transport.request_json("DELETE", "gateways/g/resource/a", TOKEN)
    return seen


async def _client_cases() -> list[dict[str, Any]]:
    """The paths and queries the app client builds (gateway ID and path
    segments encoded, query parameters), as they reach the server."""
    results: list[dict[str, Any]] = []
    seen: list[str] = []

    async def handler(incoming: web.Request) -> web.StreamResponse:
        await incoming.read()
        seen.append(f"{incoming.method} {incoming.raw_path}")
        return web.json_response({})

    day = date(2026, 12, 24)
    calls: list[tuple[str, Callable[[PointTClient], Awaitable[Any]]]] = [
        ("gateway", lambda c: c.get_gateway("gw-1")),
        ("gateway_spaces", lambda c: c.get_gateway(" g w/1%2F ")),
        ("gateway_dots", lambda c: c.get_gateway("..")),
        ("gateway_dot", lambda c: c.get_gateway(".")),
        ("gateway_blank", lambda c: c.get_gateway("  ")),
        ("gateway_control", lambda c: c.get_gateway("g\x00w")),
        ("gateway_inner_dots", lambda c: c.get_gateway("a..b")),
        ("resource", lambda c: c.get_resource("gw-1", "/heatingCircuits/hc1/x")),
        ("resource_odd", lambda c: c.get_resource("gw-1", "/a b/c%2Fd/ü")),
        (
            "resource_query",
            lambda c: c.get_resource_query(
                "gw-1", "/dhwCircuits/dhw1/x", {"entry": 1, "date": "2026-12-24"}
            ),
        ),
        (
            "resource_query_odd",
            lambda c: c.get_resource_query("gw-1", "/a", {"next": "../x/%2F y"}),
        ),
        (
            "payload_query",
            lambda c: c.get_resource_payload("gw-1", "/a", {"next": "p/2"}),
        ),
        ("payload_plain", lambda c: c.get_resource_payload("gw-1", "/a")),
        (
            "recording",
            lambda c: c.get_recording("gw-1", "/recordings/heatSources/x", "2026-12"),
        ),
        ("firmware", lambda c: c.get_firmware_updates(" gw/1&x=y ")),
        ("tariff_hours", lambda c: c.get_tariff_hours("gw-1", 3, day)),
        ("price_info", lambda c: c.get_price_info("gw-1", day)),
        ("tariff_bridge", lambda c: c.get_tariff_bridge("gw-1", 3, "average")),
        ("tariff_prices", lambda c: c.get_tariff_prices("gw-1", 3, day)),
        ("put", lambda c: c.put_resource_value("gw-1", "/a/b c", 21.5)),
        ("delete", lambda c: c.delete_resource("gw-1", "/holidayMode/hm1")),
        ("holiday_put", lambda c: c.update_holiday_period("gw-1", 3, {"a": 1})),
        ("holiday_delete", lambda c: c.delete_holiday_period("gw-1", 3)),
        ("bulk", lambda c: c.get_resources_bulk("gw-1", ["/a", "/b"], chunk_size=1)),
    ]
    async with aiohttp.ClientSession() as session, loopback(handler) as url:
        for name, call in calls:
            client = PointTClient(session, TOKEN, base_url=url)
            seen.clear()
            error: BaseException | None = None
            try:
                await call(client)
            except Exception as err:
                error = err
            results.append(
                {
                    "case": name,
                    "requests": list(seen),
                    "error": None if error is None else type(error).__name__,
                }
            )
    return results


PARTS: dict[str, Callable[[], Awaitable[list[dict[str, Any]]]]] = {
    "status": _status_cases,
    "disconnect": _disconnect_cases,
    "wire": _wire_cases,
    "client": _client_cases,
}


async def _compare(part: str) -> None:
    now = await PARTS[part]()
    if os.environ.get("BBH_RECORD_R6") == "1":
        data: dict[str, Any] = (
            json.loads(RECORDED.read_text(encoding="utf-8"))
            if RECORDED.exists()
            else {}
        )
        data[part] = now
        RECORDED.parent.mkdir(parents=True, exist_ok=True)
        RECORDED.write_text(
            json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    frozen: dict[str, Any] = json.loads(RECORDED.read_text(encoding="utf-8"))
    assert now == frozen[part]


async def test_every_status_of_every_kind_of_request_is_answered_as_before() -> None:
    """R6-S01: status table, retries, brake and metrics of each request kind."""
    await _compare("status")


async def test_a_lost_connection_or_a_refused_one_is_answered_as_before() -> None:
    """R6-S02: a dropped connection is sent once (writes) or retried by the
    own loop (retryable reads); a refused connection sent nothing."""
    await _compare("disconnect")


async def test_the_requests_on_the_wire_are_as_before() -> None:
    """R6-S03: method, path, the headers the transport sets and the body."""
    await _compare("wire")


async def test_the_app_client_builds_its_paths_and_queries_as_before() -> None:
    """R6-S04: encoded gateway IDs, path segments and query parameters."""
    await _compare("client")
