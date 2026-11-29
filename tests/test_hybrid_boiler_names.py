"""X112.B: on a hybrid system the gateway's heat is named after the boiler.

The gateway's collections and recordings of total, heating and hot water
count the boiler's heat on a hybrid system (#138); the heat pump counts its
own under its heat source. Their entities are named *Boiler - Total - Heat
produced* (German *Kessel - Gesamt - Erzeugte Wärme*), the period entities
and statistics as well. Unique IDs stay, and a new entity gets the entity ID
of the name before. A plant with a heat pump only keeps its names.
Synthetic values in the shape of the collections in #138.
"""

from __future__ import annotations

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.burner_share import hybrid_plant
from custom_components.bosch_buderus_heating.recordings.measures import (
    boiler_heat,
    entity_name,
    entity_specs,
    measure_name,
    measures,
    statistic_name,
)
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    HEAT_SOURCE_SERIES,
    ICOM_HEAT_PUMP_SERIES,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.test_derived_values import CH, DHW, TOTAL, Plant, air
from tests.test_hybrid_environmental_entity import hybrid
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_recordings_manager import Clock

HYBRID_CONTROL = "/heatSources/hybrid/activeHeatSource"
DASH = "\N{EN DASH}"
GATEWAY_HEAT = BY_KEY["total_heat"].path
HS2_HEAT = next(
    item.path for item in HEAT_SOURCE_SERIES if item.key == "hs2_total_heat"
)


def heat_reading(plant: Plant, path: str) -> BoschBuderusSensor:
    description = next(
        item
        for item in build_sensor_descriptions(plant.coordinator.resources)
        if item.resource_path == path
        and item.value_kind == "nested"
        and item.value_key == "outputProduced"
    )
    return BoschBuderusSensor(plant.coordinator, description)


def with_hybrid_control(plant: Plant) -> Plant:
    """A resource of the hybrid control: a hybrid system is detected."""
    return plant.cloud(HYBRID_CONTROL, "heatPump")


# ------------------------------------------------------------------ live
@pytest.mark.parametrize(
    ("path", "mode"), [(TOTAL, "Total"), (CH, "Heating"), (DHW, "Hot water")]
)
def test_the_gateways_heat_of_a_hybrid_is_named_after_the_boiler(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, path: str, mode: str
) -> None:
    heat_pump = heat_reading(air(hass, freezer), path)
    hybrid_system = with_hybrid_control(hybrid(air(hass, freezer)))
    assert hybrid_plant(hybrid_system.coordinator)
    entity = heat_reading(hybrid_system, path)
    assert entity.name is not None and entity.name.endswith(
        f"Boiler {DASH} {mode} {DASH} Heat produced"
    )
    assert heat_pump.name is not None and heat_pump.name.endswith(
        f"{mode} {DASH} Heat produced"
    )
    assert "Boiler" not in heat_pump.name
    # Unique ID and the entity ID of a new entity stay those of before.
    assert entity.unique_id == heat_pump.unique_id
    assert entity.suggested_object_id == entity.name.replace(f"Boiler {DASH} ", "")
    assert heat_pump.suggested_object_id == heat_pump.name


async def test_the_german_name(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    await hass.config.async_update(language="de")
    entity = heat_reading(with_hybrid_control(hybrid(air(hass, freezer))), TOTAL)
    assert entity.name is not None and entity.name.endswith(
        f"Kessel {DASH} Gesamt {DASH} Erzeugte Wärme"
    )


def test_a_burner_share_without_a_hybrid_system_keeps_the_name(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Burner energy alone (a boiler's collection) is no hybrid system."""
    plant = hybrid(air(hass, freezer))
    assert not hybrid_plant(plant.coordinator)
    entity = heat_reading(plant, TOTAL)
    assert entity.name is not None and "Boiler" not in entity.name


def test_other_readings_of_a_hybrid_keep_their_names(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = with_hybrid_control(hybrid(air(hass, freezer)))
    plant.cloud(
        "/heatSources/emon/coolingConsumption", values=({"outputProduced": 5.0},)
    )
    names = {
        BoschBuderusSensor(plant.coordinator, item).name
        for item in build_sensor_descriptions(plant.coordinator.resources)
        if "/emon/" in item.resource_path
    }
    heat = sorted(
        name for name in names if name and "Boiler" in name and "Heat produced" in name
    )
    # The three heat readings of the gateway; cooling and the heat pump's
    # own collections keep their names.
    assert len(heat) == 3
    assert all(
        any(
            name.endswith(f"Boiler {DASH} {mode} {DASH} Heat produced") for name in heat
        )
        for mode in ("Total", "Heating", "Hot water")
    )


# ------------------------------------------------------------ recordings
def test_the_measure_names() -> None:
    gateway = measures(("total_heat", "ch_heat", "dhw_heat", "total_electricity"))
    by_key = {item.key: item for item in gateway}
    for key in ("total_heat", "ch_heat", "dhw_heat"):
        assert boiler_heat(by_key[key])
    assert measure_name("en", by_key["total_heat"], boiler=True) == (
        f"Boiler {DASH} Total {DASH} Heat produced"
    )
    assert measure_name("de", by_key["dhw_heat"], boiler=True) == (
        f"Kessel {DASH} Warmwasser {DASH} Erzeugte Wärme"
    )
    assert measure_name("en", by_key["total_heat"]) == f"Total {DASH} Heat produced"
    # Never the electricity, the heat pump's own series or the energy
    # monitoring of an iCom gateway (the heat pump's heat).
    assert not boiler_heat(by_key["total_electricity"])
    assert measure_name("en", by_key["total_electricity"], boiler=True) == (
        measure_name("en", by_key["total_electricity"])
    )
    others = measures(("hs2_total_heat", *(item.key for item in ICOM_HEAT_PUMP_SERIES)))
    for item in others:
        assert not boiler_heat(item)
        assert measure_name("en", item, boiler=True) == measure_name("en", item)
    spec = next(
        item
        for item in entity_specs(gateway)
        if item.measure.key == "ch_heat" and item.method == "calculated"
    )
    assert entity_name("en", spec, boiler=True).startswith(
        f"Boiler {DASH} Heating {DASH} Heat produced"
    )
    assert statistic_name("en", BY_KEY["total_heat"], boiler=True) == (
        f"Boiler {DASH} Total {DASH} Heat produced (system recording)"
    )


def _answers() -> dict[str, Any]:
    return {
        GATEWAY_HEAT: lambda interval: recording(interval, 3.0),
        HS2_HEAT: lambda interval: recording(interval, 2.0),
    }


@pytest.mark.parametrize(("case", "boiler"), [("hybman", True), ("k40_own", False)])
async def test_the_period_entities_of_the_gateways_heat(
    hass: HomeAssistant, case: str, boiler: bool
) -> None:
    coordinator = await plant(hass, case)
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), _answers())
    await manager.async_run("start")
    specs = [
        spec
        for spec in manager.specs()
        if spec.measure.key == "total_heat" and spec.period.value == "yesterday"
    ]
    assert specs
    for spec in specs:
        entity = RecordingPeriodSensor(coordinator, manager, spec)
        before = entity_name("en", spec)
        assert entity.name is not None
        if boiler:
            assert entity.name.endswith(f"Boiler {DASH} {before}")
            # The entity ID of a new entity stays the one of before.
            assert entity.suggested_object_id is not None
            assert entity.suggested_object_id.endswith(before)
            assert "Boiler" not in entity.suggested_object_id
        else:
            assert entity.name.endswith(before) and "Boiler" not in entity.name
    assert manager._boiler_heat(BY_KEY["total_heat"]) is boiler
    assert manager._statistic_name("en", BY_KEY["total_heat"]).startswith(
        "Boiler" if boiler else "Total"
    )
    assert manager._boiler_heat(BY_KEY["total_electricity"]) is False
    await coordinator.async_shutdown()
