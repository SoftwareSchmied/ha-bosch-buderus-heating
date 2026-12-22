"""P14.4: the calculated boiler efficiency of K30/K40 boilers (synthetic).

(heat + solar heat) / (fuel + the boiler's auxiliary electricity) x 100, at
most 150 %, per period like the performance factors: since commissioning
from the collection's counters, today from the counters since midnight, the
other periods from the plant's recordings (a stand-in, and in the last tests
the real recordings read from the cloud over real runs). Expected, untested
on a real boiler.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from datetime import date, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import (
    derived_store as derived_store_module,
)
from custom_components.bosch_buderus_heating import performance_history
from custom_components.bosch_buderus_heating.boiler_efficiency import (
    HYBRID_SYSTEM,
    BoilerEfficiencySensor,
    efficiency_modes,
    efficiency_name,
    efficiency_values,
)
from custom_components.bosch_buderus_heating.derived_store import derived_store
from custom_components.bosch_buderus_heating.performance_history import (
    AUXILIARY,
    BOILER_HEAT,
    FUEL,
    SOLAR,
    PerformanceHistory,
    Period,
)
from custom_components.bosch_buderus_heating.performance_sensors import _candidates
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from custom_components.bosch_buderus_heating.rrc_energy_metrics import (
    HEAT_SOURCE_COUNTERS,
    ROOM_CONTROLLER,
    boiler_efficiency,
)
from tests.ha_test_helpers import flush_store
from tests.test_derived_values import CH, DHW, TOTAL, Plant, air
from tests.test_performance import View, _at, _engine, _span, local

COLLECTIONS = {"total": TOTAL, "ch": CH, "dhw": DHW}
SHARE = {"total": 1.0, "ch": 0.7, "dhw": 0.3}
VIEW = "custom_components.bosch_buderus_heating.recordings.recordings_view"
PLANT = "custom_components.bosch_buderus_heating.plant_inputs.current_plant"


@pytest.fixture(autouse=True)
async def _stop_engines(hass: HomeAssistant) -> AsyncGenerator[None]:
    yield
    # A stopped history leaves the table (a copy is iterated).
    for engine in tuple(hass.data.get(performance_history._ENGINES, {}).values()):
        engine.stop()


def counters(
    plant: Plant,
    *,
    heat: float = 900.0,
    burner: float = 1000.0,
    electricity: float | None = 20.0,
    solar: float | None = None,
) -> Plant:
    """The boiler's collections: heat, burner, its own electricity and, for
    the total, solar heat where given."""
    for mode, path in COLLECTIONS.items():
        share = SHARE[mode]
        parts: list[dict[str, float]] = [
            {"outputProduced": heat * share},
            {"burner": burner * share},
        ]
        if electricity is not None:
            parts.append({"electricity": electricity * share})
        if solar is not None and mode == "total":
            parts.append({"solar": solar})
        plant.cloud(path, values=tuple(parts))
    return plant


def boiler(hass: HomeAssistant, freezer: FrozenDateTimeFactory, **kwargs: Any) -> Plant:
    return counters(Plant(hass, freezer), **kwargs)


async def _sensor(
    plant: Plant, period: Period, mode: str = "total", engine: Any = None
) -> BoilerEfficiencySensor:
    engine = engine or await _engine(plant)
    engine.track_boiler()
    sensor = BoilerEfficiencySensor(plant.coordinator, engine, period, mode)
    sensor._refresh()
    return sensor


# ------------------------------------------------------------------ formula
@pytest.mark.parametrize(
    ("heat", "solar", "fuel", "auxiliary", "shown", "calculated"),
    [
        (90.0, 0.0, 95.0, 5.0, 90.0, 90.0),  # criterion 5
        (90.0, 80.0, 95.0, 5.0, 150.0, 170.0),  # criterion 6: 170 shows 150
        (150.0, None, 100.0, 0.0, 150.0, 150.0),  # exactly at the cap
        (149.0, None, 100.0, 0.0, 149.0, 149.0),  # just below
        (151.0, None, 100.0, 0.0, 150.0, 151.0),  # just above
    ],
)
def test_the_formula_with_solar_heat_and_the_cap(
    heat: float,
    solar: float | None,
    fuel: float,
    auxiliary: float,
    shown: float,
    calculated: float,
) -> None:
    result = boiler_efficiency(
        heat, fuel, auxiliary, solar, family=HEAT_SOURCE_COUNTERS
    )
    assert result.value == pytest.approx(shown)
    assert result.calculated == pytest.approx(calculated)
    assert result.reason is None
    value, attributes = efficiency_values(
        {
            BOILER_HEAT: heat,
            FUEL: fuel,
            AUXILIARY: auxiliary,
            **({SOLAR: solar} if solar is not None else {}),
        }
    )
    assert value == pytest.approx(shown)
    assert attributes["auxiliary_electricity_included"] is True
    # The efficiency without the solar heat, capped as well.
    assert attributes["efficiency_without_solar_percent"] == pytest.approx(
        min(heat / (fuel + auxiliary) * 100.0, 150.0), abs=0.05
    )


def test_room_controllers_calculate_the_same_inputs_differently() -> None:
    """The shared function with the family of each kind of controller."""
    counters_family = boiler_efficiency(
        90.0, 95.0, 5.0, 80.0, family=HEAT_SOURCE_COUNTERS
    )
    rooms = boiler_efficiency(90.0, 95.0, 5.0, 80.0, family=ROOM_CONTROLLER)
    assert counters_family.value == 150.0
    # No solar heat, and the fuel alone divides (R-02): 90 / 95.
    assert rooms.value == 94.7
    assert rooms.auxiliary_included is False
    assert boiler_efficiency(160.0, 100.0, 0.0, family=ROOM_CONTROLLER).value == 160.0
    assert (
        boiler_efficiency(160.0, 100.0, 0.0, family=HEAT_SOURCE_COUNTERS).value == 150.0
    )


def test_too_little_fuel_gives_no_value() -> None:
    value, attributes = efficiency_values({BOILER_HEAT: 0.05, FUEL: 0.09})
    assert value is None and attributes["reason"] == "too_little_fuel"
    value, attributes = efficiency_values({BOILER_HEAT: 0.09, FUEL: 0.1})
    assert value == pytest.approx(90.0) and "reason" not in attributes


def test_without_reported_solar_heat_nothing_is_guessed() -> None:
    value, attributes = efficiency_values({BOILER_HEAT: 90.0, FUEL: 100.0})
    assert value == pytest.approx(90.0)
    assert "solar_kwh" not in attributes
    # No auxiliary electricity reported: it counts as zero, and says so.
    assert attributes["auxiliary_electricity_kwh"] is None
    assert attributes["auxiliary_electricity_included"] is False
    assert attributes["efficiency_without_solar_percent"] == pytest.approx(90.0)
    value, attributes = efficiency_values({BOILER_HEAT: -1.0, FUEL: 100.0})
    assert value is None and attributes["reason"] == "implausible"
    value, attributes = efficiency_values({FUEL: 100.0})
    assert value is None and attributes["reason"] == "no_data"


# ----------------------------------------------------------------- entities
def _created(plant: Plant) -> dict[str, Any]:
    return {key: create() for key, create in _candidates(plant.coordinator)}


async def test_a_boiler_gets_its_efficiency_per_mode_and_period(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = boiler(hass, freezer)
    created = _created(plant)
    efficiency = {
        key: item for key, item in created.items() if key.startswith("efficiency:")
    }
    assert len(efficiency) == 21  # 3 modes x 7 periods
    assert all(isinstance(item, BoilerEfficiencySensor) for item in efficiency.values())
    enabled = sorted(
        key for key, item in efficiency.items() if item.entity_registry_enabled_default
    )
    assert enabled == [f"efficiency:total:{period.value}" for period in sorted(Period)]
    total = efficiency["efficiency:total:today"]
    assert total.unique_id == (
        "gateway-one:heatSources:emon:totalConsumption:calculated_boiler_efficiency_today"
    )
    heating = efficiency["efficiency:ch:previous_year"]
    assert heating.unique_id == (
        "gateway-one:heatSources:emon:chConsumption"
        ":calculated_boiler_efficiency_previous_year"
    )
    assert total.translation_key == "calculated_boiler_efficiency"
    assert total.native_unit_of_measurement == "%"
    assert total.state_class == "measurement"
    assert total.suggested_display_precision == 0
    assert "derived_from" in total._unrecorded_attributes
    # B3 (#155): no performance factors while the plant kind is not known
    # (burner energy, no heat pump); a boiler alone never gets them.
    factors = [key for key in created if key.startswith("factor:")]
    assert factors == []
    assert efficiency_name("en", Period.CURRENT_YEAR, "ch") == (
        "Heating \N{EN DASH} Boiler efficiency this year (calculated)"
    )
    assert efficiency_name("de", Period.TODAY, "total") == (
        "Gesamt \N{EN DASH} Kesselwirkungsgrad heute (berechnet)"
    )


async def test_a_heat_pump_gets_no_boiler_efficiency(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    assert not any(key.startswith("efficiency:") for key in _created(plant))
    assert efficiency_modes(plant.coordinator) == ()
    # A burner part of zero is no boiler either.
    counters(plant, burner=0.0)
    assert efficiency_modes(plant.coordinator) == ()


async def test_since_commissioning_from_the_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = boiler(hass, freezer, solar=50.0)
    sensor = await _sensor(plant, Period.SINCE_COMMISSIONING)
    assert sensor.native_value == pytest.approx(round(950.0 / 1020.0 * 100.0, 1))
    assert sensor.extra_state_attributes == {
        "heat_kwh": 900.0,
        "fuel_kwh": 1000.0,
        "auxiliary_electricity_kwh": 20.0,
        "auxiliary_electricity_included": True,
        "solar_kwh": 50.0,
        "efficiency_without_solar_percent": round(900.0 / 1020.0 * 100.0, 1),
        "derived_from": {TOTAL: "cloud"},
    }
    # Heating: no solar heat of its own.
    heating = await _sensor(plant, Period.SINCE_COMMISSIONING, "ch")
    assert heating.native_value == pytest.approx(round(630.0 / 714.0 * 100.0, 1))
    assert "solar_kwh" not in heating.extra_state_attributes
    # Without the burner reading: no value, never a guess.
    plant.cloud(TOTAL, values=({"outputProduced": 900.0},))
    sensor._refresh()
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {"reason": "no_data"}


async def test_today_starts_at_the_last_reading_before_midnight(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = boiler(hass, freezer)
    _at(plant, local(2026, 11, 14, 23, 50))
    engine = await _engine(plant)
    engine.track_boiler()
    heat, burner, electricity = 900.0, 1000.0, 20.0
    counters(plant, heat=heat, burner=burner, electricity=electricity)
    engine.sync()
    plant.later(10)  # 00:00
    for _ in range(13):
        counters(plant, heat=heat, burner=burner, electricity=electricity)
        engine.sync()
        heat, burner, electricity = heat + 0.9, burner + 1.0, electricity + 0.02
        plant.later(5)
    assert engine._baseline_method == "midnight"
    today = await _sensor(plant, Period.TODAY, engine=engine)
    attributes = today.extra_state_attributes
    assert attributes["heat_kwh"] == pytest.approx(0.9 * 12)
    assert attributes["fuel_kwh"] == pytest.approx(12.0)
    assert today.native_value == pytest.approx(
        round(0.9 * 12 / (12.0 + 0.02 * 12) * 100.0, 1)
    )
    assert attributes["derived_from"] == {TOTAL: "cloud"}
    assert attributes["days"] == 1 and attributes["missing_days"] == 0
    # The start of the day survives a restart; a heat pump's row stays as it was.
    await flush_store(derived_store(hass)._store)
    row = derived_store(hass).get("gateway-one:performance:today")
    assert row is not None and row["boiler_baseline"]["total:fuel"] == 1000.0
    engine.stop()
    hass.data.pop(derived_store_module._STORE)
    again = await _engine(plant)
    again.track_boiler()
    restarted = await _sensor(plant, Period.TODAY, engine=again)
    assert restarted.native_value == today.native_value
    # Just after the next midnight: too little fuel so far.
    _at(plant, local(2026, 11, 15, 23, 55))
    counters(plant, heat=heat, burner=burner, electricity=electricity)
    again.sync()
    _at(plant, local(2026, 11, 16, 0, 5))
    counters(plant, heat=heat + 0.04, burner=burner + 0.05, electricity=electricity)
    restarted._refresh()
    assert restarted.native_value is None
    assert restarted.extra_state_attributes["reason"] == "too_little_fuel"


async def test_a_heat_pump_keeps_its_saved_row(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    engine = await _engine(plant)
    engine.sync()
    await flush_store(derived_store(hass)._store)
    row = derived_store(hass).get("gateway-one:performance:today")
    assert row is not None and "boiler_baseline" not in row and "boiler_last" not in row


def _view(**extra: dict[date, float]) -> View:
    first, yesterday = date(2026, 10, 1), date(2026, 11, 14)
    return View(
        {
            "total_heat": _span(first, yesterday, 72.0),
            "total_burner": _span(first, yesterday, 80.0),
            "total_electricity": _span(first, yesterday, 0.8),
            **extra,
        },
        source="cloud",
    )


async def test_the_periods_from_the_recordings(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    plant = boiler(hass, freezer)
    _at(plant, local(2026, 11, 15, 12, 0))
    view = _view(solar=_span(date(2026, 10, 1), date(2026, 11, 14), 8.0))
    monkeypatch.setattr(VIEW, lambda _hass, _gateway: view)
    engine = await _engine(plant)
    engine.track_boiler()
    # Until the history is read: loading.
    month = await _sensor(plant, Period.PREVIOUS_MONTH, engine=engine)
    assert month.extra_state_attributes == {"reason": "history_loading"}
    await engine.async_refresh(full=True)
    # The recordings are read every hour for the burner, the boiler's
    # electricity, its heat and solar.
    assert {"total_burner", "total_electricity", "total_heat", "solar"} <= set(
        view.keys
    )
    yesterday = await _sensor(plant, Period.YESTERDAY, engine=engine)
    assert yesterday.native_value == pytest.approx(round(80.0 / 80.8 * 100.0, 1))
    attributes = yesterday.extra_state_attributes
    assert attributes["solar_kwh"] == pytest.approx(8.0)
    assert attributes["efficiency_without_solar_percent"] == pytest.approx(
        round(72.0 / 80.8 * 100.0, 1)
    )
    assert attributes["period_start"] == attributes["period_end"] == "2026-11-14"
    assert attributes["derived_from"] == {
        BY_KEY[key].path: "recording"
        for key in ("solar", "total_burner", "total_electricity", "total_heat")
    }
    month._refresh()
    assert month.native_value == yesterday.native_value
    assert month.extra_state_attributes["days"] == 31
    assert month.extra_state_attributes["heat_kwh"] == pytest.approx(31 * 72.0)
    # This month: the days so far, today unknown (no start of the day).
    current = await _sensor(plant, Period.CURRENT_MONTH, engine=engine)
    assert current.extra_state_attributes["days"] == 14
    assert current.extra_state_attributes["missing_days"] == 1
    # Heating has no recordings: no value.
    heating = await _sensor(plant, Period.YESTERDAY, "ch", engine=engine)
    assert heating.native_value is None
    assert heating.extra_state_attributes == {"reason": "no_data"}


async def test_a_day_without_its_fuel_does_not_count(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    plant = boiler(hass, freezer)
    _at(plant, local(2026, 11, 15, 12, 0))
    view = _view()
    del view.days["total_burner"][date(2026, 11, 14)]
    del view.days["total_electricity"][date(2026, 11, 13)]
    monkeypatch.setattr(VIEW, lambda _hass, _gateway: view)
    engine = await _engine(plant)
    engine.track_boiler()
    await engine.async_refresh(full=True)
    yesterday = await _sensor(plant, Period.YESTERDAY, engine=engine)
    assert yesterday.native_value is None
    assert yesterday.extra_state_attributes["reason"] == "no_data"
    current = await _sensor(plant, Period.CURRENT_MONTH, engine=engine)
    attributes = current.extra_state_attributes
    assert attributes["days"] == 13 and attributes["missing_days"] == 2
    # A day without the auxiliary electricity still counts (it adds 0).
    assert attributes["auxiliary_electricity_kwh"] == pytest.approx(12 * 0.8)
    assert attributes["heat_kwh"] == pytest.approx(13 * 72.0)


# ------------------------------------------------------------------- hybrid
async def test_a_hybrid_system_gets_no_value(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    from custom_components.bosch_buderus_heating.plant_detection import PlantResult

    plant = boiler(hass, freezer)
    sensor = await _sensor(plant, Period.SINCE_COMMISSIONING)
    assert sensor.native_value is not None
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult("hybrid"))
    sensor._refresh()
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {"reason": HYBRID_SYSTEM}
    assert not any(key.startswith("efficiency:") for key in _created(plant))
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult("boiler"))
    assert efficiency_modes(plant.coordinator) == ("total", "ch", "dhw")
    # The gateway's collection counting a compressor: a hybrid system too.
    plant.cloud(
        TOTAL,
        values=(
            {"outputProduced": 900.0},
            {"burner": 1000.0},
            {"compressor": 300.0},
        ),
    )
    assert efficiency_modes(plant.coordinator) == ()


# ------------------------------------------------- real runs of the recordings
def _boiler_collection(coordinator: Any) -> None:
    coordinator.resources[TOTAL] = Resource(
        TOTAL,
        value=None,
        has_value=False,
        values=({"outputProduced": 900.0}, {"burner": 1000.0}, {"electricity": 20.0}),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )


async def _cloud_boiler(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    answers: dict[str, Callable[[str], Any]],
) -> tuple[Any, Any, list[tuple[str, str]], Any, PerformanceHistory]:
    from tests.test_icom_heat_pump_recordings import NOW, plant, recordings
    from tests.test_recordings_manager import Clock

    freezer.move_to(NOW)
    coordinator = await plant(hass, "issue_130_boiler")
    _boiler_collection(coordinator)
    clock = Clock(NOW)
    manager, calls = await recordings(hass, coordinator, clock, answers)
    engine = PerformanceHistory(hass, coordinator)
    await engine.async_start(schedule=False)
    engine.track_boiler()
    await engine.async_refresh(full=True)
    await manager.async_run("start")
    return coordinator, manager, calls, clock, engine


def _answers(
    burner: Callable[[str], Any] | None = None,
) -> dict[str, Callable[[str], Any]]:
    from tests.test_icom_heat_pump_recordings import recording

    answers: dict[str, Callable[[str], Any]] = {
        BY_KEY["total_heat"].path: lambda interval: recording(interval, 3.0),
        BY_KEY["total_electricity"].path: lambda interval: recording(interval, 0.05),
    }
    answers[BY_KEY["total_burner"].path] = burner or (
        lambda interval: recording(interval, 3.5)
    )
    return answers


async def _hour(
    freezer: FrozenDateTimeFactory, manager: Any, clock: Any, engine: Any
) -> None:
    clock.now += timedelta(hours=1)
    freezer.move_to(clock.now)
    await manager.async_run("hourly")
    await engine.async_refresh()


async def test_a_cloud_boiler_over_real_runs(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    coordinator, manager, calls, clock, engine = await _cloud_boiler(
        hass, freezer, _answers()
    )
    assert {"total_burner", "total_electricity", "total_heat", "solar"} <= (
        manager.hourly_series()
    )
    sensor = BoilerEfficiencySensor(coordinator, engine, Period.YESTERDAY, "total")
    sensor._refresh()
    # Yesterday is read once so far: not confirmed, no value yet.
    assert sensor.native_value is None
    calls.clear()
    await _hour(freezer, manager, clock, engine)
    # The burner is read again every hour, so yesterday is confirmed.
    assert BY_KEY["total_burner"].path in {path for path, _ in calls}
    sensor._refresh()
    attributes = sensor.extra_state_attributes
    assert attributes["heat_kwh"] == pytest.approx(72.0)
    assert attributes["fuel_kwh"] == pytest.approx(84.0)
    assert attributes["auxiliary_electricity_kwh"] == pytest.approx(1.2)
    assert sensor.native_value == pytest.approx(round(72.0 / 85.2 * 100.0, 1))
    # Released: the burner is no longer read every hour.
    engine.stop()
    assert "total_burner" not in manager.hourly_series()
    manager.stop()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("failure", ["error", "gap", "missing"])
async def test_a_failing_burner_recording_leaves_the_value_unknown(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, failure: str
) -> None:
    from tests.test_icom_heat_pump_recordings import recording

    def burner(interval: str) -> Any:
        if failure == "error":
            raise ValueError("unreadable")
        # A gap: c = 0 with the placeholder 1. On this K30/K40 family gateway
        # a larger sum without a count is a value like in the app (R-18).
        return recording(interval, 1.0, count=0)

    answers = _answers(burner)
    if failure == "missing":
        del answers[BY_KEY["total_burner"].path]  # 404
    coordinator, manager, _calls, clock, engine = await _cloud_boiler(
        hass, freezer, answers
    )
    await _hour(freezer, manager, clock, engine)
    for period in (Period.YESTERDAY, Period.CURRENT_MONTH):
        sensor = BoilerEfficiencySensor(coordinator, engine, period, "total")
        sensor._refresh()
        assert sensor.native_value is None
        assert sensor.extra_state_attributes["reason"] == "no_data"
    # The heat alone is there.
    assert engine._recorded[("total", BOILER_HEAT)]
    engine.stop()
    manager.stop()
    await coordinator.async_shutdown()
