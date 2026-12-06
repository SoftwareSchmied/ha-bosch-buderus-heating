"""P83: the hourly search for parts known before (P79) when it gets no answer.

A part known before that stays missing is searched once an hour (X148/P79).
A search that gets no answer (a timeout, a 503 of the cloud, or an iCom
gateway in tree mode that hangs on the path) must not turn that into a
search every five minutes. Real coordinator cycles against the synthetic
cloud of test_discovery_recovery, one cycle per minute on a fake clock.
"""

from __future__ import annotations

from itertools import pairwise

from custom_components.bosch_buderus_heating.discovery_inventory import (
    MAX_RECOVERY_POSTPONEMENTS,
    MIN_RECOVERY_GAP_SECONDS,
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import RequestTimeout
from tests.test_discovery_recovery import (
    OUTDOOR,
    Cloud,
    _coordinator,
    _inventory,
    _known_before,
    container,
    tree,
)
from tests.test_discovery_recovery import clock as clock

HOUR = 3600


async def test_an_unanswered_hourly_search_stays_hourly(hass, clock) -> None:
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    cloud.tree["/system/sensors/temperatures"] = container(
        "/system/sensors/temperatures"
    )
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    # The search of the part never gets an answer; the polls go on.
    cloud.request_errors[OUTDOOR] = RequestTimeout()
    cloud.get_errors[OUTDOOR] = RequestTimeout()
    clock.now += RECOVERY_SCHEDULE[0]
    for _ in range(MAX_RECOVERY_POSTPONEMENTS + 1):
        await coordinator.async_refresh()
        clock.now += MIN_RECOVERY_GAP_SECONDS
    assert recovery.state == "hourly"
    # A day in the hourly state, one cycle per minute.
    searches: list[float] = []
    for _ in range(24 * 60):
        before = cloud.requested(OUTDOOR)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        if cloud.requested(OUTDOOR) > before:
            searches.append(clock.now)
        clock.now += 60
    gaps = [b - a for a, b in pairwise(searches)]
    assert len(searches) <= 25, (len(searches), gaps[:30])
    assert min(gaps) >= HOUR - 60, gaps[:30]
    assert recovery.state == "hourly"
    next_attempt = recovery.diagnostics(clock.now)["next_attempt_in_seconds"]
    assert next_attempt is not None and next_attempt <= HOUR
    # The part answers again: found with the next hourly search.
    del cloud.request_errors[OUTDOOR], cloud.get_errors[OUTDOOR]
    cloud.tree["/system/sensors/temperatures"] = container(
        "/system/sensors/temperatures", OUTDOOR
    )
    for _ in range(61):
        await coordinator.async_refresh()
        clock.now += 60
    assert recovery.state == "recovered"
    assert OUTDOOR in coordinator.data
