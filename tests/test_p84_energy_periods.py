"""P84: the plant's energy periods in long runs of simulated time.

A local plant that records like the real one (test_p77_defrost_days):
hours with negative hot water energy (a defrost) are left out of its hours
and days but netted in its months; the month just ended carries its netted
value only some hours after its end. The manager runs every hour over the
change of a month and of a year, with restarts in between.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.manager import (
    _MANAGERS,
    RecordingsManager,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_PATH
from tests.test_recordings_core import Z, days, hours, months, recording
from tests.test_recordings_manager import GW, Clock, Coordinator, manager

ENERGY = (
    "total_heat",
    "ch_heat",
    "dhw_heat",
    "total_compressor",
    "ch_compressor",
    "dhw_compressor",
    "total_eheater",
    "ch_eheater",
    "dhw_eheater",
)
FIRST = date(2026, 9, 1)
HOUR = 3600


def _next_month(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1)


class Plant:
    """Hourly energy of a heat pump with a defrost every eleventh hour.

    outage: UTC hour starts in which every series records nothing.
    lag: hours after the end of a month before the plant's month value
    nets the defrost (before: the sum of its recorded hours)."""

    def __init__(self, clock: Clock, *, lag: int = 2) -> None:
        self.clock, self.lag = clock, lag
        self.outage: set[int] = set()
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def true(self, key: str, start: int) -> float:
        defrost = (start // HOUR) % 11 == 5
        mode, _, kind = key.partition("_")
        if kind == "eheater":
            return 0.0
        if kind == "compressor":
            return {"ch": 0.5, "dhw": 0.2, "total": 0.7}[mode]
        ch, dhw = 2.0, (-0.4 if defrost else 0.6)
        return {"ch": ch, "dhw": dhw, "total": ch + dhw}[mode]

    def hour(self, key: str, start: int) -> tuple[float, int]:
        """As the plant records an hour: nothing for a negative one."""
        if start in self.outage:
            return 0.0, 0
        value = self.true(key, start)
        return (0.0, 0) if value < 0 else (round(value, 2), 1)

    @staticmethod
    def starts(first: date, after: date) -> range:
        begin = int(datetime.combine(first, datetime.min.time(), Z).timestamp())
        end = int(datetime.combine(after, datetime.min.time(), Z).timestamp())
        return range(begin, end, HOUR)

    def now_hour(self) -> int:
        now = int(self.clock().timestamp())
        return now - now % HOUR

    def day(self, key: str, day: date) -> tuple[float, int]:
        y, c = 0.0, 0
        for start in self.starts(day, day + timedelta(days=1)):
            if start > self.now_hour():
                break
            value, count = self.hour(key, start)
            y, c = y + value, c + count
        return round(y, 2), c

    def month(self, key: str, first: date) -> tuple[float, int]:
        after = _next_month(first)
        end = datetime.combine(after, datetime.min.time(), Z)
        if self.clock() < end + timedelta(hours=self.lag):
            # Running (or just ended): the sum of its recorded hours.
            y = sum(
                self.hour(key, start)[0]
                for start in self.starts(first, after)
                if start <= self.now_hour()
            )
            return round(y), 1
        y = sum(
            self.true(key, start)
            for start in self.starts(first, after)
            if start not in self.outage
        )
        return round(y), 1

    async def read_explicit(self, request):
        query = dict(request.query)
        self.requests.append((request.path, query))
        series = BY_PATH[request.path]
        if series.key not in ENERGY:
            return ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND)
        now = self.clock().astimezone(Z)
        current = now.replace(minute=0, second=0, microsecond=0)
        groups = []
        if query["sampleRate"] == "all":
            month_values = []
            month = FIRST
            while month <= now.date().replace(day=1):
                month_values.append(self.month(series.key, month))
                month = _next_month(month)
            groups.append(months(FIRST, month_values))
            span = (now.date() - FIRST).days + 1
            groups.append(
                days(
                    FIRST,
                    [self.day(series.key, FIRST + timedelta(d)) for d in range(span)],
                )
            )
            start = datetime.combine(
                now.date() - timedelta(days=9), datetime.min.time(), Z
            )
        else:
            start = datetime.combine(
                date.fromisoformat(query["startDate"]), datetime.min.time(), Z
            )
        values = [
            self.hour(series.key, moment)
            for moment in range(
                int(start.timestamp()), int(current.timestamp()) + 1, HOUR
            )
        ]
        groups.append(hours(start, values, end=current))
        return ReadResult(
            request,
            ReadState.SUCCESS,
            200,
            observation=SimpleNamespace(data=recording(*groups, unit="kWh")),
        )


async def _plant(hass: HomeAssistant, start: datetime, **kwargs):
    clock = Clock(start)
    plant = Plant(clock, **kwargs)
    rec = await manager(hass, clock, [plant])
    return rec, plant, clock


def _request_all(rec) -> dict[tuple[str, Period], Any]:
    specs = {}
    for spec in rec.specs():
        if spec.method == "recording" and spec.measure.key in (
            "total_heat",
            "ch_heat",
            "dhw_heat",
            "total_electricity",
        ):
            rec.request(spec.key)
            specs[(spec.measure.key, spec.period)] = spec
    return specs


async def _hourly(rec, plant, clock, count: int, check=None) -> list[int]:
    """Hourly runs; the number of reads with the whole history per run."""
    whole = []
    for _ in range(count):
        clock.now += timedelta(hours=1)
        plant.requests.clear()
        await rec.async_run("hourly")
        whole.append(
            sum(
                1
                for path, q in plant.requests
                if q["sampleRate"] == "all" and BY_PATH[path].key in ENERGY
            )
        )
        if check is not None:
            check()
    return whole


async def test_a_month_change_reads_the_month_again_until_it_is_confirmed(
    hass: HomeAssistant,
) -> None:
    rec, plant, clock = await _plant(
        hass, datetime(2026, 11, 28, 10, 20, tzinfo=Z), lag=0
    )
    await rec.async_run("start")
    specs = _request_all(rec)
    seen: list[tuple[str, float]] = []

    def check() -> None:
        for (measure, period), spec in specs.items():
            shown = rec.shown(spec)
            if shown is not None:
                assert shown.value >= 0, (measure, period, shown)
        shown = rec.shown(specs[("dhw_heat", Period.PREVIOUS_MONTH)])
        if shown is not None:
            seen.append((shown.start.isoformat(), round(shown.value, 2)))

    whole = await _hourly(rec, plant, clock, 24 * 7, check)
    print("WHOLE", whole)
    print("SEEN", sorted(set(seen)))
    # Before 1 December nothing is read again; afterwards a few runs only.
    assert sum(whole[:37]) == 0, whole[:40]
    assert 0 < sum(whole) <= 9 * 4, whole
    values = [value for start, value in seen if start == "2026-11-01"]
    assert values
    assert len(set(values)) == 1, sorted(set(values))
    assert values[-1] == plant.month("dhw_heat", date(2026, 11, 1))[0]
    total = rec.shown(specs[("total_heat", Period.PREVIOUS_MONTH)])
    heating = rec.shown(specs[("ch_heat", Period.PREVIOUS_MONTH)])
    assert total.value == pytest.approx(heating.value + values[-1], abs=1.0)
    rec.stop()


async def _restart(hass: HomeAssistant, rec, plant, clock) -> RecordingsManager:
    """Home Assistant restarts: the state is saved, a new manager loads it."""
    await rec.async_close()
    new = RecordingsManager(hass, rec.entry, GW, now=clock)
    coordinator = Coordinator(hass, rec.entry, [plant])
    new.attach(coordinator)
    new._test_coordinator = coordinator
    hass.data.setdefault(_MANAGERS, {})[(rec.entry.entry_id, GW)] = new
    await new.async_start(schedule=False)
    return new


async def test_a_year_change_with_a_restart_while_the_month_is_read_again(
    hass: HomeAssistant,
) -> None:
    rec, plant, clock = await _plant(
        hass, datetime(2026, 12, 29, 10, 20, tzinfo=Z), lag=0
    )
    await rec.async_run("start")
    specs = _request_all(rec)
    shown_years: list[tuple[str, str, float]] = []

    def check() -> None:
        for (measure, period), spec in specs.items():
            shown = rec.shown(spec)
            if shown is None:
                continue
            assert shown.value >= 0, (measure, period, shown)
            if measure == "dhw_heat" and period in (
                Period.CURRENT_YEAR,
                Period.PREVIOUS_YEAR,
            ):
                shown_years.append(
                    (period.value, shown.start.isoformat(), round(shown.value, 2))
                )

    # To 1 January 00:20 (the first read after the end of the year).
    await _hourly(rec, plant, clock, 62, check)
    assert clock().astimezone(Z) == datetime(2027, 1, 1, 0, 20, tzinfo=Z)
    # Home Assistant restarts while December waits for its confirmation.
    clock.now += timedelta(minutes=5)
    rec = await _restart(hass, rec, plant, clock)
    specs = _request_all(rec)
    await rec.async_run("start")
    clock.now -= timedelta(minutes=5)
    whole = await _hourly(rec, plant, clock, 24 * 4, check)
    assert sum(whole[3:]) == 0, whole
    december = date(2026, 12, 1)
    expected = {
        name: plant.month(name, december)[0] for name in ("ch_heat", "dhw_heat")
    }
    previous = {
        name: rec.shown(specs[(name, Period.PREVIOUS_MONTH)])
        for name in ("ch_heat", "dhw_heat", "total_heat")
    }
    assert previous["dhw_heat"].start == december
    assert previous["dhw_heat"].value == expected["dhw_heat"]
    assert previous["total_heat"].value == pytest.approx(
        previous["ch_heat"].value + previous["dhw_heat"].value, abs=1.0
    )
    year = rec.shown(specs[("dhw_heat", Period.PREVIOUS_YEAR)])
    months_2026 = sum(
        plant.month("dhw_heat", date(2026, month, 1))[0] for month in range(9, 13)
    )
    assert year.start == date(2026, 1, 1)
    assert year.value == pytest.approx(months_2026)
    current = rec.shown(specs[("dhw_heat", Period.CURRENT_YEAR)])
    assert current.start == date(2027, 1, 1)
    # The previous year changes once, from no value to 2026 (never back).
    previous_years = [item for item in shown_years if item[0] == "previous_year"]
    assert len({item[1:] for item in previous_years}) == 1, sorted(set(previous_years))
    rec.stop()


@pytest.mark.parametrize(
    ("day", "length"), [(date(2026, 10, 25), 25), (date(2027, 3, 28), 23)]
)
async def test_a_day_of_a_change_of_summer_time_is_complete(
    hass: HomeAssistant, day: date, length: int
) -> None:
    start = datetime.combine(day - timedelta(days=2), datetime.min.time(), Z)
    rec, plant, clock = await _plant(hass, start + timedelta(hours=10, minutes=20))
    await rec.async_run("start")
    specs = _request_all(rec)
    await _hourly(rec, plant, clock, 24 * 3)
    assert rec.day_hours_recorded(day) == length
    assert rec.day_complete(day)
    shown = rec.shown(specs[("total_heat", Period.YESTERDAY)])
    assert shown is not None and shown.start == day
    assert shown.hours == (length, length, length)
    assert shown.value == pytest.approx(
        sum(
            plant.hour("total_heat", start)[0]
            for start in plant.starts(day, day + timedelta(days=1))
        )
    )
    rec.stop()


class CloudPlant:
    """The same plant through the cloud: an interval of a day holds its
    hours, of a month its days, of a year its months."""

    def __init__(self, plant: Plant) -> None:
        self.plant = plant
        self.calls: list[tuple[str, str]] = []

    async def get_recording(self, gateway_id: str, path: str, interval: str):
        self.calls.append((path, interval))
        key = BY_PATH[path].key
        plant = self.plant
        if len(interval) == 10:
            day = date.fromisoformat(interval)
            rows = [
                plant.hour(key, start) if start <= plant.now_hour() else (0.0, 0)
                for start in plant.starts(day, day + timedelta(days=1))
            ]
        elif len(interval) == 7:
            first = date(int(interval[:4]), int(interval[5:]), 1)
            today = plant.clock().astimezone(Z).date()
            rows = []
            day = first
            while day < _next_month(first):
                rows.append(plant.day(key, day) if day <= today else (0.0, 0))
                day += timedelta(days=1)
        else:
            year = int(interval)
            this = plant.clock().astimezone(Z).date().replace(day=1)
            rows = [
                plant.month(key, date(year, month, 1))
                if FIRST <= date(year, month, 1) <= this
                else (0.0, 0)
                for month in range(1, 13)
            ]
        return {
            "type": "yRecording",
            "unitOfMeasure": "kWh",
            "recording": [{"y": y, "c": c} for y, c in rows],
        }


@pytest.mark.parametrize("lag", [0, 2])
async def test_the_cloud_confirms_the_month_just_ended_within_its_days(
    hass: HomeAssistant, lag: int
) -> None:
    clock = Clock(datetime(2026, 11, 20, 10, 20, tzinfo=Z))
    plant = Plant(clock, lag=lag)
    cloud = CloudPlant(plant)
    rec = await manager(hass, clock, [], cloud)
    await rec.async_run("start")
    specs = _request_all(rec)
    seen: list[tuple[datetime, str, float]] = []
    calls: list[int] = []
    for _ in range(24 * 16):
        clock.now += timedelta(hours=1)
        cloud.calls.clear()
        await rec.async_run("hourly")
        calls.append(len(cloud.calls))
        for (measure, period), spec in specs.items():
            shown = rec.shown(spec)
            if shown is not None:
                assert shown.value >= 0, (measure, period, shown)
        shown = rec.shown(specs[("dhw_heat", Period.PREVIOUS_MONTH)])
        if shown is not None:
            seen.append((clock(), shown.start.isoformat(), round(shown.value, 2)))
    assert max(calls) <= 24
    november = [item for item in seen if item[1] == "2026-11-01"]
    assert november, seen[-3:]
    first_shown = november[0][0].astimezone(Z)
    print("NOV", lag, first_shown, sorted({item[2] for item in november}))
    assert first_shown < datetime(2026, 12, 4, tzinfo=Z)
    assert {item[2] for item in november} == {
        plant.month("dhw_heat", date(2026, 11, 1))[0]
    }
    rec.stop()


@settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    outages=st.lists(st.integers(min_value=0, max_value=24 * 5), max_size=12),
    restarts=st.lists(st.integers(min_value=1, max_value=24 * 5), max_size=2),
    lag=st.integers(min_value=0, max_value=3),
    start_hour=st.integers(min_value=0, max_value=23),
)
async def test_random_outages_and_restarts_over_a_month_change(
    hass: HomeAssistant,
    outages: list[int],
    restarts: list[int],
    lag: int,
    start_hour: int,
) -> None:
    hass.data.pop(_MANAGERS, None)
    start = datetime(2026, 11, 28, start_hour, 20, tzinfo=Z)
    rec, plant, clock = await _plant(hass, start, lag=lag)
    base = int(start.timestamp()) - int(start.timestamp()) % HOUR
    plant.outage = {base + offset * HOUR for offset in outages}
    await rec.async_run("start")
    specs = _request_all(rec)
    last_start: dict[Any, date] = {}
    for hour in range(1, 24 * 5 + 1):
        clock.now += timedelta(hours=1)
        if hour in restarts:
            rec = await _restart(hass, rec, plant, clock)
            specs = _request_all(rec)
            await rec.async_run("start")
        plant.requests.clear()
        await rec.async_run("hourly")
        energy_reads = [q for path, q in plant.requests if BY_PATH[path].key in ENERGY]
        assert len(energy_reads) <= len(ENERGY) * 3
        for name, spec in specs.items():
            shown = rec.shown(spec)
            if shown is None:
                continue
            assert shown.value >= 0, (name, shown)
            if spec.period.past:
                # A past period moves on, never back.
                assert shown.start >= last_start.get(name, shown.start), name
                last_start[name] = shown.start
    rec.stop()


async def test_a_leap_day_and_the_end_of_february(hass: HomeAssistant) -> None:
    rec, plant, clock = await _plant(
        hass, datetime(2028, 2, 28, 10, 20, tzinfo=Z), lag=0
    )
    await rec.async_run("start")
    specs = _request_all(rec)
    whole = await _hourly(rec, plant, clock, 48)
    assert 0 < sum(whole) <= 2 * 5, whole
    leap = date(2028, 2, 29)
    assert rec.day_hours_recorded(leap) == 24 and rec.day_complete(leap)
    yesterday = rec.shown(specs[("total_heat", Period.YESTERDAY)])
    assert yesterday.start == leap and yesterday.hours == (24, 24, 24)
    previous = rec.shown(specs[("dhw_heat", Period.PREVIOUS_MONTH)])
    assert previous.start == date(2028, 2, 1)
    assert previous.end == date(2028, 3, 1)
    assert previous.value == plant.month("dhw_heat", date(2028, 2, 1))[0]
    rec.stop()
