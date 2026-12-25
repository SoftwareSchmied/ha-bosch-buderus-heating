"""P15.4: without local access, a boiler's burner and electricity come from the cloud.

A plant with the energy monitoring and a boiler (a burner part, a hybrid
system, or the plant kind boiler or hybrid) is asked for
``emon/{total,ch,dhw}/{burner,electricity}`` from the cloud when there is
no working local access; entities only for paths that answer. A heat pump
only, an iCom gateway and a run whose local access answers are not asked.
Synthetic answers; expected, untested on a real installation.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.recordings import gating
from custom_components.bosch_buderus_heating.recordings.manager import (
    RECHECK_MISSING,
)
from custom_components.bosch_buderus_heating.recordings.measures import entity_name
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    CLOUD_PATHS,
)
from tests.test_derived_values import Plant, air
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_perf_hybrid_helpers import boiler_gateway
from tests.test_recordings_manager import Clock, Driver

PLANT = "custom_components.bosch_buderus_heating.plant_inputs.current_plant"
EMON = "/heatSources/emon/totalConsumption"
BURNER = {key: BY_KEY[key].path for key in sorted(gating.BURNER_KEYS)}


def with_emon(coordinator: Any, path: str = EMON) -> None:
    coordinator.resources[path] = Resource(
        path,
        value=None,
        has_value=False,
        values=({"outputProduced": 10.0, "compressor": 2.0, "eheater": 0.0},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )


def kind(monkeypatch: pytest.MonkeyPatch, plant_kind: str) -> None:
    monkeypatch.setattr(PLANT, lambda _coordinator: PlantResult(plant_kind))


def wh(interval: str) -> dict[str, Any]:
    answer = recording(interval, 1000.0)
    return {**answer, "unitOfMeasure": "Wh"}


def boiler_answers() -> dict[str, Any]:
    return {
        BURNER["total_burner"]: lambda interval: recording(interval, 3.0),
        BURNER["total_electricity"]: lambda interval: recording(interval, 0.05),
        BURNER["ch_electricity"]: wh,
        BURNER["dhw_burner"]: lambda interval: recording(interval, 1.0, unit="foo"),
    }


# ------------------------------------------------------------------ gating
def test_the_burner_series_and_their_keys() -> None:
    assert set(BURNER) == {
        f"{mode}_{part}"
        for mode in ("total", "ch", "dhw")
        for part in ("burner", "electricity")
    }
    # Paths of the local catalogue, not of the heat pump's cloud paths.
    assert not set(BURNER.values()) & set(CLOUD_PATHS)


async def test_a_collection_with_a_burner_part_is_a_burner_plant(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    heat_pump: Plant = air(hass, freezer)
    paths = frozenset(heat_pump.coordinator.resources)
    assert not gating.burner_plant(heat_pump.coordinator, paths)
    assert not gating.extra_cloud_keys(heat_pump.coordinator) & gating.BURNER_KEYS
    boiler_gateway(heat_pump, heat=900.0, burner=1100.0)
    assert gating.burner_plant(heat_pump.coordinator, paths)


@pytest.mark.parametrize(
    ("plant_kind", "asked"),
    [("boiler", True), ("hybrid", True), ("heat_pump", False)],
)
async def test_the_plant_kind_decides_without_a_burner_part(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    plant_kind: str,
    asked: bool,
) -> None:
    coordinator = await plant(hass, "k40_own")
    with_emon(coordinator)
    kind(monkeypatch, plant_kind)
    found = gating.extra_cloud_keys(coordinator)
    assert (found >= gating.BURNER_KEYS) is asked
    if not asked:
        assert not found & gating.BURNER_KEYS
    # Without the energy monitoring: the boiler series of older firmware.
    del coordinator.resources[EMON]
    assert not gating.extra_cloud_keys(coordinator) & gating.BURNER_KEYS
    await coordinator.async_shutdown()


async def test_an_icom_gateway_is_never_asked(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "issue_104_icom_boiler")
    with_emon(coordinator)
    kind(monkeypatch, "boiler")
    assert gating.extra_cloud_keys(coordinator) == frozenset()
    await coordinator.async_shutdown()


# ------------------------------------------------------------------- reads
async def test_a_cloud_boiler_reads_its_burner_and_electricity(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "k40_own")
    with_emon(coordinator)
    kind(monkeypatch, "boiler")
    clock = Clock(NOW)
    manager, calls = await recordings(hass, coordinator, clock, boiler_answers())
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert set(BURNER.values()) <= asked
    assert len(calls) <= APP_READ_PLAN.recordings.reads_per_run
    available = set(manager.available())
    assert {"total_burner", "total_electricity", "ch_electricity"} <= available
    assert not available & {"dhw_burner", "dhw_electricity", "ch_burner"}
    yesterday = NOW.date() - timedelta(days=1)
    # Wh converted: 1000 Wh per hour are 1 kWh.
    daily = manager.daily("ch_electricity", yesterday, yesterday)
    assert daily and daily[0].y == pytest.approx(24.0)
    series = manager.diagnostics()["series"]
    assert series["dhw_burner"]["cloud"] == "unit"  # type: ignore[index]
    assert series["dhw_burner"]["unit"] == "foo"  # type: ignore[index]
    assert series["ch_burner"]["cloud"] == "missing"  # type: ignore[index]
    specs = {spec.key: spec for spec in manager.specs()}
    electricity = specs["heatSources:emon:total:electricity:yesterday"]
    assert electricity.enabled_default
    assert entity_name("de", electricity) == (
        "Gesamt \N{EN DASH} Kessel-Hilfsstrom gestern (Anlagenaufzeichnung)"
    )
    burner = specs["heatSources:emon:total:burner:yesterday"]
    assert not burner.enabled_default
    assert not any("dhw:burner" in key for key in specs)

    # A path that answered 404 is asked again once a day only.
    release = manager.acquire()
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    assert BURNER["ch_burner"] not in {path for path, _ in calls}
    clock.now += RECHECK_MISSING
    calls.clear()
    await manager.async_run("hourly")
    assert BURNER["ch_burner"] in {path for path, _ in calls}
    release()
    await coordinator.async_shutdown()


async def test_a_heat_pump_only_asks_no_burner_path(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "k40_own")
    with_emon(coordinator)
    kind(monkeypatch, "heat_pump")
    manager, calls = await recordings(hass, coordinator, Clock(NOW), boiler_answers())
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert not asked & set(BURNER.values())
    assert asked == set(CLOUD_PATHS)
    await coordinator.async_shutdown()


async def test_with_an_answering_local_access_the_cloud_is_not_asked(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "k40_own")
    with_emon(coordinator)
    kind(monkeypatch, "boiler")
    clock = Clock(NOW)
    driver = Driver(clock)
    coordinator.local_selection.running_sources = lambda: (driver,)
    manager, calls = await recordings(hass, coordinator, clock, boiler_answers())
    await manager.async_run("start")
    assert manager.runs[-1]["source"] == "local"
    # Locally the burner paths are asked as part of the catalogue.
    assert set(BURNER.values()) <= {path for path, _ in driver.requests}
    assert not {path for path, _ in calls} & set(BURNER.values())
    await coordinator.async_shutdown()


async def test_an_icom_boiler_reads_no_burner_path(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator = await plant(hass, "issue_104_icom_boiler")
    with_emon(coordinator)
    kind(monkeypatch, "boiler")
    manager, calls = await recordings(hass, coordinator, Clock(NOW), boiler_answers())
    await manager.async_run("start")
    assert not {path for path, _ in calls} & set(BURNER.values())
    await coordinator.async_shutdown()
