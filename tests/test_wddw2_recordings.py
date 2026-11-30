"""P15.7: a WDDW2 water heater's electricity, gas and water consumption as recordings.

A plant that shows the consumption readings of a WDDW2 is asked from the
cloud for ``/recordings/heatSources/hs1/sensor/{electricity,gas}`` and
``/recordings/dhwCircuits/dhw1/sensor/water``; entities only where the
device answers, disabled by default. Units are converted to kWh, m³ and L;
an unknown unit gives no entity. The gas is kept as energy or by volume as
its answers name it; when that kind changes, the series is built anew under
another key, never mixed. Synthetic answers; expected, untested on a real
installation.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.recordings import gating
from custom_components.bosch_buderus_heating.recordings.manager import (
    OPTION_IMPORT,
    statistic_id,
)
from custom_components.bosch_buderus_heating.recordings.measures import (
    entity_name,
    measures,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    BY_PATH,
    WDDW2_SERIES,
    Quantity,
    series_unit_factor,
)
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_recordings_manager import Clock
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

ELECTRICITY = BY_KEY["hs1_sensor_electricity"]
GAS = BY_KEY["hs1_sensor_gas"]
GAS_VOLUME = BY_KEY["hs1_sensor_gas_volume"]
WATER = BY_KEY["dhw1_sensor_water"]
SOFTENER = BY_KEY["water"]
YESTERDAY = NOW.date() - timedelta(days=1)


def wddw2(coordinator: Any, *readings: str) -> None:
    """The plant shows the water heater's consumption (synthetic)."""
    for path in readings or ("/heatSources/hs1/sensor/gas",):
        coordinator.resources[path] = Resource(
            path,
            value=1.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="kWh"),
        )


def test_the_three_series_and_their_units() -> None:
    assert {item.key for item in WDDW2_SERIES} == {
        "hs1_sensor_electricity",
        "hs1_sensor_gas",
        "hs1_sensor_gas_volume",
        "dhw1_sensor_water",
    }
    assert all(item.cloud_only for item in WDDW2_SERIES)
    # The water heater's water is no softener's water.
    assert WATER.key != SOFTENER.key and WATER.path != SOFTENER.path
    # The path names the gas series by energy; its variant shares the path.
    assert BY_PATH[GAS.path] is GAS and GAS_VOLUME.variant_of == GAS.key
    assert series_unit_factor(ELECTRICITY, "Wh") == 0.001
    assert series_unit_factor(ELECTRICITY, "MWh") == 1000.0
    assert series_unit_factor(ELECTRICITY, "kBtu") == pytest.approx(0.29307107)
    assert series_unit_factor(GAS, "kWh") == 1.0
    assert series_unit_factor(GAS_VOLUME, "m3") == 1.0
    assert series_unit_factor(GAS_VOLUME, "ft³") == pytest.approx(0.028316846592)
    assert series_unit_factor(GAS_VOLUME, "ft3") == pytest.approx(0.028316846592)
    # Gas without a unit: energy or volume is unknown.
    assert series_unit_factor(GAS, None) is None
    assert series_unit_factor(GAS_VOLUME, None) is None
    assert series_unit_factor(WATER, "m³") == 1000.0
    assert series_unit_factor(WATER, "gal") == pytest.approx(3.785411784)
    # Gallons only for the water heater, not for the softener.
    assert series_unit_factor(SOFTENER, "gal") is None
    names = {
        item.key: entity_name("en", spec)
        for item in measures((ELECTRICITY.key, GAS.key, GAS_VOLUME.key, WATER.key))
        for spec in [_yesterday(item)]
    }
    assert names == {
        "hs1_sensor_electricity": (
            "Electricity consumption yesterday (system recording)"
        ),
        "hs1_sensor_gas": "Gas consumption yesterday (system recording)",
        "hs1_sensor_gas_volume": "Gas consumption yesterday (system recording)",
        "dhw1_sensor_water": "Water consumption yesterday (system recording)",
    }
    found = {item.key: item for item in measures((GAS.key, GAS_VOLUME.key))}
    assert found[GAS.key].path_id == "heatSources:hs1:sensor:gas"
    assert found[GAS_VOLUME.key].path_id == "heatSources:hs1:sensor:gas:gas"
    assert found[GAS_VOLUME.key].quantity is Quantity.GAS
    assert found[GAS.key].anchor == "/heatSources/hs1/sensor/gas"


def _yesterday(measure: Any) -> Any:
    from custom_components.bosch_buderus_heating.recordings import Period
    from custom_components.bosch_buderus_heating.recordings.measures import (
        EntitySpec,
    )

    return EntitySpec(measure, Period.YESTERDAY, measure.primary)


@pytest.mark.parametrize(
    ("readings", "asked"),
    [
        (("/heatSources/hs1/sensor/gas",), True),
        (("/heatSources/hs1/sensor/electricity",), True),
        ((), False),
    ],
)
async def test_only_a_wddw2_is_asked(
    hass: HomeAssistant, readings: tuple[str, ...], asked: bool
) -> None:
    coordinator = await plant(hass, "k40_own")
    if readings:
        wddw2(coordinator, *readings)
    keys = {item.key for item in WDDW2_SERIES}
    assert (keys <= gating.allowed_keys(coordinator)) is asked
    if not asked:
        assert not keys & gating.allowed_keys(coordinator)
    await coordinator.async_shutdown()


async def test_a_wddw2_reads_its_three_consumptions(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")
    wddw2(coordinator)
    manager, calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {
            ELECTRICITY.path: lambda interval: {
                **recording(interval, 50.0),
                "unitOfMeasure": "Wh",
            },
            GAS.path: lambda interval: {
                **recording(interval, 0.1),
                "unitOfMeasure": "m3",
            },
            WATER.path: lambda interval: {
                **recording(interval, 2.0),
                "unitOfMeasure": "gal",
            },
        },
    )
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert {ELECTRICITY.path, GAS.path, WATER.path} <= asked
    available = set(manager.available())
    assert {ELECTRICITY.key, GAS_VOLUME.key, WATER.key} <= available
    assert GAS.key not in available
    day = manager.daily(ELECTRICITY.key, YESTERDAY, YESTERDAY)
    assert day and day[0].y == pytest.approx(24 * 0.05)
    gas = manager.daily(GAS_VOLUME.key, YESTERDAY, YESTERDAY)
    assert gas and gas[0].y == pytest.approx(24 * 0.1)
    water = manager.daily(WATER.key, YESTERDAY, YESTERDAY)
    assert water and water[0].y == pytest.approx(24 * 2.0 * 3.785411784)
    specs = {spec.key: spec for spec in manager.specs()}
    assert "heatSources:hs1:sensor:gas:gas:yesterday" in specs
    assert "heatSources:hs1:sensor:gas:yesterday" not in specs
    assert not any(
        spec.enabled_default for spec in specs.values() if "sensor" in spec.key
    )
    await coordinator.async_shutdown()


async def test_an_unknown_unit_gives_no_entity(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")
    wddw2(coordinator)

    def without(interval: str) -> dict[str, Any]:
        answer = recording(interval, 0.1)
        del answer["unitOfMeasure"]
        return answer

    manager, _calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {
            GAS.path: without,
            WATER.path: lambda interval: recording(interval, 2.0, unit="barrel"),
        },
    )
    await manager.async_run("start")
    assert not {GAS.key, GAS_VOLUME.key, WATER.key} & set(manager.available())
    series = manager.diagnostics()["series"]
    assert series[GAS.key]["cloud"] == "unit"  # type: ignore[index]
    assert series[WATER.key]["unit"] == "barrel"  # type: ignore[index]
    await coordinator.async_shutdown()


async def test_a_change_of_the_gas_unit_kind_builds_the_series_anew(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "k40_own")
    wddw2(coordinator)
    state = {"unit": "kWh"}
    clock = Clock(NOW)
    manager, calls = await recordings(
        hass,
        coordinator,
        clock,
        {GAS.path: lambda interval: recording(interval, 1.0, unit=state["unit"])},
    )
    await manager.async_run("start")
    assert GAS.key in manager.available()
    energy = {spec.key for spec in manager.specs()}
    assert "heatSources:hs1:sensor:gas:yesterday" in energy
    manager.request("heatSources:hs1:sensor:gas:yesterday")
    state["unit"] = "m³"
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    assert GAS.path in {path for path, _ in calls}
    assert GAS.key not in manager.ledgers
    assert GAS_VOLUME.key in manager.available()
    report = manager.diagnostics()["series"][GAS_VOLUME.key]  # type: ignore[index]
    assert report["unit_changed"] is True
    # Never mixed: the new series holds the volume only.
    assert all(
        cell[0] == pytest.approx(1.0)
        for cell in manager.ledgers[GAS_VOLUME.key].hours.values()
        if cell[1] > 0
    )
    await coordinator.async_shutdown()


async def test_a_heat_pump_never_asks_the_three_paths(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")
    manager, calls = await recordings(hass, coordinator, Clock(NOW), {})
    await manager.async_run("start")
    assert not {path for path, _ in calls} & {item.path for item in WDDW2_SERIES}
    await coordinator.async_shutdown()


async def test_the_gas_volume_is_imported_as_a_volume_statistic(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock: Any,
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With the import on, the gas measured by volume becomes a statistic in
    m³ that the recorder can convert, in the hourly import run."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import get_metadata

    from tests.test_recordings_recorder import _rows

    coordinator = await plant(hass, "k40_own")
    wddw2(coordinator)
    entry = coordinator.config_entry
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, OPTION_IMPORT: True}
    )
    clock = Clock(NOW)
    manager, _calls = await recordings(
        hass,
        coordinator,
        clock,
        {GAS.path: lambda interval: recording(interval, 0.1, unit="m3")},
    )
    await manager.async_run("start")
    clock.now += timedelta(days=3)
    await manager.async_run("hourly")
    gas = statistic_id(manager.digest, GAS_VOLUME)
    rows = (await _rows(hass, gas))[gas]
    assert rows and all(row["sum"] is not None for row in rows)
    metadata = await get_instance(hass).async_add_executor_job(get_metadata, hass)
    assert metadata[gas][1]["unit_of_measurement"] == "m³"
    assert metadata[gas][1]["unit_class"] == "volume"
    assert "Importing a recording failed" not in caplog.text
    await coordinator.async_shutdown()


def test_every_quantity_has_its_statistic_unit() -> None:
    """Each kind of series can be imported, and its counters compared."""
    from custom_components.bosch_buderus_heating.recordings import manager

    assert set(manager._UNIT_CLASS) == set(Quantity) == set(manager._UNITS)
    assert manager._UNIT_CLASS[Quantity.GAS] == "volume"
    assert manager._UNITS[Quantity.GAS] == {"volume": "m³"}
