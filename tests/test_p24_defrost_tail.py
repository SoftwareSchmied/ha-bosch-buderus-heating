"""P24 B: the hot water stage of a defrost is no hot water charge.

After the hot water stage of a defrost the refrigerant circuit already
reports heating while the 3-way valve stays on hot water for 21 to 28 s
(three defrosts of one night on a real air heat pump); the hot water counter
falls a few minutes later by the heat the defrost took. Synthetic readings in
that pattern, the local valve and refrigerant status read about every 20 s,
and real polling cycles of the cloud inventory for a slower plant.
"""

from __future__ import annotations

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import dhw_charge
from custom_components.bosch_buderus_heating.dhw_charge import (
    DEFROST_TAIL,
    MAX_SETTLE,
    SETTLE,
    TEMPERATURE,
    DhwChargeMonitor,
    track_dhw_charge_event,
)
from tests.test_cloud_outages_plant import INTERVAL
from tests.test_derived_values import DHW, REFRIGERANT, VW1, Plant
from tests.test_dhw_charge import (
    COMPRESSOR_STATUS,
    _cloud_plant,
    _cycle,
    _dhw,
    _entry,
    _set,
    cycle,
    heat_pump,
    monitor_of,
)


def _seconds(plant: Plant, monitor: DhwChargeMonitor, seconds: float) -> None:
    plant.later(seconds / 60)
    monitor.update(plant.at)


def _defrost(
    plant: Plant,
    monitor: DhwChargeMonitor,
    *,
    heating: float,
    dhw: float,
    tail: float,
    temperature: float,
) -> None:
    """One defrost as the readings showed it: the heating stage, the hot
    water stage, the valve still on hot water after the defrost's end
    (``tail`` seconds), then the counter's dip."""
    plant.cloud(TEMPERATURE, temperature, unit="°C")
    plant.local(REFRIGERANT, "defrost")
    _seconds(plant, monitor, 20)
    cycle(plant, monitor, heating - 20 / 60)
    plant.flag(VW1, True)  # the hot water stage
    _seconds(plant, monitor, dhw * 60)
    assert not monitor.running
    plant.local(REFRIGERANT, "heating")  # the defrost's end, valve on hot water
    monitor.update(plant.at)
    _seconds(plant, monitor, tail)
    plant.flag(VW1, False)
    monitor.update(plant.at)
    plant.local(REFRIGERANT, "off")
    _seconds(plant, monitor, 40)
    plant.later(3).energy(DHW, 380.29 - 0.14)  # the heat the defrost took
    monitor.update(plant.at)


@pytest.mark.parametrize(
    ("heating", "dhw", "tail", "temperature"),
    [(4.4, 0.6, 21, 44.9), (5.5, 0.5, 27, 39.5), (5.5, 0.5, 28, 37.9)],
    ids=["evening", "night", "morning"],
)
async def test_the_valve_after_a_defrost_gives_no_charge(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    heating: float,
    dhw: float,
    tail: float,
    temperature: float,
) -> None:
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    _defrost(
        plant, monitor, heating=heating, dhw=dhw, tail=tail, temperature=temperature
    )
    assert not monitor.running
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []


async def test_the_valve_on_hot_water_a_little_longer_gives_no_charge(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Up to a minute on hot water after the end, read every 20 s."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    _defrost(plant, monitor, heating=5.0, dhw=0.5, tail=60, temperature=45.0)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert events == []


async def test_a_real_charge_after_the_defrost_still_counts(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The valve stays on hot water after the defrost: the charge counts
    from the defrost's end with its energy."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.local(REFRIGERANT, "defrost")
    _seconds(plant, monitor, 20)
    cycle(plant, monitor, 5)
    plant.flag(VW1, True)
    _seconds(plant, monitor, 30)
    plant.local(REFRIGERANT, "heating")
    monitor.update(plant.at)
    started = plant.at
    for _ in range(int(DEFROST_TAIL.total_seconds() // 20) + 3):
        _seconds(plant, monitor, 20)
    assert monitor.running
    cycle(plant, monitor, 20)
    plant.later(1).energy(DHW, 383.29, 401.0).flag(VW1, False)
    plant.cloud(TEMPERATURE, 52.0, unit="°C")
    monitor.update(plant.at)
    assert not monitor.running
    plant.later(2).energy(DHW, 383.29, 401.0)  # read after the end
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    event = events[0]
    assert event["started_at"] == started.isoformat()
    assert event["heat_kwh"] == pytest.approx(3.0)
    assert event["electricity_kwh"] == pytest.approx(1.0)
    assert "reason" not in event


async def test_a_charge_after_the_defrosts_valve_time_still_counts(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The valve's time after the defrost, then a real charge a few minutes
    later: only the charge gives an event."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    _defrost(plant, monitor, heating=4.4, dhw=0.6, tail=21, temperature=44.9)
    plant.local(REFRIGERANT, "heating")
    cycle(plant, monitor, 5)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    assert monitor.running
    cycle(plant, monitor, 25)
    plant.later(1).flag(VW1, False)
    monitor.update(plant.at)
    plant.later(2).energy(DHW, 380.15 + 2.5, 400.8)  # read after the end
    cycle(plant, monitor, SETTLE.total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["heat_kwh"] == pytest.approx(2.5)
    assert events[0]["duration_min"] == 26.0


async def test_a_short_charge_without_a_defrost_still_counts(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The rule is for the reading right after a defrost only."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    _seconds(plant, monitor, 30)
    plant.flag(VW1, False)
    _seconds(plant, monitor, 20)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["duration_min"] == pytest.approx(0.8)


async def test_a_short_charge_some_minutes_after_a_defrost_still_counts(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Readings of the heating side in between: the next charge is no valve
    time of the defrost, however short."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    _defrost(plant, monitor, heating=4.4, dhw=0.6, tail=21, temperature=44.9)
    plant.local(REFRIGERANT, "heating")
    cycle(plant, monitor, 5)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    _seconds(plant, monitor, 30)
    plant.flag(VW1, False)
    _seconds(plant, monitor, 20)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert len(events) == 1
    assert events[0]["duration_min"] == pytest.approx(0.8)


async def test_a_defrost_during_a_charge_keeps_the_charge(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A charge that runs into a defrost and ends soon after it is no valve
    time: it began before the defrost."""
    plant = heat_pump(hass, freezer)
    monitor, events = monitor_of(plant)
    plant.later(1).flag(VW1, True)
    monitor.update(plant.at)
    cycle(plant, monitor, 10)
    plant.local(REFRIGERANT, "defrost")
    cycle(plant, monitor, 5)
    plant.local(REFRIGERANT, "heating")
    _seconds(plant, monitor, 20)
    plant.flag(VW1, False)
    _seconds(plant, monitor, 20)
    cycle(plant, monitor, MAX_SETTLE.total_seconds() / 60)
    assert len(events) == 1 and events[0]["defrosts"] == 1


# ------------------------------------------------------------- real cycles
async def _monitor(hass: HomeAssistant, coordinator: Any) -> tuple[Any, list, Any]:
    entry = _entry()
    added: list[Any] = []
    track_dhw_charge_event(entry, coordinator, added.extend)
    monitor = dhw_charge._MONITORS[coordinator]
    events: list[dict[str, Any]] = []
    monitor.add_event_listener(events.append)
    return monitor, events, entry


@pytest.mark.parametrize("charge", [False, True], ids=["defrost_only", "then_charge"])
async def test_the_defrosts_hot_water_stage_on_real_cycles(
    hass: HomeAssistant, charge: bool
) -> None:
    """A plant read once a minute (``INTERVAL``) through the cloud: the
    compressor status shows hot water for one cycle after a defrost and the
    counter falls. That is no charge; one that goes on is."""
    with _cloud_plant(hass) as (coordinator, cloud, clock):
        monitor, events, entry = await _monitor(hass, coordinator)
        _dhw(cloud, 357.42, 103.22)
        await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="defrost")
        for _ in range(5):
            await _cycle(coordinator, clock)
        _set(cloud, COMPRESSOR_STATUS, value="dhw")
        await _cycle(coordinator, clock)
        assert monitor.running
        if charge:
            for _ in range(int(DEFROST_TAIL.total_seconds() / INTERVAL) + 20):
                await _cycle(coordinator, clock)
            _dhw(cloud, 359.42, 103.72)
        else:
            _dhw(cloud, 357.30, 103.24)  # the heat the defrost took
        _set(cloud, COMPRESSOR_STATUS, value="heating")
        for _ in range(int(MAX_SETTLE.total_seconds() / INTERVAL) + 1):
            await _cycle(coordinator, clock)
        assert not monitor.running
        if charge:
            assert len(events) == 1
            assert events[0]["heat_kwh"] == pytest.approx(2.0)
            assert "reason" not in events[0]
        else:
            assert events == []
        for listener in entry.listeners:
            listener()
