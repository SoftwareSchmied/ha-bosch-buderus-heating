"""P03.1, D25: the deadline of a write belongs to the task that writes.

A write transaction gives its requests the write limit and at most the time
it has left, and refuses a request its time no longer covers. Home Assistant
plans the next polling cycle, delayed calls and new tasks with a copy of the
current context. Work planned while a write runs (the next refresh after the
write published its readings, the follow-up read a few seconds later, a task
a listener starts) therefore must not take the write's deadline along: its
reads get the normal read limit, and nothing it does is refused because an
old write ran out of time. The cycles here run from Home Assistant's own
timers, as in a running installation.
"""

from __future__ import annotations

import asyncio
import contextvars
from datetime import timedelta
from unittest.mock import patch

import pytest
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import write_window
from custom_components.bosch_buderus_heating.aircon_policies import (
    AC_CONTROL,
    OPERATION_MODE,
    OPERATION_MODE_POLICY,
)
from custom_components.bosch_buderus_heating.pointt import transport
from custom_components.bosch_buderus_heating.pointt.const import (
    READ_TOTAL_TIMEOUT,
    WRITE_TOTAL_TIMEOUT,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.writes import (
    ContractRejected,
    WriteBusy,
    WriteDeadlineExceeded,
)
from tests.aircon_helpers import aircon_cleanup, make_coordinator  # noqa: F401
from tests.ha_test_helpers import async_fire_time_changed
from tests.test_live_write import (
    DHW_TARGET,
    HC_MODE,
    FakeGateway,
    _circuit_plant,
    coordinator_for,
    number,
    policy_of,
)

# Later than the deadline of any write transaction here.
PAST_THE_DEADLINE = 400.0


def _limits() -> tuple[float, float, bool]:
    """What a request started here gets: its time limit now, its limit once
    the loop time is past every write deadline, and whether a request that
    changes something would be refused."""
    loop = asyncio.get_running_loop()
    now = transport.request_timeout("POST", "bulk").total
    real = loop.time
    with patch.object(loop, "time", lambda: real() + PAST_THE_DEADLINE):
        later = transport.request_timeout("POST", "bulk").total
    try:
        # No transaction has this much time: refused inside one.
        write_window.ensure_send_window(10_000.0)
    except WriteBusy, WriteDeadlineExceeded:
        refused = True
    else:
        refused = False
    return now, later, refused


FREE = (READ_TOTAL_TIMEOUT, READ_TOTAL_TIMEOUT, False)
IN_A_WRITE = (WRITE_TOTAL_TIMEOUT, transport.MIN_REQUEST_SECONDS, True)


def _spy_on_reads(gateway: FakeGateway) -> list[tuple[float, float, bool]]:
    seen: list[tuple[float, float, bool]] = []
    read = gateway.client.get_resources_bulk.side_effect

    async def bulk(gateway_id, paths, *args, **kwargs):
        seen.append(_limits())
        return await read(gateway_id, paths)

    gateway.client.get_resources_bulk.side_effect = bulk
    return seen


async def _next_cycle(hass, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done()


# --- the scope itself ---------------------------------------------------------


async def test_only_the_writing_task_gets_the_deadline() -> None:
    loop = asyncio.get_running_loop()
    seen: dict[str, tuple[float, float, bool]] = {}

    async def task_probe() -> None:
        seen["task"] = _limits()

    def later_probe() -> None:
        seen["timer"] = _limits()

    with write_window.send_window(60.0):
        seen["owner"] = _limits()
        # Started while the window is open and the write is still running.
        await asyncio.create_task(task_probe())
        timer_done = loop.create_future()
        loop.call_later(0, lambda: (later_probe(), timer_done.set_result(None)))
        await timer_done
        await asyncio.sleep(0)
        # Awaited by the writing task itself: still the write's time.
        seen["owner_after_await"] = _limits()
    seen["after"] = _limits()

    assert seen == {
        "owner": IN_A_WRITE,
        "owner_after_await": IN_A_WRITE,
        "task": FREE,
        "timer": FREE,
        "after": FREE,
    }


async def test_work_planned_in_a_write_and_run_after_it_is_free() -> None:
    loop = asyncio.get_running_loop()
    seen: dict[str, tuple[float, float, bool]] = {}
    done = asyncio.Event()

    async def task_probe() -> None:
        await done.wait()
        seen["task"] = _limits()

    with write_window.send_window(60.0):
        task = asyncio.create_task(task_probe())
        loop.call_later(0.01, lambda: seen.setdefault("timer", _limits()))
        copied = contextvars.copy_context()
    await asyncio.sleep(0.05)
    done.set()
    await task
    # A copy of the write's context, run later by the writing task itself.
    seen["copy"] = copied.run(_limits)

    assert seen == {"task": FREE, "timer": FREE, "copy": FREE}


async def test_a_nested_window_gives_the_outer_one_back() -> None:
    with write_window.send_window(60.0) as outer:
        with write_window.send_window(20.0) as inner:
            assert write_window.current_window() is inner
            assert transport.request_timeout("POST", "bulk").total <= 20.0
        assert write_window.current_window() is outer
        assert transport.request_timeout("POST", "bulk").total == WRITE_TOTAL_TIMEOUT
        assert transport.current_write_deadline() == outer.deadline
    assert write_window.current_window() is None
    assert transport.current_write_deadline() is None


# --- the real polling timer of Home Assistant -----------------------------------


async def test_cycles_after_a_write_read_with_the_read_limit(hass):
    polled = number(50.0)
    gateway = FakeGateway(polled)
    coordinator = coordinator_for(hass, gateway, polled)
    coordinator.update_interval = timedelta(seconds=60)
    coordinator._paths_by_group = {PollGroup.FAST: (DHW_TARGET,)}
    unsubscribe = coordinator.async_add_listener(lambda: None)
    seen = _spy_on_reads(gateway)
    try:
        await coordinator.async_write_control(DHW_TARGET, 55.0, policy_of(polled))
        # The live read of the write itself has the write's time.
        assert seen == [IN_A_WRITE]
        for _ in range(3):
            seen.clear()
            # The loop clock of the test does not move: make the group due.
            coordinator._next_update = {}
            await _next_cycle(hass, 61)
            # A regular cycle from the refresh timer the write's publication
            # planned, and each one after it.
            assert seen
            assert set(seen) == {FREE}
    finally:
        unsubscribe()
        await coordinator.async_shutdown()


async def test_the_follow_up_read_after_a_change_reads_with_the_read_limit(hass):
    gateway, coordinator = _circuit_plant(hass, tariff_id=None)
    seen = _spy_on_reads(gateway)
    try:
        await coordinator.async_write_control(
            HC_MODE, "manual", policy_of(coordinator.resources[HC_MODE])
        )
        assert gateway.puts == [(HC_MODE, "manual")]
        assert seen == [IN_A_WRITE]
        seen.clear()
        # The follow-up timer (about five seconds) starts its own cycle.
        await _next_cycle(hass, 6)
        assert seen
        assert set(seen) == {FREE}
    finally:
        await coordinator.async_shutdown()


async def test_an_air_conditioner_cycle_after_a_refused_change_is_free(hass):
    coordinator, unit, _ = await make_coordinator(hass)
    unsubscribe = coordinator.async_add_listener(lambda: None)
    seen: list[tuple[float, float, bool]] = []
    read = unit.get_resources_bulk

    async def bulk(gateway_id, paths, **kwargs):
        seen.append(_limits())
        return await read(gateway_id, paths, **kwargs)

    unit.get_resources_bulk = bulk
    try:
        # The fresh reading refuses the change and is published inside the
        # write: that publication plans the next cycle.
        unit.set(AC_CONTROL, value="off")
        with pytest.raises(ContractRejected):
            await coordinator.async_write(OPERATION_MODE, "heat", OPERATION_MODE_POLICY)
        assert seen == [IN_A_WRITE]
        for _ in range(2):
            seen.clear()
            await _next_cycle(hass, coordinator.interval + 1)
            assert seen
            assert set(seen) == {FREE}
    finally:
        unsubscribe()
