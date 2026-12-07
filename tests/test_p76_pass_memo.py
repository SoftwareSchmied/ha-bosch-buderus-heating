"""P76 (#150): a pass within a pass gives the outer pass its memo back.

New local readings published while the entities refresh start a pass of
their own within the running one (for example during the first full pass
after a start). Its end used to clear the memo of answers shared within one
pass (X105) for the rest of the outer pass, so every entity after it worked
them out again. The outer pass now gets its memo back; after the outermost
pass none is left. Synthetic plants only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import zone_climate
from custom_components.bosch_buderus_heating.update_gate import PassMemo, per_pass
from tests.test_managed_local_plant import CURRENT, everyday, plant, shown
from tests.test_p71_local_pacing import _reading


def _listeners(coordinator: Any, *callbacks: Callable[[], None]) -> None:
    for item in callbacks:
        coordinator.async_add_listener(item)


async def test_a_pass_within_a_pass_gives_the_outer_memo_back(
    hass: HomeAssistant,
) -> None:
    coordinator, runtime = await plant(hass)
    runtime.publish(everyday())
    memos: list[PassMemo | None] = []
    worked_out: list[int] = []

    def ask() -> None:
        memos.append(coordinator.pass_memo)
        per_pass(coordinator, "p76", lambda: worked_out.append(1) or len(worked_out))

    inner = [True]

    def nested() -> None:
        if inner:
            inner.clear()
            coordinator.async_update_listeners()

    _listeners(coordinator, ask, nested, ask)
    coordinator.async_update_listeners()
    outer_first, nested_first, nested_last, outer_last = memos
    assert outer_first is not None and outer_last is outer_first
    assert nested_first is nested_last and nested_first is not outer_first
    # Once per pass: the outer pass did not work it out again after the
    # inner one ended.
    assert len(worked_out) == 2
    # Nothing outlives the outermost pass; the next one works it out anew.
    assert coordinator.pass_memo is None
    coordinator.async_update_listeners()
    assert len(worked_out) == 3 and coordinator.pass_memo is None
    await coordinator.async_release_retention()


async def test_a_clock_pass_within_a_pass_gives_the_outer_memo_back(
    hass: HomeAssistant,
) -> None:
    coordinator, runtime = await plant(hass)
    runtime.publish(everyday())
    memos: list[PassMemo | None] = []
    inner = [True]

    def nested() -> None:
        memos.append(coordinator.pass_memo)
        if inner:
            inner.clear()
            coordinator._notify_clock_listeners()
            memos.append(coordinator.pass_memo)

    coordinator.async_add_clock_listener(lambda: memos.append(coordinator.pass_memo))
    coordinator.async_add_listener(nested)
    coordinator.async_update_listeners()
    outer, in_clock_pass, after = memos[:3]
    assert outer is not None and in_clock_pass is not outer and after is outer
    assert coordinator.pass_memo is None
    await coordinator.async_release_retention()


async def test_new_readings_within_a_pass_are_never_answered_from_its_memo(
    hass: HomeAssistant,
) -> None:
    """The view published during a pass replaces the data: the outer pass
    gets its memo back, but the memo no longer answers for the new data."""
    coordinator, runtime = await plant(hass)
    runtime.publish(everyday())
    answers: list[object] = []
    inner = [True]

    def ask() -> None:
        answers.append(
            per_pass(coordinator, "p76", lambda: shown(coordinator, CURRENT))
        )

    def publish() -> None:
        if inner:
            inner.clear()
            runtime.publish(everyday(current=24.0))  # a pass of its own

    _listeners(coordinator, ask, publish, ask)
    coordinator.async_update_listeners()
    assert answers == [21.5, 24.0, 24.0, 24.0]
    assert coordinator.pass_memo is None
    await coordinator.async_release_retention()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_nested_pass_of_local_readings_keeps_the_zone_answers(
    hass: HomeAssistant, freezer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real case (#150): new local readings published during a pass start
    a pass of their own within it. Each pass searches a zone's circuit once;
    before P76 every zone entity after the inner pass searched again."""
    from tests.helpers.managed_runtime import wait_for_sources
    from tests.test_p71_zone_circuit_pass import FROZEN, ZONES, _plant
    from tests.test_x40_golden import source_of

    freezer.move_to(FROZEN)
    searches: list[str] = []
    find = zone_climate._find_circuit

    def counted(coordinator: Any, root: str) -> str | None:
        searches.append(root)
        return find(coordinator, root)

    monkeypatch.setattr(zone_climate, "_find_circuit", counted)
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        runtime = coordinator.local_selection._runtime
        coordinator._local_passes.spacing = 0.0
        inner = [True]
        passes: list[int] = []
        original = coordinator.async_update_listeners

        def counted_pass() -> None:
            passes.append(1)
            original()

        def published() -> None:
            # Like the runtime: a new local reading during the pass.
            if inner:
                inner.clear()
                path = "/system/sensors/temperatures/outdoor_t1"
                runtime.observations = [
                    _reading(path, 4.5, 1) if o.request.path == path else o
                    for o in runtime.observations
                ]
                coordinator._local_updated()

        coordinator.async_update_listeners = counted_pass
        listeners = coordinator._listeners
        # Early in the pass, as the source's own listener is.
        remove = coordinator.async_add_listener(published)
        first = list(listeners)[-1]
        listeners_items = list(listeners.items())
        listeners.clear()
        listeners.update([listeners_items[-1], *listeners_items[:-1]])
        assert next(iter(listeners)) is first
        searches.clear()
        coordinator.async_update_listeners()
        await hass.async_block_till_done()
        assert len(passes) == 2  # the outer pass and the one within it
        counts = {zone: searches.count(zone) for zone in set(searches)}
        assert counts and set(counts) <= set(ZONES)
        assert max(counts.values()) <= 2, counts
        remove()
        del coordinator.async_update_listeners
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
