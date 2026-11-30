"""An update whose answer arrives while its source stops is no failure.

Found by the long chaos run: a regular update of a cloud plant still waited
for its answer when the entry was unloaded or reloaded; the answer arrived
after the source had stopped, and Home Assistant logged "Error fetching ...
data: Source is unavailable" as an error, although nothing failed. The update
now ends quietly; the stop of the source shows the entities as unavailable,
and a reloaded entry reads on with its new source.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch_buderus_heating.managed_updates import SourceUpdates
from custom_components.bosch_buderus_heating.pointt.exceptions import SourceStopped
from tests.helpers.chaos_coordinator import ChaosCloud, chaos_patches
from tests.helpers.managed_runtime import wait_for_sources
from tests.test_x40_golden import FROZEN, PLANTS, k40_tree, managed_entry, source_of

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


class LateCloud(ChaosCloud):
    """Answers the next bulk read only once the source of ``waiting`` no
    longer runs (the answer arrives while the entry stops)."""

    waiting: Any = None
    asked = False

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        if (coordinator := self.waiting) is not None:
            self.waiting, self.asked = None, True
            for _ in range(10_000):
                if not coordinator.source.current():
                    break
                await asyncio.sleep(0)
        return await super().get_resources_bulk(gateway_id, paths, **kwargs)


@pytest.mark.parametrize("stop", ["unload", "reload"])
async def test_an_answer_after_the_source_stopped_logs_no_error(
    hass, freezer, caplog, stop: str
) -> None:
    freezer.move_to(FROZEN)
    gateway = PLANTS["k40_cloud"].gateway
    cloud = LateCloud(k40_tree(), forbidden=set(), missing_as_500=False)
    entry = managed_entry(hass, gateway)
    with chaos_patches(cloud, time.monotonic, gateway):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        assert coordinator.last_update_success
        caplog.clear()
        # The readings are due; the answer waits until the source stopped.
        freezer.tick(timedelta(minutes=30))
        cloud.waiting = coordinator
        refresh = asyncio.ensure_future(coordinator.async_refresh())
        for _ in range(1_000):
            if cloud.asked:
                break
            await asyncio.sleep(0)
        assert cloud.asked
        if stop == "unload":
            assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            assert await hass.config_entries.async_reload(entry.entry_id)
        await refresh
        await hass.async_block_till_done()
        assert not refresh.cancelled()
        assert not coordinator.last_update_success
        assert [
            record.getMessage()
            for record in caplog.records
            if record.levelno >= logging.ERROR
        ] == []
        if stop == "reload":
            # The new start reads on.
            await wait_for_sources(hass, entry, 1)
            renewed = source_of(entry)
            assert renewed is not coordinator
            freezer.tick(timedelta(minutes=30))
            await renewed.async_refresh()
            assert renewed.last_update_success
            assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


class _Source:
    def __init__(self) -> None:
        self.running = True

    def current(self) -> bool:
        return self.running

    def authentication_failed(self) -> None:
        raise AssertionError("no sign-in here")


class _Owner:
    last_update_success = True


async def test_an_update_of_a_stopped_source_ends_quietly() -> None:
    """Each way an update meets a stopped source (before it starts, the
    source stops it, it stopped meanwhile) marks the coordinator as not
    successful before Home Assistant sees the failure."""
    source, owner = _Source(), _Owner()
    updates = SourceUpdates(source, owner)

    async def stops() -> int:
        source.running = False
        return 1

    async def refuses() -> int:
        raise SourceStopped()

    async def answers() -> int:
        return 1

    assert await updates.run(answers) == 1
    assert owner.last_update_success
    for update, running in ((answers, False), (refuses, True), (stops, True)):
        source.running, owner.last_update_success = running, True
        with pytest.raises(UpdateFailed, match="Source is unavailable"):
            await updates.run(update)
        assert not owner.last_update_success
