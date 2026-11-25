"""P15.10: energy sensors of a hybrid system's heat pump from its own recordings.

On a hybrid system whose heat pump's own recordings under hs2 answer (#138),
the heat pump's heat, its compressor's electricity and its environmental
energy (heat minus electricity, calculated, unknown when negative or when a
part has no data) get period entities for this month, the previous month and
this year, per total, heating and hot water. The total heat and electricity
are enabled by default, the rest disabled. They use the series read anyway
(no reads of today for them). A heat pump only and a plant whose hs2 answers
404 get none. Synthetic answers in the shape of the recordings that answered
in #138.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.manager import _difference
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    entity_name,
    entity_specs,
    measures,
)
from custom_components.bosch_buderus_heating.recordings.periods import PeriodValue
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    HEAT_SOURCE_SERIES,
)
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_recordings_manager import Clock

HS2 = {item.key: item.path for item in HEAT_SOURCE_SERIES if item.heat_source == "hs2"}
MONTH = "heatSources:hs2:emon:total:{kind}:current_month"
HEAT_KEY = MONTH.format(kind="outputProduced")
COMPRESSOR_KEY = MONTH.format(kind="compressor")
ENVIRONMENTAL_KEY = MONTH.format(kind="environmentalEnergy") + ":calculated"


def gaps(interval: str) -> dict[str, Any]:
    answer = recording(interval, 1.0)
    answer["recording"] = [{"y": 1.0, "c": 0} for _ in answer["recording"]]
    return answer


def answers(heat: float = 2.0, compressor: float | None = 0.5) -> dict[str, Any]:
    found: dict[str, Any] = {
        HS2["hs2_total_heat"]: lambda interval: recording(interval, heat),
    }
    if compressor is not None:
        found[HS2["hs2_total_compressor"]] = lambda interval: recording(
            interval, compressor
        )
    return found


def test_the_entities_of_the_heat_pumps_own_values() -> None:
    specs = entity_specs(measures(HS2))
    assert len(specs) == 3 * 3 * 3
    assert {spec.period for spec in specs} == {
        Period.CURRENT_MONTH,
        Period.PREVIOUS_MONTH,
        Period.CURRENT_YEAR,
    }
    assert {spec.measure.kind for spec in specs} == {
        "heat",
        "compressor",
        "environmental",
    }
    enabled = {spec.key for spec in specs if spec.enabled_default}
    assert enabled == {
        f"heatSources:hs2:emon:total:{kind}:{period}"
        for kind in ("outputProduced", "compressor")
        for period in ("current_month", "previous_month", "current_year")
    }
    by_key = {spec.key: spec for spec in specs}
    assert entity_name("en", by_key[HEAT_KEY]) == (
        "Heat pump \N{EN DASH} Total \N{EN DASH} Heat produced this month"
        " (system recording)"
    )
    environmental = by_key[ENVIRONMENTAL_KEY]
    assert environmental.method == CALCULATED
    assert entity_name("de", environmental) == (
        "Wärmepumpe \N{EN DASH} Gesamt \N{EN DASH} Umweltenergie aktueller Monat"
        " (berechnet)"
    )
    assert environmental.measure.parts == ("hs2_total_heat", "hs2_total_compressor")
    # The gateway's own entities are as before.
    assert all(
        spec.measure.heat_source is None
        for spec in entity_specs(measures(("total_heat",)))
    )


def test_the_difference_of_a_period() -> None:
    """Heat minus electricity; a gap when either is a gap or it is negative."""
    day = NOW.date()

    def value(y: float, c: float = 24.0) -> PeriodValue:
        return PeriodValue(day, day, y, c, False, "daily", frozenset({"cloud"}))

    found = _difference(value(5.0), value(2.0))
    assert found is not None and found.y == 3.0 and not found.gap
    for heat, electricity in (
        (value(5.0), value(0.0, 0.0)),  # no electricity data
        (value(0.0, 0.0), value(2.0)),  # no heat data
        (value(1.0), value(2.0)),  # negative
    ):
        found = _difference(heat, electricity)
        assert found is not None and found.gap
    assert _difference(None, value(2.0)) is None
    assert _difference(value(2.0), None) is None


async def _run(
    hass: HomeAssistant, case: str, found: dict[str, Any]
) -> tuple[Any, Any, list[tuple[str, str]], Clock]:
    coordinator = await plant(hass, case)
    clock = Clock(NOW)
    manager, calls = await recordings(hass, coordinator, clock, found)
    await manager.async_run("start")
    return coordinator, manager, calls, clock


def _values(coordinator: Any, manager: Any) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for spec in manager.specs():
        if spec.key in (HEAT_KEY, COMPRESSOR_KEY, ENVIRONMENTAL_KEY):
            sensor = RecordingPeriodSensor(coordinator, manager, spec)
            found[spec.key] = (sensor.native_value, dict(sensor.extra_state_attributes))
    return found


async def _shown(manager: Any) -> None:
    for key in (HEAT_KEY, COMPRESSOR_KEY, ENVIRONMENTAL_KEY):
        if any(spec.key == key for spec in manager.specs()):
            manager.request(key)
    await manager.async_refresh_values()


async def test_a_hybrid_shows_its_heat_pumps_values(hass: HomeAssistant) -> None:
    coordinator, manager, _calls, _clock = await _run(hass, "hybman", answers())
    await _shown(manager)
    values = _values(coordinator, manager)
    # Yesterday's 24 hours so far this month.
    assert values[HEAT_KEY][0] == pytest.approx(48.0)
    assert values[COMPRESSOR_KEY][0] == pytest.approx(12.0)
    environmental, attributes = values[ENVIRONMENTAL_KEY]
    assert environmental == pytest.approx(36.0)
    assert attributes["method"] == CALCULATED
    assert attributes["source"] == "cloud_recording"
    assert attributes["derived_from"] == [
        HS2["hs2_total_heat"],
        HS2["hs2_total_compressor"],
    ]
    # The gateway's heat stays the boiler's.
    assert "heat_generator" not in values[HEAT_KEY][1]
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("found", "environmental"),
    [
        # More electricity than heat: no environmental energy.
        (answers(heat=0.4, compressor=0.5), None),
        # The compressor has no data in the period.
        ({**answers(), HS2["hs2_total_compressor"]: gaps}, None),
    ],
)
async def test_the_environmental_energy_is_unknown_without_a_value(
    hass: HomeAssistant, found: dict[str, Any], environmental: float | None
) -> None:
    coordinator, manager, _calls, _clock = await _run(hass, "hybman", found)
    await _shown(manager)
    values = _values(coordinator, manager)
    assert values[ENVIRONMENTAL_KEY][0] is environmental
    assert values[HEAT_KEY][0] is not None
    await coordinator.async_shutdown()


async def test_only_the_heat_gives_no_environmental_energy_entity(
    hass: HomeAssistant,
) -> None:
    coordinator, manager, _calls, _clock = await _run(
        hass, "hybman", answers(compressor=None)
    )
    keys = {spec.key for spec in manager.specs()}
    assert HEAT_KEY in keys
    assert COMPRESSOR_KEY not in keys and ENVIRONMENTAL_KEY not in keys
    await coordinator.async_shutdown()


@pytest.mark.parametrize("case", ["hybman", "k40_own"])
async def test_no_answer_or_no_hybrid_gives_no_entities(
    hass: HomeAssistant, case: str
) -> None:
    """hs2 answers 404 on a hybrid; a heat pump only is never asked."""
    found = {} if case == "hybman" else answers()
    coordinator, manager, _calls, _clock = await _run(hass, case, found)
    assert not any(spec.measure.heat_source for spec in manager.specs())
    await coordinator.async_shutdown()


async def test_no_reads_of_today_for_them(hass: HomeAssistant) -> None:
    coordinator, manager, calls, clock = await _run(hass, "hybman", answers())
    await _shown(manager)
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    today = clock.now.astimezone(NOW.tzinfo).date().isoformat()
    assert not [
        (path, interval)
        for path, interval in calls
        if path in HS2.values() and interval == today
    ]
    await coordinator.async_shutdown()
