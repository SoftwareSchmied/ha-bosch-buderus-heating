"""Work that overlaps on the real coordinator of a set-up cloud entry.

The K40 plant of the golden master (real config entry, real platforms) on
the fake cloud of the chaos runs. Each test makes two pieces of work meet at
a chosen point: a change while a polling cycle reads, two changes of the
same control at once, a reload or an unload while a change waits for its
read-back. Every change is sent at most once, every piece of work ends, a
cycle never reads with the deadline of a change, and an unloaded entry
leaves nothing behind. The state machine of test_chaos_coordinator.py makes
the same meetings at random points; these are the fixed ones.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError

from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.chaos_coordinator import (
    ChaosCloud,
    Leftovers,
    LogWatch,
    chaos_patches,
    with_time_passing,
    writes_per_path,
)
from tests.helpers.managed_runtime import wait_for_sources

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

NUMBER = "number.heating_heating_circuit_1_heating_temperature"
NUMBER_PATH = "/heatingCircuits/hc1/temperatureLevels/comfort2"
SELECT = "select.heating_heating_circuit_1_operating_mode"


def _golden() -> Any:
    from tests import test_x40_golden as golden

    return golden


@asynccontextmanager
async def _plant(hass, freezer) -> AsyncIterator[tuple[Any, ChaosCloud, LogWatch]]:
    golden = _golden()
    freezer.move_to(golden.FROZEN)
    gateway = golden.PLANTS["k40_cloud"].gateway
    cloud = ChaosCloud(golden.k40_tree(), forbidden=set(), missing_as_500=False)
    entry = golden.managed_entry(hass, gateway)
    watch = LogWatch()
    with chaos_patches(cloud, time.monotonic, gateway), watch.watching():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        try:
            yield entry, cloud, watch
        finally:
            if entry.state.recoverable:
                await hass.config_entries.async_unload(entry.entry_id)
            await hass.config_entries.async_remove(entry.entry_id)
            await hass.async_block_till_done()
    assert not watch.records, watch.lines()


async def _set(hass, entity_id: str, **data: Any) -> str | None:
    """Run one action; the error Home Assistant shows, if any."""
    domain = entity_id.split(".", 1)[0]
    service = "set_value" if domain == "number" else "select_option"
    try:
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **data}, blocking=True
        )
    except HomeAssistantError as err:
        return str(err)
    return None


def _cycle_reads_free(cloud: ChaosCloud, since: int) -> None:
    cycle = [request for request in cloud.log[since:] if request.in_cycle]
    assert cycle, "No polling cycle read"
    assert not [request for request in cycle if request.deadline or request.window]


async def test_a_change_while_a_cycle_reads_is_sent_once_and_the_cycle_reads_freely(
    hass, freezer
) -> None:
    async with _plant(hass, freezer) as (entry, cloud, _watch):
        source = _golden().source_of(entry)
        cloud.delay = 20
        since, writes = len(cloud.log), len(cloud.writes)
        freezer.tick(timedelta(seconds=60))
        await with_time_passing(
            hass,
            freezer,
            asyncio.gather(source.async_refresh(), _set(hass, NUMBER, value=22.5)),
        )
        assert writes_per_path(cloud, writes) == {("PUT", NUMBER_PATH): 1}
        _cycle_reads_free(cloud, since)
        assert cloud.tree[NUMBER_PATH].value == 22.5
        assert float(hass.states.get(NUMBER).state) == 22.5


async def test_the_cycles_a_change_plans_read_without_its_deadline(
    hass, freezer
) -> None:
    """The publication of a change plans the next polling cycle with a copy of
    the change's context; that cycle and the ones after it read with the
    read limit, not with the deadline or the send window of the change."""
    async with _plant(hass, freezer) as (_entry, cloud, _watch):
        await with_time_passing(hass, freezer, _set(hass, SELECT, option="auto"))
        since = len(cloud.log)
        for _ in range(3):
            freezer.tick(timedelta(seconds=61))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
        _cycle_reads_free(cloud, since)


@pytest.mark.parametrize("values", [(22.5, 22.5), (22.5, 20.0)])
async def test_two_changes_of_one_control_at_once_each_send_at_most_once(
    hass, freezer, values
) -> None:
    async with _plant(hass, freezer) as (_entry, cloud, _watch):
        cloud.delay = 20
        writes = len(cloud.writes)
        await with_time_passing(
            hass,
            freezer,
            asyncio.gather(*(_set(hass, NUMBER, value=value) for value in values)),
        )
        sent = writes_per_path(cloud, writes)
        assert set(sent) == {("PUT", NUMBER_PATH)}
        assert 1 <= sent[("PUT", NUMBER_PATH)] <= 2
        # What the gateway holds is what the control shows.
        assert float(hass.states.get(NUMBER).state) == cloud.tree[NUMBER_PATH].value
        assert cloud.tree[NUMBER_PATH].value in values


@pytest.mark.parametrize("unload", [False, True])
@pytest.mark.parametrize("wait", [0, 5, 40])
async def test_a_reload_or_unload_while_a_change_waits_for_its_read_back(
    hass, freezer, unload, wait
) -> None:
    async with _plant(hass, freezer) as (entry, cloud, _watch):
        # The gateway takes the change only after a few reads.
        cloud.adopt_after[NUMBER_PATH] = 3
        writes = len(cloud.writes)
        leftovers = Leftovers(hass)
        leftovers.mark()
        change = asyncio.ensure_future(_set(hass, NUMBER, value=22.5))
        for _ in range(wait):
            await asyncio.sleep(0)
        if unload:
            assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            assert await hass.config_entries.async_reload(entry.entry_id)
        await with_time_passing(hass, freezer, change)
        await hass.async_block_till_done()
        assert sum(writes_per_path(cloud, writes).values()) <= 1
        if unload:
            freezer.tick(timedelta(hours=1))
            async_fire_time_changed(hass)
            await hass.async_block_till_done()
            assert not leftovers.found()
        else:
            await wait_for_sources(hass, entry, 1)
            assert hass.states.get(NUMBER).state != "unavailable"
