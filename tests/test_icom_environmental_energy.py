"""X113: the environmental energy of a heat pump behind an iCom gateway.

Its energy monitoring records the heat produced, the compressor and the
electric heater (confirmed on a real iCom heat pump, #467). Besides their
period entities (the compressor and the heater disabled by default) there is
the environmental energy: the heat minus the electricity (compressor plus
heater, as the electricity counts them), calculated, unknown when negative
or when the heat or the compressor has no data, disabled by default.
Synthetic answers in the shape of the energy monitoring.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    entity_name,
    entity_specs,
    measures,
)
from custom_components.bosch_buderus_heating.recordings.periods import (
    STANDARD_PERIODS,
)
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from tests.test_icom_heat_pump_recordings import (
    HEAT,
    MONITORING,
    NOW,
    heat_pump_answers,
    plant,
    recording,
    recordings,
)
from tests.test_recordings_manager import Clock

KEY = "heatSources:total:energyMonitoring:environmentalEnergy:{period}:calculated"
# The days so far this month (yesterday's 24 hours): yesterday itself
# shows once the day is confirmed by a later read.
MONTH = KEY.format(period="current_month")
COMPRESSOR = MONITORING["monitoring_total_compressor"]
HEATER = MONITORING["monitoring_total_eheater"]


def gaps(interval: str) -> dict[str, Any]:
    answer = recording(interval, 1.0)
    answer["recording"] = [{"y": 1.0, "c": 0} for _ in answer["recording"]]
    return answer


def test_the_entities_of_the_environmental_energy() -> None:
    found = {item.key: item for item in measures(MONITORING)}
    environmental = found["monitoring_total_environmental"]
    assert environmental.parts == (
        "monitoring_total_heat",
        "monitoring_total_compressor",
        "monitoring_total_eheater",
    )
    assert environmental.counter is None and environmental.primary == CALCULATED
    specs = [spec for spec in entity_specs((environmental,))]
    assert {spec.period for spec in specs} == set(STANDARD_PERIODS)
    assert {spec.key for spec in specs} == {
        KEY.format(period=period.value) for period in STANDARD_PERIODS
    }
    # X113 (decision B): the primary entities are enabled by default.
    assert all(spec.enabled_default for spec in specs)
    by_period = {spec.period: spec for spec in specs}
    assert entity_name("en", by_period[Period.YESTERDAY]) == (
        "Total \N{EN DASH} Environmental energy yesterday (calculated)"
    )
    assert entity_name("de", by_period[Period.CURRENT_YEAR]) == (
        "Gesamt \N{EN DASH} Umweltenergie aktuelles Jahr (berechnet)"
    )
    # The compressor and the heater keep their own period entities, enabled
    # by default (X113, decision B).
    parts = [
        spec
        for spec in entity_specs(found.values())
        if spec.measure.key
        in ("monitoring_total_compressor", "monitoring_total_eheater")
    ]
    assert len(parts) == 2 * 5 and all(spec.enabled_default for spec in parts)
    names = {entity_name("en", spec) for spec in parts}
    assert (
        "Total \N{EN DASH} Compressor electricity yesterday (system recording)" in names
    )
    assert (
        "Total \N{EN DASH} Electric heater electricity yesterday (system recording)"
        in names
    )


def test_without_the_compressor_there_is_no_environmental_energy() -> None:
    keys = {"monitoring_total_heat", "monitoring_total_eheater"}
    assert "monitoring_total_environmental" not in {item.key for item in measures(keys)}
    assert "monitoring_total_environmental" not in {
        item.key for item in measures({"monitoring_total_compressor"})
    }


async def _shown(
    hass: HomeAssistant, answers: dict[str, Any]
) -> tuple[Any, Any, dict[str, Any] | None, float | None]:
    coordinator = await plant(hass, "issue_467_icom_heat_pump")
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), answers)
    await manager.async_run("start")
    spec = next((spec for spec in manager.specs() if spec.key == MONTH), None)
    if spec is None:
        return coordinator, manager, None, None
    manager.request(spec.key)
    await manager.async_refresh_values()
    sensor = RecordingPeriodSensor(coordinator, manager, spec)
    return (
        coordinator,
        manager,
        dict(sensor.extra_state_attributes),
        sensor.native_value,
    )


async def test_the_heat_minus_the_electricity(hass: HomeAssistant) -> None:
    coordinator, _manager, attributes, value = await _shown(hass, heat_pump_answers())
    # 24 hours of 3.0 kWh heat, 0.75 kWh compressor and 0.25 kWh heater.
    assert value == pytest.approx(72.0 - 18.0 - 6.0)
    assert attributes is not None
    assert attributes["method"] == CALCULATED
    assert attributes["source"] == "cloud_recording"
    assert attributes["derived_from"] == [HEAT, COMPRESSOR, HEATER]
    assert "parts_missing" not in attributes
    await coordinator.async_shutdown()


async def test_a_heater_without_data_counts_as_zero(hass: HomeAssistant) -> None:
    """As in the electricity: the heater without any data in the period."""
    answers = {**heat_pump_answers(), HEATER: gaps}
    coordinator, _manager, attributes, value = await _shown(hass, answers)
    assert value == pytest.approx(72.0 - 18.0)
    assert attributes is not None and attributes["parts_missing"] == ["eheater"]
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "answers",
    [
        # More electricity than heat: no value rather than a wrong one.
        {
            **heat_pump_answers(),
            HEAT: lambda interval: recording(interval, 0.5),
        },
        # The compressor has no data in the period.
        {**heat_pump_answers(), COMPRESSOR: gaps},
        # The heat has no data in the period.
        {**heat_pump_answers(), HEAT: gaps},
    ],
    ids=["negative", "compressor_gap", "heat_gap"],
)
async def test_no_value_without_both_parts(
    hass: HomeAssistant, answers: dict[str, Any]
) -> None:
    coordinator, _manager, _attributes, value = await _shown(hass, answers)
    assert value is None
    await coordinator.async_shutdown()


async def test_a_compressor_that_answers_404_gives_no_entity(
    hass: HomeAssistant,
) -> None:
    answers = heat_pump_answers()
    answers.pop(COMPRESSOR)
    coordinator, manager, attributes, _value = await _shown(hass, answers)
    assert attributes is None
    assert "monitoring_total_environmental" not in {
        spec.measure.key for spec in manager.specs()
    }
    await coordinator.async_shutdown()
