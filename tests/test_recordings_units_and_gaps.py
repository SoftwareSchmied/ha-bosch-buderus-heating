"""Recordings: an energy answer without a unit, and slots with c = 0 and a value.

An energy recording that names no unit (none, empty or blanks only) is taken
as kWh and named in the diagnostics (``unit_assumed``, the event
``answer_unit_assumed_kwh``); an explicit unknown unit still keeps no
series, and a recording left out for a missing unit by an earlier version is
asked again once. A slot without a count (c = 0) that still names a value
stays a gap and is counted (``answer_gap_with_value``). Synthetic answers.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings.ledger import CLOUD, Ledger
from custom_components.bosch_buderus_heating.recordings.parse import (
    parse_cloud,
    parse_local,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    series_unit_factor,
)
from tests.test_icom_heat_pump_recordings import NOW, plant, recordings
from tests.test_recordings_core import days, hours, local, months, recording
from tests.test_recordings_manager import Clock

Z = ZoneInfo("Europe/Berlin")
HEAT = BY_KEY["total_heat"]
STARTS = BY_KEY["total_starts"]
OUTDOOR = BY_KEY["outdoor_temperature"]
HEAT_PATH = HEAT.path
DAY = "2026-11-13"


def _cloud(rows: list[dict[str, float]], unit: object = "kWh") -> dict[str, Any]:
    payload: dict[str, Any] = {"type": "yRecording", "recording": rows}
    if unit is not _ABSENT:
        payload["unitOfMeasure"] = unit
    return payload


_ABSENT = object()


# ------------------------------------------------------------ P15.9 units
@pytest.mark.parametrize("unit", [None, "", "   ", _ABSENT])
def test_an_energy_answer_without_a_unit_is_taken_as_kwh(unit: object) -> None:
    parsed = parse_cloud(_cloud([{"y": 1.5, "c": 1}] * 24, unit), HEAT, DAY, Z)
    assert parsed is not None and len(parsed.samples) == 24
    assert parsed.samples[0].y == 1.5
    assert parsed.issues["unit_assumed_kwh"] == 1


def test_an_energy_answer_with_a_unit_is_not_marked() -> None:
    parsed = parse_cloud(_cloud([{"y": 1500.0, "c": 1}] * 24, "Wh"), HEAT, DAY, Z)
    assert parsed is not None and parsed.samples[0].y == 1.5
    assert not parsed.issues["unit_assumed_kwh"]


@pytest.mark.parametrize("unit", ["foo", "W", 5])
def test_an_explicit_unknown_unit_is_still_not_taken(unit: object) -> None:
    assert parse_cloud(_cloud([{"y": 1.5, "c": 1}] * 24, unit), HEAT, DAY, Z) is None


def test_only_energy_is_taken_without_a_unit() -> None:
    assert series_unit_factor(HEAT, None) == 1.0
    assert series_unit_factor(HEAT, " ") == 1.0
    # A temperature or a working time without a unit stays unknown.
    assert series_unit_factor(OUTDOOR, None) is None
    assert series_unit_factor(BY_KEY["total_working_time"], "") is None
    # Starts are a plain count, with or without a unit (as before).
    assert series_unit_factor(STARTS, None) == 1.0
    payload = _cloud([{"y": 50.0, "c": 10}] * 24, None)
    assert parse_cloud(payload, OUTDOOR, DAY, Z) is None


def test_a_local_energy_answer_without_a_unit_is_taken_as_kwh() -> None:
    start = local(2026, 11, 13)
    parsed = parse_local(recording(hours(start, [(2.0, 1)] * 24), unit=None), HEAT, Z)
    assert parsed is not None and len(parsed.samples) == 24
    assert parsed.samples[0].y == 2.0
    assert parsed.issues["unit_assumed_kwh"] == 1
    starts = parse_local(recording(hours(start, [(2.0, 1)] * 24), unit=None), STARTS, Z)
    assert starts is not None and not starts.issues["unit_assumed_kwh"]
    assert parse_local(recording(hours(start, [(2.0, 1)] * 24), unit="foo"), HEAT, Z) is (
        None
    )


def test_a_value_in_wh_without_a_unit_runs_into_the_plausibility_limit() -> None:
    """Wh sent without a unit would be 1000 times too high: discarded."""
    ledger = Ledger(HEAT)
    parsed = parse_cloud(_cloud([{"y": 1500.0, "c": 1}] * 24, None), HEAT, DAY, Z)
    assert parsed is not None
    ledger.merge(parsed, CLOUD, read_at=datetime(2026, 11, 14, 12, tzinfo=Z), zone=Z)
    assert ledger.stats["discarded_implausible"] == 24
    assert ledger.stats["answer_unit_assumed_kwh"] == 1


def _without_unit(interval: str) -> dict[str, Any]:
    if len(interval) == 10:
        rows = [{"y": 1.0, "c": 1}] * 24
    elif len(interval) == 7:
        rows = [{"y": 24.0, "c": 24}] * 30
    else:
        rows = [{"y": 700.0, "c": 1}] * 12
    return {"type": "yRecording", "recording": rows}


def _foo(interval: str) -> dict[str, Any]:
    return {**_without_unit(interval), "unitOfMeasure": "foo"}


async def test_a_run_takes_a_recording_without_a_unit_and_says_so(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "k40_own")
    compressor = BY_KEY["total_compressor"].path
    manager, _calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {HEAT_PATH: _without_unit, compressor: _foo},
    )
    await manager.async_run("start")
    assert "total_heat" in manager.available()
    assert "total_compressor" not in manager.available()
    series = manager.diagnostics()["series"]
    heat = series["total_heat"]  # type: ignore[index]
    assert heat["cloud"] == "ok" and heat["unit_assumed"] == "kWh"
    assert heat["events"]["answer_unit_assumed_kwh"] >= 1
    other = series["total_compressor"]  # type: ignore[index]
    assert other["cloud"] == "unit" and other["unit"] == "foo"
    assert "unit_assumed" not in other
    assert manager._data()["units_assumed"] == [HEAT_PATH]
    await coordinator.async_shutdown()


async def test_a_unit_given_later_ends_the_mark(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")
    clock = Clock(NOW)
    state = {"unit": False}

    def heat(interval: str) -> dict[str, Any]:
        answer = _without_unit(interval)
        return {**answer, "unitOfMeasure": "kWh"} if state["unit"] else answer

    manager, _calls = await recordings(hass, coordinator, clock, {HEAT_PATH: heat})
    await manager.async_run("start")
    assert HEAT_PATH in manager.units_assumed
    state["unit"] = True
    release = manager.acquire()
    clock.now += timedelta(hours=1)
    await manager.async_run("hourly")
    assert HEAT_PATH not in manager.units_assumed
    assert "unit_assumed" not in manager.diagnostics()["series"]["total_heat"]  # type: ignore[index]
    release()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("rechecked", [False, True])
async def test_a_path_left_out_for_a_missing_unit_is_asked_again_once(
    hass: HomeAssistant, rechecked: bool
) -> None:
    """An earlier version kept the path as ``unit`` without a unit text."""
    coordinator = await plant(hass, "k40_own")
    manager, calls = await recordings(
        hass, coordinator, Clock(NOW), {HEAT_PATH: _without_unit}
    )
    at = NOW.timestamp() - 3600
    manager._load(
        {
            "cloud": {HEAT_PATH: ["unit", at], OUTDOOR.path: ["unit", at]},
            "units_rechecked": True,
            **({"units_missing_rechecked": True} if rechecked else {}),
        }
    )
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert (HEAT_PATH in asked) is not rechecked
    assert ("total_heat" in manager.available()) is not rechecked
    # A temperature without a unit is still not taken: kept as it was.
    assert manager.cloud_paths[OUTDOOR.path][0] == "unit"
    assert manager._data()["units_missing_rechecked"] is True
    await coordinator.async_shutdown()


# ------------------------------------------------------- P15.8 c = 0 slots
@pytest.mark.parametrize(
    ("y", "counted"),
    [(5.0, True), (0.5, True), (1.0, False), (0.0, False), (-3.0, False)],
)
def test_a_cloud_slot_with_c_0_and_a_value_is_counted_and_stays_a_gap(
    y: float, counted: bool
) -> None:
    rows = [{"y": 1.5, "c": 1}] * 23 + [{"y": y, "c": 0}]
    read_at = datetime(2026, 11, 14, 12, tzinfo=Z)
    parsed = parse_cloud(_cloud(rows), HEAT, DAY, Z, read_at)
    assert parsed is not None
    assert parsed.issues["gap_with_value"] == (1 if counted else 0)
    ledger = Ledger(HEAT)
    ledger.merge(parsed, CLOUD, read_at=read_at, zone=Z)
    assert ledger.stats["answer_gap_with_value"] == (1 if counted else 0)
    # The value stays a gap: the day sums the 23 hours only.
    cell = ledger.day(date(2026, 11, 13))
    assert cell is not None and cell[0] == pytest.approx(23 * 1.5)


def test_slots_still_to_come_are_not_counted() -> None:
    """Today's hours after the read are placeholders, whatever their sum."""
    read_at = datetime(2026, 11, 13, 10, 20, tzinfo=Z)
    rows = [{"y": 1.5, "c": 1}] * 10 + [{"y": 7.0, "c": 0}] * 14
    parsed = parse_cloud(_cloud(rows), HEAT, DAY, Z, read_at)
    assert parsed is not None
    # The hour 10:00 has begun (one slot); 11:00 to 23:00 are still to come.
    assert parsed.issues["gap_with_value"] == 1
    month = [{"y": 30.0, "c": 24}] * 12 + [{"y": 9.0, "c": 0}] * 18
    parsed = parse_cloud(_cloud(month), HEAT, "2026-11", Z, read_at)
    assert parsed is not None and parsed.issues["gap_with_value"] == 1
    year = [{"y": 700.0, "c": 1}] * 10 + [{"y": 9.0, "c": 0}] * 2
    parsed = parse_cloud(_cloud(year), HEAT, "2026", Z, read_at)
    # November has begun (counted); December is still to come.
    assert parsed is not None and parsed.issues["gap_with_value"] == 1
    parsed = parse_cloud(_cloud(year), HEAT, "2025", Z, read_at)
    assert parsed is not None and parsed.issues["gap_with_value"] == 2


def test_the_raw_value_counts_not_the_converted_one() -> None:
    """y 1 Wh with c 0 is the usual placeholder, not 0.001 kWh."""
    rows = [{"y": 1.0, "c": 0}] * 24
    read_at = datetime(2026, 11, 14, 12, tzinfo=Z)
    parsed = parse_cloud(_cloud(rows, "Wh"), HEAT, DAY, Z, read_at)
    assert parsed is not None and parsed.issues["gap_with_value"] == 0
    rows = [{"y": 1000.0, "c": 0}] * 24
    parsed = parse_cloud(_cloud(rows, "Wh"), HEAT, DAY, Z, read_at)
    assert parsed is not None and parsed.issues["gap_with_value"] == 24


def test_local_hours_days_and_months_count_the_same_way() -> None:
    now = datetime(2026, 11, 13, 10, 20, tzinfo=Z).astimezone(UTC)
    start = local(2026, 11, 13)
    group = hours(start, [(1.0, 1)] * 10 + [(5.0, 0)] + [(5.0, 0)] * 13)
    parsed = parse_local(recording(group), HEAT, Z, now)
    assert parsed is not None
    # 10:00 has begun; the 13 later hours are still to come.
    assert parsed.issues["gap_with_value"] == 1
    assert len([s for s in parsed.samples if s.c == 0]) == 14
    group = days(date(2026, 11, 1), [(20.0, 24)] * 5 + [(4.0, 0), (1.0, 0), (0.0, 0)])
    parsed = parse_local(recording(group), HEAT, Z, now)
    assert parsed is not None and parsed.issues["gap_with_value"] == 1
    group = months(date(2026, 1, 1), [(500.0, 700)] * 9 + [(3.0, 0)] * 3)
    parsed = parse_local(recording(group), HEAT, Z, now)
    # October has ended, November has begun, December is still to come.
    assert parsed is not None and parsed.issues["gap_with_value"] == 2
    # Without the time of the read every such slot counts.
    parsed = parse_local(recording(group), HEAT, Z)
    assert parsed is not None and parsed.issues["gap_with_value"] == 3


async def test_a_run_shows_the_count_in_the_diagnostics(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")

    def heat(interval: str) -> dict[str, Any]:
        answer = _without_unit(interval)
        if len(interval) == 10:
            answer["recording"] = [{"y": 4.0, "c": 0}] + [{"y": 1.0, "c": 1}] * 23
        return {**answer, "unitOfMeasure": "kWh"}

    manager, _calls = await recordings(hass, coordinator, Clock(NOW), {HEAT_PATH: heat})
    await manager.async_run("start")
    events = manager.diagnostics()["series"]["total_heat"]["events"]  # type: ignore[index]
    assert events["answer_gap_with_value"] >= 1
    await coordinator.async_shutdown()
