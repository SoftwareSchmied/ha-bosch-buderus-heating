"""A state machine whose test ends while it runs.

pytest's time limit ends a long chaos run in the middle of a step; the test
is then cancelled while its machine still runs in its own thread. Before,
the test waited for that thread with the loop blocked: the step it waited
for could not end, the machine went on until each step had hung for minutes,
the outcome came for a test that no longer waited for it (an error in the
log), and the task of the last step was left for the checks after the test
(an error at teardown besides the timeout).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Callable
from typing import Any, ClassVar

import pytest
from hypothesis import settings
from hypothesis.stateful import RuleBasedStateMachine, rule, run_state_machine_as_test

from tests.helpers import chaos_coordinator as chaos
from tests.helpers.chaos_coordinator import LoopBridge, MachineStopped, run_machine

pytestmark = pytest.mark.chaos

STEP = "LoopBridge.run.<locals>.step"
# Well below the limits of a step set below: before, the run ended only
# after them.
QUICKLY = 3.0


@pytest.fixture(autouse=True)
def short_limits(monkeypatch) -> None:
    """Short limits for a hanging step, so a run that does not stop at
    once fails quickly instead of at the time limit of the test."""
    monkeypatch.setattr(chaos, "STEP_SECONDS", 10.0)
    monkeypatch.setattr(chaos, "STALL_LIMIT_SECONDS", 4.0)


async def _until(check: Callable[[], bool]) -> None:
    end = os.times().elapsed + 20
    while not check():
        assert os.times().elapsed < end, "The machine did not start its step"
        await asyncio.sleep(0)


async def _cancel_while_it_runs(hass, run: Callable[[], None], started) -> float:
    """Run ``run`` as the machine of a test and cancel the test (as pytest's
    time limit does) once ``started`` is set; the seconds until the
    cancelled test ended."""
    test = asyncio.ensure_future(run_machine(hass, run))
    await _until(started.is_set)
    begin = os.times().elapsed
    test.cancel()
    with pytest.raises(asyncio.CancelledError):
        await test
    return os.times().elapsed - begin


def _steps_left() -> list[asyncio.Task[Any]]:
    return [
        task
        for task in asyncio.all_tasks()
        if getattr(task.get_coro(), "__qualname__", "") == STEP and not task.done()
    ]


def _errors(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.ERROR
    ]


async def test_a_machine_whose_test_ends_stops_at_once_with_its_step(
    hass, caplog
) -> None:
    started = threading.Event()
    outcomes: list[str] = []

    def run() -> None:
        bridge = LoopBridge(hass)

        async def hang() -> None:
            started.set()
            await asyncio.Event().wait()

        try:
            bridge.run(hang)
        finally:
            # The teardown of the machine: no further step runs.
            try:
                bridge.run(lambda: asyncio.sleep(0))
            except MachineStopped:
                outcomes.append("teardown stopped")

    seconds = await _cancel_while_it_runs(hass, run, started)
    await asyncio.sleep(0)

    assert seconds < QUICKLY
    assert outcomes == ["teardown stopped"]
    assert not _steps_left()
    # The outcome of the machine came for a test that no longer waited.
    assert not _errors(caplog)
    assert chaos._RUNS == {}


class _Hanging(RuleBasedStateMachine):
    """A machine whose one rule waits for ever on the loop."""

    hass: Any = None
    started: ClassVar[threading.Event] = threading.Event()
    calls: ClassVar[list[str]] = []

    def __init__(self) -> None:
        super().__init__()
        self.bridge = LoopBridge(self.hass)

    @rule()
    def hang(self) -> None:
        self.calls.append("rule")

        async def wait() -> None:
            self.started.set()
            await asyncio.Event().wait()

        self.bridge.run(wait)

    def teardown(self) -> None:
        self.calls.append("teardown")
        self.bridge.run(lambda: asyncio.sleep(0))


async def test_hypothesis_neither_counts_nor_shrinks_a_stopped_machine(
    hass, caplog
) -> None:
    """A stopped step is no failure of the machine: Hypothesis does not run
    it again to shrink it, it only runs the teardown."""
    _Hanging.hass = hass
    _Hanging.started = threading.Event()
    _Hanging.calls = []
    run_settings = settings(
        max_examples=5,
        stateful_step_count=3,
        database=None,
        derandomize=True,
        deadline=None,
    )
    try:
        seconds = await _cancel_while_it_runs(
            hass,
            lambda: run_state_machine_as_test(_Hanging, settings=run_settings),
            _Hanging.started,
        )
    finally:
        _Hanging.hass = None
    await asyncio.sleep(0)

    assert seconds < QUICKLY
    assert _Hanging.calls == ["rule", "teardown"]
    assert not _steps_left()
    assert not _errors(caplog)


async def test_a_machine_that_ends_by_itself_reports_as_before(hass) -> None:
    """Without a cancelled test nothing changes: the outcome of the machine
    is the outcome of the test, and no step is stopped."""

    def run() -> None:
        assert LoopBridge(hass).run(lambda: asyncio.sleep(0, "done")) == "done"
        raise AssertionError("the machine failed")

    with pytest.raises(AssertionError, match="the machine failed"):
        await run_machine(hass, run)
    assert chaos._RUNS == {}
