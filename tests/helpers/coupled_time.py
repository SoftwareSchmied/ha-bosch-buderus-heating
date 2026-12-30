"""Home Assistant's time on the test clock of a harness (OA-T1d-N7 part 2).

The bridge of a harness (LoopBridge) moves the test clock and fires the loop
timers due by then, but Home Assistant's wall clock does not move by itself:
a cloud reading would never outlive its validity (coordinator._expired
compares with dt_util.utcnow), and a point-in-time timer of Home Assistant
(async_track_point_in_utc_time and those built on it) counts its delay from
time.time, so a timer set after some test time fired that much later (ON-2:
an expiry due at 120 s fired at 420 s). ``coupled_time`` lets both follow the
test time of the bridge, as on a running system:

- dt_util.utcnow, and datetime.now of the coordinator (the time it stamps a
  cloud reading with);
- time.time, time_tracker_timestamp and time_tracker_utcnow of
  homeassistant.helpers.event (the point-in-time timers).

The bridge is looked up at each call, so a bridge the test puts in later
(oa_ll_runs.simulator_for) counts as well. ModeHarness enters it with its
other patches, for every harness (ChaosHarness and the long runs included).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from homeassistant.helpers import event as ha_event
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator


def bridge_time(bridge: Callable[[], Any]) -> Callable[[], datetime]:
    """Home Assistant's time: where the bridge started plus the test time it
    moved since."""

    def utcnow() -> datetime:
        current = bridge()
        return current.start + timedelta(seconds=current.elapsed)

    return utcnow


@contextmanager
def coupled_time(bridge: Callable[[], Any]) -> Iterator[Callable[[], datetime]]:
    """Home Assistant's time and its point-in-time timers on the test time of
    ``bridge()`` (module docstring); yields the time."""
    utcnow = bridge_time(bridge)

    def stamp() -> float:
        return utcnow().timestamp()

    class Coupled(datetime):
        """datetime whose now() is the test time of the bridge."""

        @classmethod
        def now(cls, tz: Any = None) -> Any:
            moment = utcnow()
            return (
                moment.astimezone(tz)
                if tz is not None
                else moment.astimezone().replace(tzinfo=None)
            )

    with ExitStack() as stack:
        stack.enter_context(patch.object(dt_util, "utcnow", utcnow))
        stack.enter_context(patch.object(coordinator, "datetime", Coupled))
        stack.enter_context(patch.object(ha_event, "time", SimpleNamespace(time=stamp)))
        stack.enter_context(patch.object(ha_event, "time_tracker_timestamp", stamp))
        stack.enter_context(patch.object(ha_event, "time_tracker_utcnow", utcnow))
        yield utcnow
