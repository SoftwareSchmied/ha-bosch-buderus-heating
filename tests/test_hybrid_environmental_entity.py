"""X112.A: the environmental energy entity of a hybrid system (#138).

On a hybrid system the gateway's collections count the boiler: heat, burner
and the boiler's own electricity, no compressor and no heater part. The heat
pump reports its own heat and compressor under its heat source (hs2). The
entity *Total - Environmental energy (calculated)* is created from those
counters (heat minus compressor, unknown when negative), enabled for the
total and disabled for heating and hot water, with the attribute
``basis: heat_pump_counters``. A plant with a heat pump only is unchanged and
never gets a second entity. Synthetic values in the shape of the collections
of the hybrid system in #138.
"""

from __future__ import annotations

from collections.abc import Iterable

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.burner_share import BURNER_SHARE
from custom_components.bosch_buderus_heating.performance import HEAT_PUMP_COUNTERS
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    BoschBuderusSensorEntityDescription,
    build_sensor_descriptions,
    sensor_unique_suffix,
)
from tests.test_derived_values import CH, DHW, TOTAL, Plant, air
from tests.test_perf_hybrid_helpers import HS2_CH, HS2_DHW, HS2_TOTAL

ENVIRONMENTAL = "environmental_energy"


def gateway_of_a_hybrid(
    plant: Plant, *, heat: float = 1134.0, burner: float = 1300.0
) -> Plant:
    """The gateway's collections: the boiler's heat, burner and electricity."""
    for path in (TOTAL, CH, DHW):
        plant.cloud(
            path,
            values=(
                {"outputProduced": heat},
                {"burner": burner},
                {"electricity": 21.0},
            ),
        )
    return plant


def heat_pump_counters(
    plant: Plant, path: str, *, heat: float, compressor: float
) -> Plant:
    """The heat pump's own collection: heat and compressor only."""
    return plant.cloud(
        path, values=({"outputProduced": heat}, {"compressor": compressor})
    )


def hybrid(plant: Plant, **kwargs: float) -> Plant:
    gateway_of_a_hybrid(plant, **kwargs)
    heat_pump_counters(plant, HS2_TOTAL, heat=1804.0, compressor=520.0)
    heat_pump_counters(plant, HS2_CH, heat=1500.0, compressor=420.0)
    heat_pump_counters(plant, HS2_DHW, heat=304.0, compressor=100.0)
    return plant


def environmental(
    plant: Plant,
) -> dict[str, BoschBuderusSensorEntityDescription]:
    found: dict[str, BoschBuderusSensorEntityDescription] = {}
    for item in build_sensor_descriptions(plant.coordinator.resources):
        if item.value_kind == ENVIRONMENTAL:
            assert item.resource_path not in found  # never a second entity
            found[item.resource_path] = item
    return found


def sensor(plant: Plant, path: str = TOTAL) -> BoschBuderusSensor:
    return BoschBuderusSensor(plant.coordinator, environmental(plant)[path])


def attributes(entity: BoschBuderusSensor) -> dict[str, object]:
    """The attributes of the calculation (without the reading's origin)."""
    found = dict(entity.extra_state_attributes or {})
    found.pop("source", None)
    return found


def _keys(items: Iterable[BoschBuderusSensorEntityDescription]) -> list[str]:
    return sorted(sensor_unique_suffix(item) for item in items)


def test_a_hybrid_gets_the_entity_from_the_heat_pumps_counters(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = hybrid(air(hass, freezer))
    found = environmental(plant)
    assert set(found) == {TOTAL, CH, DHW}
    # The unique IDs of the entities a heat pump gets: the total keeps the
    # one of before, the modes the one of their collection.
    assert sensor_unique_suffix(found[TOTAL]) == f"gateway:{ENVIRONMENTAL}"
    assert found[TOTAL].entity_registry_enabled_default is True
    assert found[CH].entity_registry_enabled_default is False
    assert found[DHW].entity_registry_enabled_default is False
    total = sensor(plant)
    assert total.native_value == pytest.approx(1804.0 - 520.0)
    assert attributes(total) == {"basis": HEAT_PUMP_COUNTERS}
    assert sensor(plant, CH).native_value == pytest.approx(1080.0)
    assert sensor(plant, DHW).native_value == pytest.approx(204.0)


def test_the_unique_ids_are_those_of_a_heat_pump(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    hybrid_plant = hybrid(air(hass, freezer))
    heat_pump = air(hass, freezer)
    assert _keys(environmental(hybrid_plant).values()) == _keys(
        environmental(heat_pump).values()
    )


def test_a_negative_difference_has_no_value(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = hybrid(air(hass, freezer))
    heat_pump_counters(plant, HS2_TOTAL, heat=500.0, compressor=520.0)
    total = sensor(plant)
    assert total.native_value is None
    assert attributes(total) == {"basis": HEAT_PUMP_COUNTERS}


def test_without_a_burner_share_the_heat_pumps_counters_count_as_well(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """No burner energy yet and no hybrid evidence: the gateway's collection
    has no electricity parts of its own, so the heat pump's counters count."""
    plant = hybrid(air(hass, freezer), burner=0.0)
    total = sensor(plant)
    assert total.native_value == pytest.approx(1284.0)
    assert attributes(total) == {"basis": HEAT_PUMP_COUNTERS}


def test_a_stale_heat_pump_reading_leaves_the_value_unknown(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = hybrid(air(hass, freezer))
    total = sensor(plant)
    plant.stale_cloud(HS2_TOTAL)
    assert total.native_value is None
    assert attributes(total) == {"reason": BURNER_SHARE}


@pytest.mark.parametrize(
    "heat_pump",
    [
        None,  # no counters of the heat pump at all
        {"outputProduced": 1804.0},  # its heat without its compressor
        # A boiler's collection under a heat source is never the heat pump's.
        {"outputProduced": 900.0, "electricity": 12.0, "burner": 1100.0},
    ],
)
def test_without_the_heat_pumps_counters_there_is_no_entity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    heat_pump: dict[str, float] | None,
) -> None:
    plant = gateway_of_a_hybrid(air(hass, freezer))
    for path in (HS2_TOTAL, HS2_CH, HS2_DHW):
        if heat_pump is not None:
            plant.cloud(
                path, values=tuple({key: value} for key, value in heat_pump.items())
            )
    assert environmental(plant) == {}


def test_a_missing_collection_of_a_mode_gives_that_mode_no_entity(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = gateway_of_a_hybrid(air(hass, freezer))
    heat_pump_counters(plant, HS2_TOTAL, heat=1804.0, compressor=520.0)
    assert set(environmental(plant)) == {TOTAL}


def test_a_heat_pump_only_plant_is_unchanged(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = air(hass, freezer)
    before = environmental(plant)
    assert set(before) == {TOTAL, CH, DHW}
    total = sensor(plant)
    assert total.native_value == pytest.approx(1614.45 - 400.0)
    assert attributes(total) == {}
    # Counters of its heat source add no second entity and change nothing.
    heat_pump_counters(plant, HS2_TOTAL, heat=1804.0, compressor=520.0)
    after = environmental(plant)
    assert after == before
    assert sensor(plant).native_value == pytest.approx(1614.45 - 400.0)
    assert attributes(sensor(plant)) == {}
