"""P15.5: cooling, pool, solar, ventilation and temperature recordings from the cloud.

Without a working local access the cloud is asked for the further series of
the local catalogue where the plant shows the matching reading (cooling,
pool, a solar circuit, ventilation, the outdoor and supply temperature) and
for the room temperature of each heating circuit and the temperature of each
hot water circuit that the plant shows; the circuits' temperatures are read
locally as well. Energy comes before temperatures, at most
``RecordingAccess.reads_per_run`` reads per run; after the start run only
what something needs is read. Entities only for paths that answer, disabled
by default. Synthetic answers.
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
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.recordings import gating
from custom_components.bosch_buderus_heating.recordings.measures import (
    entity_name,
    measures,
    statistic_name,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    CIRCUIT_SERIES,
    CLOUD_PATHS,
    Quantity,
)
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_recordings_cloud_burner import kind, with_emon
from tests.test_recordings_manager import Clock, Driver

COOLING = "/heatSources/emon/coolingConsumption"
POOL = "/heatSources/emon/poolConsumption"
SOLAR = "/solarCircuits/sc1/collectorTemperature"
VENTILATION = "/ventilation/zone1/exhaustTemp"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
SUPPLY = "/heatSources/actualSupplyTemperature"
HC1 = "/heatingCircuits/hc1/roomtemperature"
DHW1 = "/dhwCircuits/dhw1/actualTemp"
EXTRA = {
    COOLING: {"cooling_compressor", "cooling_heat"},
    POOL: {"pool_compressor", "pool_heat", "pool_eheater"},
    SOLAR: {"solar"},
    VENTILATION: {"ventilation", "ventilation_heat_recovered"},
    OUTDOOR: {"outdoor_temperature"},
    SUPPLY: {"supply_temperature"},
    HC1: {"hc1_room_temperature"},
    DHW1: {"dhw1_actual_temperature"},
}


def show(coordinator: Any, *paths: str) -> None:
    for path in paths:
        coordinator.resources[path] = Resource(
            path,
            value=1.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue"),
        )


def mean(interval: str, value: float = 21.0) -> dict[str, Any]:
    """A temperature: the sum of 60 readings per hour."""
    answer = recording(interval, value * 60, count=60, unit="C")
    if len(interval) != 10:
        answer["recording"] = [
            {"y": value * 60 * 24, "c": 60 * 24} for _ in answer["recording"]
        ]
    return answer


# ---------------------------------------------------------------- catalogue
def test_the_circuits_series_and_their_names() -> None:
    assert len(CIRCUIT_SERIES) == 8 + 4
    room = BY_KEY["hc1_room_temperature"]
    assert room.path == "/recordings/heatingCircuits/hc1/roomtemperature"
    assert room.quantity is Quantity.TEMPERATURE and room.mean
    assert BY_KEY["dhw4_actual_temperature"].path == (
        "/recordings/dhwCircuits/dhw4/actualTemp"
    )
    found = {item.key: item for item in measures(("hc2_room_temperature",))}
    measure = found["hc2_room_temperature"]
    assert measure.counter is None and measure.circuit == "hc2"
    assert measure.anchor == "/heatingCircuits/hc2/roomtemperature"
    assert measure.methods == ("recording",)
    assert statistic_name("de", BY_KEY["hc2_room_temperature"]) == (
        "Heizkreis 2 \N{EN DASH} Raumtemperatur (Mittel) (Anlagenaufzeichnung)"
    )
    assert statistic_name("en", BY_KEY["dhw1_actual_temperature"]) == (
        "Hot water 1 \N{EN DASH} Temperature (mean) (system recording)"
    )
    dhw = measures(("dhw1_actual_temperature",))[0]
    assert dhw.anchor == "/dhwCircuits/dhw1/actualTemp"


# ------------------------------------------------------------------- gating
@pytest.mark.parametrize("reading", sorted(EXTRA))
async def test_each_further_series_needs_its_reading(
    hass: HomeAssistant, reading: str
) -> None:
    coordinator = await plant(hass, "k40_own")
    for path in EXTRA:
        coordinator.resources.pop(path, None)
    before = gating.extra_cloud_keys(coordinator)
    assert not before & set().union(*EXTRA.values())
    show(coordinator, reading)
    assert gating.extra_cloud_keys(coordinator) - before == EXTRA[reading]
    await coordinator.async_shutdown()


async def test_only_circuits_with_their_reading_are_asked(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")
    show(coordinator, HC1, "/heatingCircuits/hc3/roomtemperature", DHW1)
    assert gating.circuit_keys(coordinator) == {
        "hc1_room_temperature",
        "hc3_room_temperature",
        "dhw1_actual_temperature",
    }
    await coordinator.async_shutdown()


async def test_an_icom_gateway_asks_none_of_them(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "issue_467_icom_heat_pump")
    show(coordinator, *EXTRA)
    assert gating.extra_cloud_keys(coordinator) == frozenset()
    assert gating.circuit_keys(coordinator) == frozenset()
    await coordinator.async_shutdown()


# --------------------------------------------------------------------- reads
async def test_a_cloud_heat_pump_with_cooling_and_a_room_sensor(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "k40_own")
    for path in EXTRA:
        coordinator.resources.pop(path, None)
    show(coordinator, COOLING, HC1)
    cooling_heat = BY_KEY["cooling_heat"].path
    room = BY_KEY["hc1_room_temperature"].path
    clock = Clock(NOW)
    manager, calls = await recordings(
        hass,
        coordinator,
        clock,
        {cooling_heat: lambda interval: recording(interval, 2.0), room: mean},
    )
    await manager.async_run("start")
    asked = [path for path, _ in calls]
    assert set(asked) == {
        *CLOUD_PATHS,
        cooling_heat,
        BY_KEY["cooling_compressor"].path,
        room,
    }
    # No pool, solar or ventilation: never asked.
    assert not {path for path in asked if "/pool/" in path or "solar" in path}
    # Energy before the temperature.
    assert asked[-1] == room
    assert {"cooling_heat", "hc1_room_temperature"} <= set(manager.available())
    specs = {spec.key: spec for spec in manager.specs()}
    temperature = specs["heatingCircuits:hc1:roomtemperature:yesterday"]
    assert not temperature.enabled_default
    assert entity_name("en", temperature) == (
        "Room temperature (mean) yesterday (system recording)"
    )
    assert not specs[
        "heatSources:emon:cooling:outputProduced:yesterday"
    ].enabled_default
    yesterday = NOW.date() - timedelta(days=1)
    daily = manager.daily("hc1_room_temperature", yesterday, yesterday)
    assert daily and daily[0].y / daily[0].c == pytest.approx(21.0)

    # Afterwards only what something needs: the performance factors' paths.
    release = manager.acquire()
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    assert {path for path, _ in calls} <= set(CLOUD_PATHS)
    # An enabled entity of the room temperature: its series is read too.
    manager.request(temperature.key)
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    assert room in {path for path, _ in calls}
    release()
    await coordinator.async_shutdown()


async def test_the_budget_of_a_run_leaves_the_temperatures_for_the_next(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "k40_own")
    with_emon(coordinator)
    kind(monkeypatch, "boiler")
    circuits = [
        *(f"/heatingCircuits/hc{index}/roomtemperature" for index in range(1, 9)),
        *(f"/dhwCircuits/dhw{index}/actualTemp" for index in range(1, 5)),
    ]
    show(coordinator, *EXTRA, *circuits)
    clock = Clock(NOW)
    manager, calls = await recordings(hass, coordinator, clock, {})
    await manager.async_run("start")
    assert len(calls) == APP_READ_PLAN.recordings.reads_per_run
    assert manager.runs[-1]["cloud_budget_used"] is True
    kinds = [BY_KEY[key].quantity for key in _keys(calls)]
    first_temperature = kinds.index(Quantity.TEMPERATURE)
    assert Quantity.ENERGY not in kinds[first_temperature:]
    expected = {BY_KEY[key].path for key in gating.extra_cloud_keys(coordinator)} | set(
        CLOUD_PATHS
    )
    assert len(expected) > APP_READ_PLAN.recordings.reads_per_run
    # The next run asks the rest (each once, to find the series).
    release = manager.acquire()
    clock.now += timedelta(hours=1)
    await manager.async_run("hourly")
    assert {path for path, _ in calls} == expected
    release()
    await coordinator.async_shutdown()


def _keys(calls: list[tuple[str, str]]) -> list[str]:
    from custom_components.bosch_buderus_heating.recordings.series import BY_PATH

    return [BY_PATH[path].key for path, _ in calls]


async def test_the_circuits_temperatures_are_read_locally_too(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import test_recordings_manager

    monkeypatch.setitem(test_recordings_manager.PLANT, "hc1_room_temperature", 400.0)
    coordinator = await plant(hass, "k40_own")
    show(coordinator, HC1, "/heatingCircuits/hc2/roomtemperature")
    clock = Clock(NOW)
    driver = Driver(clock)
    coordinator.local_selection.running_sources = lambda: (driver,)
    manager, calls = await recordings(hass, coordinator, clock, {})
    await manager.async_run("start")
    requested = {path for path, _ in driver.requests}
    assert BY_KEY["hc1_room_temperature"].path in requested
    assert BY_KEY["hc2_room_temperature"].path in requested
    assert BY_KEY["hc3_room_temperature"].path not in requested
    assert "hc1_room_temperature" in manager.available()
    assert manager.local_paths[BY_KEY["hc2_room_temperature"].path][0] == "missing"
    # The cloud is not asked for them while the local access answers.
    assert not {path for path, _ in calls} & {item.path for item in CIRCUIT_SERIES}
    await coordinator.async_shutdown()
