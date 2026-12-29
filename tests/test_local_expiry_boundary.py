"""The ageing of a local reading at the exact boundary of a freshness
(package FIX-LP).

The view of a reading is worked out again when its freshness changes
(``ResourceInventory.timed_view``, O13). On a clock that reaches the
boundary by adding up steps, the age there can come out a fraction of a
picosecond short: the reading is still late and the time of its next change
already lies behind the clock. The ageing loop of the service then wakes
again at once; it waits at least 10 ms (``LocalPollingService._wait``), and
after them the reading has expired. In operation the loop so wakes one extra
time, it does not spin.
"""

from __future__ import annotations

import asyncio
import math
from typing import Final

from custom_components.bosch_buderus_heating.local_polling.inventory import (
    Freshness,
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    LocalPollingService,
)
from tests.test_local_polling import REQUEST, success
from tests.test_local_probe import CONTEXT

INTERVAL: Final = 60
# Read at the end of a step of the mode harness; three steps of 60 s later its
# test clock stands 0.3 ps short of observed + 180 s (FIX-LP, OA-PRIV).
OBSERVED: Final = 1917.3000300000006
BOUNDARY: Final = 2097.3000300000003
# The shortest wait of the ageing loop.
SHORTEST_WAIT: Final = 0.01


def test_a_reading_at_its_boundary_expires_after_the_shortest_wait() -> None:
    """FIX-LP-S01: at the boundary of three intervals on the drifted clock
    the reading is still late and its next change lies behind the clock (the
    loop wakes at once); after the shortest wait of the loop it has expired
    and no change is due any more."""
    inventory = ResourceInventory(CONTEXT.identity, INTERVAL)
    record = inventory.add(REQUEST, OBSERVED)
    assert inventory.accept(success(REQUEST, OBSERVED), OBSERVED)
    assert BOUNDARY - OBSERVED < 3 * INTERVAL

    view, renew = inventory.timed_view(
        record, BOUNDARY, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.LATE and view.available
    assert renew < BOUNDARY

    view, renew = inventory.timed_view(
        record, BOUNDARY + SHORTEST_WAIT, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.EXPIRED and not view.available
    assert math.isinf(renew)


async def test_a_wake_due_at_once_still_waits_the_shortest_wait() -> None:
    """FIX-LP-S02: a wake of the ageing loop due now or already past waits
    at least its shortest wait on the loop's clock (it does not return at
    once)."""
    loop = asyncio.get_running_loop()
    for delay in (0.0, -0.001):
        started = loop.time()
        await LocalPollingService._wait(None, asyncio.Event(), delay)
        assert loop.time() - started >= SHORTEST_WAIT - 0.001
