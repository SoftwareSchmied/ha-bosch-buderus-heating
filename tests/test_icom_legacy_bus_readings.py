"""P17b (P17.2 a, b, c, d, i): the readings of an iCom system on a CAN bus.

An iCom gateway that reports the bus CAN reads, once in its discovery and then
in its cycles, the outdoor temperature, the compressor, the appliance type,
the summary alarm, extra hot water and the active hot water program of such a
system. On another bus none of them is read. Only the exact value "ON" of the
summary alarm is a fault, one without a code. Expected, untested on a real
installation; every value is synthetic.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.switch_program_edit import (
    edit_issue,
    editable_program,
)
from custom_components.bosch_buderus_heating.switch_programs import (
    assess_switch_program,
    program_kind,
)
from custom_components.bosch_buderus_heating.unit_contracts import implied_unit
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_x40_golden import (
    PLANTS,
    _icom_tree,
    managed_entry,
    source_of,
)

# The managed entry loads this integration from custom_components.
pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

GATEWAY = "gateway-one"
OUTDOOR = "/system/sensors/outdoorTemperatures/t1"
COMPRESSOR = "/systemStates/compressor"
ALARM = "/systemStates/summaryAlarm"
APPLIANCE = "/system/appliance/type"
ACTIVE = "/dhwCircuits/dhw1/extraDhw/activationStatus"
STOP = "/dhwCircuits/dhw1/extraDhw/stopTemp"
HOURS = "/dhwCircuits/dhw1/extraDhw/time"
PROGRAM = "/dhwCircuits/dhw1/activeDhwTimeProgram"
DHW_PROGRAM = "/dhwCircuits/dhw1/dhwTimePrograms/A"
PERIOD = "/heatingCircuits/hc1/holidayMode/startStop"
ACTIVATED = "/heatingCircuits/hc1/holidayMode/activated"
EXTRA_ID = "dhwCircuits:dhw1:extraDhw:activationStatus"
CAN_PATHS = (
    OUTDOOR,
    COMPRESSOR,
    ALARM,
    APPLIANCE,
    ACTIVE,
    STOP,
    HOURS,
    PROGRAM,
    PERIOD,
    ACTIVATED,
)


def reading(path: str, kind: str, value: Any, **extra: Any) -> Resource:
    return parse_resource(
        {"id": path, "type": kind, "value": value, "writeable": 0, **extra},
        path=path,
    )


def can_readings(*, alarm: str = "OFF", unit: str | None = "C") -> dict[str, Resource]:
    """The synthetic readings of a CAN system (the outdoor temperature
    without a unit where `unit` is None)."""
    units = {} if unit is None else {"unitOfMeasure": unit}
    items = (
        reading(OUTDOOR, "floatValue", 3.5, **units),
        reading(COMPRESSOR, "stringValue", "running"),
        reading(ALARM, "stringValue", alarm),
        reading(APPLIANCE, "stringValue", "heatPump"),
        reading(ACTIVE, "stringValue", "ON"),
        reading(STOP, "floatValue", 60.0, unitOfMeasure="C"),
        reading(
            HOURS,
            "floatValue",
            0,
            unitOfMeasure="hours",
            minValue=0,
            maxValue=6,
            writeable=1,
        ),
        reading(PROGRAM, "stringValue", "A", allowedValues=["A", "B"]),
        reading(PERIOD, "stringValue", "2030-01-01/2030-01-10", writeable=1),
        reading(ACTIVATED, "stringValue", "OFF", writeable=1),
    )
    return {item.path: item for item in items}


def plant(bus: str = "CAN", **kwargs: Any) -> tuple[dict[str, Resource], set[str]]:
    """The iCom fixture with the readings of a CAN system and this bus."""
    tree, forbidden = _icom_tree()
    tree["/system/bus"] = replace(tree["/system/bus"], value=bus)
    tree.update(can_readings(**kwargs))
    tree[DHW_PROGRAM] = parse_resource(
        {
            "id": DHW_PROGRAM,
            "type": "switchProgram",
            "writeable": 1,
            "switchPoints": [
                {"dayOfWeek": day, "setpoint": setpoint, "time": time}
                for day in ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
                for setpoint, time in (("on", 360), ("off", 480))
            ],
        },
        path=DHW_PROGRAM,
    )
    forbidden.discard("/heatingCircuits/hc1/holidayMode")
    return tree, forbidden


class Run:
    """One managed entry on a synthetic cloud, with its real cycles."""

    def __init__(self, hass: HomeAssistant, tree, forbidden) -> None:
        self.hass = hass
        self.cloud = RrcCloud(tree, forbidden=forbidden, missing_as_500=False)
        self.clock = Clock()
        self.entry = managed_entry(hass, PLANTS["icom_gateway"].gateway)
        self._stack = ExitStack()

    async def __aenter__(self) -> Run:
        self._stack.enter_context(
            cloud_patches(self.cloud, self.clock, PLANTS["icom_gateway"].gateway)
        )
        try:
            assert await self.hass.config_entries.async_setup(self.entry.entry_id)
            await wait_for_sources(self.hass, self.entry, 1)
            await self.hass.async_block_till_done()
        except BaseException:
            self._stack.close()
            raise
        return self

    async def __aexit__(self, *_exc: object) -> None:
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        self._stack.close()

    @property
    def coordinator(self) -> Any:
        return source_of(self.entry)

    async def cycle(self) -> None:
        self.clock.now += 3600
        await self.coordinator.async_refresh()
        await self.hass.async_block_till_done()

    def entity(self, unique_id: str, platform: str = "sensor") -> er.RegistryEntry:
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id(
            platform, "bosch_buderus_heating", f"{GATEWAY}:{unique_id}"
        )
        assert entity_id is not None, unique_id
        entry = registry.async_get(entity_id)
        assert entry is not None
        return entry

    def has(self, unique_id: str, platform: str = "sensor") -> bool:
        return (
            er.async_get(self.hass).async_get_entity_id(
                platform, "bosch_buderus_heating", f"{GATEWAY}:{unique_id}"
            )
            is not None
        )

    def state(self, unique_id: str, platform: str = "sensor") -> Any:
        state = self.hass.states.get(self.entity(unique_id, platform).entity_id)
        assert state is not None, unique_id
        return state


async def test_a_can_system_shows_its_readings(hass: HomeAssistant) -> None:
    async with Run(hass, *plant()) as run:
        for path in CAN_PATHS:
            assert run.cloud.requested(path), path
        outdoor = run.entity("system:sensors:outdoorTemperatures:t1")
        assert (outdoor.entity_category, outdoor.disabled_by) == (None, None)
        state = run.state("system:sensors:outdoorTemperatures:t1")
        assert state.state == "3.5"
        assert state.attributes["device_class"] == "temperature"
        assert state.attributes["state_class"] == "measurement"
        compressor = run.entity("systemStates:compressor")
        assert (compressor.entity_category, compressor.disabled_by) == (None, None)
        assert run.state("systemStates:compressor").state == "running"
        extra = run.entity(
            "dhwCircuits:dhw1:extraDhw:activationStatus", "binary_sensor"
        )
        assert (extra.entity_category, extra.disabled_by) == (None, None)
        assert (
            run.state(
                "dhwCircuits:dhw1:extraDhw:activationStatus", "binary_sensor"
            ).state
            == "on"
        )
        stop = run.entity("dhwCircuits:dhw1:extraDhw:stopTemp")
        assert stop.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        # K-E3: the reading next to the control of the duration is its state.
        assert run.entity("dhwCircuits:dhw1:extraDhw:time").original_name == (
            "Hot water 1 \N{EN DASH} Extra hot water duration (state)"
        )
        program = run.entity("dhwCircuits:dhw1:activeDhwTimeProgram")
        assert program.disabled_by is None
        assert run.state("dhwCircuits:dhw1:activeDhwTimeProgram").state == "A"
        appliance = run.entity("system:appliance:type")
        assert appliance.original_name == "System \N{EN DASH} Heat source type"
        # The summary alarm feeds the faults only, the holiday its own state.
        assert not run.has("systemStates:summaryAlarm")
        assert not run.has("heatingCircuits:hc1:holidayMode:startStop")
        assert run.state("system_fault", "binary_sensor").state == "off"
        # The cycles read them too (no new discovery).
        run.cloud.requests.clear()
        run.cloud.single.clear()
        await run.cycle()
        for path in (OUTDOOR, COMPRESSOR, ALARM, ACTIVE, PROGRAM):
            assert run.cloud.requested(path), path


async def test_an_outdoor_temperature_without_a_unit_is_in_celsius(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant(unit=None)) as run:
        state = run.state("system:sensors:outdoorTemperatures:t1")
        assert state.state == "3.5"
        assert state.attributes["unit_of_measurement"] == "\N{DEGREE SIGN}C"
    assert implied_unit(OUTDOOR, None, icom=True) == "C"
    assert implied_unit(STOP, "", icom=True) == "C"
    assert implied_unit(OUTDOOR, None) is None


@pytest.mark.parametrize("bus", ["EMS2_0", "EMS1_0", "MODBUS", "other"])
async def test_another_bus_reads_none_of_them(hass: HomeAssistant, bus: str) -> None:
    async with Run(hass, *plant(bus, alarm="ON")) as run:
        await run.cycle()
        for path in CAN_PATHS:
            assert not run.cloud.requested(path), path
        for unique_id in (
            "system:sensors:outdoorTemperatures:t1",
            "systemStates:compressor",
            "dhwCircuits:dhw1:activeDhwTimeProgram",
            "system:appliance:type",
        ):
            assert not run.has(unique_id), unique_id
        assert not run.has(
            "dhwCircuits:dhw1:extraDhw:activationStatus", "binary_sensor"
        )
        assert run.state("system_fault", "binary_sensor").state == "off"


async def test_the_summary_alarm_over_real_cycles(hass: HomeAssistant) -> None:
    """ON is one fault without a code; two readings without it end it."""
    async with Run(hass, *plant(alarm="ON")) as run:
        fault = run.state("system_fault", "binary_sensor")
        assert fault.state == "on"
        faults = run.state("active_faults")
        assert faults.state == "1"
        (item,) = faults.attributes["faults"]
        assert item["code"] is None
        assert item["summary"] == (
            "Summary alarm of the system: the details are on the controller's display"
        )
        run.cloud.tree[ALARM] = replace(run.cloud.tree[ALARM], value="OFF")
        await run.cycle()
        # One reading without the alarm is not yet the end.
        assert run.state("system_fault", "binary_sensor").state == "on"
        await run.cycle()
        assert run.state("system_fault", "binary_sensor").state == "off"
        assert run.state("active_faults").state == "0"


@pytest.mark.parametrize("value", ["on", "On", "OFF", "", " ON", "ALARM"])
async def test_only_the_exact_value_on_is_an_alarm(
    hass: HomeAssistant, value: str
) -> None:
    async with Run(hass, *plant(alarm=value)) as run:
        assert run.state("system_fault", "binary_sensor").state == "off"
        assert run.state("active_faults").state == "0"


async def test_a_missing_summary_alarm_is_no_fault(hass: HomeAssistant) -> None:
    tree, forbidden = plant(alarm="ON")
    del tree[ALARM]
    async with Run(hass, tree, forbidden) as run:
        assert run.cloud.requested(ALARM)
        assert run.state("system_fault", "binary_sensor").state == "off"


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ON", True), ("on", True), (" Off ", False), ("OFF", False), ("x", None)],
)
def test_the_extra_hot_water_state(value: str, expected: bool | None) -> None:
    resource = Resource(ACTIVE, value=value, has_value=True)
    assert legacy.extra_dhw_active(resource) is expected
    assert legacy.extra_dhw_active(Resource(ACTIVE)) is None
    assert legacy.extra_dhw_active(Resource(ACTIVE, value=1, has_value=True)) is None


def test_the_discovery_reads_follow_the_circuits() -> None:
    resources = {
        path: Resource(path)
        for path in (
            "/heatingCircuits/hc1",
            "/heatingCircuits/hc2",
            "/dhwCircuits/dhw1",
            "/heatingCircuits/hc1/operationMode",
        )
    }
    resources[PROGRAM] = Resource(PROGRAM, value="B", has_value=True)
    reads = legacy.can_discovery_reads(resources)
    assert reads[:3] == (OUTDOOR, COMPRESSOR, APPLIANCE)
    assert "/heatingCircuits/hc2/holidayMode/activated" in reads
    assert "/heatingCircuits/hc1/operationMode/holidayMode/startStop" not in reads
    assert "/dhwCircuits/dhw1/dhwTimePrograms/B" in reads
    # A program name the gateway did not report is never guessed.
    resources[PROGRAM] = Resource(PROGRAM, value="../x", has_value=True)
    assert not any(
        "/dhwTimePrograms/" in path for path in legacy.can_discovery_reads(resources)
    )


async def test_the_hot_water_program_is_shown_only(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """P17.2 j, F-01: the program the gateway names as active.

    A CAN program holds one segment a day: outside it the level of the end
    point is in effect. The test runs at 07:00 on a Monday, inside the "on"
    window; the program reports no limits, so it is shown only.
    """
    zone = dt_util.get_time_zone(hass.config.time_zone)
    freezer.move_to(datetime(2026, 11, 23, 7, 0, tzinfo=zone))
    async with Run(hass, *plant()) as run:
        assert run.cloud.requested(DHW_PROGRAM)
        entry = run.entity("dhwCircuits:dhw1:dhwTimePrograms:A")
        assert entry.translation_key == "legacy_bus_dhw_switch_program"
        assert entry.entity_category is not None
        state = run.state("dhwCircuits:dhw1:dhwTimePrograms:A")
        assert state.state == "on"
        assert state.attributes["switch_points"]["Mo"] == [
            "00:00 off",
            "06:00 on",
            "08:00 off",
        ]
        program = run.coordinator.resources[DHW_PROGRAM]
        resources = dict(run.coordinator.resources)
        assert edit_issue(program, resources) == "program_limits_missing"
        assert editable_program(program, resources) is None
    kind = program_kind(DHW_PROGRAM)
    assert kind is not None and kind.key == "legacy_bus_dhw"
    assert not kind.carry_over
    assessment = assess_switch_program(program)
    assert assessment.supported and assessment.value_type == "level"
    # Only a name the gateway can report; no other path is a CAN program.
    assert program_kind("/dhwCircuits/dhw1/dhwTimePrograms/../A") is None
    assert program_kind("/dhwCircuits/dhw1/switchPrograms/A").key == "dhw"


@pytest.mark.parametrize("bus", ["CAN", "EMS2_0"])
async def test_the_appliance_type_is_the_kind_of_a_can_system(
    hass: HomeAssistant, bus: str
) -> None:
    """P17.2 a: on a CAN bus only /system/appliance/type names the kind."""
    from custom_components.bosch_buderus_heating.plant_inputs import (
        existing_tracker,
    )

    async with Run(hass, *plant(bus)) as run:
        tracker = existing_tracker(run.coordinator)
        assert tracker is not None
        inputs = tracker.last_inputs
        assert inputs is not None
        result = tracker.result
        assert result is not None
        if bus == "CAN":
            # The reported heat source of hs1 (a boiler here) is not used.
            assert inputs.heat_sources_type == "heatPump"
            assert inputs.heat_source_types == ()
            assert result.plant_kind == "heat_pump"
        else:
            assert inputs.heat_sources_type is None
            assert inputs.heat_source_types == (("hs1", "GasBoiler"),)
            assert result.plant_kind == "boiler"


async def test_the_diagnostics_count_the_parts(hass: HomeAssistant) -> None:
    """P17.2 l: per part the paths read, answered and missing, and the
    entities; counts only, never a value."""
    from custom_components.bosch_buderus_heating.diagnostics import (
        _can_parts,
        _gateway_diagnostics,
    )

    tree, forbidden = plant(alarm="ON")
    del tree[COMPRESSOR]
    async with Run(hass, tree, forbidden) as run:
        parts = _can_parts(run.coordinator)
        assert parts is not None
        assert parts["outdoor_temperature"] == {
            "expected": 1,
            "read": 1,
            "missing": 0,
            "entities": 1,
        }
        assert parts["compressor"] == {
            "expected": 1,
            "read": 0,
            "missing": 1,
            "entities": 0,
        }
        assert parts["summary_alarm"]["read"] == 1
        assert parts["summary_alarm"]["entities"] == 0
        extra = parts["extra_hot_water"]
        assert (extra["expected"], extra["read"]) == (3, 3)
        # The duration: its sensor and its number.
        assert extra["entities"] == 4
        # The holiday state the circuit reports has its binary sensor (GA96 Q1).
        assert parts["holiday"] == {
            "expected": 2,
            "read": 2,
            "missing": 0,
            "entities": 1,
        }
        assert parts["program"]["read"] == 1
        block = _gateway_diagnostics(1, run.coordinator)["icom"]
        assert block["can_parts"] == parts
        assert block["bus_hint"] is not None
        text = repr(block)
        for value in ("running", "heatPump", "2030-01-01", "3.5"):
            assert value not in text


async def test_no_parts_on_another_bus(hass: HomeAssistant) -> None:
    from custom_components.bosch_buderus_heating.diagnostics import (
        _can_parts,
        _gateway_diagnostics,
    )

    async with Run(hass, *plant("EMS2_0")) as run:
        assert _can_parts(run.coordinator) is None
        assert "can_parts" not in _gateway_diagnostics(1, run.coordinator)["icom"]
