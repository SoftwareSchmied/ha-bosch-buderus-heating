"""X148: parts known before that stay missing after a start are searched
further after the schedule (P79: every hour), and with short gaps again after
an outage of the gateway (a power cut of the plant, for example).

The cycles are real: a coordinator refreshes against the synthetic cloud of
the discovery recovery tests, with a clock the tests move. Every value is
synthetic.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.coordinator import (
    CIRCUIT_FAILURE_THRESHOLD,
    CIRCUIT_OPEN_INTERVAL,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
    MAX_AGE,
    MAX_RECOVERY_POSTPONEMENTS,
    RECOVERY_SCHEDULE,
    DiscoveryRecovery,
)
from custom_components.bosch_buderus_heating.pointt import RequestTimeout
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

__all__ = ["clock"]


async def _missing_after_schedule(hass: HomeAssistant, clock: Clock):
    """A start without OUTDOOR (404), then the whole schedule without it."""
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    cloud.down[OUTDOOR] = 404
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    start = clock.now
    for delay in RECOVERY_SCHEDULE:
        clock.now = start + delay
        await coordinator.async_refresh()
        assert coordinator.last_update_success
    return inventory, cloud, coordinator


async def test_known_part_is_searched_hourly_and_comes_back(
    hass: HomeAssistant, clock: Clock, caplog
) -> None:
    with caplog.at_level(logging.INFO):
        inventory, cloud, coordinator = await _missing_after_schedule(hass, clock)
    recovery = coordinator.discovery_recovery
    report = recovery.diagnostics(clock.now)
    assert report["state"] == "hourly"
    assert report["known_missing"] == 1
    assert report["attempts"] == len(RECOVERY_SCHEDULE)
    assert report["next_attempt_in_seconds"] == HOURLY_RECOVERY_SECONDS
    assert "searching once an hour" in caplog.text
    assert "no longer expected" not in caplog.text
    # Still expected at the next start.
    assert OUTDOOR in inventory.resources(GATEWAY)

    # Not before the hour is over ...
    before = cloud.requested(OUTDOOR)
    clock.now += HOURLY_RECOVERY_SECONDS - 60
    await coordinator.async_refresh()
    assert cloud.requested(OUTDOOR) == before
    # ... then once, without data: the next one an hour later.
    clock.now += 60
    await coordinator.async_refresh()
    assert cloud.requested(OUTDOOR) == before + 1
    assert recovery.state == "hourly"
    assert recovery.diagnostics(clock.now)["next_attempt_in_seconds"] == (
        HOURLY_RECOVERY_SECONDS
    )

    # The gateway reports it again: found with the next hourly search and
    # polled from then on, without a reload.
    del cloud.down[OUTDOOR]
    clock.now += HOURLY_RECOVERY_SECONDS
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
    assert recovery.state == "recovered"
    assert OUTDOOR in coordinator.resources
    snapshot = coordinator.data[OUTDOOR]
    assert snapshot.available and snapshot.resource.value == 7.5
    assert any(OUTDOOR in group for group in coordinator._paths_by_group.values())


async def test_hourly_search_ends_when_the_inventory_no_longer_expects_it(
    hass: HomeAssistant, clock: Clock, caplog
) -> None:
    inventory, cloud, coordinator = await _missing_after_schedule(hass, clock)
    # Not seen within the age limit of the inventory any more.
    stored = inventory.gateway(GATEWAY)
    assert stored is not None
    stored.resources[OUTDOOR].seen -= MAX_AGE + timedelta(days=1)
    before = cloud.requested(OUTDOOR)
    clock.now += HOURLY_RECOVERY_SECONDS
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert cloud.requested(OUTDOOR) == before
    assert recovery.state == "given_up" and recovery.last_result == "expired"
    assert "are no longer searched" in caplog.text
    assert OUTDOOR not in inventory.seen(GATEWAY)
    assert MODULATION in inventory.resources(GATEWAY)
    clock.now += 2 * HOURLY_RECOVERY_SECONDS
    await coordinator.async_refresh()
    assert cloud.requested(OUTDOOR) == before


async def _open_breaker(coordinator, cloud: Cloud, clock: Clock) -> None:
    """The gateway does not answer until the circuit breaker opens."""
    cloud.bulk_error = RequestTimeout()
    for _ in range(CIRCUIT_FAILURE_THRESHOLD):
        clock.now += 60
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator._circuit_outage_since is not None
    cloud.bulk_error = None
    clock.now += CIRCUIT_OPEN_INTERVAL.total_seconds() + 1


async def test_outage_of_the_gateway_restarts_the_short_search(
    hass: HomeAssistant, clock: Clock, caplog
) -> None:
    _, cloud, coordinator = await _missing_after_schedule(hass, clock)
    recovery = coordinator.discovery_recovery
    assert recovery.state == "hourly"

    # A power cut: the gateway does not answer, then answers again with the
    # part back.
    await _open_breaker(coordinator, cloud, clock)
    del cloud.down[OUTDOOR]
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert recovery.state == "pending"
    assert recovery.restarts == 1 and recovery.attempts == 0
    assert (
        recovery.diagnostics(clock.now)["next_attempt_in_seconds"]
        == (RECOVERY_SCHEDULE[0])
    )
    assert "answers again after an outage" in caplog.text

    # Searched again after five minutes, not after an hour.
    clock.now += RECOVERY_SCHEDULE[0]
    await coordinator.async_refresh()
    assert recovery.state == "recovered"
    assert coordinator.data[OUTDOOR].available


async def test_outage_without_missing_known_parts_changes_nothing(
    hass: HomeAssistant, clock: Clock
) -> None:
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert recovery.state == "complete"
    await _open_breaker(coordinator, cloud, clock)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert recovery.state == "complete" and recovery.restarts == 0


def test_postponements_of_known_parts_go_on_hourly(caplog) -> None:
    """START-2 ends a series without answers; parts known before are then
    searched every hour instead of only after the next start."""
    recovery = DiscoveryRecovery()
    recovery.plan(
        {OUTDOOR: "http_404", "/late": "timeout"},
        2,
        0.0,
        late=("/late",),
        known=(OUTDOOR,),
    )
    for _ in range(MAX_RECOVERY_POSTPONEMENTS):
        recovery.postpone(100.0)
    assert recovery.state == "hourly"
    assert recovery.missing == {OUTDOOR: "http_404"}
    assert recovery.take_ended() == ("/late",)
    assert recovery.diagnostics(100.0)["next_attempt_in_seconds"] == (
        HOURLY_RECOVERY_SECONDS
    )
    # Without a part known before, the series ends as before.
    other = DiscoveryRecovery()
    other.plan({"/late": "timeout"}, 1, 0.0, late=("/late",))
    for _ in range(MAX_RECOVERY_POSTPONEMENTS):
        other.postpone(100.0)
    assert other.state == "given_up" and other.last_result == "unanswered"


def test_late_reads_keep_their_end_after_the_schedule() -> None:
    """Only parts known before go on; the late reads end with the schedule."""
    recovery = DiscoveryRecovery()
    recovery.plan({"/late": "timeout"}, 1, 0.0, late=("/late",), known=("/late",))
    assert recovery.known == frozenset()
    for attempt in range(len(RECOVERY_SCHEDULE)):
        recovery.finish((), float(attempt), result="nothing_found")
    assert recovery.state == "given_up"
    assert not recovery.restart(1000.0)
