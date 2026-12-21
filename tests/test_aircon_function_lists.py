"""#187: air conditioners that refuse reading a function on its own (403).

Simulated from the diagnostics of #187 (two units, family "sharp", bus
Echonet): the cloud answers 403 for the single reading of power, mode,
setpoint, room temperature, fan, both louvres and the setback mode, while
both function lists answer with every function as a complete resource in
their references (as the apps read them). The extra functions, the quick air
flows, the timers of the second unit and the schedule leaves answer on their
own; the solar state, eco and sleep mode answer 404.
"""

import copy
from datetime import timedelta

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature as Feature
from homeassistant.components.climate.const import HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.aircon import DETECTION_PATHS
from custom_components.bosch_buderus_heating.aircon_climate import AirconClimate
from custom_components.bosch_buderus_heating.aircon_entities import (
    _selects,
    _switches,
    _timers,
)
from custom_components.bosch_buderus_heating.aircon_policies import (
    AC_CONTROL,
    ACTIVE_PROGRAM,
    ACTIVE_PROGRAM_POLICY,
    ADVANCED_FUNCTION_POLICIES,
    ADVANCED_FUNCTIONS,
    AIR_FLOW_HORIZONTAL,
    AIR_FLOW_VERTICAL,
    AIR_PURIFICATION_MODE,
    ECO_MODE,
    FAN_SPEED,
    FAN_SPEED_POLICY,
    FULL_POWER_MODE,
    OPERATION_MODE,
    OPERATION_MODE_POLICY,
    POLL_PATHS,
    PV_ENABLE,
    PV_LIST,
    QUICK_AIR_FLOWS,
    ROOM_TEMPERATURE,
    SCHEDULE_CONFIGURATION,
    SCHEDULE_ENABLED,
    SCHEDULE_LIST,
    SETBACK_MODE,
    SETPOINT_POLICY,
    SLEEP_MODE,
    STANDARD_FUNCTIONS,
    TEMPERATURE_SETPOINT,
    TEMPORARY_SETTING,
    TIMER_OFF,
    TIMER_ON,
)
from custom_components.bosch_buderus_heating.pointt import WriteNotConfirmed
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    InvalidPayload,
    ResourceForbidden,
)
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import (
    MAX_EMBEDDED_REFERENCES,
    parse_resource,
)
from tests.aircon_helpers import (  # noqa: F401
    FakeUnit,
    aircon_cleanup,
    fixture,
    make_coordinator,
)

# The function lists as the apps model them (IVT 5.0.0 RacStandardFunctions).
STANDARD = (
    AC_CONTROL,
    OPERATION_MODE,
    TEMPERATURE_SETPOINT,
    ROOM_TEMPERATURE,
    FAN_SPEED,
    AIR_FLOW_HORIZONTAL,
    AIR_FLOW_VERTICAL,
    QUICK_AIR_FLOWS,
)
# Unit 1 of #187: three extra functions, no timers; unit 2: with timers.
ADVANCED_1 = (FULL_POWER_MODE, AIR_PURIFICATION_MODE, SETBACK_MODE)
ADVANCED_2 = (*ADVANCED_1, TIMER_ON, TIMER_OFF)
# The single readings the cloud refused in #187 (8 per cycle and unit).
FORBIDDEN = (
    AC_CONTROL,
    OPERATION_MODE,
    TEMPERATURE_SETPOINT,
    ROOM_TEMPERATURE,
    FAN_SPEED,
    AIR_FLOW_HORIZONTAL,
    AIR_FLOW_VERTICAL,
    SETBACK_MODE,
)
NOT_FOUND = (ECO_MODE, SLEEP_MODE, PV_ENABLE)
SCHEDULE_MEMBERS = (
    SCHEDULE_ENABLED,
    ACTIVE_PROGRAM,
    SCHEDULE_CONFIGURATION,
    TEMPORARY_SETTING,
)


class ListUnit(FakeUnit):
    """A unit of #187: the lists carry every function with its value."""

    def __init__(
        self,
        standard=STANDARD,
        advanced=ADVANCED_2,
        *,
        forbidden=FORBIDDEN,
        schedule_list=False,
        without_value=(),
    ):
        super().__init__("sharp")
        self.members = {STANDARD_FUNCTIONS: standard, ADVANCED_FUNCTIONS: advanced}
        if schedule_list:
            self.members[SCHEDULE_LIST] = SCHEDULE_MEMBERS
        self.forbidden = set(forbidden)
        self.without_value = set(without_value)
        for path in NOT_FOUND:
            self.resources.pop(path, None)
        for path in set(STANDARD + ADVANCED_2) - {*standard, *advanced}:
            self.resources.pop(path, None)
        self.resources[f"{ACTIVE_PROGRAM.rsplit('/', 1)[0]}/configuration"] = {
            "id": SCHEDULE_CONFIGURATION,
            "type": "configDataArray",
            "allowedValues": [{"operationMode": "cool"}],
        }

    def payload(self, path):
        if path in self.members:
            return {
                "id": path,
                "type": "refEnum",
                "references": [
                    {"id": member}
                    if member in self.without_value
                    else {**copy.deepcopy(self.resources[member]), "recordable": 0}
                    for member in self.members[path]
                ],
            }
        return super().payload(path)

    def refused(self, path):
        return path in self.forbidden and path not in self.members

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        results = await super().get_resources_bulk(gateway_id, paths, **kwargs)
        return tuple(
            BatchItemResult(gateway_id, item.path, 403, server_status=403)
            if self.refused(item.path) and item.path not in self.status
            else item
            for item in results
        )

    async def get_resource(self, gateway_id, path, **kwargs):
        if self.refused(path):
            self.gets.append(path)
            raise ResourceForbidden(path, 403)
        return await super().get_resource(gateway_id, path, **kwargs)

    def requested(self):
        return {path for paths in self.bulk_calls for path in paths} | set(self.gets)


def climate_of(hass, coordinator):
    entity = AirconClimate(coordinator)
    entity.hass = hass
    return entity


def keys(factories):
    return sorted(key for key, _ in factories)


# Parser (F1)


def test_a_function_list_keeps_the_resource_of_each_reference():
    unit = ListUnit()
    unit.set(TEMPERATURE_SETPOINT, stepSize=0.5, used=True, available="true")
    resource = parse_resource(unit.payload(STANDARD_FUNCTIONS), path=STANDARD_FUNCTIONS)
    by_path = {reference.path: reference.resource for reference in resource.references}
    assert tuple(by_path) == STANDARD
    setpoint = by_path[TEMPERATURE_SETPOINT]
    assert setpoint.path == TEMPERATURE_SETPOINT and setpoint.value == 22.0
    metadata = setpoint.metadata
    assert (metadata.unit, metadata.minimum, metadata.maximum) == ("C", 16.0, 30.0)
    assert metadata.step_size == 0.5 and metadata.writable
    assert (metadata.used, metadata.available) == (True, True)
    mode = by_path[OPERATION_MODE]
    assert mode.value == "cool" and "dry" in mode.metadata.allowed_values
    assert mode.metadata.resource_type == "stringValue"
    assert not by_path[ROOM_TEMPERATURE].metadata.writable


def test_a_reference_without_a_value_or_a_broken_one_keeps_its_path_only():
    payload = {
        "id": STANDARD_FUNCTIONS,
        "references": [
            {"id": AC_CONTROL},
            {"id": FAN_SPEED, "uri": "https://example.invalid/x"},
            {"id": ROOM_TEMPERATURE, "type": "floatValue", "value": float("inf")},
            {"id": OPERATION_MODE, "value": "cool", "writeable": "yes"},
            "/airConditioning/airFlowVertical",
        ],
    }
    resource = parse_resource(payload, path=STANDARD_FUNCTIONS)
    assert [ref.path for ref in resource.references] == [
        AC_CONTROL,
        FAN_SPEED,
        ROOM_TEMPERATURE,
        OPERATION_MODE,
        AIR_FLOW_VERTICAL,
    ]
    kept = [ref.resource for ref in resource.references]
    assert kept[0] is None and kept[1] is None and kept[2] is None
    assert kept[4] is None
    # Wrong metadata is not reported (read only), as for a single reading.
    assert kept[3].value == "cool" and not kept[3].metadata.writable


def test_other_containers_keep_paths_only():
    payload = {
        "id": "/heatingCircuits",
        "references": [{"id": "/heatingCircuits/hc1", "value": 1, "type": "x"}],
    }
    resource = parse_resource(payload, path="/heatingCircuits")
    assert resource.references[0].resource is None


def test_the_kept_resources_of_a_list_are_bounded():
    references = [
        {"id": f"{AC_CONTROL}{index}", "type": "stringValue", "value": "on"}
        for index in range(MAX_EMBEDDED_REFERENCES + 5)
    ]
    resource = parse_resource(
        {"id": STANDARD_FUNCTIONS, "references": references}, path=STANDARD_FUNCTIONS
    )
    assert len(resource.references) == MAX_EMBEDDED_REFERENCES + 5
    assert sum(ref.resource is not None for ref in resource.references) == (
        MAX_EMBEDDED_REFERENCES
    )
    # A reference stays hashable and comparable with its resource.
    assert len({*resource.references}) == len(resource.references)


# Reading (F2)


async def test_the_unit_of_187_is_read_from_its_lists_only(hass):
    unit = ListUnit()
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator.system == "sharp" and coordinator.current()
    # Not one single reading of a function the cloud refuses.
    assert not unit.requested() & unit.forbidden
    assert unit.bulk_calls[1] == POLL_PATHS
    for path in (*STANDARD, *ADVANCED_2):
        assert coordinator.resource(path) is not None, path
        assert coordinator.data.sources[path] in (
            STANDARD_FUNCTIONS,
            ADVANCED_FUNCTIONS,
        )
    assert not any(reason == "http_403" for reason in coordinator.data.missing.values())
    entity = climate_of(hass, coordinator)
    assert entity.native_current_temperature == 21.5
    assert entity.native_target_temperature == 22.0
    assert (entity.min_temp, entity.max_temp) == (16.0, 30.0)
    assert entity.hvac_mode is HVACMode.COOL
    assert HVACMode.OFF in entity.hvac_modes and HVACMode.HEAT in entity.hvac_modes
    assert entity.fan_mode == "auto" and "turbo" in entity.fan_modes
    assert entity.swing_mode == "auto" and "angle3" in entity.swing_modes
    assert entity.swing_horizontal_mode == "center"
    features = entity.supported_features
    for feature in (
        Feature.TARGET_TEMPERATURE,
        Feature.FAN_MODE,
        Feature.SWING_MODE,
        Feature.SWING_HORIZONTAL_MODE,
        Feature.TURN_ON,
        Feature.TURN_OFF,
    ):
        assert features & feature, feature
    # Eco is not in the list: no preset, and never read.
    assert not features & Feature.PRESET_MODE
    assert ECO_MODE not in unit.requested() and SLEEP_MODE not in unit.requested()


async def test_the_entities_of_the_unit_of_187_keep_their_keys(hass):
    coordinator, _, _ = await make_coordinator(hass, ListUnit())
    assert keys(_switches(coordinator)) == [
        "airConditioning:airPurificationMode",
        "airConditioning:fullPowerMode",
        "airConditioning:setbackMode",
        "airConditioning:switchPrograms:enabled",
    ]
    assert keys(_selects(coordinator)) == [
        "airConditioning:quickAirFlows",
        "airConditioning:switchPrograms:activeProgram",
    ]
    assert keys(_timers(coordinator)) == [
        "airConditioning:timers:off",
        "airConditioning:timers:on",
    ]
    unit1, _, _ = await make_coordinator(hass, ListUnit(advanced=ADVANCED_1))
    assert keys(_timers(unit1)) == []


async def test_requests_per_cycle_are_fewer_than_before(hass):
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())
    await coordinator.async_refresh()
    cycle = unit.bulk_calls[-1]
    # Before #187: 25 paths per cycle (with eight 403 answers) plus programs;
    # R-25 adds the state and the switch of the solar commissioning.
    assert len(cycle) <= 14, cycle
    assert not set(cycle) & unit.forbidden
    await coordinator.async_refresh()
    assert unit.bulk_calls[-1] == cycle
    assert unit.gets == []


async def test_restart_reads_the_values_in_the_first_cycle(hass):
    unit = ListUnit()
    first, _, _ = await make_coordinator(hass, unit)
    await first.async_shutdown()
    unit.bulk_calls.clear()
    coordinator, _, _ = await make_coordinator(hass, unit)
    assert unit.bulk_calls[:2] == [DETECTION_PATHS, POLL_PATHS]
    assert climate_of(hass, coordinator).native_target_temperature == 22.0
    assert not unit.requested() & unit.forbidden


async def test_the_apps_grouping_of_homecom_4_is_read_as_well(hass):
    """HomeCom 4.0.0 names the setback mode among the standard functions and
    the quick air flows among the extra ones: a function either list names
    counts."""
    standard = (*STANDARD[:-1], SETBACK_MODE)
    advanced = (FULL_POWER_MODE, AIR_PURIFICATION_MODE, QUICK_AIR_FLOWS)
    coordinator, unit, _ = await make_coordinator(hass, ListUnit(standard, advanced))
    for path in (*standard, *advanced):
        assert coordinator.resource(path) is not None, path
        assert coordinator.referenced(path)
    assert keys(_selects(coordinator))[0] == "airConditioning:quickAirFlows"
    assert not unit.requested() & unit.forbidden


async def test_a_unit_without_extra_function_list(hass):
    unit = ListUnit(advanced=())
    del unit.members[ADVANCED_FUNCTIONS]
    unit.status[ADVANCED_FUNCTIONS] = 404
    for path in ADVANCED_2:
        unit.status[path] = 404
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator.current()
    assert keys(_timers(coordinator)) == []
    assert "airConditioning:fullPowerMode" not in keys(_switches(coordinator))
    assert climate_of(hass, coordinator).native_target_temperature == 22.0
    # Without the list its functions are asked for on their own (as before).
    assert set(ADVANCED_2) <= unit.requested()


async def test_a_value_missing_in_the_list_is_read_on_its_own_once_known(hass):
    unit = ListUnit(without_value={ROOM_TEMPERATURE, FAN_SPEED})
    unit.forbidden.discard(FAN_SPEED)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    # The fan answers on its own, the room temperature is refused.
    assert coordinator.value(FAN_SPEED) == "auto"
    assert coordinator.data.missing[ROOM_TEMPERATURE] == "http_403"
    assert FAN_SPEED not in coordinator.data.sources
    entity = climate_of(hass, coordinator)
    assert entity.native_current_temperature is None
    assert entity.native_target_temperature == 22.0
    # From the next cycle on in the same request as the lists.
    calls = len(unit.bulk_calls)
    await coordinator.async_refresh()
    assert len(unit.bulk_calls) == calls + 1
    assert {FAN_SPEED, ROOM_TEMPERATURE} <= set(unit.bulk_calls[-1])
    # A list that carries the value again takes over.
    unit.without_value.clear()
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert coordinator.data.sources[ROOM_TEMPERATURE] == STANDARD_FUNCTIONS
    assert ROOM_TEMPERATURE not in unit.bulk_calls[-1]
    assert entity.native_current_temperature == 21.5


async def test_an_entry_with_limits_but_without_value_is_read_on_its_own(hass):
    unit = ListUnit()
    unit.forbidden.discard(FAN_SPEED)
    payload = unit.payload

    def without_value(path):
        answer = payload(path)
        if path == STANDARD_FUNCTIONS:
            for entry in answer["references"]:
                if entry["id"] == FAN_SPEED:
                    entry.pop("value")
        return answer

    unit.payload = without_value
    coordinator, unit, _ = await make_coordinator(hass, unit)
    # Its metadata alone is no reading: the value comes from its own path.
    assert FAN_SPEED not in coordinator.data.sources
    assert coordinator.value(FAN_SPEED) == "auto"
    assert FAN_SPEED in unit.requested()


async def test_the_schedule_list_carries_its_members(hass):
    coordinator, unit, _ = await make_coordinator(hass, ListUnit(schedule_list=True))
    for path in SCHEDULE_MEMBERS:
        assert coordinator.data.sources[path] == SCHEDULE_LIST, path
    assert not set(SCHEDULE_MEMBERS) & unit.requested()
    assert len(unit.bulk_calls) == 3  # detection, the lists, the solar state
    await coordinator.async_write(ACTIVE_PROGRAM, "program2", ACTIVE_PROGRAM_POLICY)
    assert unit.puts == [(ACTIVE_PROGRAM, "program2")]
    assert unit.gets == [SCHEDULE_LIST]


async def test_unanswered_list_is_held_and_returns(hass):
    """W1: a list without an answer in a cycle (server error, timeout) keeps
    the last readings of its members within the validity limit of a cloud
    reading (three polling intervals); nothing is read on its own instead."""
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())
    entity = climate_of(hass, coordinator)
    unit.status[STANDARD_FUNCTIONS] = 503
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert entity.native_target_temperature == 22.0
    assert entity.native_current_temperature == 21.5
    assert entity.hvac_mode is HVACMode.COOL
    assert coordinator.data.sources[TEMPERATURE_SETPOINT] == STANDARD_FUNCTIONS
    report = coordinator.diagnostics()
    assert set(report["value_sources"]["held"]) == set(STANDARD)
    assert report["lists"]["standard"]["state"] == "unanswered"
    assert not unit.requested() & unit.forbidden
    # A second cycle without an answer, still within the limit.
    await coordinator.async_refresh()
    assert entity.native_target_temperature == 22.0
    # The list's last answer lies beyond the limit: no longer held.
    coordinator._lists_read[STANDARD_FUNCTIONS] -= timedelta(minutes=4)
    await coordinator.async_refresh()
    assert entity.native_target_temperature is None
    assert entity.hvac_mode is None
    assert coordinator.diagnostics()["value_sources"]["held"] == []
    del unit.status[STANDARD_FUNCTIONS]
    await coordinator.async_refresh()
    assert entity.native_target_temperature == 22.0
    assert coordinator.diagnostics()["value_sources"]["held"] == []


async def test_a_list_refused_after_a_reading_is_not_held(hass):
    """W1: an explicit refusal of the list (403) is an answer: its members
    are read on their own (refused here as well), nothing is held."""
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())
    unit.status[STANDARD_FUNCTIONS] = 403
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert climate_of(hass, coordinator).native_target_temperature is None
    assert coordinator.diagnostics()["value_sources"]["held"] == []
    assert coordinator.data.missing[TEMPERATURE_SETPOINT] == "http_403"


async def test_whole_cycle_without_answer_holds_the_values(hass):
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())
    entity = climate_of(hass, coordinator)
    for path in (*POLL_PATHS, *coordinator._leaf_paths, *coordinator._program_paths()):
        unit.status[path] = 503
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.cloud_holding() and entity.available
    assert entity.native_target_temperature == 22.0
    unit.status.clear()
    await coordinator.async_refresh()
    assert coordinator.last_update_success and coordinator.current()


async def test_a_refused_list_falls_back_to_single_readings(hass):
    unit = ListUnit()
    unit.status[STANDARD_FUNCTIONS] = 403
    coordinator, unit, _ = await make_coordinator(hass, unit)
    # As before #187: every standard function is asked for on its own; here
    # they are refused as well, and the unit keeps its other functions.
    assert set(STANDARD) <= unit.requested()
    assert coordinator.current()
    assert climate_of(hass, coordinator).native_target_temperature is None
    assert coordinator.data.missing[TEMPERATURE_SETPOINT] == "http_403"


# Writing (F3)


@pytest.mark.parametrize(
    ("path", "value", "policy"),
    [
        (TEMPERATURE_SETPOINT, 24, SETPOINT_POLICY),
        (OPERATION_MODE, "heat", OPERATION_MODE_POLICY),
        (FAN_SPEED, "high", FAN_SPEED_POLICY),
        (SETBACK_MODE, "on", ADVANCED_FUNCTION_POLICIES[SETBACK_MODE]),
    ],
)
async def test_a_change_is_read_and_confirmed_through_its_list(
    hass, path, value, policy
):
    coordinator, unit, sleeps = await make_coordinator(hass, ListUnit())
    listing = coordinator.data.sources[path]
    before = len(unit.bulk_calls)
    result = await coordinator.async_write(path, value, policy)
    # One PUT on the function's own path, as the apps send it.
    assert unit.puts == [(path, value if isinstance(value, str) else float(value))]
    # The fresh reading is the list (with the solar state for a mode) ...
    fresh = unit.bulk_calls[before]
    assert fresh[0] == listing and path not in fresh
    assert unit.bulk_kwargs[before] == {"retryable": False}
    # ... and the read-back reads the list again.
    assert unit.gets == [listing]
    assert sleeps.delays == [1.0]
    assert result.path == path and result.value == unit.resources[path]["value"]
    assert coordinator.value(path) == result.value
    assert not unit.requested() & unit.forbidden


async def test_a_change_the_list_does_not_show_stays_unconfirmed(hass):
    coordinator, unit, sleeps = await make_coordinator(hass, ListUnit())
    unit.apply_puts = False
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write(FAN_SPEED, "high", FAN_SPEED_POLICY)
    assert unit.puts == [(FAN_SPEED, "high")]
    assert unit.gets == [STANDARD_FUNCTIONS] * 4
    assert sleeps.delays == [1.0, 2.0, 4.0, 8.0]


async def test_a_list_without_the_value_after_the_change_is_unconfirmed(hass):
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())

    def without_fan(path):
        payload = unit.payload(path)
        payload["references"] = [
            ref for ref in payload["references"] if ref["id"] != FAN_SPEED
        ]
        return payload

    unit.read_back = without_fan
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write(FAN_SPEED, "high", FAN_SPEED_POLICY)
    assert len(unit.puts) == 1 and unit.gets == [STANDARD_FUNCTIONS]


async def test_climate_mode_on_a_switched_off_unit_of_187(hass):
    unit = ListUnit()
    unit.set(AC_CONTROL, value="off")
    coordinator, unit, _ = await make_coordinator(hass, unit)
    entity = climate_of(hass, coordinator)
    assert entity.hvac_mode is HVACMode.OFF
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert unit.puts == [(OPERATION_MODE, "heat"), (AC_CONTROL, "on")]
    assert unit.gets == [STANDARD_FUNCTIONS, STANDARD_FUNCTIONS]
    assert entity.hvac_mode is HVACMode.HEAT
    await entity.async_set_temperature(temperature=25)
    await entity.async_set_fan_mode("quiet")
    assert unit.puts[2:] == [(TEMPERATURE_SETPOINT, 25.0), (FAN_SPEED, "quiet")]
    assert not unit.requested() & unit.forbidden


class ModeShownOnlyWhileOn(ListUnit):
    """K1: a switched-off unit that reports a mode set while off only once it
    runs (``ever=False``: not even then)."""

    def __init__(self, *, ever=True):
        super().__init__()
        self.set(AC_CONTROL, value="off")
        self.ever = ever
        self.shown_while_off = self.resources[OPERATION_MODE]["value"]

    def payload(self, path):
        payload = super().payload(path)
        running = self.resources[AC_CONTROL]["value"] == "on"
        if path == STANDARD_FUNCTIONS and not (running and self.ever):
            for reference in payload["references"]:
                if reference.get("id") == OPERATION_MODE:
                    reference["value"] = self.shown_while_off
        return payload


async def test_a_mode_shown_only_once_the_unit_runs_still_switches_it_on(hass):
    coordinator, unit, _ = await make_coordinator(hass, ModeShownOnlyWhileOn())
    entity = climate_of(hass, coordinator)
    assert entity.hvac_mode is HVACMode.OFF
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    # The mode stayed unconfirmed while off; the unit is switched on anyway
    # and then shows the mode: no error, one PUT each.
    assert unit.puts == [(OPERATION_MODE, "heat"), (AC_CONTROL, "on")]
    assert entity.hvac_mode is HVACMode.HEAT
    assert not unit.requested() & unit.forbidden


async def test_a_mode_not_shown_after_switching_on_is_unconfirmed(hass):
    coordinator, unit, _ = await make_coordinator(
        hass, ModeShownOnlyWhileOn(ever=False)
    )
    entity = climate_of(hass, coordinator)
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert caught.value.translation_key == "aircon_write_not_confirmed"
    # Nothing is sent twice; the unit runs and shows its mode as it reports it.
    assert unit.puts == [(OPERATION_MODE, "heat"), (AC_CONTROL, "on")]
    assert coordinator.value(AC_CONTROL) == "on"
    assert entity.hvac_mode is HVACMode.COOL


async def test_an_unconfirmed_mode_on_a_running_unit_switches_nothing(hass):
    unit = ListUnit()
    unit.apply_puts = False
    coordinator, unit, _ = await make_coordinator(hass, unit)
    before = len(unit.bulk_calls)
    with pytest.raises(HomeAssistantError) as caught:
        await climate_of(hass, coordinator).async_set_hvac_mode(HVACMode.HEAT)
    assert caught.value.translation_key == "aircon_write_not_confirmed"
    assert unit.puts == [(OPERATION_MODE, "heat")]
    # Only the fresh reading before the PUT: no further reading of the mode.
    assert len(unit.bulk_calls) == before + 1


async def test_a_mode_on_a_unit_that_cannot_be_switched_on_is_sent_alone(hass):
    """W2 (N08): on/off not writable: the mode is sent like in the apps, the
    unit is not switched on and nothing is refused."""
    unit = ListUnit()
    unit.set(AC_CONTROL, value="off", writeable=0)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    await climate_of(hass, coordinator).async_set_hvac_mode(HVACMode.HEAT)
    assert unit.puts == [(OPERATION_MODE, "heat")]


async def test_a_writable_flag_in_the_list_decides(hass):
    unit = ListUnit()
    unit.set(FAN_SPEED, writeable=0)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert not coordinator.control_ready(FAN_SPEED)
    assert climate_of(hass, coordinator).fan_modes == []
    unit.set(FAN_SPEED, writeable=1)
    await coordinator.async_refresh()
    assert coordinator.control_ready(FAN_SPEED)


async def test_an_empty_louvre_value_is_none_like_the_app(hass):
    """RAC-D12: "" is the "none" of the apps: never offered, the control
    stays and shows no current option."""
    unit = ListUnit()
    unit.set(AIR_FLOW_VERTICAL, value="", allowedValues=["", "auto", "swing"])
    unit.set(QUICK_AIR_FLOWS, value="", allowedValues=["", "off", "topLeft"])
    coordinator, unit, _ = await make_coordinator(hass, unit)
    entity = climate_of(hass, coordinator)
    assert entity.swing_modes == ["auto", "swing"]
    assert entity.swing_mode is None
    assert "airConditioning:quickAirFlows" in keys(_selects(coordinator))
    await entity.async_set_swing_mode("swing")
    assert unit.puts == [(AIR_FLOW_VERTICAL, "swing")]


async def test_only_the_two_programs_of_the_apps_are_read(hass):
    """RAC-D16: the apps read program1 and program2 only."""
    unit = ListUnit()
    unit.set(ACTIVE_PROGRAM, allowedValues=["program1", "program2", "program3"])
    coordinator, unit, _ = await make_coordinator(hass, unit)
    await coordinator.async_refresh()
    cycle = unit.bulk_calls[-1]
    assert "/airConditioning/switchPrograms/program1" in cycle
    assert not any(path.endswith("program3") for path in cycle)


# Decisions without a test before (W2)


async def test_a_solar_list_without_the_solar_state_reads_it_on_its_own(hass):
    """A readable solar list that does not carry ``/pv/enable``: the solar
    state is read on its own path, so auto and heat stay locked while it is
    on."""
    unit = ListUnit()
    unit.resources["/pv/surplusAvailable"] = {
        "id": "/pv/surplusAvailable",
        "type": "stringValue",
        "value": "off",
    }
    unit.members[PV_LIST] = ("/pv/surplusAvailable",)
    unit.resources[PV_ENABLE] = {**fixture()["resources"][PV_ENABLE], "value": "on"}
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator._list_states[PV_LIST] == "read"
    assert PV_ENABLE in coordinator._leaf_paths
    assert coordinator.value(PV_ENABLE) == "on"
    entity = climate_of(hass, coordinator)
    for mode in (HVACMode.HEAT, HVACMode.HEAT_COOL):
        with pytest.raises(ServiceValidationError) as caught:
            await entity.async_set_hvac_mode(mode)
        assert caught.value.translation_key == "aircon_pv_mode_blocked"
    assert unit.puts == []
    await entity.async_set_hvac_mode(HVACMode.DRY)
    assert unit.puts == [(OPERATION_MODE, "dry")]


async def test_a_schedule_list_without_the_configuration_reads_it_on_its_own(hass):
    unit = ListUnit(schedule_list=True)
    unit.members[SCHEDULE_LIST] = (SCHEDULE_ENABLED, ACTIVE_PROGRAM, TEMPORARY_SETTING)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator.resource(SCHEDULE_CONFIGURATION) is not None
    assert SCHEDULE_CONFIGURATION in coordinator._leaf_paths
    assert coordinator.data.sources[ACTIVE_PROGRAM] == SCHEDULE_LIST


class UnreadableScheduleList(ListUnit):
    """The schedule list answers 200 with a body that is no list."""

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        results = await super().get_resources_bulk(gateway_id, paths, **kwargs)
        return tuple(
            BatchItemResult(
                gateway_id, item.path, 200, None, error=InvalidPayload("no list")
            )
            if item.path == SCHEDULE_LIST
            else item
            for item in results
        )


async def test_a_list_answer_that_is_no_list_falls_back_to_single_readings(hass):
    coordinator, _unit, _ = await make_coordinator(
        hass, UnreadableScheduleList(schedule_list=True)
    )
    assert coordinator._list_states[SCHEDULE_LIST] == "refused"
    assert ACTIVE_PROGRAM in coordinator._leaf_paths
    assert coordinator.value(ACTIVE_PROGRAM) == "program1"


async def test_a_member_read_on_its_own_stays_when_its_list_is_unanswered(hass):
    coordinator, unit, _ = await make_coordinator(hass, ListUnit())
    await coordinator.async_refresh()
    assert ACTIVE_PROGRAM in coordinator._leaf_paths
    unit.status[SCHEDULE_LIST] = 503
    await coordinator.async_refresh()
    assert coordinator._list_states[SCHEDULE_LIST] == "unanswered"
    assert ACTIVE_PROGRAM in unit.bulk_calls[-1]
    assert coordinator.value(ACTIVE_PROGRAM) == "program1"


# Diagnostics (F4)


async def test_diagnostics_tell_where_each_value_came_from(hass):
    coordinator, _, _ = await make_coordinator(hass, ListUnit())
    report = coordinator.diagnostics()
    lists = report["lists"]
    assert lists["standard"]["state"] == "read"
    assert lists["standard"]["references"] == lists["standard"]["with_value"] == 8
    assert lists["advanced"]["with_value"] == 5
    assert lists["standard"]["types"] == ["floatValue", "stringValue"]
    assert lists["standard"]["read_at"]
    assert lists["schedule"]["state"] == "refused"
    assert set(report["value_sources"]["list"]) == {*STANDARD, *ADVANCED_2}
    assert ROOM_TEMPERATURE not in report["value_sources"]["own_path"]
    assert PV_ENABLE in report["own_path_reads"]
    assert "http_403" not in report["missing_paths"].values()
    # K8: the metadata of each member, without values.
    setpoint = lists["standard"]["members"]["temperatureSetpoint"]
    assert (setpoint["unit"], setpoint["min"], setpoint["max"]) == ("C", 16.0, 30.0)
    assert setpoint["writeable"] and setpoint["has_value"]
    assert lists["standard"]["members"]["operationMode"]["options"] >= 2
    assert set(lists["advanced"]["members"]) >= {"timers/on", "setbackMode"}
    assert report["value_sources"]["held"] == []
    text = repr(report)
    for value in ("cool", "22.0", "21.5", "center"):
        assert value not in text


def test_poll_paths_are_the_lists_and_the_notifications():
    assert POLL_PATHS == (
        STANDARD_FUNCTIONS,
        ADVANCED_FUNCTIONS,
        SCHEDULE_LIST,
        PV_LIST,
        "/notifications",
        "/pv/commissioning/state",
        "/pv/commissioning/enable",
    )
