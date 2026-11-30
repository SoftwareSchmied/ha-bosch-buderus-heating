"""Nothing of an unloaded entry stays in memory.

Home Assistant keeps running while an entry is unloaded (disabled, reloaded)
or removed. Its coordinator, its clients and what they read go with it. A
long chaos run found the coordinator of every removed entry still held by
the history of the performance factors. The local access of an iCom gateway
lets go of its client and of the queue its gateway address shares.
"""

from __future__ import annotations

import gc
import weakref
from contextlib import ExitStack
from typing import Any

import pytest

from custom_components.bosch_buderus_heating import icom_client
from custom_components.bosch_buderus_heating.performance_history import (
    existing_engine,
)
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_icom_local_plant import started
from tests.test_icom_source import fast, gateway
from tests.test_x40_golden import PLANTS, managed_entry, source_of

__all__ = ("fast", "gateway")

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

PLANT = "k40_cloud"


def _gone(*refs: weakref.ref[Any]) -> list[str]:
    """The objects still alive after a full collection."""
    gc.collect()
    return [type(obj).__name__ for ref in refs if (obj := ref()) is not None]


async def _cloud_plant(hass: Any, stack: ExitStack) -> Any:
    plant = PLANTS[PLANT]
    stack.enter_context(cloud_patches(plant.build(), Clock(), plant.gateway))
    entry = managed_entry(hass, plant.gateway)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for_sources(hass, entry, 1)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("removed", [False, True], ids=["unloaded", "removed"])
async def test_an_unloaded_cloud_entry_keeps_no_coordinator(hass, removed) -> None:
    with ExitStack() as stack:
        entry = await _cloud_plant(hass, stack)
        coordinator = source_of(entry)
        gateway_id = coordinator.gateway.gateway_id
        # The plant has performance factors: their history follows it.
        assert existing_engine(hass, entry.entry_id, gateway_id) is not None
        refs = (
            weakref.ref(coordinator),
            weakref.ref(coordinator.client),
            weakref.ref(entry.runtime_data),
        )
        del coordinator
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        if removed:
            await hass.config_entries.async_remove(entry.entry_id)
            await hass.async_block_till_done()

    assert _gone(*refs) == []
    assert existing_engine(hass, entry.entry_id, gateway_id) is None


async def test_a_reloaded_cloud_entry_keeps_only_its_new_coordinator(hass) -> None:
    with ExitStack() as stack:
        entry = await _cloud_plant(hass, stack)
        first = weakref.ref(source_of(entry))
        assert await hass.config_entries.async_reload(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        current = source_of(entry)
        gateway_id = current.gateway.gateway_id

        assert _gone(first) == []
        engine = existing_engine(hass, entry.entry_id, gateway_id)
        assert engine is not None and engine.coordinator is current
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.usefixtures("socket_enabled", "fast")
async def test_an_unloaded_icom_entry_keeps_no_client_and_no_queue(
    hass, gateway
) -> None:
    entry, view = await started(hass, gateway)
    refs = (weakref.ref(view), weakref.ref(entry.runtime_data))
    turns = [
        weakref.ref(value)
        for key, value in icom_client._TURNS.items()
        if key[0] is hass.loop and key[2] == gateway.port
    ]
    assert turns, "The access of the gateway takes its turns from a shared queue"
    del view
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert _gone(*refs, *turns) == []
    assert not [
        key
        for key in icom_client._TURNS
        if key[0] is hass.loop and key[2] == gateway.port
    ]
