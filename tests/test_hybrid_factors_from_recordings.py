"""P15.1: factors of a hybrid system's heat pump without counters, from its recordings.

On a hybrid system (plant kind hybrid) whose heat pump reports no counters
of its own, the performance factors of yesterday, the months and the years
come from the heat pump's own recordings under hs2 (heat / compressor), with
``basis: heat_pump_recordings`` and the environmental energy (heat minus
electricity, only when not negative). Today comes from the hours recorded so
far; since commissioning has no value (``reason: heat_pump_recordings_only``).
Without both recordings of a mode the factor stays unknown (burner share).
Synthetic recordings; expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import date
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import performance_history
from custom_components.bosch_buderus_heating.burner_share import BURNER_SHARE
from custom_components.bosch_buderus_heating.performance_history import (
    HEAT_PUMP_RECORDINGS,
    HEAT_PUMP_RECORDINGS_ONLY,
    Period,
)
from custom_components.bosch_buderus_heating.performance_sensors import (
    PerformanceFactorSensor,
    _candidates,
)
from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from tests.test_derived_values import TOTAL, Plant, air
from tests.test_perf_hybrid_helpers import boiler_gateway
from tests.test_performance import View, _at, _engine, _span, local

PLANT = "custom_components.bosch_buderus_heating.plant_inputs.current_plant"
VIEW = "custom_components.bosch_buderus_heating.recordings.recordings_view"
HS2_HEAT = "/recordings/heatSources/hs2/emon/total/outputProduced"
HS2_COMPRESSOR = "/recordings/heatSources/hs2/emon/total/compressor"
TODAY = date(2026, 11, 22)
YESTERDAY = date(2026, 11, 21)


@pytest.fixture(autouse=True)
async def _stop_engines(hass: HomeAssistant) -> AsyncGenerator[None]:
    yield
    # A stopped history leaves the table (a copy is iterated).
    for engine in tuple(hass.data.get(performance_history._ENGINES, {}).values()):
        engine.stop()


def _hybrid(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    kind: str = "hybrid",
) -> Plant:
    """The gateway counts the boiler; the heat pump has no counters."""
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult(kind))
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 22, 12, 0))
    return boiler_gateway(plant, heat=900.0, burner=1100.0)


def _view(
    monkeypatch: pytest.MonkeyPatch,
    days: dict[str, dict[date, float]],
    months: dict[str, dict[date, float]] | None = None,
    open_days: frozenset[date] = frozenset(),
) -> View:
    view = View(days, months, source="cloud", open_days=open_days)
    monkeypatch.setattr(VIEW, lambda _hass, _gateway: view)
    return view


def _recordings(heat: float = 20.0, electricity: float = 5.0) -> dict[str, Any]:
    return {
        "total_heat": _span(date(2026, 11, 1), YESTERDAY, 100.0),
        "hs2_total_heat": _span(date(2026, 11, 1), YESTERDAY, heat),
        "hs2_total_electricity": _span(date(2026, 11, 1), YESTERDAY, electricity),
    }


async def _factor(plant: Plant, period: Period, mode: str = "total") -> Any:
    engine = await _engine(plant)
    await engine.async_refresh(full=True)
    sensor = PerformanceFactorSensor(plant.coordinator, engine, period, mode)
    sensor._refresh()
    return sensor


async def test_the_factors_come_from_the_heat_pumps_recordings(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    plant = _hybrid(hass, freezer, monkeypatch)
    _view(
        monkeypatch,
        _recordings(),
        months={
            "hs2_total_heat": {date(2026, 10, 1): 600.0},
            "hs2_total_electricity": {date(2026, 10, 1): 200.0},
        },
    )
    yesterday = await _factor(plant, Period.YESTERDAY)
    assert yesterday.native_value == pytest.approx(4.0)
    attributes = yesterday.extra_state_attributes or {}
    assert attributes["basis"] == HEAT_PUMP_RECORDINGS
    assert attributes["environmental_energy_kwh"] == pytest.approx(15.0)
    assert attributes["heat_source"] == "cloud_recording"
    assert attributes["electricity_source"] == "cloud_recording"
    assert attributes["derived_from"] == {
        HS2_COMPRESSOR: "recording",
        HS2_HEAT: "recording",
    }
    assert "reason" not in attributes
    month = await _factor(plant, Period.CURRENT_MONTH)
    assert month.native_value == pytest.approx(4.0)
    month_attributes = month.extra_state_attributes or {}
    assert month_attributes["environmental_energy_kwh"] == pytest.approx(21 * 15.0)
    assert month_attributes["coverage_percent"] == pytest.approx(95.5)
    previous = await _factor(plant, Period.PREVIOUS_MONTH)
    assert previous.native_value == pytest.approx(3.0)
    assert (previous.extra_state_attributes or {})["environmental_energy_kwh"] == (
        pytest.approx(400.0)
    )
    year = await _factor(plant, Period.CURRENT_YEAR)
    assert year.native_value == pytest.approx((600.0 + 420.0) / (200.0 + 105.0), 0.01)
    assert (await _factor(plant, Period.PREVIOUS_YEAR)).native_value is None


async def test_a_negative_difference_gives_no_environmental_energy(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    plant = _hybrid(hass, freezer, monkeypatch)
    _view(monkeypatch, _recordings(heat=4.0, electricity=5.0))
    sensor = await _factor(plant, Period.YESTERDAY)
    attributes = sensor.extra_state_attributes or {}
    assert attributes["basis"] == HEAT_PUMP_RECORDINGS
    assert "environmental_energy_kwh" not in attributes
    assert sensor.native_value == pytest.approx(0.8)


@pytest.mark.parametrize("missing", ["hs2_total_heat", "hs2_total_electricity"])
async def test_without_both_recordings_the_factor_stays_unknown(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
) -> None:
    """Only heat (or only the compressor), or hs2 answered 404: as before."""
    plant = _hybrid(hass, freezer, monkeypatch)
    days = _recordings()
    del days[missing]
    _view(monkeypatch, days)
    sensor = await _factor(plant, Period.YESTERDAY)
    assert sensor.native_value is None
    attributes = sensor.extra_state_attributes or {}
    assert attributes["reason"] == BURNER_SHARE
    assert "basis" not in attributes


async def test_today_from_the_hours_recorded_so_far(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    plant = _hybrid(hass, freezer, monkeypatch)
    days = _recordings()
    days["hs2_total_heat"][TODAY] = 6.0
    days["hs2_total_electricity"][TODAY] = 2.0
    _view(monkeypatch, days, open_days=frozenset({TODAY}))
    sensor = await _factor(plant, Period.TODAY)
    assert sensor.native_value == pytest.approx(3.0)
    attributes = sensor.extra_state_attributes or {}
    assert attributes["basis"] == HEAT_PUMP_RECORDINGS
    assert attributes["environmental_energy_kwh"] == pytest.approx(4.0)


async def test_today_without_recorded_hours_and_since_commissioning_are_unknown(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    plant = _hybrid(hass, freezer, monkeypatch)
    _view(monkeypatch, _recordings())
    for period in (Period.TODAY, Period.SINCE_COMMISSIONING):
        sensor = await _factor(plant, period)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {
            "basis": HEAT_PUMP_RECORDINGS,
            "reason": HEAT_PUMP_RECORDINGS_ONLY,
        }


@pytest.mark.parametrize("kind", ["heat_pump", None])
async def test_no_hybrid_plant_kind_no_recordings_basis(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    kind: str | None,
) -> None:
    """An eHybrid or a plant without a plant kind: the burner share as before."""
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult(kind) if kind else None)
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 22, 12, 0))
    boiler_gateway(plant, heat=900.0, burner=1100.0)
    _view(monkeypatch, _recordings())
    sensor = await _factor(plant, Period.YESTERDAY)
    assert sensor.native_value is None
    assert (sensor.extra_state_attributes or {})["reason"] == BURNER_SHARE


async def test_a_heat_pump_only_plant_is_unchanged(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult("heat_pump"))
    plant = air(hass, freezer)
    _at(plant, local(2026, 11, 22, 12, 0))
    _view(
        monkeypatch,
        {
            "total_heat": _span(date(2026, 11, 1), YESTERDAY, 20.0),
            "total_electricity": _span(date(2026, 11, 1), YESTERDAY, 5.0),
            **{k: v for k, v in _recordings().items() if k.startswith("hs2")},
        },
    )
    sensor = await _factor(plant, Period.YESTERDAY)
    attributes = sensor.extra_state_attributes or {}
    assert "basis" not in attributes
    assert sensor.native_value == pytest.approx(4.0)


async def test_the_factors_appear_without_the_gateways_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hybrid system whose gateway shows no counters the factors could use:
    once the heat pump's recordings answered, its factors are added."""
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult("hybrid"))
    plant = Plant(hass, freezer)
    _at(plant, local(2026, 11, 22, 12, 0))
    plant.cloud(TOTAL, values=({"outputProduced": 900.0}, {"burner": 1100.0}))
    plant.coordinator.config_entry.mock_state(hass, _loaded())  # type: ignore[union-attr]
    await hass.config.async_update(time_zone="Europe/Berlin")
    _view(monkeypatch, {})
    assert not [key for key, _ in _candidates(plant.coordinator) if "factor" in key]
    await hass.async_block_till_done()
    _view(monkeypatch, _recordings())
    engine = performance_history.engine_for(plant.coordinator)
    assert engine is not None
    engine._view = None
    engine._attach_recordings()
    keys = [key for key, _ in _candidates(plant.coordinator) if "factor" in key]
    assert keys and all(key.startswith("factor:total:") for key in keys)


async def test_a_heat_pump_with_counters_never_takes_its_recordings_as_basis(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A heat pump that reports counters of its own keeps them as the basis;
    a mode without such counters keeps the burner share, as before."""
    plant = _hybrid(hass, freezer, monkeypatch)
    _view(monkeypatch, _recordings())
    monkeypatch.setattr(
        "custom_components.bosch_buderus_heating.recordings.gating"
        ".heat_pump_source_basis",
        lambda _coordinator: "counters",
    )
    engine = await _engine(plant)
    await engine.async_refresh(full=True)
    assert engine.heat_pump_recordings("total") is None


def _loaded() -> Any:
    from homeassistant.config_entries import ConfigEntryState

    return ConfigEntryState.LOADED
