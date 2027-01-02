"""The ageing of a local reading at the exact boundary of a freshness
(packages FIX-LP and FIX-LP-N1).

The view of a reading is worked out again when its freshness changes
(``ResourceInventory.timed_view``, O13). Its freshness and the time it
changes next come from the same sums (observed + limit): an age worked out
as now - observed can round a fraction of a picosecond below a limit the
clock has already reached, and the reading then stayed late while the time
of its change lay behind the clock. The ageing loop of the service woke once
more for it (it waits at least 10 ms, ``LocalPollingService._wait``); on the
test clock of the mode harness, with its exact 60-s steps, its guard counted
three such limits in a row as a loop that would spin.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any, Final

import pytest

from custom_components.bosch_buderus_heating.local_polling.inventory import (
    Freshness,
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    LocalPollingService,
)
from tests.helpers import mode_harness as harness_module
from tests.test_local_polling import REQUEST, success
from tests.test_local_probe import CONTEXT

INTERVAL: Final = 60
# Read at the end of a step of the mode harness; three steps of 60 s later its
# test clock stands exactly at observed + 180 s, but now - observed comes out
# as 179.99999999999977 (FIX-LP, OA-PRIV).
OBSERVED: Final = 1917.3000300000006
BOUNDARY: Final = 2097.3000300000003
# The same at the limit from which a reading is late (70 s for 60 s):
# now - observed comes out as 69.99999999999989.
LATE_OBSERVED: Final = 1000.30003
LATE_BOUNDARY: Final = 1070.3000299999999
# The shortest wait of the ageing loop.
SHORTEST_WAIT: Final = 0.01
# A day of the mode harness in OL, in its steps of 60 s.
DAY: Final = 86400.0
STEP: Final = 60.0


def _inventory(observed: float) -> tuple[ResourceInventory, Any]:
    inventory = ResourceInventory(CONTEXT.identity, INTERVAL)
    record = inventory.add(REQUEST, observed)
    assert inventory.accept(success(REQUEST, observed), observed)
    return inventory, record


def test_a_reading_at_its_boundary_has_expired_without_another_wake() -> None:
    """FIX-LP-S01: on a clock that has reached observed + three intervals,
    while now - observed rounds below them, the reading has expired and no
    change is due any more (no wake behind the clock); a moment before, it
    is late and changes exactly at the limit."""
    inventory, record = _inventory(OBSERVED)
    assert BOUNDARY - OBSERVED < 3 * INTERVAL
    assert BOUNDARY >= OBSERVED + 3 * INTERVAL

    view, renew = inventory.timed_view(
        record, BOUNDARY, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.EXPIRED and not view.available
    assert math.isinf(renew)

    before = BOUNDARY - SHORTEST_WAIT
    view, renew = inventory.timed_view(
        record, before, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.LATE and view.available
    assert before < renew < BOUNDARY


def test_a_reading_at_its_late_limit_is_late_without_another_wake() -> None:
    """FIX-LP-S03: on a clock that has reached observed + the late limit,
    while now - observed rounds below it, the reading is late and its next
    change (expiry) lies ahead of the clock, not behind it; a moment before,
    it is fresh and changes a little before the late limit."""
    inventory, record = _inventory(LATE_OBSERVED)
    assert LATE_BOUNDARY - LATE_OBSERVED < 70
    assert LATE_BOUNDARY >= LATE_OBSERVED + 70

    view, renew = inventory.timed_view(
        record, LATE_BOUNDARY, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.LATE and view.available
    assert renew > LATE_BOUNDARY
    assert renew == LATE_OBSERVED + 3 * INTERVAL - 0.001

    before = LATE_BOUNDARY - SHORTEST_WAIT
    view, renew = inventory.timed_view(
        record, before, source_ready=True, interval=INTERVAL
    )
    assert view.freshness is Freshness.FRESH and view.available
    assert renew == LATE_OBSERVED + 70 - 0.001


async def test_a_wake_due_at_once_still_waits_the_shortest_wait() -> None:
    """FIX-LP-S02: a wake of the ageing loop due now or already past waits
    at least its shortest wait on the loop's clock (it does not return at
    once)."""
    loop = asyncio.get_running_loop()
    for delay in (0.0, -0.001):
        started = loop.time()
        await LocalPollingService._wait(None, asyncio.Event(), delay)
        assert loop.time() - started >= SHORTEST_WAIT - 0.001


@pytest.mark.multiday
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("socket_enabled")
async def test_a_day_in_ol_never_wakes_the_ageing_loop_at_once(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
) -> None:
    """OA-T1d-S28: a day of the mode harness in OL (app account off, local
    access and Open Web API on), in steps of 60 s: the guard of the harness
    never finds the ageing loop of the local readings waking at once step
    after step (before FIX-LP-N1 it did after about 9 hours, when values
    reached their limits exactly on the steps), and the local readings went
    on all day."""
    harness = harness_module.mode_harness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        read_before = len(harness.local.reads)
        await harness.advance(DAY, step=STEP)
        assert not harness.spinning
        assert len(harness.local.reads) > read_before
