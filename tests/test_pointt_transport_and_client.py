from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.cloud_http import (
    _read_limited,
    _validate_json,
)
from custom_components.bosch_buderus_heating.pointt import (
    InvalidPayload,
    PointTClient,
    RateLimited,
    ResourceError,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
    RetryPolicy,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
)
from custom_components.bosch_buderus_heating.pointt.const import (
    DEFAULT_USER_AGENT,
    MAX_RESPONSE_BYTES,
)
from custom_components.bosch_buderus_heating.pointt.models import AuthTokens
from custom_components.bosch_buderus_heating.pointt.transport import (
    PointTTransport,
    RateLimitBackoff,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")


async def test_startup_bulk_disables_network_retry_and_counts_actual_requests() -> None:
    calls = 0

    async def unavailable(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.Response(status=504)

    async with (
        serve([("POST", "/bulk", unavailable)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "synthetic", base_url=url)
        with pytest.raises(ServiceUnavailable):
            await client.get_resources_bulk(
                "gateway",
                ["/gateway/tosAccepted"],
                retryable=False,
                request_type="startup_metadata",
            )
        assert calls == 1
        metrics = client.metrics.snapshot()
        assert metrics["requests_total"] == 1
        assert metrics["requests_by_type"] == {"startup_metadata": 1}
        assert metrics["bulk_resource_paths_total"] == 1
        assert metrics["retry_attempts"] == metrics["fallback_requests"] == 0


@pytest.mark.parametrize("friendly", [False, True])
async def test_hour_of_polling_saves_metadata_paths_and_batch_boundary_requests(
    hass, friendly, caplog
):
    """Count real HTTP calls for a 30-path gateway and two metadata leaves."""
    import logging
    from datetime import UTC, datetime
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
    from custom_components.bosch_buderus_heating.coordinator import (
        BoschBuderusDataUpdateCoordinator,
        ResourceSnapshot,
    )
    from custom_components.bosch_buderus_heating.pointt import (
        Gateway,
        Resource,
        ResourceMetadata,
    )
    from custom_components.bosch_buderus_heating.resource_catalog import (
        PollGroup,
        poll_group,
    )
    from custom_components.bosch_buderus_heating.startup_data import CIRCUIT_COUNT_PATH
    from tests.ha_test_helpers import MockConfigEntry

    fast_paths = tuple(
        f"/heatingCircuits/hc{number}/roomtemperature" for number in range(1, 31)
    )
    caplog.set_level(logging.WARNING, logger="aiohttp.access")
    metadata_paths = ("/devices/synthetic/productName", CIRCUIT_COUNT_PATH)
    calls = []

    async def response(request: web.Request) -> web.Response:
        body = await request.json()
        paths = body[0]["resourcePaths"]
        calls.append(tuple(paths))
        return web.json_response(
            [
                {
                    "gatewayId": "synthetic",
                    "resourcePaths": [
                        {
                            "resourcePath": path,
                            "serverStatus": 200,
                            "gatewayResponse": {
                                "status": 200,
                                "payload": {
                                    "value": "MX400"
                                    if path == metadata_paths[0]
                                    else 2,
                                    "type": "stringValue"
                                    if path == metadata_paths[0]
                                    else "floatValue",
                                    "unit": "C" if path in fast_paths else "",
                                },
                            },
                        }
                        for path in paths
                    ],
                }
            ]
        )

    async with (
        serve([("POST", "/bulk", response)]) as url,
        aiohttp.ClientSession() as session,
    ):
        measurements = []
        for before in (True, False):
            calls.clear()
            client = PointTClient(session, "synthetic", base_url=url)
            entry = MockConfigEntry(domain=DOMAIN)
            entry.add_to_hass(hass)
            coordinator = BoschBuderusDataUpdateCoordinator(
                hass,
                client,
                Gateway("synthetic"),
                entry,
                PollingProfile.CLOUD_FRIENDLY if friendly else PollingProfile.STANDARD,
            )
            coordinator.resources = {
                path: Resource(
                    path,
                    value="MX400" if path == metadata_paths[0] else 2,
                    has_value=True,
                    metadata=ResourceMetadata(
                        resource_type="stringValue"
                        if path == metadata_paths[0]
                        else "floatValue",
                        unit="C" if path in fast_paths else None,
                    ),
                )
                for path in (*fast_paths, *metadata_paths)
            }
            coordinator.data = {
                path: ResourceSnapshot(resource, True, datetime.now(UTC))
                for path, resource in coordinator.resources.items()
            }
            coordinator._paths_by_group = {
                group: tuple(
                    path
                    for path, resource in coordinator.resources.items()
                    if poll_group(resource) is group
                )
                for group in coordinator._poll_intervals
            }
            if before:
                # The two reviewed leaves used the slow group before this change.
                coordinator._paths_by_group[PollGroup.SLOW] = metadata_paths
            coordinator._next_update = {
                group: interval.total_seconds()
                for group, interval in coordinator._poll_intervals.items()
            }
            with patch(
                "custom_components.bosch_buderus_heating.coordinator.monotonic",
                return_value=0.0,
            ) as clock:
                for minute in range(1, 61):
                    clock.return_value = minute * 60.0
                    coordinator.data = await coordinator._async_update_data()
            count = client.metrics.snapshot()
            measurements.append(
                (count["requests_total"], count["bulk_resource_paths_total"])
            )
            assert count["requests_total"] == len(calls)
            assert all(len(paths) <= 30 for paths in calls)
            if not before:
                assert not set(metadata_paths).intersection(
                    path for paths in calls for path in paths
                )
        slow_polls = 2 if friendly else 4
        fast_polls = 30 if friendly else 60
        assert measurements == [
            (fast_polls + slow_polls, fast_polls * 30 + slow_polls * 2),
            (fast_polls, fast_polls * 30),
        ]


async def test_startup_bulk_still_refreshes_a_rejected_key_once() -> None:
    calls = 0
    provider = AsyncMock()
    provider.get_access_token.side_effect = ["old-synthetic", "new-synthetic"]

    async def refresh(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return web.Response(status=401)
        return web.json_response(
            [
                {
                    "gatewayId": "gateway",
                    "resourcePaths": [
                        {
                            "resourcePath": "/gateway/tosAccepted",
                            "serverStatus": 200,
                            "gatewayResponse": {
                                "status": 200,
                                "payload": {"value": True},
                            },
                        }
                    ],
                }
            ]
        )

    async with (
        serve([("POST", "/bulk", refresh)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, provider, base_url=url)
        result = await client.get_resources_bulk(
            "gateway",
            ["/gateway/tosAccepted"],
            retryable=False,
            request_type="startup_metadata",
        )
        assert result[0].ok
        assert calls == 2
        assert client.metrics.requests_by_type["startup_metadata"] == 2
        provider.get_access_token.assert_awaited_with(
            force_refresh=True, rejected_token="old-synthetic"
        )


async def test_cancelled_http_read_is_counted_as_cancelled_and_releases_capacity() -> (
    None
):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def response(request: web.Request) -> web.Response:
        entered.set()
        await release.wait()
        return web.json_response({"value": 1})

    async with (
        serve([("GET", "/gateways/{gateway}/resource/system", response)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "synthetic", base_url=url, concurrency=1)
        task = asyncio.create_task(client.get_resource("gateway", "/system"))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        assert client.metrics.snapshot()["outcomes"] == {"cancelled": 1}
        assert client.metrics.snapshot()["requests_successful"] == 0
        assert (await client.get_resource("gateway", "/system")).value == 1


Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@asynccontextmanager
async def serve(routes: list[tuple[str, str, Handler]]) -> AsyncIterator[str]:
    app = web.Application()
    for method, path, handler in routes:
        app.router.add_route(method, path, handler)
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


@pytest.mark.parametrize(
    "delay, expected",
    [(None, 300), (0, 60), (float("inf"), 300), (7200, 7200), (99999, 86400), (90, 90)],
)
def test_account_backoff_is_bounded_and_expires(delay, expected) -> None:
    now = 10.0
    backoff = RateLimitBackoff(clock=lambda: now)
    backoff.activate(delay)
    with pytest.raises(RateLimited) as raised:
        backoff.raise_if_active()
    assert raised.value.retry_after == expected
    backoff.activate(0)
    now += expected
    backoff.raise_if_active()


async def test_http_rate_limit_blocks_other_gateways_and_queued_requests() -> None:
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def limited(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        entered.set()
        await release.wait()
        return web.Response(status=429, headers={"Retry-After": "90"})

    async with (
        serve([("GET", "/gateways/{id}/resource/{tail:.*}", limited)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url, concurrency=1)
        first = asyncio.create_task(client.get_resource("gateway-one", "/system"))
        await entered.wait()
        queued = asyncio.create_task(client.get_resource("gateway-two", "/system"))
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(first, queued, return_exceptions=True)
        assert all(isinstance(result, RateLimited) for result in results)
        with pytest.raises(RateLimited):
            await client.put_resource_value("gateway-two", "/system", "on")
        assert calls == 1


async def test_bulk_item_rate_limit_stops_remaining_chunks_and_account_requests() -> (
    None
):
    calls = 0

    async def limited(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response(
            [
                {
                    "gatewayId": "gateway-one",
                    "resourcePaths": [{"resourcePath": "/system", "serverStatus": 429}],
                }
            ]
        )

    async with (
        serve([("POST", "/bulk", limited)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url)
        results = await client.get_resources_bulk(
            "gateway-one", ["/system", "/gateway"], chunk_size=1
        )
        assert results[0].status == 429
        assert len(results) == 1
        with pytest.raises(RateLimited):
            await client.get_resource("gateway-two", "/system")
        assert calls == 1


@pytest.mark.parametrize("size", [MAX_RESPONSE_BYTES, MAX_RESPONSE_BYTES + 100_000])
async def test_response_body_is_bounded_during_read(size: int) -> None:
    consumed = 0

    async def read(limit: int) -> bytes:
        nonlocal consumed
        count = min(limit, size - consumed, 7000)
        consumed += count
        return b"x" * count

    response = SimpleNamespace(
        content=SimpleNamespace(read=AsyncMock(side_effect=read))
    )
    if size > MAX_RESPONSE_BYTES:
        with pytest.raises(InvalidPayload):
            await _read_limited(response)
        assert consumed == MAX_RESPONSE_BYTES + 1
    else:
        assert len(await _read_limited(response)) == size


async def test_simultaneous_401_responses_refresh_the_account_once() -> None:
    from custom_components.bosch_buderus_heating.pointt import TokenManager

    count = 0
    entered = asyncio.Event()

    async def handler(request: web.Request) -> web.Response:
        nonlocal count
        if request.headers["Authorization"] == "Bearer stale":
            count += 1
            if count == 3:
                entered.set()
            await entered.wait()
            return web.Response(status=401)
        return web.json_response({"value": 1})

    oauth = SimpleNamespace(
        refresh=AsyncMock(
            return_value=AuthTokens("fresh", "rotated", expires_at=4_000_000_000)
        )
    )
    manager = TokenManager(
        oauth,
        AuthTokens("stale", "refresh", expires_at=4_000_000_000),
        lambda tokens: None,
    )
    async with (
        serve([("GET", "/gateways/{id}/resource/system", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, manager, base_url=url)
        results = await asyncio.gather(
            *(client.get_resource(f"gateway-{n}", "/system") for n in range(3))
        )
    assert [item.value for item in results] == [1, 1, 1]
    oauth.refresh.assert_awaited_once()


class RotatingProvider:
    def __init__(self) -> None:
        self.calls: list[bool] = []

    async def get_access_token(
        self, *, force_refresh: bool = False, rejected_token: str | None = None
    ) -> str:
        self.calls.append(force_refresh)
        return "fresh" if force_refresh else "stale"


async def test_client_reads_all_supported_endpoints_and_encodes_paths() -> None:
    requests: list[tuple[str, str, str, str, str]] = []

    async def gateways(request: web.Request) -> web.Response:
        requests.append(
            (
                request.method,
                request.path,
                request.headers["Authorization"],
                request.headers["Content-Type"],
                request.headers["User-Agent"],
            )
        )
        return web.json_response([{"id": "gw one", "deviceType": "heatpump"}])

    async def gateway(request: web.Request) -> web.Response:
        return web.json_response({"id": "gw one", "model": "Compress"})

    async def part_number(request: web.Request) -> web.Response:
        return web.json_response({"partNumber": "PN-1"})

    async def resource(request: web.Request) -> web.Response:
        assert request.match_info["tail"] == "heat/set point"
        return web.json_response({"value": 20.5, "unitOfMeasure": "C"})

    bulk_bodies: list[object] = []

    async def bulk(request: web.Request) -> web.Response:
        body = await request.json()
        bulk_bodies.append(body)
        paths = body[0]["resourcePaths"]
        return web.json_response(
            [
                {
                    "gatewayId": "gw one",
                    "resourcePaths": [
                        {
                            "resourcePath": path,
                            "serverStatus": 200,
                            "gatewayResponse": {
                                "status": 200,
                                "payload": {"value": path},
                            },
                        }
                        for path in paths
                    ],
                }
            ]
        )

    routes = [
        ("GET", "/gateways/", gateways),
        ("GET", "/gateways/{id}/partnumber", part_number),
        ("GET", "/gateways/{id}/resource/{tail:.*}", resource),
        ("GET", "/gateways/{id}", gateway),
        ("POST", "/bulk", bulk),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        assert (await client.get_gateways())[0].gateway_id == "gw one"
        assert (await client.get_gateway("gw one")).model == "Compress"
        assert await client.get_part_number("gw one") == "PN-1"
        assert (await client.get_resource("gw one", "/heat/set point")).value == 20.5
        results = await client.get_resources_bulk(
            "gw one", [f"/r/{index}" for index in range(3)], chunk_size=2
        )

    assert all(item.ok for item in results)
    assert len(bulk_bodies) == 2
    metrics = client.metrics.snapshot()
    assert metrics["requests_total"] == 6
    assert metrics["requests_by_category"] == {
        "bulk": 2,
        "gateway_list": 1,
        "gateway_metadata": 2,
        "resource": 1,
    }
    assert metrics["bulk_resource_paths_total"] == 3
    assert metrics["bulk_items_successful"] == 3
    assert metrics["maximum_bulk_size"] == 2
    bulk_events = [
        event for event in metrics["recent_requests"] if event["type"] == "bulk"
    ]
    assert [event["bulk_size"] for event in bulk_events] == [2, 1]
    assert [event["bulk_items_successful"] for event in bulk_events] == [2, 1]
    assert all(
        event["bulk_server_statuses"] == {"200": event["bulk_size"]}
        for event in bulk_events
    )
    assert requests == [
        (
            "GET",
            "/gateways/",
            "Bearer token",
            "application/json",
            DEFAULT_USER_AGENT,
        )
    ]


async def test_client_retries_once_with_forced_key_refresh() -> None:
    seen: list[str] = []

    async def handler(request: web.Request) -> web.Response:
        authorization = request.headers["Authorization"]
        seen.append(authorization)
        if authorization == "Bearer stale":
            return web.Response(status=401)
        return web.json_response([])

    provider = RotatingProvider()
    async with (
        serve([("GET", "/gateways/", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, provider, base_url=url)
        assert await client.get_gateways() == ()

    assert provider.calls == [False, True]
    assert seen == ["Bearer stale", "Bearer fresh"]
    metrics = client.metrics.snapshot()
    assert metrics["retry_attempts"] == 1
    assert [event["http_status"] for event in metrics["recent_requests"]] == [
        401,
        200,
    ]
    assert metrics["recent_requests"][1]["attempt"] == 2
    assert metrics["recent_requests"][1]["retry"] is True


async def test_client_counts_unreadable_gateway_entries_without_ids() -> None:
    async def handler(_request: web.Request) -> web.Response:
        return web.json_response(
            [{"deviceId": "gw-1"}, {"model": "private-unreadable-entry"}]
        )

    async with (
        serve([("GET", "/gateways/", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url)
        gateways = await client.get_gateways()

    assert [gateway.gateway_id for gateway in gateways] == ["gw-1"]
    snapshot = client.metrics.snapshot()
    assert snapshot["gateway_list_entries_skipped"] == 1
    assert "private-unreadable-entry" not in repr(snapshot)


async def test_client_marks_individual_bulk_fallback_without_exposing_path() -> None:
    async def handler(_request: web.Request) -> web.Response:
        return web.json_response({"value": 20.5})

    async with (
        serve([("GET", "/gateways/{id}/resource/{tail:.*}", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url)
        await client.get_resource(
            "private-gateway", "/private-id/resource", fallback_reason="gateway_5xx"
        )

    metrics = client.metrics.snapshot()
    assert metrics["fallback_requests"] == 1
    assert metrics["fallback_requests_by_reason"] == {"gateway_5xx": 1}
    assert metrics["rolling_60_minutes"]["requests_by_type"] == {"fallback": 1}
    event = metrics["recent_requests"][0]
    assert event["fallback_reason"] == "gateway_5xx"
    assert "private" not in repr(event)


async def test_client_writes_value_once_and_parses_optional_echo() -> None:
    bodies: list[object] = []

    async def write(request: web.Request) -> web.Response:
        bodies.append(await request.json())
        if len(bodies) == 1:
            return web.Response(status=204)
        return web.json_response({"value": "auto"})

    async with (
        serve([("PUT", "/gateways/{id}/resource/{tail:.*}", write)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url)
        assert await client.put_resource_value("gw one", "/mode", "manual") is None
        echoed = await client.put_resource_value("gw one", "/mode", "auto")

    assert echoed is not None and echoed.value == "auto"
    assert bodies == [{"value": "manual"}, {"value": "auto"}]
    assert client.metrics.snapshot()["requests_by_method"] == {"PUT": 2}


async def test_client_uses_exact_holiday_endpoints_and_unwrapped_list_body() -> None:
    requests: list[tuple[str, str, object | None]] = []

    async def holiday(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else None
        requests.append((request.method, request.path, body))
        return web.Response(status=204)

    values = {
        "startDate": "2030-08-01T08:00:00",
        "endDate": "2030-08-08T18:00:00",
        "heatingMode": "FIX_TEMPERATURE",
        "dhwMode": "OFF",
        "ventilationMode": None,
        "assignedTo": ["hc1", "dhw1"],
        "name": "VGVzdA==",
        "thermalDesinfection": "ON",
        "fixTemperature": 17.0,
    }
    routes = [
        ("POST", "/gateways/{id}/resource/holidayMode", holiday),
        ("PUT", "/gateways/{id}/resource/holidayMode/{holiday_id}", holiday),
        ("DELETE", "/gateways/{id}/resource/holidayMode/{holiday_id}", holiday),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        await client.create_holiday_period("gw one", values)
        await client.update_holiday_period("gw one", 7, values)
        await client.delete_holiday_period("gw one", 7)
        with pytest.raises(ValueError):
            await client.update_holiday_period("gw one", True, values)  # type: ignore[arg-type]

    assert requests == [
        ("POST", "/gateways/gw one/resource/holidayMode", [values]),
        ("PUT", "/gateways/gw one/resource/holidayMode/7", [values]),
        ("DELETE", "/gateways/gw one/resource/holidayMode/7", None),
    ]
    assert client.metrics.snapshot()["requests_by_method"] == {
        "DELETE": 1,
        "POST": 1,
        "PUT": 1,
    }


async def test_icom_assignments_and_delete_use_distinct_put_envelopes() -> None:
    requests = []

    async def holiday(request):
        requests.append((request.method, request.path, await request.json()))
        return web.Response(status=204)

    route = "/gateways/{id}/resource/system/holidayModes/hm4/{field}"
    async with (
        serve([("PUT", route, holiday)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "synthetic", base_url=url)
        await client.put_icom_holiday_assignments("synthetic", 4, ("hc2", "dhw1"))
        await client.put_resource_value(
            "synthetic", "/system/holidayModes/hm4/delete", "TRUE"
        )
        for slot, circuits in (
            (True, ("hc2",)),
            (0, ("hc2",)),
            (1000, ("hc2",)),
            (4, ()),
            (4, ("hc2", "hc2")),
            (4, ("hc2/other",)),
        ):
            with pytest.raises(ValueError):
                await client.put_icom_holiday_assignments("synthetic", slot, circuits)
    assert requests == [
        (
            "PUT",
            "/gateways/synthetic/resource/system/holidayModes/hm4/assignedTo",
            {"values": ["hc2", "dhw1"]},
        ),
        (
            "PUT",
            "/gateways/synthetic/resource/system/holidayModes/hm4/delete",
            {"value": "TRUE"},
        ),
    ]


async def test_icom_array_put_does_not_retry_service_failures() -> None:
    calls = []

    async def fail(request):
        calls.append(await request.json())
        return web.Response(status=503)

    route = "/gateways/synthetic/resource/system/holidayModes/hm4/assignedTo"
    async with serve([("PUT", route, fail)]) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "synthetic", base_url=url)
        with pytest.raises(ServiceUnavailable):
            await client.put_icom_holiday_assignments("synthetic", 4, ("hc2",))
    assert calls == [{"values": ["hc2"]}]


async def test_transport_retries_temporary_service_failure() -> None:
    calls = 0
    sleeps: list[float] = []

    async def handler(_request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return web.Response(status=503)
        return web.json_response({"ok": True})

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async with (
        serve([("GET", "/data", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        transport = PointTTransport(
            session,
            base_url=url,
            retry_policy=RetryPolicy(attempts=2, base_delay=0.1),
            sleep=sleep,
            random_value=lambda: 0.0,
        )
        assert await transport.request_json("GET", "data", "token", retryable=True) == {
            "ok": True
        }

    assert calls == 2
    assert sleeps == [0.1]
    assert transport.metrics.snapshot()["retry_attempts"] == 1
    assert transport.metrics.snapshot()["outcomes"] == {
        "service_unavailable": 1,
        "success": 1,
    }
    recent = transport.metrics.snapshot()["recent_requests"]
    assert [event["attempt"] for event in recent] == [1, 2]
    assert [event["retry"] for event in recent] == [False, True]
    assert [event["http_status"] for event in recent] == [503, 200]


@pytest.mark.parametrize(
    ("status", "exception"),
    [
        (403, ResourceForbidden),
        (404, ResourceNotFound),
        (406, ResourceNotAcceptable),
        (428, ResourcePreconditionRequired),
        pytest.param(423, ResourcePasswordChanged, id="423-gateway_code_changed"),
        (418, UnexpectedHttpStatus),
        (500, ServiceUnavailable),
    ],
)
async def test_transport_maps_http_statuses(
    status: int, exception: type[Exception]
) -> None:
    async def handler(_request: web.Request) -> web.Response:
        return web.Response(status=status, text="private response")

    async with (
        serve([("GET", "/data", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        transport = PointTTransport(session, base_url=url, retry_policy=RetryPolicy(1))
        with pytest.raises(exception) as caught:
            await transport.request_json(
                "GET", "data", "token", resource_path="/heat/private"
            )
    assert "private response" not in str(caught.value)
    if isinstance(caught.value, ResourceError):
        assert (caught.value.path, caught.value.status) == ("/heat/private", status)


async def test_transport_exposes_numeric_retry_after() -> None:
    async def handler(_request: web.Request) -> web.Response:
        return web.Response(status=429, headers={"Retry-After": "2.5"})

    async with (
        serve([("GET", "/data", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        with pytest.raises(RateLimited) as caught:
            await PointTTransport(session, base_url=url).request_json(
                "GET", "data", "token"
            )
    assert caught.value.retry_after == 2.5


async def test_transport_handles_empty_responses_and_invalid_retry_after() -> None:
    async def no_content(_request: web.Request) -> web.Response:
        return web.Response(status=204)

    async def empty(_request: web.Request) -> web.Response:
        return web.Response(body=b"")

    async def limited(_request: web.Request) -> web.Response:
        return web.Response(status=429, headers={"Retry-After": "later"})

    routes = [
        ("GET", "/none", no_content),
        ("GET", "/empty", empty),
        ("GET", "/limited", limited),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        transport = PointTTransport(session, base_url=url)
        assert await transport.request_json("GET", "none", "token") is None
        assert await transport.request_json("GET", "empty", "token") is None
        with pytest.raises(RateLimited) as caught:
            await transport.request_json("GET", "limited", "token")
    assert caught.value.retry_after is None


async def test_transport_voids_only_a_number_no_reading_can_have() -> None:
    """X60: NaN becomes null; the rest of the answer stays."""

    async def handler(_request: web.Request) -> web.Response:
        return web.Response(
            body=b'{"bad": NaN, "good": 1.5}', content_type="application/json"
        )

    async with (
        serve([("GET", "/data", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        answer = await PointTTransport(session, base_url=url).request_json(
            "GET", "data", "token"
        )
    assert answer == {"bad": None, "good": 1.5}


@pytest.mark.parametrize(
    ("body", "content_type"),
    [(b"not-json", "application/json")],
)
async def test_transport_rejects_invalid_json(body: bytes, content_type: str) -> None:
    async def handler(_request: web.Request) -> web.Response:
        return web.Response(body=body, content_type=content_type)

    async with (
        serve([("GET", "/data", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        with pytest.raises(InvalidPayload):
            await PointTTransport(session, base_url=url).request_json(
                "GET", "data", "token"
            )


@pytest.mark.parametrize("method", ["PUT", "DELETE", "POST"])
async def test_disconnect_never_replays_mutations_or_changes_shared_session(method):
    calls = 0
    middleware_calls = 0

    async def existing_middleware(request, handler):
        nonlocal middleware_calls
        middleware_calls += 1
        request.headers["X-Existing-Middleware"] = "preserved"
        return await handler(request)

    async def handler(request):
        nonlocal calls
        calls += 1
        assert request.headers["X-Existing-Middleware"] == "preserved"
        await request.read()
        request.transport.close()
        return web.Response(status=204)

    async with (
        serve([(method, "/write", handler)]) as url,
        aiohttp.ClientSession(middlewares=(existing_middleware,)) as session,
    ):
        transport = PointTTransport(session, base_url=url)
        original_middlewares = session._middlewares
        original_retry = session._retry_connection
        with pytest.raises(ServiceUnavailable):
            await transport.request_json(
                method, "write", "token", json_body={"value": "auto"}
            )
        assert session._middlewares is original_middlewares
        assert session._retry_connection == original_retry
        assert calls == middleware_calls == 1
        metrics = transport.metrics.snapshot()
        assert metrics["requests_total"] == 1
        assert metrics["outcomes"] == {"service_unavailable": 1}


async def test_applied_disconnected_put_is_confirmed_over_http():
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
    from custom_components.bosch_buderus_heating.writes import (
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        WriteService,
    )

    mode = "manual"
    calls = []
    path = "/heatingCircuits/hc1/operationMode"

    async def handler(request):
        nonlocal mode
        calls.append(request.method)
        if request.method == "PUT":
            mode = (await request.json())["value"]
            request.transport.close()
            return web.Response(status=204)
        return web.json_response({"value": mode})

    routes = [
        (method, f"/gateways/gateway/resource{path}", handler)
        for method in ("PUT", "GET")
    ]
    current = parse_resource(
        {
            "value": mode,
            "type": "stringValue",
            "writeable": True,
            "allowedValues": ["manual", "auto"],
        },
        path=path,
    )
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        result = await WriteService(client, sleep=AsyncMock()).async_write_enum(
            "gateway", current, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
        assert result.resource.value == "auto"
        assert calls == ["PUT", "GET"]
        assert client.metrics.snapshot()["requests_total"] == 2


async def test_disconnect_read_retries_are_bounded_and_fully_measured():
    calls = 0

    async def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            request.transport.close()
            return web.Response(status=204)
        return web.json_response({"value": 21})

    async with (
        serve([("GET", "/read", handler)]) as url,
        aiohttp.ClientSession() as session,
    ):
        transport = PointTTransport(session, base_url=url, sleep=AsyncMock())
        assert await transport.request_json("GET", "read", "token", retryable=True) == {
            "value": 21
        }
        metrics = transport.metrics.snapshot()
        assert calls == metrics["requests_total"] == 2
        assert metrics["retry_attempts"] == 1
        assert [item["attempt"] for item in metrics["recent_requests"]] == [1, 2]


@pytest.mark.parametrize("status", [307, 308])
async def test_mutation_redirect_does_not_send_another_write(status):
    calls = []

    async def redirect(request):
        calls.append(request.path)
        return web.Response(status=status, headers={"Location": "/target"})

    async def target(request):
        calls.append(request.path)
        return web.Response(status=204)

    async with (
        serve([("PUT", "/write", redirect), ("PUT", "/target", target)]) as url,
        aiohttp.ClientSession() as session,
    ):
        with pytest.raises(UnexpectedHttpStatus):
            await PointTTransport(session, base_url=url).request_json(
                "PUT", "write", "token", json_body={"value": "auto"}
            )
    assert calls == ["/write"]


def test_configuration_validation() -> None:
    with pytest.raises(ValueError):
        RetryPolicy(0)
    session = object()
    with pytest.raises(ValueError):
        PointTTransport(session, concurrency=0)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [{1: "not a JSON object"}, object()])
def test_json_validator_rejects_unsupported_python_values(value: object) -> None:
    with pytest.raises(InvalidPayload):
        _validate_json(value)


async def test_client_rejects_blank_gateway_id() -> None:
    async with aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url="http://127.0.0.1")
        with pytest.raises(ValueError):
            await client.get_gateway("  ")


def test_auth_keys_expiry_margin() -> None:
    tokens = AuthTokens("token", expires_at=1100.0)
    assert not tokens.is_expired(now=1000.0, margin=50.0)
    assert tokens.is_expired(now=1050.0, margin=50.0)


async def test_another_circuit_cannot_confirm_a_write_over_http():
    from custom_components.bosch_buderus_heating.pointt import InvalidPayload
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
    from custom_components.bosch_buderus_heating.writes import (
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        WriteService,
    )

    path = "/heatingCircuits/hc1/operationMode"
    calls = []

    async def handler(request):
        calls.append(request.method)
        if request.method == "PUT":
            await request.read()
            return web.Response(status=204)
        return web.json_response(
            {"id": "/heatingCircuits/hc2/operationMode", "value": "auto"}
        )

    routes = [
        (method, f"/gateways/gateway/resource{path}", handler)
        for method in ("PUT", "GET")
    ]
    resource = parse_resource(
        {
            "value": "manual",
            "type": "stringValue",
            "writeable": True,
            "allowedValues": ["manual", "auto"],
        },
        path=path,
    )
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        # C32: after a sent PUT, a failed read-back means "not confirmed".
        with pytest.raises(WriteNotConfirmed) as error:
            await WriteService(client, sleep=AsyncMock()).async_write_enum(
                "gateway", resource, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
            )
    assert isinstance(error.value.__cause__, InvalidPayload)
    assert calls == ["PUT", "GET"]


async def test_write_and_single_404_are_attributed_to_a_path_category() -> None:
    async def missing(_request: web.Request) -> web.Response:
        return web.Response(status=404)

    async def put(_request: web.Request) -> web.Response:
        return web.Response(status=204)

    async with (
        serve(
            [
                ("GET", "/gateways/{id}/resource/{tail:.*}", missing),
                ("PUT", "/gateways/{id}/resource/{tail:.*}", put),
            ]
        ) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "token", base_url=url)
        await client.put_resource_value("gw one", "/heatingCircuits/hc1/mode", "auto")
        with pytest.raises(ResourceNotFound):
            await client.get_resource("gw one", "/dhwCircuits/dhw1/missing")

    metrics = client.metrics.snapshot()
    assert metrics["writes_by_path_category"] == {"heatingCircuits": 1}
    assert metrics["resource_errors_by_path_category"] == {"dhwCircuits": 1}
    categories = [event.get("path_category") for event in metrics["recent_requests"]]
    assert categories == ["heatingCircuits", "dhwCircuits"]
    assert "gw one" not in repr(metrics)


# P03.1: reads wait up to 60 s, writes 30 s; inside a write transaction every
# request gets the write limit and at most the time left.


@pytest.mark.parametrize(
    ("method", "path", "total"),
    [
        ("GET", "gateways/g/resource/system", 60.0),
        ("POST", "bulk", 60.0),
        ("PUT", "gateways/g/resource/system/x", 30.0),
        ("POST", "gateways/g/resource/holidayMode", 30.0),
        ("DELETE", "gateways/g/resource/holidayMode/1", 30.0),
    ],
)
async def test_each_kind_of_request_has_its_timeout(method, path, total) -> None:
    from custom_components.bosch_buderus_heating.pointt import transport

    timeout = transport.request_timeout(method, path)
    assert timeout.total == total
    assert timeout.connect == 10.0
    loop = asyncio.get_running_loop()
    # In a write transaction with time to spare: the write limit for all.
    with transport.write_deadline(loop.time() + 100.0):
        assert transport.request_timeout(method, path).total == 30.0
    # Near its end: what is left, never below one second.
    with transport.write_deadline(loop.time() + 12.0):
        assert 11.0 < transport.request_timeout(method, path).total <= 12.0
    with transport.write_deadline(loop.time() - 5.0):
        limit = transport.request_timeout(method, path)
        assert limit.total == 1.0 and limit.connect == 1.0
    assert transport.request_timeout(method, path).total == total


@pytest.fixture
def scaled_timeouts(monkeypatch):
    """The limits shortened: a read 1.2 s, a write 0.3 s. An answer after
    0.6 s lies half a second on either side of both, so a busy test machine
    still tells them apart."""
    from custom_components.bosch_buderus_heating.pointt import transport

    monkeypatch.setattr(transport, "READ_TOTAL_TIMEOUT", 1.2)
    monkeypatch.setattr(transport, "WRITE_TOTAL_TIMEOUT", 0.3)
    monkeypatch.setattr(transport, "MIN_REQUEST_SECONDS", 0.05)


async def test_a_slow_answer_reaches_a_read_but_not_a_write(scaled_timeouts) -> None:
    """An answer after 0.6 s is read (read limit 1.2 s); a write ends after
    0.3 s (its limit) and is sent once."""
    from custom_components.bosch_buderus_heating.pointt import RequestTimeout, transport

    calls: list[str] = []

    async def slow(request: web.Request) -> web.Response:
        calls.append(request.method)
        await asyncio.sleep(0.6)
        if request.method == "POST":
            body = await request.json()
            return web.json_response(
                [
                    {
                        "gatewayId": "gateway",
                        "resourcePaths": [
                            {
                                "resourcePath": path,
                                "serverStatus": 200,
                                "gatewayResponse": {
                                    "status": 200,
                                    "payload": {"value": 3, "type": "floatValue"},
                                },
                            }
                            for path in body[0]["resourcePaths"]
                        ],
                    }
                ]
            )
        return web.json_response({"id": "/system/x", "value": 2})

    async with (
        serve(
            [
                ("GET", "/gateways/{id}/resource/{tail:.*}", slow),
                ("PUT", "/gateways/{id}/resource/{tail:.*}", slow),
                ("POST", "/bulk", slow),
            ]
        ) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "synthetic", base_url=url)
        assert (await client.get_resource("gateway", "/system/x")).value == 2
        (item,) = await client.get_resources_bulk("gateway", ["/system/y"])
        assert item.resource is not None and item.resource.value == 3
        with pytest.raises(RequestTimeout):
            await client.put_resource_value("gateway", "/system/x", 5)
        assert calls == ["GET", "POST", "PUT"]
        # A read-back inside a write transaction ends with the write limit.
        deadline = asyncio.get_running_loop().time() + 10.0
        with transport.write_deadline(deadline), pytest.raises(RequestTimeout):
            await client.get_resource("gateway", "/system/x")
        snapshot = client.metrics.snapshot()
        assert snapshot["timeouts_seconds"] == {
            "connect": 10.0,
            "read": 60.0,
            "write": 30.0,
            "token": 90.0,
        }


async def test_a_repeated_read_attempt_lets_a_waiting_write_go_first() -> None:
    """U-07: the hook of a polling cycle runs before each repeated attempt,
    not before the first and never outside its context."""
    from custom_components.bosch_buderus_heating.pointt import transport

    answers = iter((503, 200, 503, 200))
    events: list[str] = []

    async def flaky(request: web.Request) -> web.Response:
        events.append("request")
        status = next(answers)
        if status != 200:
            return web.Response(status=status)
        return web.json_response({"id": "/system/x", "value": 1})

    async def hook() -> None:
        events.append("hook")

    async with (
        serve([("GET", "/gateways/{id}/resource/{tail:.*}", flaky)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(
            session,
            "synthetic",
            base_url=url,
            retry_policy=RetryPolicy(base_delay=0.0, maximum_delay=0.0),
        )
        token = transport.set_between_attempts(hook)
        try:
            await client.get_resource("gateway", "/system/x")
        finally:
            transport.reset_between_attempts(token)
        assert events == ["request", "hook", "request"]
        events.clear()
        await client.get_resource("gateway", "/system/x")
        assert events == ["request", "request"]


# P03.2: HTTP 408 and 499 are no answer in time: a read is repeated once, a
# write never; its read-back decides.


@pytest.mark.parametrize("status", [408, 499])
async def test_no_answer_in_time_repeats_a_read_once(status: int) -> None:
    from custom_components.bosch_buderus_heating.pointt import ServerTimeout

    answers: list[int] = [status, 200, status, status]
    calls = 0

    async def flaky(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        answer = answers.pop(0)
        if answer != 200:
            return web.Response(status=answer)
        return web.json_response({"id": "/system/x", "value": 4})

    async with (
        serve([("GET", "/gateways/{id}/resource/{tail:.*}", flaky)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(
            session,
            "synthetic",
            base_url=url,
            retry_policy=RetryPolicy(base_delay=0.0, maximum_delay=0.0),
        )
        assert (await client.get_resource("gateway", "/system/x")).value == 4
        assert calls == 2
        with pytest.raises(ServerTimeout) as raised:
            await client.get_resource("gateway", "/system/x")
        assert calls == 4
        assert raised.value.status == status
        snapshot = client.metrics.snapshot()
        assert snapshot["outcomes"] == {"success": 1, "timeout": 3}
        assert snapshot["retry_attempts"] == 2


@pytest.mark.parametrize("status", [408, 499])
async def test_a_write_without_an_answer_in_time_is_read_back_not_resent(
    status: int,
) -> None:
    from custom_components.bosch_buderus_heating.pointt import (
        Resource,
        ResourceMetadata,
    )
    from custom_components.bosch_buderus_heating.writes import (
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        WriteService,
    )

    path = "/heatingCircuits/hc1/operationMode"
    state = {"value": "auto"}
    puts = 0

    async def put(request: web.Request) -> web.Response:
        nonlocal puts
        puts += 1
        state["value"] = (await request.json())["value"]
        return web.Response(status=status)

    async def get(request: web.Request) -> web.Response:
        return web.json_response(
            {
                "id": path,
                "type": "stringValue",
                "value": state["value"],
                "allowedValues": ["auto", "manual"],
                "writeable": 1,
            }
        )

    async with (
        serve(
            [
                ("PUT", "/gateways/{id}/resource/{tail:.*}", put),
                ("GET", "/gateways/{id}/resource/{tail:.*}", get),
            ]
        ) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(session, "synthetic", base_url=url)
        service = WriteService(client, sleep=AsyncMock())
        current = Resource(
            path,
            value="auto",
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="stringValue",
                allowed_values=("auto", "manual"),
                writable=True,
            ),
        )
        result = await service.async_write_enum(
            "gateway", current, "manual", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
        assert result.resource.value == "manual"
        assert result.put_timed_out
        assert puts == 1
