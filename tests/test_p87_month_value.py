"""P87: performance factors of a finished month without the counters' statistics.

Without the counters' long-term statistics (a hybrid system's heat pump
without counters of its own, a new installation) the days of a month come
from the plant's recordings. The plant leaves an hour with negative energy
(a defrost that takes heat back from the hot water) out of its hours and
days, but nets it in its month value. A finished month therefore takes the
plant's month value once it is confirmed, like the recordings' periods
(P77); until then, or without one, it sums its days and names them
(``defrost_not_netted_days``). A month whose days all come from the
counters keeps their sum.

The long runs drive the recordings manager every hour over the change of a
month and of a year (with a restart of Home Assistant) against a simulated
plant (``test_p84_energy_periods.Plant``), with the performance history
attached to its view as in Home Assistant. Simulated data only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import performance_history
from custom_components.bosch_buderus_heating.performance_history import (
    COUNTERS,
    ELECTRICITY,
    HEAT,
    HEAT_PUMP_RECORDINGS,
    PerformanceHistory,
    Period,
)
from custom_components.bosch_buderus_heating.performance_sensors import (
    PerformanceFactorSensor,
)
from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from custom_components.bosch_buderus_heating.recordings import RecordingsView
from custom_components.bosch_buderus_heating.recordings.ledger import DailyValue
from custom_components.bosch_buderus_heating.recordings.manager import _MANAGERS
from tests.test_derived_values import air
from tests.test_hybrid_factors_from_recordings import PLANT as PLANT_KIND
from tests.test_p84_energy_periods import _plant, _restart
from tests.test_perf_hybrid_helpers import boiler_gateway
from tests.test_performance import View, _at, _engine, _span, local
from tests.test_recordings_core import Z

VIEW = "custom_components.bosch_buderus_heating.recordings.recordings_view"
NOVEMBER = date(2026, 11, 1)
LAST = date(2026, 11, 30)
DECEMBER = date(2026, 12, 1)


@pytest.fixture(autouse=True)
async def _stop_engines(hass: HomeAssistant):
    yield
    for engine in tuple(hass.data.get(performance_history._ENGINES, {}).values()):
        engine.stop()


def _november(
    monkeypatch: pytest.MonkeyPatch,
    *,
    month: bool = True,
    prefix: str = "",
    mode: str = "dhw",
) -> View:
    """Every day of November recorded (4 kWh of heat, 1 kWh electricity a
    day, 120/30 kWh), the plant's month value netting the defrost: 110 kWh
    of heat, 30 kWh electricity; three days of December."""
    heat, power = f"{prefix}{mode}_heat", f"{prefix}{mode}_electricity"
    days = {
        heat: _span(NOVEMBER, date(2026, 12, 3), 4.0),
        power: _span(NOVEMBER, date(2026, 12, 3), 1.0),
    }
    months = {heat: {NOVEMBER: 110.0}, power: {NOVEMBER: 30.0}} if month else None
    view = View(days, months, source="cloud")
    monkeypatch.setattr(VIEW, lambda _hass, _gateway: view)
    return view


async def _history(hass: HomeAssistant, freezer: FrozenDateTimeFactory):
    plant = air(hass, freezer)
    _at(plant, local(2026, 12, 4, 12, 0))
    engine = await _engine(plant)
    await engine.async_refresh(full=True)
    return plant, engine


async def test_a_finished_month_of_recorded_days_takes_the_plants_month_value(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _november(monkeypatch)
    plant, engine = await _history(hass, freezer)
    assert engine.report["statistics"] == "recorder_unavailable"
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None
    assert (previous.heat, previous.electricity) == (110.0, 30.0)
    assert (previous.days, previous.missing_days) == (30, 0)
    assert previous.defrost_not_netted_days == 0
    assert previous.heat_sources == {"cloud_recording"}
    # The year: November's month value and the three days of December.
    year = engine.value(Period.CURRENT_YEAR, "dhw")
    assert year is not None and year.heat == 110.0 + 3 * 4.0
    assert year.defrost_not_netted_days == 0
    # The month still running and yesterday sum their days, as before.
    current = engine.value(Period.CURRENT_MONTH, "dhw")
    assert current is not None and current.heat == 3 * 4.0
    yesterday = engine.value(Period.YESTERDAY, "dhw")
    assert yesterday is not None and yesterday.heat == 4.0
    sensor = PerformanceFactorSensor(
        plant.coordinator, engine, Period.PREVIOUS_MONTH, "dhw"
    )
    sensor._refresh()
    assert sensor.native_value == pytest.approx(110.0 / 30.0, abs=0.01)
    assert "defrost_not_netted_days" not in (sensor.extra_state_attributes or {})


async def test_without_a_confirmed_month_value_the_days_count_and_are_named(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _november(monkeypatch, month=False)
    plant, engine = await _history(hass, freezer)
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None and previous.heat == 120.0
    assert previous.defrost_not_netted_days == 30
    year = engine.value(Period.CURRENT_YEAR, "dhw")
    assert year is not None and year.defrost_not_netted_days == 30
    # Days of a month still running are no finished month.
    current = engine.value(Period.CURRENT_MONTH, "dhw")
    assert current is not None and current.defrost_not_netted_days == 0
    sensor = PerformanceFactorSensor(
        plant.coordinator, engine, Period.PREVIOUS_MONTH, "dhw"
    )
    sensor._refresh()
    assert sensor.native_value == pytest.approx(4.0)
    attributes = sensor.extra_state_attributes or {}
    assert attributes["defrost_not_netted_days"] == 30
    assert attributes["heat_kwh"] == 120.0
    assert "defrost_not_netted_days" in sensor._unrecorded_attributes


async def test_a_month_from_the_counters_keeps_their_days(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counters net the defrost: their days stay; one day of the
    recordings (Home Assistant off) makes it the plant's month value."""
    _november(monkeypatch)
    _, engine = await _history(hass, freezer)
    engine._counted[("dhw", HEAT)] = _span(NOVEMBER, LAST, 3.5)
    engine._counted[("dhw", ELECTRICITY)] = _span(NOVEMBER, LAST, 1.1)
    engine._counted_span.clear()
    engine._first.clear()
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None
    assert previous.heat == pytest.approx(30 * 3.5)
    assert previous.electricity == pytest.approx(30 * 1.1)
    assert previous.heat_sources == {COUNTERS}
    assert previous.defrost_not_netted_days == 0
    # 15 November without statistics: the recordings fill it (and its
    # neighbours), so the month takes the plant's value.
    for quantity in (HEAT, ELECTRICITY):
        del engine._counted[("dhw", quantity)][date(2026, 11, 15)]
    engine._counted_span.clear()
    engine._first.clear()
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None and (previous.heat, previous.electricity) == (
        110.0,
        30.0,
    )
    assert previous.defrost_not_netted_days == 0


async def test_heat_from_the_counters_with_recorded_electricity_keeps_the_days(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the heat leaves a defrost out: a day with the counters' heat and
    the recorded electricity (neither source has both) is netted."""
    view = _november(monkeypatch)
    del view.days["dhw_heat"]
    _, engine = await _history(hass, freezer)
    engine._counted[("dhw", HEAT)] = _span(NOVEMBER, LAST, 3.5)
    engine._counted_span.clear()
    engine._first.clear()
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None
    assert previous.heat == pytest.approx(30 * 3.5)
    assert previous.electricity == pytest.approx(30.0)
    assert previous.heat_sources == {COUNTERS}
    assert previous.defrost_not_netted_days == 0


async def test_a_missing_day_without_a_month_value_is_missing_and_named(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _november(monkeypatch, month=False)
    del view.days["dhw_heat"][date(2026, 11, 10)]
    _, engine = await _history(hass, freezer)
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None and previous.heat == 29 * 4.0
    assert (previous.days, previous.missing_days) == (29, 1)
    assert previous.defrost_not_netted_days == 29


async def test_a_month_with_a_partly_recorded_day_keeps_the_counters_day(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plant was not reachable for some hours of 20 November: its month
    value lacks them; the counters have that day, so the days count (the
    others from the recordings, named)."""
    view = _november(monkeypatch)
    partly = date(2026, 11, 20)
    daily = view.daily

    def with_partly_day(key: str, start: date, end: date) -> tuple[DailyValue, ...]:
        return tuple(
            replace(item, complete=False) if item.day == partly else item
            for item in daily(key, start, end)
        )

    monkeypatch.setattr(view, "daily", with_partly_day)
    _, engine = await _history(hass, freezer)
    engine._counted[("dhw", HEAT)] = {partly: 3.0}
    engine._counted[("dhw", ELECTRICITY)] = {partly: 0.8}
    engine._counted_span.clear()
    engine._first.clear()
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None
    assert previous.heat == pytest.approx(29 * 4.0 + 3.0)
    assert previous.electricity == pytest.approx(29 * 1.0 + 0.8)
    assert (previous.days, previous.missing_days) == (30, 0)
    assert previous.defrost_not_netted_days == 29
    # Without the counters of that day it is missing: the month value.
    engine._counted.clear()
    engine._counted_span.clear()
    engine._first.clear()
    previous = engine.value(Period.PREVIOUS_MONTH, "dhw")
    assert previous is not None and (previous.heat, previous.electricity) == (
        110.0,
        30.0,
    )


async def test_a_hybrid_heat_pumps_finished_month_takes_its_month_value(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hybrid system's heat pump without counters (``hp:*``): its own
    recordings under hs2, their month value once confirmed."""
    monkeypatch.setattr(PLANT_KIND, lambda _coordinator: PlantResult("hybrid"))
    plant = air(hass, freezer)
    _at(plant, local(2026, 12, 4, 12, 0))
    boiler_gateway(plant, heat=900.0, burner=1100.0)
    view = _november(monkeypatch, prefix="hs2_", mode="total")
    view.days["total_heat"] = _span(NOVEMBER, date(2026, 12, 3), 100.0)
    engine = await _engine(plant)
    await engine.async_refresh(full=True)
    sensor = PerformanceFactorSensor(
        plant.coordinator, engine, Period.PREVIOUS_MONTH, "total"
    )
    sensor._refresh()
    attributes = sensor.extra_state_attributes or {}
    assert attributes["basis"] == HEAT_PUMP_RECORDINGS
    assert attributes["heat_kwh"] == 110.0
    assert sensor.native_value == pytest.approx(110.0 / 30.0, abs=0.01)
    assert "defrost_not_netted_days" not in attributes
    # Without its month value: the days, named.
    view.months.clear()
    engine._load_recordings(engine.today())
    sensor._refresh()
    attributes = sensor.extra_state_attributes or {}
    assert attributes["heat_kwh"] == 120.0
    assert attributes["defrost_not_netted_days"] == 30


# ------------------------------------------------------------ long runs
class Run:
    """The recordings manager of a simulated plant and a performance
    history attached to its view, both run every hour."""

    def __init__(self, hass, freezer, monkeypatch, rec, plant, clock) -> None:
        self.hass, self.freezer = hass, freezer
        self.rec, self.plant, self.clock = rec, plant, clock
        self.view = RecordingsView(rec)
        monkeypatch.setattr(VIEW, lambda _hass, _gateway: self.view)
        self.heat_pump = air(hass, freezer)
        self.engine: PerformanceHistory | None = None
        self.seen: dict[tuple[Period, str], list[tuple[Any, ...]]] = {}

    async def start(self) -> None:
        self.freezer.move_to(self.clock())
        await self.rec.async_run("start")
        self.engine = PerformanceHistory(self.hass, self.heat_pump.coordinator)
        await self.engine.async_start(schedule=False)
        await self.engine.async_refresh(full=True)

    async def restart(self) -> None:
        """Home Assistant restarts: a new manager loads the saved state, a
        new history starts."""
        assert self.engine is not None
        self.engine.stop()
        self.rec = await _restart(self.hass, self.rec, self.plant, self.clock)
        self.view = RecordingsView(self.rec)
        await self.start()

    async def hours(self, count: int, watch: tuple[tuple[Period, str], ...]) -> None:
        for _ in range(count):
            self.clock.now += timedelta(hours=1)
            self.freezer.move_to(self.clock())
            await self.rec.async_run("hourly")
            assert self.engine is not None
            await self.engine.async_refresh()
            self.check(watch)

    def check(self, watch: tuple[tuple[Period, str], ...]) -> None:
        assert self.engine is not None
        for period, mode in watch:
            found = self.engine.value(period, mode, self.clock())
            if found is None:
                continue
            assert found.heat >= 0 and found.electricity >= 0, (period, mode, found)
            self.seen.setdefault((period, mode), []).append(
                (
                    self.clock().astimezone(Z),
                    found.start,
                    round(found.heat, 2),
                    round(found.electricity, 2),
                    found.defrost_not_netted_days,
                    found.missing_days,
                )
            )

    def month(self, key: str, first: date) -> float:
        return self.plant.month(key, first)[0]

    def days(self, key: str, first: date, last: date) -> float:
        return sum(item.y for item in self.rec.daily(key, first, last))


def _settled(seen: list[tuple[Any, ...]], start: date) -> list[tuple[Any, ...]]:
    """The values shown for a period starting at ``start``; once one is no
    longer provisional (no day missing, none unnetted) it never changes."""
    values = [item for item in seen if item[1] == start]
    assert values
    final = [index for index, item in enumerate(values) if not any(item[4:])]
    assert final, values[-3:]
    tail = {item[2:] for item in values[final[0] :]}
    assert len(tail) == 1, sorted(tail)
    return values


@pytest.mark.parametrize("lag", [0, 1])
async def test_a_month_change_settles_on_the_plants_month_value(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    lag: int,
) -> None:
    hass.data.pop(_MANAGERS, None)
    rec, plant, clock = await _plant(
        hass, datetime(2026, 11, 29, 10, 20, tzinfo=Z), lag=lag
    )
    run = Run(hass, freezer, monkeypatch, rec, plant, clock)
    await run.start()
    watch = tuple(
        (period, mode)
        for period in (Period.PREVIOUS_MONTH, Period.CURRENT_YEAR)
        for mode in ("total", "ch", "dhw")
    )
    await run.hours(24 * 5, watch)
    november = _settled(run.seen[(Period.PREVIOUS_MONTH, "dhw")], NOVEMBER)
    provisional = [item for item in november if item[4]]
    print("PROVISIONAL", lag, provisional[:3])
    # Shown at once after the end of the month, from the days, then netted.
    assert provisional and provisional[0][0] < datetime(2026, 12, 1, 3, tzinfo=Z)
    final = november[-1]
    assert final[2] == run.month("dhw_heat", NOVEMBER)
    assert final[2] < run.days("dhw_heat", NOVEMBER, LAST)
    assert all(item[2] >= final[2] for item in provisional)
    heat = {
        mode: run.seen[(Period.PREVIOUS_MONTH, mode)][-1][2]
        for mode in ("total", "ch", "dhw")
    }
    assert heat["total"] == pytest.approx(heat["ch"] + heat["dhw"], abs=1.0)
    for mode in ("total", "ch", "dhw"):
        _settled(run.seen[(Period.PREVIOUS_MONTH, mode)], NOVEMBER)
    # The current year: the plant's months and the days of December.
    year = run.seen[(Period.CURRENT_YEAR, "dhw")][-1]
    months = sum(run.month("dhw_heat", date(2026, m, 1)) for m in (9, 10, 11))
    today = run.engine.today(clock())  # type: ignore[union-attr]
    december = run.days("dhw_heat", DECEMBER, today - timedelta(days=1))
    assert year[2] == pytest.approx(months + december, abs=0.01)
    assert year[4] == 0
    run.engine.stop()  # type: ignore[union-attr]
    run.rec.stop()


async def test_a_year_change_with_a_restart_settles_on_the_plants_months(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    hass.data.pop(_MANAGERS, None)
    rec, plant, clock = await _plant(
        hass, datetime(2026, 12, 30, 10, 20, tzinfo=Z), lag=0
    )
    run = Run(hass, freezer, monkeypatch, rec, plant, clock)
    await run.start()
    watch = tuple(
        (period, mode)
        for period in (Period.PREVIOUS_MONTH, Period.PREVIOUS_YEAR, Period.CURRENT_YEAR)
        for mode in ("total", "dhw")
    )
    # To 1 January 00:20, the first read after the end of the year.
    await run.hours(38, watch)
    assert clock().astimezone(Z) == datetime(2027, 1, 1, 0, 20, tzinfo=Z)
    # Home Assistant restarts while December waits for its month value.
    clock.now += timedelta(minutes=5)
    await run.restart()
    clock.now -= timedelta(minutes=5)
    run.check(watch)
    await run.hours(24 * 4, watch)
    december = _settled(run.seen[(Period.PREVIOUS_MONTH, "dhw")], DECEMBER)
    assert december[-1][2] == run.month("dhw_heat", DECEMBER)
    year = _settled(run.seen[(Period.PREVIOUS_YEAR, "dhw")], date(2026, 1, 1))
    months = sum(run.month("dhw_heat", date(2026, m, 1)) for m in (9, 10, 11, 12))
    assert year[-1][2] == pytest.approx(months)
    _settled(run.seen[(Period.PREVIOUS_YEAR, "total")], date(2026, 1, 1))
    # The new year starts from its own days, never from 2026.
    current = [
        item
        for item in run.seen[(Period.CURRENT_YEAR, "dhw")]
        if item[1] == date(2027, 1, 1)
    ]
    assert current and current[-1][4] == 0
    assert current[-1][2] == pytest.approx(
        run.days("dhw_heat", date(2027, 1, 1), date(2027, 1, 3)), abs=0.01
    )
    run.engine.stop()  # type: ignore[union-attr]
    run.rec.stop()
