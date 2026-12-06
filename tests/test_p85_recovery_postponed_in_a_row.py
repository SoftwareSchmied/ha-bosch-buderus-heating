"""P85 (P83 B8): only searches without an answer in a row end the schedule.

A search for missing parts that gets no answer (a timeout or a server error
of the whole request) moves without using an attempt; after 24 such searches
the schedule ends (START-2): parts never read before are no longer expected,
parts known before go to the hourly search. The count was never reset by an
answered search, so failures spread over many hours of the first day ended
the schedule early. Now an answered search starts the count anew.

The cycles are real: a coordinator refreshes every minute against the
synthetic cloud of the discovery recovery tests, with a clock the test moves.
Every value is synthetic.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.discovery_inventory import (
    MAX_RECOVERY_POSTPONEMENTS,
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
from tests.test_discovery_recovery import (
    GATEWAY,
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

MINUTE = 60
DAY_MINUTES = RECOVERY_SCHEDULE[-1] // MINUTE


class FlakyCloud(Cloud):
    """Of every ``every`` searches for ``path``, all but the last get no
    answer at all (a server error of the whole request)."""

    def __init__(self, resources, path: str, every: int) -> None:
        super().__init__(resources)
        self.path, self.every = path, every
        self.flaky = False
        self.searches = 0
        self.unanswered = 0

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        if self.flaky and self.path in paths:
            self.searches += 1
            if self.searches % self.every:
                self.requests.append(tuple(paths))
                self.unanswered += 1
                raise ServiceUnavailable(503)
        return await super().get_resources_bulk(gateway_id, paths, **kwargs)


async def test_a_part_never_read_keeps_its_schedule_despite_scattered_failures(
    hass: HomeAssistant, clock: Clock
) -> None:
    """Four of five searches fail: 28 failures over the day, never more than
    four in a row. Before, the 24th ended the schedule (``unanswered``)
    before its last step."""
    cloud = FlakyCloud(tree(), "/system", 5)
    cloud.down["/system"] = 504
    cloud.get_errors["/system"] = ServiceUnavailable(504)
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert recovery.missing == {"/system": "http_504"}
    cloud.flaky = True
    start = clock.now
    most_in_a_row = 0
    for minute in range(1, DAY_MINUTES + 60):
        clock.now = start + minute * MINUTE
        await coordinator.async_refresh()
        assert coordinator.last_update_success  # the regular polls go on
        most_in_a_row = max(most_in_a_row, recovery.postponed)
        if recovery.state != "pending":
            break
    assert cloud.unanswered > MAX_RECOVERY_POSTPONEMENTS
    assert most_in_a_row == 4
    # Every step of the schedule got its answered search, then it ended as
    # before (the part is not expected at the next start).
    assert recovery.attempts == len(RECOVERY_SCHEDULE)
    assert recovery.state == "given_up"
    assert recovery.last_result == "nothing_found"


async def test_a_known_part_keeps_the_first_day_despite_scattered_failures(
    hass: HomeAssistant, clock: Clock
) -> None:
    """Two of three searches fail: before, the 24th failure (after about 12
    hours) ended the first day's schedule early."""
    inventory = _inventory(hass)
    await _known_before(hass, inventory)
    cloud = FlakyCloud(tree(), OUTDOOR, 3)
    cloud.down[OUTDOOR] = 404
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert set(recovery.missing) == {OUTDOOR}
    cloud.flaky = True
    start = clock.now
    for minute in range(1, DAY_MINUTES - 10):
        clock.now = start + minute * MINUTE
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert recovery.postponed <= 2, minute
        assert recovery.state == "pending", minute
    assert cloud.unanswered > MAX_RECOVERY_POSTPONEMENTS
    # Still searched every hour, and expected at the next start.
    report = recovery.diagnostics(clock.now)
    assert report["next_attempt_in_seconds"] <= 3600
    assert OUTDOOR in coordinator.inventory.resources(GATEWAY)


async def test_unanswered_searches_in_a_row_still_end_the_schedule(
    hass: HomeAssistant, clock: Clock
) -> None:
    """START-2 stays: 24 searches in a row without an answer end it."""
    cloud = Cloud(tree())
    cloud.down["/system"] = 504
    cloud.get_errors["/system"] = ServiceUnavailable(504)
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    recovery = coordinator.discovery_recovery
    assert recovery.missing == {"/system": "http_504"}
    cloud.request_errors["/system"] = ServiceUnavailable(503)
    start = clock.now
    for minute in range(1, 4 * 60):
        clock.now = start + minute * MINUTE
        await coordinator.async_refresh()
        if recovery.state != "pending":
            break
    assert recovery.state == "given_up"
    assert recovery.last_result == "unanswered"
    assert recovery.postponed == MAX_RECOVERY_POSTPONEMENTS
