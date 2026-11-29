"""X81: counter integrity of the energy collections (review 10-01, 10-02, 10-04).

A heat source's own collection (the heat pump of a hybrid system, #138) and
the pool collection have no local counterpart; a single low reading of them
is held like that of a paired counter, through real polling cycles.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.coordinator import (
    COUNTER_HELD_CATEGORY,
)
from custom_components.bosch_buderus_heating.counter_selection import (
    CounterGuard,
    CounterSourceStore,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.test_coordinator import _coordinator, _snapshot

HS2 = "/heatSources/hs2/emon/totalConsumption"
POOL = "/heatSources/emon/poolConsumption"


def _collection(path: str, compressor: float, produced: float) -> Resource:
    return Resource(
        path=path,
        values=({"compressor": compressor, "outputProduced": produced},),
        metadata=ResourceMetadata(resource_type="emonValue", unit="kWh"),
    )


def _plant(hass: HomeAssistant, path: str):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    first = _collection(path, 6000.0, 18000.0)
    coordinator.resources = {path: first}
    coordinator.data = {path: _snapshot(first)}
    coordinator._paths_by_group = {PollGroup.ENERGY: (path,)}
    coordinator.counter_guard = CounterGuard(
        CounterSourceStore(hass), "owner", "target"
    )
    coordinator.async_update_listeners()  # the cloud sets the first count
    return coordinator, client


async def _cycle(coordinator, client, answer) -> None:
    """One real polling cycle of the energy group."""
    coordinator._next_update = {PollGroup.ENERGY: 0.0}
    if isinstance(answer, Exception):
        client.get_resources_bulk.side_effect = answer
    else:
        client.get_resources_bulk.side_effect = None
        client.get_resources_bulk.return_value = (
            BatchItemResult("gateway-one", answer.path, 200, resource=answer),
        )
    await coordinator.async_refresh()


def _compressor_entity(coordinator, path: str) -> BoschBuderusSensor:
    description = next(
        item
        for item in build_sensor_descriptions(coordinator.resources)
        if item.key.endswith(":compressor")
    )
    entity = BoschBuderusSensor(coordinator, description)
    assert entity.state_class == "total_increasing"
    return entity


@pytest.mark.parametrize("path", [HS2, POOL])
async def test_a_single_zero_reading_of_an_unpaired_collection_is_held(
    hass: HomeAssistant, path: str
) -> None:
    """Review 10-02: 6000, 0, 6000 never counts the meter again."""
    coordinator, client = _plant(hass, path)
    entity = _compressor_entity(coordinator, path)
    assert entity.available and entity.native_value == 6000.0
    await _cycle(coordinator, client, _collection(path, 0.0, 0.0))
    assert coordinator.last_update_success
    shown = coordinator.display_snapshot(path)
    assert not shown.available
    assert shown.last_error_category == COUNTER_HELD_CATEGORY
    assert not entity.available  # a gap, never a 0
    await _cycle(coordinator, client, _collection(path, 6000.2, 18000.5))
    assert entity.available and entity.native_value == pytest.approx(6000.2)
    await coordinator.async_shutdown()


async def test_a_failed_cycle_keeps_the_unpaired_collections_own_state(
    hass: HomeAssistant,
) -> None:
    """A failed cycle is no counter hold: the reading stays within its
    validity limit as before."""
    coordinator, client = _plant(hass, HS2)
    entity = _compressor_entity(coordinator, HS2)
    await _cycle(coordinator, client, ServiceUnavailable("down"))
    assert coordinator.display_snapshot(HS2).last_error_category != (
        COUNTER_HELD_CATEGORY
    )
    assert entity.native_value == 6000.0
    # An explicit answer for the reading (404) makes it unavailable with its
    # own reason, never a counter hold.
    coordinator._next_update = {PollGroup.ENERGY: 0.0}
    client.get_resources_bulk.side_effect = None
    client.get_resources_bulk.return_value = (BatchItemResult("gateway-one", HS2, 404),)
    await coordinator.async_refresh()
    shown = coordinator.display_snapshot(HS2)
    assert shown is not None and not shown.available
    assert shown.last_error_category != COUNTER_HELD_CATEGORY
    assert not entity.available
    await coordinator.async_shutdown()


async def test_frequent_calculated_values_never_postpone_the_save(
    hass: HomeAssistant, hass_storage, freezer
) -> None:
    """Review 10-04, 15-01: ten changes 30 s apart; the file is written a
    minute after the first one, not only when Home Assistant stops."""
    from custom_components.bosch_buderus_heating.derived_store import (
        STORAGE_KEY,
        DerivedStore,
    )

    store = DerivedStore(hass)
    await store.async_load()

    async def tick(seconds: float) -> None:
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()

    def saved() -> dict:
        return hass_storage[STORAGE_KEY]["data"]["rows"]

    store.set("gw:a", {"total": 0})
    await tick(30)
    store.set("gw:a", {"total": 1})
    assert STORAGE_KEY not in hass_storage
    await tick(31)  # 61 s after the first change, 31 s after the last one
    assert saved() == {"gw:a": {"total": 1}}
    for value in range(2, 10):
        store.set("gw:a", {"total": value})
        await tick(30)
        if value % 2:
            # a save at most a minute after the first change since the last
            assert saved()["gw:a"]["total"] == value
    # A save at once goes first and leaves no pending save behind.
    store.set("gw:b", {"total": 5}, now=True)
    await tick(1)
    assert saved()["gw:b"] == {"total": 5}
    store.set("gw:b", {"total": 6})
    await tick(59)
    assert saved()["gw:b"] == {"total": 5}
    await tick(2)
    assert saved()["gw:b"] == {"total": 6}
