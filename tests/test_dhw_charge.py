"""X20.2: one event per finished hot water charge, with its energy and COP.

Synthetic readings in the shape of a real air heat pump (local 3-way valve
VW1 and refrigerant circuit status, cloud counters), and real polling cycles
of the cloud inventory of my own heat pump for an outage during a charge.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import dhw_charge
from custom_components.bosch_buderus_heating.burner_share import BURNER_SHARE
from custom_components.bosch_buderus_heating.dhw_charge import (
    COUNTERS_IMPLAUSIBLE,
    COUNTERS_MISSING,
    EVENT_KEY,
    EVENT_TYPE,
    GAP,
    MAX_SETTLE,
    SETTLE,
    TEMPERATURE,
    DhwChargeEvent,
    DhwChargeMonitor,
    charge_capable,
    track_dhw_charge_event,
)
from custom_components.bosch_buderus_heating.performance import (
    TOO_LITTLE_ELECTRICITY,
)
from tests.test_cloud_outages_plant import INTERVAL, _plant, _refresh
from tests.test_cloud_polling_plan import Clock
from tests.test_derived_values import (
    DHW,
    REFRIGERANT,
    TOTAL,
    VW1,
    Plant,
    _entry,
    air,
)
from tests.test_perf_hybrid_helpers import HS2_DHW, HS2_TOTAL

COMPRESSOR_STATUS = "/heatSources/compressor/status"


def heat_pump(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Plant:
    plant = air(hass, freezer)
    plant.cloud(TEMPERATURE, 45.0, unit="°C")
    return plant


def monitor_of(plant: Plant) -> tuple[DhwChargeMonitor, list[dict[str, Any]]]:
    monitor = DhwChargeMonitor(plant.coordinator)
    events: list[dict[str, Any]] = []
    monitor.add_event_listener(events.append)
    monitor.update(plant.at)
    return monitor, events


def cycle(plant: Plant, monitor: DhwChargeMonitor, minutes: float) -> None:
    """Let the time pass with an update every five minutes at most (the
    readings come every minute or so)."""
    while minutes > 0:
        step = min(5.0, minutes)
        plant.later(step)
        monitor.update(plant.at)
        minutes -= step


def charge(
    plant: Plant,
    monitor: DhwChargeMonitor,
    *,
    heat: float = 4.0,
    electricity: float = 1.0,
    minutes: float = 40.0,
) -> None:
    """A charge from the heating side and back, with the counters' rise."""
    start = plant.at
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    assert monitor.running, start
    produced, used = 380.29, 400.0
    cycle(plant, monitor, minutes / 2 - 1)
    plant.later(1).energy(DHW, produced + heat / 2, used + electricity / 2)
    monitor.update(plant.at)
    cycle(plant, monitor, minutes / 2 - 1)
    plant.later(1).flag(VW1, False).cloud(TEMPERATURE, 52.5, unit="°C")
    monitor.update(plant.at)
    assert not monitor.running
    plant.later(2).energy(DHW, produced + heat, used + electricity)
    monitor.update(plant.at)


# ------------------------------------------------------------------ charges
async def test_a_charge_with_its_energy_and_cop(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    started = plant.at + timedelta(minutes=1)
    charge(plant, monitor)
    assert events == []  # waiting for the counters
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    event = events[0]
    assert event["started_at"] == started.isoformat()
    assert event["duration_min"] == 40.0
    assert event["heat_kwh"] == pytest.approx(4.0)
    assert event["electricity_kwh"] == pytest.approx(1.0)
    assert event["cop"] == pytest.approx(4.0)
    assert event["defrosts"] == 0
    assert event["temperature_start_c"] == 45.0
    assert event["temperature_end_c"] == 52.5
    assert "reason" not in event
    assert event["derived_from"][DHW] == "cloud"
    assert event["derived_from"][VW1] == "local"
    assert monitor.last == event


async def test_a_defrost_during_the_charge_is_counted_and_netted(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    plant.later(10).energy(DHW, 381.29, 400.3)
    monitor.update(plant.at)
    # The defrost: the valve goes to the heating side first, the hot water
    # counter falls while the heat is taken back.
    plant.later(1).local(REFRIGERANT, "defrost").flag(VW1, False)
    monitor.update(plant.at)
    plant.later(3).flag(VW1, True).energy(DHW, 380.99, 400.35)
    monitor.update(plant.at)
    assert monitor.running
    plant.later(2).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    assert monitor.running  # the same charge goes on
    cycle(plant, monitor, 13)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    plant.later(1).energy(DHW, 382.79, 400.9)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    event = events[0]
    assert event["defrosts"] == 1
    assert event["duration_min"] == 30.0
    # The dip is netted: end minus start.
    assert event["heat_kwh"] == pytest.approx(2.5)
    assert event["electricity_kwh"] == pytest.approx(0.9)
    assert event["cop"] == pytest.approx(2.78, abs=0.01)


async def test_a_defrost_outside_a_charge_starts_none(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The hot water stage of a defrost is no charge; a charge right after it
    is one."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).local(REFRIGERANT, "defrost")
    monitor.update(plant.at)
    plant.later(3).flag(VW1, True)  # the defrost's hot water stage
    monitor.update(plant.at)
    assert not monitor.running
    plant.later(2).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    assert monitor.running  # the valve stays on hot water: a charge
    cycle(plant, monitor, 19)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert len(events) == 1 and events[0]["defrosts"] == 0


async def test_no_charge_without_a_known_start(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    plant.flag(VW1, True)  # already charging when Home Assistant starts
    monitor, events = monitor_of(plant)
    cycle(plant, monitor, 10)
    assert not monitor.running
    plant.later(5).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, 40)
    assert events == []


async def test_a_new_charge_finishes_the_settling_one(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    charge(plant, monitor)
    assert events == []
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    assert len(events) == 1 and monitor.running
    assert events[0]["heat_kwh"] == pytest.approx(4.0)


async def test_counters_read_before_the_end_wait_longer(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Without a counter reading after the end the event waits up to
    MAX_SETTLE, then takes the last reading."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 19)
    plant.later(1).energy(DHW, 382.29, 400.5)
    monitor.update(plant.at)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert events == []
    cycle(plant, monitor, (MAX_SETTLE - SETTLE).total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["heat_kwh"] == pytest.approx(2.0)


# ----------------------------------------------------- unknown energy, COP
async def test_missing_counters_at_the_start(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    plant.stale_cloud(DHW)
    monitor, events = monitor_of(plant)
    charge(plant, monitor)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    event = events[0]
    assert event["reason"] == COUNTERS_MISSING
    assert event["heat_kwh"] is None and event["cop"] is None
    assert event["duration_min"] == 40.0


async def test_missing_counters_at_the_end(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 29)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    plant.stale_cloud(DHW)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert events[0]["reason"] == COUNTERS_MISSING
    assert events[0]["electricity_kwh"] is None


async def test_implausible_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    charge(plant, monitor, heat=-380.0)  # the collection read as 0
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert events[0]["reason"] == COUNTERS_IMPLAUSIBLE
    assert events[0]["heat_kwh"] is None and events[0]["cop"] is None


async def test_too_little_electricity_has_no_cop(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    charge(plant, monitor, heat=0.2, electricity=0.05, minutes=4)
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    event = events[0]
    assert event["heat_kwh"] == pytest.approx(0.2)
    assert event["electricity_kwh"] == pytest.approx(0.05)
    assert event["cop"] is None and event["reason"] == TOO_LITTLE_ELECTRICITY


async def test_a_hybrid_takes_the_heat_pumps_own_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    for path in (TOTAL, DHW):
        plant.cloud(
            path,
            values=(
                {"outputProduced": 900.0},
                {"burner": 1100.0},
                {"electricity": 9.0},
            ),
        )
    plant.cloud(HS2_TOTAL, values=({"outputProduced": 1800.0}, {"compressor": 500.0}))
    plant.cloud(HS2_DHW, values=({"outputProduced": 300.0}, {"compressor": 100.0}))
    assert charge_capable(plant.coordinator)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 29)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    plant.later(1).cloud(
        HS2_DHW, values=({"outputProduced": 303.0}, {"compressor": 101.0})
    )
    plant.cloud(HS2_TOTAL, values=({"outputProduced": 1803.0}, {"compressor": 501.0}))
    # The boiler's counter moves as well; it is never taken.
    plant.cloud(
        DHW,
        values=({"outputProduced": 950.0}, {"burner": 1160.0}, {"electricity": 9.1}),
    )
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    event = events[0]
    assert event["heat_kwh"] == pytest.approx(3.0)
    assert event["electricity_kwh"] == pytest.approx(1.0)
    assert event["cop"] == pytest.approx(3.0)
    assert event["derived_from"][HS2_DHW] == "cloud"
    assert DHW not in event["derived_from"]


async def test_a_burner_share_without_heat_pump_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    plant.cloud(
        DHW,
        values=({"outputProduced": 900.0}, {"burner": 1100.0}, {"electricity": 9.0}),
    )
    assert not charge_capable(plant.coordinator)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 29)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events[0]["reason"] == BURNER_SHARE
    assert events[0]["heat_kwh"] is None


async def test_counters_of_another_collection_at_the_end_give_no_energy(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A burner share that shows only during the charge: the start and the
    end are counted from different collections, so the energy is unknown."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 29)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    plant.later(1).cloud(
        DHW,
        values=({"outputProduced": 900.0}, {"burner": 1100.0}, {"electricity": 9.0}),
    )
    plant.cloud(HS2_TOTAL, values=({"outputProduced": 1800.0}, {"compressor": 500.0}))
    plant.cloud(HS2_DHW, values=({"outputProduced": 300.0}, {"compressor": 100.0}))
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert events[0]["reason"] == COUNTERS_MISSING
    assert events[0]["heat_kwh"] is None


# ------------------------------------------------------------------- outages
async def test_readings_missing_longer_than_the_gap_drop_the_charge(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    plant.forget(VW1).forget(REFRIGERANT).stale_cloud(COMPRESSOR_STATUS)
    cycle(plant, monitor, GAP.total_seconds() / 60 + 1)
    assert not monitor.running
    plant.later(1).flag(VW1, False).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []


async def test_a_short_gap_keeps_the_charge(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    plant.forget(VW1).forget(REFRIGERANT).stale_cloud(COMPRESSOR_STATUS)
    cycle(plant, monitor, 5)
    assert monitor.running
    plant.later(5).flag(VW1, False).local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert len(events) == 1 and events[0]["duration_min"] == 10.0


@contextmanager
def _cloud_plant(hass: HomeAssistant) -> Iterator[tuple[Any, Any, Clock]]:
    clock = Clock()
    with (
        _plant(hass, clock) as (coordinator, cloud),
        patch.object(dhw_charge, "dt_util", SimpleNamespace(utcnow=clock.utc)),
    ):
        yield coordinator, cloud, clock


def _set(cloud: Any, path: str, **changes: Any) -> None:
    cloud.resources[path] = replace(cloud.resources[path], **changes)


def _dhw(cloud: Any, heat: float, compressor: float) -> None:
    _set(
        cloud,
        DHW,
        values=({"outputProduced": heat}, {"eheater": 0}, {"compressor": compressor}),
    )


async def _cycle(coordinator: Any, clock: Clock) -> None:
    """One real cycle one interval later, with every group due."""
    clock.now += INTERVAL
    for group in coordinator._poll_intervals:
        coordinator._next_update[group] = clock.now
    await _refresh(coordinator)


@pytest.mark.parametrize(("failed_cycles", "counted"), [(3, True), (17, False)])
async def test_an_outage_during_a_charge_on_real_cycles(
    hass: HomeAssistant, failed_cycles: int, counted: bool
) -> None:
    """The cloud fails during a charge: a short outage keeps the charge and
    its energy, one longer than the gap drops it (no event with a guessed
    end or energy)."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        entry = _entry()
        added: list[Any] = []
        track_dhw_charge_event(entry, coordinator, added.extend)
        assert len(added) == 1
        monitor = dhw_charge._MONITORS[coordinator]
        events: list[dict[str, Any]] = []
        monitor.add_event_listener(events.append)
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        await _cycle(coordinator, clock)
        assert monitor.running
        _dhw(cloud, 358.42, 103.47)
        await _cycle(coordinator, clock)
        cloud.all_status = cloud.get_status = 504
        for _ in range(failed_cycles):
            await _cycle(coordinator, clock)
            assert not coordinator.last_update_success
        cloud.all_status = cloud.get_status = None
        _dhw(cloud, 359.42, 103.72)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        await _cycle(coordinator, clock)
        _dhw(cloud, 359.62, 103.77)
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        if counted:
            assert len(events) == 1
            assert events[0]["heat_kwh"] == pytest.approx(2.2)
            assert events[0]["electricity_kwh"] == pytest.approx(0.55)
            assert events[0]["cop"] == pytest.approx(4.0)
        else:
            assert events == []
        for listener in entry.listeners:
            listener()


async def test_an_outage_while_the_counters_settle_on_real_cycles(
    hass: HomeAssistant,
) -> None:
    """The cloud fails for an hour right after a charge, and the heat pump
    charges again meanwhile: the failed cycles still update the monitor, so
    the charge finishes during the outage with the last counters read, never
    with the later ones that hold the other charge."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        entry = _entry()
        added: list[Any] = []
        track_dhw_charge_event(entry, coordinator, added.extend)
        monitor = dhw_charge._MONITORS[coordinator]
        events: list[dict[str, Any]] = []
        monitor.add_event_listener(events.append)
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        await _cycle(coordinator, clock)
        assert monitor.running
        _dhw(cloud, 358.42, 103.47)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        await _cycle(coordinator, clock)
        assert not monitor.running
        cloud.all_status = cloud.get_status = 504
        for _ in range(60):
            await _cycle(coordinator, clock)
        assert not coordinator.last_update_success
        # The charge during the outage that no reading showed.
        _dhw(cloud, 361.42, 104.22)
        cloud.all_status = cloud.get_status = None
        for _ in range(3):
            await _cycle(coordinator, clock)
        assert coordinator.last_update_success
        assert len(events) == 1
        assert events[0]["heat_kwh"] == pytest.approx(1.0)
        assert events[0]["electricity_kwh"] == pytest.approx(0.25)
        for listener in entry.listeners:
            listener()


async def test_a_defrost_during_a_charge_on_real_cycles(
    hass: HomeAssistant,
) -> None:
    """The compressor status reports a defrost in the middle of a charge:
    the charge goes on, counts the defrost and nets the counter's dip."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        entry = _entry()
        added: list[Any] = []
        track_dhw_charge_event(entry, coordinator, added.extend)
        monitor = dhw_charge._MONITORS[coordinator]
        events: list[dict[str, Any]] = []
        monitor.add_event_listener(events.append)
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        await _cycle(coordinator, clock)
        _dhw(cloud, 358.42, 103.47)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="defrost")
        _dhw(cloud, 358.12, 103.52)
        for _ in range(4):
            await _cycle(coordinator, clock)
            assert monitor.running
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        for _ in range(5):
            await _cycle(coordinator, clock)
        _dhw(cloud, 359.62, 103.92)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert len(events) == 1
        assert events[0]["defrosts"] == 1
        assert events[0]["heat_kwh"] == pytest.approx(2.2)
        assert events[0]["electricity_kwh"] == pytest.approx(0.7)
        for listener in entry.listeners:
            listener()


@pytest.mark.parametrize("status", [500, 404])
async def test_counters_failing_through_a_charge_on_real_cycles(
    hass: HomeAssistant, status: int
) -> None:
    """The hot water counters fail from before a charge to after its end
    (their batch reading and the single read after it) while the rest
    answers: the event names missing counters and reports no energy from a
    held or old counter value."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        entry = _entry()
        added: list[Any] = []
        track_dhw_charge_event(entry, coordinator, added.extend)
        monitor = dhw_charge._MONITORS[coordinator]
        events: list[dict[str, Any]] = []
        monitor.add_event_listener(events.append)
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        cloud.failing[DHW] = status
        cloud.get_status = status if status >= 500 else None
        for _ in range(40):
            await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        for _ in range(20):
            await _cycle(coordinator, clock)
        assert monitor.running
        _dhw(cloud, 359.42, 103.72)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert len(events) == 1
        assert events[0]["heat_kwh"] is None
        assert events[0]["reason"] == COUNTERS_MISSING
        for listener in entry.listeners:
            listener()


async def test_a_restart_during_a_charge_on_real_cycles(
    hass: HomeAssistant,
) -> None:
    """Home Assistant starts while the heat pump charges: that charge has no
    known start and gives no event; the next one does."""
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
        for _ in range(10):
            await _cycle(coordinator, clock)
        assert not monitor.running
        _dhw(cloud, 358.42, 103.47)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert events == []
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        for _ in range(10):
            await _cycle(coordinator, clock)
        assert monitor.running
        _dhw(cloud, 359.92, 103.97)
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert len(events) == 1
        assert events[0]["heat_kwh"] == pytest.approx(1.5)
        for listener in entry.listeners:
            listener()


# ------------------------------------------------------------------ entity
async def test_the_entity_follows_real_coordinator_updates(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = heat_pump(hass, freezer)
    assert charge_capable(plant.coordinator)
    entry = _entry()
    added: list[Any] = []
    track_dhw_charge_event(entry, plant.coordinator, added.extend)
    assert len(added) == 1
    entity = added[0]
    assert isinstance(entity, DhwChargeEvent)
    assert entity.unique_id == f"gateway-one:dhwCircuits:{EVENT_KEY}"
    assert entity.translation_key == EVENT_KEY
    assert entity.event_types == [EVENT_TYPE]
    assert entity.entity_registry_enabled_default is True
    assert entity.name is not None and entity.name.endswith("Charge (calculated)")
    fired: list[tuple[str, dict[str, Any]]] = []
    entity._trigger_event = lambda kind, attributes: fired.append((kind, attributes))  # type: ignore[method-assign]
    entity.async_write_ha_state = lambda: None  # type: ignore[method-assign]
    await entity.async_added_to_hass()
    steps = [(1.0, True), *[(5.0, True)] * 6, (1.0, False), (1.0, False)]
    steps += [(5.0, False)] * 2
    for index, (minutes, valve) in enumerate(steps):
        plant.later(minutes).flag(VW1, valve)
        if index == 8:
            plant.energy(DHW, 383.29, 400.8)  # read after the end
        plant.coordinator.async_update_listeners()
    assert [kind for kind, _ in fired] == [EVENT_TYPE]
    assert fired[0][1]["heat_kwh"] == pytest.approx(3.0)
    for listener in entry.listeners:
        listener()


async def test_no_entity_without_a_hot_water_circuit(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    assert not charge_capable(plant.coordinator)
    added: list[Any] = []
    entry = _entry()
    track_dhw_charge_event(entry, plant.coordinator, added.extend)
    assert added == []
    # It keeps waiting for the plant to show a circuit until it unloads.
    plant.cloud(TEMPERATURE, 45.0, unit="°C")
    plant.coordinator.async_update_listeners()
    assert len(added) == 1
    for listener in entry.listeners:
        listener()
