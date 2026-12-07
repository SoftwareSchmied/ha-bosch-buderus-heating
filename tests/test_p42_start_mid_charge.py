"""X139: a charge with an unknown start does not start at a defrost's end.

Home Assistant starts while the heat pump charges hot water, and a defrost
interrupts that charge: before, the defrost set the last known state to "no
charge", so the rest of the charge counted from the defrost's end, without
its first part and without the defrost. A defrost now keeps the state before
it. The same holds when Home Assistant starts during a defrost (the state
before it is unknown). Synthetic readings and real polling cycles of the
cloud inventory.
"""

from __future__ import annotations

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import dhw_charge
from custom_components.bosch_buderus_heating.dhw_charge import (
    GAP,
    MAX_SETTLE,
    SETTLE,
    track_dhw_charge_event,
)
from tests.test_cloud_outages_plant import INTERVAL
from tests.test_derived_values import DHW, REFRIGERANT, VW1
from tests.test_dhw_charge import (
    COMPRESSOR_STATUS,
    _cloud_plant,
    _cycle,
    _dhw,
    _entry,
    _set,
    charge,
    cycle,
    heat_pump,
    monitor_of,
)


@pytest.mark.parametrize("defrost_minutes", [5, 20], ids=["short", "longer_than_gap"])
async def test_a_charge_running_at_the_start_stays_uncounted_over_a_defrost(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, defrost_minutes: int
) -> None:
    """Already charging at the start, a defrost, the charge goes on: no
    event; the next charge counts."""
    plant = heat_pump(hass, freezer)
    plant.flag(VW1, True)  # already charging when Home Assistant starts
    monitor, events = monitor_of(plant)
    cycle(plant, monitor, 10)
    plant.local(REFRIGERANT, "defrost")
    cycle(plant, monitor, defrost_minutes)
    plant.later(1).local(REFRIGERANT, "heating")  # valve still on hot water
    monitor.update(plant.at)
    assert not monitor.running
    cycle(plant, monitor, 20)
    assert not monitor.running
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []
    plant.energy(DHW, 380.29)  # the counters read again (every few minutes)
    charge(plant, monitor)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["heat_kwh"] == pytest.approx(4.0), events[0]


async def test_a_charge_after_a_defrost_at_the_start_is_not_counted(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Home Assistant starts during a defrost: whether a charge ran before it
    is unknown, so the charge after it gives no event."""
    plant = heat_pump(hass, freezer)
    plant.local(REFRIGERANT, "defrost")
    monitor, events = monitor_of(plant)
    cycle(plant, monitor, 4)
    plant.later(1).flag(VW1, True)  # the defrost's hot water stage
    monitor.update(plant.at)
    plant.later(1).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    cycle(plant, monitor, 20)
    assert not monitor.running
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []


async def test_a_long_defrost_keeps_a_known_state(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Heating before a defrost read throughout for longer than the gap:
    the charge right after it still counts from the defrost's end."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).local(REFRIGERANT, "defrost")
    monitor.update(plant.at)
    cycle(plant, monitor, GAP.total_seconds() / 60 + 5)
    plant.later(1).flag(VW1, True).local(REFRIGERANT, "heating")
    plant.energy(DHW, 380.29)  # the counters read again (every few minutes)
    monitor.update(plant.at)
    started = plant.at
    assert monitor.running
    cycle(plant, monitor, 20)
    plant.later(1).energy(DHW, 383.29, 401.0).flag(VW1, False)
    monitor.update(plant.at)
    plant.later(2).energy(DHW, 383.29, 401.0)  # read after the end
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["started_at"] == started.isoformat()
    assert events[0]["heat_kwh"] == pytest.approx(3.0), events[0]


async def test_a_defrost_after_missing_readings_starts_no_charge(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Readings missing longer than the gap, then a defrost: the state
    before is old, so the charge after the defrost has no known start."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.forget(VW1).forget(REFRIGERANT).stale_cloud(COMPRESSOR_STATUS)
    cycle(plant, monitor, GAP.total_seconds() / 60 + 5)
    plant.later(1).local(REFRIGERANT, "defrost")
    monitor.update(plant.at)
    cycle(plant, monitor, 4)
    plant.later(1).flag(VW1, True).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    cycle(plant, monitor, 20)
    assert not monitor.running
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []


async def test_a_restart_during_a_charge_with_a_defrost_on_real_cycles(
    hass: HomeAssistant,
) -> None:
    """Real cycles of the cloud inventory: Home Assistant starts during a
    charge, a defrost interrupts it, the charge goes on. No event for it;
    the next charge gives one."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        entry = _entry()
        added: list[Any] = []
        track_dhw_charge_event(entry, coordinator, added.extend)
        monitor = dhw_charge._MONITORS[coordinator]
        events: list[dict[str, Any]] = []
        monitor.add_event_listener(events.append)
        for _ in range(5):
            await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="defrost")
        for _ in range(5):
            await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        for _ in range(20):
            await _cycle(coordinator, clock)
        assert not monitor.running
        _dhw(cloud, 359.42, 103.72)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert events == []
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        for _ in range(10):
            await _cycle(coordinator, clock)
        assert monitor.running
        _dhw(cloud, 360.92, 104.22)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert len(events) == 1
        assert events[0]["heat_kwh"] == pytest.approx(1.5)
        for listener in entry.listeners:
            listener()
