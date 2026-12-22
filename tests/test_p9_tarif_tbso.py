"""The SmartGrid tariff optimisation of an iCom gateway: the switch, the
tariff number, the ways to the hours and the price of the hour (R-29, F-09,
S-47, F-08, R-31, R-30 status).

Every value is synthetic. The switch writes run through the real
coordinator and write service on the fake gateway of the write contract;
the hours and prices are read in real coordinator cycles
(``tests/test_icom_tbso_hours``).
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    tbso_control,
    tbso_hours,
    tbso_policy,
    tbso_switch,
)
from custom_components.bosch_buderus_heating.circuit_control_writes import (
    circuit_control_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    AccessTokenRejected,
    PointTClient,
    RateLimited,
    RequestTimeout,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.tbso_switch import (
    TariffOptimisationSwitch,
)
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
    TARIFF_ID_PATH,
    tariff_id,
    tariff_selected,
)
from custom_components.bosch_buderus_heating.variable_tariff_entities import (
    TariffHourPriceSensor,
    TariffIdSensor,
)
from tests.helpers.write_contract import (
    DEVIATING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import scalar
from tests.test_icom_tbso_hours import (
    HOURS,
    NOW,
    _cycle,
    _heat_pump,
    _plant,
)
from tests.test_icom_tbso_hours import Clock as _Clock
from tests.test_pointt_transport_and_client import serve

HC1 = "/heatingCircuits/hc1/operationMode"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    item = _Clock()
    monkeypatch.setattr(tbso_hours, "monotonic", item)
    return item


HC2 = "/heatingCircuits/hc2/operationMode"
CAN_HC = "/heatingCircuits/hc5/operationMode"


def tariff(value=3.0, *, minimum=0.0, maximum=None):
    return scalar(TARIFF_ID_PATH, value, unit="", minimum=minimum, maximum=maximum)


def enable(value="Off", options=("On", "Off")):
    return scalar(TARIFF_ENABLE_PATH, value, options=options)


def modes(*values):
    paths = (HC1, HC2, CAN_HC)
    return tuple(
        scalar(path, value, options=("off", "manual", "auto"))
        for path, value in zip(paths, values, strict=False)
    )


def icom(hass, *items):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    entity = TariffOptimisationSwitch(coordinator)
    entity.hass = hass
    return gateway, coordinator, entity


# --- F-09, S-47: the tariff number ---------------------------------------------


def test_the_tariff_number_is_cut_like_the_apps():
    assert tariff_id(tariff(3.7)) == 3
    assert tariff_id(tariff(0.4)) == 0
    for value in (-1.0, float("nan"), float("inf"), "3", True):
        assert tariff_id(scalar(TARIFF_ID_PATH, value)) is None
    assert tariff_id(None) is None


@pytest.mark.parametrize(
    ("resource", "selected"),
    [
        (tariff(3.0), True),
        (tariff(3.9), True),
        (tariff(0.0), False),
        (tariff(5.0), False),
        (tariff(5.5), False),
        (tariff(12.0, maximum=10.0), False),
        (tariff(3.0, minimum=4.0), False),
        (tariff(10.0, maximum=10.0), True),
        (tariff(3.0, minimum=None), True),
        (scalar(TARIFF_ID_PATH, "x"), None),
        (None, None),
    ],
)
def test_a_chosen_tariff(resource, selected):
    assert tariff_selected(resource) is selected


def test_the_tariff_sensor_says_whether_a_tariff_is_chosen(hass):
    gateway = ContractGateway(tariff(5.0), enable())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    sensor = TariffIdSensor(coordinator)
    assert sensor.extra_state_attributes == {"tariff_selected": False}


# --- R-29: the switch ----------------------------------------------------------


async def test_the_switch_is_a_disabled_setting_of_an_icom_gateway(hass):
    _, coordinator, entity = icom(hass, tariff(), enable(), *modes("manual"))
    assert (
        entity.unique_id
        == f"{coordinator.gateway.gateway_id}:{tbso_switch.UNIQUE_SUFFIX}"
    )
    assert entity.translation_key == "tbso_enable"
    assert entity.entity_category is EntityCategory.CONFIG
    assert entity.entity_registry_enabled_default is False
    assert entity.available and entity.is_on is False
    assert tbso_switch.offered(coordinator)


@pytest.mark.parametrize(
    ("items", "device_type"),
    [
        ((tariff(), enable()), "K40"),
        ((tariff(), enable(options=("On",))), "icom"),
        ((tariff(), enable(options=("enabled", "disabled"))), "icom"),
        (
            (
                tariff(),
                scalar(
                    TARIFF_ENABLE_PATH, "Off", writable=False, options=("On", "Off")
                ),
            ),
            "icom",
        ),
        ((tariff(),), "icom"),
    ],
    ids=["k40", "one_value", "other_values", "read_only", "missing"],
)
def test_no_switch_without_a_writable_icom_value(hass, items, device_type):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    assert not tbso_switch.offered(coordinator)


async def test_switching_on_writes_the_advertised_value_once(hass):
    gateway, _, entity = icom(hass, tariff(), enable(), *modes("manual", "manual"))
    await entity.async_turn_on()
    assert [(item.path, item.value) for item in gateway.sent] == [
        (TARIFF_ENABLE_PATH, "On")
    ]
    # Read with the tariff and every circuit in the same request.
    (paths,) = gateway.client.get_resources_bulk.await_args_list[0].args[1:]
    assert {TARIFF_ENABLE_PATH, TARIFF_ID_PATH, HC1, HC2} <= set(paths)
    assert gateway.read_back_count(TARIFF_ENABLE_PATH) >= 1
    assert entity.is_on is True
    await entity.async_turn_off()
    assert [(item.path, item.value) for item in gateway.sent][-1] == (
        TARIFF_ENABLE_PATH,
        "Off",
    )


@pytest.mark.parametrize(
    ("items", "key"),
    [
        ((tariff(0.0), enable(), *modes("manual")), "tbso_no_tariff"),
        ((tariff(5.0), enable(), *modes("manual")), "tbso_no_tariff"),
        ((enable(), *modes("manual")), "tbso_no_tariff"),
        ((tariff(), enable(), *modes("manual", "auto")), "tbso_circuits_not_manual"),
        (
            (tariff(), enable(), *modes("manual", "manual", "off")),
            "tbso_circuits_not_manual",
        ),
        ((tariff(), enable()), "tbso_circuits_not_manual"),
    ],
    ids=["tariff_0", "signed_off", "no_tariff", "auto", "can_off", "no_circuit"],
)
async def test_switching_on_needs_a_tariff_and_every_circuit_manual(hass, items, key):
    gateway, _, entity = icom(hass, *items)
    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_turn_on()
    assert caught.value.translation_key == key
    assert gateway.sent == []


@pytest.mark.parametrize(
    ("path", "live", "key"),
    [
        (
            HC2,
            scalar(HC2, "auto", options=("off", "manual", "auto")),
            "tbso_circuits_not_manual",
        ),
        (TARIFF_ID_PATH, tariff(0.0), "tbso_no_tariff"),
    ],
    ids=["circuit_auto", "tariff_0"],
)
async def test_the_live_readings_decide(hass, path, live, key):
    """Changed in the app after the last poll: the readings of the request
    refuse, nothing is sent."""
    gateway, _, entity = icom(hass, tariff(), enable(), *modes("manual", "manual"))
    gateway.state[path] = live
    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_turn_on()
    assert caught.value.translation_key == key
    assert gateway.sent == []


def test_the_rule_of_switching_on():
    readings = {TARIFF_ID_PATH: tariff(), HC1: modes("manual")[0]}
    refusal = tbso_policy.switch_on_refusal
    assert refusal(readings, (HC1,)) is None
    assert refusal(readings, (HC1, HC2)) == "tbso_circuits_not_manual"
    assert refusal(readings, ()) == "tbso_circuits_not_manual"
    assert refusal({HC1: modes("manual")[0]}, (HC1,)) == "tbso_no_tariff"
    check = tbso_policy.SWITCH_POLICY.value_check
    assert check is not None
    assert check(enable(), "Off", {}) is None
    assert check(enable(), "On", {}) == "tbso_no_tariff"
    assert check(enable(), "On", readings) is None
    assert tbso_policy.wire_value(enable(), on=True) == "On"
    assert tbso_policy.wire_value(None, on=False) is None
    assert tbso_policy.switches_off_first(HC1)
    assert not tbso_policy.switches_off_first("/heatingCircuits/hc1/manualRoomSetpoint")


@pytest.mark.parametrize(
    ("failure", "applied", "read_back"),
    [
        (403, False, None),
        (404, False, None),
        (429, False, None),
        (500, False, None),
        (TIMEOUT, False, None),
        (None, False, DEVIATING),
    ],
    ids=["403", "404", "429", "500", "timeout", "deviating"],
)
async def test_the_switch_failure_paths(hass, failure, applied, read_back):
    gateway, _, entity = icom(hass, tariff(), enable("On"), *modes("manual"))
    if failure is not None:
        gateway.fail_next_write(failure, applied=applied)
    if read_back is not None:
        gateway.read_back(read_back)
    with pytest.raises(HomeAssistantError):
        await entity.async_turn_off()
    assert gateway.write_count() == 1
    if failure in (403, 404, 429):
        assert gateway.read_backs == []


async def test_a_switch_off_confirmed_after_a_timeout_is_done(hass):
    gateway, _, entity = icom(hass, tariff(), enable("On"), *modes("manual"))
    gateway.fail_next_write(TIMEOUT, applied=True)
    await entity.async_turn_off()
    assert gateway.write_count() == 1
    assert entity.is_on is False


# --- R-30: the status of the current hour ---------------------------------------


async def test_the_status_is_known_with_the_hours_of_today(
    hass, freezer, clock, monkeypatch
):
    zone = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=zone)))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    assert not tbso_hours.status_known(coordinator)
    await _cycle(coordinator)
    assert tbso_hours.status_known(coordinator)
    # An hour without a value in the answer: unknown.
    read = coordinator.tbso_hours.hours
    hours = list(read)
    hours[13] = None
    coordinator.tbso_hours.hours = tuple(hours)
    assert not tbso_hours.status_known(coordinator)
    # The next day without its hours: unknown.
    coordinator.tbso_hours.hours = read
    freezer.tick(timedelta(days=1))
    assert not tbso_hours.status_known(coordinator)


# --- F-08: the ways to the hours -------------------------------------------------


async def test_the_bridge_way_is_asked_first(hass, freezer, clock, monkeypatch):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = None
    client.get_tariff_bridge.return_value = HOURS["answer"]
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_args.args[1:] == (3, "average")
    client.get_tariff_hours.assert_not_awaited()
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["route"] == "bridge" and report["hours"] == 24
    assert report["routes"]["bridge"] == {"outcome": "ok", "status": None}


async def test_a_refused_bridge_falls_back_for_the_day(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)  # the bridge answers 404
    client = coordinator.client
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 1
    assert client.get_tariff_hours.await_count == 1
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["route"] == "resource"
    # The next day: the way that answered first, one request.
    freezer.tick(timedelta(days=1))
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 1
    assert client.get_tariff_hours.await_count == 2


async def test_a_bridge_asking_for_a_sign_in_falls_back_for_the_day(
    hass, freezer, clock, monkeypatch
):
    """A 401 of the bridge way refuses that way for the day only: the
    resource way is still asked and its hours count."""
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = AccessTokenRejected("rejected")
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 1
    assert client.get_tariff_hours.await_count == 1
    assert tbso_hours.status_known(coordinator)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["outcome"] == "ok" and report["route"] == "resource"
    assert report["routes"]["bridge"] == {"outcome": "sign_in_required", "status": 401}
    # Within the day nothing more; the next day only the way that answered.
    clock.now += 7200
    await _cycle(coordinator)
    freezer.tick(timedelta(days=1))
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 1
    assert client.get_tariff_hours.await_count == 2


async def test_a_sign_in_of_the_last_way_ends_the_day(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = AccessTokenRejected("rejected")
    client.get_tariff_hours.side_effect = AccessTokenRejected("rejected")
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["outcome"] == "sign_in_required" and report["status"] == 401
    assert not tbso_hours.status_known(coordinator)
    # Not again on the same day, on the next day once per way.
    clock.now += 7200
    await _cycle(coordinator)
    assert _counts(client) == (1, 1)
    freezer.tick(timedelta(days=1))
    await _cycle(coordinator)
    assert _counts(client) == (2, 2)


async def test_after_a_bridge_sign_in_the_resource_way_comes_first(
    hass, freezer, clock, monkeypatch
):
    """While no way answered, the way that asked for a sign-in is asked
    last: the bridge does not force a new token every day."""
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = AccessTokenRejected("rejected")
    client.get_tariff_hours.side_effect = RequestTimeout("PointT request timed out")
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["outcome"] == "no_answer" and report["route"] is None
    # After an hour: only the resource way (the bridge is out for the day).
    clock.now += 3601
    await _cycle(coordinator)
    assert _counts(client) == (1, 2)
    # The next day: the resource way first; it answers, the bridge is not asked.
    client.get_tariff_hours.side_effect = None
    freezer.tick(timedelta(days=1))
    await _cycle(coordinator)
    assert _counts(client) == (1, 3)
    assert tbso_hours.status_known(coordinator)


def _counts(client) -> tuple[int, int]:
    """The requests of the bridge way and of the resource way."""
    return client.get_tariff_bridge.await_count, client.get_tariff_hours.await_count


class _Tokens:
    """A token provider that counts the forced refreshes."""

    def __init__(self) -> None:
        self.forced = 0

    async def get_access_token(
        self, *, force_refresh: bool = False, rejected_token: str | None = None
    ) -> str:
        if force_refresh:
            self.forced += 1
        return f"token-{self.forced}"


@pytest.mark.usefixtures("socket_enabled")
async def test_a_bridge_answering_401_on_the_wire_falls_back_to_the_resource_way(
    hass, freezer, clock, monkeypatch
):
    """The real client over HTTP: the bridge answers 401 also with the new
    token, the resource way answers the hours. One forced token refresh on
    the first day, none on the next."""
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    seen: list[str] = []

    async def bridge(request: web.Request) -> web.Response:
        seen.append("bridge")
        return web.json_response({"error": "unauthorized"}, status=401)

    async def resource(request: web.Request) -> web.Response:
        seen.append("resource")
        return web.json_response(HOURS["answer"])

    routes = [
        ("GET", "/tariff/gateways/{id}/{tail:.*}", bridge),
        ("GET", "/gateways/{id}/resource/{tail:.*}", resource),
    ]
    tokens = _Tokens()
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        real = PointTClient(session, tokens, base_url=url)
        client = coordinator.client
        client.get_tariff_bridge.side_effect = real.get_tariff_bridge
        client.get_tariff_hours.side_effect = real.get_tariff_hours
        await _cycle(coordinator)
        assert seen == ["bridge", "bridge", "resource"]
        assert tokens.forced == 1
        assert tbso_hours.status_known(coordinator)
        report = circuit_control_diagnostics(coordinator)["optimised_hours"]
        assert report["route"] == "resource"
        assert report["routes"]["bridge"]["outcome"] == "sign_in_required"
        freezer.tick(timedelta(days=1))
        await _cycle(coordinator)
    assert seen == ["bridge", "bridge", "resource", "resource"]
    assert tokens.forced == 1


async def test_a_bridge_server_error_falls_back_and_retries_hourly(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = ServiceUnavailable(503)
    client.get_tariff_hours.side_effect = ResourceNotFound("/x", 404)
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["outcome"] == "refused" and report["hours"] is None
    assert report["routes"]["bridge"]["outcome"] == "server_error"
    # Within the hour nothing; after it only the bridge (the resource way
    # refused today).
    clock.now += 3599
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 1
    clock.now += 2
    client.get_tariff_bridge.side_effect = None
    client.get_tariff_bridge.return_value = HOURS["answer"]
    await _cycle(coordinator)
    assert client.get_tariff_bridge.await_count == 2
    assert client.get_tariff_hours.await_count == 1
    assert circuit_control_diagnostics(coordinator)["optimised_hours"]["route"] == (
        "bridge"
    )


async def test_a_bridge_server_error_is_retried_after_a_sign_in_of_the_other_way(
    hass, freezer, clock, monkeypatch
):
    """The last way asking for a sign-in does not end the day while the
    other way failed only for now: the bridge is asked again after an hour,
    the resource way not before the next day."""
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_bridge.side_effect = ServiceUnavailable(503)
    client.get_tariff_hours.side_effect = AccessTokenRejected("rejected")
    await _cycle(coordinator)
    assert _counts(client) == (1, 1)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert report["outcome"] == "sign_in_required" and report["hours"] is None
    clock.now += 3599
    await _cycle(coordinator)
    assert _counts(client) == (1, 1)
    clock.now += 2
    client.get_tariff_bridge.side_effect = None
    client.get_tariff_bridge.return_value = HOURS["answer"]
    await _cycle(coordinator)
    assert _counts(client) == (2, 1)
    assert tbso_hours.status_known(coordinator)


async def test_a_rate_limit_on_the_bridge_asks_no_other_way(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_bridge.side_effect = RateLimited(retry_after=600)
    await _cycle(coordinator)
    coordinator.client.get_tariff_hours.assert_not_awaited()
    assert coordinator._cloud_backoff_until > 0


# --- R-31: the price of the hour -------------------------------------------------


PRICES = {"recording": [{"y": float(hour), "c": 4} for hour in range(24)]}


async def test_the_prices_are_asked_only_while_the_entity_listens(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_prices.return_value = PRICES
    await _cycle(coordinator)
    client.get_tariff_prices.assert_not_awaited()
    sensor = TariffHourPriceSensor(coordinator)
    sensor.hass = hass
    assert sensor.unique_id == "gateway:tbso:hour_price"
    assert sensor.entity_registry_enabled_default is False
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert "hourly_prices" in sensor._unrecorded_attributes
    await sensor.async_added_to_hass()
    assert coordinator.tbso_hours.prices_wanted == 1
    await _cycle(coordinator)
    assert client.get_tariff_prices.await_args.args[1:] == (3, date(2026, 11, 20))
    # 13:30: the price of hour 13 (y / c).
    assert sensor.native_value == 13 / 4
    assert sensor.extra_state_attributes == {
        "hourly_prices": [hour / 4 for hour in range(24)]
    }
    # Once a day.
    await _cycle(coordinator)
    assert client.get_tariff_prices.await_count == 1
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]["prices"]
    assert report == {
        "wanted": True,
        "outcome": "ok",
        "status": None,
        "count": 24,
        "attempts": 1,
    }
    sensor._call_on_remove_callbacks()
    assert coordinator.tbso_hours.prices_wanted == 0


@pytest.mark.parametrize(
    ("error", "retry"),
    [(ServiceUnavailable(500), True), (ResourceNotFound("/x", 404), False)],
    ids=["server_error", "refused"],
)
async def test_failed_prices_give_no_value(
    hass, freezer, clock, monkeypatch, error, retry
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    client = coordinator.client
    client.get_tariff_prices.side_effect = error
    coordinator.tbso_hours.prices_wanted = 1
    await _cycle(coordinator)
    sensor = TariffHourPriceSensor(coordinator)
    sensor.hass = hass
    assert sensor.native_value is None and not sensor.available
    assert sensor.extra_state_attributes is None
    clock.now += 3601
    client.get_tariff_prices.side_effect = None
    client.get_tariff_prices.return_value = PRICES
    await _cycle(coordinator)
    assert client.get_tariff_prices.await_count == (2 if retry else 1)
    assert (sensor.native_value is not None) is retry


async def test_prices_of_another_form_give_no_value(hass, freezer, clock, monkeypatch):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_prices.return_value = {"values": [1]}
    coordinator.tbso_hours.prices_wanted = 1
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]["prices"]
    assert report["outcome"] == "unexpected_form" and report["count"] is None


def test_the_prices_are_read_like_the_hours():
    assert tbso_hours.parse_prices(PRICES)[13] == 13 / 4
    assert tbso_hours.parse_prices(
        {"recording": [{"y": 2, "c": 0}, "x", {"y": "a", "c": 1}]}
    ) == (
        None,
        None,
        None,
    )
    assert tbso_hours.parse_prices([]) is None
    assert tbso_hours.parse_prices({"recording": None}) is None


# --- the client ------------------------------------------------------------------


@pytest.mark.usefixtures("socket_enabled")
async def test_the_client_asks_the_bridge_and_the_prices():
    seen: list[tuple[str, str]] = []

    async def handle(request: web.Request) -> web.Response:
        seen.append((request.path, request.query_string))
        return web.json_response(PRICES)

    routes = [
        ("GET", "/tariff/gateways/{id}/{tail:.*}", handle),
        ("GET", "/gateways/{id}/resource/{tail:.*}", handle),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        assert await client.get_tariff_bridge("gw", 3, "average") == PRICES
        await client.get_tariff_bridge("gw", 3, "actual")
        await client.get_tariff_prices("gw", 3, date(2026, 11, 20))
        for args in ((0, "average"), (True, "average"), (3, "other")):
            with pytest.raises(ValueError):
                await client.get_tariff_bridge("gw", *args)  # type: ignore[arg-type]
        for args in ((0, date(2026, 11, 20)), (3, "2026-11-20")):
            with pytest.raises(ValueError):
                await client.get_tariff_prices("gw", *args)  # type: ignore[arg-type]
    assert seen == [
        (
            "/tariff/gateways/gw/hcRetroBridge/gservice_tariff/relativePrice/3",
            "recording-type=average",
        ),
        (
            "/tariff/gateways/gw/hcRetroBridge/gservice_tariff/relativePrice/3",
            "recording-type=actual",
        ),
        (
            "/gateways/gw/resource/gservice_tariff/relativePrice/3",
            "interval=2026-11-20T00:00:00/2026-11-20T23:59:59"
            "&sample-rate=P1H&recording-type=actual",
        ),
    ]


def test_the_notice_names_no_gateway():
    from custom_components.bosch_buderus_heating import tbso_control

    assert tbso_control.notification_id("entry") == (
        "bosch_buderus_heating_tbso_switched_off_entry"
    )


# --- R-30: the notice and the off value of the switch ---------------------------


def test_no_off_value_without_a_current_reading_of_the_switch():
    coordinator = MagicMock()
    coordinator.display_snapshot.return_value = None
    assert tbso_control._off_value(coordinator) is None


def test_the_notice_needs_a_config_entry_and_never_fails_the_change(hass):
    coordinator = MagicMock(hass=hass, config_entry=None)
    with patch.object(tbso_control.pn, "async_create") as create:
        tbso_control._notify(coordinator)
    create.assert_not_called()
    coordinator.config_entry = MagicMock(entry_id="entry-1")
    with patch.object(
        tbso_control.pn, "async_create", side_effect=RuntimeError("no notice")
    ) as create:
        tbso_control._notify(coordinator)  # no error leaves
    create.assert_called_once()
    assert create.call_args.args[3] == tbso_control.notification_id("entry-1")
