"""P78 (#166): a reading the plant gave before waits at most an hour after
the cloud refused it (403) or did not have it (404), not a day.

The cycles are real: a coordinator refreshes every minute against a small
synthetic cloud whose single readings can be refused, with a clock the tests
move. A reading never given keeps its day-long pause, so it adds no requests.
Every value is synthetic.
"""

from __future__ import annotations

from itertools import pairwise
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.coordinator import (
    FORBIDDEN_PAUSE,
    KNOWN_READING_PAUSE,
    NOT_FOUND_PAUSE,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
    ResourceError,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.test_discovery_recovery import (
    GATEWAY,
    OUTDOOR,
    Clock,
    Cloud,
    _coordinator,
    _inventory,
    clock,
    leaf,
    tree,
)

__all__ = ["clock"]

HOUR = KNOWN_READING_PAUSE.total_seconds()
DAY = FORBIDDEN_PAUSE.total_seconds()
MINUTE = 60.0
COUNTER = "/heatSources/hs1/numberOfStarts"
COORDINATOR = "custom_components.bosch_buderus_heating.coordinator"


class TimedCloud(Cloud):
    """The synthetic cloud, noting when each reading was asked."""

    def __init__(self, resources: dict[str, Resource], clock: Clock) -> None:
        super().__init__(resources)
        self.clock = clock
        self.asked: dict[str, list[float]] = {}

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        for path in paths:
            self.asked.setdefault(path, []).append(self.clock.now)
        return await super().get_resources_bulk(gateway_id, paths, **kwargs)

    async def get_resource(self, gateway_id, path, **kwargs):
        self.asked.setdefault(path, []).append(self.clock.now)
        return await super().get_resource(gateway_id, path, **kwargs)


async def _minutes(coordinator, clock: Clock, minutes: int) -> None:
    """Regular cycles, one a minute, as Home Assistant runs them."""
    for _ in range(minutes):
        clock.now += MINUTE
        await coordinator.async_refresh()


async def _until_asked(coordinator, cloud: TimedCloud, clock: Clock, path: str):
    """Cycles until the reading is asked once more (at most a day)."""
    before = len(cloud.asked.get(path, ()))
    for _ in range(int(DAY // MINUTE) + 1):
        clock.now += MINUTE
        await coordinator.async_refresh()
        if len(cloud.asked.get(path, ())) > before:
            return
    raise AssertionError(f"{path} was not asked again within a day")


def _sensor(coordinator, path: str) -> BoschBuderusSensor:
    description = next(
        item
        for item in build_sensor_descriptions(coordinator.resources)
        if item.resource_path == path
    )
    return BoschBuderusSensor(coordinator, description)


# --------------------------------------------- a reading with a value (7001)


async def test_a_reading_given_before_and_refused_is_asked_at_most_hourly(
    hass: HomeAssistant, clock: Clock
) -> None:
    cloud = TimedCloud(tree(), clock)
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    assert coordinator.data[OUTDOOR].available
    sensor = _sensor(coordinator, OUTDOOR)
    assert sensor.available
    interval = coordinator._group_interval(PollGroup.SLOW).total_seconds()
    assert interval < HOUR

    cloud.down[OUTDOOR] = 403
    refused_from = clock.now
    await _minutes(coordinator, clock, 8 * 60)
    asked = [moment for moment in cloud.asked[OUTDOOR] if moment > refused_from]
    # Twice with its group, then once an hour: never a pause of a day.
    assert len(asked) >= 2 + 6
    gaps = [later - earlier for earlier, later in pairwise(asked)]
    assert gaps[0] <= interval + MINUTE
    assert all(HOUR <= gap <= HOUR + MINUTE for gap in gaps[1:])
    # At most one request an hour while it stays refused.
    for start in range(int(asked[1]), int(clock.now), int(HOUR)):
        assert sum(start <= moment < start + HOUR for moment in asked) <= 1
    # The diagnostics show the shorter pause.
    remaining = coordinator.resource_pause_remaining_seconds(OUTDOOR)
    assert 0 < remaining <= HOUR
    assert coordinator.diagnostics_summary()["negative_pauses_active"] == 1
    assert not coordinator.data[OUTDOOR].available
    assert not sensor.available

    # The cloud gives the reading again: back with the next request.
    del cloud.down[OUTDOOR]
    await _until_asked(coordinator, cloud, clock, OUTDOOR)
    snapshot = coordinator.data[OUTDOOR]
    assert snapshot.available and snapshot.resource.value == 7.5
    assert snapshot.consecutive_failures == 0
    assert sensor.available
    assert OUTDOOR not in coordinator._negative_until

    # The count starts anew: a single further refusal pauses nothing.
    cloud.down[OUTDOOR] = 403
    await _until_asked(coordinator, cloud, clock, OUTDOOR)
    assert OUTDOOR not in coordinator._negative_until


# ------------------------------------- start counters (5225 and then 6926)


@pytest.mark.parametrize("known", [True, False], ids=["known", "never_given"])
async def test_a_counter_refused_at_discovery(
    hass: HomeAssistant, clock: Clock, known: bool
) -> None:
    """A registered counter refused by the discovery: known to the inventory
    it is asked hourly and comes back; never given, it waits a day as before
    and adds no requests."""
    inventory = _inventory(hass)
    if known:
        inventory.record(
            Gateway(GATEWAY, model="MX400"), {COUNTER: leaf(COUNTER, 1200.0, "")}
        )
    cloud = TimedCloud({**tree(), COUNTER: leaf(COUNTER, 1234.0, "")}, clock)
    cloud.down[COUNTER] = 403
    coordinator = _coordinator(hass, cloud, inventory)
    coordinator.restore_start_counter_path(COUNTER)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    pause = coordinator.resource_pause_remaining_seconds(COUNTER)
    assert pause == (HOUR if known else DAY)
    discovered = len(cloud.asked[COUNTER])

    await _minutes(coordinator, clock, 23 * 60)
    later = cloud.asked[COUNTER][discovered:]
    if not known:
        # Never given: not asked again before its day is over.
        assert later == []
        await _until_asked(coordinator, cloud, clock, COUNTER)
        assert coordinator.resource_pause_remaining_seconds(COUNTER) == DAY
        return
    assert 20 <= len(later) <= 23
    gaps = [b - a for a, b in pairwise(cloud.asked[COUNTER][discovered - 1 :])]
    assert all(HOUR <= gap <= HOUR + 15 * MINUTE for gap in gaps)
    assert 0 < coordinator.resource_pause_remaining_seconds(COUNTER) <= HOUR
    del cloud.down[COUNTER]
    await _until_asked(coordinator, cloud, clock, COUNTER)
    assert coordinator.data[COUNTER].available
    assert coordinator.data[COUNTER].resource.value == 1234.0


async def test_a_never_given_404_keeps_its_day(
    hass: HomeAssistant, clock: Clock
) -> None:
    """The 404 of a path no inventory and no read knows stays a day."""
    cloud = TimedCloud(tree(), clock)
    coordinator = _coordinator(hass, cloud)
    assert coordinator._refusal_pause(COUNTER, 404) == NOT_FOUND_PAUSE
    assert coordinator._refusal_pause(COUNTER, 403) == FORBIDDEN_PAUSE
    await coordinator.async_refresh()
    assert coordinator._refusal_pause(OUTDOOR, 404) == KNOWN_READING_PAUSE


# --------------------------------------- fault sources (5470 and 6150)

FAULT_SOURCE = Resource("/heatSources/hs1")
NOTIFICATIONS = Resource("/notifications", has_values=True)
ACTIVE = "/heatSources/hs1/activefailure"
ACTIVE_LIST = Resource(ACTIVE, values=({"ccd": "6249", "fc": "12"},), has_values=True)
DISCOVER = f"{COORDINATOR}.async_discover_resources"


class FaultCloud:
    """The error list of a heat source answers as set; the rest with data."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.answer: int | None = 200
        self.asked: list[float] = []

    def bulk(self, gateway_id, paths, *args, **kwargs):
        return tuple(self._item(gateway_id, path) for path in paths)

    def _item(self, gateway_id: str, path: str) -> BatchItemResult:
        if path == NOTIFICATIONS.path:
            return BatchItemResult(gateway_id, path, 200, NOTIFICATIONS)
        if path != ACTIVE:
            return BatchItemResult(
                gateway_id, path, 404, error=ResourceError(path, 404)
            )
        self.asked.append(self.clock.now)
        if self.answer == 200:
            return BatchItemResult(gateway_id, path, 200, ACTIVE_LIST)
        if self.answer is None:
            return BatchItemResult(gateway_id, path, 503, error=ServiceUnavailable(503))
        return BatchItemResult(
            gateway_id, path, self.answer, error=ResourceError(path, self.answer)
        )


def _fault_coordinator(hass, clock: Clock, cloud: FaultCloud, inventory=None):
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator = _coordinator(hass, client, inventory)
    discovered = {item.path: item for item in (NOTIFICATIONS, FAULT_SOURCE)}
    return coordinator, patch(DISCOVER, AsyncMock(return_value=discovered))


@pytest.fixture
def fault_clock():
    """The clock without the fixture that hides the fault sources."""
    clock = Clock()
    with patch(f"{COORDINATOR}.monotonic", clock):
        yield clock


@pytest.mark.parametrize("status", [403, 404])
@pytest.mark.parametrize("known", [True, False], ids=["known", "never_given"])
@pytest.mark.parametrize("stage", ["discovery", "later"])
async def test_a_fault_source_refused_waits_an_hour_only_when_known(
    hass: HomeAssistant, fault_clock: Clock, status: int, known: bool, stage: str
) -> None:
    inventory = _inventory(hass)
    if known:
        inventory.record(Gateway(GATEWAY, model="MX400"), {ACTIVE: ACTIVE_LIST})
    cloud = FaultCloud(fault_clock)
    # "later": the discovery gets no answer, the read 15 minutes later the
    # refusal (X55).
    cloud.answer = status if stage == "discovery" else None
    coordinator, discovering = _fault_coordinator(hass, fault_clock, cloud, inventory)
    with discovering:
        await coordinator.async_refresh()
        if stage == "later":
            assert ACTIVE not in coordinator.resources
            cloud.answer = status
            for _ in range(20):
                fault_clock.now += MINUTE
                await coordinator.async_refresh()
            assert len(cloud.asked) == 2
    assert ACTIVE in coordinator.resources
    if known:
        expected = HOUR
    else:
        expected = (
            FORBIDDEN_PAUSE if status == 403 else NOT_FOUND_PAUSE
        ).total_seconds()
    passed = fault_clock.now - cloud.asked[-1]
    assert coordinator.resource_pause_remaining_seconds(ACTIVE) == expected - passed


async def test_a_fault_source_read_in_this_run_waits_an_hour_after_a_rescan(
    hass: HomeAssistant, fault_clock: Clock
) -> None:
    """Without an inventory: a read in this run is enough (a requested
    discovery forgets the pauses and the snapshot of the error list)."""
    cloud = FaultCloud(fault_clock)
    coordinator, discovering = _fault_coordinator(hass, fault_clock, cloud)
    with discovering:
        await coordinator.async_refresh()
        assert coordinator.data[ACTIVE].available
        cloud.answer = 403
        fault_clock.now += MINUTE
        assert coordinator.request_rescan() == "planned"
        await coordinator.async_refresh()
    assert coordinator.rescan_result == "success"
    assert coordinator.resource_pause_remaining_seconds(ACTIVE) == HOUR
