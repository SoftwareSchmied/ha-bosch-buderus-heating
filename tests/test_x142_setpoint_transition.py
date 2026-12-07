"""X142 (#155): a room setpoint of 0 °C at a switch point of the program.

(a) The rule itself (``setpoint_transition``): a 0 °C in the mode auto
shows the last valid setpoint for at most 15 minutes, then "off"; without a
recent value at once "off"; outside auto, in summer mode or cooling nothing
changes.
(b) Two heating circuits behind the cloud (the K40 capture of X132): the
climate and the target sensor of hc2 follow the rule, hc1 is untouched, and
in the mode manual a 0 °C stays as reported.

Values are synthetic.
"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import setpoint_transition as rule
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.models import ResourceMetadata
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_x40_golden import managed_entry, source_of
from tests.test_x132_second_circuit import (
    GATEWAY,
    HC2,
    SETPOINT,
    WireCloud,
    _entity,
    _targets,
    two_circuits,
)

PATH = HC2 + SETPOINT
AT = datetime(2026, 11, 29, 21, 55, tzinfo=UTC)


def _snapshot(
    value: object, *, unit: str = "C", off: tuple[float, ...] = ()
) -> ResourceSnapshot:
    return ResourceSnapshot(
        resource=Resource(
            path=PATH,
            value=value,
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="floatValue", unit=unit, off_values=off
            ),
        ),
        available=True,
        last_success=AT,
    )


def _value(shown: ResourceSnapshot | None) -> object:
    assert shown is not None
    return shown.resource.value


def _off(shown: ResourceSnapshot | None) -> bool:
    assert shown is not None
    return rule.OFF_VALUE in shown.resource.metadata.off_values


def test_paths_and_modes() -> None:
    assert rule.circuit_root(PATH) == HC2
    assert rule.circuit_root(HC2 + "/manualRoomSetpoint") is None
    assert rule.circuit_root("/zones/zone1/currentRoomSetpoint") is None
    assert rule.runs_in_auto("auto", None)
    assert rule.runs_in_auto("auto", "forced")
    for mode, season in (
        ("manual", None),
        ("off", None),
        (None, None),
        ("auto", "off"),
        ("auto", "cooling"),
    ):
        assert not rule.runs_in_auto(mode, season)


def test_a_short_zero_shows_the_last_value_then_the_new_one() -> None:
    tracker = rule.SetpointTransitions()
    assert _value(tracker.shown(PATH, _snapshot(22.0), applies=True, now=0.0)) == 22.0
    for now in (60.0, 120.0, 360.0):
        shown = tracker.shown(PATH, _snapshot(0.0), applies=True, now=now)
        assert _value(shown) == 22.0 and not _off(shown)
        assert shown is not None and shown.last_success == AT
    assert _value(tracker.shown(PATH, _snapshot(16.0), applies=True, now=420.0)) == 16.0
    assert tracker.diagnostics() == {
        "hold_seconds": 900,
        "zero_runs": 1,
        "held": 1,
        "ended_within_hold": 1,
        "shown_off": 0,
    }


def test_a_long_zero_is_shown_as_off_after_the_hold() -> None:
    tracker = rule.SetpointTransitions()
    tracker.shown(PATH, _snapshot(16.0), applies=True, now=0.0)
    assert _value(tracker.shown(PATH, _snapshot(0), applies=True, now=100.0)) == 16.0
    held_last = tracker.shown(
        PATH, _snapshot(0), applies=True, now=100.0 + rule.HOLD_SECONDS
    )
    assert _value(held_last) == 16.0
    shown = tracker.shown(
        PATH, _snapshot(0), applies=True, now=101.0 + rule.HOLD_SECONDS
    )
    assert _value(shown) == 0 and _off(shown)
    # Asked again in the same pass: the same answer, counted once.
    assert _off(
        tracker.shown(PATH, _snapshot(0), applies=True, now=102.0 + rule.HOLD_SECONDS)
    )
    assert tracker.diagnostics()["shown_off"] == 1
    assert tracker.diagnostics()["ended_within_hold"] == 0


def test_without_a_recent_value_a_zero_is_off_at_once() -> None:
    tracker = rule.SetpointTransitions()
    assert _off(tracker.shown(PATH, _snapshot(0.0), applies=True, now=0.0))
    tracker = rule.SetpointTransitions()
    tracker.shown(PATH, _snapshot(21.0), applies=True, now=0.0)
    shown = tracker.shown(PATH, _snapshot(0.0), applies=True, now=rule.HOLD_SECONDS + 1)
    assert _off(shown)


def test_outside_auto_and_for_other_values_nothing_changes() -> None:
    tracker = rule.SetpointTransitions()
    tracker.shown(PATH, _snapshot(22.0), applies=True, now=0.0)
    zero = _snapshot(0.0)
    assert tracker.shown(PATH, zero, applies=False, now=60.0) is zero
    # Not a temperature in °C, a negative or another number: as reported.
    for other in (
        _snapshot(0.0, unit="F"),
        _snapshot(-0.5),
        _snapshot(5.0),
        _snapshot(True),
    ):
        assert tracker.shown(PATH, other, applies=True, now=120.0) is other
    stale = replace(zero, freshness=Freshness.STALE)
    assert tracker.shown(PATH, stale, applies=True, now=180.0) is stale
    assert tracker.shown(PATH, None, applies=True, now=180.0) is None
    assert tracker.diagnostics()["zero_runs"] == 0


def test_a_declared_off_is_held_too_and_stays_declared() -> None:
    tracker = rule.SetpointTransitions()
    tracker.shown(PATH, _snapshot(19.5, off=(0.0,)), applies=True, now=0.0)
    declared = _snapshot(0.0, off=(0.0,))
    assert _value(tracker.shown(PATH, declared, applies=True, now=60.0)) == 19.5
    assert rule.as_off(declared) is declared


pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def _step(hass: HomeAssistant, entry, clock: Clock, seconds: float) -> None:
    clock.now += seconds
    await source_of(entry).async_refresh()
    await hass.async_block_till_done()


def _set(cloud: WireCloud, path: str, value: object) -> None:
    cloud.tree[path] = replace(cloud.tree[path], value=value)


async def test_the_climate_and_the_sensor_hold_then_show_off(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud(two_circuits(16.0, 22.0))
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        await _step(hass, entry, clock, 3600)
        assert _targets(hass, entry.entry_id)["hc2"] == 22.0
        sensor_id = _entity(
            hass, entry.entry_id, "sensor", ":heatingCircuits:hc2:currentRoomSetpoint"
        )
        climate_id = _entity(
            hass, entry.entry_id, "climate", ":heatingCircuits:hc2:climate"
        )
        # The switch point: 0 °C for a few minutes, then the new level.
        _set(cloud, PATH, 0.0)
        for _ in range(3):
            await _step(hass, entry, clock, 61)
            assert _targets(hass, entry.entry_id) == {
                "hc1": 16.0,
                "hc1_sensor": "16.0",
                "hc2": 22.0,
                "hc2_sensor": "22.0",
            }
        _set(cloud, PATH, 16.0)
        await _step(hass, entry, clock, 61)
        assert _targets(hass, entry.entry_id)["hc2_sensor"] == "16.0"
        # A 0 °C that lasts: off after the hold, no 0 °C at any time.
        _set(cloud, PATH, 0.0)
        await _step(hass, entry, clock, 61)
        assert _targets(hass, entry.entry_id)["hc2"] == 16.0
        for _ in range(16):
            await _step(hass, entry, clock, 61)
            shown = _targets(hass, entry.entry_id)
            assert shown["hc2"] != 0.0 and shown["hc2_sensor"] not in ("0.0", "0")
        sensor = hass.states.get(sensor_id)
        climate = hass.states.get(climate_id)
        assert sensor is not None and sensor.state == "unknown"
        assert sensor.attributes.get("reported_state") == "off"
        assert climate is not None and climate.attributes.get("temperature") is None
        assert climate.state == "auto"
        coordinator = source_of(entry)
        assert coordinator.setpoint_transitions.diagnostics()["shown_off"] == 1
        assert coordinator.setpoint_transitions.diagnostics()["ended_within_hold"] == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_in_the_mode_manual_a_zero_stays_as_reported(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud(two_circuits(16.0, 22.0))
    _set(cloud, HC2 + "/operationMode", "manual")
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        _set(cloud, PATH, 0.0)
        await _step(hass, entry, clock, 3600)
        assert _targets(hass, entry.entry_id)["hc2_sensor"] in ("0.0", "0")
        assert _targets(hass, entry.entry_id)["hc1"] == 16.0
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
