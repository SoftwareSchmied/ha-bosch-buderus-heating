"""An injected test clock: steady time, wall-clock jumps, no real waiting.

SteadyClock keeps two times, as a real machine does: a monotonic time that
only moves forward (advance) and a wall-clock time that also jumps
(jump: forward or backward, as after a clock correction). Code under test
takes the clock as a dependency (monotonic(), time(), now(), sleep()); the
simulator and the request gate of later packages read the same instance.
sleep() never waits for real: it moves the clock and yields to the loop.

LoopBridge carries a clock step into Home Assistant: it advances the clock
and fires the time-changed event of the Home Assistant test helpers, so
timers of the integration run as if the time had passed (plan 8.1: 24-hour
and 7-day runs only with the fake clock). Before each step it waits until no
request to a simulator is in flight (busy checks, FIX-TH): the time-changed
helper runs every loop timer that is due by the fired time, the timeout
timer of a request included, and async_block_till_done does not wait for
the network. Without the wait, a request one step started would still be in
flight at the next step and time out although no simulated time passed for
it. A request the simulator holds on purpose is not in flight in this sense
and still times out.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.helpers.background import Patience

DEFAULT_START = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)


@dataclass(order=True)
class _Timer:
    due: float
    order: int
    callback: Callable[[], Any] = field(compare=False)
    cancelled: bool = field(default=False, compare=False)

    def cancel(self) -> None:
        self.cancelled = True


class SteadyClock:
    """Monotonic and wall-clock time of a test; both start fixed."""

    def __init__(
        self, start: datetime = DEFAULT_START, monotonic: float = 1000.0
    ) -> None:
        if start.tzinfo is None:
            raise ValueError("the start of the clock needs a time zone")
        self._monotonic = float(monotonic)
        self._wall = start.timestamp()
        self._timers: list[_Timer] = []
        self._order = itertools.count()
        self.jumps: list[float] = []

    # -- reading
    def monotonic(self) -> float:
        return self._monotonic

    def time(self) -> float:
        return self._wall

    def now(self) -> datetime:
        return datetime.fromtimestamp(self._wall, UTC)

    __call__ = monotonic

    # -- moving
    def advance(self, seconds: float) -> None:
        """Let time pass: both clocks move; due timers run in order."""
        if seconds < 0:
            raise ValueError("steady time never goes back; use jump()")
        target = self._monotonic + seconds
        while self._timers and self._timers[0].due <= target:
            timer = heapq.heappop(self._timers)
            if timer.cancelled:
                continue
            step = max(0.0, timer.due - self._monotonic)
            self._monotonic += step
            self._wall += step
            timer.callback()
        step = target - self._monotonic
        self._monotonic = target
        self._wall += step

    def jump(self, seconds: float) -> None:
        """Only the wall clock jumps (forward or back); steady time stays."""
        self._wall += seconds
        self.jumps.append(seconds)

    def set_wall(self, when: datetime) -> None:
        self.jump(when.timestamp() - self._wall)

    def call_later(self, delay: float, callback: Callable[[], Any]) -> _Timer:
        timer = _Timer(self._monotonic + max(0.0, delay), next(self._order), callback)
        heapq.heappush(self._timers, timer)
        return timer

    async def sleep(self, seconds: float) -> None:
        """Pass the time without waiting; other tasks get one turn."""
        self.advance(max(0.0, seconds))
        await asyncio.sleep(0)


# Home Assistant compares the fired wall time with timers on its monotonic
# loop clock; both run for real between a timer and the bridge. A timer set
# just before the bridge has only microseconds to spare, so a tiny drift
# between the two clocks could hold it back by a whole step (seen once in a
# parallel run). 10 ms is far below any step a test uses.
_SLACK = timedelta(milliseconds=10)
# How long the bridge waits for the requests in flight before a step; a
# request to a simulator on 127.0.0.1 takes milliseconds. A Patience
# (tests/helpers/background.py): CPU seconds of the loop's thread and at
# least as many real seconds, so a loaded machine does not end the wait
# early (FIX-TH Laststabilität).
QUIET_TIMEOUT = 10.0


class LoopBridge:
    """Advance a clock and Home Assistant's time together."""

    def __init__(
        self,
        hass: Any,
        clock: SteadyClock,
        *,
        busy: Iterable[Callable[[], bool]] = (),
    ) -> None:
        from homeassistant.util import dt as dt_util

        self.hass = hass
        self.clock = clock
        # Each check says whether a request to a simulator is in flight
        # (SimulatedOpenWebApi.busy).
        self.busy = list(busy)
        # Home Assistant's own clock does not move in tests: the bridge adds
        # up the steps from where it started.
        self.start = dt_util.utcnow()
        self.elapsed = 0.0
        # The clock when the bridge started: what it moved since without the
        # bridge (SteadyClock.sleep) is carried over by ``follow``.
        self.origin = clock.monotonic()

    async def advance(self, seconds: float, *, step: float | None = None) -> None:
        """Advance in steps (default: one); before each step the requests in
        flight end, after each step Home Assistant sees the time change and
        finishes its pending work."""
        from tests.ha_test_helpers import async_fire_time_changed

        remaining = seconds
        step = seconds if step is None or step <= 0 else step
        while remaining > 1e-9:
            await self.quiet()
            part = min(step, remaining)
            self.clock.advance(part)
            remaining -= part
            self.elapsed += part
            async_fire_time_changed(
                self.hass, self.start + timedelta(seconds=self.elapsed) + _SLACK
            )
            await self.hass.async_block_till_done()
        await self.quiet()

    async def follow(self) -> None:
        """Carry a move of the clock made without the bridge into Home
        Assistant's time: a wait that passes at once (SteadyClock.sleep, the
        read-back of a change: 3 s, unconfirmed 10 s more) moved the test
        clock, Home Assistant's time stayed, and the gap grew with every
        change (RV-OA-5a-N3 K-d). Fires the timers due by then."""
        from tests.ha_test_helpers import async_fire_time_changed

        moved = self.clock.monotonic() - self.origin - self.elapsed
        if moved <= 1e-9:
            return
        self.elapsed += moved
        async_fire_time_changed(
            self.hass, self.start + timedelta(seconds=self.elapsed) + _SLACK
        )
        await self.hass.async_block_till_done()

    async def quiet(self) -> None:
        """Wait until no busy check reports a request in flight and Home
        Assistant has finished what the answers started (no simulated time
        passes). A request still in flight once a Patience of QUIET_TIMEOUT
        seconds is spent fails the test instead of timing out on the next
        step."""
        if not self.busy:
            return
        patience = Patience(QUIET_TIMEOUT)
        while True:
            while any(check() for check in self.busy):
                if patience.spent():
                    raise AssertionError(
                        "a request to a simulator was still in flight:"
                        f" {patience.describe()}"
                    )
                await asyncio.sleep(0)
            await self.hass.async_block_till_done()
            if not any(check() for check in self.busy):
                return
