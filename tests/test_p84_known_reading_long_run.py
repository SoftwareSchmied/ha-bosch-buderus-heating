"""P84: a reading given before stays at most an hour away after refusals.

One day of real coordinator cycles, one a minute, against the synthetic cloud
of the discovery recovery tests: the outdoor reading is refused (403), not
there (404), answers a server error or answers again in random order, while
the gateway has outages and the cloud rate limits. Invariants: the pause of
the reading never exceeds an hour (P78), and once the reading answers again
on a healthy cloud it is available within an hour and its poll interval.
Every value is synthetic.
"""

from __future__ import annotations

import random

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.coordinator import KNOWN_READING_PAUSE
from custom_components.bosch_buderus_heating.pointt import RequestTimeout
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.test_discovery_recovery import (
    MODULATION,
    OUTDOOR,
    Clock,
    Cloud,
    _coordinator,
    clock,
    tree,
)

__all__ = ["clock"]

MINUTE = 60.0
HOUR = KNOWN_READING_PAUSE.total_seconds()


@pytest.mark.parametrize("seed", [11, 12, 13])
async def test_a_reading_given_before_never_waits_longer_than_an_hour(
    hass: HomeAssistant, clock: Clock, seed: int
) -> None:
    rng = random.Random(seed)
    cloud = Cloud(tree())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    assert coordinator.data[OUTDOOR].available
    interval = coordinator._group_interval(PollGroup.SLOW).total_seconds()
    outage = 0
    healthy_since = clock.now
    answers_since: float | None = clock.now
    checked = paused = 0
    for _ in range(24 * 60):
        clock.now += MINUTE
        roll = rng.random()
        limited = False
        if outage:
            outage -= 1
        elif roll < 0.003:
            outage = rng.randint(1, 20)
        elif roll < 0.01:
            limited = True
            cloud.down[MODULATION] = 429
        elif roll < 0.02:
            cloud.down[OUTDOOR] = rng.choice((403, 403, 404, 500))
            answers_since = None
        elif roll < 0.05 and OUTDOOR in cloud.down:
            del cloud.down[OUTDOOR]
            answers_since = clock.now
        cloud.bulk_error = RequestTimeout() if outage else None
        if outage or limited:
            healthy_since = clock.now + MINUTE
        await coordinator.async_refresh()
        cloud.down.pop(MODULATION, None)
        remaining = coordinator.resource_pause_remaining_seconds(OUTDOOR)
        assert remaining is None or remaining <= HOUR, (seed, clock.now, remaining)
        paused += bool(remaining)
        if (
            answers_since is not None
            and clock.now - max(answers_since, healthy_since)
            >= HOUR + interval + MINUTE
        ):
            snapshot = coordinator.data[OUTDOOR]
            assert snapshot.available, (seed, clock.now, snapshot)
            checked += 1
    # The series did refuse the reading and did give it back for a while.
    assert checked and paused, (seed, checked, paused)
