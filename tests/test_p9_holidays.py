"""Holidays, the CAN hot water program choice and the program B release.

S-11 one-digit dates, S-15 the shared hot water options of the first iCom
slot, S-36 a holiday without a fixed temperature or with an empty mode,
R-20 the empty name, N-08 the first writable iCom date, R-07 the active CAN
hot water program and L-12 the release of time program B. Every value is
synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import hc_controls_extra as extra
from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating.control_presentation import (
    control_category,
)
from custom_components.bosch_buderus_heating.holiday_writes import (
    HolidayDateRangeError,
    HolidayFirstDayError,
    HolidayWriteService,
    _period_matches_values,
    configure_holiday_values,
    create_holiday_values,
    validate_holiday_values,
)
from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_LIST_PATH,
    HolidayNameCodec,
    HolidayWriteConfiguration,
    HolidayWriteValues,
    _parse_datetime,
    encode_holiday_name,
    icom_write_configuration,
    icom_write_values,
    parse_holiday_state,
)
from custom_components.bosch_buderus_heating.legacy_holiday_writes import (
    ICOM_FIRST_DATE,
    IcomHolidayWriteService,
)
from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_SHARED_DHW_MODES_PATH,
)
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.write_follow_up import after_write_paths
from custom_components.bosch_buderus_heating.write_policies import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    UNCHECKED_CONTEXT,
    ControlContext,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests import test_dynamic_controls
from tests.circuit_control_helpers import Cloud, coordinator_for, select_entity
from tests.helpers.options_menu import outcome as flow_outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    ContractGateway,
    contract_coordinator,
)
from tests.test_config_flow import (
    _configure_options,
    _entry_with_writable_holiday,
    _holiday_form_input,
    _open_existing_holiday,
)
from tests.test_dynamic_controls import snapshots
from tests.test_legacy_holidays import PAYLOADS, RESOURCES, SLOT, wire


@pytest.fixture
def icom(hass, enable_custom_integrations):
    """The coordinator, client and entry of the iCom holiday tests."""
    yield from test_dynamic_controls.environment.__wrapped__(hass)


# --- S-11: one-digit months and days ---------------------------------------------


@pytest.mark.parametrize(
    ("short", "full"),
    [
        ("2026-1-5", "2026-01-05"),
        ("2026-1-15", "2026-01-15"),
        ("2026-11-5", "2026-11-05"),
        ("2026-1-5T08:30:00", "2026-01-05T08:30:00"),
        ("2026-1-5T08:30", "2026-01-05T08:30"),
        ("2026-1-5T24:00:00", "2026-01-05T24:00:00"),
        ("2026-1-5 08:30:00", "2026-01-05 08:30:00"),
        ("2026-1-5T08:30:00+01:00", "2026-01-05T08:30:00+01:00"),
    ],
)
def test_a_one_digit_month_or_day_reads_like_two_digits(short, full):
    expected = _parse_datetime(full, UTC)
    assert expected is not None
    assert _parse_datetime(short, UTC) == expected
    assert _parse_datetime(f"  {short} ", UTC) == expected


@pytest.mark.parametrize(
    "value", ["2026-13-5", "2026-1-32", "2026-0-5", "2026-1-5x", "26-1-5", "2026-1"]
)
def test_a_date_that_is_no_date_stays_unread(value):
    assert _parse_datetime(value, UTC) is None


def test_a_holiday_with_one_digit_dates_becomes_a_period_written_back_in_full():
    resource = Resource(
        HOLIDAY_LIST_PATH,
        value=[
            {
                "id": 3,
                **_values().as_payload(),
                "startDate": "2030-8-1",
                "endDate": "2030-8-9T24:00:00",
            }
        ],
        has_value=True,
    )
    (period,) = parse_holiday_state(
        {HOLIDAY_LIST_PATH: resource}, fallback_timezone=UTC
    ).periods
    assert period.start == datetime(2030, 8, 1, tzinfo=UTC)
    assert period.end == datetime(2030, 8, 10, tzinfo=UTC)
    values = create_holiday_values(
        datetime(2030, 8, 1), datetime(2030, 8, 9), "Trip", _configuration(), UTC
    )
    # Written always with two digits.
    assert values.start_date == "2030-08-01T00:00:00"
    assert values.end_date == "2030-08-09T00:00:00"


# --- S-15: the hot water options of the first iCom slot -------------------------


def _payload(path):
    return next(dict(item) for item in PAYLOADS if item["id"] == path)


def _without_own_dhw_options(shared=None, *, current="OFF"):
    own = _payload(f"{SLOT}/dhwMode")
    own.pop("allowedValues")
    own["value"] = current
    resources = {**RESOURCES, own["id"]: parse_resource(own)}
    if shared is not None:
        first = {**own, "id": ICOM_SHARED_DHW_MODES_PATH, "allowedValues": shared}
        resources[ICOM_SHARED_DHW_MODES_PATH] = parse_resource(first)
    return resources


def test_a_slot_without_own_hot_water_options_uses_those_of_the_first_slot():
    resources = _without_own_dhw_options(["OFF", "LOW", "HIGH"])
    configuration = icom_write_configuration(resources, SLOT)
    assert configuration is not None
    assert configuration.dhw_modes == ("OFF", "LOW", "HIGH")
    # A slot with its own list keeps it.
    own = icom_write_configuration(RESOURCES, SLOT)
    assert own is not None and own.dhw_modes == ("OFF", "LOW")


@pytest.mark.parametrize(
    "shared",
    [None, [], ["LOW", "HIGH"]],
    ids=["no first slot", "empty list", "current mode missing"],
)
def test_without_a_usable_shared_list_the_slot_stays_locked(shared):
    assert icom_write_configuration(_without_own_dhw_options(shared), SLOT) is None


def test_an_own_list_without_the_current_mode_takes_the_shared_one():
    own = _payload(f"{SLOT}/dhwMode")
    own["value"] = "HIGH"
    first = {**own, "id": ICOM_SHARED_DHW_MODES_PATH}
    first["allowedValues"] = ["OFF", "HIGH"]
    resources = {
        **RESOURCES,
        own["id"]: parse_resource(own),
        first["id"]: parse_resource(first),
    }
    configuration = icom_write_configuration(resources, SLOT)
    assert configuration is not None and configuration.dhw_modes == ("OFF", "HIGH")


async def test_a_slot_writes_a_mode_of_the_shared_list_and_nothing_else(icom):
    state = wire(icom)
    coordinator, client, _ = icom
    state.update(_without_own_dhw_options(["OFF", "LOW", "HIGH"]))
    coordinator.resources = dict(state)
    coordinator.data = snapshots(*state.values())
    baseline = icom_write_values(state, SLOT)
    with pytest.raises(WriteValidationError):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="ECO"), expected=baseline
        )
    client.put_resource_value.assert_not_awaited()
    await coordinator.async_update_holiday(
        2, replace(baseline, dhw_mode="HIGH"), expected=baseline
    )
    assert (
        "synthetic-gateway",
        f"{SLOT}/dhwMode",
        "HIGH",
    ) in [call.args for call in client.put_resource_value.await_args_list]
    assert icom_write_values(coordinator.resources, SLOT).dhw_mode == "HIGH"


# --- S-36: a holiday without a fixed temperature or with an empty mode ----------


def _configuration(**changes):
    return replace(
        HolidayWriteConfiguration(
            date_time_mode="dateTime",
            assigned_to=("hc1", "dhw1"),
            heating_mode="FIX_TEMPERATURE",
            dhw_mode="OFF",
            ventilation_mode="OFF",
            thermal_disinfection="ON",
            fix_temperature=17.0,
            name_codec=HolidayNameCodec("BASE64", "UTF8", 32),
            heating_modes=("OFF", "ECO", "FIX_TEMPERATURE"),
            dhw_modes=("OFF", "LOW", "HIGH"),
            ventilation_modes=("OFF", "MIN"),
            thermal_disinfection_modes=("ON", "OFF"),
            fix_temperature_min=10.0,
            fix_temperature_max=25.0,
        ),
        **changes,
    )


def _values(**changes):
    return replace(
        HolidayWriteValues(
            start_date="2030-08-01T08:00:00",
            end_date="2030-08-08T18:00:00",
            heating_mode="FIX_TEMPERATURE",
            dhw_mode="OFF",
            ventilation_mode=None,
            assigned_to=("hc1", "dhw1"),
            name="VHJpcA==",
            thermal_disinfection="ON",
            fix_temperature=17.0,
        ),
        **changes,
    )


def _list(*entries):
    return Resource(HOLIDAY_LIST_PATH, value=list(entries), has_value=True)


def _entry(holiday_id=7, **fields):
    entry = {"id": holiday_id, **_values().as_payload()}
    for key, value in fields.items():
        if value is None:
            entry.pop(key, None)
        else:
            entry[key] = value
    return entry


def _period(resource):
    (period,) = parse_holiday_state(
        {HOLIDAY_LIST_PATH: resource}, fallback_timezone=UTC
    ).periods
    return period


def test_a_holiday_without_a_fixed_temperature_stays_changeable():
    period = _period(_list(_entry(fixTemperature=None)))
    assert period.write_values is not None
    assert period.write_values.fix_temperature is None
    assert "fixTemperature" not in period.write_values.as_payload()
    assert period.write_values.as_payload()["dhwMode"] == "OFF"


@pytest.mark.parametrize("broken", ["warm", float("nan"), True, [17]])
def test_a_fixed_temperature_that_is_no_number_still_locks_the_holiday(broken):
    assert _period(_list(_entry(fixTemperature=broken))).write_values is None


@pytest.mark.parametrize("field", ["heatingMode", "dhwMode"])
def test_an_empty_mode_reads_like_a_missing_one(field):
    values = _period(_list(_entry(**{field: ""}))).write_values
    assert values is not None
    key = "heating_mode" if field == "heatingMode" else "dhw_mode"
    assert getattr(values, key) is None


@pytest.mark.parametrize(
    ("field", "key"), [("heatingMode", "heating_mode"), ("dhwMode", "dhw_mode")]
)
def test_an_empty_mode_is_left_out_of_the_payload(field, key):
    """S-36: an empty mode is not sent, neither as null nor as a text."""
    payload = _values(**{key: None}).as_payload()
    assert field not in payload
    other = "dhwMode" if field == "heatingMode" else "heatingMode"
    assert payload[other] == _values().as_payload()[other]
    assert payload["fixTemperature"] == 17.0
    both = _values(heating_mode=None, dhw_mode=None).as_payload()
    assert "heatingMode" not in both and "dhwMode" not in both


@pytest.mark.parametrize(
    ("field", "other", "kept"),
    [("heatingMode", "dhwMode", "ECO"), ("dhwMode", "heatingMode", "LOW")],
    ids=["heating", "hot_water"],
)
async def test_a_holiday_with_an_empty_mode_is_updated_without_it(field, other, kept):
    """The read path: the stored holiday has an empty heating or hot water
    mode; the change leaves it out, and whatever mode the gateway keeps
    confirms it."""
    previous = _list(_entry(**{field: ""}))
    period = _period(previous)
    desired = replace(period.write_values, end_date="2030-08-09T18:00:00")
    confirmed = _list(_entry(endDate="2030-08-09T18:00:00", **{field: kept}))
    client = AsyncMock()
    client.get_resource.side_effect = [previous, confirmed]
    result = await HolidayWriteService(client, sleep=AsyncMock()).async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: previous},
        7,
        desired,
        fallback_timezone=UTC,
    )
    assert result is confirmed
    payload = client.update_holiday_period.await_args.args[2]
    assert field not in payload
    assert payload[other] == _values().as_payload()[other]
    client.update_holiday_period.assert_awaited_once()
    # A mode that was sent must come back as sent.
    differing = {"heatingMode": "ECO", "dhwMode": "LOW"}[other]
    sent = _period(_list(_entry(**{other: differing})))
    assert not _period_matches_values(sent, _values())
    assert _period_matches_values(sent, replace(_values(), **_mode_left_out(other)))


def _mode_left_out(field):
    return {"heating_mode" if field == "heatingMode" else "dhw_mode": None}


def test_an_empty_thermal_disinfection_still_locks_the_holiday():
    assert _period(_list(_entry(thermalDesinfection=""))).write_values is None


def test_a_change_keeps_a_missing_fixed_temperature_missing():
    period = _period(_list(_entry(fixTemperature=None)))
    configuration = _configuration(ventilation_mode=None, ventilation_modes=())
    kept = configure_holiday_values(
        period,
        configuration,
        assigned_to=["hc1", "dhw1"],
        heating_mode="ECO",
        dhw_mode="OFF",
        ventilation_mode=None,
        thermal_disinfection="ON",
        fix_temperature=None,
    )
    assert kept.fix_temperature is None and kept.heating_mode == "ECO"
    validate_holiday_values(kept, configuration, baseline=period.write_values)
    chosen = configure_holiday_values(
        period,
        configuration,
        assigned_to=["hc1", "dhw1"],
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        thermal_disinfection="ON",
        fix_temperature=19.0,
    )
    assert chosen.fix_temperature == 19.0
    # Without limits a new temperature cannot be checked.
    with pytest.raises(WriteValidationError):
        configure_holiday_values(
            period,
            replace(configuration, fix_temperature_min=None, fix_temperature_max=None),
            assigned_to=["hc1", "dhw1"],
            heating_mode="FIX_TEMPERATURE",
            dhw_mode="OFF",
            ventilation_mode=None,
            thermal_disinfection="ON",
            fix_temperature=19.0,
        )


def test_a_missing_temperature_is_refused_where_the_holiday_had_one():
    with pytest.raises(WriteValidationError):
        validate_holiday_values(
            _values(fix_temperature=None), _configuration(), baseline=_values()
        )


async def test_a_holiday_without_a_fixed_temperature_is_updated_without_one():
    previous = _list(_entry(fixTemperature=None))
    desired = _values(end_date="2030-08-09T18:00:00", fix_temperature=None)
    # The gateway may report a temperature of its own afterwards.
    confirmed = _list(_entry(endDate="2030-08-09T18:00:00", fixTemperature=12.0))
    client = AsyncMock()
    client.get_resource.side_effect = [previous, confirmed]
    result = await HolidayWriteService(client, sleep=AsyncMock()).async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: previous},
        7,
        desired,
        fallback_timezone=UTC,
    )
    assert result is confirmed
    payload = client.update_holiday_period.await_args.args[2]
    assert "fixTemperature" not in payload
    assert payload["endDate"] == "2030-08-09T18:00:00"
    client.update_holiday_period.assert_awaited_once()


@pytest.mark.parametrize("entered", [None, 18.5])
async def test_the_settings_form_changes_a_holiday_without_a_fixed_temperature(
    hass, enable_custom_integrations, entered
):
    entry, coordinator = _entry_with_writable_holiday(hass)
    del coordinator.data[HOLIDAY_LIST_PATH].resource.value[0]["fixTemperature"]
    result = await _open_existing_holiday(hass, entry)
    values = _holiday_form_input(result)
    assert "holiday_fix_temperature" not in values
    values["holiday_end"] = "2030-08-10T18:00"
    if entered is not None:
        values["holiday_fix_temperature"] = entered
    result = await _configure_options(hass, result["flow_id"], values)
    assert await flow_outcome(hass, result) == "holiday_updated"
    _holiday_id, written = coordinator.async_update_holiday.await_args.args
    assert written.end_date == "2030-08-10T18:00:00"
    assert written.fix_temperature == entered
    assert ("fixTemperature" in written.as_payload()) is (entered is not None)


# --- R-20: the empty name -------------------------------------------------------


@pytest.mark.parametrize(
    ("codec", "expected"),
    [
        (HolidayNameCodec("BASE64", "UTF8", 32), ""),
        (HolidayNameCodec("ASCII", "ASCII", 32), ""),
        (HolidayNameCodec("OTHER", "UTF8", 32), None),
        (None, None),
    ],
)
@pytest.mark.parametrize("name", ["", "   ", "\t"])
def test_an_empty_name_is_sent_as_an_empty_text_with_a_name_format(
    codec, expected, name
):
    assert encode_holiday_name(name, codec) == expected


def test_a_new_holiday_without_a_name_sends_an_empty_text():
    values = create_holiday_values(
        datetime(2030, 8, 1), datetime(2030, 8, 3), " ", _configuration(), UTC
    )
    assert values.name == ""
    assert values.as_payload()["name"] == ""
    without = create_holiday_values(
        datetime(2030, 8, 1),
        datetime(2030, 8, 3),
        "",
        _configuration(name_codec=None),
        UTC,
    )
    assert without.name is None


@pytest.mark.parametrize("read", [None, ""])
@pytest.mark.parametrize("sent", [None, ""])
def test_no_name_null_and_empty_text_confirm_each_other(read, sent):
    period = _period(
        _list(_entry(name=read) if read is not None else _entry(name=None))
    )
    assert _period_matches_values(period, replace(period.write_values, name=sent))
    assert not _period_matches_values(
        period, replace(period.write_values, name="VHJpcA==")
    )


# --- N-08: the first writable iCom date -----------------------------------------


def _icom(start, end):
    return replace(icom_write_values(RESOURCES, SLOT), start_date=start, end_date=end)


@pytest.mark.parametrize(
    ("start", "end"),
    [("2008-12-31", "2009-01-02"), ("2000-01-01", "2000-01-03")],
)
def test_an_icom_holiday_before_2009_is_never_written(start, end):
    with pytest.raises(HolidayFirstDayError) as error:
        IcomHolidayWriteService._validate_dates(_icom(start, end))
    # Its own message, shown like the other refused dates.
    assert isinstance(error.value, HolidayDateRangeError)
    assert error.value.translation_key == "holiday_dates_before_first_day"


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2009-01-01", "2101-01-01"),
        ("2009-01-01", "2009-01-01"),  # an empty slot marker
        ("1999-12-31", "2009-01-02"),
        ("2009-01-03", "2009-01-02"),
    ],
)
def test_other_invalid_icom_dates_keep_their_refusal(start, end):
    with pytest.raises(WriteValidationError) as error:
        IcomHolidayWriteService._validate_dates(_icom(start, end))
    assert not isinstance(error.value, HolidayFirstDayError)


@pytest.mark.parametrize(
    ("start", "end"), [("2009-01-01", "2009-01-02"), ("2030-11-01", "2100-12-31")]
)
def test_an_icom_holiday_from_2009_on_is_written(start, end):
    IcomHolidayWriteService._validate_dates(_icom(start, end))
    assert date(2009, 1, 1) == ICOM_FIRST_DATE


async def test_a_holiday_before_2009_never_reaches_the_gateway(icom):
    state = wire(icom)
    coordinator, client, _ = icom
    baseline = icom_write_values(state, SLOT)
    with pytest.raises(HolidayFirstDayError):
        await coordinator.async_update_holiday(
            2,
            replace(baseline, start_date="2008-12-30", end_date="2008-12-31"),
            expected=baseline,
        )
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


def test_reading_keeps_older_icom_holidays():
    start = _payload(f"{SLOT}/startStop")
    start["value"] = "2005-03-01/2005-03-04"
    resources = {**RESOURCES, start["id"]: parse_resource(start)}
    (period,) = parse_holiday_state(resources, fallback_timezone=UTC).periods
    assert period.start == datetime(2005, 3, 1, tzinfo=UTC)


# --- R-07: the active hot water program of a CAN system -------------------------

PROGRAM = "/dhwCircuits/dhw1/activeDhwTimeProgram"
CAN = ControlContext(icom=True, family="icom", bus="CAN")


def _program(value="A", options=("A", "B"), *, writable=True):
    return Resource(
        PROGRAM,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=writable,
            allowed_values=options,
        ),
    )


def _bus():
    return Resource(
        "/system/bus",
        value="CAN",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def test_the_active_can_program_is_a_selection_over_the_allowed_names():
    (select,) = build_select_descriptions({PROGRAM: _program()}, CAN)
    assert select.write_policy is legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY
    assert select.translation_key == "legacy_bus_active_dhw_program"
    assert select.options == ["A", "B"]
    assessment = assess_control(_program(options=("A", "B", "")), CAN)
    assert assessment.eligible and assessment.options == ("A", "B")


@pytest.mark.parametrize(
    "resource",
    [
        _program(options=("A",)),
        _program(options=("A", "")),
        _program(options=()),
        _program(value="C"),
        _program(writable=False),
    ],
    ids=["one name", "placeholder", "empty list", "current missing", "read only"],
)
def test_no_selection_without_two_names_holding_the_current_one(resource):
    assert not build_select_descriptions({PROGRAM: resource}, CAN)


@pytest.mark.parametrize(
    "context",
    [
        None,
        ControlContext(icom=True, family="icom"),
        ControlContext(icom=True, family="icom", bus="EMS2_0"),
        ControlContext(icom=True, family="icom", bus="EMS1_0"),
        ControlContext(bus="CAN"),
    ],
)
def test_other_systems_keep_the_program_a_reading(context):
    assert not build_select_descriptions({PROGRAM: _program()}, context)


async def test_the_active_can_program_is_sent_once_and_read_back(hass):
    gateway = ContractGateway(_program(), _bus())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    assert coordinator.control_context().bus == "CAN"
    await coordinator.async_write_control(
        PROGRAM, "B", legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY
    )
    assert gateway.write_count("PUT", PROGRAM) == 1
    assert gateway.state[PROGRAM].value == "B"
    assert gateway.read_back_count(PROGRAM) >= 1
    assert coordinator.resources[PROGRAM].value == "B"
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            PROGRAM, "C", legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY
        )
    assert gateway.write_count("PUT", PROGRAM) == 1


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_a_failed_program_change_sends_once_and_keeps_the_reading(hass, failure):
    gateway = ContractGateway(_program(), _bus())
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(failure)
    expected = (
        WriteRefused
        if isinstance(failure, int) and failure in REFUSED_STATUSES
        else RateLimited
        if failure == RATE_LIMIT_STATUS
        else WriteNotConfirmed
    )
    with pytest.raises(expected):
        await coordinator.async_write_control(
            PROGRAM, "B", legacy.CAN_ACTIVE_DHW_PROGRAM_POLICY
        )
    assert gateway.write_count("PUT", PROGRAM) == 1
    assert coordinator.resources[PROGRAM].value == "A"


# --- L-12: the release of time program B ----------------------------------------

RELEASE = "/heatingCircuits/hc1/switchPrograms/enableB"
ACTIVE = "/heatingCircuits/hc1/activeSwitchProgram"


def _release(value="off", options=("on", "off"), *, writable=1):
    item = {"id": RELEASE, "type": "stringValue", "value": value, "writeable": writable}
    if options is not None:
        item["allowedValues"] = list(options)
    return parse_resource(item)


def _active():
    return parse_resource(
        {
            "id": ACTIVE,
            "type": "stringValue",
            "value": "A",
            "writeable": 0,
            "allowedValues": ["A", "B"],
        }
    )


def test_the_program_b_release_is_a_disabled_configuration_selection():
    resources = {RELEASE: _release(), ACTIVE: _active()}
    selects = {
        item.resource_path: item for item in build_select_descriptions(resources)
    }
    select = selects[RELEASE]
    assert select.write_policy is extra.PROGRAM_B_RELEASE_POLICY
    assert select.translation_key == "heating_circuit_program_b_release"
    assert select.options == ["on", "off"]
    assert select.entity_registry_enabled_default is False
    assert select.entity_category is EntityCategory.CONFIG
    assert control_category(RELEASE) is EntityCategory.CONFIG


def test_the_release_keeps_the_advertised_values():
    resources = {RELEASE: _release("true", ("false", "true", ""))}
    (select,) = build_select_descriptions(resources)
    assert select.options == ["true", "false"]


@pytest.mark.parametrize(
    "resource",
    [
        _release(options=("on",)),
        _release(options=None),
        _release(options=()),
        _release(writable=0),
    ],
    ids=["one value", "no list", "empty list", "read only"],
)
def test_no_release_selection_without_two_advertised_values(resource):
    assert not build_select_descriptions({RELEASE: resource})


def test_a_changed_release_reads_the_active_program_again():
    assert after_write_paths(RELEASE) == (ACTIVE,)
    assert after_write_paths("/heatingCircuits/hc12/switchPrograms/enableB") == (
        "/heatingCircuits/hc12/activeSwitchProgram",
    )
    assert after_write_paths("/heatingCircuits/hc1/switchPrograms/enableA") == ()


async def test_the_release_is_written_once_and_only_with_an_advertised_value(hass):
    coordinator = coordinator_for(hass, {RELEASE: _release(), ACTIVE: _active()})
    cloud = Cloud(coordinator)
    entity = select_entity(hass, coordinator, RELEASE)
    assert entity.current_option == "off"
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("true")
    assert cloud.puts == []
    await entity.async_select_option("on")
    assert cloud.puts == [(RELEASE, "on")]
    assert entity.current_option == "on"


def _control_type(value="ISRC"):
    return parse_resource(
        {
            "id": "/heatingCircuits/hc1/controlType",
            "type": "stringValue",
            "value": value,
            "writeable": 0,
        }
    )


def test_the_release_is_guarded_like_the_other_circuit_settings():
    """Not on a room controller, not before the room controller check, not
    while a room controller runs the circuit, not with an HMI800 HP Light."""
    from custom_components.bosch_buderus_heating.circuit_controls import (
        GENERIC_ONLY_POLICIES,
        GUARDED_POLICIES,
    )

    policy = extra.PROGRAM_B_RELEASE_POLICY
    assert policy in GENERIC_ONLY_POLICIES and policy in GUARDED_POLICIES
    release = _release()
    assert assess_control(release, GENERIC_CONTEXT).eligible
    assert (
        assess_control(release, RRC_CONTEXT).rejection_reason
        == "room_controller_contract_only"
    )
    assert (
        assess_control(release, UNCHECKED_CONTEXT).rejection_reason
        == "room_controller_check_pending"
    )
    hmi800 = assess_control(release, ControlContext(icom=True, hmi800_hp_light=True))
    assert hmi800.policy is None
    assert hmi800.rejection_reason == "hmi800_hp_light_profile"
    plant = {RELEASE: release, ACTIVE: _active()}
    assert policy.value_check(release, "on", plant) is None
    plant["/heatingCircuits/hc1/controlType"] = _control_type()
    assert policy.value_check(release, "on", plant) == "circuit_room_controller"
    plant["/heatingCircuits/hc1/controlType"] = _control_type("outdoorTemperature")
    assert policy.value_check(release, "on", plant) is None


async def test_the_release_is_not_written_while_a_room_controller_runs_the_circuit(
    hass,
):
    coordinator = coordinator_for(
        hass,
        {
            RELEASE: _release(),
            ACTIVE: _active(),
            "/heatingCircuits/hc1/controlType": _control_type("outdoorTemperature"),
        },
    )
    cloud = Cloud(coordinator)
    entity = select_entity(hass, coordinator, RELEASE)
    cloud.change("/heatingCircuits/hc1/controlType", value="ISRC")
    with pytest.raises((HomeAssistantError, ServiceValidationError)):
        await entity.async_select_option("on")
    assert cloud.puts == []
