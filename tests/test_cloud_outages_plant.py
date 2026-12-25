"""Short cloud outages of my own plant, replayed with real polling cycles.

The cycles run through the coordinator's own refresh on the anonymized cloud
inventory of my heat pump (K40RF gateway, MX400 controller) with a simulated
clock. Each request takes the simulated time it took on the plant, and the
next cycle starts one interval after the previous one finished.

Replayed outages:

- an answered batch request whose 17 readings all came back with a gateway
  timeout after 10.6 s, then a quick failed cycle in which the fault list and
  its single read timed out as well, then the cloud answered again;
- an answered batch request in which 24 readings came back with server errors
  while the others answered.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusHolidayActiveBinarySensor,
    BoschBuderusSystemFaultBinarySensor,
)
from custom_components.bosch_buderus_heating.calendar import (
    BoschBuderusHolidayCalendar,
)
from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceForbidden,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import resource_error
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusActiveFaultsSensor,
    BoschBuderusActiveNotificationsSensor,
    BoschBuderusNextHolidaySensor,
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_cloud_polling_plan import START, Clock, _capture, _patched

COMPRESSOR = "/heatSources/compressor/status"  # read every minute, cloud only
NOTIFICATIONS = "/notifications"
PRESSURE = "/heatSources/systemPressure"
HOLIDAYS = (
    "/holidayMode/activeModes",
    "/holidayMode/configuration",
    "/holidayMode/list",
)
AWAY = "/system/awayMode/enabled"
STATIC = "/gateway/versionHardware"  # read once, never expires
INTERVAL = 60.0
FAULTS_MODULE = "custom_components.bosch_buderus_heating.faults"


class Cloud:
    """The plant's cloud with scripted failures; every request takes time."""

    def __init__(self, resources: dict[str, Resource], clock: Clock) -> None:
        self.resources = resources
        self.clock = clock
        # Every reading of every batch answers with this gateway status.
        self.all_status: int | None = None
        # Only these readings answer with their gateway status.
        self.failing: dict[str, int] = {}
        # Each single read fails with this HTTP status.
        self.get_status: int | None = None
        self.seconds = 0.5
        self.batches: list[tuple[float, tuple[str, ...]]] = []
        self.gets: list[tuple[float, str]] = []
        # Called before each answer is returned (at its simulated time).
        self.before_answer: Callable[[], None] | None = None

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append((self.clock.now, tuple(paths)))
        self.clock.now += self.seconds
        if self.before_answer is not None:
            self.before_answer()
        results = []
        for path in paths:
            status = self.all_status or self.failing.get(path)
            if status is not None:
                results.append(
                    BatchItemResult(
                        gateway,
                        path,
                        status,
                        error=resource_error(path, status),
                        server_status=200,
                        gateway_status=status,
                    )
                )
            elif path in self.resources:
                results.append(
                    BatchItemResult(gateway, path, 200, resource=self.resources[path])
                )
            else:
                results.append(
                    BatchItemResult(gateway, path, 404, error=resource_error(path, 404))
                )
        return tuple(results)

    async def get(self, gateway: str, path: str, **_kwargs) -> Resource:
        self.gets.append((self.clock.now, path))
        self.clock.now += self.seconds
        if self.get_status is not None:
            raise ServiceUnavailable(self.get_status)
        return self.resources[path]

    def read_in(self, start: float, path: str) -> bool:
        return any(at >= start and path in paths for at, paths in self.batches)


@contextmanager
def _plant(
    hass: HomeAssistant, clock: Clock
) -> Iterator[tuple[BoschBuderusDataUpdateCoordinator, Cloud]]:
    """The plant just after its discovery, polled with the simulated clock."""
    resources = _capture()
    cloud = Cloud(resources, clock)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    client.get_resource.side_effect = cloud.get
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.utc()

    with ExitStack() as stack:
        for item in _patched(clock):
            stack.enter_context(item)
        stack.enter_context(patch(f"{FAULTS_MODULE}.datetime", FakeDatetime))
        coordinator = BoschBuderusDataUpdateCoordinator(
            hass,
            client,
            Gateway("gateway-1", device_type="k40"),
            entry,
            PollingProfile.STANDARD,
        )
        # The test drives each cycle itself.
        coordinator.update_interval = None
        coordinator.resources = dict(resources)
        coordinator.data = {
            path: ResourceSnapshot(resource, True, clock.utc())
            for path, resource in resources.items()
        }
        coordinator._rebuild_poll_groups()
        coordinator._next_update = {
            group: clock.now + interval.total_seconds()
            for group, interval in coordinator._poll_intervals.items()
        }
        yield coordinator, cloud


async def _refresh(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """One real cycle, through Home Assistant's refresh."""
    await coordinator.async_refresh()


def _due(coordinator: BoschBuderusDataUpdateCoordinator, clock: Clock, *groups):
    for group in groups:
        coordinator._next_update[group] = clock.now


async def _confirmed_start(
    coordinator: BoschBuderusDataUpdateCoordinator, cloud: Cloud, clock: Clock
) -> None:
    """A normal cycle one minute after the discovery that reads the fault list."""
    clock.now += INTERVAL
    _due(coordinator, clock, PollGroup.NOTIFICATIONS)
    await _refresh(coordinator)
    assert coordinator.last_update_success
    assert cloud.read_in(clock.now - 5, NOTIFICATIONS)
    assert coordinator.faults.current_state_confirmed


def _shown(coordinator: BoschBuderusDataUpdateCoordinator, path: str) -> bool:
    snapshot = coordinator.display_snapshot(path)
    return snapshot is not None and snapshot.available


def _wait(clock: Clock, seconds: float, check: Callable[[], None]) -> None:
    """Let ``seconds`` pass, checking every second between two cycles."""
    end = clock.now + seconds
    while clock.now < end:
        clock.now = min(end, clock.now + 1.0)
        check()


async def _the_outage(
    coordinator: BoschBuderusDataUpdateCoordinator,
    cloud: Cloud,
    clock: Clock,
    check: Callable[[], None],
) -> float:
    """The slow failed cycle, the quick one and the recovery; returns the start
    of the recovery cycle."""
    # 10.6 s: every reading of the answered batch timed out at the gateway.
    _wait(clock, INTERVAL, check)
    cloud.all_status, cloud.get_status, cloud.seconds = 504, 504, 10.56
    await _refresh(coordinator)
    assert not coordinator.last_update_success
    check()
    # 0.5 s: the fault list is due as well; nothing answers.
    _wait(clock, INTERVAL, check)
    cloud.seconds = 0.5
    _due(coordinator, clock, PollGroup.NOTIFICATIONS)
    await _refresh(coordinator)
    assert not coordinator.last_update_success
    check()
    # The cloud answers again; also while that answer is on its way.
    _wait(clock, INTERVAL, check)
    cloud.all_status = cloud.get_status = None
    recovery = clock.now
    cloud.before_answer = check
    await _refresh(coordinator)
    cloud.before_answer = None
    assert coordinator.last_update_success
    check()
    return recovery


# --------------------------------------------------- the validity of readings


async def test_a_slow_failed_cycle_then_a_quick_one_keeps_live_values(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        read_at = coordinator.data[COMPRESSOR].last_success
        gaps: list[float] = []

        def check() -> None:
            if not _shown(coordinator, COMPRESSOR):
                gaps.append(clock.now)

        recovery = await _the_outage(coordinator, cloud, clock, check)
        # The value was older than three intervals plus the quick cycle: the
        # longest cycle since its last success counts, not the last one.
        assert _utc(recovery) - read_at > timedelta(seconds=(INTERVAL + 0.5) * 3)
        assert gaps == []
        assert coordinator.data[COMPRESSOR].last_success >= _utc(recovery)
        await coordinator.async_shutdown()

        # One warning for the answered batches with gateway timeouts.
        warnings = [
            record
            for record in caplog.records
            if record.name == coordinator_module.__name__
            and record.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert re.fullmatch(
            r"PointT answered a batch request, but \d+ readings came back with "
            r"server errors \(HTTP 504\)\. Further such answers of this outage "
            r"are logged at debug level",
            warnings[0].getMessage(),
        )


async def test_a_reading_still_expires_when_no_cycle_answers(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        read_at = coordinator.data[COMPRESSOR].last_success
        cloud.all_status, cloud.get_status = 504, 504
        cloud.seconds = 10.56
        for _ in range(4):
            clock.now += INTERVAL
            await _refresh(coordinator)
            cloud.seconds = 0.5
        # Expired after three intervals plus the longest cycle since.
        limit = timedelta(seconds=(INTERVAL + 10.56) * 3)
        clock.now = _monotonic(read_at + limit) - 0.5
        assert _shown(coordinator, COMPRESSOR)
        clock.now += 1.0
        assert not _shown(coordinator, COMPRESSOR)
        await coordinator.async_shutdown()


def _utc(monotonic: float) -> datetime:
    return START + timedelta(seconds=monotonic - 1000.0)


def _monotonic(moment: datetime) -> float:
    return 1000.0 + (moment - START).total_seconds()


async def test_a_cycle_in_progress_extends_the_limit_up_to_one_interval(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        snapshot = coordinator.data[COMPRESSOR]
        base = coordinator.validity_limit(snapshot)
        coordinator._cycles_running.append(clock.now)
        clock.now += 20.0
        assert coordinator.validity_limit(snapshot) == timedelta(
            seconds=(INTERVAL + 20.0) * 3
        )
        clock.now += 3600.0
        assert coordinator.validity_limit(snapshot) == timedelta(
            seconds=INTERVAL * 2 * 3
        )
        coordinator._cycles_running.clear()
        assert coordinator.validity_limit(snapshot) == base
        await coordinator.async_shutdown()


# ------------------------------------------------------------ the fault list


async def test_fault_entities_keep_the_confirmed_state_and_read_it_again(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        entities = (
            BoschBuderusActiveFaultsSensor(coordinator),
            BoschBuderusActiveNotificationsSensor(coordinator),
            BoschBuderusSystemFaultBinarySensor(coordinator),
        )
        gaps: list[float] = []

        def check() -> None:
            if not all(entity.available for entity in entities):
                gaps.append(clock.now)

        recovery = await _the_outage(coordinator, cloud, clock, check)
        assert gaps == []
        # Not paused for 15 minutes: read in the cycle that answered again,
        # after the other readings.
        assert NOTIFICATIONS not in coordinator._negative_until
        at, paths = cloud.batches[-1]
        assert at >= recovery and paths == (NOTIFICATIONS,)
        assert any(
            at >= recovery and COMPRESSOR in paths for at, paths in cloud.batches[:-1]
        )
        # During the outage nothing was sent for the fault list beside the
        # failing batch.
        assert not any(
            recovery - 2 * INTERVAL < at < recovery and NOTIFICATIONS in paths
            for at, paths in cloud.batches
        )
        assert coordinator.faults.current_state_confirmed
        assert not coordinator.faults.held
        assert not coordinator._fault_reread_due
        assert entities[0].native_value == 0
        await coordinator.async_shutdown()


@pytest.mark.parametrize("item_status", [504, 408, 499])
async def test_the_fault_list_alone_timing_out_is_no_reason_to_pause_it(
    hass: HomeAssistant, item_status: int
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        sensor = BoschBuderusActiveFaultsSensor(coordinator)
        # Only the fault list is due; its batch and its single read time out.
        clock.now += 30.0
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        cloud.failing = {NOTIFICATIONS: item_status}
        cloud.get_status = 504
        await _refresh(coordinator)
        assert cloud.batches[-1][1] == (NOTIFICATIONS,)
        assert cloud.gets[-1][1] == NOTIFICATIONS
        assert not coordinator.last_update_success
        assert NOTIFICATIONS not in coordinator._negative_until
        assert sensor.available and coordinator.faults.held
        # The next cycle answers: the fault list is read after the others.
        cloud.failing, cloud.get_status = {}, None
        clock.now += INTERVAL
        start = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.batches[-1] == (cloud.batches[-1][0], (NOTIFICATIONS,))
        assert cloud.batches[-1][0] > start
        assert coordinator.faults.current_state_confirmed
        await coordinator.async_shutdown()


async def test_the_fault_list_is_read_once_the_cloud_answers_again(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        # A failed cycle without the fault list: its state is no longer
        # confirmed, although it was not due.
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert not coordinator.faults.current_state_confirmed
        assert coordinator._fault_reread_due
        cloud.all_status = cloud.get_status = None
        clock.now += INTERVAL
        start = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.read_in(start, NOTIFICATIONS)
        assert coordinator.faults.current_state_confirmed
        # Once: the next cycle keeps the cadence of the fault list again.
        clock.now += INTERVAL
        start = clock.now
        await _refresh(coordinator)
        assert not cloud.read_in(start, NOTIFICATIONS)
        await coordinator.async_shutdown()


async def test_the_fault_list_is_not_read_alone_after_a_failure(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert coordinator._fault_reread_due
        # Nothing else is due (for example every other reading is paused):
        # the cycle stays without a request, as before.
        sent = len(cloud.batches)
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now + 3600
        coordinator._deferred_poll_paths = ()
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert len(cloud.batches) == sent
        assert not coordinator.last_update_success
        assert coordinator._fault_reread_due
        await coordinator.async_shutdown()


async def test_a_failing_batch_still_gets_its_probe_before_a_fault_read(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        fast = coordinator._paths_by_group[PollGroup.FAST]
        # The live values failed as a batch beside answered readings before,
        # and the fault list waits for its read after a failure.
        coordinator._failing_batch_paths = frozenset(fast)
        coordinator._fault_reread_due = True
        cloud.failing = dict.fromkeys(fast, 504)
        clock.now += INTERVAL
        start = len(cloud.batches)
        # Only the failing batch is due, no reading of another group.
        with patch.object(coordinator, "_early_reads", return_value=()):
            await _refresh(coordinator)
        # One answered reading first tells the broken batch from an outage.
        first = cloud.batches[start][1]
        assert len(first) == 1 and first[0] not in fast
        assert coordinator.last_update_success
        await coordinator.async_shutdown()


async def test_the_cycle_budget_never_postpones_the_fault_read(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        # The cloud answers again, but slowly: the others use up the budget.
        cloud.all_status = cloud.get_status = None
        cloud.seconds = 55.0
        clock.now += INTERVAL
        start = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.read_in(start, NOTIFICATIONS)
        assert coordinator.faults.current_state_confirmed
        await coordinator.async_shutdown()


async def test_an_unexpected_error_ends_a_held_fault_state(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        sensor = BoschBuderusActiveFaultsSensor(coordinator)
        coordinator.client.get_resources_bulk.side_effect = RuntimeError("bug")
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert not coordinator.last_update_success
        assert not coordinator.faults.held
        assert not sensor.available
        await coordinator.async_shutdown()


async def test_a_slow_fault_list_is_still_paused_while_the_rest_answers(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: 504}
        cloud.get_status = 504
        # The fault list is read first and fails the cycle, as before.
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        await _refresh(coordinator)
        assert not coordinator.last_update_success
        assert NOTIFICATIONS not in coordinator._negative_until
        # Then after the others, which answer: now it is the slow reading.
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.batches[-1][1] == (NOTIFICATIONS,)
        remaining = coordinator.resource_pause_remaining_seconds(NOTIFICATIONS)
        assert APP_READ_PLAN.gateway_timeout_pause.total_seconds() - 5 < remaining
        assert not coordinator._fault_reread_due
        assert NOTIFICATIONS not in coordinator._failing_batch_paths
        # Paused: the next cycles read the others only and keep working.
        for _ in range(3):
            clock.now += INTERVAL
            await _refresh(coordinator)
            assert coordinator.last_update_success
            assert NOTIFICATIONS not in cloud.batches[-1][1]
        await coordinator.async_shutdown()


async def test_a_held_fault_state_ends_with_its_validity(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        confirmed = clock.utc() - timedelta(seconds=cloud.seconds)
        sensor = BoschBuderusActiveFaultsSensor(coordinator)
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        until = coordinator.faults.held_until()
        # Three intervals of the fault list (five minutes) plus a cycle.
        assert until is not None
        assert (
            timedelta(minutes=15)
            < until - confirmed
            < timedelta(minutes=15, seconds=10)
        )
        # The expiry timer of the readings also ends a held state.
        coordinator.async_add_listener(lambda: None)
        data = coordinator.data
        coordinator.data = {STATIC: data[STATIC]}
        coordinator._schedule_validity_refresh()
        assert coordinator._validity_due == until
        coordinator.data = data
        clock.now = _monotonic(until) - 1
        assert sensor.available
        clock.now += 2
        assert not sensor.available
        await coordinator.async_shutdown()


async def test_an_explicit_answer_ends_a_held_fault_state(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        sensor = BoschBuderusActiveFaultsSensor(coordinator)
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert sensor.available
        # The cloud answers again, but the fault list is now forbidden.
        cloud.all_status = cloud.get_status = None
        cloud.failing = {NOTIFICATIONS: 403}
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert not coordinator.faults.held
        assert not sensor.available
        await coordinator.async_shutdown()


# ------------------------------------------- display values of an answered batch


async def test_display_values_keep_their_value_when_their_readings_fail(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        status_description = next(
            item
            for item in build_sensor_descriptions(coordinator.resources)
            if item.unique_key == "system_pressure_status"
        )
        status = BoschBuderusSensor(coordinator, status_description)
        holiday = BoschBuderusHolidayActiveBinarySensor(coordinator)
        next_holiday = BoschBuderusNextHolidaySensor(coordinator)
        calendar = BoschBuderusHolidayCalendar(coordinator)
        shown = (status, holiday, next_holiday, calendar)
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.CONTROL)
        await _refresh(coordinator)
        before = (status.native_value, holiday.is_on, next_holiday.native_value)
        features = calendar.supported_features
        assert features  # the plant offers holiday changes
        assert all(entity.available for entity in shown)
        assert before[0] == "normal"

        # 24 readings of the answered batches come back with server errors.
        control = coordinator._paths_by_group[PollGroup.CONTROL]
        others = [
            path for path in control if path not in (*HOLIDAYS, AWAY, NOTIFICATIONS)
        ]
        failing = (*HOLIDAYS, AWAY, PRESSURE, *others[: 24 - 5])
        cloud.failing = dict.fromkeys(failing, 503)
        cloud.get_status = 503
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.CONTROL)
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert all(not coordinator.data[path].available for path in failing)
        assert all(entity.available for entity in shown)
        assert (status.native_value, holiday.is_on, next_holiday.native_value) == (
            before
        )
        # Changes need current readings: the calendar offers none meanwhile.
        assert calendar.supported_features == 0
        # A server error is no reason for a long pause of these readings.
        assert not any(path in coordinator._negative_until for path in failing)

        # The same outage in the next cycle: no second warning.
        clock.now += INTERVAL
        await _refresh(coordinator)
        # A cycle without such answers ends it; the next one warns again.
        cloud.failing, cloud.get_status = {}, None
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.CONTROL)
        await _refresh(coordinator)
        assert calendar.supported_features == features
        cloud.failing = {PRESSURE: 502}
        cloud.get_status = 502
        clock.now += INTERVAL
        await _refresh(coordinator)

        messages = [
            record.getMessage()
            for record in caplog.records
            if record.name == coordinator_module.__name__
            and record.levelno == logging.WARNING
        ]
        assert messages == [
            "PointT answered a batch request, but 24 readings came back with "
            "server errors (HTTP 503). Further such answers of this outage are "
            "logged at debug level",
            "PointT answered a batch request, but 1 readings came back with "
            "server errors (HTTP 502). Further such answers of this outage are "
            "logged at debug level",
        ]
        assert any(
            record.levelno == logging.DEBUG
            and record.getMessage().startswith(
                "PointT answered a batch request again with server errors"
            )
            for record in caplog.records
        )

        # A whole failed cycle shows them as well, but offers no change.
        cloud.failing, cloud.get_status = {}, None
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.CONTROL)
        await _refresh(coordinator)
        assert calendar.supported_features == features
        cloud.all_status = cloud.get_status = 504
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert not coordinator.last_update_success
        assert all(entity.available for entity in shown)
        assert calendar.supported_features == 0
        cloud.all_status = None

        # Only within their validity: without a new answer they end.
        cloud.failing = dict.fromkeys(failing, 503)
        cloud.get_status = 503
        for _ in range(16):
            clock.now += INTERVAL
            await _refresh(coordinator)
        assert not status.available
        await coordinator.async_shutdown()


# ----------------------------------- fault sources with a lasting server error

ACTIVE_FAILURE = "/heatSources/hs1/activefailure"


def _second_fault_source(
    coordinator: BoschBuderusDataUpdateCoordinator, cloud: Cloud, clock: Clock
) -> None:
    """A heat pump that reports its active failure as a second fault source."""
    resource = Resource(ACTIVE_FAILURE, values=(), has_values=True)
    cloud.resources[ACTIVE_FAILURE] = resource
    coordinator.resources[ACTIVE_FAILURE] = resource
    coordinator.data[ACTIVE_FAILURE] = ResourceSnapshot(resource, True, clock.utc())
    coordinator._rebuild_poll_groups()
    assert set(coordinator._paths_by_group[PollGroup.NOTIFICATIONS]) == {
        NOTIFICATIONS,
        ACTIVE_FAILURE,
    }


async def _cycles_with_failing_fault_sources(
    coordinator: BoschBuderusDataUpdateCoordinator,
    cloud: Cloud,
    clock: Clock,
    sources: tuple[str, ...],
) -> None:
    """Ten cycles after the fault sources started failing."""
    outcome = []
    for _ in range(10):
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        start = clock.now
        await _refresh(coordinator)
        outcome.append(coordinator.last_update_success)
        if coordinator.last_update_success:
            assert coordinator.data[COMPRESSOR].last_success >= _utc(start)
    # Read first, the failure cost one cycle; after the others, they are
    # paused for 15 minutes and every further cycle answers.
    assert outcome == [False, *[True] * 9]
    for path in sources:
        remaining = coordinator.resource_pause_remaining_seconds(path)
        assert 0 < remaining <= APP_READ_PLAN.gateway_timeout_pause.total_seconds()
    assert not coordinator._fault_reread_due


@pytest.mark.parametrize("item_status", [503, 408, 499])
async def test_a_fault_list_with_a_lasting_server_error_fails_no_further_cycle(
    hass: HomeAssistant, item_status: int
) -> None:
    """A server error, or no answer in time (408, 499) like a gateway timeout."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: item_status}
        cloud.get_status = 503
        sent = len(cloud.batches)
        await _cycles_with_failing_fault_sources(
            coordinator, cloud, clock, (NOTIFICATIONS,)
        )
        # Requested twice: first, then after the others; not every minute.
        requests = [p for _, p in cloud.batches[sent:] if NOTIFICATIONS in p]
        assert len(requests) == 2
        # After the pause it is read again.
        clock.now += APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        cloud.failing, cloud.get_status = {}, None
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        start = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.read_in(start, NOTIFICATIONS)
        assert coordinator.faults.current_state_confirmed
        await coordinator.async_shutdown()


@pytest.mark.parametrize("item_status", [504, 408, 499])
async def test_several_fault_sources_timing_out_together_fail_no_further_cycle(
    hass: HomeAssistant, item_status: int
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        _second_fault_source(coordinator, cloud, clock)
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: item_status, ACTIVE_FAILURE: item_status}
        cloud.get_status = 504
        sent = len(cloud.batches)
        await _cycles_with_failing_fault_sources(
            coordinator, cloud, clock, (NOTIFICATIONS, ACTIVE_FAILURE)
        )
        requests = [p for _, p in cloud.batches[sent:] if NOTIFICATIONS in p]
        assert len(requests) == 2
        assert all(set(p) == {NOTIFICATIONS, ACTIVE_FAILURE} for p in requests)
        await coordinator.async_shutdown()


@pytest.mark.parametrize("item_status", [408, 499, 504])
async def test_a_fault_list_without_an_answer_in_time_at_its_own_cadence(
    hass: HomeAssistant, item_status: int
) -> None:
    """Read at its own interval, without forcing it due: the failure costs
    one cycle, then the fault list waits 15 minutes and every cycle answers."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: item_status}
        cloud.get_status = 503
        sent = len(cloud.batches)
        outcome = []
        for _ in range(15):
            clock.now += INTERVAL
            start = clock.now
            await _refresh(coordinator)
            outcome.append(coordinator.last_update_success)
            if coordinator.last_update_success:
                assert coordinator.data[COMPRESSOR].last_success >= _utc(start)
        assert outcome.count(False) == 1
        requests = [p for _, p in cloud.batches[sent:] if NOTIFICATIONS in p]
        assert len(requests) == 2
        remaining = coordinator.resource_pause_remaining_seconds(NOTIFICATIONS)
        assert 0 < remaining <= APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("item_status", [504, 408, 499])
async def test_a_fault_list_without_an_answer_in_time_keeps_the_held_state(
    hass: HomeAssistant, item_status: int
) -> None:
    """No answer in time (408, 499) for the fault list says as little about
    the faults as a gateway timeout: the last confirmed state stays shown
    within its validity limit while the other readings answer."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        fault = BoschBuderusSystemFaultBinarySensor(coordinator)
        cloud.failing = {NOTIFICATIONS: item_status}
        cloud.get_status = 503
        for cycle in range(3):
            clock.now += INTERVAL
            _due(coordinator, clock, PollGroup.NOTIFICATIONS)
            await _refresh(coordinator)
            assert coordinator.faults.held, cycle
            assert coordinator.faults.has_known_state, cycle
            assert fault.available and not fault.is_on, cycle
            assert not coordinator.faults.current_state_confirmed, cycle
        # The fault list answers again after its pause: confirmed again.
        cloud.failing, cloud.get_status = {}, None
        clock.now += APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        await _refresh(coordinator)
        assert coordinator.faults.current_state_confirmed
        assert fault.available
        await coordinator.async_shutdown()


@pytest.mark.parametrize("item_status", [503, 408, 499, 504])
async def test_a_fault_list_answered_by_its_single_read_ends_no_cycle(
    hass: HomeAssistant, item_status: int
) -> None:
    """Read alone and first, its batch item fails but its single read
    answers: the other readings of the cycle are still read."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: item_status}
        failures = coordinator._gateway_failure_count
        for _ in range(5):
            clock.now += INTERVAL
            _due(coordinator, clock, PollGroup.NOTIFICATIONS)
            start = clock.now
            gets = len(cloud.gets)
            await _refresh(coordinator)
            assert coordinator.last_update_success
            assert cloud.gets[gets:] and cloud.gets[gets][1] == NOTIFICATIONS
            assert coordinator.data[COMPRESSOR].last_success >= _utc(start)
            assert coordinator.data[NOTIFICATIONS].last_success >= _utc(start)
        assert coordinator._gateway_failure_count == failures
        assert NOTIFICATIONS not in coordinator._negative_until
        assert not coordinator._fault_reread_due
        assert coordinator.faults.current_state_confirmed
        await coordinator.async_shutdown()


async def test_a_lone_reading_refused_by_its_single_read_ends_no_cycle(
    hass: HomeAssistant,
) -> None:
    """An explicit refusal of the single read is an answer of the gateway as
    well: the other readings of the cycle are still read."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {NOTIFICATIONS: 503}

        async def refused(_gateway: str, path: str, **_kwargs) -> Resource:
            cloud.gets.append((clock.now, path))
            raise ResourceForbidden(path, 403)

        coordinator.client.get_resource.side_effect = refused
        clock.now += INTERVAL
        _due(coordinator, clock, PollGroup.NOTIFICATIONS)
        start = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.gets[-1][1] == NOTIFICATIONS
        assert coordinator.data[COMPRESSOR].last_success >= _utc(start)
        await coordinator.async_shutdown()


async def test_a_fault_source_answered_by_its_single_read_keeps_its_cadence(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        # Read after the others; its batch item fails, its single read answers.
        coordinator._fault_reread_due = True
        cloud.failing = {NOTIFICATIONS: 503}
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert coordinator.last_update_success
        assert cloud.batches[-1][1] == (NOTIFICATIONS,)
        assert cloud.gets[-1][1] == NOTIFICATIONS
        assert NOTIFICATIONS not in coordinator._negative_until
        assert coordinator.faults.current_state_confirmed
        await coordinator.async_shutdown()


# --------------------------------------- the warning for a lasting server error


async def test_a_lasting_slow_reading_warns_once_until_it_answers_again(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=coordinator_module.__name__)
    clock = Clock()

    def warnings() -> list[str]:
        return [
            record.getMessage()
            for record in caplog.records
            if record.name == coordinator_module.__name__
            and record.levelno == logging.WARNING
        ]

    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        cloud.failing = {COMPRESSOR: 504}
        cloud.get_status = 504
        sent = len(cloud.batches)
        # Over an hour: paused for 15 minutes each time it timed out.
        for _ in range(70):
            clock.now += INTERVAL
            await _refresh(coordinator)
            assert coordinator.last_update_success
        reads = [at for at, paths in cloud.batches[sent:] if COMPRESSOR in paths]
        assert len(reads) >= 4
        assert len(warnings()) == 1
        # It answers again: the outage ended, a new server error warns again.
        cloud.failing, cloud.get_status = {}, None
        clock.now += APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        await _refresh(coordinator)
        assert coordinator.data[COMPRESSOR].available
        assert not coordinator._bulk_server_error_paths
        cloud.failing = {COMPRESSOR: 502}
        cloud.get_status = 502
        clock.now += INTERVAL
        await _refresh(coordinator)
        assert len(warnings()) == 2
        assert "HTTP 502" in warnings()[-1]
        await coordinator.async_shutdown()


# ------------------------------------------------------ overlapping refreshes


async def test_a_refresh_waiting_for_another_one_still_counts_as_running(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _confirmed_start(coordinator, cloud, clock)
        gates = {"first": asyncio.Event(), "second": asyncio.Event()}
        tasks: dict[str, asyncio.Task] = {}
        arrived = {"first": asyncio.Event(), "second": asyncio.Event()}
        answer = cloud.bulk

        async def held_bulk(gateway: str, paths) -> tuple[BatchItemResult, ...]:
            name = "first" if asyncio.current_task() is tasks["first"] else "second"
            arrived[name].set()
            await gates[name].wait()
            return await answer(gateway, paths)

        coordinator.client.get_resources_bulk.side_effect = held_bulk
        # The groups stay due, so the second refresh has readings to request.
        with patch.object(coordinator, "_advance_groups"):
            clock.now += INTERVAL
            _due(coordinator, clock, PollGroup.FAST)
            tasks["first"] = asyncio.create_task(coordinator._async_update_data())
            await arrived["first"].wait()
            clock.now += 20.0
            second_started = clock.now
            tasks["second"] = asyncio.create_task(coordinator._async_update_data())
            await asyncio.sleep(0)
            gates["first"].set()
            await tasks["first"]
            await arrived["second"].wait()
            # The first one ended; the second is still on its way.
            clock.now += 30.0
            since = clock.utc() - timedelta(hours=1)
            longest = coordinator._longest_cycle_since(since)
            assert longest >= timedelta(seconds=clock.now - second_started)
            gates["second"].set()
            await tasks["second"]
        assert coordinator._cycles_running == []
        await coordinator.async_shutdown()
