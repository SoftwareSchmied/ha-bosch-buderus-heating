"""Waiting in tests for what the background work of an entry did (FIX-TH).

``hass.async_block_till_done`` waits only for the tasks Home Assistant tracks;
the connection loops and the sources of an entry run as background tasks
(``hass.async_create_background_task``), and their first attempts follow
the setup without anything tracked waiting for them. How far they got when
``async_block_till_done`` returns depends on how much else the setup awaited:
with the platforms already imported by an earlier test of the same process
(HA 2026.5.x) the access may still be loading its catalogs. A test that checks
what a source did after the start therefore waits for it with ``until``;
the check itself stays: what does not happen within the limit fails the test.

The limit (``Patience``) does not depend on the load of the machine
(FIX-TH Laststabilität): it counts the CPU time the event loop's thread got
while it waited, not only the real time. On a loaded machine (several large
test runs at once) a test process gets a share of a core; the work waited
for slows down with it, and so does the limit. A wait that never ends still
fails: the waiting loop keeps the loop's thread busy, so its CPU time grows
whenever the process runs, and after ``REAL_CAP`` real seconds the wait ends
however little the process ran.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant

if TYPE_CHECKING:
    import pytest

# The real clocks, kept in a dict: a frozen clock (freezer) replaces
# time.monotonic and every module attribute that refers to it, and it stops
# the loop time with it (asyncio.timeout and asyncio.sleep would never end).
# thread_time: the CPU time of the calling thread (the event loop's).
_REAL = {"monotonic": time.monotonic, "thread_time": time.thread_time}
# Seconds a test waits for the background work of an entry: CPU seconds of
# the loop's thread, and at least as many real seconds.
UNTIL_SECONDS = 10.0
# Real seconds after which a wait ends however loaded the machine is, with
# the name of what was waited for: the time-out of pytest (120 s, signal
# method) does not stop a loop that keeps running (its failure is swallowed
# by a task of the loop; RV-FIX-TH W2), only its backstop does, 30 s later
# and without that name (tests/helpers/hang_guard.py). TL-20 is checked on
# its own after the test (runtime_rule): a test with a catalog ID that waits
# this long still fails it.
REAL_CAP = 60.0


class Patience:
    """The limit of a wait for real work in a test: spent once the loop's
    thread had ``seconds`` of CPU time and ``seconds`` of real time passed,
    or once ``REAL_CAP`` real seconds passed (the larger of the two caps
    when ``seconds`` is larger). Create it in the thread that waits."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self._wall = _REAL["monotonic"]()
        self._cpu = _REAL["thread_time"]()

    def spent(self) -> bool:
        wall = _REAL["monotonic"]() - self._wall
        if wall >= max(REAL_CAP, self.seconds):
            return True
        cpu = _REAL["thread_time"]() - self._cpu
        return wall >= self.seconds and cpu >= self.seconds

    def describe(self) -> str:
        wall = _REAL["monotonic"]() - self._wall
        cpu = _REAL["thread_time"]() - self._cpu
        cap = max(REAL_CAP, self.seconds)
        reached = f"; cap of {cap:g} s real time reached" if wall >= cap else ""
        return (
            f"not within {self.seconds:g} s of the loop's CPU time"
            f" ({cpu:.1f} s CPU, {wall:.1f} s real time{reached})"
        )


async def until(
    hass: HomeAssistant,
    predicate: Callable[[], object],
    what: str,
    *,
    seconds: float | None = None,
) -> None:
    """Let the loop run until ``predicate()`` holds; fail with ``what``
    once a ``Patience`` of ``seconds`` (``UNTIL_SECONDS`` without) is
    spent. No simulated or frozen time passes."""
    patience = Patience(UNTIL_SECONDS if seconds is None else seconds)
    while not predicate():
        if patience.spent():
            raise AssertionError(f"{what}: {patience.describe()}")
        await hass.async_block_till_done()
        await asyncio.sleep(0)


def hold_until_waited(
    monkeypatch: pytest.MonkeyPatch, owner: object, name: str, *, hold: bool
) -> asyncio.Event:
    """Hold every call of the coroutine function ``owner.<name>`` until the
    returned event is set (``hold=False``: nothing is held, the event is set).
    ``released(event)`` sets it first in the condition of ``until``: what is
    held runs only once the test waits for it, as with a slow executor, so a
    check that does not wait fails every time, without a real sleep
    (RV-FIX-TH round 6 W1)."""
    event = asyncio.Event()
    if not hold:
        event.set()
        return event
    function = getattr(owner, name)

    async def held(*args: Any, **kwargs: Any) -> Any:
        await event.wait()
        return await function(*args, **kwargs)

    monkeypatch.setattr(owner, name, held)
    return event


def released(event: asyncio.Event) -> bool:
    """Set ``event`` and hold: the first part of a condition of ``until``
    that releases what ``hold_until_waited`` held."""
    event.set()
    return True
