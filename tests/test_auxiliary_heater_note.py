"""A cascade whose auxiliary heater is not in the energy values says so.

Real coordinators with the plant model of synthetic cases (no real
installation): the produced heat, the electric heater and the calculated
performance factors carry the note; the values themselves stay.
"""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.auxiliary_heater_note import (
    AUXILIARY_HEATER_TYPE_PATH,
    auxiliary_heater_note,
)
from custom_components.bosch_buderus_heating.performance_history import Period
from custom_components.bosch_buderus_heating.performance_sensors import (
    PerformanceFactorSensor,
)
from custom_components.bosch_buderus_heating.plant_inputs import current_plant
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.recordings.measures import (
    EntitySpec,
    Measure,
)
from custom_components.bosch_buderus_heating.recordings.periods import (
    Period as RecordingPeriod,
)
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from custom_components.bosch_buderus_heating.recordings.series import Quantity
from tests.test_icom_heat_pump_recordings import ANCHOR, NOW, recordings
from tests.test_plant_detection import load_case
from tests.test_plant_inputs import _coordinator as plant_coordinator
from tests.test_plant_inputs import _start
from tests.test_recordings_manager import Clock

NOTE = {"auxiliary_heater_not_included": True}


async def plant_with(
    hass: HomeAssistant, case: dict[str, Any], heater_type: object = None
) -> Any:
    coordinator = plant_coordinator(hass, case)
    coordinator.resources[ANCHOR] = Resource(
        ANCHOR,
        value=10,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue"),
    )
    if heater_type is not None:
        coordinator.resources[AUXILIARY_HEATER_TYPE_PATH] = Resource(
            AUXILIARY_HEATER_TYPE_PATH,
            value=heater_type,
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="floatValue"
                if isinstance(heater_type, int)
                else "stringValue"
            ),
        )
    coordinator.local_selection.running_sources = lambda: ()
    await _start(hass, coordinator)
    return coordinator


def cascade() -> dict[str, Any]:
    return copy.deepcopy(load_case("cascade"))


def single() -> dict[str, Any]:
    case = cascade()
    case["values"]["/system/type"] = "heatpump_single"
    case["values"].pop("/heatSources/hs2/type")
    return case


def unknown_system() -> dict[str, Any]:
    case = cascade()
    case["values"]["/system/type"] = "unknown"
    return case


def _measure(key: str, kind: str, mode: str = "total") -> Measure:
    return Measure(
        key, mode, kind, Quantity.ENERGY, (key,), f"x:{key}", None, "recording"
    )


async def _attributes(hass: HomeAssistant, coordinator: Any) -> dict[str, Any]:
    """The attributes of each kind of sensor, by name."""
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), {})
    shown = {}
    for name, measure in (
        ("heat", _measure("total_heat", "heat")),
        ("eheater", _measure("total_eheater", "eheater")),
        ("electricity", _measure("total_electricity", "electricity")),
        ("compressor", _measure("total_compressor", "compressor")),
    ):
        spec = EntitySpec(measure, RecordingPeriod.YESTERDAY, "recording")
        shown[name] = dict(
            RecordingPeriodSensor(coordinator, manager, spec).extra_state_attributes
        )
    factor = PerformanceFactorSensor(
        coordinator, Mock(history_read=True), Period.TODAY, "total"
    )
    shown["factor"] = dict(factor.extra_state_attributes or {})
    return shown


@pytest.mark.parametrize("heater_type", ["fossil_10v_xcu", "electric_10v_xcu"])
async def test_a_cascade_with_a_10v_heater_notes_it(
    hass: HomeAssistant, heater_type: str
) -> None:
    coordinator = await plant_with(hass, cascade(), heater_type)
    assert current_plant(coordinator).cascade is True
    expected = {**NOTE, "auxiliary_heater_type": heater_type}
    assert auxiliary_heater_note(coordinator) == expected
    shown = await _attributes(hass, coordinator)
    for name in ("heat", "eheater", "factor"):
        assert {key: shown[name].get(key) for key in expected} == expected, name
    for name in ("electricity", "compressor"):
        assert "auxiliary_heater_not_included" not in shown[name], name
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("case", "heater_type"),
    [
        (single, "fossil_10v_xcu"),
        (unknown_system, "fossil_10v_xcu"),
        (cascade, "electric"),
        (cascade, "fossil"),
        (cascade, 3),
        (cascade, None),
    ],
)
async def test_no_note_otherwise(
    hass: HomeAssistant, case: Any, heater_type: object
) -> None:
    coordinator = await plant_with(hass, case(), heater_type)
    assert auxiliary_heater_note(coordinator) == {}
    shown = await _attributes(hass, coordinator)
    assert not any("auxiliary_heater_not_included" in item for item in shown.values())
    await coordinator.async_shutdown()


async def test_the_cascade_condition_of_the_cases(hass: HomeAssistant) -> None:
    for case, expected in ((single, False), (unknown_system, None), (cascade, True)):
        coordinator = await plant_with(hass, case())
        assert current_plant(coordinator).cascade is expected
        await coordinator.async_shutdown()


async def test_the_note_leaves_the_other_attributes(hass: HomeAssistant) -> None:
    coordinator = await plant_with(hass, cascade(), "fossil_10v_xcu")
    factor = PerformanceFactorSensor(
        coordinator, Mock(history_read=True), Period.TODAY, "total"
    )
    plain = factor._period_attributes() or {}
    attributes = factor.extra_state_attributes or {}
    assert {key: attributes[key] for key in plain} == plain
    assert factor.native_value is None
    await coordinator.async_shutdown()


def test_without_a_coordinator_there_is_no_note() -> None:
    assert auxiliary_heater_note(None) == {}
