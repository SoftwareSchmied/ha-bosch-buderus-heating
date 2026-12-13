"""LAT01: a fault in the pass that started reads never strands their places.

A read task cancelled before it ran never enters its ``finally``; its read
stayed in the planner and held its track until the access was set up again,
so no local read started any more after the fault had ended.
"""

from __future__ import annotations

import asyncio
import time

from custom_components.bosch_buderus_heating.local_budget import ReadTrack
from tests.test_local_budget import Clock
from tests.test_local_polling import success
from tests.test_local_throughput import OTHER, SIGNAL
from tests.test_local_throughput import service as service

DATA_POINT = OTHER


def _due_now(polling, now):
    polling.inventory.signal_ids = frozenset({"SRC.OutdoorTemp"})
    for request in (DATA_POINT, SIGNAL):
        polling.inventory.add(request, now - 120)
        polling.inventory.accept(success(request, now - 100), now - 100)
        polling.inventory.records[request.target].due = now - 1


async def _fault_in_the_starting_pass(polling, reader):
    """Run the real loop; the pass that starts both reads fails once."""
    polling._main = asyncio.create_task(polling._run())
    await asyncio.sleep(0.3)
    assert polling._fault is not None
    # The reads were cancelled before they ran; their places are free at
    # once, not only when the fault ends.
    assert polling.planner.inflight == {}
    assert polling._workers == {}
    assert reader.calls == []
    # The fault ends (normally after 60 s): both tracks read again.
    polling._fault_until = time.monotonic()
    polling.wake()
    await asyncio.sleep(0.5)
    assert polling._fault is None
    assert sorted(request.target for _, request in reader.calls) == sorted(
        (DATA_POINT.target, SIGNAL.target)
    )
    assert polling.planner.inflight == {}


async def test_a_failing_listener_in_the_starting_pass_strands_no_read(service):
    polling, reader = service(time.monotonic)
    reader.hold.set()
    _due_now(polling, time.monotonic())
    failures = [1]

    def publish(snapshot):
        if failures and polling.planner.inflight:
            failures.pop()
            raise RuntimeError("listener")

    polling._publish_callback = publish
    await _fault_in_the_starting_pass(polling, reader)
    assert polling._fault is None and not failures


async def test_a_failing_pass_after_the_starts_strands_no_read(service):
    polling, reader = service(time.monotonic)
    reader.hold.set()
    _due_now(polling, time.monotonic())
    next_wake = polling.planner.next_wake
    failures = [1]

    def failing(now, track=None):
        if failures and polling.planner.inflight:
            failures.pop()
            raise RuntimeError("pass")
        return next_wake(now, track)

    polling.planner.next_wake = failing
    await _fault_in_the_starting_pass(polling, reader)
    assert not failures


async def test_the_end_of_a_fault_frees_places_without_a_running_read(service):
    """Also a read that ended without its cleanup in another way: at the end
    of a fault the planner no longer counts it."""
    clock = Clock()
    clock.now = 1000.0
    polling, reader = service(clock)
    _due_now(polling, clock())
    for track in (ReadTrack.SIGNALS, ReadTrack.DATA_POINTS):
        assert polling.planner.pick(clock(), track) is not None
    assert len(polling.planner.inflight) == 2 and polling._workers == {}
    polling._fault, polling._fault_until = "local_poll_failed", clock() - 1
    clock.advance(1.0)  # past the spacing of both tracks
    await polling._step()
    await asyncio.sleep(0)
    assert polling._fault is None
    assert sorted(request.target for _, request in reader.calls) == sorted(
        (DATA_POINT.target, SIGNAL.target)
    )
    assert set(polling.planner.inflight) == set(polling._workers)
    assert all(not task.done() for task in polling._workers.values())


async def test_a_finished_read_leaves_a_newer_read_of_its_path_alone(service):
    """The done callback of an older task frees nothing a newer read holds."""
    clock = Clock()
    clock.now = 1000.0
    polling, _ = service(clock)
    _due_now(polling, clock())
    old = polling.planner.pick(clock(), ReadTrack.DATA_POINTS)
    polling.planner.abandon(old)
    clock.advance(1.0)
    new = polling.planner.pick(clock(), ReadTrack.DATA_POINTS)
    assert new is not None and new is not old
    newer = asyncio.get_running_loop().create_future()
    polling._workers[new.request.target] = newer
    finished = asyncio.get_running_loop().create_future()
    finished.set_result(None)
    polling._read_done(old, finished)
    assert polling.planner.inflight[new.request.target] is new
    assert polling._workers[new.request.target] is newer
    newer.cancel()
    polling._workers.clear()
    polling.planner.abandon(new)
