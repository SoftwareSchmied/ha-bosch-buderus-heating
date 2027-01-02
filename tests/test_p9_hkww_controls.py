"""Phase 9, package p9-hkww: the controls of heating circuit, hot water and
heat generator (S-02, S-07, S-08, S-13, F-02, L-13, L-15, N-04, R-09).

The real coordinator and write service run on the fake gateways of
``tests/circuit_control_helpers.py`` and ``tests/helpers/write_contract.py``:
every change is read fresh, sent once and read back. Every value is
synthetic; expected, untested on a real installation.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from homeassistant.components import persistent_notification as pn
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import low_noise_start
from custom_components.bosch_buderus_heating import system_controls_extra as extra
from custom_components.bosch_buderus_heating.charge_duration import (
    duration_grid_check,
)
from custom_components.bosch_buderus_heating.circuit_controls import (
    SUMMER_WINTER_THRESHOLD_POLICY,
)
from custom_components.bosch_buderus_heating.coordinator import (
    ResourceSnapshot,
    write_read_back_schedule,
)
from custom_components.bosch_buderus_heating.dhw_disinfection import (
    TD_MODE_POLICY,
    selection_key,
)
from custom_components.bosch_buderus_heating.dhw_notices import (
    after_confirmed_appliance_target,
    after_confirmed_write,
    disinfection_notification_id,
    scald_notification_id,
)
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
    WriteNotConfirmed,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.write_follow_up import (
    DHW_TARIFF_STATUS_PATH,
    SECOND_PASS_DELAY,
    TARIFF_STATUS_PATH,
    after_write_paths,
    second_pass_candidate,
    second_pass_due,
    second_pass_status_path,
)
from custom_components.bosch_buderus_heating.write_policies import (
    CONNECTKEY_READ_BACK_DELAYS,
    ControlContext,
)
from custom_components.bosch_buderus_heating.writes import (
    DHW_LEVEL_POLICY,
    WriteService,
    advertised_options,
    assess_control,
)
from tests.circuit_control_helpers import (
    THRESHOLD,
    Cloud,
    coordinator_for,
    number_entity,
    number_paths,
    variant,
)
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
    reads_back_after,
)
from tests.test_live_write import FakeGateway, _reading, _write_and_follow
from tests.test_live_write import coordinator_for as live_coordinator

START = "/system/silentMode/startTime"
STOP = "/system/silentMode/stopTime"
NOISE_MODE = "/system/lowNoise/mode"
NOISE_DURATION = "/system/lowNoise/duration"
DHW = "/dhwCircuits/dhw1"
TD_MODE = DHW + "/tdMode"
DHW_MODE = DHW + "/operationMode"
HC_MODE = "/heatingCircuits/hc1/operationMode"
TARIFF_ID = "/system/variableTariff/tariffId"
HMI800 = ControlContext(icom=True, hmi800_hp_light=True, room_controller_checked=True)


def _plant(*items: dict[str, Any]) -> dict[str, Resource]:
    return {item["id"]: parse_resource(item) for item in items}


def _time(path: str = START, value: float = 1320, **fields: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": path,
        "type": "integerValue",
        "value": value,
        "writeable": 1,
        "unitOfMeasure": "mins",
        "minValue": 0,
        "maxValue": 1439,
    }
    item.update(fields)
    return {key: entry for key, entry in item.items() if entry is not None}


def _text(path: str, value: str, allowed=None, *, writable: bool = True) -> Resource:
    item: dict[str, Any] = {
        "id": path,
        "type": "stringValue",
        "value": value,
        "writeable": 1 if writable else 0,
    }
    if allowed is not None:
        item["allowedValues"] = list(allowed)
    return parse_resource(item)


def _numbers(resources) -> dict[str, Any]:
    return {item.resource_path: item for item in build_number_descriptions(resources)}


def _select(hass, coordinator, path: str, context=None) -> BoschBuderusSelect:
    descriptions = {
        item.resource_path: item
        for item in build_select_descriptions(coordinator.resources, context)
    }
    entity = BoschBuderusSelect(coordinator, descriptions[path])
    entity.hass = hass
    return entity


def _notices(hass) -> dict[str, dict]:
    return {
        key: dict(value)
        for key, value in pn._async_get_or_create_notifications(hass).items()  # type: ignore[attr-defined]
    }


def _sent(gateway: ContractGateway) -> list[tuple[str, Any]]:
    return [(item.path, item.value) for item in gateway.sent]


# ------------------------------------------------------------------ S-02


@pytest.mark.parametrize(
    "unit",
    [None, "", "m", "minute", "MINS", " Min ", "Minutes"],
)
def test_s02_every_minute_spelling_gives_the_window_time(unit):
    resources = _plant(_time(unitOfMeasure=unit))
    description = _numbers(resources)[START]
    assert description.write_policy is extra.START_TIME_POLICY
    assert description.native_unit_of_measurement == "min"


@pytest.mark.parametrize("unit", ["h", "H", "s", "C", "hours"])
def test_s02_hours_and_other_units_stay_refused(unit):
    resources = _plant(_time(unitOfMeasure=unit))
    assert assess_control(resources[START]).rejection_reason == "unsupported_unit"
    assert START not in _numbers(resources)


@pytest.mark.parametrize(
    ("fields", "bounds"),
    [
        ({"minValue": None, "maxValue": None}, (0, 1425)),
        ({"maxValue": None}, (0, 1425)),
        ({"minValue": None, "maxValue": 1200}, (0, 1200)),
        # Reported limits win.
        ({}, (0, 1439)),
    ],
)
def test_s02_missing_limits_take_the_fallback(fields, bounds):
    description = _numbers(_plant(_time(STOP, 360, **fields)))[STOP]
    assert (description.native_min_value, description.native_max_value) == bounds
    # Without a reported step, the step of a quarter hour.
    assert description.native_step == 15


async def test_s02_a_time_without_limits_and_unit_writes_once(hass):
    coordinator = coordinator_for(
        hass,
        _plant(_time(START, 1320, unitOfMeasure=None, minValue=None, maxValue=None)),
    )
    cloud = Cloud(coordinator)
    entity = number_entity(hass, coordinator, START)
    await entity.async_set_native_value(1380.0)
    assert cloud.puts == [(START, 1380)]
    # Beyond the fallback (1425) or off the quarter hours: nothing sent.
    for refused in (1440.0, 1430.0, 1390.0):
        with pytest.raises((ServiceValidationError, HomeAssistantError)):
            await entity.async_set_native_value(refused)
    assert cloud.puts == [(START, 1380)]


async def test_s02_a_failed_write_is_never_repeated(hass):
    coordinator = coordinator_for(hass, _plant(_time(START, 1320, unitOfMeasure="")))
    cloud = Cloud(coordinator)
    cloud.put_error = ServiceUnavailable(503)
    entity = number_entity(hass, coordinator, START)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_native_value(1335.0)
    assert cloud.puts == [(START, 1335)]


# ------------------------------------------------------------------ S-07


def _threshold_with_unit(unit: str | None) -> dict[str, Resource]:
    resources = variant("icom/season-circuit.json", "V1")
    resources[THRESHOLD] = replace(
        resources[THRESHOLD], metadata=replace(resources[THRESHOLD].metadata, unit=unit)
    )
    return resources


@pytest.mark.parametrize("unit", [None, "", "  "])
async def test_s07_a_heating_limit_without_a_unit_counts_in_celsius(hass, unit):
    resources = _threshold_with_unit(unit)
    assert THRESHOLD in number_paths(resources)
    coordinator = coordinator_for(hass, resources)
    cloud = Cloud(coordinator)
    entity = number_entity(hass, coordinator, THRESHOLD)
    assert entity.entity_description.write_policy is SUMMER_WINTER_THRESHOLD_POLICY
    assert entity.native_unit_of_measurement == "°C"
    await entity.async_set_native_value(18)
    assert cloud.puts == [(THRESHOLD, 18.0)]


@pytest.mark.parametrize("unit", ["K", "%", "bar", "mins"])
def test_s07_an_unknown_unit_stays_refused(unit):
    resources = _threshold_with_unit(unit)
    # Another unit (Kelvin also by its implausible limits) stays refused.
    assert assess_control(resources[THRESHOLD]).rejection_reason in (
        "unsupported_unit",
        "implausible_bounds",
    )
    assert THRESHOLD not in number_paths(resources)


def test_s07_only_the_circuit_temperature_settings_take_the_rule():
    assert SUMMER_WINTER_THRESHOLD_POLICY.missing_unit_celsius
    assert not extra.START_TIME_POLICY.missing_unit_celsius
    assert not extra.LOW_NOISE_DURATION_POLICY.missing_unit_celsius


# ------------------------------------------------------------------ S-08


@pytest.mark.parametrize(
    ("device_type", "icom", "schedule"),
    [
        ("K40RF", False, CONNECTKEY_READ_BACK_DELAYS),
        ("k30rf", False, CONNECTKEY_READ_BACK_DELAYS),
        ("MX300", False, CONNECTKEY_READ_BACK_DELAYS),
        ("mx400", False, CONNECTKEY_READ_BACK_DELAYS),
        ("icom", True, ICOM_READ_BACK_DELAYS),
        ("rrc2", False, None),
        (None, False, None),
        ("somethingElse", False, None),
    ],
)
def test_s08_the_read_back_schedule_by_gateway(device_type, icom, schedule):
    gateway = Gateway("gateway", device_type=device_type)
    assert write_read_back_schedule(gateway, icom=icom) == schedule


def test_s08_the_schedule_of_a_k40_gateway():
    assert CONNECTKEY_READ_BACK_DELAYS == (0.5, 1.0, 2.0, 3.0, 4.0)
    assert sum(CONNECTKEY_READ_BACK_DELAYS) == 10.5


def _recording_service(coordinator, sleeps: list[float], on_sleep=None) -> None:
    async def sleep(delay: float) -> None:
        sleeps.append(delay)
        if on_sleep is not None:
            on_sleep()

    coordinator._write_service = WriteService(
        coordinator.client,
        sleep=sleep,
        read_back_schedule=write_read_back_schedule(coordinator.gateway, icom=False),
    )


async def test_s08_the_coordinator_of_a_k40_reads_back_five_times(hass):
    coordinator = coordinator_for(hass, _plant(_time(START, 1320)), device_type="K40RF")
    assert coordinator.write_read_back_delays() == CONNECTKEY_READ_BACK_DELAYS
    # The deadline of the write leaves room for the longer schedule.
    assert coordinator._write_deadline(None, 1).total_seconds() >= 60
    cloud = Cloud(coordinator)
    sleeps: list[float] = []
    _recording_service(coordinator, sleeps)
    # The gateway keeps showing the old value: not confirmed after 10.5 s.
    cloud.stuck[START] = 1320
    entity = number_entity(hass, coordinator, START)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_native_value(1335.0)
    assert cloud.puts == [(START, 1335)]
    assert sleeps == list(CONNECTKEY_READ_BACK_DELAYS)


async def test_s08_a_late_confirmation_ends_the_reading(hass):
    coordinator = coordinator_for(hass, _plant(_time(START, 1320)), device_type="K40RF")
    cloud = Cloud(coordinator)
    sleeps: list[float] = []

    def confirm_after_the_fourth_wait() -> None:
        if len(sleeps) == 4:
            cloud.stuck.pop(START, None)

    _recording_service(coordinator, sleeps, confirm_after_the_fourth_wait)
    cloud.stuck[START] = 1320
    await number_entity(hass, coordinator, START).async_set_native_value(1335.0)
    # Confirmed by the read after the wait of 3 s (6.5 s in all): one PUT.
    assert cloud.puts == [(START, 1335)]
    assert sleeps == [0.5, 1.0, 2.0, 3.0]


# ------------------------------------------------------------------ S-13


def _duration(minimum: float, maximum: float = 240) -> Resource:
    return parse_resource(
        {
            "id": DHW + "/chargeDuration",
            "type": "floatValue",
            "value": minimum,
            "writeable": 1,
            "unitOfMeasure": "mins",
            "minValue": minimum,
            "maxValue": maximum,
        }
    )


@pytest.mark.parametrize(
    ("minimum", "value", "accepted"),
    [
        # h·60 + k·min with the minutes up to 60 - min (S-13) …
        (10, 20, True),
        (10, 50, True),
        (10, 110, True),
        (20, 40, True),
        (20, 100, True),
        (45, 105, True),
        # … besides the quarter hours from 0 or from the minimum (X93).
        (10, 55, True),
        (20, 50, True),
        (45, 90, True),
        # Off every grid.
        (10, 52, False),
        (10, 57, False),
        (20, 55, False),
        (45, 100, False),
        # A minimum of an hour or more: full hours only (P09.2).
        (60, 120, True),
        (60, 90, False),
    ],
)
def test_s13_the_minute_grid_of_the_shortest_duration(minimum, value, accepted):
    result = duration_grid_check(_duration(minimum), value, {})
    assert (result is None) is accepted, result


# ------------------------------------------------------------------ F-02


def _number(path: str, value: float, lo: float = 30, hi: float = 70) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit="C", minimum=lo, maximum=hi, writable=True
        ),
    )


@pytest.mark.parametrize(
    "path",
    [
        DHW + "/temperatureLevels/off",
        DHW + "/temperatureLevels/on",
        DHW + "/dhwSpLevels/comfort",
        DHW + "/manualSetpoint",
        DHW + "/manualsetpoint",
    ],
)
async def test_f02_every_writable_hot_water_temperature_warns(hass, path):
    """The notice after the confirmed write of each kind of hot water
    temperature (the write itself: tests/test_dhw_notices.py)."""
    gateway = ContractGateway(_number(path, 55))
    coordinator = contract_coordinator(hass, gateway)
    after_confirmed_write(coordinator, path, 60, _number(path, 60))
    assert not _notices(hass)
    after_confirmed_write(coordinator, path, 65, _number(path, 65))
    notice = _notices(hass).get(
        scald_notification_id(coordinator.config_entry.entry_id, "dhw1")
    )
    assert notice is not None and "65 °C" in notice["message"]


async def test_f02_no_notice_up_to_60_or_without_a_confirmation(hass):
    path = DHW + "/temperatureLevels/high"
    gateway = ContractGateway(_number(path, 55))
    coordinator = contract_coordinator(hass, gateway)
    policy = DHW_LEVEL_POLICY
    await coordinator.async_write_control(path, 60, policy)
    assert not _notices(hass)
    gateway.read_back(DEVIATING)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(path, 65, policy)
    assert gateway.write_count() == 2
    assert not _notices(hass)


async def test_f02_the_appliance_target_warns_above_60(hass):
    after_confirmed_appliance_target(hass, "entry", "bacon_water_heater.tank", 60.0)
    assert not _notices(hass)
    after_confirmed_appliance_target(hass, "entry", "bacon_water_heater.tank", 65.0)
    notice = _notices(hass)[scald_notification_id("entry", "bacon_water_heater.tank")]
    assert "65 °C" in notice["message"]
    # Never a failure, also not for a value that is no number.
    after_confirmed_appliance_target(hass, "entry", "x", float("nan"))
    after_confirmed_appliance_target(None, "entry", "x", 70.0)  # type: ignore[arg-type]
    assert len(_notices(hass)) == 1


# ------------------------------------------------------------------ L-13


def test_l13_a_writable_disinfection_mode_is_a_disabled_selection():
    resources = {TD_MODE: _text(TD_MODE, "on", ("on", "off"))}
    (description,) = build_select_descriptions(resources)
    assert description.resource_path == TD_MODE
    assert description.write_policy is TD_MODE_POLICY
    assert description.translation_key == "hot_water_disinfection_mode"
    assert description.entity_registry_enabled_default is False
    assert selection_key(TD_MODE_POLICY) == "hot_water_disinfection_mode"
    assert selection_key(object()) is None


@pytest.mark.parametrize(
    "resource",
    [
        _text(TD_MODE, "on", ("on", "off"), writable=False),
        _text(TD_MODE, "on", ("on",)),
        _text(TD_MODE, "on", ()),
        _text(TD_MODE, "auto", ("on", "off")),
        _text("/dhwCircuits/dhw1/tdModeX", "on", ("on", "off")),
    ],
)
def test_l13_no_selection_without_a_writable_list(resource):
    assert not build_select_descriptions({resource.path: resource})


def test_l13_the_options_follow_the_list_in_the_order_on_off():
    resources = {TD_MODE: _text(TD_MODE, "off", ("off", "on", "stop", ""))}
    (description,) = build_select_descriptions(resources)
    assert list(description.options)[:2] == ["on", "off"]
    assert "" not in description.options


async def test_l13_switching_off_warns_and_on_removes_it(hass):
    gateway = ContractGateway(_text(TD_MODE, "on", ("on", "off")))
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, TD_MODE)
    notice = disinfection_notification_id(coordinator.config_entry.entry_id, "dhw1")
    await entity.async_select_option("off")
    assert _sent(gateway) == [(TD_MODE, "off")]
    assert "Legionella" in _notices(hass)[notice]["message"]
    await entity.async_select_option("on")
    assert notice not in _notices(hass)
    assert gateway.write_count() == 2


@pytest.mark.parametrize("failure", [403, 404, 429, 500, 503, TIMEOUT])
async def test_l13_a_failed_switch_off_is_sent_once_and_never_warns(hass, failure):
    gateway = ContractGateway(_text(TD_MODE, "on", ("on", "off")))
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, TD_MODE)
    gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("off")
    assert gateway.write_count() == 1
    assert not _notices(hass)


@pytest.mark.parametrize("mode", [DEVIATING, MISSING])
async def test_l13_an_unconfirmed_switch_off_never_warns(hass, mode):
    gateway = ContractGateway(_text(TD_MODE, "on", ("on", "off")))
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, TD_MODE)
    gateway.read_back(mode)
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("off")
    assert gateway.write_count() == 1
    assert not _notices(hass)


# ------------------------------------------------------------------ L-15

DERIVED = [
    DHW + "/currentTemperatureLevel",
    DHW + "/currentSetpoint",
    DHW + "/chargeRemainingTime",
    DHW_TARIFF_STATUS_PATH,
]


def test_l15_hot_water_changes_read_the_derived_values_once():
    for leaf in (
        "temperatureLevels/high",
        "temperatureLevels/eco",
        "singleChargeSetpoint",
        "chargeDuration",
    ):
        assert list(after_write_paths(f"{DHW}/{leaf}")) == DERIVED, leaf
        assert second_pass_candidate(f"{DHW}/{leaf}", 50)
        assert second_pass_status_path(f"{DHW}/{leaf}") == DHW_TARIFF_STATUS_PATH
    assert list(after_write_paths(DHW + "/charge")) == [DHW + "/tdMode", *DERIVED]
    assert list(after_write_paths(DHW_MODE)) == [DHW + "/learningWeek", *DERIVED]
    assert after_write_paths(DHW + "/chargeRemainingTime") == ()
    assert after_write_paths(DHW + "/temperatureLevels") == ()
    assert second_pass_status_path(HC_MODE) == TARIFF_STATUS_PATH


@pytest.mark.parametrize(
    ("tariff", "status", "due"),
    [
        ("dynamic", "on", True),
        ("dynamic", "ON ", True),
        ("dynamic", "off", False),
        ("dynamic", "Off", False),
        ("", "on", False),
        (None, "on", False),
        ("dynamic", None, False),
    ],
)
def test_l15_the_second_reading_follows_the_hot_water_tariff_status(
    tariff, status, due
):
    readings = {}
    if tariff is not None:
        readings[TARIFF_ID] = _text(TARIFF_ID, tariff)
    if status is not None:
        readings[DHW_TARIFF_STATUS_PATH] = _text(DHW_TARIFF_STATUS_PATH, status)
    # The heating circuit status says nothing about the hot water.
    readings[TARIFF_STATUS_PATH] = _text(TARIFF_STATUS_PATH, "on")
    assert second_pass_due(readings, DHW_TARIFF_STATUS_PATH) is due


def _dhw_plant(hass, status: str):
    level = DHW + "/temperatureLevels/high"
    resources = [
        _reading(level, 55.0, unit="C", minimum=30, maximum=60, writable=True),
        _reading(DHW + "/currentTemperatureLevel", "high"),
        _reading(DHW + "/currentSetpoint", 55.0, unit="C"),
        _reading(DHW + "/chargeRemainingTime", 0.0, unit="mins"),
        _reading(TARIFF_ID, "dynamic"),
        _reading(DHW_TARIFF_STATUS_PATH, status),
    ]
    gateway = FakeGateway(*resources)
    coordinator = live_coordinator(hass, gateway, *resources)
    coordinator._paths_by_group = {}
    coordinator.room_controller_checked = True
    return level, gateway, coordinator


async def test_l15_a_hot_water_change_reads_its_values_after_the_write(hass):
    level, gateway, coordinator = _dhw_plant(hass, "on")
    delays, reads = await _write_and_follow(coordinator, gateway, level, 58.0)
    assert gateway.puts == [(level, 58.0)]
    # With the hot water tariff status on: once more, never a third time.
    assert delays == [5.0, SECOND_PASS_DELAY]
    assert reads == [sorted(DERIVED), sorted(DERIVED)]


async def test_l15_with_the_tariff_status_off_one_reading(hass):
    level, gateway, coordinator = _dhw_plant(hass, "off")
    delays, reads = await _write_and_follow(coordinator, gateway, level, 58.0)
    assert delays == [5.0]
    assert reads == [sorted(DERIVED)]


# ------------------------------------------------------------------ N-04


def _noise_plant(mode: str = "inactive", duration: float | None = 120, **fields):
    items = [_text(NOISE_MODE, mode, ("inactive", "active_off", "active_low"))]
    if duration is not None:
        item: dict[str, Any] = {
            "id": NOISE_DURATION,
            "type": "integerValue",
            "value": duration,
            "writeable": 1,
            "unitOfMeasure": "mins",
            "minValue": 15,
            "maxValue": 720,
        }
        item.update(fields)
        items.append(parse_resource(item))
    return items


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("active_low", True),
        ("active_off", True),
        ("on", True),
        ("inactive", False),
        ("Inactive ", False),
        ("", False),
        (None, False),
    ],
)
def test_n04_what_counts_as_a_start(mode, expected):
    assert low_noise_start.starts(extra.LOW_NOISE_MODE_POLICY, mode) is expected
    assert not low_noise_start.starts(object(), "active_low")


async def test_n04_a_start_writes_the_mode_then_the_duration(hass):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    await entity.async_select_option("active_low")
    assert _sent(gateway) == [(NOISE_MODE, "active_low"), (NOISE_DURATION, 120)]
    assert isinstance(gateway.sent[1].value, int)
    assert coordinator.data[NOISE_MODE].resource.value == "active_low"


async def test_n04_stopping_writes_only_the_mode(hass):
    gateway = ContractGateway(*_noise_plant("active_low"))
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    await entity.async_select_option("inactive")
    assert _sent(gateway) == [(NOISE_MODE, "inactive")]


@pytest.mark.parametrize(
    "plant",
    [
        _noise_plant(duration=None),
        _noise_plant(writeable=0),
        _noise_plant(duration=90.5, type="floatValue"),
        _noise_plant(unitOfMeasure="C"),
    ],
    ids=["missing", "read_only", "fraction", "other_unit"],
)
async def test_n04_without_a_usable_duration_only_the_mode(hass, plant):
    gateway = ContractGateway(*plant)
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    await entity.async_select_option("active_low")
    assert _sent(gateway) == [(NOISE_MODE, "active_low")]


async def test_n04_a_failed_mode_writes_no_duration(hass):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    gateway.fail_next_write(503)
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("active_low")
    assert _sent(gateway) == [(NOISE_MODE, "active_low")]


def _noise_notice(coordinator) -> str:
    return low_noise_start.notification_id(coordinator.config_entry.entry_id)


@pytest.mark.parametrize("failure", [404, 403, 409, 429, 503, TIMEOUT])
async def test_n04_a_failed_duration_is_a_notice_of_its_own(hass, failure):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    gateway.fail_next_write(failure, path=NOISE_DURATION)
    # The confirmed mode is no failure, whatever happens to the duration.
    await entity.async_select_option("active_low")
    assert coordinator.data[NOISE_MODE].resource.value == "active_low"
    # The duration was sent once and never again.
    assert gateway.write_count(path=NOISE_DURATION) == 1
    assert gateway.write_count() == 2
    # A timeout or a server error is resolved by reading back: the gateway
    # shows the duration sent. A refusal or a rate limit is a notice.
    refused = not reads_back_after(failure)
    assert (_noise_notice(coordinator) in _notices(hass)) is refused
    if failure == 404:
        # The next start whose duration is confirmed removes the notice
        # (after a rate limit the cloud waits first).
        await entity.async_select_option("inactive")
        await entity.async_select_option("active_low")
        assert _noise_notice(coordinator) not in _notices(hass)
        assert gateway.write_count(path=NOISE_DURATION) == 2


def _resets_the_duration(
    gateway: ContractGateway, coordinator=None, *, keeps_reset: bool = False
) -> None:
    """The gateway resets the duration to 60 with a new mode; with
    ``keeps_reset`` it ignores a duration written afterwards. With
    ``coordinator``, a cycle shows the reset before the mode is confirmed."""
    put = gateway.apply

    def apply(method: str, path: str, value: Any) -> None:
        if path == NOISE_DURATION and keeps_reset:
            return
        put(method, path, value)
        if path == NOISE_MODE:
            put(method, NOISE_DURATION, 60)
            if coordinator is not None:
                coordinator.data[NOISE_DURATION] = ResourceSnapshot(
                    gateway.state[NOISE_DURATION], True, datetime.now(UTC)
                )

    gateway.apply = apply


@pytest.mark.parametrize("seen", [False, True], ids=["unseen", "seen_by_a_cycle"])
async def test_n04_a_duration_reset_with_the_mode_is_written_again(hass, seen):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    _resets_the_duration(gateway, coordinator if seen else None)
    await entity.async_select_option("active_low")
    # The duration shown before the mode, although the gateway reports 60.
    assert _sent(gateway) == [(NOISE_MODE, "active_low"), (NOISE_DURATION, 120)]
    assert gateway.state[NOISE_DURATION].value == 120
    # Read fresh before the request and read back after it.
    assert gateway.read_back_count(NOISE_DURATION) >= 2
    assert coordinator.data[NOISE_DURATION].resource.value == 120
    assert _noise_notice(coordinator) not in _notices(hass)


async def test_n04_a_reset_the_gateway_keeps_is_a_notice(hass):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    _resets_the_duration(gateway, coordinator, keeps_reset=True)
    await entity.async_select_option("active_low")
    assert coordinator.data[NOISE_MODE].resource.value == "active_low"
    assert gateway.write_count(path=NOISE_DURATION) == 1
    notice = _notices(hass)[_noise_notice(coordinator)]
    assert notice["title"] == "Low-noise operation: duration not saved"
    assert coordinator.gateway.gateway_id not in repr(notice)


async def test_n04_a_duration_that_is_no_longer_writable_is_a_notice(hass):
    gateway = ContractGateway(*_noise_plant())
    coordinator = contract_coordinator(hass, gateway)
    entity = _select(hass, coordinator, NOISE_MODE)
    gateway.state[NOISE_DURATION] = replace(
        gateway.state[NOISE_DURATION],
        metadata=replace(gateway.state[NOISE_DURATION].metadata, writable=False),
    )
    await entity.async_select_option("active_low")
    assert gateway.write_count(path=NOISE_DURATION) == 0
    assert _noise_notice(coordinator) in _notices(hass)


# ------------------------------------------------------------------ R-09


@pytest.mark.parametrize(
    ("path", "hidden", "options"),
    [
        (DHW_MODE, "ownprogram", ("off", "eco", "low", "high", "ownprogram")),
        (HC_MODE, "auto", ("manual", "auto")),
    ],
)
def test_r09_hmi800_hp_light_does_not_offer_the_mode(path, hidden, options):
    resource = _text(path, options[0], options)
    policy = assess_control(resource).policy
    assert hidden not in advertised_options(resource, policy, HMI800)
    assert hidden in advertised_options(resource, policy, ControlContext(icom=True))
    (description,) = [
        item
        for item in build_select_descriptions({path: resource}, HMI800)
        if item.resource_path == path
    ]
    assert hidden not in description.options


@pytest.mark.parametrize(
    ("path", "current", "options"),
    [
        (DHW_MODE, "ownprogram", ("off", "eco", "ownprogram")),
        (HC_MODE, "auto", ("manual", "auto")),
    ],
)
def test_r09_a_hidden_mode_that_is_current_stays_readable(path, current, options):
    resource = _text(path, current, options)
    assessment = assess_control(resource, HMI800)
    assert assessment.current_value_issue is None
    assert current in assessment.options


async def test_r09_the_climate_offers_no_auto_on_hmi800(hass):
    from homeassistant.components.climate.const import HVACMode

    from custom_components.bosch_buderus_heating.heating_climate import (
        HeatingCircuitClimate,
    )

    root = "/heatingCircuits/hc1"
    info = parse_resource(
        {"id": "/system/info", "type": "systeminfo", "values": [{"Id": 240, "Tok": 9}]}
    )
    gateway = ContractGateway(
        _text(HC_MODE, "manual", ("manual", "auto")),
        _number(root + "/manualRoomSetpoint", 20.0, 5, 30),
        info,
    )
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    assert coordinator.control_context().hmi800_hp_light
    entity = HeatingCircuitClimate(coordinator, root)
    entity.hass = hass
    assert HVACMode.AUTO not in entity.hvac_modes
    assert HVACMode.HEAT in entity.hvac_modes


def test_r09_no_effect_without_the_controller():
    resource = _text(HC_MODE, "manual", ("manual", "auto"))
    policy = assess_control(resource).policy
    assert advertised_options(resource, policy, None) == ("manual", "auto")


def test_s13_the_hour_grid_itself():
    from custom_components.bosch_buderus_heating.charge_duration import (
        _on_hour_grid,
    )

    assert _on_hour_grid(30, 60) is False
    assert _on_hour_grid(30, 0) is False
    # A value a hair below a full hour counts as that hour.
    assert _on_hour_grid(120 - 1e-12, 10) is True
    assert _on_hour_grid(110, 10) is True
    assert _on_hour_grid(115, 10) is False
