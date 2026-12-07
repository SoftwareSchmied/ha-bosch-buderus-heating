"""P77: energy "yesterday" from one source, days the plant recorded only
partly, and the hours a defrost leaves out.

Numbers of a real heat pump, ten days with 35 defrosts and an outage
(``fixtures/p77_defrost_days.json``, numbers only): the plant leaves an hour
with negative energy (a defrost takes heat back from the hot water) out of
its hourly recording, so its days of hot water are too high and heating
plus hot water is more than the total; its own month value nets them
(November: heating 1786 + hot water 119 = total 1905 kWh, while the days
sum to 128.72 kWh of hot water). On 1 December the plant was not reachable
for six hours: 18 of 24 hours recorded.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.performance_history import (
    PerformanceHistory,
    Period,
)
from custom_components.bosch_buderus_heating.recordings import (
    Period as RecordedPeriod,
)
from custom_components.bosch_buderus_heating.recordings import RecordingsView
from custom_components.bosch_buderus_heating.recordings.ledger import Ledger
from custom_components.bosch_buderus_heating.recordings.periods import (
    MONTH_CONFIRM_DAYS,
    period_value,
)
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from tests.test_derived_values import air
from tests.test_recordings_core import Z, days, hours, local, months, read
from tests.test_recordings_manager import Clock, Driver, key, manager

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "p77_defrost_days.json").read_text("utf-8")
)
FIRST = date(2026, 11, 24)
DAYS = [FIRST + timedelta(days=offset) for offset in range(10)]
OUTAGE = date(2026, 12, 1)
# Every slot read more than 48 hours after its end: final.
READ = local(2026, 12, 7) + timedelta(minutes=20)
MODES = ("total", "ch", "dhw")


def _ledgers() -> dict[str, Ledger]:
    """The plant's answers as one local read: the days of 1 to 23 November,
    the hours of the ten days and the plant's November value."""
    found: dict[str, Ledger] = {}
    for name, values in FIXTURE["hours"].items():
        ledger = Ledger(BY_KEY[name])
        read(
            ledger,
            READ,
            days(date(2026, 11, 1), [tuple(item) for item in FIXTURE["days"][name]]),
            hours(local(2026, 11, 24), [tuple(item) for item in values]),
            months(date(2026, 11, 1), [tuple(FIXTURE["november"][name])]),
        )
        found[name] = ledger
    return found


def test_the_plant_nets_the_defrost_in_its_month_not_in_its_days() -> None:
    found = _ledgers()
    heating, hot_water, total = (
        found[f"{mode}_heat"] for mode in ("ch", "dhw", "total")
    )
    # 30 November: four hours of hot water left out (each a defrost).
    cell = hot_water.day(date(2026, 11, 30))
    assert cell is not None and cell[0] == pytest.approx(10.29) and cell[1] == 20
    # The plant's days do not add up: 4.35 kWh more heating plus hot water
    # than total over the ten days, on every day.
    differences = [
        total.days[day.isoformat()][0]
        - heating.days[day.isoformat()][0]
        - hot_water.days[day.isoformat()][0]
        for day in DAYS
    ]
    assert all(item < 0 for item in differences)
    assert sum(differences) == pytest.approx(-4.35, abs=0.02)
    # Summed from its days, November's hot water would be 128.72 kWh.
    november = hot_water.daily(date(2026, 11, 1), date(2026, 11, 30))
    assert sum(item.y for item in november) == pytest.approx(128.72, abs=0.01)
    # The previous month is the plant's month value: 119 kWh, and heating
    # plus hot water is the total.
    today = date(2026, 12, 4)
    values = {
        name: period_value(found[name], RecordedPeriod.PREVIOUS_MONTH, today)
        for name in ("ch_heat", "dhw_heat", "total_heat")
    }
    assert all(
        item is not None and item.final and item.resolution == "monthly"
        for item in values.values()
    )
    assert values["dhw_heat"].y == 119.0  # type: ignore[union-attr]
    assert values["ch_heat"].y + values["dhw_heat"].y == values["total_heat"].y  # type: ignore[union-attr]
    # The current year adds the plant's month to the days of December.
    year = period_value(hot_water, RecordedPeriod.CURRENT_YEAR, today)
    assert year is not None and year.y == pytest.approx(
        119.0 + sum(hot_water.days[day.isoformat()][0] for day in DAYS[7:])
    )


def test_a_month_value_not_confirmed_yet_keeps_the_previous_month_waiting() -> None:
    """Right after the end of a month its value may still be the one read
    during the month: the sum of the days stands in, not final, so a past
    month waits; after MONTH_CONFIRM_DAYS days the days count as before."""
    hot_water = _ledgers()["dhw_heat"]
    hot_water.months["2026-11-01"][4] = False
    waiting = period_value(hot_water, RecordedPeriod.PREVIOUS_MONTH, date(2026, 12, 2))
    assert waiting is not None and not waiting.final
    assert waiting.y == pytest.approx(128.72, abs=0.01)
    later = date(2026, 12, 1) + timedelta(days=MONTH_CONFIRM_DAYS)
    after = period_value(hot_water, RecordedPeriod.PREVIOUS_MONTH, later)
    assert after is not None and after.final and after.resolution == "daily"
    # Other quantities keep the sum of their days (no defrost there).
    starts = Ledger(BY_KEY["total_starts"])
    read(
        starts,
        READ,
        days(date(2026, 11, 1), [(3.0, 24)] * 30),
        months(date(2026, 11, 1), [(95.0, 1)]),
        unit=None,
    )
    month = period_value(starts, RecordedPeriod.PREVIOUS_MONTH, date(2026, 12, 4))
    assert month is not None and month.y == 90.0 and month.resolution == "daily"


async def _manager(hass: HomeAssistant, today: date):
    clock = Clock(local(today.year, today.month, today.day, 10) + timedelta(minutes=20))
    rec = await manager(hass, clock)
    rec.ledgers = _ledgers()
    for name in rec.ledgers:
        rec.local_paths[BY_KEY[name].path] = ["ok", clock().timestamp()]
    return rec, clock


async def test_a_day_the_plant_recorded_partly_is_shown_and_marked(
    hass: HomeAssistant,
) -> None:
    rec, clock = await _manager(hass, date(2026, 12, 2))
    # A defrost leaves out an hour of one series, an outage every series.
    assert [rec.day_hours_recorded(day) for day in DAYS] == [24] * 7 + [18, 24, 24]
    assert [rec.day_complete(day) for day in DAYS] == [True] * 7 + [False] * 1 + [
        True
    ] * 2
    found = {item.day: item for item in rec.daily("dhw_heat", FIRST, DAYS[-1])}
    assert not found[OUTAGE].complete and found[date(2026, 11, 30)].complete
    electricity = {
        item.day: item for item in rec.daily("ch_electricity", FIRST, OUTAGE)
    }
    assert not electricity[OUTAGE].complete
    specs = {spec.key: spec for spec in rec.specs()}
    yesterday = specs["heatSources:emon:dhw:outputProduced:yesterday"]
    month = specs["heatSources:emon:dhw:outputProduced:current_month"]
    compressor = specs["heatSources:emon:total:compressor:yesterday"]
    for spec in (yesterday, month, compressor):
        rec.request(spec.key)
    rec._publish_all(clock(), Z)
    shown = rec.shown(yesterday)
    # Still shown as the plant recorded it, with its hours.
    assert shown is not None and shown.value == pytest.approx(10.09)
    assert shown.hours == (18, 24, 14)
    shown_month = rec.shown(month)
    assert shown_month is not None and shown_month.incomplete_days == 1
    sensor = RecordingPeriodSensor.__new__(RecordingPeriodSensor)
    sensor._manager, sensor._spec = rec, compressor
    attributes = sensor.extra_state_attributes
    assert attributes["hours_recorded"] == 18
    assert attributes["hours_in_day"] == 24
    assert attributes["hours_with_value"] == 18
    assert "incomplete_days" not in attributes
    # The day before: complete, four hours of hot water left out (defrosts).
    clock.now -= timedelta(days=1)
    rec._publish_all(clock(), Z)
    shown = rec.shown(yesterday)
    assert shown is not None and shown.hours == (24, 24, 20)
    assert rec.shown(month) is not None and rec.shown(month).incomplete_days == 0  # type: ignore[union-attr]
    sensor._spec = month
    assert "incomplete_days" not in sensor.extra_state_attributes
    rec.stop()


async def test_a_value_from_the_counters_names_no_hours(hass: HomeAssistant) -> None:
    from custom_components.bosch_buderus_heating.recordings.periods import (
        PeriodValue,
    )

    rec, clock = await _manager(hass, date(2026, 12, 2))
    spec = next(
        item
        for item in rec.specs()
        if item.key == "heatSources:emon:dhw:outputProduced:yesterday:calculated"
    )
    rec._counted = {
        (spec.measure.key, spec.period): PeriodValue(
            OUTAGE,
            OUTAGE + timedelta(days=1),
            9.03,
            1.0,
            True,
            "hourly",
            frozenset({"counters"}),
        )
    }
    rec.request(spec.key)
    rec._publish_all(clock(), Z)
    shown = rec.shown(spec)
    assert shown is not None and shown.value == 9.03 and shown.hours is None
    rec.stop()


async def test_the_month_just_ended_is_read_again_until_its_value_is_confirmed(
    hass: HomeAssistant,
) -> None:
    """The hourly reads bring no month value: in the first days of a month
    an energy series whose last month is not confirmed yet is read with its
    history again, until it is."""
    clock = Clock(local(2026, 12, 1, 0) + timedelta(minutes=20))
    driver = Driver(clock)
    rec = await manager(hass, clock, [driver])
    await rec.async_run("start")
    rec.request(key("total_heat", RecordedPeriod.PREVIOUS_MONTH))
    path = BY_KEY["total_heat"].path
    ledger = rec.ledgers["total_heat"]
    ledger.months["2026-11-01"] = [700.0, 1.0, "local", 0, False]

    async def hourly() -> list[dict[str, str]]:
        driver.requests.clear()
        clock.now += timedelta(hours=1)
        await rec.async_run("hourly")
        return [query for name, query in driver.requests if name == path]

    assert await hourly() == [{"sampleRate": "all"}]
    ledger.months["2026-11-01"][4] = True  # confirmed
    assert [query["sampleRate"] for query in await hourly()] == ["PT1H"]
    ledger.months["2026-11-01"][4] = False
    heat = BY_KEY["total_heat"]
    last = date(2026, 12, MONTH_CONFIRM_DAYS)
    assert rec._month_open(heat, last)
    assert not rec._month_open(heat, last + timedelta(days=1))
    # Only energy: a temperature is not read again for its month.
    outdoor = rec.ledgers["outdoor_temperature"]
    outdoor.months["2026-11-01"] = [90.0, 1.0, "local", 0, False]
    assert not rec._month_open(BY_KEY["outdoor_temperature"], last)
    rec.stop()


async def test_ten_days_of_performance_from_one_source(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    """Heat and electricity of a day from the counters, where they have
    both: heating plus hot water is the total (the counters net the
    defrost), and the day of the outage is no longer counted from the
    recording's 18 hours."""
    rec, _clock = await _manager(hass, date(2026, 12, 4))
    view = RecordingsView(rec)
    monkeypatch.setattr(
        "custom_components.bosch_buderus_heating.recordings.recordings_view",
        lambda _hass, _gateway: view,
    )
    plant = air(hass, freezer)
    await hass.config.async_update(time_zone="Europe/Berlin")
    engine = PerformanceHistory(hass, plant.coordinator)
    await engine.async_start(schedule=False)
    engine._attach_recordings()
    engine._load_recordings(date(2026, 12, 4))
    engine.history_read = True
    for name, values in FIXTURE["counters"].items():
        mode, _, quantity = name.partition("_")
        engine._counted[(mode, quantity)] = dict(zip(DAYS, values, strict=True))

    def yesterday(day: date, mode: str):
        return engine.value(
            Period.YESTERDAY,
            mode,
            local(day.year, day.month, day.day, 12) + timedelta(days=1),
        )

    differences = []
    for day in DAYS:
        values = {mode: yesterday(day, mode) for mode in MODES}
        assert all(
            item is not None
            and item.heat_sources == item.electricity_sources == {"counters"}
            for item in values.values()
        ), day
        heat = {mode: item.heat for mode, item in values.items()}  # type: ignore[union-attr]
        power = {mode: item.electricity for mode, item in values.items()}  # type: ignore[union-attr]
        differences.append(heat["total"] - heat["ch"] - heat["dhw"])
        assert abs(differences[-1]) <= 0.3, day
        assert power["total"] == pytest.approx(power["ch"] + power["dhw"], abs=0.1)
    assert abs(sum(differences)) <= 0.2  # the plant's days: -4.35
    heating = yesterday(OUTAGE, "ch")
    assert heating is not None and heating.ratio == pytest.approx(4.37, abs=0.01)
    # Without the counters of that day, its recording (18 hours) is no day.
    for item in ("heat", "electricity"):
        del engine._counted[("ch", item)][OUTAGE]
    engine._first.clear()
    assert yesterday(OUTAGE, "ch") is None
    # Left out: 1 December and 11 November (21 hours recorded).
    assert engine.diagnostics()["days_recorded_incomplete"]["ch_heat"] == 2
    # Without any counters a complete day comes from the recordings, both.
    engine._counted.clear()
    engine._counted_span.clear()
    engine._first.clear()
    recorded = yesterday(date(2026, 11, 30), "ch")
    assert recorded is not None
    assert recorded.heat_sources == recorded.electricity_sources == {"local_recording"}
    assert recorded.heat == pytest.approx(72.98)
    assert recorded.electricity == pytest.approx(16.33, abs=0.01)
    engine.stop()
    rec.stop()
