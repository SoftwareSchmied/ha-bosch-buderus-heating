"""Hybrid settings, the fuel tank and the sign-off of the variable tariff
(R-03, R-04, L-43, R-32).

Every value is synthetic. The writes run through the real coordinator, the
real write service and ``RrcStructWrite`` on the fake gateway of the write
contract (``tests/helpers/write_contract``): read fresh, sent once, read
back; a refusal sends nothing more, an open outcome is decided by reading.
"""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    hybrid_settings,
    single_value_write,
    tank_controls,
    variable_tariff_signoff,
    write_follow_up,
)
from custom_components.bosch_buderus_heating.date import (
    ReminderDate,
)
from custom_components.bosch_buderus_heating.date import (
    descriptions as date_descriptions,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    PointTError,
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.switch import (
    BoschBuderusSwitch,
    build_switch_descriptions,
)
from custom_components.bosch_buderus_heating.variable_tariff_signoff import (
    VariableTariffSignOff,
)
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    WriteBusy,
    assess_control,
)
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    TIMEOUT,
    UNREADABLE,
    ContractGateway,
    contract_coordinator,
)

BIVALENT = hybrid_settings.BIVALENCE_PATH
REMINDER = "/heatSources/hybrid/reminderEnable"
REMINDER_DATE = "/heatSources/hybrid/reminderDate"
TARIFF = variable_tariff_signoff.PATH
TANK = "/heatSources/energyMonitoring/tankLevel"
TANK_MIN = "/heatSources/energyMonitoring/minTankLevel"
TANK_MAX = "/heatSources/energyMonitoring/maxTankLevel"
FACTOR = "/heatSources/energyMonitoring/correctionFactor"
CONSUMPTION = "/heatSources/energyMonitoring/consumption"
HS_TANK = "/heatSources/hs1/tankLevel"
HS_FACTOR = "/heatSources/hs1/correctionFactor"
TODAY = datetime(2026, 11, 20, 10, 0)


def number(path, value, *, unit="C", minimum=-10.0, maximum=10.0, step=None, **meta):
    fields = {
        "resource_type": "floatValue",
        "writable": True,
        "unit": unit,
        "minimum": minimum,
        "maximum": maximum,
        "step_size": step,
    }
    fields.update(meta)
    return Resource(
        path=path, value=value, has_value=True, metadata=ResourceMetadata(**fields)
    )


def text(path, value, *, options=(), **meta):
    fields = {
        "resource_type": "stringValue",
        "writable": True,
        "allowed_values": options,
    }
    fields.update(meta)
    return Resource(
        path=path, value=value, has_value=True, metadata=ResourceMetadata(**fields)
    )


def numbers(resources):
    return {
        item.resource_path: item
        for item in build_number_descriptions(resources, GENERIC_CONTEXT)
    }


def switches(resources):
    return {
        item.resource_path: item
        for item in build_switch_descriptions(resources, GENERIC_CONTEXT)
    }


@pytest.fixture
def today(hass, freezer):
    freezer.move_to(
        dt_util.as_utc(TODAY.replace(tzinfo=dt_util.get_default_time_zone()))
    )


# --- R-03: the bivalence point -------------------------------------------------


def test_the_bivalence_point_is_a_disabled_setting_with_the_reported_limits():
    chosen = numbers({BIVALENT: number(BIVALENT, -2.0, step=1.0)})
    item = chosen[BIVALENT]
    assert item.translation_key == "hybrid_bivalence_point"
    assert item.entity_registry_enabled_default is False
    assert item.entity_category is EntityCategory.CONFIG
    assert (item.native_min_value, item.native_max_value) == (-10.0, 10.0)
    assert item.native_step == 1.0
    assert item.native_unit_of_measurement == "°C"
    # Without an advertised step: half a degree.
    assert numbers({BIVALENT: number(BIVALENT, -2.0)})[BIVALENT].native_step == 0.5


@pytest.mark.parametrize(
    "meta",
    [
        {"minimum": None},
        {"maximum": None},
        {"writable": False},
        {"unit": "kWh"},
        {"resource_type": "stringValue"},
        {"step_size": -1.0},
    ],
    ids=["no_min", "no_max", "read_only", "other_unit", "text", "bad_step"],
)
def test_the_bivalence_point_needs_a_writable_value_with_both_limits(meta):
    assert BIVALENT not in numbers({BIVALENT: number(BIVALENT, -2.0, **meta)})


async def test_the_bivalence_point_is_written_once_and_read_back(hass):
    gateway = ContractGateway(number(BIVALENT, -2.0, step=0.5))
    coordinator = contract_coordinator(hass, gateway)
    (description,) = build_number_descriptions(coordinator.resources)
    entity = BoschBuderusNumber(coordinator, description)
    entity.hass = hass
    await entity.async_set_native_value(-4.5)
    assert [(item.path, item.value) for item in gateway.sent] == [(BIVALENT, -4.5)]
    assert gateway.read_back_count(BIVALENT) >= 1
    with pytest.raises(ServiceValidationError):
        await entity.async_set_native_value(11.0)  # beyond the limit
    assert gateway.write_count() == 1


# --- L-43: the fuel tank -------------------------------------------------------


def tank_plant(**meta):
    return {
        TANK: number(TANK, 800.0, unit="kWh", minimum=0.0, maximum=5000.0, **meta),
        TANK_MIN: number(TANK_MIN, 50.0, unit="kWh", minimum=0.0, maximum=5000.0),
        TANK_MAX: number(TANK_MAX, 3000.0, unit="kWh", minimum=0.0, maximum=5000.0),
        FACTOR: number(FACTOR, 1.0, unit="other", minimum=0.5, maximum=2.0),
        CONSUMPTION: number(
            CONSUMPTION, 120.0, unit="kWh", minimum=0.0, maximum=99999.0
        ),
        HS_TANK: number(HS_TANK, 700.0, unit="kWh", minimum=0.0, maximum=5000.0),
        HS_FACTOR: number(HS_FACTOR, 1.1, unit="other", minimum=0.5, maximum=2.0),
    }


def test_the_tank_values_are_disabled_settings_with_the_reported_limits():
    chosen = numbers(tank_plant())
    assert set(chosen) == {
        TANK,
        TANK_MIN,
        TANK_MAX,
        FACTOR,
        CONSUMPTION,
        HS_TANK,
        HS_FACTOR,
    }
    for path, item in chosen.items():
        assert item.entity_registry_enabled_default is False
        assert item.entity_category is EntityCategory.CONFIG
        assert item.translation_key == tank_controls.number_key(path)
        assert item.device_class is None
    assert chosen[TANK].native_unit_of_measurement == "kWh"
    assert chosen[TANK].native_step == 0.1
    assert chosen[FACTOR].native_unit_of_measurement is None
    assert chosen[FACTOR].native_step == 0.01
    assert (chosen[FACTOR].native_min_value, chosen[FACTOR].native_max_value) == (
        0.5,
        2.0,
    )
    assert chosen[HS_TANK].translation_key == "fuel_tank_level"
    assert tank_controls.number_key("/heatSources/hs1/consumption") is None
    assert not tank_controls.is_tank_path("/heatSources/energyMonitoring/startDateTime")


@pytest.mark.parametrize(
    ("path", "meta"),
    [
        (TANK, {"minimum": None}),
        (TANK, {"writable": False}),
        (TANK, {"unit": "l"}),
        (FACTOR, {"unit": "kWh"}),
        (FACTOR, {"maximum": None}),
    ],
    ids=["no_min", "read_only", "litres", "factor_with_unit", "factor_no_max"],
)
def test_a_tank_value_without_a_clear_contract_stays_a_reading(path, meta):
    resources = tank_plant()
    resources[path] = number(
        path,
        resources[path].value,
        **{
            "unit": resources[path].metadata.unit,
            "minimum": resources[path].metadata.minimum,
            "maximum": resources[path].metadata.maximum,
            **meta,
        },
    )
    assert path not in numbers(resources)
    assert not assess_control(resources[path], GENERIC_CONTEXT).eligible


async def test_the_tank_level_is_written_once_and_read_back(hass):
    gateway = ContractGateway(*tank_plant().values())
    coordinator = contract_coordinator(hass, gateway)
    description = numbers(coordinator.resources)[TANK]
    entity = BoschBuderusNumber(coordinator, description)
    entity.hass = hass
    await entity.async_set_native_value(2500.0)
    assert [(item.path, item.value) for item in gateway.sent] == [(TANK, 2500.0)]


# --- R-04: the energy price reminder -------------------------------------------


def reminder_plant(enable="off", day="0000-00-00", *, options=("on", "off")):
    return (text(REMINDER, enable, options=options), text(REMINDER_DATE, day))


def test_the_reminder_switch_and_date_are_disabled_settings():
    chosen = switches({item.path: item for item in reminder_plant()})
    switch = chosen[REMINDER]
    assert switch.translation_key == "hybrid_price_reminder"
    assert switch.entity_registry_enabled_default is False
    assert switch.entity_category is EntityCategory.CONFIG
    assert (switch.on_value, switch.off_value) == ("on", "off")
    (day,) = date_descriptions({REMINDER_DATE: text(REMINDER_DATE, "2026-12-01")})
    assert day.translation_key == "hybrid_price_reminder_date"
    assert day.entity_registry_enabled_default is False
    assert day.entity_category is EntityCategory.CONFIG


@pytest.mark.parametrize(
    "resource",
    [
        text(REMINDER, "off", options=("on", "off", "true")),
        text(REMINDER, "off", options=("on",)),
        text(REMINDER, "off", options=("on", "off"), writable=False),
        text(REMINDER, "off", options=()),
    ],
    ids=["extra_option", "one_option", "read_only", "no_options"],
)
def test_the_reminder_switch_needs_exactly_on_and_off(resource):
    assert REMINDER not in switches({REMINDER: resource})


@pytest.mark.parametrize(
    "resource",
    [
        None,
        text(REMINDER_DATE, "2026-12-01", writable=False),
        number(REMINDER_DATE, 3.0),
    ],
    ids=["missing", "read_only", "number"],
)
def test_the_reminder_date_needs_a_writable_text(resource):
    resources = {} if resource is None else {REMINDER_DATE: resource}
    assert date_descriptions(resources) == ()


def test_the_reminder_dates_are_read_like_the_app():
    read = hybrid_settings.reminder_date
    assert read("2026-12-01") == date(2026, 12, 1)
    assert read(" 2026-12-01 ") == date(2026, 12, 1)
    for value in ("0000-00-00", "", None, 5, "2026-13-01", "01.12.2026", "2026-2-1"):
        assert read(value) is None
    today = date(2026, 11, 20)
    assert (
        hybrid_settings.date_refusal(today, today) == "hybrid_reminder_date_too_early"
    )
    assert hybrid_settings.date_refusal(date(2026, 11, 21), today) is None
    refusal = hybrid_settings.switch_on_refusal
    assert refusal(None, today) == "hybrid_reminder_date_required"
    assert refusal(text(REMINDER_DATE, "2026-11-20"), today) == (
        "hybrid_reminder_date_required"
    )
    assert refusal(text(REMINDER_DATE, "2026-11-21"), today) is None
    assert write_follow_up.after_write_paths(REMINDER) == (REMINDER_DATE,)
    assert hybrid_settings.FOLLOW_UP[REMINDER_DATE] == (REMINDER,)


def _switch(hass, coordinator):
    description = switches(coordinator.resources)[REMINDER]
    entity = BoschBuderusSwitch(coordinator, description)
    entity.hass = hass
    return entity


def _date(hass, coordinator):
    (description,) = date_descriptions(coordinator.resources)
    entity = ReminderDate(coordinator, description)
    entity.hass = hass
    return entity


@pytest.mark.usefixtures("today")
async def test_switching_on_needs_a_date_of_tomorrow_or_later(hass):
    gateway = ContractGateway(*reminder_plant(day="2026-11-20"))
    coordinator = contract_coordinator(hass, gateway)
    entity = _switch(hass, coordinator)
    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_turn_on()
    assert caught.value.translation_key == "hybrid_reminder_date_required"
    assert gateway.sent == []


@pytest.mark.usefixtures("today")
async def test_the_date_first_then_the_switch_like_the_app(hass):
    gateway = ContractGateway(*reminder_plant())
    coordinator = contract_coordinator(hass, gateway)
    day = _date(hass, coordinator)
    assert day.native_value is None and day.available
    with pytest.raises(ServiceValidationError) as caught:
        await day.async_set_value(date(2026, 11, 20))
    assert caught.value.translation_key == "hybrid_reminder_date_too_early"
    assert gateway.sent == []
    await day.async_set_value(date(2026, 12, 1))
    assert [(item.path, item.value) for item in gateway.sent] == [
        (REMINDER_DATE, "2026-12-01")
    ]
    # Read back, then the switch is read again.
    assert gateway.read_back_count(REMINDER_DATE) >= 1
    assert gateway.read_back_count(REMINDER) >= 1
    assert day.native_value == date(2026, 12, 1)
    await _switch(hass, coordinator).async_turn_on()
    assert [(item.path, item.value) for item in gateway.sent][-1] == (REMINDER, "on")
    # Switching off is always possible, also without a date.
    gateway.state[REMINDER_DATE] = text(REMINDER_DATE, "0000-00-00")
    await coordinator.async_refresh()
    await _switch(hass, coordinator).async_turn_off()
    assert [(item.path, item.value) for item in gateway.sent][-1] == (REMINDER, "off")


@pytest.mark.usefixtures("today")
async def test_a_date_changed_on_the_gateway_is_not_overwritten(hass):
    gateway = ContractGateway(*reminder_plant(day="2026-12-01"))
    coordinator = contract_coordinator(hass, gateway)
    gateway.state[REMINDER_DATE] = text(REMINDER_DATE, "2026-12-24")
    with pytest.raises(ServiceValidationError) as caught:
        await _date(hass, coordinator).async_set_value(date(2027, 1, 5))
    assert caught.value.translation_key == "write_validation_failed"
    assert gateway.sent == []


FAILURES = [
    # (failure, applied, read-back, error key or None for success)
    (403, False, None, "write_refused"),
    (404, False, None, "write_refused"),
    (412, False, None, "write_refused_precondition"),
    (429, False, None, "write_rate_limited"),
    (500, False, None, "write_not_confirmed"),
    (500, True, None, None),
    (TIMEOUT, True, None, None),
    (TIMEOUT, False, None, "write_not_confirmed"),
    (None, False, DEVIATING, "write_not_confirmed"),
    (None, False, MISSING, "write_not_confirmed"),
]
FAILURE_IDS = [
    "403",
    "404",
    "412",
    "429",
    "500",
    "500_applied",
    "timeout_applied",
    "timeout",
    "deviating",
    "read_back_fails",
]


def _plan(gateway, failure, applied, read_back):
    if failure is not None:
        gateway.fail_next_write(failure, applied=applied)
    if read_back is not None:
        gateway.read_back(read_back)


def _sent_once(gateway, failure):
    assert gateway.write_count() == 1
    if failure in (403, 404, 412, 429):
        assert gateway.read_backs == []  # refused: nothing read back


@pytest.mark.usefixtures("today")
@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_date_write_failure_paths(hass, failure, applied, read_back, key):
    gateway = ContractGateway(*reminder_plant())
    coordinator = contract_coordinator(hass, gateway)
    _plan(gateway, failure, applied, read_back)
    day = _date(hass, coordinator)
    if key is None:
        await day.async_set_value(date(2026, 12, 1))
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await day.async_set_value(date(2026, 12, 1))
        assert caught.value.translation_key == key
    _sent_once(gateway, failure)


@pytest.mark.usefixtures("today")
@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_reminder_switch_failure_paths(
    hass, failure, applied, read_back, key
):
    gateway = ContractGateway(*reminder_plant(day="2026-12-01"))
    coordinator = contract_coordinator(hass, gateway)
    _plan(gateway, failure, applied, read_back)
    entity = _switch(hass, coordinator)
    if key is None:
        await entity.async_turn_on()
    else:
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_on()
    _sent_once(gateway, failure)


# --- R-32: the sign-off of the variable tariff ---------------------------------


def test_the_sign_off_is_a_disabled_button_for_a_writable_tariff():
    (description,) = variable_tariff_signoff.descriptions({TARIFF: text(TARIFF, "T42")})
    assert description.translation_key == "variable_tariff_sign_off"
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.CONFIG
    for resource in (
        None,
        text(TARIFF, "T42", writable=False),
        number(TARIFF, 4.0),
    ):
        resources = {} if resource is None else {TARIFF: resource}
        assert variable_tariff_signoff.descriptions(resources) == ()
    assert variable_tariff_signoff.offered(text(TARIFF, "T42"))
    assert not variable_tariff_signoff.offered(text(TARIFF, " "))
    assert not variable_tariff_signoff.offered(None)


def _button(hass, coordinator):
    (description,) = variable_tariff_signoff.descriptions(coordinator.resources)
    entity = VariableTariffSignOff(coordinator, description)
    entity.hass = hass
    return entity


async def test_one_press_signs_off_once_and_reads_back(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _button(hass, coordinator)
    assert (
        entity.unique_id
        == f"{gateway.gateway_id}:system:variableTariff:tariffId:sign_off"
    )
    assert entity.available
    await entity.async_press()
    assert [(item.path, item.value) for item in gateway.sent] == [(TARIFF, "")]
    assert gateway.read_back_count(TARIFF) >= 1
    # Signed off: nothing more to press.
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_press()
    assert gateway.write_count() == 1


async def test_a_conflict_answer_counts_as_taken(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(409, applied=True)
    await _button(hass, coordinator).async_press()
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARIFF) >= 1


async def test_a_conflict_that_changed_nothing_is_not_confirmed(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(409, applied=False)
    with pytest.raises(HomeAssistantError) as caught:
        await _button(hass, coordinator).async_press()
    assert caught.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_sign_off_failure_paths(hass, failure, applied, read_back, key):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    _plan(gateway, failure, applied, read_back)
    entity = _button(hass, coordinator)
    if key is None:
        await entity.async_press()
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_press()
        assert caught.value.translation_key == key
    _sent_once(gateway, failure)


async def test_the_sign_off_never_sends_while_the_cloud_is_down(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    coordinator.last_update_success = False
    entity = _button(hass, coordinator)
    assert not entity.available
    assert gateway.sent == []


# --- The single write itself: open answers, follow-up reads, error names --------


async def test_an_unreadable_answer_is_decided_by_reading_back(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(UNREADABLE, applied=True)
    await _button(hass, coordinator).async_press()
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARIFF) >= 1


async def test_a_failed_follow_up_read_keeps_the_write_confirmed(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    await single_value_write.async_write_single_value(
        coordinator,
        coordinator.resources[TARIFF],
        "",
        lambda reading: reading.value == "",
        follow_up=("/system/unknownFollowUp",),
    )
    assert gateway.write_count() == 1


async def test_a_value_changed_on_the_gateway_is_not_written(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    expected = text(TARIFF, "T7")
    with pytest.raises(ServiceValidationError) as caught:
        await single_value_write.async_write_single_value(
            coordinator, expected, "", lambda reading: reading.value == ""
        )
    assert caught.value.translation_key == "write_validation_failed"
    assert gateway.write_count() == 0


async def test_a_cloud_that_cannot_be_used_sends_nothing(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    down = HomeAssistantError("cloud down")
    with (
        patch.object(single_value_write, "cloud_down_error", return_value=down),
        pytest.raises(HomeAssistantError) as caught,
    ):
        await _button(hass, coordinator).async_press()
    assert caught.value is down
    assert gateway.write_count() == 0


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (WriteValidationError("changed"), "write_validation_failed"),
        (WriteBusy("busy"), "write_busy"),
        (AuthenticationError("sign-in"), "write_authentication_failed"),
        (PointTError("other"), "write_failed"),
    ],
    ids=["validation", "busy", "authentication", "other"],
)
async def test_the_errors_of_the_operation_keep_their_names(hass, error, key):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    with (
        patch.object(
            coordinator, "async_run_rrc_operation", AsyncMock(side_effect=error)
        ),
        pytest.raises(HomeAssistantError) as caught,
    ):
        await _button(hass, coordinator).async_press()
    assert caught.value.translation_key == key
    assert gateway.write_count() == 0


async def test_a_validation_error_while_the_cloud_is_down_names_the_cloud(hass):
    gateway = ContractGateway(text(TARIFF, "T42"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    down = HomeAssistantError("cloud down")
    calls = iter((None, down))
    with (
        patch.object(
            single_value_write, "cloud_down_error", side_effect=lambda _c: next(calls)
        ),
        patch.object(
            coordinator,
            "async_run_rrc_operation",
            AsyncMock(side_effect=WriteValidationError("changed")),
        ),
        pytest.raises(HomeAssistantError) as caught,
    ):
        await _button(hass, coordinator).async_press()
    assert caught.value is down
