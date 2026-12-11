"""A part of a sum that stops answering (SUM16).

Seen on a gateway after a firmware update: its local recordings of the
total compressor electricity (and of cooling) answered 404 from one hour
on, while the electric heater's still answered. The total electricity
(compressor plus heater) then showed the heater's part alone, about 2 % of
the real value, and the compressor's own values stood still.

A part that answered before and no longer answers keeps its series and
entities; what it recorded before stays, but a sum of a period it no longer
covers (a period still running, a day not final) has no value from the
recordings: the counters stand in where there are any, otherwise the value
is unknown. Never a part of the sum as the whole.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings import (
    Period,
    recordings_view,
)
from custom_components.bosch_buderus_heating.recordings.manager import (
    RECHECK_MISSING,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from tests.test_recordings_core import local
from tests.test_recordings_manager import GW, PLANT, Clock, Driver, key, manager

COMPRESSOR = "total_compressor"
HEATER = "total_eheater"
ELECTRICITY = "total_electricity"


def electricity_measure(rec):
    return next(m for m in rec.measures() if m.key == ELECTRICITY)


def today() -> date:
    return date(2026, 11, 14)


def _shown(rec, spec_key: str):
    spec = next(item for item in rec.specs() if item.key == spec_key)
    return rec.shown(spec)


async def _hourly(rec, clock: Clock, hours: int = 1) -> None:
    for _ in range(hours):
        clock.now += timedelta(hours=1)
        await rec.async_run("hourly")


@pytest.fixture
def plant(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    # A heater part that is not 0, so its part alone is a number of its own.
    monkeypatch.setitem(PLANT, HEATER, 0.02)
    return PLANT


async def test_a_part_that_stops_answering_leaves_no_partial_sum(
    hass: HomeAssistant, plant: dict[str, float], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock(local(2026, 11, 14, 10) + timedelta(minutes=20))
    driver = Driver(clock)
    rec = await manager(hass, clock, [driver])
    month = key(ELECTRICITY, Period.CURRENT_MONTH)
    year = key(ELECTRICITY, Period.CURRENT_YEAR)
    compressor_month = key(COMPRESSOR, Period.CURRENT_MONTH)
    for wanted in (month, year, compressor_month):
        rec.request(wanted)
    await rec.async_run("start")
    await _hourly(rec, clock)
    complete = _shown(rec, month)
    assert complete is not None
    heater_alone = rec.recorded(
        next(m for m in rec.measures() if m.key == HEATER),
        Period.CURRENT_MONTH,
        date(2026, 11, 14),
    )
    assert heater_alone is not None
    assert complete.value > heater_alone.y * 10

    # The compressor's recording answers 404 from now on.
    monkeypatch.delitem(plant, COMPRESSOR)
    await _hourly(rec, clock)
    assert rec.local_paths[BY_KEY[COMPRESSOR].path][0] == "missing"
    # What it recorded completely stays: yesterday, final before it stopped.
    complete_day = rec.recorded(electricity_measure(rec), Period.YESTERDAY, today())
    assert complete_day is not None and complete_day.final
    assert complete_day.y == pytest.approx((0.5 + 0.02) * 24)
    # Its series, its entities and its place in the sum stay.
    assert COMPRESSOR in rec.available()
    electricity = next(m for m in rec.measures() if m.key == ELECTRICITY)
    assert set(electricity.parts) == {COMPRESSOR, HEATER}
    # No value from the recordings without a counter to stand in: unknown,
    # never the heater's part as the total; nor a value that stands still.
    for wanted in (month, year, compressor_month):
        assert _shown(rec, wanted) is None, wanted
    view = recordings_view(hass, GW)
    assert view is not None
    assert view.monthly(ELECTRICITY, date(2026, 11, 1), date(2026, 11, 14)) is None
    assert view.period(ELECTRICITY, Period.CURRENT_MONTH, date(2026, 11, 14)) is None

    # Days later: no day of the sum without the compressor, not even the
    # day it stopped on (its part of that day is not final).
    await _hourly(rec, clock, 48)
    days = view.daily(ELECTRICITY, date(2026, 11, 1), date(2026, 11, 16))
    assert days
    assert max(row.day for row in days) < date(2026, 11, 14)
    assert all(row.value == pytest.approx((0.5 + 0.02) * 24) for row in days)
    compressor_days = view.daily(COMPRESSOR, date(2026, 11, 1), date(2026, 11, 16))
    assert max(row.day for row in compressor_days) < date(2026, 11, 14)
    for wanted in (month, year, compressor_month):
        assert _shown(rec, wanted) is None, wanted

    # It answers again (read once a day): the whole sum is back.
    plant[COMPRESSOR] = 0.5
    clock.now += RECHECK_MISSING
    await _hourly(rec, clock)
    assert rec.local_paths[BY_KEY[COMPRESSOR].path][0] == "ok"
    back = _shown(rec, month)
    assert back is not None and back.value > complete.value


async def test_a_past_period_the_part_recorded_completely_keeps_its_value(
    hass: HomeAssistant, plant: dict[str, float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Yesterday as shown before stays: a past period changes only once its
    new value is final, and the new one has no compressor."""
    clock = Clock(local(2026, 11, 14, 10) + timedelta(minutes=20))
    rec = await manager(hass, clock, [Driver(clock)])
    yesterday = key(ELECTRICITY, Period.YESTERDAY)
    rec.request(yesterday)
    await rec.async_run("start")
    await _hourly(rec, clock)
    before = _shown(rec, yesterday)
    assert before is not None
    assert before.value == pytest.approx((0.5 + 0.02) * 24)
    monkeypatch.delitem(plant, COMPRESSOR)
    await _hourly(rec, clock, 30)
    after = _shown(rec, yesterday)
    assert after is not None
    assert (after.start, after.value) == (before.start, before.value)


async def test_a_part_that_never_answered_is_no_part(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plant without an electric heater (404 from the start): the
    electricity is the compressor's, as before."""
    monkeypatch.delitem(PLANT, HEATER)
    clock = Clock(local(2026, 11, 14, 10) + timedelta(minutes=20))
    rec = await manager(hass, clock, [Driver(clock)])
    month = key(ELECTRICITY, Period.CURRENT_MONTH)
    rec.request(month)
    await rec.async_run("start")
    assert HEATER not in rec.available()
    electricity = next(m for m in rec.measures() if m.key == ELECTRICITY)
    assert electricity.parts == (COMPRESSOR,)
    shown = _shown(rec, month)
    assert shown is not None and shown.value > 0


async def test_an_icom_heater_that_stops_answering_is_not_counted_as_0(
    hass: HomeAssistant,
) -> None:
    """Without counters (an iCom gateway's energy monitoring) a heater
    without any data in a period counts as 0 (X113); one that recorded data
    in the period and stopped answering does not: no compressor alone as the
    electricity, nor heat minus it as the environmental energy."""
    from tests.test_icom_heat_pump_recordings import (
        MONITORING,
        NOW,
        heat_pump_answers,
        plant,
        recordings,
    )

    coordinator = await plant(hass, "issue_467_icom_heat_pump")
    clock = Clock(NOW)
    answers = heat_pump_answers()
    rec, _calls = await recordings(hass, coordinator, clock, answers)
    await rec.async_run("start")
    measures = {m.key: m for m in rec.measures()}
    electricity = measures["monitoring_total_electricity"]
    environmental = measures["monitoring_total_environmental"]
    for spec in rec.specs():
        if spec.measure.key == electricity.key and spec.period in (
            Period.CURRENT_MONTH,
            Period.YESTERDAY,
        ):
            rec.request(spec.key)
    await _hourly(rec, clock)
    today = NOW.date()
    before = rec.recorded(electricity, Period.CURRENT_MONTH, today)
    assert before is not None and not before.gap and not before.missing

    heater = MONITORING["monitoring_total_eheater"]
    del answers[heater]
    await _hourly(rec, clock)
    assert rec.cloud_paths[heater][0] == "missing"
    assert "monitoring_total_eheater" in rec.available()
    assert rec.recorded(electricity, Period.CURRENT_MONTH, today) is None
    assert rec.recorded(environmental, Period.CURRENT_MONTH, today) is None
    rows = {
        row.day: row
        for row in rec.daily(electricity.key, today - timedelta(days=3), today)
    }
    # Not the day it stopped on (its part of that day is not final); the
    # day before with both parts.
    assert today not in rows
    assert rows[today - timedelta(days=1)].y == pytest.approx(24 * (0.75 + 0.25))
    await coordinator.async_shutdown()


async def test_a_series_answers_while_one_of_its_sources_does(
    hass: HomeAssistant,
) -> None:
    """Local 404, but the cloud answered since: it answers. A cloud answer
    from before the local path failed is no answer of today."""
    clock = Clock(local(2026, 11, 14, 10) + timedelta(minutes=20))
    rec = await manager(hass, clock, [Driver(clock)])
    await rec.async_run("start")
    path = BY_KEY[COMPRESSOR].path
    now = clock.now.timestamp()
    assert rec.delivering(COMPRESSOR)
    rec.local_paths[path] = ["missing", now]
    assert not rec.delivering(COMPRESSOR)
    rec.cloud_paths[path] = ["ok", now - 3600]
    assert not rec.delivering(COMPRESSOR)
    rec.cloud_paths[path] = ["ok", now + 60]
    assert rec.delivering(COMPRESSOR)
    rec.cloud_paths[path] = ["missing", now + 60]
    assert not rec.delivering(COMPRESSOR)
    # Only the cloud, which answers 404 now: no answer either.
    del rec.local_paths[path]
    assert not rec.delivering(COMPRESSOR)


async def test_an_icom_heat_that_stops_answering_has_no_environmental_day(
    hass: HomeAssistant,
) -> None:
    """X127: heat minus electricity; not with the heat of a day it no longer
    covers."""
    from tests.test_icom_heat_pump_recordings import (
        HEAT,
        NOW,
        heat_pump_answers,
        plant,
        recordings,
    )

    coordinator = await plant(hass, "issue_467_icom_heat_pump")
    clock = Clock(NOW)
    answers = heat_pump_answers()
    rec, _calls = await recordings(hass, coordinator, clock, answers)
    await rec.async_run("start")
    for spec in rec.specs():
        if spec.measure.key in (
            "monitoring_total_heat",
            "monitoring_total_electricity",
        ):
            rec.request(spec.key)
    await _hourly(rec, clock)
    day = NOW.date()
    environmental = rec.daily("monitoring_total_environmental", day, day)
    assert [row.day for row in environmental] == [day]
    del answers[HEAT]
    await _hourly(rec, clock)
    assert rec.cloud_paths[HEAT][0] == "missing"
    assert rec.daily("monitoring_total_environmental", day, day) == ()
    await coordinator.async_shutdown()
