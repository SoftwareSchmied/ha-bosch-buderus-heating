"""I2: iCom safeguards; holiday pre-check, component rules, units, climate.

No system with a HMI800 HP Light or with token 16 has been observed; the
component rules are expected, untested on a real device.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import legacy_holiday_writes
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.diagnostics import _gateway_diagnostics
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.holiday_writes import (
    holiday_resources_from_snapshots,
)
from custom_components.bosch_buderus_heating.holidays import (
    icom_write_configuration,
    icom_write_values,
    parse_holiday_write_configuration,
)
from custom_components.bosch_buderus_heating.icom_diagnostics import BUS_HINT
from custom_components.bosch_buderus_heating.legacy_holidays import (
    SYSTEM_INFO_PATH,
    icom_components,
    icom_temperature,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    PointTError,
    Resource,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.models import ResourceMetadata
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.write_contract import TIMEOUT, write_error
from tests.test_dynamic_controls import snapshots
from tests.test_legacy_holidays import FREE, RESOURCES, SLOT, environment, wire

__all__ = ["environment"]


def _info(*items: dict[str, object]) -> Resource:
    return parse_resource(
        {"id": SYSTEM_INFO_PATH, "type": "systeminfo", "values": list(items)}
    )


HMI800 = _info(
    {"Id": "189", "Tok": "1", "ProductSerialNumber": "private-serial"},
    {"Id": "240", "Tok": "9", "ProductName": "private-name"},
)
TOKEN_16 = _info({"Id": "189", "Tok": "16"}, {"Id": "7", "Tok": "25"})


def _with_info(environment, info: Resource) -> dict[str, Resource]:
    state = wire(environment)
    coordinator, _client, _ = environment
    state[SYSTEM_INFO_PATH] = info
    coordinator.resources[SYSTEM_INFO_PATH] = info
    coordinator.data = snapshots(*state.values())
    return state


def test_components_keep_only_bounded_type_numbers() -> None:
    components = icom_components(
        _info(
            {"Id": "240", "Tok": "5", "ProductSerialNumber": "private"},
            {"Id": 189, "Tok": 1},
            {"Id": True, "Tok": "1"},
            {"Id": "not-a-number", "Tok": "2"},
            {"Id": "16", "Tok": "x" * 8},
            "not an object",
        )
    )
    assert components.items == (("240", "5"), ("189", "1"), ("16", None))
    # S-21: type 240 counts only with token 9, or without a token.
    assert not components.hmi800_hp_light
    assert not components.hidden_circuits
    assert icom_components(_info({"Id": "240", "Tok": "9"})).hmi800_hp_light
    assert icom_components(_info({"Id": "240"})).hmi800_hp_light
    assert icom_components(_info({"Id": "240", "Tok": "x" * 8})).hmi800_hp_light
    assert not icom_components(_info({"Id": "189", "Tok": "9"})).hmi800_hp_light
    other = Resource(path="/heatSources/info", values=({"Id": "240", "Tok": "1"},))
    assert not icom_components(other).items
    assert not icom_components(None).hmi800_hp_light


def test_token_16_hides_only_the_circuits_of_tokens_24_to_27() -> None:
    components = icom_components(
        _info(
            {"Tok": "16", "Id": "1"}, {"Tok": "24", "Id": "2"}, {"Tok": "27", "Id": "3"}
        )
    )
    assert components.hidden_circuits == {"hc1", "hc4"}
    assert not icom_components(_info({"Tok": "24", "Id": "2"})).hidden_circuits


def test_hmi800_changes_the_dates_of_a_holiday_only() -> None:
    """P08.9: no circuits, modes, hot water or fixed temperature to choose;
    the slot keeps what it has, also no circuits at all (U-19 q2)."""
    plain = icom_write_configuration(RESOURCES, SLOT)
    resources = {**RESOURCES, SYSTEM_INFO_PATH: HMI800}
    rule = icom_write_configuration(resources, SLOT)
    assert plain is not None and rule is not None
    assert plain.heating_modes == ("OFF", "FIX_TEMPERATURE", "ECO")
    assert not plain.dates_only and rule.dates_only
    assert rule.heating_modes == rule.dhw_modes == ()
    assert rule.fix_temperature_min is None and rule.fix_temperature_max is None
    assert rule.assigned_to == ("hc2", "dhw1")
    assert (rule.heating_mode, rule.dhw_mode) == ("FIX_TEMPERATURE", "OFF")
    assert rule.can_delete
    # A free slot without circuits takes a new holiday with its dates only,
    # without the modes of a new holiday (P08.2).
    free = parse_holiday_write_configuration(resources)
    assert free is not None and free.source_path == FREE
    assert free.assigned_to == () and free.dates_only
    assert (free.heating_mode, free.dhw_mode) == ("FIX_TEMPERATURE", "OFF")


def _unreadable(state: dict[str, Resource]) -> None:
    """Modes and circuits of hm2 that cannot be read; the dates can."""
    for field, value in (("hcMode", 7), ("dhwMode", ""), ("assignedTo", None)):
        path = f"{SLOT}/{field}"
        state[path] = replace(state[path], value=value, has_value=True, values=())


def test_hmi800_offers_no_change_of_a_date_it_reports_not_writable() -> None:
    """P08.9: only the dates are changed, so a start date the gateway reports
    as not writable leaves nothing to change; a writable one does."""
    path = f"{SLOT}/startStop"
    start = RESOURCES[path]
    assert start.metadata.writable
    resources = {**RESOURCES, SYSTEM_INFO_PATH: HMI800}
    assert icom_write_configuration(resources, SLOT) is not None
    resources[path] = replace(start, metadata=replace(start.metadata, writable=False))
    assert icom_write_configuration(resources, SLOT) is None


@pytest.mark.parametrize("hmi800", [True, False])
def test_unreadable_settings_lock_the_dates_only_without_the_hmi800(hmi800) -> None:
    resources = dict(RESOURCES)
    _unreadable(resources)
    if hmi800:
        resources[SYSTEM_INFO_PATH] = HMI800
    configuration = icom_write_configuration(resources, SLOT)
    assert (configuration is not None) is hmi800
    if hmi800:
        assert configuration.assigned_to == ()
        assert configuration.heating_mode is None


def test_token_16_removes_new_circuits_but_keeps_an_assigned_one() -> None:
    resources = {
        **RESOURCES,
        SYSTEM_INFO_PATH: _info({"Id": "1", "Tok": "16"}, {"Id": "2", "Tok": "25"}),
    }
    free = icom_write_configuration(resources, FREE)
    assigned = icom_write_configuration(resources, SLOT)
    assert free is not None and free.assigned_to == ("dhw1",)
    assert assigned is not None and assigned.assigned_to == ("hc2", "dhw1")


def test_component_list_reaches_the_holiday_rules_from_the_snapshots() -> None:
    resources = holiday_resources_from_snapshots(snapshots(*RESOURCES.values(), HMI800))
    assert resources[SYSTEM_INFO_PATH] == HMI800


@pytest.mark.parametrize(
    ("unit", "accepted"),
    [
        ("C", True),
        ("°C", True),
        ("degC", True),
        ("ºC", True),
        ("Celsius", True),
        ("F", False),
        ("Fahrenheit", False),
        ("K", False),
        (None, False),
    ],
)
def test_fix_temperature_accepts_every_spelling_of_degrees_celsius(
    unit, accepted
) -> None:
    resource = Resource(
        path=f"{SLOT}/fixTemperature",
        value=17.5,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )
    assert (icom_temperature(resource) == 17.5) is accepted


@pytest.mark.parametrize(
    "changes",
    [
        {"heating_mode": "ECO"},
        {"assigned_to": ("hc2",)},
        {"dhw_mode": "LOW"},
        {"fix_temperature": 18.0},
        {"dhw_mode": "LOW", "end_date": "2030-10-30"},
    ],
)
async def test_hmi800_change_of_any_setting_sends_nothing(environment, changes) -> None:
    """P08.9: even a manipulated form never sends more than the dates."""
    state = _with_info(environment, HMI800)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    with pytest.raises(WriteValidationError):
        await coordinator.async_update_holiday(
            2, replace(baseline, **changes), expected=baseline
        )
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


@pytest.mark.parametrize("readable", [True, False])
async def test_hmi800_changes_the_dates_with_one_put(environment, readable) -> None:
    """P08.9 (U-19 q2): exactly one PUT of startStop, confirmed by reading,
    also when modes and circuits of the slot cannot be read."""
    state = _with_info(environment, HMI800)
    coordinator, client, _ = environment
    if not readable:
        _unreadable(state)
        coordinator.data = snapshots(*state.values())
    baseline = icom_write_values(state, SLOT)
    await coordinator.async_update_holiday(
        2, replace(baseline, end_date="2030-10-30"), expected=baseline
    )
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", f"{SLOT}/startStop", "2030-10-26/2030-10-30"
    )
    client.put_icom_holiday_assignments.assert_not_awaited()
    assert coordinator.data[f"{SLOT}/startStop"].resource.value == (
        "2030-10-26/2030-10-30"
    )


@pytest.mark.parametrize("failure", [TIMEOUT, 412, 503])
async def test_hmi800_dates_follow_the_write_contract(environment, failure) -> None:
    """P08.9 through the real write: one PUT of startStop; a lost answer is
    settled by reading back, a refusal stops; never a second PUT."""
    state = _with_info(environment, HMI800)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    original = client.put_resource_value.side_effect
    applied = failure != 412

    async def answer(gateway, path, value):
        if applied:
            await original(gateway, path, value)
        raise write_error(failure, path)

    client.put_resource_value.side_effect = answer
    change = replace(baseline, end_date="2030-10-30")
    if applied:
        await coordinator.async_update_holiday(2, change, expected=baseline)
        assert state[f"{SLOT}/startStop"].value == "2030-10-26/2030-10-30"
    else:
        with pytest.raises(PointTError):
            await coordinator.async_update_holiday(2, change, expected=baseline)
        assert state[f"{SLOT}/startStop"].value == "2030-10-26/2030-10-28"
    client.put_resource_value.assert_awaited_once()
    client.put_icom_holiday_assignments.assert_not_awaited()


async def test_hmi800_new_holiday_sends_its_dates_only(environment) -> None:
    """P08.2/P08.9: no mode PUT for a new holiday, also from the calendar."""
    from datetime import date

    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )

    _with_info(environment, HMI800)
    coordinator, client, _ = environment
    calendar = BoschBuderusHolidayCalendar(coordinator)
    await calendar.async_create_event(
        dtstart=date(2030, 11, 1), dtend=date(2030, 11, 4), summary="Away"
    )
    client.put_resource_value.assert_awaited_once_with(
        "synthetic-gateway", f"{FREE}/startStop", "2030-11-01/2030-11-03"
    )
    client.put_icom_holiday_assignments.assert_not_awaited()


@pytest.mark.parametrize("circuits", [("hc2", "dhw1"), ()])
async def test_hmi800_dialog_shows_the_dates_only(
    hass: HomeAssistant, enable_custom_integrations, circuits
) -> None:
    from tests.test_config_flow import _holiday_form_input, _start_holiday_options
    from tests.test_legacy_holidays import flow_entry

    resources = {**RESOURCES, SYSTEM_INFO_PATH: HMI800}
    path = f"{SLOT}/assignedTo"
    resources[path] = replace(resources[path], values=circuits)
    entry, coordinator = flow_entry(hass, resources)
    coordinator.async_update_holiday = AsyncMock()
    result = await _start_holiday_options(hass, entry)
    options = next(iter(result["data_schema"].schema.values())).config["options"]
    existing = next(
        option["value"]
        for option in options
        if option["value"] not in ("create", "back")
        and not option["value"].startswith("mode:")
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_period": existing}
    )
    fields = {marker.schema for marker in result["data_schema"].schema}
    # The dates, the deletion and the way back to the holiday list.
    assert fields == {"holiday_start", "holiday_end", "holiday_delete", "back"}
    draft = _holiday_form_input(result)
    draft.update(holiday_start="2030-10-26", holiday_end="2030-10-31")
    result = await hass.config_entries.options.async_configure(result["flow_id"], draft)
    holiday_id, values = coordinator.async_update_holiday.await_args.args
    expected = coordinator.async_update_holiday.await_args.kwargs["expected"]
    # The end is the last holiday day, as entered (PR #149).
    assert holiday_id == 2 and values.end_date == "2030-10-31"
    assert replace(values, end_date=expected.end_date) == expected
    assert values.assigned_to == circuits


async def test_hmi800_rule_also_holds_in_the_transaction_itself(environment) -> None:
    """Even an unrestricted choice never writes hcMode with a HMI800 HP Light."""
    state = _with_info(environment, HMI800)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)

    def unrestricted(resources, source_path, **options):
        plain = {k: v for k, v in resources.items() if k != SYSTEM_INFO_PATH}
        return icom_write_configuration(plain, source_path, **options)

    for changes in ({"heating_mode": "ECO"}, {"dhw_mode": "LOW"}):
        with (
            patch.object(
                legacy_holiday_writes, "icom_write_configuration", unrestricted
            ),
            pytest.raises(WriteValidationError, match="keeps the holiday"),
        ):
            await coordinator.async_update_holiday(
                2, replace(baseline, **changes), expected=baseline
            )
    client.put_resource_value.assert_not_awaited()


async def test_hmi800_dates_only_rule_holds_without_the_value_rules(
    environment,
) -> None:
    """P08.9: the transaction itself keeps every other field, even when the
    general value checks let a change pass."""
    state = _with_info(environment, HMI800)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    with (
        patch.object(
            legacy_holiday_writes, "validate_holiday_values", lambda *_a, **_k: None
        ),
        pytest.raises(WriteValidationError, match="keeps the holiday"),
    ):
        await coordinator.async_update_holiday(
            2,
            replace(baseline, dhw_mode="LOW", end_date="2030-10-30"),
            expected=baseline,
        )
    client.put_resource_value.assert_not_awaited()


async def test_read_only_field_is_found_before_the_first_put(environment) -> None:
    """I2: no dhwMode is sent when a later field of the change is read-only."""
    state = wire(environment)
    coordinator, client, _ = environment
    hc_mode = f"{SLOT}/hcMode"
    state[hc_mode] = replace(
        state[hc_mode], metadata=replace(state[hc_mode].metadata, writable=False)
    )
    coordinator.data = snapshots(*state.values())
    baseline = icom_write_values(state, SLOT)

    def offered(resources, source_path, **options):
        # A choice offered for a field that the slot reports as read-only.
        writable = {
            path: replace(item, metadata=replace(item.metadata, writable=True))
            for path, item in resources.items()
        }
        return icom_write_configuration(writable, source_path, **options)

    with (
        patch.object(legacy_holiday_writes, "icom_write_configuration", offered),
        pytest.raises(WriteValidationError, match="not writable"),
    ):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW", heating_mode="ECO"), expected=baseline
        )
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()


async def test_flag_withdrawn_by_a_read_back_still_stops_the_next_step(
    environment,
) -> None:
    state = wire(environment)
    coordinator, client, _ = environment
    baseline = icom_write_values(state, SLOT)
    original = client.put_resource_value.side_effect

    async def put(gateway, path, value):
        await original(gateway, path, value)
        hc_mode = f"{SLOT}/hcMode"
        state[hc_mode] = replace(
            state[hc_mode], metadata=replace(state[hc_mode].metadata, writable=False)
        )

    client.put_resource_value.side_effect = put
    # The read-back sees the other field changed: a conflict ends it at once.
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_update_holiday(
            2, replace(baseline, dhw_mode="LOW", heating_mode="ECO"), expected=baseline
        )
    assert client.put_resource_value.await_count == 1


def _icom_coordinator(
    hass: HomeAssistant, device_type: str, *resources: Resource
) -> BoschBuderusDataUpdateCoordinator:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("private-gateway", device_type=device_type), entry
    )
    coordinator.resources = {item.path: item for item in resources}
    coordinator.data = snapshots(*resources)
    return coordinator


@pytest.mark.parametrize(
    ("bus", "shown", "hint"),
    [
        ("EMS2_0", "EMS2_0", None),
        ("CAN", "CAN", BUS_HINT),
        ("EMS1_0", "EMS1_0", BUS_HINT),
        ("No_Bus", "No_Bus", BUS_HINT),
        ("MODBUS", "MODBUS", None),
        # Read like the rest of the integration reads the bus
        # (``device_family.bus_of``): case and separators do not matter.
        ("can", "CAN", BUS_HINT),
        ("EMS2-0", "EMS2_0", None),
        (" ems1 0 ", "EMS1_0", BUS_HINT),
        ("no bus", "No_Bus", BUS_HINT),
        ("private-value", "other", None),
    ],
)
def test_icom_diagnostics_show_components_bus_and_profile(
    hass: HomeAssistant, bus, shown, hint
) -> None:
    bus_resource = Resource(path="/system/bus", value=bus, has_value=True)
    coordinator = _icom_coordinator(hass, "icom", HMI800, bus_resource)
    report = _gateway_diagnostics(1, coordinator)["icom"]
    assert report["system_components"] == [
        {"id": "189", "token": "1"},
        {"id": "240", "token": "9"},
    ]
    assert report["bus"] == shown
    assert report["bus_hint"] == hint
    assert report["holiday_rules"] == {
        "status": "expected_untested",
        "hmi800_hp_light": True,
        "hidden_circuits": [],
    }
    profile = report["load_profile"]
    assert profile["bulk_size"] == 30
    assert profile["read_back_delays"] == [1.0, 2.0, 3.0, 4.0]
    assert profile["circuit_pause_minutes"] == [5, 10, 20, 30]
    rendered = repr(report)
    for private in ("private-serial", "private-name", "private-value"):
        assert private not in rendered


@pytest.mark.parametrize("bus", [["EMS1_0"], {"bus": "CAN"}, 3])
def test_icom_diagnostics_survive_a_bus_that_is_no_string(
    hass: HomeAssistant, bus
) -> None:
    bus_resource = Resource(path="/system/bus", value=bus, has_value=True)
    coordinator = _icom_coordinator(hass, "icom", HMI800, bus_resource)
    report = _gateway_diagnostics(1, coordinator)["icom"]
    assert report["bus"] == "other"
    assert report["bus_hint"] is None


def test_icom_diagnostics_without_a_bus_reading(hass: HomeAssistant) -> None:
    coordinator = _icom_coordinator(hass, "icom", HMI800)
    report = _gateway_diagnostics(1, coordinator)["icom"]
    assert report["bus"] is None
    assert report["bus_hint"] is None


def test_the_bus_hint_names_no_app() -> None:
    assert "app" not in BUS_HINT.split("_")
    assert BUS_HINT == "bus_possibly_unsupported_reported_values_only"


def test_other_gateways_keep_their_diagnostics(hass: HomeAssistant) -> None:
    coordinator = _icom_coordinator(hass, "MX300", HMI800)
    assert "icom" not in _gateway_diagnostics(1, coordinator)


def _climate_resources(control_type: str) -> tuple[Resource, ...]:
    root = "/heatingCircuits/hc1"
    return (
        parse_resource(
            {
                "id": f"{root}/operationMode",
                "type": "stringValue",
                "value": "manual",
                "allowedValues": ["auto", "manual", "off"],
                "writeable": 1,
            }
        ),
        parse_resource(
            {
                "id": f"{root}/manualRoomSetpoint",
                "type": "floatValue",
                "value": 21,
                "unitOfMeasure": "C",
                "minValue": 5,
                "maxValue": 30,
                "stepSize": 0.5,
                "writeable": 1,
            }
        ),
        parse_resource(
            {
                "id": f"{root}/controlType",
                "type": "stringValue",
                "value": control_type,
                "allowedValues": ["outdoorTemperature", "constants"],
                "writeable": 1,
            }
        ),
    )


@pytest.mark.parametrize("device_type", ["icom", "MX300"])
async def test_constant_control_type_makes_the_climate_read_only(
    hass: HomeAssistant, device_type
) -> None:
    coordinator = _icom_coordinator(hass, device_type, *_climate_resources("constants"))
    coordinator.last_update_success = True
    climate = HeatingCircuitClimate(coordinator, "/heatingCircuits/hc1")
    climate.hass = hass
    assert climate.available
    assert climate.hvac_mode is HVACMode.HEAT
    assert climate.hvac_modes == [HVACMode.HEAT]
    assert climate.supported_features == ClimateEntityFeature(0)
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=22)
    with pytest.raises(ServiceValidationError):
        await climate.async_set_hvac_mode(HVACMode.HEAT)
    # Refused before the fresh guard read of a write: no request at all.
    coordinator.client.get_resources_bulk.assert_not_awaited()
    coordinator.client.get_resource.assert_not_awaited()
    coordinator.client.put_resource_value.assert_not_awaited()


async def test_other_control_types_keep_the_climate_controls(
    hass: HomeAssistant,
) -> None:
    coordinator = _icom_coordinator(
        hass, "icom", *_climate_resources("outdoorTemperature")
    )
    coordinator.last_update_success = True
    climate = HeatingCircuitClimate(coordinator, "/heatingCircuits/hc1")
    climate.hass = hass
    assert set(climate.hvac_modes) == {HVACMode.HEAT, HVACMode.AUTO, HVACMode.OFF}
    assert climate.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE


async def test_the_read_only_lock_needs_a_reading_to_end(hass: HomeAssistant) -> None:
    """A stale or failed ``controlType`` reading never lifts the
    lock silently; only a current reading of another control type does."""
    from dataclasses import replace

    from custom_components.bosch_buderus_heating.coordinator import Freshness

    coordinator = _icom_coordinator(hass, "icom", *_climate_resources("constants"))
    coordinator.last_update_success = True
    climate = HeatingCircuitClimate(coordinator, "/heatingCircuits/hc1")
    climate.hass = hass
    path = "/heatingCircuits/hc1/controlType"
    coordinator.data[path] = replace(
        coordinator.data[path], freshness=Freshness.STALE, available=False
    )
    assert climate.supported_features == ClimateEntityFeature(0)
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=22)
    # Only known from discovery (no snapshot): the stored value decides.
    del coordinator.data[path]
    assert climate.supported_features == ClimateEntityFeature(0)
    # A current reading of another control type ends the lock.
    other = _climate_resources("outdoorTemperature")[2]
    coordinator.resources[path] = other
    coordinator.data[path] = replace(
        coordinator.data["/heatingCircuits/hc1/operationMode"], resource=other
    )
    assert climate.supported_features & ClimateEntityFeature.TARGET_TEMPERATURE
    coordinator.client.put_resource_value.assert_not_awaited()
