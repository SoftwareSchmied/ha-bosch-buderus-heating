"""P85 (P84 #6): a part kept after a further discovery forgets since when
it was missing.

A requested discovery (or one after a firmware update) that does not report a
part polled so far keeps it (P41) and does not search it as missing. Its time
of first missing (X149) stayed, so when the part went missing later, the
repair notice that names missing controls after an hour could count from the
earlier discovery and come at once. Now the kept part starts anew.

Real coordinator cycles against the synthetic cloud of the discovery recovery
tests, with a clock the test moves. Every value is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from tests.test_discovery_recovery import (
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


async def test_a_kept_part_is_missing_anew_later(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = Cloud(tree())
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert OUTDOOR in coordinator.resources and not recovery.missing

    # A requested discovery does not report the part: it is kept and polled.
    cloud.down[OUTDOOR] = 404
    assert coordinator.request_rescan() == "planned"
    clock.now += 60
    freezer.tick(timedelta(seconds=60))
    await coordinator.async_refresh()
    assert coordinator.rescan_result == "success"
    assert OUTDOOR in coordinator.resources
    assert OUTDOOR not in recovery.missing
    assert OUTDOOR not in recovery.since

    # Its own 404 ends it (P41) with its next poll; two hours later a
    # further discovery misses it.
    asked = cloud.requested(OUTDOOR)
    for _ in range(180):
        clock.now += 60
        freezer.tick(timedelta(seconds=60))
        await coordinator.async_refresh()
        if OUTDOOR not in coordinator.resources:
            break
    assert OUTDOOR not in coordinator.resources, (
        cloud.requested(OUTDOOR) - asked,
        coordinator.last_update_success,
    )
    freezer.tick(timedelta(hours=2))
    clock.now += 7200
    assert coordinator.request_rescan() == "planned"
    clock.now += 60
    await coordinator.async_refresh()
    assert OUTDOOR in recovery.missing
    # Missing since now, not since the first discovery two hours ago.
    noticed = recovery.missing_since()[OUTDOOR]
    assert noticed.tzinfo is UTC
    assert datetime.now(UTC) - noticed < timedelta(minutes=5)
