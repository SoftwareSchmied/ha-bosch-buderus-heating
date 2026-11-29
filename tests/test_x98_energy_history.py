"""X98: the energy history behind the performance factors (review 10-03,
10-05, 10-06).

A mode whose counters were not read in the last half hour before midnight
does not start the new day from its old reading; a day of the plant's
recordings with a gap in one part of the electricity is a gap; the stored
last shown counter numbers of a removed gateway are dropped.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.performance_history import (
    MIDNIGHT,
    Period,
)
from tests.test_derived_values import _COORDINATORS, DHW, air
from tests.test_performance import _at, _engine, counters, local


@pytest.fixture(autouse=True)
async def _stop_coordinators() -> AsyncGenerator[None]:
    yield
    while _COORDINATORS:
        await _COORDINATORS.pop().async_shutdown()


async def test_a_mode_paused_since_the_evening_does_not_start_the_day(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Review 10-03: the hot water collection is last read at 21:00 (its
    reading stays within its validity limit), the total goes on. The hot
    water of 21:00 to midnight must not land in the new day."""
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 14, 21, 0))
    engine = await _engine(plant)
    counters(plant, 1600.0, 400.0)
    counters(plant, 380.0, 100.0, DHW)
    engine.sync()
    for _ in range(35):  # 21:05 .. 23:55: only the total is read
        plant.later(5)
        counters(plant, 1600.0, 400.0)
        engine.sync()
    assert engine._live_at["dhw"] < engine._live_at["total"]
    plant.later(5)  # 00:00, the first reading of the day; hot water read again
    counters(plant, 1600.2, 400.05)
    counters(plant, 382.0, 100.5, DHW)
    engine.sync()
    assert engine._baseline_method == MIDNIGHT
    assert engine._baseline["total"] == pytest.approx((1600.0, 400.0))
    assert "dhw" not in engine._baseline  # not the reading of 21:00
    plant.later(60)
    counters(plant, 1601.6, 400.37)
    counters(plant, 382.4, 100.6, DHW)
    engine.sync()
    total = engine.value(Period.TODAY, "total")
    assert total is not None and total.heat == pytest.approx(1.6)
    # Without a statistic at midnight the hot water of today stays unknown
    # (never the evening's 2 kWh as today's).
    assert engine.value(Period.TODAY, "dhw") is None
    assert engine.diagnostics()["today_start_lookup"] == "recorder_unavailable"


async def test_the_times_per_mode_survive_a_restart(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 14, 21, 0))
    engine = await _engine(plant)
    counters(plant, 1600.0, 400.0)
    counters(plant, 380.0, 100.0, DHW)
    engine.sync()
    plant.later(170)  # 23:50
    counters(plant, 1600.0, 400.0)
    engine.sync()
    row = engine._store.get(engine._key)
    assert row is not None and set(row["last_times"]) == {"total", "dhw"}
    again = await _engine(plant)
    assert again._live_at == engine._live_at
    plant.later(10)  # 00:00
    counters(plant, 1600.1, 400.02)
    again.sync()
    assert set(again._baseline) == {"total"}


async def test_a_mode_no_longer_read_never_waits_for_a_statistic(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A mode last read days ago (its collection went away) is no part of
    the day's start and asks for no statistic, neither at midnight nor in
    the hourly refreshes."""
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 14, 23, 50))
    engine = await _engine(plant)
    engine._restore(
        {
            "day": "2026-11-14",
            "baseline": {},
            "method": None,
            "last_at": plant.at.timestamp(),
            "last": {"total": [1600.0, 400.0], "dhw": [380.0, 100.0]},
            "last_times": {
                "total": plant.at.timestamp(),
                "dhw": local(2026, 11, 10, 12, 0).timestamp(),
            },
        }
    )
    plant.stale_cloud(DHW)
    plant.later(10)  # 00:00
    counters(plant, 1600.1, 400.02)
    engine.sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert engine._baseline_method == MIDNIGHT
    assert set(engine._baseline) == {"total"}
    assert engine._lookup is None  # no statistic asked for
    assert not engine._baseline_missing()


async def test_an_older_row_without_times_counts_its_modes_at_last_at(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 14, 23, 50))
    engine = await _engine(plant)
    engine._restore(
        {
            "day": "2026-11-14",
            "baseline": {},
            "method": None,
            "last_at": plant.at.timestamp(),
            "last": {"total": [1600.0, 400.0], "dhw": [380.0, 100.0]},
        }
    )
    assert engine._live_at == {"total": plant.at, "dhw": plant.at}
    plant.later(10)
    counters(plant, 1600.1, 400.02)
    engine.sync()
    assert set(engine._baseline) == {"total", "dhw"}
