"""Waiting in tests for what the background work of an entry did (FIX-TH).

``hass.async_block_till_done`` waits only for the tasks Home Assistant tracks;
the connection loops and the sources of an entry run as background tasks
(``hass.async_create_background_task``), and their first attempts follow
the setup without anything tracked waiting for them. How far they got when
``async_block_till_done`` returns depends on how much else the setup awaited:
with the platforms already imported by an earlier test of the same process
(HA 2026.5.x) the access may still be loading its catalogs. A test that checks
what a source did after the start therefore waits for it with ``until``;
the check itself stays: what does not happen within the real-time limit
fails the test.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from homeassistant.core import HomeAssistant

# The real monotonic clock, kept in a dict: a frozen clock (freezer) replaces
# time.monotonic and every module attribute that refers to it, and it stops
# the loop time with it (asyncio.timeout and asyncio.sleep would never end).
_REAL = {"monotonic": time.monotonic}
# Real seconds a test waits for the background work of an entry.
UNTIL_SECONDS = 5.0


async def until(
    hass: HomeAssistant,
    predicate: Callable[[], object],
    what: str,
    *,
    seconds: float | None = None,
) -> None:
    """Let the loop run until ``predicate()`` holds; fail with ``what``
    after ``seconds`` of real time (``UNTIL_SECONDS`` without). No
    simulated or frozen time passes."""
    limit = UNTIL_SECONDS if seconds is None else seconds
    deadline = _REAL["monotonic"]() + limit
    while not predicate():
        if _REAL["monotonic"]() > deadline:
            raise AssertionError(f"{what}: not within {limit} s of real time")
        await hass.async_block_till_done()
        await asyncio.sleep(0)
