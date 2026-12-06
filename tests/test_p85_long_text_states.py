"""P85 (P84 #7): a text longer than Home Assistant's state limit.

Home Assistant shows a state longer than 255 characters as unknown and logs
an error each time it is written. A text reading of that length (for example
a zone or radio fault text, or a boost state answered with a long text) now
shows as unknown before, without an error in the log; the next normal answer
shows its value again. No attribute carries the long text: no entity of the
integration keeps a raw text in its attributes.

Over real cycles of set-up entries (every cloud plant of the P84 fuzzing and
the local view of a K40), with every value-holding reading answered with a
long text. Every value is synthetic.
"""

from __future__ import annotations

from contextlib import ExitStack
from typing import Any

import pytest

from tests.helpers.chaos_external import to_wire
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_chaos_coordinator_answers import FuzzCloud
from tests.test_p84_value_shapes import (
    PLANT_NAMES,
    _all_logs,
    _local_readings,
    _states,
)
from tests.test_x40_golden import (
    PLANTS,
    close_local_view,
    managed_entry,
    open_local_view,
    source_of,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

LONG = "x" * 256
LONGER = "Störung " * 40


def _errors(records) -> list[str]:
    return [
        f"{record.name}: {record.getMessage()[:200]}"
        for record in records
        if record.exc_info is not None or record.levelno >= 40
    ]


def _too_long(states: dict[str, Any]) -> list[str]:
    return [
        f"{entity_id}: {len(state.state)}"
        for entity_id, state in states.items()
        if state is not None
        and (
            len(state.state) > 255
            or any(
                isinstance(value, str) and len(value) > 255
                for value in state.attributes.values()
            )
        )
    ]


@pytest.mark.parametrize("plant", PLANT_NAMES)
async def test_a_long_text_shows_unknown_without_an_error(hass, plant: str) -> None:
    built = PLANTS[plant].build()
    cloud = FuzzCloud(
        dict(built.tree), forbidden=built.forbidden, missing_as_500=built.missing_as_500
    )
    clock = Clock()
    gateway = PLANTS[plant].gateway
    entry = managed_entry(hass, gateway)
    found: dict[str, list[str]] = {}
    with _all_logs() as records, ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        source = source_of(entry)
        own = {state.entity_id for state in hass.states.async_all()}
        before = {k: v.state for k, v in _states(hass, own).items() if v}
        records.clear()
        for value in (LONG, LONGER):
            cloud.answers = {
                path: {**to_wire(resource), "value": value}
                for path, resource in cloud.tree.items()
                if resource.has_value
            }
            clock.now += 3600
            await source.async_refresh()
            await hass.async_block_till_done()
            odd = _too_long(_states(hass, own)) + _errors(records)
            if odd:
                found[value[:12]] = odd[:8]
            records.clear()
        cloud.answers = {}
        for _ in range(2):
            clock.now += 3600
            await source.async_refresh()
            await hass.async_block_till_done()
        after = {k: v.state for k, v in _states(hass, own).items() if v}
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert not found, "\n".join(f"{k}: {v}" for k, v in found.items())
    assert {e for e, s in after.items() if s == "unavailable"} <= {
        e for e, s in before.items() if s == "unavailable"
    }


async def test_a_long_local_text_shows_unknown_without_an_error(hass) -> None:
    from tests.test_local_capture import observations

    found: dict[str, list[str]] = {}
    with _all_logs() as records:
        coordinator, runtime, platforms = await open_local_view(hass, observations())
        own = {state.entity_id for state in hass.states.async_all()}
        records.clear()
        for value in (LONG, LONGER):
            runtime.publish(_local_readings(value))
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            odd = _too_long(_states(hass, own)) + _errors(records)
            if odd:
                found[value[:12]] = odd[:8]
            records.clear()
        await close_local_view(hass, coordinator, platforms)
    assert not found, "\n".join(f"{k}: {v}" for k, v in found.items())
