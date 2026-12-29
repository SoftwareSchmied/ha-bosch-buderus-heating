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
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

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

    def next_due(self) -> float | None:
        """Seconds until the next timer of the clock (None: none)."""
        while self._timers and self._timers[0].cancelled:
            heapq.heappop(self._timers)
        if not self._timers:
            return None
        return max(0.0, self._timers[0].due - self._monotonic)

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
# A loop timer due within this many real seconds is left to the loop.
REAL_SOON = 0.05
# A step that keeps setting timers due at once ends with a finding.
MAX_TIMERS_PER_STEP = 100_000
# Turns of the loop the ordered bridge lets the work that is ready run
# before a step (settle); a loop that never runs out of ready work ends with
# a finding.
MAX_SETTLE_TURNS = 100_000
# The refresh timer of a DataUpdateCoordinator: due at the whole second of
# the loop's time plus its own fraction (int(loop.time()) + microsecond +
# interval).
_REFRESH_TICK = "__wrap_handle_refresh_interval"


class LoopBridge:
    """Advance a clock and Home Assistant's time together.

    ordered=False (the default): each step fires every timer due by its end
    at once, a timer set late in a step fires only with the next step, and
    a coordinator's refresh loses 0 to 1 s to the real time per interval.
    A test that measures counts, rates or times sets ordered=True (before
    ``async with`` of the harness, see OA-T1d-S21): every timer then fires
    at its own test time, in order."""

    def __init__(
        self,
        hass: Any,
        clock: SteadyClock,
        *,
        busy: Iterable[Callable[[], bool]] = (),
        ordered: bool = False,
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
        # The loop timers seen, with the test time each is due at (_hook,
        # _scan).
        self._timers: dict[int, tuple[asyncio.TimerHandle, float]] = {}
        self._hooked: Any = None
        # ordered: every timer due within a step fires at its own test time,
        # in order (_move); else a step fires them all at its end (_jump).
        self.ordered = ordered

    @property
    def ordered(self) -> bool:
        return self._ordered

    @ordered.setter
    def ordered(self, value: bool) -> None:
        # Hooked at once: the timers the set-up sets count as well.
        self._ordered = value
        if value:
            self._hook()

    async def advance(self, seconds: float, *, step: float | None = None) -> None:
        """Advance in steps (default: one); before each step the requests in
        flight end, after each step Home Assistant has finished its pending
        work. ``ordered``: within a step every timer due on the way (a loop
        timer of Home Assistant, a timer of the clock) fires at its own test
        time, in the order of its due time, and Home Assistant finishes the
        work it started before the next one, so the step size changes
        nothing (task 8 of OA-T1d-N1: in steps of a minute the 30 s limit of
        a read fired together with the end of the burst wait, and a loop
        timer set late in a run counted its delay from the real time it was
        set, so it fired at the next step)."""
        remaining = seconds
        step = seconds if step is None or step <= 0 else step
        while remaining > 1e-9:
            await self.quiet()
            part = min(step, remaining)
            if self.ordered:
                await self._move(part)
            else:
                self._jump(part)
                await self.hass.async_block_till_done()
            remaining -= part
        await self.quiet()

    def _jump(self, seconds: float) -> None:
        """A step in one: the clock moves, then Home Assistant's time with
        every loop timer due by it (async_fire_time_changed, its own
        reckoning of a timer's due time from the real time it was set)."""
        from tests.ha_test_helpers import async_fire_time_changed

        self.clock.advance(seconds)
        self.elapsed += seconds
        async_fire_time_changed(
            self.hass, self.start + timedelta(seconds=self.elapsed) + _SLACK
        )

    async def follow(self) -> None:
        """Carry a move of the clock made without the bridge into Home
        Assistant's time: a wait that passes at once (SteadyClock.sleep, the
        read-back of a change: 3 s, unconfirmed 10 s more) moved the test
        clock, Home Assistant's time stayed, and the gap grew with every
        change (RV-OA-5a-N3 K-d). Fires the loop timers due by then."""
        moved = self.clock.monotonic() - self.origin - self.elapsed
        if moved <= 1e-9:
            return
        if self.ordered:
            self._hook()
            self._scan()
        self.elapsed += moved
        if self.ordered:
            self._fire_due()
        else:
            from tests.ha_test_helpers import async_fire_time_changed

            async_fire_time_changed(
                self.hass, self.start + timedelta(seconds=self.elapsed) + _SLACK
            )
        await self.hass.async_block_till_done()

    async def _move(self, seconds: float) -> None:
        """Move the test time on by ``seconds``: to each due timer in turn,
        fire it, let Home Assistant finish and the requests it started end
        (quiet), then on to the next."""
        self._hook()
        end = self.elapsed + seconds
        for _ in range(MAX_TIMERS_PER_STEP):
            self._scan()
            due = self._next_due()
            if due is None or due > end + 1e-9:
                break
            self._to(max(due, self.elapsed))
            self._fire_due()
            await self.hass.async_block_till_done()
            await self.quiet()
        else:
            raise AssertionError(
                f"more than {MAX_TIMERS_PER_STEP} timers came due in one step"
            )
        self._to(end)
        self._scan()
        self._fire_due()
        await self.hass.async_block_till_done()

    def _to(self, elapsed: float) -> None:
        """Move the clock and Home Assistant's time to ``elapsed``."""
        # Also a move of 0 s: it runs the timers of the clock due now.
        self.clock.advance(max(0.0, elapsed - self.elapsed))
        self.elapsed = max(self.elapsed, elapsed)

    def _hook(self) -> None:
        """Note each loop timer when it is set, with its delay from the test
        time then (the test time stands still between two moves of the
        bridge). Noted later (_scan), the real time a step took under load
        shortened its delay by as much, and a timer near the edge of another
        one could fire before it (OA-T1d-N1). Once per bridge and loop (a
        later bridge on the same loop hooks on top); the loop of a test ends
        with it."""
        loop = self.hass.loop
        if self._hooked is loop:
            return
        self._hooked = loop
        original = loop.call_at

        def call_at(
            when: float, callback: Any, *args: Any, context: Any = None
        ) -> asyncio.TimerHandle:
            handle = original(when, callback, *args, context=context)
            now = loop.time()
            if when - now > REAL_SOON:
                self._timers[id(handle)] = (handle, self._due(when, now, callback))
            return handle

        loop.call_at = call_at

    def _due(self, when: float, now: float, callback: Any) -> float:
        """The test time a loop timer set now is due at. A coordinator counts
        its refresh from the whole second of the loop's time: on the real
        time that cut 0 to 1 s off each interval at random, so whether a
        refresh came before or after the spacing of the gate ended changed
        from run to run (OA-T1d-N1: a bulk query every 900 or 960 s). Here
        from the whole second of the test time, as on a running system."""
        if getattr(callback, "__name__", "").endswith(_REFRESH_TICK):
            return math.floor(self.elapsed) + when - math.floor(now)
        return self.elapsed + when - now

    def _scan(self) -> None:
        """Note each loop timer set before the bridge hooked the loop (_hook)
        with its due test time: it was set at the test time of the bridge
        with its delay (a timer of Home Assistant counts its delay from when
        it was set, and the test time stands still between two moves of the
        bridge). A timer due within a moment in real time is left to the
        loop (it would come again at once when fired here, e.g. a wait of
        0.01 s); fired or cancelled ones are dropped."""
        loop = self.hass.loop
        now = loop.time()
        live: set[int] = set()
        for handle in getattr(loop, "_scheduled", ()):
            if not isinstance(handle, asyncio.TimerHandle) or handle.cancelled():
                continue
            key = id(handle)
            live.add(key)
            if key in self._timers:
                continue
            if handle.when() - now <= REAL_SOON:
                continue
            self._timers[key] = (
                handle,
                self._due(handle.when(), now, handle._callback),
            )
        for key in list(self._timers):
            if key not in live:
                del self._timers[key]

    def _next_due(self) -> float | None:
        """The test time of the next timer due: a loop timer or a timer of
        the clock."""
        dues = [due for _, due in self._timers.values()]
        ahead = self.clock.next_due()
        if ahead is not None:
            dues.append(self.elapsed + ahead)
        return min(dues, default=None)

    def _fire_due(self) -> None:
        """Run the loop timers due by the test time, in the order of their
        due time, with Home Assistant's time trackers at that time (as
        async_fire_time_changed does: plus up to 0.5 s of their jitter)."""
        from homeassistant.helpers import event
        from homeassistant.util import dt as dt_util

        due = sorted(
            (
                (at, handle.when(), key)
                for key, (handle, at) in self._timers.items()
                if at <= self.elapsed + 1e-9
            ),
        )
        if not due:
            return
        moment = dt_util.as_utc(
            self.start
            + timedelta(seconds=self.elapsed)
            + _SLACK
            + timedelta(microseconds=event.RANDOM_MICROSECOND_MAX)
        )
        with (
            patch(
                "homeassistant.helpers.event.time_tracker_utcnow", return_value=moment
            ),
            patch(
                "homeassistant.helpers.event.time_tracker_timestamp",
                return_value=moment.timestamp(),
            ),
        ):
            for _, _, key in due:
                handle, _ = self._timers.pop(key)
                if handle.cancelled():
                    continue
                handle._run()
                handle.cancel()

    async def quiet(self) -> None:
        """Wait until no busy check reports a request in flight and Home
        Assistant has finished what the answers started (no simulated time
        passes). A request still in flight once a Patience of QUIET_TIMEOUT
        seconds is spent fails the test instead of timing out on the next
        step. ``ordered``: also until the loop has no other work ready
        (settle)."""
        if not self.busy:
            if self.ordered:
                await self.settle()
            return
        patience = Patience(QUIET_TIMEOUT)
        while True:
            while any(check() for check in self.busy):
                if patience.spent():
                    busy = ", ".join(
                        getattr(check, "__name__", repr(check))
                        for check in self.busy
                        if check()
                    )
                    raise AssertionError(
                        f"a request to a simulator was still in flight ({busy}):"
                        f" {patience.describe()}"
                    )
                await asyncio.sleep(0)
            await self.hass.async_block_till_done()
            if self.ordered:
                await self.settle()
            if not any(check() for check in self.busy):
                return

    async def settle(self) -> None:
        """Let the loop run every piece of work that is ready, until none is
        left but this wait (no simulated time passes). async_block_till_done
        waits only for the tracked tasks: a background task of Home Assistant
        (the run of a source, its new start after a new read plan) moves one
        await on per turn of the loop and ran on with the turns the next
        steps gave it. Its work then ended at a test time that depended on
        the timers of other code in between, some of them on the real time
        (the delayed write of a Store), so a load changed when the first
        cycle of a new start ran and every cycle after it (RV-OA-LL round 5
        K-1: 569 or 641 requests a day)."""
        loop = self.hass.loop
        ready = getattr(loop, "_ready", None)
        if ready is None:
            return
        for _ in range(MAX_SETTLE_TURNS):
            await asyncio.sleep(0)
            if not ready:
                return
        raise AssertionError(
            f"the loop still had work ready after {MAX_SETTLE_TURNS} turns"
        )
