"""P79: a part known before that stays missing is searched every hour.

X148 searched such a part 5, 15 and 60 minutes after the start, then every six
hours and, after the first day, once a day. Now the gap is never longer than
an hour from the first hour on, until the part is back or the inventory no
longer expects it (30 days). Parts never read before keep the schedule. All
missing parts known before go into one search; a rate limit postpones it.

The cycles are real: a coordinator refreshes every minute against the
synthetic cloud of the discovery recovery tests, with a clock the tests move.
Every value is synthetic.
"""

from __future__ import annotations

from datetime import timedelta
from itertools import pairwise

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
    MAX_AGE,
    RECOVERY_SCHEDULE,
    DiscoveryRecovery,
)
from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
from tests.test_discovery_recovery import (
    GATEWAY,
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
from tests.test_p67_x148_known_parts import _open_breaker
from tests.test_p67_x149_missing_controls import _issues, _start_without_outdoor

__all__ = ["clock"]

MINUTE = 60
HOUR_MINUTES = HOURLY_RECOVERY_SECONDS // MINUTE
SCHEDULE_MINUTES = [delay // MINUTE for delay in RECOVERY_SCHEDULE]


async def _start_without(hass: HomeAssistant, *paths: str):
    """A start that misses parts an earlier start read (404)."""
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    for path in paths:
        cloud.down[path] = 404
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert set(coordinator.discovery_recovery.missing) == set(paths)
    return inventory, cloud, coordinator


async def _minutes(
    coordinator, cloud: Cloud, clock: Clock, path: str, start: float, last: int
) -> list[int]:
    """Refresh every minute up to ``last``; the minutes that asked for
    ``path``, each with exactly one request."""
    asked = []
    for minute in range(1, last + 1):
        clock.now = start + minute * MINUTE
        before = cloud.requested(path)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        if cloud.requested(path) > before:
            assert cloud.requested(path) == before + 1
            asked.append(minute)
    return asked


async def test_a_known_part_is_searched_every_hour_over_two_days(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    asked = await _minutes(coordinator, cloud, clock, OUTDOOR, start, 48 * 60)

    # 5, 15 and 60 minutes, then every hour, also between the six-hour steps
    # of the first day and after it (before: once a day).
    assert asked == [5, 15, *range(60, 48 * 60 + 1, HOUR_MINUTES)]
    gaps = [later - earlier for earlier, later in pairwise(asked[2:])]
    assert set(gaps) == {HOUR_MINUTES}
    # Requests for the search: 26 on the first day (before 7), then 24 a day
    # (before 1).
    assert len([minute for minute in asked if minute <= 24 * 60]) == 26
    assert len([minute for minute in asked if minute > 24 * 60]) == 24
    report = recovery.diagnostics(clock.now)
    assert report["state"] == "hourly"
    assert report["known_missing"] == 1
    assert report["attempts"] == len(asked)
    assert report["next_attempt_in_seconds"] == HOURLY_RECOVERY_SECONDS
    # Still expected at the next start.
    assert OUTDOOR in coordinator.inventory.resources(GATEWAY)


async def test_diagnostics_never_show_more_than_an_hour_after_the_first(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, _cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    for minute in range(1, 30 * 60 + 1):
        clock.now = start + minute * MINUTE
        await coordinator.async_refresh()
        next_in = recovery.diagnostics(clock.now)["next_attempt_in_seconds"]
        assert next_in is not None and next_in <= HOURLY_RECOVERY_SECONDS
        assert recovery.state == ("pending" if minute < 24 * 60 else "hourly")


async def test_the_part_comes_back_with_its_hourly_search(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    cloud, coordinator, _control = await _start_without_outdoor(hass)
    recovery = coordinator.discovery_recovery
    for _ in range(26 * 60):
        clock.now += MINUTE
        freezer.tick(timedelta(seconds=MINUTE))
        await coordinator.async_refresh()
    assert recovery.state == "hourly"
    assert len(_issues(hass)) == 1
    assert OUTDOOR not in coordinator.resources

    # Back on the gateway: found with the next hourly search, not a day later.
    del cloud.down[OUTDOOR]
    waited = 0
    while recovery.state != "recovered" and waited < HOUR_MINUTES:
        clock.now += MINUTE
        freezer.tick(timedelta(seconds=MINUTE))
        waited += 1
        await coordinator.async_refresh()
    assert recovery.state == "recovered"
    assert OUTDOOR in coordinator.resources
    assert coordinator.data[OUTDOOR].available
    assert coordinator.data[OUTDOOR].resource.value == 7.5
    assert any(OUTDOOR in group for group in coordinator._paths_by_group.values())
    # The search for it ended and its count is gone; the notice too.
    assert recovery.missing == {} and recovery.since == {}
    assert recovery.diagnostics(clock.now)["next_attempt_in_seconds"] is None
    assert _issues(hass) == []
    assert coordinator.missing_controls_named == 0


async def test_a_part_never_read_keeps_the_schedule(
    hass: HomeAssistant, clock: Clock
) -> None:
    """Without an inventory a root with a temporary error is searched on the
    schedule only and ends with it, as before."""
    cloud = Cloud(tree())
    cloud.down["/system"] = 504
    cloud.get_errors["/system"] = ServiceUnavailable(504)
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert recovery.missing == {"/system": "http_504"}
    assert recovery.known == frozenset()
    asked = await _minutes(coordinator, cloud, clock, "/system", clock.now, 30 * 60)
    assert asked == SCHEDULE_MINUTES
    assert recovery.state == "given_up"
    assert recovery.diagnostics(clock.now)["next_attempt_in_seconds"] is None


def test_mixed_series_searches_only_known_parts_in_between() -> None:
    """A late read never read before keeps the seven steps of the schedule;
    the part known before is searched every hour in between and after it."""
    recovery = DiscoveryRecovery()
    recovery.plan(
        {OUTDOOR: "http_404", "/late": "timeout"},
        2,
        0.0,
        late=("/late",),
        known=(OUTDOOR,),
    )
    late, known = [], []
    for minute in range(1, 30 * 60 + 1):
        now = float(minute * MINUTE)
        if not recovery.due(now):
            continue
        roots = recovery.roots(now)
        if "/late" in roots:
            late.append(minute)
        if OUTDOOR in roots:
            known.append(minute)
        recovery.finish((), now, result="nothing_found")
    assert late == SCHEDULE_MINUTES
    assert known == [5, 15, *range(60, 30 * 60 + 1, HOUR_MINUTES)]
    assert recovery.state == "hourly"
    assert recovery.missing == {OUTDOOR: "http_404"}
    assert recovery.take_ended() == ("/late",)


async def test_several_missing_parts_share_one_search(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, cloud, coordinator = await _start_without(hass, OUTDOOR, MODULATION)
    start = clock.now
    searches = []
    for minute in range(1, 30 * 60 + 1):
        clock.now = start + minute * MINUTE
        sent = len(cloud.requests)
        await coordinator.async_refresh()
        batches = [
            batch
            for batch in cloud.requests[sent:]
            if OUTDOOR in batch or MODULATION in batch
        ]
        if batches:
            # One request for both parts, not one per part.
            assert len(batches) == 1
            assert {OUTDOOR, MODULATION} <= set(batches[0])
            searches.append(minute)
    assert searches == [5, 15, *range(60, 30 * 60 + 1, HOUR_MINUTES)]
    assert coordinator.discovery_recovery.diagnostics(clock.now)["known_missing"] == 2


async def test_a_rate_limit_postpones_the_hourly_search(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    await _minutes(coordinator, cloud, clock, OUTDOOR, start, 25 * 60 - 1)
    assert recovery.state == "hourly"
    attempts = recovery.attempts

    cloud.down[OUTDOOR] = 429
    clock.now = start + 25 * 3600
    await coordinator.async_refresh()
    # The poll of this cycle succeeded; the brake starts with the next one.
    assert coordinator.last_update_success
    assert coordinator._cloud_backoff_until > clock.now
    assert recovery.attempts == attempts and recovery.postponed == 1
    assert recovery.state == "hourly"

    # During the pause nothing is sent at all, the search neither.
    del cloud.down[OUTDOOR]
    sent = len(cloud.requests)
    clock.now += 10
    await coordinator.async_refresh()
    assert len(cloud.requests) == sent

    # After it, the postponed search runs first, without waiting an hour.
    clock.now = coordinator._cloud_backoff_until + 1
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert recovery.state == "recovered"
    assert recovery.attempts == attempts + 1
    assert coordinator.data[OUTDOOR].available


async def test_an_outage_starts_short_gaps_then_hourly_again(
    hass: HomeAssistant, clock: Clock
) -> None:
    _, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    await _minutes(coordinator, cloud, clock, OUTDOOR, clock.now, 25 * 60)
    assert recovery.state == "hourly"

    await _open_breaker(coordinator, cloud, clock)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert recovery.state == "pending" and recovery.restarts == 1
    asked = await _minutes(coordinator, cloud, clock, OUTDOOR, clock.now, 8 * 60)
    # 5, 15 and 60 minutes after the outage, then every hour, not after six.
    assert asked == [5, 15, *range(60, 8 * 60 + 1, HOUR_MINUTES)]


async def test_a_part_ageing_out_on_the_first_day_keeps_only_the_schedule(
    hass: HomeAssistant, clock: Clock
) -> None:
    """Read more than 30 days ago: no longer searched every hour; it keeps
    to the schedule and ends with it, like a part never read."""
    inventory, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    asked = await _minutes(coordinator, cloud, clock, OUTDOOR, start, 90)
    assert asked == [5, 15, 60]
    stored = inventory.gateway(GATEWAY)
    assert stored is not None
    stored.resources[OUTDOOR].seen -= MAX_AGE + timedelta(days=1)

    later = await _minutes(coordinator, cloud, clock, OUTDOOR, start + 90 * 60, 30 * 60)
    assert [90 + minute for minute in later] == SCHEDULE_MINUTES[3:]
    assert recovery.state == "given_up"
    assert OUTDOOR not in inventory.seen(GATEWAY)


async def test_an_hourly_part_ageing_out_is_no_longer_searched(
    hass: HomeAssistant, clock: Clock
) -> None:
    inventory, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    await _minutes(coordinator, cloud, clock, OUTDOOR, start, 26 * 60)
    assert recovery.state == "hourly"
    stored = inventory.gateway(GATEWAY)
    assert stored is not None
    stored.resources[OUTDOOR].seen -= MAX_AGE + timedelta(days=1)
    asked = await _minutes(
        coordinator, cloud, clock, OUTDOOR, start + 26 * 3600, 5 * 60
    )
    assert asked == []
    assert recovery.state == "given_up" and recovery.last_result == "expired"
    assert OUTDOOR not in inventory.seen(GATEWAY)


async def test_rate_limits_in_a_row_hold_the_hourly_search_for_an_hour(
    hass: HomeAssistant, clock: Clock
) -> None:
    """RV5: the hourly search meets a rate limit every time while the poll
    works. It runs again after each pause; after 24 rate limits in a row it
    waits an hour from the last one, as before 0.9.4-beta.5, instead of
    pausing the polling every few minutes without end."""
    _, cloud, coordinator = await _start_without(hass, OUTDOOR)
    recovery = coordinator.discovery_recovery
    start = clock.now
    await _minutes(coordinator, cloud, clock, OUTDOOR, start, 25 * 60 - 1)
    assert recovery.state == "hourly"

    cloud.down[OUTDOOR] = 429
    begin = start + 25 * 3600
    asked = []
    for minute in range(6 * 60):
        clock.now = begin + minute * MINUTE
        before = cloud.requested(OUTDOOR)
        await coordinator.async_refresh()
        if cloud.requested(OUTDOOR) > before:
            asked.append(minute)
    gaps = [later - earlier for earlier, later in pairwise(asked)]
    assert len(asked) > 24, asked
    # After each pause at once, 24 times in a row, then an hour later.
    assert max(gaps[:23]) <= 10, asked
    assert gaps[23] >= HOUR_MINUTES, asked
    assert recovery.state == "hourly"
    assert recovery.postponed < 24
    # Once the cloud answers again, the part comes back with the next search.
    del cloud.down[OUTDOOR]
    minute = 6 * 60
    while recovery.state != "recovered" and minute < 9 * 60:
        clock.now = begin + minute * MINUTE
        await coordinator.async_refresh()
        minute += 1
    assert recovery.state == "recovered"


def test_only_rate_limits_in_a_row_hold_the_hourly_search() -> None:
    """RV5: an answered search or one without an answer ends a series of
    rate limits; a single rate limit after it is followed by the search as
    soon as the pause is over, also after many earlier postponements."""
    recovery = DiscoveryRecovery()
    recovery.plan({OUTDOOR: "http_404"}, 2, 0.0, known=(OUTDOOR,))
    now = 0.0
    while recovery.state != "hourly":
        now += MINUTE
        if recovery.due(now):
            recovery.roots(now)
            recovery.finish((), now, result="nothing_found")

    def next_search(at: float) -> float:
        while not recovery.due(at):
            at += MINUTE
        return at

    for ending in ("answered", "unanswered"):
        now = next_search(now)
        for _ in range(23 - recovery.postponed):
            recovery.postpone(limited_at=now)
            assert recovery.due(now)
        assert recovery.postponed == 23
        if ending == "answered":
            recovery.finish((), now, result="nothing_found")
        else:
            recovery.postpone(now)
        assert recovery.postponed == 0
        now = next_search(now)
        recovery.postpone(limited_at=now)
        assert recovery.due(now), ending
    # 24 in a row: an hour after the last one.
    assert recovery.postponed == 1
    for _ in range(23):
        recovery.postpone(limited_at=now)
    assert not recovery.due(now)
    assert recovery.due(now + HOURLY_RECOVERY_SECONDS)
    assert not recovery.due(now + HOURLY_RECOVERY_SECONDS - 1)
    assert recovery.state == "hourly"
