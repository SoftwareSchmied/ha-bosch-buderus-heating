"""P84: three days of real coordinator cycles with random cloud answers.

A part an earlier start read (the outdoor temperature) is missing, refused,
back and gone again in random order, while the cloud has outages, rate limits
and Home Assistant restarts. The coordinator refreshes every five minutes of a
simulated clock against the synthetic cloud of the discovery recovery tests.
Invariants: while the part is missing and the cloud answers it is searched at
least every hour; a part that is back is shown again within two hours of a
healthy cloud; the diagnostics never show a negative wait or, with a missing
part known before, one longer than an hour. Every value is synthetic.
"""

from __future__ import annotations

import random

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
)
from custom_components.bosch_buderus_heating.pointt import (
    RequestTimeout,
    ServiceUnavailable,
)
from tests.test_discovery_recovery import (
    MODULATION,
    OUTDOOR,
    Clock,
    Cloud,
    _coordinator,
    _inventory,
    _known_before,
    clock,
    tree,
)

__all__ = ["clock"]

TICK = 300
HOURS = 72


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
async def test_three_random_days_keep_the_search_rules(
    hass: HomeAssistant, clock: Clock, seed: int
) -> None:
    rng = random.Random(seed)
    # Odd seeds: frequent outages (short series again and again); even
    # seeds: rare ones, so the hourly search runs for long stretches.
    outage_rate = 0.01 if seed % 2 else 0.001
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    cloud.down[OUTDOOR] = 404
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert OUTDOOR in coordinator.discovery_recovery.missing

    outage = 0
    healthy_since = clock.now
    present_since: float | None = None
    answered_since = clock.now
    searches: list[float] = []
    last_search = clock.now
    missing_since_tick = clock.now
    for _ in range(HOURS * 3600 // TICK):
        clock.now += TICK
        roll = rng.random()
        limited = False
        if outage:
            outage -= 1
        elif roll < outage_rate:
            outage = rng.randint(1, 12)
        elif roll < 0.03:
            limited = True
            cloud.down[MODULATION] = 429
        elif roll < 0.05:
            cloud.down[OUTDOOR] = rng.choice((403, 404))
            present_since = None
        elif roll < 0.07 and OUTDOOR in cloud.down:
            del cloud.down[OUTDOOR]
            present_since = clock.now
        elif roll < 0.075:
            # Home Assistant starts again with the same inventory.
            coordinator = _coordinator(hass, cloud, inventory)
        elif roll < 0.085:
            # Requests with the part end with a server error of the whole
            # request for a while (no answer for the search).
            if OUTDOOR in cloud.request_errors:
                del cloud.request_errors[OUTDOOR]
                answered_since = clock.now
            else:
                cloud.request_errors[OUTDOOR] = ServiceUnavailable(503)
        cloud.bulk_error = RequestTimeout() if outage else None
        if outage or limited:
            healthy_since = clock.now + TICK
        # A new coordinator discovers first; that is no search.
        searching = bool(coordinator.resources) and OUTDOOR not in coordinator.resources
        hourly = coordinator.discovery_recovery.state == "hourly"
        sent = len(cloud.requests)
        await coordinator.async_refresh()
        cloud.down.pop(MODULATION, None)
        if searching and any(OUTDOOR in batch for batch in cloud.requests[sent:]):
            if hourly:
                searches.append(clock.now)
            last_search = clock.now
        recovery = coordinator.discovery_recovery
        report = recovery.diagnostics(clock.now)
        wait = report["next_attempt_in_seconds"]
        assert wait is None or wait >= 0, (seed, report)
        if report["known_missing"] and report["state"] in ("pending", "hourly"):
            assert wait is not None and wait <= HOURLY_RECOVERY_SECONDS, (seed, report)
        if OUTDOOR not in recovery.missing:
            missing_since_tick = clock.now
        elif (
            clock.now - healthy_since >= HOURLY_RECOVERY_SECONDS + TICK
            and clock.now - missing_since_tick >= HOURLY_RECOVERY_SECONDS + TICK
            and coordinator.last_update_success
            and OUTDOOR not in cloud.request_errors
        ):
            # Missing and the cloud answered for over an hour: searched.
            assert clock.now - last_search <= HOURLY_RECOVERY_SECONDS + TICK, (
                seed,
                clock.now,
                report,
            )
        if (
            present_since is not None
            and OUTDOOR not in cloud.request_errors
            and clock.now - max(present_since, healthy_since, answered_since)
            >= 2 * 3600
        ):
            snapshot = (coordinator.data or {}).get(OUTDOOR)
            assert snapshot is not None and snapshot.available, (
                seed,
                clock.now,
                report,
                OUTDOOR in coordinator.resources,
            )
    # The hourly search asks at most once an hour, also without an answer.
    busiest = max(
        (
            sum(start <= moment < start + 3600 for moment in searches)
            for start in searches
        ),
        default=0,
    )
    assert busiest <= 1, (seed, busiest, len(searches))
