"""P84: an hourly search without an answer waits an hour, not five minutes.

A part an earlier start read stays missing and is searched every hour after
the schedule (P79). When the search itself gets no answer (the whole request
ends with a server error) while the regular polls work, it must not go back
to the five-minute retries of the first series: those were bounded to 24 per
series, and the hourly searches start no new series. The cycles are real: a
coordinator refreshes every minute against the synthetic cloud of the
discovery recovery tests, with a clock the test moves. Every value is
synthetic.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
)
from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
from tests.test_discovery_recovery import OUTDOOR, Clock, clock
from tests.test_p79_hourly_known_search import _minutes, _start_without

__all__ = ["clock"]

MINUTE = 60


async def test_hourly_search_without_answer_keeps_the_hour(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    await _minutes(coordinator, cloud, clock, OUTDOOR, start, 25 * 60)
    assert recovery.state == "hourly"

    # From now on every request with the part ends with a server error of
    # the whole request; the polls without it keep working.
    cloud.request_errors[OUTDOOR] = ServiceUnavailable(503)
    asked = await _minutes(coordinator, cloud, clock, OUTDOOR, clock.now, 6 * 60)
    assert recovery.state == "hourly"
    # At most one search an hour, as documented; before: every five minutes,
    # 24 times, then an hour, then again.
    assert len(asked) <= 6, asked
    report = recovery.diagnostics(clock.now)
    assert 0 <= report["next_attempt_in_seconds"] <= HOURLY_RECOVERY_SECONDS

    # Answered again: found with the next hourly search.
    del cloud.request_errors[OUTDOOR]
    del cloud.down[OUTDOOR]
    for _ in range(HOURLY_RECOVERY_SECONDS // MINUTE):
        clock.now += MINUTE
        await coordinator.async_refresh()
        if recovery.state == "recovered":
            break
    assert recovery.state == "recovered"
    assert coordinator.data[OUTDOOR].available
