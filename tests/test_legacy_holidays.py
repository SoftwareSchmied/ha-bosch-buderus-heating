"""Synthetic ICOM and WDDW2 contracts, independent of modern holiday lists."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.calendar.const import CalendarEntityFeature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusHolidayActiveBinarySensor,
)
from custom_components.bosch_buderus_heating.calendar import BoschBuderusHolidayCalendar
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.discovery import _optional_children
from custom_components.bosch_buderus_heating.holiday_writes import (
    HolidayChangedError,
    HolidayTimeRangeError,
    HolidayWriteNotConfirmed,
    create_holiday_values,
    holiday_resources_from_snapshots,
)
from custom_components.bosch_buderus_heating.holidays import (
    circuit_holiday_state,
    gateway_today,
    holiday_capacity,
    holiday_circuits,
    icom_write_configuration,
    icom_write_values,
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from custom_components.bosch_buderus_heating.legacy_holiday_writes import (
    IcomHolidayWriteService,
)
from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
    WDDW2_HOLIDAY_PATH,
    icom_slots,
    is_legacy_holiday_path,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    RequestTimeout,
    ResourceNotFound,
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.switch import (
    BoschBuderusSwitch,
    build_switch_descriptions,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests import test_dynamic_controls
from tests.helpers.options_menu import outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    REFUSED_STATUSES,
    TIMEOUT,
    reads_back_after,
    write_error,
)
from tests.test_config_flow import (
    _entry_with_writable_holiday,
    _holiday_form_input,
    _start_holiday_options,
)
from tests.test_dynamic_controls import snapshots

PAYLOADS = json.loads(
    (Path(__file__).parent / "fixtures/contracts/holidays/legacy.json").read_text()
)["resources"]
RESOURCES = {item.path: item for item in map(parse_resource, PAYLOADS)}
SLOT = "/system/holidayModes/hm2"
FREE = "/system/holidayModes/hm4"
START = f"{SLOT}/startStop"


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


def wire(environment):
    coordinator, client, _ = environment
    coordinator._icom_holiday_write_service = IcomHolidayWriteService(
        client, sleep=AsyncMock()
    )
    state = dict(RESOURCES)
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())

    async def get(gateway, path):
        return state[path]

    async def put(gateway, path, value):
        if path.endswith("/delete"):
            target = path.rsplit("/", 1)[0] + "/startStop"
            state[target] = replace(state[target], value="2017-01-01/2017-01-01")
        else:
            state[path] = replace(state[path], value=value)

    async def assigned(gateway, slot, values):
        path = f"/system/holidayModes/hm{slot}/assignedTo"
        state[path] = replace(state[path], values=values)

    client.get_resource.side_effect = get
    client.put_resource_value.side_effect = put
    client.put_icom_holiday_assignments.side_effect = assigned
    return state


@pytest.mark.parametrize(
    "timezone", [UTC, ZoneInfo("Europe/Berlin"), ZoneInfo("America/New_York")]
)
def test_inclusive_dates_normalize_once_and_keep_circuit_assignments(timezone):
    state = parse_holiday_state(RESOURCES, fallback_timezone=timezone)
    assert len(state.periods) == 1
    period = state.periods[0]
    assert period.start == datetime(2030, 10, 26, tzinfo=timezone)
    assert period.end == datetime(2030, 10, 29, tzinfo=timezone)
    assert period.all_day and period.source_path == SLOT
    assert period.write_values.assigned_to == ("hc2", "dhw1")
    assert period.write_values.fix_temperature == 17
    assert icom_slots(RESOURCES) == (SLOT, FREE)


@pytest.mark.parametrize("marker", sorted(ICOM_EMPTY_PERIODS))
def test_only_documented_empty_slots_can_be_created(marker):
    resources = {**RESOURCES, START: replace(RESOURCES[START], value=marker)}
    assert not parse_holiday_state(resources).periods
    assert parse_holiday_write_configuration(resources).source_path == SLOT


def _ended(resources, value="2030-10-26/2030-10-28", other="2031-01-01/2031-01-03"):
    """hm2 holds ``value``, hm4 a holiday still to come."""
    return {
        **resources,
        START: replace(resources[START], value=value),
        f"{FREE}/startStop": replace(resources[f"{FREE}/startStop"], value=other),
    }


@pytest.mark.parametrize(
    "today,slot",
    [
        (date(2030, 10, 29), SLOT),  # ended yesterday: free again
        (date(2030, 10, 28), None),  # its last day: still taken
        (date(2030, 10, 25), None),  # still to come
        (None, None),  # without a date only an unused slot is free
    ],
)
def test_a_slot_whose_holiday_ended_is_free_again(today, slot):
    resources = _ended(RESOURCES)
    configuration = parse_holiday_write_configuration(resources, today=today)
    assert (configuration.source_path if configuration else None) == slot
    capacity = holiday_capacity(resources, today=today)
    assert (capacity.limit, capacity.full) == (2, slot is None)
    # The ended holiday stays shown until a new one takes its slot.
    assert len(parse_holiday_state(resources).periods) == 2


def test_the_first_free_slot_in_number_order_is_taken():
    # hm2 ended, hm4 unused: the smaller number wins.
    resources = _ended(RESOURCES, other="2017-01-01/2017-01-01")
    configuration = parse_holiday_write_configuration(
        resources, today=date(2030, 11, 5)
    )
    assert configuration.source_path == SLOT
    assert holiday_capacity(resources, today=date(2030, 11, 5)).used == 0


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        0,
        "",
        "not a date",
        "2030-10-30/2030-10-26",
        "2030-02-30/2030-03-01",
        "2030-1-1/2030-01-02",
        "1999-01-01/2030-01-01",
        "2101-01-01/2101-01-02",
    ],
)
def test_missing_or_invalid_dates_never_become_a_free_slot(bad):
    resources = {START: replace(RESOURCES[START], value=bad)}
    assert not parse_holiday_state(resources).periods
    assert parse_holiday_write_configuration(resources) is None
    # P08.1: not even long after any date it might stand for.
    assert parse_holiday_write_configuration(resources, today=date(2099, 1, 1)) is None
    assert holiday_capacity(resources, today=date(2099, 1, 1)).used == 1
    assert parse_holiday_state(resources).invalid_period_count == 1


@pytest.mark.parametrize(
    "field,change",
    [
        ("startStop", {"writable": False}),
        ("assignedTo", {"writable": False}),
        ("assignedTo", {"allowed_values": ()}),
        ("hcMode", {"resource_type": "arrayData"}),
        ("hcMode", {"allowed_values": ("OFF",)}),
        ("dhwMode", {"writable": False}),
        ("fixTemperature", {"unit": "F"}),
        ("fixTemperature", {"minimum": None}),
        ("fixTemperature", {"minimum": 26}),
        ("fixTemperature", {"maximum": float("inf")}),
        ("fixTemperature", {"step_size_valid": False}),
        ("fixTemperature", {"step_size": 0}),
    ],
)
def test_invalid_slot_metadata_does_not_borrow_from_other_slots(field, change):
    path = f"{SLOT}/{field}"
    resources = {
        **RESOURCES,
        path: replace(
            RESOURCES[path], metadata=replace(RESOURCES[path].metadata, **change)
        ),
    }
    assert icom_write_configuration(resources, SLOT) is None
    assert icom_write_configuration(resources, FREE) is not None


@pytest.mark.parametrize("on", [True, False])
def test_wddw2_is_one_mode_without_calendar_dates(on):
    mode = replace(RESOURCES[WDDW2_HOLIDAY_PATH], value="on" if on else "off")
    state = parse_holiday_state({mode.path: mode})
    assert state.active is on and not state.periods
    assert parse_holiday_write_configuration({mode.path: mode}) is None


@pytest.mark.parametrize("value", [None, "unknown", True, 1, [], "ON"])
def test_unknown_wddw2_values_are_not_off_or_writable(value):
    mode = replace(RESOURCES[WDDW2_HOLIDAY_PATH], value=value)
    assert parse_holiday_state({mode.path: mode}).active is None
    assert not assess_control(mode).eligible


def test_discovery_only_expands_reported_slots():
    assert _optional_children("/system/holidayModes") == ()
    assert f"{SLOT}/assignedTo" in _optional_children(SLOT)
    assert f"{SLOT}/startStop" in _optional_children(SLOT)
    assert not _optional_children("/system/holidayModes/hm-private")
    assert not is_legacy_holiday_path("/system/holidayModes/hm-private/startStop")
    assert "/system/holidayModes" in _optional_children("/system")


@pytest.mark.parametrize("operation", ["create", "update", "delete"])
async def test_icom_wire_transaction_uses_only_selected_slot(environment, operation):
    state = wire(environment)
    coordinator, client, _ = environment
    source = FREE if operation == "create" else SLOT
    baseline = icom_write_values(state, source)
    values = replace(
        baseline,
        start_date="2030-11-01",
        end_date="2030-11-03",
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="LOW",
        fix_temperature=18,
        assigned_to=("hc2",),
    )
    if operation == "create":
        await coordinator.async_create_holiday(values)
    elif operation == "update":
        await coordinator.async_update_holiday(2, values, expected=baseline)
    else:
        await coordinator.async_delete_holiday(2, expected=baseline)
    assert all(
        call.args[1].startswith(source + "/")
        for call in client.put_resource_value.await_args_list
    )
    if operation == "delete":
        client.put_resource_value.assert_awaited_once_with(
            "synthetic-gateway", f"{SLOT}/delete", "TRUE"
        )
        assert len(parse_holiday_state(coordinator.resources).periods) == 0
    else:
        assert (
            client.put_resource_value.await_args_list[-1].args[1]
            == f"{source}/startStop"
        )
        client.put_icom_holiday_assignments.assert_awaited_once_with(
            "synthetic-gateway", int(source[-1]), ("hc2",)
        )
        assert icom_write_values(coordinator.resources, source) == values
    assert coordinator.data[f"{source}/startStop"].freshness is Freshness.FRESH
    client.create_holiday_period.assert_not_awaited()
    client.update_holiday_period.assert_not_awaited()
    client.delete_holiday_period.assert_not_awaited()


@pytest.mark.parametrize(
    "failure", [RequestTimeout("timeout"), RateLimited(60), AuthenticationError("auth")]
)
async def test_failure_mid_transaction_stops_without_retry_or_rollback(
    environment, failure
):
    # C38: a lost response is resolved by reading back; the unchanged value
    # then ends the transaction as unconfirmed, without another PUT.
    expected_error = (
        WriteNotConfirmed if isinstance(failure, RequestTimeout) else type(failure)
    )
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    original = client.put_resource_value.side_effect

    async def put(gateway, path, value):
        if path.endswith("/hcMode"):
            raise failure
        await original(gateway, path, value)

    client.put_resource_value.side_effect = put
    # Starting the real reauthentication flow in the background would race the
    # test teardown; the synthetic entry intentionally has no sign-in data.
    with (
        patch.object(coordinator._config_entry, "async_start_reauth") as reauth,
        pytest.raises(expected_error),
    ):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW", heating_mode="ECO"), expected=baseline
        )
    assert reauth.call_count == int(isinstance(failure, AuthenticationError))
    assert client.put_resource_value.await_count == 2
    assert state[f"{SLOT}/dhwMode"].value == "LOW"
    assert state[START].value == RESOURCES[START].value
    # The complete read-backs are authoritative and stay visible. A step
    # stopped before it was sent (a rate limit, an expired sign-in) changed
    # nothing either: the slot shows the read-back of the step before it.
    assert coordinator.data[START].available
    assert coordinator.data[START].freshness is Freshness.FRESH
    assert coordinator.data[f"{SLOT}/hcMode"].resource.value != "ECO"
    assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "LOW"


@pytest.mark.parametrize("when", ["before", "readback", "next_step"])
async def test_app_changes_abort_with_authoritative_readback(environment, when):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    calls = 0

    async def get(gateway, path):
        nonlocal calls
        if path == START:
            calls += 1
            if calls == {"before": 1, "readback": 2, "next_step": 3}[when]:
                state[START] = replace(state[START], value="2031-01-01/2031-01-03")
        return state[path]

    client.get_resource.side_effect = get
    with pytest.raises((HolidayChangedError, WriteNotConfirmed)):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW", heating_mode="ECO"), expected=baseline
        )
    # A conflict stops at once: no retry of the step, no further PUT.
    assert (
        client.put_resource_value.await_count
        == {
            "before": 0,
            "readback": 1,
            "next_step": 2,
        }[when]
    )
    assert coordinator.data[START].resource.value == "2031-01-01/2031-01-03"


async def test_stolen_free_slot_and_wrong_id_never_write(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        assigned_to=("hc2",),
    )
    state[f"{FREE}/startStop"] = replace(
        state[f"{FREE}/startStop"], value="2032-01-01/2032-01-03"
    )
    with pytest.raises(HolidayChangedError):
        await coordinator.async_create_holiday(values)
    with pytest.raises(WriteValidationError):
        await coordinator.async_update_holiday(2, values)
    client.put_resource_value.assert_not_awaited()


def _reuse(environment, freezer, moment):
    """hm2 ended on 2030-10-28, hm4 holds a holiday still to come."""
    freezer.move_to(moment)
    state = wire(environment)
    state.update(_ended(state))
    coordinator, _client, _ = environment
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    values = replace(
        icom_write_values(state, SLOT), start_date="2030-11-01", end_date="2030-11-03"
    )
    return state, values


async def test_a_new_holiday_reuses_the_slot_of_an_ended_one(environment, freezer):
    # P08.1: 2030-10-29 in the holiday time zone (Home Assistant's here).
    state, values = _reuse(environment, freezer, "2030-10-29 20:00:00+00:00")
    coordinator, client, _ = environment
    assert coordinator.holiday_today() == date(2030, 10, 29)
    await coordinator.async_create_holiday(values)
    # Only the changed field, the dates, and read back like any change.
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", START, "2030-11-01/2030-11-03"
    )
    client.put_icom_holiday_assignments.assert_not_awaited()
    assert coordinator.data[START].resource.value == "2030-11-01/2030-11-03"
    assert coordinator.data[START].freshness is Freshness.FRESH
    assert state[f"{FREE}/startStop"].value == "2031-01-01/2031-01-03"


@pytest.mark.parametrize("failure", [TIMEOUT, 412, 403, 500])
async def test_reusing_an_ended_slot_follows_the_write_contract(
    environment, freezer, failure
):
    """P08.1 through the real write: a lost answer (timeout, 5xx) is settled
    by reading back, a refusal (4xx) stops at once; never a second PUT."""
    state, values = _reuse(environment, freezer, "2030-10-29 20:00:00+00:00")
    coordinator, client, _ = environment
    original = client.put_resource_value.side_effect
    applied = failure == TIMEOUT or failure >= 500

    async def answer(gateway, path, value):
        if applied:
            await original(gateway, path, value)
        raise write_error(failure, path)

    client.put_resource_value.side_effect = answer
    if applied:
        await coordinator.async_create_holiday(values)
        assert coordinator.data[START].resource.value == "2030-11-01/2030-11-03"
    else:
        with (
            patch.object(coordinator._config_entry, "async_start_reauth"),
            pytest.raises(PointTError),
        ):
            await coordinator.async_create_holiday(values)
        assert state[START].value == "2030-10-26/2030-10-28"
    client.put_resource_value.assert_awaited_once()


async def test_an_ended_slot_taken_in_the_app_meanwhile_is_not_written(
    environment, freezer
):
    state, values = _reuse(environment, freezer, "2030-10-29 20:00:00+00:00")
    coordinator, client, _ = environment
    # The app sets a new holiday into the slot after the dialog was shown.
    state[START] = replace(state[START], value="2030-12-20/2030-12-27")
    with pytest.raises(HolidayChangedError):
        await coordinator.async_create_holiday(values)
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


async def test_a_holiday_on_its_last_day_keeps_its_slot(environment, freezer):
    _state, values = _reuse(environment, freezer, "2030-10-28 20:00:00+00:00")
    coordinator, client, _ = environment
    assert coordinator.holiday_today() == date(2030, 10, 28)
    with pytest.raises(HolidayChangedError):
        await coordinator.async_create_holiday(values)
    client.put_resource_value.assert_not_awaited()


def _clock(value):
    return parse_resource(
        {"id": "/gateway/DateTime", "type": "stringValue", "value": value}
    )


@pytest.mark.parametrize(
    "clock,today,ahead",
    [
        (None, date(2030, 10, 28), 0),
        # One hour ahead: past midnight on the gateway.
        ("2030-10-29T00:30:00", date(2030, 10, 29), 3600),
        # One hour ahead, reported with a zone of its own.
        ("zoned", date(2030, 10, 29), 3600),
        # One hour behind.
        ("2030-10-28T22:30:00", date(2030, 10, 28), -3600),
        # More than a year off or not a time: the date of Home Assistant.
        ("2032-10-29T00:30:00", date(2030, 10, 28), 0),
        ("not a time", date(2030, 10, 28), 0),
    ],
)
async def test_the_gateway_date_follows_the_gateway_clock(
    environment, freezer, clock, today, ahead
):
    zone = dt_util.get_default_time_zone()
    freezer.move_to(datetime(2030, 10, 28, 23, 30, tzinfo=zone))
    state = wire(environment)
    state.update(_ended(state))
    coordinator, _client, _ = environment
    readings = list(state.values())
    if clock == "zoned":
        clock = (dt_util.utcnow() + timedelta(hours=1)).isoformat()
    if clock is not None:
        readings.append(_clock(clock))
    coordinator.data = snapshots(*readings)
    assert coordinator.holiday_today() == today
    # X95: the time on the gateway, for the holidays of CAN bus circuits.
    assert coordinator.holiday_now() - dt_util.utcnow() == timedelta(seconds=ahead)
    configuration = parse_holiday_write_configuration(
        holiday_resources_from_snapshots(coordinator.data),
        today=coordinator.holiday_today(),
    )
    assert (configuration is not None) is (today == date(2030, 10, 29))


def test_the_gateway_date_is_taken_in_the_holiday_time_zone():
    now = datetime(2030, 10, 28, 23, 30, tzinfo=UTC)
    assert gateway_today(now, None, UTC) == date(2030, 10, 28)
    assert gateway_today(now, 1800, UTC) == date(2030, 10, 29)
    assert gateway_today(now, -86400, UTC) == date(2030, 10, 27)
    assert gateway_today(now, None, ZoneInfo("Europe/Berlin")) == date(2030, 10, 29)


async def test_the_dialog_creates_into_the_ended_slot(
    hass, enable_custom_integrations, freezer
):
    freezer.move_to("2030-10-29 20:00:00+00:00")
    entry, coordinator = flow_entry(hass, _ended(RESOURCES))
    result = await _start_holiday_options(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "create"}
    )
    assert result["step_id"] == "new_legacy_holiday"
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-04")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert values.source_path == SLOT and values.end_date == "2030-11-04"


def _offering(resources, *, auto_sat=True, off=True, slot=FREE):
    """The slot offers AUTO_SAT and OFF (or not) and keeps other modes."""
    result = dict(resources)
    hc, dhw = f"{slot}/hcMode", f"{slot}/dhwMode"
    result[hc] = replace(
        resources[hc],
        value="FIX_TEMPERATURE",
        metadata=replace(
            resources[hc].metadata,
            allowed_values=("OFF", "FIX_TEMPERATURE", "ECO")
            + (("AUTO_SAT",) if auto_sat else ()),
        ),
    )
    result[dhw] = replace(
        resources[dhw],
        value="LOW",
        metadata=replace(
            resources[dhw].metadata,
            allowed_values=(("OFF",) if off else ()) + ("LOW", "HIGH"),
        ),
    )
    return result


@pytest.mark.parametrize(
    "auto_sat,off,heating,hot_water",
    [
        (True, True, "AUTO_SAT", "OFF"),
        (False, True, "FIX_TEMPERATURE", "OFF"),
        (True, False, "AUTO_SAT", "LOW"),
        (False, False, "FIX_TEMPERATURE", "LOW"),
    ],
)
def test_a_new_icom_holiday_starts_as_saturday_with_hot_water_off(
    auto_sat, off, heating, hot_water
):
    # P08.2: only offered modes; otherwise the slot's own mode stays.
    resources = _offering(RESOURCES, auto_sat=auto_sat, off=off)
    configuration = parse_holiday_write_configuration(resources)
    assert (configuration.heating_mode, configuration.dhw_mode) == (heating, hot_water)
    assert configuration.assigned_to == ("hc2", "dhw1")
    # Editing a slot keeps its own modes.
    slot = parse_holiday_write_configuration(resources, source_path=FREE)
    assert (slot.heating_mode, slot.dhw_mode) == ("FIX_TEMPERATURE", "LOW")


async def test_the_calendar_creates_an_icom_holiday_with_the_new_modes(environment):
    state = wire(environment)
    state.update(_offering(state))
    coordinator, client, _ = environment
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    calendar = BoschBuderusHolidayCalendar(coordinator)
    await calendar.async_create_event(
        dtstart=date(2030, 11, 1), dtend=date(2030, 11, 4), summary="Away"
    )
    sent = {
        call.args[1]: call.args[2] for call in client.put_resource_value.await_args_list
    }
    assert sent == {
        f"{FREE}/hcMode": "AUTO_SAT",
        f"{FREE}/dhwMode": "OFF",
        f"{FREE}/startStop": "2030-11-01/2030-11-03",
    }
    assert client.put_resource_value.await_args_list[-1].args[1] == f"{FREE}/startStop"
    client.put_icom_holiday_assignments.assert_awaited_once_with(
        "synthetic-gateway", 4, ("hc2", "dhw1")
    )
    assert icom_write_values(state, FREE).heating_mode == "AUTO_SAT"


async def test_the_dialog_preselects_the_new_modes_and_keeps_them_changeable(
    hass, enable_custom_integrations
):
    entry, coordinator = flow_entry(hass, _offering(RESOURCES))
    result = await _start_holiday_options(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "create"}
    )
    fields = {marker.schema: marker for marker in result["data_schema"].schema}
    assert fields["holiday_heating_mode"].default() == "auto_sat"
    assert fields["holiday_dhw_mode"].default() == "off"
    heating = result["data_schema"].schema[fields["holiday_heating_mode"]]
    assert {"auto_sat", "fix_temperature", "eco", "off"} <= set(
        heating.config["options"]
    )
    draft = _holiday_form_input(result)
    draft.update(
        holiday_start="2030-11-01", holiday_end="2030-11-04", holiday_dhw_mode="low"
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert (values.heating_mode, values.dhw_mode) == ("AUTO_SAT", "LOW")


def _activated(circuit_path, value):
    return replace(
        RESOURCES[WDDW2_HOLIDAY_PATH],
        path=f"{circuit_path}/holidayMode/activated",
        value=value,
    )


@pytest.mark.parametrize(
    "value,expected", [("hm2", True), ("", False), ("off", False), ("xyz", None)]
)
def test_the_icom_circuit_reports_its_own_holiday(value, expected):
    # P08.6: hc2 is offered by the slots; its own state decides.
    resources = {**RESOURCES, "x": _activated("/heatingCircuits/hc2", value)}
    resources = {item.path: item for item in resources.values()}
    assert holiday_circuits(resources) == ("hc2", "dhw1")
    state = circuit_holiday_state(
        resources, "hc2", now=datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert state.active is expected
    assert (state.period is not None) is (value == "hm2")
    if value == "hm2":
        assert state.period.source_path == SLOT


def test_without_its_own_state_the_icom_circuit_follows_the_slot_dates():
    inside = datetime(2030, 10, 27, 12, tzinfo=UTC)
    outside = datetime(2030, 11, 5, tzinfo=UTC)
    for circuit in ("hc2", "dhw1"):
        assert circuit_holiday_state(RESOURCES, circuit, now=inside).active is True
        assert circuit_holiday_state(RESOURCES, circuit, now=outside).active is False


def test_the_hmi800_hp_light_has_heating_circuit_sensors_by_the_dates_only():
    """U-19 q3: no hot water sensor; a running holiday applies to the heating
    circuits, also without readable circuits; the circuit's own state is not
    used there."""
    resources = {
        **RESOURCES,
        "/system/info": parse_resource(
            {"id": "/system/info", "type": "systeminfo", "values": [{"Id": 240}]}
        ),
        f"{SLOT}/assignedTo": replace(RESOURCES[f"{SLOT}/assignedTo"], values=()),
    }
    resources["/heatingCircuits/hc2/holidayMode/activated"] = _activated(
        "/heatingCircuits/hc2", "off"
    )
    assert holiday_circuits(resources) == ("hc2",)
    inside = datetime(2030, 10, 27, 12, tzinfo=UTC)
    assert circuit_holiday_state(resources, "hc2", now=inside).active is True
    assert (
        circuit_holiday_state(
            resources, "hc2", now=datetime(2030, 11, 5, tzinfo=UTC)
        ).active
        is False
    )


async def test_wddw2_switch_confirms_value_and_has_no_calendar(environment):
    wire(environment)
    coordinator, client, _ = environment
    resource = RESOURCES[WDDW2_HOLIDAY_PATH]
    coordinator.resources = {resource.path: resource}
    coordinator.data = snapshots(resource)
    entity = BoschBuderusSwitch(
        coordinator, build_switch_descriptions(coordinator.resources)[0]
    )
    await entity.async_turn_on()
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", resource.path, "on"
    )
    assert entity.is_on
    assert BoschBuderusHolidayActiveBinarySensor(coordinator).is_on
    assert not BoschBuderusHolidayCalendar(coordinator).available


@pytest.mark.parametrize("same_day", [True, False])
def test_icom_date_conversion_uses_exclusive_end_without_time_grid(same_day):
    config = icom_write_configuration(RESOURCES, FREE)
    end = date(2030, 10, 26 if same_day else 29)
    if same_day:
        with pytest.raises(HolidayTimeRangeError):
            create_holiday_values(
                date(2030, 10, 26), end, "", config, ZoneInfo("Europe/Berlin")
            )
    else:
        values = create_holiday_values(
            date(2030, 10, 26), end, "", config, ZoneInfo("Europe/Berlin")
        )
        assert values.end_date == "2030-10-28" and values.name is None
        assert values.source_path == FREE


def flow_entry(hass, resources):
    entry, coordinator = _entry_with_writable_holiday(hass)
    coordinator.resources = resources
    coordinator.data = snapshots(*resources.values())
    coordinator.async_create_holiday = AsyncMock()
    return entry, coordinator


@pytest.mark.parametrize("creating", [False, True])
async def test_legacy_native_dialog_has_dates_no_clock_or_name_and_saves(
    hass, enable_custom_integrations, creating
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _start_holiday_options(hass, entry)
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    selected = (
        "create"
        if creating
        else next(
            option["value"]
            for option in options
            if option["value"] not in ("create", "back")
            and not option["value"].startswith("mode:")
        )
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": selected}
    )
    assert result["step_id"] == ("new_legacy_holiday" if creating else "legacy_holiday")
    fields = {
        marker.schema: selector
        for marker, selector in result["data_schema"].schema.items()
    }
    assert "holiday_name" not in fields
    assert (
        "bosch-buderus-holiday-assignment"
        in fields["holiday_assigned_to"].serialize()["selector"]
    )
    # X57.1: whole days, the last day with the length of the holiday.
    assert fields["holiday_start"].selector_type == "bosch-buderus-holiday-date-range"
    assert fields["holiday_end"].serialize()["selector"][
        "bosch-buderus-holiday-date-range"
    ]["last"]
    assert ("holiday_delete" in fields) is (not creating)
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-03", holiday_end="2030-11-01")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert result["errors"] == {"holiday_end": "holiday_end_before_start"}
    assert _holiday_form_input(result)["holiday_start"] == "2030-11-03"
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-04")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    # Back in the main menu with the note of the saved holiday.
    assert await outcome(hass, result) == (
        "holiday_created" if creating else "holiday_updated"
    )
    call = (
        coordinator.async_create_holiday
        if creating
        else coordinator.async_update_holiday
    ).await_args
    values = call.args[0 if creating else 1]
    # The end is the last day of the holiday, as entered.
    assert (
        values.source_path == (FREE if creating else SLOT)
        and values.end_date == "2030-11-04"
    )


async def test_wddw2_options_dialog_has_only_mode(hass, enable_custom_integrations):
    entry, coordinator = flow_entry(
        hass, {WDDW2_HOLIDAY_PATH: RESOURCES[WDDW2_HOLIDAY_PATH]}
    )
    coordinator.async_write_control = AsyncMock()
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "holiday_mode"
    assert [m.schema for m in result["data_schema"].schema] == [
        "holiday_mode",
        "back",
    ]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_mode": "on"}
    )
    assert await outcome(hass, result) == "holiday_updated"
    assert coordinator.async_write_control.await_args.args[:2] == (
        WDDW2_HOLIDAY_PATH,
        "on",
    )


async def test_wddw2_dialog_behind_a_long_poll_sends_nothing_and_says_so(
    hass, environment
):
    """D: a held gateway is reported as such; the mode was not sent."""
    from custom_components.bosch_buderus_heating import (
        coordinator as coordinator_module,
    )
    from custom_components.bosch_buderus_heating.runtime import (
        BoschBuderusRuntimeData,
    )
    from tests.test_config_flow import _reconfigure_entry

    coordinator, client, _ = environment
    shown = replace(RESOURCES[WDDW2_HOLIDAY_PATH], value="off")
    coordinator.resources = {shown.path: shown}
    coordinator.data = snapshots(shown)
    entry = _reconfigure_entry(hass)
    entry.runtime_data = BoschBuderusRuntimeData(
        client=AsyncMock(),
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    result = await _start_holiday_options(hass, entry)
    with patch.object(
        coordinator_module, "WRITE_LOCK_TIMEOUT", coordinator_module.timedelta(0)
    ):
        async with coordinator._update_lock:
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {"holiday_mode": "on"}
            )
    assert result["errors"] == {"base": "write_busy"}
    client.put_resource_value.assert_not_awaited()


@pytest.mark.parametrize(
    "app,submitted,expected",
    [
        (None, "on", "holiday_updated"),
        ("on", "off", "holiday_unchanged"),
        ("on", "on", "holiday_changed"),
    ],
)
async def test_wddw2_dialog_writes_only_against_the_mode_shown(
    hass, environment, app, submitted, expected
):
    """FLOW-4: a change in the app meanwhile is never overwritten."""
    from custom_components.bosch_buderus_heating.runtime import (
        BoschBuderusRuntimeData,
    )
    from tests.test_config_flow import _reconfigure_entry

    coordinator, client, _ = environment
    shown = replace(RESOURCES[WDDW2_HOLIDAY_PATH], value="off")
    gateway = {shown.path: shown}
    coordinator.resources = dict(gateway)
    coordinator.data = snapshots(shown)

    async def get(gateway_id, path):
        return gateway[path]

    async def put(gateway_id, path, value):
        gateway[path] = replace(gateway[path], value=value)

    client.get_resource.side_effect = get
    client.put_resource_value.side_effect = put
    entry = _reconfigure_entry(hass)
    entry.runtime_data = BoschBuderusRuntimeData(
        client=AsyncMock(),
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "holiday_mode"
    if app is not None:
        gateway[shown.path] = replace(shown, value=app)  # switched in the app
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_mode": submitted}
    )
    if expected == "holiday_changed":
        assert result["errors"] == {"base": "holiday_changed"}
        # The form now shows the current mode; nothing was written.
        default = next(iter(result["data_schema"].schema)).default()
        assert default == "on"
        client.put_resource_value.assert_not_awaited()
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"holiday_mode": "on"}
        )
        assert await outcome(hass, result) == "holiday_unchanged"
    else:
        assert await outcome(hass, result) == expected
    if expected == "holiday_updated":
        client.put_resource_value.assert_awaited_once_with(
            coordinator.gateway.gateway_id, shown.path, "on"
        )
    else:
        client.put_resource_value.assert_not_awaited()
        assert gateway[shown.path].value == app


@pytest.mark.parametrize(
    "changes",
    [
        {"heating_mode": "unknown"},
        {"dhw_mode": "not offered"},
        {"assigned_to": ("hc1",)},
        {"assigned_to": ()},
        {"fix_temperature": 26},
        {"fix_temperature": float("nan")},
        {"fix_temperature": 18.25},
        {"fix_temperature": 18, "heating_mode": "ECO"},
        {"start_date": "2030-13-01"},
        {"end_date": "2020-01-01"},
        {"start_date": "2030-01-01T00:00:00"},
        {"name": "unsupported"},
        {"ventilation_mode": "OFF"},
        {"thermal_disinfection": "ON"},
        {"start_date": "2017-01-01", "end_date": "2017-01-01"},
    ],
)
async def test_invalid_changes_are_rejected_before_first_put(environment, changes):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    with pytest.raises(WriteValidationError):
        await coordinator.async_update_holiday(
            2, replace(baseline, **changes), expected=baseline
        )
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


@pytest.mark.parametrize("operation", ["update", "delete"])
async def test_unconfirmed_legacy_put_is_not_repeated(environment, operation):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    client.put_resource_value.side_effect = None
    with pytest.raises(WriteNotConfirmed):
        if operation == "delete":
            await coordinator.async_delete_holiday(2, expected=baseline)
        else:
            await coordinator.async_update_holiday(
                2, replace(baseline, dhw_mode="LOW"), expected=baseline
            )
    assert client.put_resource_value.await_count == 1
    assert coordinator.data[START].resource == state[START]
    assert coordinator.data[START].available


@pytest.mark.parametrize(
    "removed", ["delete", "assignedTo", "startStop", "hcMode", "fixTemperature"]
)
async def test_incomplete_or_read_only_slots_do_not_allow_delete(environment, removed):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    coordinator.data.pop(f"{SLOT}/{removed}")
    with pytest.raises(WriteValidationError):
        await coordinator.async_delete_holiday(2, expected=baseline)
    client.put_resource_value.assert_not_awaited()


@pytest.mark.parametrize(
    "change",
    [
        {"writable": False},
        {"resource_type": "arrayData"},
        {"unit": "C"},
        {"allowed_values": ("FALSE",)},
    ],
)
async def test_delete_rechecks_its_own_current_contract(environment, change):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    path = f"{SLOT}/delete"
    # The dialog saw a valid contract; the fresh read must catch this change.
    state[path] = replace(state[path], metadata=replace(state[path].metadata, **change))
    with pytest.raises(WriteValidationError):
        await coordinator.async_delete_holiday(2, expected=baseline)
    client.put_resource_value.assert_not_awaited()
    assert not icom_write_configuration(coordinator.resources, SLOT).can_delete


async def test_delete_rejects_compound_response(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    path = f"{SLOT}/delete"
    state[path] = replace(state[path], has_values=True, values=("TRUE",))
    with pytest.raises(WriteValidationError):
        await coordinator.async_delete_holiday(2, expected=baseline)
    client.put_resource_value.assert_not_awaited()


async def test_delete_without_optional_enum_metadata_uses_documented_command(
    environment,
):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    path = f"{SLOT}/delete"
    state[path] = replace(
        state[path], metadata=replace(state[path].metadata, allowed_values=())
    )
    await coordinator.async_delete_holiday(2, expected=baseline)
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", path, "TRUE"
    )


def test_unknown_slot_ids_are_redacted_and_shared_circuit_state_does_not_duplicate():
    from custom_components.bosch_buderus_heating.pointt.redaction import (
        diagnostic_resource_path,
        resource_path_template,
    )

    assert resource_path_template(START) == "/system/holidayModes/{hm}/startStop"
    assert diagnostic_resource_path(START) == START
    assert (
        diagnostic_resource_path("/system/holidayModes/private-id/startStop")
        == "/system/holidayModes/{hm}/startStop"
    )
    resources = dict(RESOURCES)
    for path in (
        "/heatingCircuits/hc2/holidayMode/activated",
        "/dhwCircuits/dhw1/holidayMode/activated",
    ):
        resources[path] = replace(RESOURCES[WDDW2_HOLIDAY_PATH], path=path, value="hm2")
    state = parse_holiday_state(resources)
    assert state.active and len(state.periods) == 1


async def test_full_slots_offer_new_holiday_and_explain_the_limit(
    hass, enable_custom_integrations
):
    # P08.1: hm4 is listed but not readable (taken); hm2 holds a holiday.
    resources = {
        path: item
        for path, item in RESOURCES.items()
        if not path.startswith(FREE) and path != WDDW2_HOLIDAY_PATH
    }
    entry, coordinator = flow_entry(hass, resources)
    result = await _start_holiday_options(hass, entry)
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    assert options[0]["value"] == "back"
    assert options[-1]["value"] == "create" and len(options) == 3
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "create"}
    )
    assert result["step_id"] == "holidays"
    assert result["errors"] == {"base": "holiday_limit_reached"}
    assert result["description_placeholders"]["holiday_limit"] == "2"
    coordinator.async_create_holiday.assert_not_awaited()
    # The holiday itself stays editable.
    editable = options[1]["value"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": editable}
    )
    assert result["step_id"] == "legacy_holiday"


async def test_legacy_calendar_uid_capacity_and_exclusive_dates(environment):
    wire(environment)
    coordinator, _client, _ = environment
    calendar = BoschBuderusHolidayCalendar(coordinator)
    event = calendar.event
    assert (
        event.uid.startswith("icom-hm2-")
        and event.start == date(2030, 10, 26)
        and event.end == date(2030, 10, 29)
    )
    assert calendar.supported_features == (
        CalendarEntityFeature.CREATE_EVENT
        | CalendarEntityFeature.UPDATE_EVENT
        | CalendarEntityFeature.DELETE_EVENT
    )
    await calendar.async_update_event(
        event.uid,
        {
            "dtstart": date(2030, 11, 1),
            "dtend": date(2030, 11, 4),
            "summary": calendar._summary_for_period(calendar._state.periods[0]),
        },
    )
    assert coordinator.data[START].resource.value == "2030-11-01/2030-11-03"
    moved = calendar.event.uid
    assert moved.startswith("icom-hm2-") and moved != event.uid
    await calendar.async_delete_event(moved)
    assert calendar.event is None


async def test_reused_slot_ignores_the_outdated_calendar_uid(environment):
    # X69: an open calendar still shows the old holiday of hm2; meanwhile
    # the app (or a second tab) put a new holiday into the same slot.
    state = wire(environment)
    coordinator, client, _ = environment
    calendar = BoschBuderusHolidayCalendar(coordinator)
    outdated = calendar.event.uid
    state[START] = replace(state[START], value="2030-12-20/2030-12-27")
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    assert calendar.event.uid != outdated
    event = {
        "dtstart": date(2030, 11, 1),
        "dtend": date(2030, 11, 4),
        "summary": calendar._summary_for_period(calendar._state.periods[0]),
    }
    with pytest.raises(HomeAssistantError) as update:
        await calendar.async_update_event(outdated, event)
    assert update.value.translation_key == "holiday_change_unsafe"
    with pytest.raises(HomeAssistantError) as delete:
        await calendar.async_delete_event(outdated)
    assert delete.value.translation_key == "holiday_not_deletable"
    client.put_resource_value.assert_not_awaited()
    assert state[START].value == "2030-12-20/2030-12-27"


async def test_the_calendar_names_refusals_before_anything_is_sent(environment):
    """X95: whole days only, and no name stored: own messages, nothing sent."""
    wire(environment)
    coordinator, client, _ = environment
    calendar = BoschBuderusHolidayCalendar(coordinator)
    zone = dt_util.get_default_time_zone()
    with pytest.raises(HomeAssistantError) as timed:
        await calendar.async_create_event(
            dtstart=datetime(2030, 11, 1, 10, 0, tzinfo=zone),
            dtend=datetime(2030, 11, 1, 12, 0, tzinfo=zone),
            summary="Holiday",
        )
    assert timed.value.translation_key == "holiday_all_day_only"
    event = calendar.event
    with pytest.raises(HomeAssistantError) as named:
        await calendar.async_update_event(
            event.uid,
            {"dtstart": event.start, "dtend": event.end, "summary": "Ski trip"},
        )
    assert named.value.translation_key == "holiday_name_not_stored"
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


async def test_applied_timeout_recovers_on_regular_poll_without_another_put(
    environment,
):
    from custom_components.bosch_buderus_heating.pointt import BatchItemResult
    from custom_components.bosch_buderus_heating.resource_catalog import (
        PollGroup,
        poll_group,
    )

    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    calendar = BoschBuderusHolidayCalendar(coordinator)
    identity = calendar.unique_id
    original = client.put_resource_value.side_effect

    async def applied_timeout(gateway, path, value):
        await original(gateway, path, value)
        raise RequestTimeout("The response was lost")

    client.put_resource_value.side_effect = applied_timeout
    read = client.get_resource.side_effect
    lost = False

    async def get(gateway, path):
        if lost:
            raise RequestTimeout("The cloud does not answer")
        return await read(gateway, path)

    async def applied_timeout_then_silence(gateway, path, value):
        nonlocal lost
        lost = True
        await applied_timeout(gateway, path, value)

    client.get_resource.side_effect = get
    client.put_resource_value.side_effect = applied_timeout_then_silence
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_update_holiday(
            2,
            replace(baseline, start_date="2031-01-01", end_date="2031-01-03"),
            expected=baseline,
        )
    lost = False
    assert not coordinator.data[START].available
    assert coordinator.data[START].freshness is Freshness.STALE
    assert calendar.event is None
    assert all(poll_group(resource) is PollGroup.CONTROL for resource in state.values())
    coordinator._paths_by_group = {PollGroup.CONTROL: tuple(state)}
    coordinator._next_update = {PollGroup.CONTROL: 0}

    async def bulk(gateway, paths):
        return tuple(
            BatchItemResult(gateway, path, 200, resource=state[path]) for path in paths
        )

    client.get_resources_bulk.side_effect = bulk
    updated = await coordinator._async_update_data_locked()
    coordinator.async_set_updated_data(updated)
    assert calendar.available and calendar.unique_id == identity
    assert calendar.event.start == date(2031, 1, 1)
    assert calendar.event.end == date(2031, 1, 4)
    assert client.put_resource_value.await_count == 1


def _counting(environment, state):
    """Count every GET and every PUT of one ICOM transaction."""
    _coordinator, client, _ = environment
    read = client.get_resource.side_effect
    counts = {"get": 0}

    async def get(gateway, path):
        counts["get"] += 1
        return await read(gateway, path)

    client.get_resource.side_effect = get

    def puts():
        return (
            client.put_resource_value.await_count
            + client.put_icom_holiday_assignments.await_count
        )

    return counts, puts


@pytest.mark.parametrize("stored", ["advertised", "reversed"])
async def test_icom_assignment_order_never_blocks_confirmation(environment, stored):
    # C37: the form lists circuits in click order; the gateway keeps its own.
    state = wire(environment)
    coordinator, client, _ = environment

    async def assigned(gateway, slot, values):
        path = f"/system/holidayModes/hm{slot}/assignedTo"
        allowed = ("hc2", "dhw1")
        ordered = tuple(item for item in allowed if item in values)
        state[path] = replace(
            state[path], values=ordered if stored == "advertised" else ordered[::-1]
        )

    client.put_icom_holiday_assignments.side_effect = assigned
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        dhw_mode="LOW",
        assigned_to=("dhw1", "hc2"),
    )
    await coordinator.async_create_holiday(values)
    # Sent once, in the advertised order.
    client.put_icom_holiday_assignments.assert_awaited_once_with(
        "synthetic-gateway", 4, ("hc2", "dhw1")
    )
    assert state[f"{FREE}/startStop"].value == "2030-11-01/2030-11-03"
    assert coordinator.data[f"{FREE}/startStop"].freshness is Freshness.FRESH


async def test_icom_reordered_assignment_alone_sends_nothing(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    assert baseline.assigned_to == ("hc2", "dhw1")
    await coordinator.async_update_holiday(
        2, replace(baseline, assigned_to=("dhw1", "hc2")), expected=baseline
    )
    client.put_icom_holiday_assignments.assert_not_awaited()
    client.put_resource_value.assert_not_awaited()


async def test_icom_create_reads_each_step_only_once(environment):
    # C38: no extra read before a step; it directly follows the last one.
    state = wire(environment)
    coordinator, _client, _ = environment
    counts, puts = _counting(environment, state)
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        dhw_mode="LOW",
        heating_mode="ECO",
        assigned_to=("hc2", "dhw1"),
    )
    await coordinator.async_create_holiday(values)
    slot_paths = 6
    assert puts() == 4
    # The initial read and one read-back per step: 30 instead of 54 GETs.
    assert counts["get"] == slot_paths * (1 + puts()) == 30


async def test_icom_delayed_read_back_is_read_again_without_another_put(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    service = coordinator._icom_holiday_write_service
    baseline = icom_write_values(state, SLOT)
    original = client.put_resource_value.side_effect
    pending = {}

    async def slow_put(gateway, path, value):
        pending[path] = value  # stored by the gateway a moment later

    async def get(gateway, path):
        if path in pending and service._sleep.await_count >= 2:
            await original(gateway, path, pending.pop(path))
        return state[path]

    client.put_resource_value.side_effect = slow_put
    client.get_resource.side_effect = get
    await coordinator.async_update_holiday(
        2, replace(baseline, dhw_mode="LOW"), expected=baseline
    )
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", f"{SLOT}/dhwMode", "LOW"
    )
    assert [call.args[0] for call in service._sleep.await_args_list] == [0.5, 1.0]
    assert state[f"{SLOT}/dhwMode"].value == "LOW"


@pytest.mark.parametrize("operation", ["update", "delete"])
async def test_icom_lost_put_response_is_confirmed_by_reading(environment, operation):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    original = client.put_resource_value.side_effect

    async def applied_then_lost(gateway, path, value):
        await original(gateway, path, value)
        raise RequestTimeout("The response was lost")

    client.put_resource_value.side_effect = applied_then_lost
    if operation == "update":
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW"), expected=baseline
        )
        assert state[f"{SLOT}/dhwMode"].value == "LOW"
    else:
        await coordinator.async_delete_holiday(2, expected=baseline)
        assert len(parse_holiday_state(coordinator.resources).periods) == 0
    client.put_resource_value.assert_awaited_once()
    assert coordinator.data[START].freshness is Freshness.FRESH


async def test_icom_unchanged_read_back_ends_unconfirmed_after_three_reads(
    environment,
):
    state = wire(environment)
    coordinator, client, _ = environment
    counts, puts = _counting(environment, state)
    baseline = icom_write_values(state, SLOT)

    async def ignored(gateway, path, value):
        return None

    client.put_resource_value.side_effect = ignored
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW"), expected=baseline
        )
    assert puts() == 1
    assert counts["get"] == 6 * (1 + 3)
    # The last complete read is authoritative and shown as it is.
    assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "OFF"


# A refused write (P03.3) ---------------------------------------------------------
#
# Through the real transaction and coordinator: a client error (HTTP 4xx
# except 401, 408, 429 and 499) refused the PUT; nothing is read back or sent
# again and the readings stay current.


def _answering(environment, failure, *, field="dhwMode"):
    """The PUT of ``field`` is answered with ``failure``; a lost answer
    (timeout, 408, 499, 5xx) after the gateway took the value."""
    _coordinator, client, _ = environment
    original = client.put_resource_value.side_effect

    async def answer(gateway, path, value):
        if path.endswith("/" + field):
            if reads_back_after(failure):
                await original(gateway, path, value)
            raise write_error(failure, path)
        await original(gateway, path, value)

    client.put_resource_value.side_effect = answer


@pytest.mark.parametrize("failure", [*ALL_FAILURES, 401])
async def test_a_refused_icom_holiday_change_is_reported_as_refused(
    environment, failure
):
    state = wire(environment)
    coordinator, _client, _ = environment
    counts, puts = _counting(environment, state)
    baseline = icom_write_values(state, SLOT)
    _answering(environment, failure)
    error = None
    with patch.object(coordinator._config_entry, "async_start_reauth"):
        try:
            await coordinator.async_update_holiday(
                2, replace(baseline, dhw_mode="LOW"), expected=baseline
            )
        except PointTError as err:
            error = err
    assert puts() == 1  # never sent again
    if failure in REFUSED_STATUSES:
        assert isinstance(error, WriteRefused)
        assert error.status == failure
        assert error.precondition is (failure == 412)
        assert counts["get"] == 6  # the fresh read only, no read-back
        for path in (START, f"{SLOT}/dhwMode"):
            assert coordinator.data[path].available
            assert coordinator.data[path].freshness is Freshness.FRESH
        assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "OFF"
    elif reads_back_after(failure):
        # No answer in time or a server error: the read-back decides.
        assert error is None and counts["get"] > 6
        assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "LOW"
    else:
        assert isinstance(error, RateLimited if failure == 429 else AuthenticationError)


async def test_a_refused_icom_holiday_deletion_is_reported_as_refused(environment):
    state = wire(environment)
    coordinator, _client, _ = environment
    counts, puts = _counting(environment, state)
    baseline = icom_write_values(state, SLOT)
    _answering(environment, 403, field="delete")
    with pytest.raises(WriteRefused):
        await coordinator.async_delete_holiday(2, expected=baseline)
    assert puts() == 1 and counts["get"] == 6
    assert coordinator.data[START].freshness is Freshness.FRESH
    assert coordinator.data[START].resource.value == RESOURCES[START].value
    assert len(parse_holiday_state(coordinator.resources).periods) == 1


async def test_refused_icom_circuits_are_reported_as_refused(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)

    async def refused(gateway, slot, values):
        raise write_error(409, f"/system/holidayModes/hm{slot}/assignedTo")

    client.put_icom_holiday_assignments.side_effect = refused
    with pytest.raises(WriteRefused):
        await coordinator.async_update_holiday(
            2, replace(baseline, assigned_to=("hc2",)), expected=baseline
        )
    client.put_icom_holiday_assignments.assert_awaited_once()
    client.put_resource_value.assert_not_awaited()
    assert coordinator.data[START].freshness is Freshness.FRESH


async def test_a_refusal_after_an_applied_step_is_no_plain_refusal(environment):
    """The holiday was changed in part: unconfirmed, never "nothing changed";
    the last read-back stays shown as it is."""
    state = wire(environment)
    coordinator, _client, _ = environment
    _counts, puts = _counting(environment, state)
    baseline = icom_write_values(state, SLOT)
    _answering(environment, 400, field="hcMode")
    with pytest.raises(HolidayWriteNotConfirmed) as caught:
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW", heating_mode="ECO"), expected=baseline
        )
    assert isinstance(caught.value.__cause__, WriteRefused)
    assert puts() == 2
    assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "LOW"
    assert coordinator.data[START].freshness is Freshness.FRESH


@pytest.mark.parametrize(
    ("status", "key"), [(400, "write_refused"), (412, "write_refused_precondition")]
)
async def test_the_calendar_names_a_refused_icom_holiday(environment, status, key):
    state = wire(environment)
    state.update(_offering(state))
    coordinator, client, _ = environment
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    before = icom_write_values(state, FREE)
    calendar = BoschBuderusHolidayCalendar(coordinator)
    _answering(environment, status, field="dhwMode")
    with pytest.raises(HomeAssistantError) as caught:
        await calendar.async_create_event(
            dtstart=date(2030, 11, 1), dtend=date(2030, 11, 4), summary="Away"
        )
    assert caught.value.translation_key == key
    assert client.put_resource_value.await_count == 1
    assert icom_write_values(state, FREE) == before


@pytest.mark.parametrize(
    ("status", "key"), [(403, "write_refused"), (412, "write_refused_precondition")]
)
async def test_the_dialog_names_a_refused_icom_holiday(
    hass, enable_custom_integrations, status, key
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    coordinator.async_create_holiday = AsyncMock(side_effect=WriteRefused(status))
    result = await _start_holiday_options(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "create"}
    )
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-04")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert result["step_id"] == "new_legacy_holiday"
    assert result["errors"] == {"base": key}


# PR #149 (CHLINDE): a brief 404 right after an accepted PUT ----------------------
#
# A KM200 with iCom answered 404 for a leaf of the slot directly after it had
# accepted a PUT. In the read-back this is read again like a timeout or a
# server error; the PUT is never sent again. Before the first PUT a 404 still
# stops the change.


def _read_back_failing(environment, path, failure, *, times):
    """After the first write request, the next ``times`` reads of ``path``
    fail with ``failure``; every write request is recorded once."""
    _coordinator, client, _ = environment
    put, assign = (
        client.put_resource_value.side_effect,
        client.put_icom_holiday_assignments.side_effect,
    )
    read = client.get_resource.side_effect
    sent: list[str] = []
    failed = {"reads": 0}

    async def put_once(gateway, target, value):
        sent.append(target)
        await put(gateway, target, value)

    async def assign_once(gateway, slot, values):
        sent.append(f"/system/holidayModes/hm{slot}/assignedTo")
        await assign(gateway, slot, values)

    async def get(gateway, target):
        if sent and target == path and failed["reads"] < times:
            failed["reads"] += 1
            raise failure(target)
        return await read(gateway, target)

    client.put_resource_value.side_effect = put_once
    client.put_icom_holiday_assignments.side_effect = assign_once
    client.get_resource.side_effect = get
    return sent, failed


def _not_found(path):
    return ResourceNotFound(path, 404)


def _timeout(path):
    return RequestTimeout("The cloud does not answer")


def _unavailable(path):
    return ServiceUnavailable(503)


async def test_a_brief_404_in_the_read_back_of_a_change_is_read_again(environment):
    state = wire(environment)
    coordinator, _client, _ = environment
    sent, failed = _read_back_failing(
        environment, f"{SLOT}/assignedTo", _not_found, times=1
    )
    baseline = icom_write_values(state, SLOT)
    values = replace(baseline, dhw_mode="LOW")
    await coordinator.async_update_holiday(2, values, expected=baseline)
    assert sent == [f"{SLOT}/dhwMode"] and failed["reads"] == 1
    assert icom_write_values(state, SLOT) == values
    assert coordinator.data[START].freshness is Freshness.FRESH
    assert coordinator.data[f"{SLOT}/dhwMode"].resource.value == "LOW"


async def test_a_brief_404_in_the_read_back_of_a_new_holiday_is_read_again(
    environment,
):
    state = wire(environment)
    coordinator, _client, _ = environment
    sent, failed = _read_back_failing(
        environment, f"{FREE}/assignedTo", _not_found, times=1
    )
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        assigned_to=("hc2", "dhw1"),
        dhw_mode="LOW",
    )
    await coordinator.async_create_holiday(values)
    # Every step exactly once, the dates last.
    assert sent == [f"{FREE}/dhwMode", f"{FREE}/assignedTo", f"{FREE}/startStop"]
    assert failed["reads"] == 1
    assert icom_write_values(state, FREE) == values
    assert coordinator.data[f"{FREE}/startStop"].freshness is Freshness.FRESH


@pytest.mark.parametrize("failure", [_not_found, _timeout, _unavailable])
@pytest.mark.parametrize("operation", ["create", "update", "delete"])
async def test_a_lasting_404_in_the_read_back_stops_like_a_lasting_timeout(
    environment, operation, failure
):
    """Every read-back of the schedule is tried; then the change ends
    unconfirmed, as after a lasting timeout, and nothing is sent again."""
    state = wire(environment)
    coordinator, _client, _ = environment
    source = FREE if operation == "create" else SLOT
    sent, failed = _read_back_failing(
        environment, f"{source}/assignedTo", failure, times=99
    )
    baseline = icom_write_values(state, source)
    with pytest.raises(HolidayWriteNotConfirmed) as caught:
        if operation == "create":
            await coordinator.async_create_holiday(
                replace(
                    baseline,
                    start_date="2030-11-01",
                    end_date="2030-11-03",
                    assigned_to=("hc2",),
                    dhw_mode="LOW",
                )
            )
        elif operation == "update":
            await coordinator.async_update_holiday(
                2,
                replace(baseline, dhw_mode="LOW", heating_mode="ECO"),
                expected=baseline,
            )
        else:
            await coordinator.async_delete_holiday(2, expected=baseline)
    # Only the first step went out, once; all three read-backs were tried.
    assert len(sent) == 1 and failed["reads"] == 3
    assert type(caught.value.__cause__) is type(failure(source))


async def test_a_404_before_the_first_put_still_stops_the_change(environment):
    state = wire(environment)
    coordinator, client, _ = environment
    read = client.get_resource.side_effect

    async def get(gateway, path):
        if path == f"{SLOT}/assignedTo":
            raise ResourceNotFound(path, 404)
        return await read(gateway, path)

    client.get_resource.side_effect = get
    baseline = icom_write_values(state, SLOT)
    with pytest.raises(ResourceNotFound):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW"), expected=baseline
        )
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


def _dialog_on(hass, environment, resources=None):
    """The options dialog on the real coordinator and ICOM write service."""
    from custom_components.bosch_buderus_heating.runtime import (
        BoschBuderusRuntimeData,
    )
    from tests.test_config_flow import _reconfigure_entry

    state = wire(environment)
    if resources is not None:
        state.clear()
        state.update(resources)
    coordinator, _client, _ = environment
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    entry = _reconfigure_entry(hass)
    entry.runtime_data = BoschBuderusRuntimeData(
        client=AsyncMock(),
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    return entry, state


async def _open_slot(hass, entry, *, creating):
    result = await _start_holiday_options(hass, entry)
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    selected = (
        "create"
        if creating
        else next(
            option["value"]
            for option in options
            if option["value"] not in ("create", "back")
            and not option["value"].startswith("mode:")
        )
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": selected}
    )


@pytest.mark.parametrize("failure", [_not_found, _timeout])
@pytest.mark.parametrize("creating", [False, True])
async def test_the_dialog_reports_a_lasting_404_like_a_lasting_timeout(
    hass, environment, creating, failure
):
    entry, _state = _dialog_on(hass, environment)
    source = FREE if creating else SLOT
    sent, _failed = _read_back_failing(
        environment, f"{source}/assignedTo", failure, times=99
    )
    result = await _open_slot(hass, entry, creating=creating)
    draft = _holiday_form_input(result)
    draft.update(holiday_dhw_mode="low")
    if creating:
        draft.update(holiday_start="2030-11-01", holiday_end="2030-11-03")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    if creating:
        assert result["type"] == "abort"
        # X65: no ten-minute guard on an iCom slot.
        assert result["reason"] == "holiday_slot_create_unconfirmed"
    else:
        assert result["errors"] == {"base": "write_not_confirmed"}
    assert len(sent) == 1


# PR #149 (CHLINDE): the last holiday day is the end in the dialog ----------------


@pytest.mark.parametrize("creating", [False, True])
async def test_the_icom_dialog_shows_and_saves_the_last_holiday_day(
    hass, enable_custom_integrations, creating
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=creating)
    if not creating:
        assert _holiday_form_input(result)["holiday_end"] == "2030-10-28"
    draft = _holiday_form_input(result)
    # A holiday of one day: the same start and end.
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-01")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == (
        "holiday_created" if creating else "holiday_updated"
    )
    call = (
        coordinator.async_create_holiday
        if creating
        else coordinator.async_update_holiday
    ).await_args
    values = call.args[0 if creating else 1]
    assert (values.start_date, values.end_date) == ("2030-11-01", "2030-11-01")


async def test_the_icom_selection_names_the_stored_days(
    hass, enable_custom_integrations
):
    entry, _coordinator = flow_entry(hass, RESOURCES)
    result = await _start_holiday_options(hass, entry)
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    labels = [option["label"] for option in options if option["value"] != "back"]
    # The holiday of 26 to 28 October.
    assert labels[0].endswith(" · 2030-10-26 / 2030-10-28"), labels


async def test_an_unchanged_icom_end_keeps_the_stored_dates(
    hass, enable_custom_integrations
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    draft.update(holiday_dhw_mode="low")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_updated"
    values = coordinator.async_update_holiday.await_args.args[1]
    assert (values.start_date, values.end_date) == ("2030-10-26", "2030-10-28")
    assert values.dhw_mode == "LOW"


async def test_a_one_day_icom_holiday_is_written_through_the_dialog(hass, environment):
    entry, state = _dialog_on(hass, environment)
    _coordinator, client, _ = environment
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-01")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    assert state[f"{FREE}/startStop"].value == "2030-11-01/2030-11-01"
    starts = [
        call
        for call in client.put_resource_value.await_args_list
        if call.args[1] == f"{FREE}/startStop"
    ]
    assert len(starts) == 1


def test_the_icom_dialog_texts_name_the_last_holiday_day():
    strings = json.loads(
        (
            Path(__file__).parents[1]
            / "custom_components/bosch_buderus_heating/strings.json"
        ).read_text(encoding="utf-8")
    )["options"]
    for step in ("legacy_holiday", "new_legacy_holiday"):
        assert strings["step"][step]["data"]["holiday_end"] == (
            "End (last day of the holiday)"
        )
        assert "first day after" not in strings["step"][step]["description"]
    for step in ("holiday", "new_holiday"):
        assert strings["step"][step]["data"]["holiday_end"] == "End"
        assert "last day" in strings["step"][step]["data_description"]["holiday_end"]
    assert "holiday_end_before_start" in strings["error"]


# PR #149 (CHLINDE): a slot without a fixed temperature ---------------------------


def _without_fixed_temperature(resources, *slots):
    return {
        path: item
        for path, item in resources.items()
        if not any(path == f"{slot}/fixTemperature" for slot in slots)
    }


def test_without_a_fixed_temperature_only_the_fixed_modes_are_hidden():
    resources = _without_fixed_temperature(RESOURCES, FREE)
    configuration = icom_write_configuration(resources, FREE)
    assert configuration is not None
    assert configuration.heating_modes == ("OFF", "ECO")
    assert configuration.fix_temperature_min is None
    assert configuration.fix_temperature_max is None
    # The other slot keeps its fixed temperature and all its modes.
    assert "FIX_TEMPERATURE" in icom_write_configuration(resources, SLOT).heating_modes


@pytest.mark.parametrize(
    "offered,expected",
    [
        (("OFF", "FIX_TEMPERATURE", "ECO", "AUTO_SAT"), "AUTO_SAT"),
        (("OFF", "FIX_TEMPERATURE", "ECO"), "ECO"),
        (("FIX_TEMP", "OFF"), "OFF"),
    ],
)
def test_a_new_holiday_without_fixed_temperature_starts_as_saturday_or_eco(
    offered, expected
):
    hc = f"{FREE}/hcMode"
    resources = _without_fixed_temperature(
        {
            **RESOURCES,
            hc: replace(
                RESOURCES[hc],
                value="FIX_TEMP" if "FIX_TEMP" in offered else "FIX_TEMPERATURE",
                metadata=replace(RESOURCES[hc].metadata, allowed_values=offered),
            ),
        },
        FREE,
    )
    configuration = parse_holiday_write_configuration(resources)
    assert configuration.source_path == FREE
    assert configuration.heating_mode == expected
    assert not {"FIX_TEMP", "FIX_TEMPERATURE"} & set(configuration.heating_modes)


@pytest.mark.parametrize(
    "mode,editable", [("FIX_TEMPERATURE", False), ("ECO", True), ("OFF", True)]
)
def test_a_stored_fixed_temperature_holiday_without_its_temperature_stays_locked(
    mode, editable
):
    """Its mode cannot be shown; it is never changed without being asked."""
    hc = f"{SLOT}/hcMode"
    resources = _without_fixed_temperature(
        {**RESOURCES, hc: replace(RESOURCES[hc], value=mode)}, SLOT
    )
    configuration = icom_write_configuration(resources, SLOT)
    assert (configuration is not None) is editable
    if editable:
        assert configuration.heating_mode == mode
        assert configuration.heating_modes == ("OFF", "ECO")


def test_without_a_fixed_temperature_no_heating_mode_left_locks_the_slot():
    hc = f"{FREE}/hcMode"
    resources = _without_fixed_temperature(
        {
            **RESOURCES,
            hc: replace(
                RESOURCES[hc],
                metadata=replace(
                    RESOURCES[hc].metadata, allowed_values=("FIX_TEMPERATURE",)
                ),
            ),
        },
        FREE,
    )
    assert icom_write_configuration(resources, FREE) is None


def test_a_hot_water_slot_without_heating_or_fixed_temperature_stays_writable():
    assigned = f"{FREE}/assignedTo"
    resources = {
        path: item
        for path, item in RESOURCES.items()
        if path not in (f"{FREE}/hcMode", f"{FREE}/fixTemperature")
    }
    resources[assigned] = replace(
        resources[assigned],
        metadata=replace(resources[assigned].metadata, allowed_values=("dhw1",)),
    )
    configuration = icom_write_configuration(resources, FREE)
    assert configuration is not None
    assert configuration.heating_modes == () and configuration.heating_mode is None
    assert configuration.assigned_to == ("dhw1",)


async def test_a_gateway_without_fixed_temperature_creates_through_the_dialog(
    hass, environment
):
    entry, state = _dialog_on(hass, environment)
    for slot in (SLOT, FREE):
        state.pop(f"{slot}/fixTemperature")
    coordinator, client, _ = environment
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    result = await _open_slot(hass, entry, creating=True)
    assert result["step_id"] == "new_legacy_holiday"
    fields = {marker.schema: marker for marker in result["data_schema"].schema}
    assert "holiday_fix_temperature" not in fields
    heating = result["data_schema"].schema[fields["holiday_heating_mode"]]
    assert "fix_temperature" not in heating.config["options"]
    assert fields["holiday_heating_mode"].default() == "eco"
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-03")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    sent = [call.args[1:] for call in client.put_resource_value.await_args_list]
    assert sent == [
        (f"{FREE}/hcMode", "ECO"),
        (f"{FREE}/startStop", "2030-11-01/2030-11-03"),
    ]
    assert icom_write_values(state, FREE).heating_mode == "ECO"


# PR #149 (CHLINDE): an empty calendar opens the new holiday ----------------------


def _empty_calendar():
    return {
        **{
            path: item for path, item in RESOURCES.items() if path != WDDW2_HOLIDAY_PATH
        },
        START: replace(RESOURCES[START], value="2017-01-01/2017-01-01"),
    }


async def test_an_empty_icom_calendar_opens_the_new_holiday_form(
    hass, enable_custom_integrations
):
    resources = _empty_calendar()
    assert not parse_holiday_state(resources).periods
    entry, coordinator = flow_entry(hass, resources)
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "new_legacy_holiday"
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-11-01", holiday_end="2030-11-02")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert values.source_path == SLOT
    assert (values.start_date, values.end_date) == ("2030-11-01", "2030-11-02")


@pytest.mark.parametrize("calendar", ["holiday", "wddw2"])
async def test_a_used_icom_calendar_still_offers_the_selection(
    hass, enable_custom_integrations, calendar
):
    # A stored holiday, or the mode of a WDDW2 gateway besides the slots.
    resources = (
        {path: item for path, item in RESOURCES.items() if path != WDDW2_HOLIDAY_PATH}
        if calendar == "holiday"
        else {**_empty_calendar(), WDDW2_HOLIDAY_PATH: RESOURCES[WDDW2_HOLIDAY_PATH]}
    )
    entry, _coordinator = flow_entry(hass, resources)
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "holidays"


async def test_two_icom_gateways_without_holidays_still_ask_which_one(
    hass, enable_custom_integrations
):
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating.pointt import Gateway

    entry, first = flow_entry(hass, _empty_calendar())
    second = SimpleNamespace(
        hass=hass,
        holiday_timezones={},
        gateway=Gateway("gateway-two", model="MX300"),
        data=snapshots(*_empty_calendar().values()),
        async_create_holiday=AsyncMock(),
    )
    entry.runtime_data.coordinators = (first, second)
    entry.runtime_data.gateways = (first.gateway, second.gateway)
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "holidays"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "create"}
    )
    assert result["step_id"] == "holiday_gateway"


async def test_a_selection_whose_holiday_was_deleted_meanwhile_still_goes_back(
    hass, enable_custom_integrations
):
    resources = {
        path: item for path, item in RESOURCES.items() if path != WDDW2_HOLIDAY_PATH
    }
    entry, coordinator = flow_entry(hass, resources)
    result = await _start_holiday_options(hass, entry)
    assert result["step_id"] == "holidays"
    # The holiday is deleted in the app while the selection is open.
    coordinator.data = snapshots(*_empty_calendar().values())
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": "back"}
    )
    assert result["type"] == "menu"
    coordinator.async_create_holiday.assert_not_awaited()


# PR #149 (CHLINDE): modes of circuits not chosen are not taken -------------------


@pytest.mark.parametrize(
    "circuits,heating,hot_water,temperature",
    [
        # Hot water only: the heating mode and temperature stay as they are.
        (["dhw1"], "FIX_TEMPERATURE", "LOW", 17),
        # Heating only: the hot water mode stays as it is.
        (["hc2"], "ECO", "OFF", 17),
        # A temperature is taken only with the fixed-temperature mode.
        (["hc2", "dhw1"], "ECO", "LOW", 17),
    ],
)
async def test_modes_of_circuits_not_chosen_are_not_taken(
    hass, enable_custom_integrations, circuits, heating, hot_water, temperature
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(
        holiday_start="2030-11-01",
        holiday_end="2030-11-03",
        holiday_assigned_to=circuits,
        holiday_heating_mode="eco",
        holiday_dhw_mode="low",
        holiday_fix_temperature=21,
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert values.assigned_to == tuple(circuits)
    assert (values.heating_mode, values.dhw_mode) == (heating, hot_water)
    assert values.fix_temperature == temperature


async def test_a_fixed_temperature_is_taken_with_the_fixed_mode(
    hass, enable_custom_integrations
):
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    draft.update(holiday_fix_temperature=21)
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_updated"
    values = coordinator.async_update_holiday.await_args.args[1]
    assert (values.heating_mode, values.fix_temperature) == ("FIX_TEMPERATURE", 21)


async def test_an_unchosen_heating_circuit_writes_no_heating_settings(
    hass, environment
):
    """Through the real write: only the circuits change; the heating mode and
    temperature of the form are left out instead of failing the change."""
    entry, state = _dialog_on(hass, environment)
    _coordinator, client, _ = environment
    result = await _open_slot(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    draft.update(
        holiday_assigned_to=["dhw1"],
        holiday_heating_mode="eco",
        holiday_fix_temperature=21,
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_updated"
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_awaited_once_with(
        "synthetic-gateway", 2, ("dhw1",)
    )
    assert state[f"{SLOT}/hcMode"].value == "FIX_TEMPERATURE"
    assert state[f"{SLOT}/fixTemperature"].value == 17


@pytest.mark.parametrize(
    ("start", "last", "error"),
    [
        # PR #156: whole days from the gateway's today on, the last day
        # included; days before it are refused at the first day's field
        # (it shows the calendar), nothing is sent.
        ("2030-10-24", "2030-10-27", "holiday_first_day_past"),
        ("2020-01-01", "2020-01-02", "holiday_first_day_past"),
        ("2030-10-25", "2030-10-25", None),
        # The days of another holiday (hm2: 26.-28.10.) stay allowed: two
        # holidays may cover different circuits on the same days.
        ("2030-10-25", "2030-10-29", None),
        ("2030-10-27", "2030-10-27", None),
        ("2030-10-28", "2030-11-02", None),
    ],
)
async def test_calendar_refuses_past_days_but_not_other_holidays(
    hass, enable_custom_integrations, freezer, start, last, error
):
    freezer.move_to("2030-10-25 12:00:00+00:00")
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=True)
    calendar = result["data_schema"].schema
    selector = next(
        value for key, value in calendar.items() if key == "holiday_start"
    ).serialize()["selector"]["bosch-buderus-holiday-date-range"]["calendar"]
    assert selector == {
        "today": "2030-10-25",
        "occupied": [{"start": "2030-10-26", "end": "2030-10-28"}],
        "original_start": None,
    }
    draft = _holiday_form_input(result)
    draft.update(holiday_start=start, holiday_end=last)
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    if error is None:
        assert await outcome(hass, result) == "holiday_created"
        coordinator.async_create_holiday.assert_awaited_once()
    else:
        assert result["errors"] == {"holiday_start": error}
        coordinator.async_create_holiday.assert_not_awaited()


async def test_calendar_excludes_edited_slot(hass, enable_custom_integrations, freezer):
    freezer.move_to("2030-10-25 12:00:00+00:00")
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=False)
    calendar = result["data_schema"].schema
    selector = next(
        value for key, value in calendar.items() if key == "holiday_end"
    ).serialize()["selector"]["bosch-buderus-holiday-date-range"]
    assert selector["last"] is True
    assert selector["calendar"] == {
        "today": "2030-10-25",
        "occupied": [],
        "original_start": "2030-10-26",
    }
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-10-26", holiday_end="2030-10-29")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_updated"
    coordinator.async_update_holiday.assert_awaited_once()


@pytest.mark.parametrize(
    ("start", "last", "error"),
    [
        # A started holiday (26.-28.10., today 27.10.) keeps its first day
        # and may end today; another day before today is refused.
        ("2030-10-26", "2030-10-27", None),
        ("2030-10-26", "2030-10-31", None),
        ("2030-10-27", "2030-10-30", None),
        ("2030-10-25", "2030-10-28", "holiday_first_day_past"),
        ("2030-10-26", "2030-10-26", "holiday_last_day_past"),
    ],
)
async def test_a_started_holiday_keeps_its_first_day(
    hass, enable_custom_integrations, freezer, start, last, error
):
    freezer.move_to("2030-10-27 12:00:00+00:00")
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    draft.update(holiday_start=start, holiday_end=last)
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    if error is None:
        assert await outcome(hass, result) == "holiday_updated"
        coordinator.async_update_holiday.assert_awaited_once()
    else:
        assert result["errors"] == {"holiday_start": error}
        coordinator.async_update_holiday.assert_not_awaited()


async def test_a_started_holiday_saves_other_changes_without_a_date_check(
    hass, enable_custom_integrations, freezer
):
    """Unchanged dates are not checked again, even after their end."""
    freezer.move_to("2030-11-05 12:00:00+00:00")
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=False)
    draft = _holiday_form_input(result)
    draft.update(holiday_dhw_mode="low")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_updated"
    coordinator.async_update_holiday.assert_awaited_once()


@pytest.mark.parametrize(
    ("utc", "accepted"),
    [("2030-10-24 21:30:00+00:00", True), ("2030-10-24 22:30:00+00:00", False)],
)
async def test_calendar_today_is_the_local_date(
    hass, enable_custom_integrations, freezer, utc, accepted
):
    """23:30 in Berlin is still the 24th, 00:30 already the 25th."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(utc)
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-10-24", holiday_end="2030-10-24")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    if accepted:
        assert await outcome(hass, result) == "holiday_created"
    else:
        assert result["errors"] == {"holiday_start": "holiday_first_day_past"}
        coordinator.async_create_holiday.assert_not_awaited()


async def test_calendar_leap_day_and_month_change(
    hass, enable_custom_integrations, freezer
):
    freezer.move_to("2032-02-28 12:00:00+00:00")
    entry, coordinator = flow_entry(hass, RESOURCES)
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2032-02-29", holiday_end="2032-03-01")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert (values.start_date, values.end_date) == ("2032-02-29", "2032-03-01")


async def test_a_hidden_stored_fixed_temperature_is_kept_when_saving(
    hass, enable_custom_integrations
):
    """PR #156: the circuit choice may hide the fixed temperature. Without the
    fixed-temperature mode the stored value (here outside the reported
    limits) is kept and not refused; a new value must fit the limits."""
    resources = {
        **RESOURCES,
        f"{FREE}/hcMode": replace(RESOURCES[f"{FREE}/hcMode"], value="ECO"),
        f"{FREE}/fixTemperature": replace(
            RESOURCES[f"{FREE}/fixTemperature"], value=99
        ),
    }
    entry, coordinator = flow_entry(hass, resources)
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    # HA fills the empty required field with its minimum, as the browser does.
    draft.setdefault("holiday_fix_temperature", 10)
    draft.update(
        holiday_start="2030-11-01",
        holiday_end="2030-11-02",
        holiday_assigned_to=["hc2"],
    )
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    assert await outcome(hass, result) == "holiday_created"
    values = coordinator.async_create_holiday.await_args.args[0]
    assert (values.heating_mode, values.fix_temperature) == ("ECO", 99)
    # A new value must still fit the limits (the form already refuses it).
    from homeassistant.data_entry_flow import InvalidData

    entry, coordinator = flow_entry(hass, resources)
    result = await _open_slot(hass, entry, creating=True)
    draft = _holiday_form_input(result)
    draft.update(
        holiday_start="2030-11-01",
        holiday_end="2030-11-02",
        holiday_assigned_to=["hc2"],
        holiday_heating_mode="fix_temperature",
        holiday_fix_temperature=30,
    )
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(result["flow_id"], draft)
    coordinator.async_create_holiday.assert_not_awaited()


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2030, 10, 26, tzinfo=UTC), date(2030, 10, 27)),
        (date(2030, 10, 26), datetime(2030, 10, 27, tzinfo=UTC)),
    ],
)
def test_the_whole_day_check_is_never_skipped(start, end):
    """F9: a time where whole days belong is refused by a real check, not by
    an assert that python -O would drop; the form shows its general error."""
    from custom_components.bosch_buderus_heating.config_flow import (
        _holiday_day_error,
    )

    choice = SimpleNamespace(
        calendar_today=date(2030, 10, 25),
        period=SimpleNamespace(start=datetime(2030, 10, 26, tzinfo=UTC)),
    )
    with pytest.raises(WriteValidationError) as caught:
        _holiday_day_error(choice, start, end, creating=True)
    assert type(caught.value) is WriteValidationError


def test_the_day_check_needs_the_gateway_date():
    from custom_components.bosch_buderus_heating.config_flow import (
        _holiday_day_error,
    )

    choice = SimpleNamespace(calendar_today=None, period=None)
    assert (
        _holiday_day_error(choice, date(2020, 1, 1), date(2020, 1, 2), creating=True)
        is None
    )
