"""Wallbox access protection, phase limit, readings and details.

Synthetic data only: a fake client answers the objects and single values of
one wallbox. These tests show the rules for the expected shapes, not that a
real wallbox behaves like this.
"""

import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import wallbox_history
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteRejected,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.wallbox import parse_section
from custom_components.bosch_buderus_heating.wallbox_control import (
    COMMAND_SPACING,
    PHASE_RULE,
    READ_BACK_DELAYS,
    WallboxRejected,
    WallboxStrategyIncomplete,
    async_set_phase_limit,
    async_set_setting,
    async_set_strategy,
    async_start,
    number_bounds,
    start_issue,
)
from custom_components.bosch_buderus_heating.wallbox_details import (
    DETAIL_FIELDS,
    detail_value,
    parse_details,
    solar_surplus,
)
from custom_components.bosch_buderus_heating.wallbox_entities import (
    WallboxFlag,
    WallboxReading,
    WallboxSwitch,
    async_wallbox_call,
    cached_view,
)
from custom_components.bosch_buderus_heating.wallbox_history_sensor import (
    LAST_SESSION_COST,
    WallboxHistorySensor,
)
from tests.test_wallbox_controls import (
    ROOT,
    _spec,
    fixture,
    settle,
    sleeper,
    wallbox,
)

EM = "telemetry/emStatus"
PHASES = "conf/overloadProtection/currentLimit"


def asked(fake, path):
    return sum(call == ("GET", path) for call in fake.calls)


# F-04: the phase current up to the meter maximum ----------------------------


@pytest.mark.parametrize(
    ("meter", "maximum"), [(35, 35.0), (63, 63.0), (80, 63.0), (0, 63.0)]
)
async def test_phase_current_stops_at_the_meter_maximum(hass, meter, maximum):
    data = fixture()
    data["leaves"]["info/extmeterCurrentMaximum"]["value"] = meter
    coordinator, _ = await wallbox(hass, data)
    view = cached_view(coordinator)
    bounds = number_bounds(view, PHASE_RULE, view.leaves.get(PHASES))
    assert bounds is not None
    assert bounds[1] == maximum


async def test_a_phase_current_above_the_meter_maximum_is_never_sent(hass):
    data = fixture()
    data["leaves"]["info/extmeterCurrentMaximum"]["value"] = 35
    coordinator, fake = await wallbox(hass, data)
    settle(fake)
    with pytest.raises(WriteValidationError):
        await async_set_phase_limit(coordinator, 0, 36, sleep=sleeper())
    assert fake.writes() == []
    await async_set_phase_limit(coordinator, 0, 35, sleep=sleeper())
    assert fake.writes() == [("PUT", PHASES, [35.0, 32.0, 32.0])]


async def test_a_meter_maximum_below_sixteen_gives_no_range(hass):
    data = fixture()
    data["leaves"]["info/extmeterCurrentMaximum"]["value"] = 10
    coordinator, fake = await wallbox(hass, data)
    view = cached_view(coordinator)
    assert number_bounds(view, PHASE_RULE, view.leaves.get(PHASES)) is None
    settle(fake)
    for value in (10, 16):
        with pytest.raises(WriteValidationError):
            await async_set_phase_limit(coordinator, 0, value, sleep=sleeper())
    assert fake.writes() == []


async def test_without_a_meter_maximum_the_phase_current_goes_to_63(hass):
    data = fixture()
    del data["leaves"]["info/extmeterCurrentMaximum"]
    coordinator, _ = await wallbox(hass, data)
    view = cached_view(coordinator)
    assert number_bounds(view, PHASE_RULE, view.leaves.get(PHASES))[1] == 63.0


# S-38: a missing limiter ----------------------------------------------------


def test_a_missing_limiter_reads_none_an_empty_one_unknown():
    values = fixture()["telemetry"]["values"]
    del values["limiter"]
    assert parse_section("telemetry", {"values": values}).values["limiter"] == "none"
    for raw in ("", "unknown", 5):
        values["limiter"] = raw
        snapshot = parse_section("telemetry", {"values": values})
        assert snapshot.values["limiter"] is None


@pytest.mark.parametrize("limiter", [None, ""])
async def test_start_from_paused_with_a_missing_or_empty_limiter(hass, limiter):
    data = fixture()
    values = data["telemetry"]["values"]
    values["wbState"] = "SuspendedEVSE"
    if limiter is None:
        del values["limiter"]
    else:
        values["limiter"] = limiter
    coordinator, fake = await wallbox(hass, data)
    assert start_issue(cached_view(coordinator)) is None
    settle(fake)
    await async_start(coordinator, sleep=sleeper())
    assert fake.writes() == [("POST", "start", {"name": ""})]
    sensor = WallboxReading(coordinator, _spec("limiter"))
    # A missing field shows "none"; an empty one stays unknown (no sensor).
    assert _spec("limiter").creatable(cached_view(coordinator)) is (limiter is None)
    assert sensor.native_value == ("none" if limiter is None else None)


# S-39: back to normal mode ends boost first ---------------------------------


async def _boosting(hass):
    coordinator, fake = await wallbox(hass)
    fake.leaf("conf/chargingStrategy", "solar-eco")
    fake.leaf("telemetry/forceActive", "on")
    return coordinator, fake


async def test_boost_is_ended_and_the_next_request_waits_five_seconds(hass):
    coordinator, fake = await _boosting(hass)
    settle(fake)
    sleep = sleeper()
    with patch(ROOT + ".wallbox_control.monotonic", return_value=1000.0):
        await async_set_strategy(coordinator, "manual", sleep=sleep)
    assert fake.writes() == [
        ("POST", "force/limitReset", {}),
        ("PUT", "conf/chargingStrategy", "default"),
    ]
    waits = [call.args[0] for call in sleep.await_args_list]
    # The read-back of boost, the rest of the five seconds, the read-back of
    # the strategy.
    assert COMMAND_SPACING in waits
    assert coordinator.write_counts == {"strategy_confirmed": 1}


async def test_a_command_moments_before_refuses_unsent(hass):
    coordinator, fake = await _boosting(hass)
    settle(fake)
    with patch(ROOT + ".wallbox_control.monotonic", return_value=1000.0):
        coordinator.last_command = 1000.0 - COMMAND_SPACING + 1
        with pytest.raises(HomeAssistantError) as caught:
            await async_wallbox_call(
                coordinator,
                async_set_strategy(coordinator, "manual", sleep=sleeper()),
            )
    assert caught.value.translation_key == "write_busy"
    assert fake.writes() == []


@pytest.mark.parametrize(
    "error",
    [ResourceForbidden("cmd", 403), ResourceNotFound("cmd", 404), RateLimited(60)],
)
async def test_a_refused_boost_end_sends_no_strategy(hass, error):
    coordinator, fake = await _boosting(hass)
    settle(fake)
    fake.errors["POST force/limitReset"] = error
    with pytest.raises((WriteRejected, RateLimited)):
        await async_set_strategy(coordinator, "manual", sleep=sleeper())
    assert fake.writes() == [("POST", "force/limitReset", {})]
    assert fake.data["leaves"]["conf/chargingStrategy"]["value"] == "solar-eco"


async def test_a_boost_end_that_reads_back_unchanged_sends_no_strategy(hass):
    coordinator, fake = await _boosting(hass)
    # The wallbox does not apply the command.
    with pytest.raises(WriteNotConfirmed):
        await async_set_strategy(coordinator, "manual", sleep=sleeper())
    assert fake.writes() == [("POST", "force/limitReset", {})]


@pytest.mark.parametrize("error", [RequestTimeout(), ServiceUnavailable(503)])
async def test_a_lost_answer_of_the_boost_end_is_read_back(hass, error):
    coordinator, fake = await _boosting(hass)
    settle(fake)
    fake.errors["POST force/limitReset"] = error
    await async_set_strategy(coordinator, "manual", sleep=sleeper())
    assert [call[1] for call in fake.writes()] == [
        "force/limitReset",
        "conf/chargingStrategy",
    ]


@pytest.mark.parametrize(
    "error",
    [
        ResourceForbidden("conf", 403),
        UnexpectedHttpStatus(400),
        RateLimited(60),
    ],
)
async def test_a_failed_strategy_after_the_boost_end_is_incomplete(hass, error):
    coordinator, fake = await _boosting(hass)
    settle(fake)
    fake.errors["PUT conf/chargingStrategy"] = error
    with pytest.raises(HomeAssistantError) as caught:
        await async_wallbox_call(
            coordinator, async_set_strategy(coordinator, "manual", sleep=sleeper())
        )
    assert caught.value.translation_key == "wallbox_strategy_incomplete"
    assert isinstance(caught.value.__cause__, WallboxStrategyIncomplete)
    assert len(fake.writes()) == 2
    assert fake.data["leaves"]["telemetry/forceActive"]["value"] == "off"
    assert coordinator.write_counts == {"strategy_incomplete": 1}


async def test_a_normal_strategy_leaves_a_running_boost_alone(hass):
    coordinator, fake = await wallbox(hass)
    fake.leaf("telemetry/forceActive", "on")
    settle(fake)
    await async_set_strategy(coordinator, "manual", sleep=sleeper())
    assert fake.writes() == []


# L-28: the energy manager status as a single value --------------------------


async def test_the_single_value_is_never_read_while_the_object_has_it(hass):
    coordinator, fake = await wallbox(hass)
    assert EM not in coordinator.leaves
    assert EM not in coordinator.leaf_errors
    release = coordinator.demand_leaf(EM)
    for _ in range(4):
        await coordinator.async_refresh()
    release()
    assert asked(fake, EM) == 0
    reading = WallboxReading(coordinator, _spec("energy_manager"))
    assert reading.native_value == "inactive"


async def test_the_single_value_fills_in_for_a_missing_object_field(hass):
    data = fixture()
    del data["telemetry"]["values"]["emStatus"]
    data["leaves"][EM] = {
        "id": "/rest/v1/cp0/" + EM,
        "type": "stringValue",
        "writeable": 0,
        "value": "activeDhw",
    }
    coordinator, _ = await wallbox(hass, data)
    view = cached_view(coordinator)
    assert view.telemetry["energy_manager"] is None
    assert _spec("energy_manager").creatable(view)
    reading = WallboxReading(coordinator, _spec("energy_manager"))
    assert reading.native_value == "active_hot_water"


async def test_a_missing_single_value_is_ignored_silently(hass, caplog):
    data = fixture()
    del data["telemetry"]["values"]["emStatus"]
    coordinator, fake = await wallbox(hass, data)
    assert coordinator.leaf_errors[EM] == "http_404"
    assert not _spec("energy_manager").creatable(cached_view(coordinator))
    assert not [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and "emStatus" in record.getMessage()
    ]
    # Never asked again.
    fake.calls.clear()
    for _ in range(3):
        await coordinator.async_refresh()
    assert asked(fake, EM) == 0


async def test_an_old_firmware_never_asks_for_the_single_value(hass):
    data = fixture()
    del data["telemetry"]["values"]["emStatus"]
    data["info"]["values"]["softwareVersion"] = "3.9.0"
    coordinator, _ = await wallbox(hass, data)
    assert EM not in coordinator.leaves
    assert EM not in coordinator.leaf_errors


# R-23: access protection ----------------------------------------------------


@pytest.mark.parametrize(
    ("key", "path"),
    [("require_authentication", "conf/auth"), ("rfid_lock", "conf/rfid/secure")],
)
async def test_access_switches_are_disabled_config_and_written_once(hass, key, path):
    coordinator, fake = await wallbox(hass)
    spec = _spec(key)
    assert spec.enabled is False
    assert spec.category.value == "config"
    assert spec.creatable(cached_view(coordinator))
    settle(fake)
    switch = WallboxSwitch(coordinator, spec)
    assert switch.is_on is False
    await async_set_setting(coordinator, key, True, sleep=sleeper())
    assert fake.writes() == [("PUT", path, "on")]
    assert switch.is_on is True
    await async_set_setting(coordinator, key, True, sleep=sleeper())
    assert len(fake.writes()) == 1
    await async_set_setting(coordinator, key, False, sleep=sleeper())
    assert fake.writes()[-1] == ("PUT", path, "off")
    assert switch.is_on is False


async def test_the_authentication_switch_updates_the_configuration_object(hass):
    coordinator, fake = await wallbox(hass)
    settle(fake)
    await async_set_setting(
        coordinator, "require_authentication", True, sleep=sleeper()
    )
    assert cached_view(coordinator).conf["authentication"] == "on"
    flag = WallboxFlag(coordinator, _spec("authentication_required"))
    assert flag.is_on is True


@pytest.mark.parametrize("key", ["require_authentication", "rfid_lock"])
@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (ResourceForbidden("conf", 403), WriteRejected),
        (ResourceNotFound("conf", 404), WriteRejected),
        (UnexpectedHttpStatus(400), WriteRejected),
        (RateLimited(60), RateLimited),
    ],
)
async def test_a_refused_access_change_is_not_read_back(hass, key, error, raised):
    coordinator, fake = await wallbox(hass)
    path = {"require_authentication": "conf/auth", "rfid_lock": "conf/rfid/secure"}
    fake.errors["PUT " + path[key]] = error
    sleep = sleeper()
    with pytest.raises(raised):
        await async_set_setting(coordinator, key, True, sleep=sleep)
    assert fake.writes() == [("PUT", path[key], "on")]
    assert not sleep.await_count


@pytest.mark.parametrize("error", [RequestTimeout(), ServiceUnavailable(503)])
async def test_a_lost_answer_of_an_access_change_is_resolved_by_reading(hass, error):
    coordinator, fake = await wallbox(hass)
    settle(fake)
    fake.errors["PUT conf/rfid/secure"] = error
    await async_set_setting(coordinator, "rfid_lock", True, sleep=sleeper())
    assert fake.writes() == [("PUT", "conf/rfid/secure", "on")]
    assert coordinator.write_counts == {"rfid_lock_confirmed": 1}


async def test_an_access_change_that_reads_back_unchanged_is_unconfirmed(hass):
    coordinator, fake = await wallbox(hass)
    sleep = sleeper()
    with pytest.raises(HomeAssistantError) as caught:
        await async_wallbox_call(
            coordinator,
            async_set_setting(coordinator, "require_authentication", True, sleep=sleep),
        )
    assert caught.value.translation_key == "write_not_confirmed"
    assert fake.writes() == [("PUT", "conf/auth", "on")]
    assert sleep.await_count == len(READ_BACK_DELAYS)


async def test_access_settings_not_reported_writable_get_no_switch(hass):
    data = fixture()
    data["leaves"]["conf/auth"]["writeable"] = 0
    del data["leaves"]["conf/rfid/secure"]
    coordinator, fake = await wallbox(hass, data)
    view = cached_view(coordinator)
    assert not _spec("require_authentication").creatable(view)
    assert not _spec("rfid_lock").creatable(view)
    assert not _spec("rfid_lock_active").creatable(view)
    with pytest.raises(WallboxRejected):
        await async_set_setting(coordinator, "rfid_lock", True, sleep=sleeper())
    assert fake.writes() == []


async def test_the_rfid_lock_reads_as_a_disabled_diagnostic(hass):
    data = fixture()
    data["leaves"]["conf/rfid/secure"]["value"] = "on"
    coordinator, _ = await wallbox(hass, data)
    spec = _spec("rfid_lock_active")
    assert spec.enabled is False
    assert spec.category.value == "diagnostic"
    assert spec.creatable(cached_view(coordinator))
    assert WallboxFlag(coordinator, spec).is_on is True


async def test_a_value_other_than_on_or_off_is_never_written(hass):
    coordinator, fake = await wallbox(hass)
    with pytest.raises(WriteValidationError):
        await async_set_setting(coordinator, "rfid_lock", "on", sleep=sleeper())
    assert fake.writes() == []


# L-29/R-24: further fields of the objects -----------------------------------


DETAILS = {
    "telemetry": {
        "temp": "31.5",
        "chargePermission": "granted",
        "phases": "3",
        "meterSource": "internal",
    },
    "conf": {"light": "on"},
    "info": {
        "connectedPhases": "3",
        "midAvailable": "on",
        "midExpdate": "2034-01",
        "rfidAvailable": "off",
        "plcAvailable": "off",
        "boxSerial": "private-box-serial",
        "hcbPart": "8738-hcb",
        "hcbSerial": "private-hcb-serial",
        "hcbDate": "2025-07",
        "hmiPart": "8738-hmi",
        "hmiSerial": "private-hmi-serial",
        "hmiDate": "2025-08",
        "extmeterProductName": "Synthetic meter",
        "extmeterVendorName": "Synthetic vendor",
        "extmeterSWVersion": "1.2",
        "midSerial": "private-mid-serial",
        "extmeterSerial": "private-meter-serial",
    },
}
SECRETS = (
    "private-box-serial",
    "private-hcb-serial",
    "private-hmi-serial",
    "private-mid-serial",
    "private-meter-serial",
)


def _with_details():
    data = fixture()
    for section, values in DETAILS.items():
        data[section]["values"].update(values)
    return data


async def test_every_further_field_is_a_disabled_diagnostic(hass):
    coordinator, _ = await wallbox(hass, _with_details())
    view = cached_view(coordinator)
    shown = {}
    for item in DETAIL_FIELDS:
        spec = _spec(item.key)
        assert spec.enabled is False, item.key
        assert spec.category.value == "diagnostic"
        assert spec.creatable(view), item.key
        entity = (
            WallboxFlag(coordinator, spec)
            if item.kind == "flag"
            else WallboxReading(coordinator, spec)
        )
        shown[item.key] = entity.is_on if item.kind == "flag" else entity.native_value
    assert shown["temperature"] == 31.5
    assert shown["connected_phases"] == 3
    assert shown["serial_number"] == "private-box-serial"
    assert shown["hcb_date"] == "2025-07"
    assert shown["light"] is True
    assert shown["rfid_available"] is False
    assert shown["external_meter_software"] == "1.2"


async def test_serial_numbers_never_reach_the_diagnostics(hass):
    coordinator, _ = await wallbox(hass, _with_details())
    text = json.dumps(coordinator.diagnostics(), default=str)
    for secret in SECRETS:
        assert secret not in text
    names = coordinator.data["info"].unknown_names
    # The meter serial numbers are not read: only their names are listed.
    assert "midSerial" in names
    assert "extmeterSerial" in names
    assert "boxSerial" not in names
    assert not {"midSerial", "extmeterSerial"} & {item.wire for item in DETAIL_FIELDS}


async def test_fields_the_wallbox_does_not_send_create_nothing(hass):
    coordinator, _ = await wallbox(hass)
    view = cached_view(coordinator)
    assert not _spec("hcb_serial_number").creatable(view)
    assert not _spec("connected_phases").creatable(view)


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        ("count", "2", 2),
        ("count", 4, None),
        ("count", "1.5", None),
        ("count", -1, None),
        ("number", "x", None),
        ("number", 20, 20.0),
        ("text", "  part  ", "part"),
        ("text", "", None),
        ("text", "x" * 65, None),
        ("text", "line\nbreak", None),
        ("text", 1234, "1234"),
        ("text", True, None),
        ("text", 10**13, None),
        ("flag", "on", "on"),
        ("flag", True, "on"),
        ("flag", "false", "off"),
        ("flag", "maybe", None),
    ],
)
def test_detail_values_read_only_their_kind(kind, raw, expected):
    assert detail_value(kind, raw) == expected


def test_missing_fields_are_unknown():
    assert parse_details("conf", {}) == {"light": None}


# L-30: the brands ------------------------------------------------------------


async def test_the_wallbox_brand_is_a_disabled_diagnostic(hass):
    coordinator, _ = await wallbox(hass)
    spec = _spec("brand")
    assert spec.enabled is False
    assert spec.category.value == "diagnostic"
    assert spec.creatable(cached_view(coordinator))
    assert WallboxReading(coordinator, spec).native_value == "Synthetic brand"


async def test_without_a_brand_no_brand_sensor(hass):
    data = fixture()
    del data["leaves"]["info/brand"]
    coordinator, _ = await wallbox(hass, data)
    assert not _spec("brand").creatable(cached_view(coordinator))


def test_the_gateway_brand_is_disabled_and_polled_only_when_shown():
    spec = _spec("gateway_brand")
    assert spec.enabled is False
    assert spec.category.value == "diagnostic"
    assert spec.shows == ("/gateway/brand",)


# L-31: solar surplus ----------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("Preparing", "available"),
        ("Charging", "available"),
        ("Limited", "available"),
        ("SuspendedEV", "available"),
        ("Init", "not_available"),
        ("Available", "not_available"),
        ("Faulted", "not_available"),
        ("Authenticated", "not_available"),
        ("PhaseSwitch", "not_available"),
        ("SuspendedEVSE", "not_available"),
        ("Locked", None),
        (None, None),
        ("Other", None),
        (3, None),
    ],
)
def test_solar_surplus_follows_the_charging_state(state, expected):
    assert solar_surplus(state) == expected


@pytest.mark.parametrize(
    ("state", "expected"), [("Charging", "available"), ("Locked", None)]
)
async def test_the_solar_surplus_sensor_is_a_disabled_enum(hass, state, expected):
    data = fixture()
    data["telemetry"]["values"]["wbState"] = state
    coordinator, _ = await wallbox(hass, data)
    spec = _spec("solar_surplus")
    assert spec.enabled is False
    sensor = WallboxReading(coordinator, spec)
    assert sensor.options == ["available", "not_available"]
    assert sensor.native_value == expected


# R-22: the cost with its currency ---------------------------------------------


def _cost_sensor(session_currency, configured):
    session = SimpleNamespace(currency=session_currency)
    leaf = SimpleNamespace(value=configured)
    coordinator = SimpleNamespace(
        gateway=SimpleNamespace(gateway_id="wallbox-A"),
        history=SimpleNamespace(session=session),
        leaf=lambda path: leaf if path == "conf/currency" else None,
    )
    return WallboxHistorySensor(coordinator, LAST_SESSION_COST)


@pytest.mark.parametrize(
    ("session", "configured", "unit"),
    [("EUR", "CHF", "EUR"), (None, "CHF", "CHF"), (None, None, None)],
)
def test_the_cost_unit_is_the_session_currency_else_the_configured(
    session, configured, unit
):
    sensor = _cost_sensor(session, configured)
    assert sensor.native_unit_of_measurement == unit
    assert sensor.entity_description.entity_registry_enabled_default is False


@pytest.mark.parametrize(
    ("cost", "currency"),
    [
        ({"total": 3.5, "currency": "EUR"}, "EUR"),
        ({"total": 3.5, "currency": ""}, None),
        ({"total": 3.5, "currency": "X" * 17}, None),
        ({"total": 3.5}, None),
        ("3.5", None),
    ],
)
def test_the_currency_is_a_short_text(cost, currency):
    item = {"cost": cost}
    assert wallbox_history._currency(item) == currency
    assert wallbox_history._cost(item) == (3.5 if isinstance(cost, dict) else None)
