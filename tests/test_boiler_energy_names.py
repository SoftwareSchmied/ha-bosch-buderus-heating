"""P15.2: the boiler's own electricity and the burner are named as such.

On a boiler or a hybrid system the energy collection's own ``electricity``
part is the boiler's auxiliary electricity: the total electricity taken
directly from it is named "Boiler auxiliary electricity" and carries
``heat_generator: boiler``. The burner part is named "Burner" (German
"Brenner"). A heat pump's electricity (its own part without a burner, or the
sum of compressor and heater) keeps its name. Unique IDs stay. Synthetic
collections.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.measures import (
    EntitySpec,
    boiler_measure,
    entity_name,
    measures,
    statistic_name,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.test_derived_values import CH, TOTAL, Plant, air
from tests.test_perf_hybrid_helpers import HS2_TOTAL

PLANT = "custom_components.bosch_buderus_heating.plant_inputs.current_plant"


def _sensor(
    plant: Plant, path: str, kind: str, key: str | None = None
) -> BoschBuderusSensor:
    resource = plant.coordinator.resources[path]
    for description in build_sensor_descriptions({path: resource}):
        if description.value_kind == kind and (
            key is None or description.value_key == key
        ):
            return BoschBuderusSensor(plant.coordinator, description)  # type: ignore[arg-type]
    raise AssertionError(f"no {kind} sensor for {path}")


def _with_kind(monkeypatch: pytest.MonkeyPatch, kind: str | None) -> None:
    result = PlantResult(kind) if kind is not None else None
    monkeypatch.setattr(PLANT, lambda _coordinator: result)


def _direct(plant: Plant, path: str = TOTAL, *, burner: bool = False) -> Plant:
    parts: tuple[dict[str, float], ...] = (
        {"outputProduced": 900.0, "electricity": 45.0},
    )
    if burner:
        parts = (*parts, {"burner": 1100.0})
    return plant.cloud(path, values=parts)


@pytest.mark.parametrize(
    ("language", "name"),
    [
        ("en", "Boiler auxiliary electricity"),
        ("de", "Kessel-Hilfsstrom"),
    ],
)
async def test_a_collection_with_a_burner_names_its_electricity_the_boilers(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    language: str,
    name: str,
) -> None:
    _with_kind(monkeypatch, None)
    hass.config.language = language
    plant = _direct(air(hass, freezer), burner=True)
    sensor = _sensor(plant, TOTAL, "total_electricity")
    assert name in str(sensor.name)
    assert sensor.unique_id == "gateway-one:gateway:total_electricity"
    assert sensor.native_value == pytest.approx(45.0)
    attributes = sensor.extra_state_attributes or {}
    assert attributes["value_source"] == "direct"
    assert attributes["heat_generator"] == "boiler"
    burner = _sensor(plant, TOTAL, "nested", "burner")
    assert str(burner.name).endswith("Brenner" if language == "de" else "Burner")
    assert (burner.extra_state_attributes or {})["heat_generator"] == "boiler"


@pytest.mark.parametrize(("kind", "boiler"), [("boiler", True), ("hybrid", True)])
async def test_the_plant_kind_names_the_gateways_electricity_the_boilers(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    boiler: bool,
) -> None:
    """Without a burner part: a boiler or hybrid plant kind decides."""
    _with_kind(monkeypatch, kind)
    plant = _direct(air(hass, freezer))
    _direct(plant, CH)
    for path, unique in (
        (TOTAL, "gateway-one:gateway:total_electricity"),
        (CH, "gateway-one:gateway:heating_electricity"),
    ):
        sensor = _sensor(plant, path, "total_electricity")
        assert ("Boiler auxiliary electricity" in str(sensor.name)) is boiler
        assert sensor.unique_id == unique
        attributes = sensor.extra_state_attributes or {}
        assert attributes.get("heat_generator") == ("boiler" if boiler else None)


@pytest.mark.parametrize("kind", ["heat_pump", None])
async def test_a_heat_pumps_own_electricity_keeps_its_name(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
    kind: str | None,
) -> None:
    """A heat pump that reports an ``electricity`` part, no burner."""
    _with_kind(monkeypatch, kind)
    plant = _direct(air(hass, freezer))
    sensor = _sensor(plant, TOTAL, "total_electricity")
    assert str(sensor.name).endswith("Electricity consumption")
    attributes = sensor.extra_state_attributes or {}
    assert attributes["value_source"] == "direct"
    assert "heat_generator" not in attributes


async def test_a_sum_of_compressor_and_heater_keeps_its_name_on_a_hybrid(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_kind(monkeypatch, "hybrid")
    plant = air(hass, freezer)  # compressor and heater parts
    sensor = _sensor(plant, TOTAL, "total_electricity")
    assert str(sensor.name).endswith("Electricity consumption")
    attributes = sensor.extra_state_attributes or {}
    assert attributes["value_source"] == "calculated"
    assert "heat_generator" not in attributes


async def test_the_heat_pumps_own_collection_on_a_hybrid_keeps_its_name(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """hs2 of a hybrid system is the heat pump: its electricity is its own."""
    _with_kind(monkeypatch, "hybrid")
    plant = _direct(air(hass, freezer), HS2_TOTAL)
    sensor = _sensor(plant, HS2_TOTAL, "total_electricity")
    assert str(sensor.name).endswith("Electricity consumption")
    assert "heat_generator" not in (sensor.extra_state_attributes or {})
    # A burner part there still counts the boiler.
    _direct(plant, HS2_TOTAL, burner=True)
    sensor = _sensor(plant, HS2_TOTAL, "total_electricity")
    assert "Boiler auxiliary electricity" in str(sensor.name)


# ------------------------------------------------------------- recordings
def _spec(key: str, *available: str) -> EntitySpec:
    measure = next(item for item in measures(available or (key,)) if item.key == key)
    return EntitySpec(measure, Period.YESTERDAY, measure.primary)


def test_the_period_names_of_the_boilers_series() -> None:
    direct = _spec("total_electricity")
    assert boiler_measure(direct.measure)
    assert entity_name("en", direct) == (
        "Total \N{EN DASH} Boiler auxiliary electricity yesterday (system recording)"
    )
    assert entity_name("de", direct) == (
        "Gesamt \N{EN DASH} Kessel-Hilfsstrom gestern (Anlagenaufzeichnung)"
    )
    assert statistic_name("en", BY_KEY["ch_electricity"]) == (
        "Heating \N{EN DASH} Boiler auxiliary electricity (system recording)"
    )
    summed = _spec("total_electricity", "total_compressor", "total_eheater")
    assert not boiler_measure(summed.measure)
    assert entity_name("en", summed) == (
        "Total \N{EN DASH} Electricity yesterday (system recording)"
    )
    burner = _spec("total_burner")
    assert boiler_measure(burner.measure)
    assert entity_name("de", burner) == (
        "Gesamt \N{EN DASH} Brennerenergie gestern (Anlagenaufzeichnung)"
    )
    assert not boiler_measure(_spec("total_heat").measure)


async def test_the_period_entities_of_the_boiler_carry_the_attribute(
    hass: HomeAssistant,
) -> None:
    from custom_components.bosch_buderus_heating.recordings.sensor import (
        RecordingPeriodSensor,
    )
    from tests.test_icom_heat_pump_recordings import NOW, plant, recordings
    from tests.test_recordings_manager import Clock

    coordinator = await plant(hass, "k40_own")
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), {})
    found: Callable[[EntitySpec], dict[str, object]] = lambda spec: dict(  # noqa: E731
        RecordingPeriodSensor(coordinator, manager, spec).extra_state_attributes
    )
    assert found(_spec("total_electricity"))["heat_generator"] == "boiler"
    assert found(_spec("dhw_burner"))["heat_generator"] == "boiler"
    summed = _spec("total_electricity", "total_compressor", "total_eheater")
    assert "heat_generator" not in found(summed)
    await coordinator.async_shutdown()
