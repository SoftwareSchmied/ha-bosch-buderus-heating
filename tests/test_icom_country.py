"""L-25: the country of an iCom heat pump (private, read on request).

An iCom gateway with a heat pump is asked for its bus request
``/system/busReq?emsData=0804840401``: once when the disabled diagnostic
sensor is enabled and then once a day, never while the cloud is paused.
Errors are passed over silently; only a short text or whole number is a
country. The value never reaches the diagnostics. Synthetic answers;
expected, untested on a real installation.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from aiohttp import web
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import icom_country
from custom_components.bosch_buderus_heating.icom_country import (
    BUS_REQUEST_PATH,
    IcomCountrySensor,
    async_read_country,
    country_value,
    offered,
    track_icom_country_sensor,
)
from custom_components.bosch_buderus_heating.pointt import (
    InvalidPayload,
    PointTClient,
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    RetryPolicy,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.bulk import normalize_query
from tests.ha_test_helpers import async_fire_time_changed
from tests.test_plant_detection import load_case
from tests.test_plant_inputs import _coordinator, _start
from tests.test_pointt_transport_and_client import serve

QUERY = {"emsData": "0804840401"}


def test_only_the_known_bus_request_is_a_query() -> None:
    assert normalize_query(QUERY) == (("emsData", "0804840401"),)
    for query in (
        {"emsData": "0804840402"},
        {"emsData": "0804840401&x=1"},
        {"emsData": 804840401},
        {"emsdata": "0804840401"},
    ):
        with pytest.raises(ValueError):
            normalize_query(query)


@pytest.mark.usefixtures("socket_enabled")
async def test_the_request_on_the_wire() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    async def answer(request: web.Request) -> web.Response:
        seen.append((request.path, dict(request.query)))
        return web.json_response(
            {"id": BUS_REQUEST_PATH, "type": "stringValue", "value": "DE"}
        )

    route = [("GET", "/gateways/{id}/resource/{tail:.*}", answer)]
    async with serve(route) as url, aiohttp.ClientSession() as session:
        client = PointTClient(
            session,
            "token",
            base_url=url,
            retry_policy=RetryPolicy(attempts=1, base_delay=0, maximum_delay=0),
        )
        payload = await client.get_resource_payload("gw", BUS_REQUEST_PATH, QUERY)
    assert country_value(payload) == "DE"
    assert seen == [("/gateways/gw/resource/system/busReq", QUERY)]
    assert "0804840401" not in str(client.metrics.snapshot())


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"value": "DE"}, "DE"),
        ({"value": " AT "}, "AT"),
        ({"value": 49}, "49"),
        ({"value": "Czech Republic"}, "Czech Republic"),
        ({"value": ""}, None),
        ({"value": None}, None),
        ({"value": True}, None),
        ({"value": 1.5}, None),
        ({"value": "x" * 40}, None),
        ({"value": "DE;drop"}, None),
        ({"values": ["DE"]}, None),
        ("DE", None),
        (None, None),
    ],
)
def test_a_country_is_a_short_text(payload: object, expected: str | None) -> None:
    assert country_value(payload) == expected


async def _plant(hass: HomeAssistant, case: str):
    coordinator = _coordinator(hass, load_case(case))
    await _start(hass, coordinator)
    return coordinator


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("issue_467_icom_heat_pump", True),
        ("issue_104_icom_boiler", False),
        ("k40_own", False),
    ],
)
async def test_only_an_icom_heat_pump_offers_it(
    hass: HomeAssistant, case: str, expected: bool
) -> None:
    coordinator = await _plant(hass, case)
    assert offered(coordinator) is expected
    added: list = []
    track_icom_country_sensor(
        SimpleNamespace(async_on_unload=lambda _item: None), coordinator, added.extend
    )
    assert len(added) == int(expected)
    coordinator.client.get_resource_payload = AsyncMock(return_value={"value": "DE"})
    assert (await async_read_country(coordinator) == "DE") is expected
    if not expected:
        coordinator.client.get_resource_payload.assert_not_awaited()
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "error",
    [
        ResourceNotFound(BUS_REQUEST_PATH, 404),
        ResourceForbidden(BUS_REQUEST_PATH, 403),
        RateLimited(60),
        ServiceUnavailable(503),
        RequestTimeout("synthetic"),
        InvalidPayload("synthetic"),
    ],
)
async def test_errors_are_passed_over_silently(hass: HomeAssistant, error) -> None:
    coordinator = await _plant(hass, "issue_467_icom_heat_pump")
    coordinator.client.get_resource_payload = AsyncMock(side_effect=error)
    assert await async_read_country(coordinator) is None
    coordinator.client.get_resource_payload.assert_awaited_once_with(
        coordinator.gateway.gateway_id, BUS_REQUEST_PATH, QUERY
    )
    await coordinator.async_shutdown()


async def test_nothing_is_asked_while_the_cloud_is_paused(hass: HomeAssistant) -> None:
    coordinator = await _plant(hass, "issue_467_icom_heat_pump")
    coordinator.client.get_resource_payload = AsyncMock(return_value={"value": "DE"})
    coordinator.cloud_down_reason = lambda: "rate_limited"
    assert await async_read_country(coordinator) is None
    coordinator.client.get_resource_payload.assert_not_awaited()
    await coordinator.async_shutdown()


async def test_a_client_without_the_read_gives_nothing(hass: HomeAssistant) -> None:
    coordinator = await _plant(hass, "issue_467_icom_heat_pump")
    coordinator.client = SimpleNamespace(metrics=coordinator.client.metrics)
    assert await async_read_country(coordinator) is None
    await coordinator.async_shutdown()


async def test_the_sensor_reads_on_adding_and_once_a_day(hass: HomeAssistant) -> None:
    coordinator = await _plant(hass, "issue_467_icom_heat_pump")
    answers = [
        {"value": "DE"},
        ResourceNotFound(BUS_REQUEST_PATH, 404),
        {"value": "AT"},
    ]
    coordinator.client.get_resource_payload = AsyncMock(side_effect=answers)
    sensor = IcomCountrySensor(coordinator)
    assert sensor.unique_id == f"{coordinator.gateway.gateway_id}:system:busReq:country"
    assert sensor.entity_registry_enabled_default is False
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    sensor.hass = hass
    sensor.entity_id = "sensor.heat_pump_country"
    sensor.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    await sensor.async_added_to_hass()
    await hass.async_block_till_done()
    assert sensor.native_value == "DE"
    # One day later a failed read keeps the value.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=1, seconds=1))
    await hass.async_block_till_done()
    assert sensor.native_value == "DE"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(days=2, seconds=2))
    await hass.async_block_till_done()
    assert sensor.native_value == "AT"
    assert coordinator.client.get_resource_payload.await_count == 3
    sensor._call_on_remove_callbacks()
    await coordinator.async_shutdown()


async def test_the_names(hass: HomeAssistant) -> None:
    coordinator = await _plant(hass, "issue_467_icom_heat_pump")
    assert IcomCountrySensor(coordinator).name.endswith("Heat pump country")
    hass.config.language = "de"
    assert IcomCountrySensor(coordinator).name.endswith("Land der Wärmepumpe")
    assert timedelta(days=1) == icom_country.INTERVAL
    assert IcomCountrySensor(coordinator).device_info is not None
    await coordinator.async_shutdown()
