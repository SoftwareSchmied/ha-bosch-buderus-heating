"""X127 (rest): the environmental energy of each day.

``daily`` of an environmental measure is heat minus electricity per day, like
``recorded``; a day without data of either side, or with a negative
difference, is a gap. It never adds heat and electricity. Every value is
synthetic.
"""

from __future__ import annotations

from datetime import date

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    ENVIRONMENTAL,
    Measure,
)
from tests.test_cov_data_recordings_manager import _clock
from tests.test_recordings_manager import Driver, manager

FIRST, LAST = date(2026, 11, 1), date(2026, 11, 13)


def _environmental(rec, *electricity: str) -> Measure:
    heat = next(item for item in rec.measures() if item.key == "total_heat")
    return Measure(
        "total_test_environmental",
        "total",
        ENVIRONMENTAL,
        heat.quantity,
        ("total_heat", *electricity),
        "heatSources:total:test:environmentalEnergy",
        None,
        CALCULATED,
    )


async def _recordings(hass: HomeAssistant, monkeypatch, *electricity: str):
    clock = _clock()
    rec = await manager(hass, clock, [Driver(clock)])
    await rec.async_run("start")
    measure = _environmental(rec, *electricity)
    measures = [*rec.measures(), measure]
    monkeypatch.setattr(rec, "measures", lambda: measures)
    return rec, measure


def _days(rec, key: str) -> dict[int, object]:
    return {item.day.day: item for item in rec.daily(key, FIRST, LAST)}


async def test_environmental_days_are_heat_minus_the_compressor(
    hass: HomeAssistant, monkeypatch
) -> None:
    rec, measure = await _recordings(hass, monkeypatch, "total_compressor")
    heat = _days(rec, "total_heat")
    compressor = _days(rec, "total_compressor")
    days = _days(rec, measure.key)
    assert days and set(days) == set(heat) & set(compressor)
    for day, item in days.items():
        expected = heat[day].value - compressor[day].value
        assert expected >= 0
        assert item.value == pytest.approx(expected)
        # Never the sum of the parts.
        assert item.value != pytest.approx(heat[day].value + compressor[day].value)
        assert item.final == (heat[day].final and compressor[day].final)


async def test_environmental_days_take_the_electricity_of_every_part(
    hass: HomeAssistant, monkeypatch
) -> None:
    rec, measure = await _recordings(
        hass, monkeypatch, "total_compressor", "total_eheater"
    )
    heat = _days(rec, "total_heat")
    electricity = _days(rec, "total_electricity")
    days = _days(rec, measure.key)
    assert days
    for day, item in days.items():
        expected = heat[day].value - electricity[day].value
        if expected < 0:
            assert item.value is None
        else:
            assert item.value == pytest.approx(expected)
    # Yesterday agrees with the recorded value of the period.
    today = date(2026, 11, 14)
    recorded = rec.recorded(measure, Period.YESTERDAY, today)
    assert recorded is not None
    yesterday = days[13]
    if recorded.c > 0:
        assert yesterday.value == pytest.approx(recorded.y)
    else:
        assert yesterday.value is None


async def test_an_environmental_day_without_data_or_below_zero_is_a_gap(
    hass: HomeAssistant, monkeypatch
) -> None:
    rec, measure = await _recordings(hass, monkeypatch, "total_compressor")
    before = _days(rec, measure.key)
    assert before[3].value is not None and before[4].value is not None
    # A heat day without data.
    rec.ledgers["total_heat"].days["2026-11-03"][1] = 0
    # More electricity than heat on another day.
    heat_day = rec.ledgers["total_heat"].days["2026-11-04"]
    rec.ledgers["total_compressor"].days["2026-11-04"][0] = heat_day[0] + 1.0
    after = _days(rec, measure.key)
    assert after[3].c == 0 and after[3].value is None
    assert after[4].c == 0 and after[4].value is None
    assert after[2].value == pytest.approx(before[2].value)
    # A day only one side knows is no day.
    del rec.ledgers["total_compressor"].days["2026-11-05"]
    assert 5 not in _days(rec, measure.key)
    # Without the heat ledger there is nothing.
    del rec.ledgers["total_heat"]
    assert rec.daily(measure.key, FIRST, LAST) == ()
