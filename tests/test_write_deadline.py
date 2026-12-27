"""D25: a write transaction has an overall deadline once it holds the lock.

A slow cloud with request retries no longer holds polling and the caller for
minutes. At the deadline the transaction stops like a cancelled write: the
change counts as not confirmed, its reading is no longer current, and nothing
is ever sent a second time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import write_window
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.holidays import icom_write_values
from custom_components.bosch_buderus_heating.pointt import (
    WriteError,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.writes import (
    WriteBusy,
    WriteDeadlineExceeded,
)
from tests import test_dynamic_controls
from tests.test_heating_controls import TARGET, setup
from tests.test_legacy_holidays import FREE
from tests.test_legacy_holidays import wire as wire_holidays
from tests.test_rrc import SELECTION
from tests.test_rrc import wire as wire_rrc
from tests.test_write_guards import Cloud

SHORT = coordinator_module.timedelta(seconds=0.05)
# The real send budget, before a fixture replaces it.
REAL_BUDGET = write_window.send_budget
REAL_TIMEOUT = asyncio.timeout
# The deadlines of D25 in seconds, written out: a test that ends a deadline
# by event still checks its length (RV-FIX-TH K1), and a changed constant of
# the coordinator does not change the expectation with it.
TRANSACTION_SECONDS = 60.0
HOLIDAY_SECONDS = 180.0


async def _hang(*_args: object, **_kwargs: object) -> None:
    await asyncio.Event().wait()


@pytest.fixture(autouse=True)
def no_floor():
    """The tests shorten the deadlines; no read-back floor may lengthen them,
    and no send budget refuses the request before it is sent."""
    with (
        patch.object(write_window, "send_budget", return_value=0.0),
        patch.object(coordinator_module, "WRITE_STEP_MARGIN_SECONDS", 0.0),
        patch.object(
            coordinator_module.BoschBuderusDataUpdateCoordinator,
            "write_read_back_delays",
            return_value=(0.0,),
        ),
    ):
        yield


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


def test_the_deadlines_leave_room_for_a_healthy_write() -> None:
    # RRC read-back waits 15 s in all; a legacy holiday sends up to five steps.
    assert coordinator_module.WRITE_TRANSACTION_DEADLINE.total_seconds() == 60
    assert coordinator_module.HOLIDAY_WRITE_DEADLINE.total_seconds() == 180
    assert coordinator_module.HOLIDAY_WRITE_STEPS == 5
    # X65: a new iCom holiday may send six requests after its first read.
    assert coordinator_module.ICOM_HOLIDAY_WRITE_STEPS == 7
    assert issubclass(WriteDeadlineExceeded, WriteNotConfirmed)


@pytest.mark.parametrize(
    ("delays", "steps", "seconds"),
    [
        # The schedule of most gateways: the constants stand.
        ((0.5, 1.0, 2.0), 1, 60),
        ((0.5, 1.0, 2.0), 5, 180),
        # An iCom gateway reads back after 1, 2, 3 and 4 s (10 s per step).
        ((1.0, 2.0, 3.0, 4.0), 1, 60),
        ((1.0, 2.0, 3.0, 4.0), 5, 200),
        # A slower schedule lengthens the deadline instead of cutting it.
        ((10.0, 20.0, 40.0), 1, 100),
    ],
)
def test_the_deadline_follows_the_read_back_schedule(
    environment, delays, steps, seconds
):
    coordinator, _client, _ = environment
    with (
        patch.object(coordinator_module, "WRITE_STEP_MARGIN_SECONDS", 30.0),
        patch.object(coordinator, "write_read_back_delays", return_value=delays),
    ):
        deadline = coordinator_module.HOLIDAY_WRITE_DEADLINE if steps > 1 else None
        assert coordinator._write_deadline(deadline, steps).total_seconds() == (seconds)


async def test_hanging_read_back_ends_unconfirmed_after_one_put(hass, deadlines):
    """The deadline ends the read-back that hangs after the PUT. FIX-TH
    (Laststabilität): the deadline ends once the read-back hangs, not after
    some real time, so a loaded machine cannot end the change before its
    PUT."""
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    original = cloud.get

    async def get(gateway, path, **kwargs):
        if cloud.puts:
            await deadlines.hang(TRANSACTION_SECONDS)
        return await original(gateway, path, **kwargs)

    coordinator.client.get_resource.side_effect = get
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_set_temperature(temperature=20.5)
    assert error.value.translation_key == "write_not_confirmed"
    assert isinstance(error.value.__cause__, WriteDeadlineExceeded)
    assert cloud.puts == [(TARGET, 20.5)]
    # The change may have been applied: the old reading is not current.
    assert coordinator.data[TARGET].freshness is Freshness.STALE
    assert not coordinator._update_lock.locked()


async def test_hanging_put_is_never_sent_again(hass, deadlines):
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    original = cloud.put

    async def put(gateway, path, value):
        await original(gateway, path, value)
        await deadlines.hang(TRANSACTION_SECONDS)

    coordinator.client.put_resource_value.side_effect = put
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_set_temperature(temperature=20.5)
    assert error.value.translation_key == "write_not_confirmed"
    assert isinstance(error.value.__cause__, WriteDeadlineExceeded)
    assert cloud.puts == [(TARGET, 20.5)]
    assert not coordinator._update_lock.locked()
    # The next command starts normally and is not refused as pending.
    coordinator.client.put_resource_value.side_effect = original
    coordinator.data[TARGET] = replace(
        coordinator.data[TARGET],
        resource=cloud.state[TARGET],
        available=True,
        freshness=Freshness.FRESH,
    )
    await entity.async_set_temperature(temperature=21.0)
    assert cloud.puts[-1] == (TARGET, 21.0)


async def test_a_quick_write_is_not_affected(hass):
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    with patch.object(
        coordinator_module,
        "WRITE_TRANSACTION_DEADLINE",
        coordinator_module.timedelta(seconds=5),
    ):
        await entity.async_set_temperature(temperature=20.5)
    assert cloud.puts == [(TARGET, 20.5)]
    assert coordinator.data[TARGET].freshness is Freshness.FRESH


async def test_rrc_operation_stops_and_counts_the_send_unconfirmed(
    environment, deadlines
):
    coordinator, client, _ = environment
    wire_rrc(environment)
    original = client.get_resource.side_effect

    async def get(gateway, path):
        if client.put_resource_value.await_count:
            await deadlines.hang(TRANSACTION_SECONDS)
        return await original(gateway, path)

    client.get_resource.side_effect = get
    # Any write error, then its kind: a stop after the PUT taken for one
    # before it (WriteBusy) fails as an assertion (RV-FIX-TH K2).
    with pytest.raises(WriteError) as error:
        await coordinator.async_select_rrc_program(SELECTION, 7)
    assert isinstance(error.value, WriteDeadlineExceeded), repr(error.value)
    assert client.put_resource_value.await_count == 1
    assert coordinator.data[SELECTION].freshness is Freshness.STALE
    stats = coordinator.rrc_write_stats.snapshot("core")
    assert stats["writes_sent"] == 1 and stats["writes_unconfirmed"] == 1
    assert not coordinator._update_lock.locked()


async def test_legacy_holiday_has_the_longer_deadline(environment):
    coordinator, client, _ = environment
    state = wire_holidays(environment)
    original = client.get_resource.side_effect

    async def slow(gateway, path):
        await asyncio.sleep(0.002)
        return await original(gateway, path)

    client.get_resource.side_effect = slow
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        assigned_to=("hc2",),
    )
    with patch.object(
        coordinator_module,
        "WRITE_TRANSACTION_DEADLINE",
        coordinator_module.timedelta(seconds=0.001),
    ):
        await coordinator.async_create_holiday(values)
    assert icom_write_values(coordinator.resources, FREE) == values


async def test_legacy_holiday_at_its_deadline_is_not_current(environment, deadlines):
    coordinator, client, _ = environment
    state = wire_holidays(environment)
    original = client.get_resource.side_effect

    async def get(gateway, path):
        if client.put_resource_value.await_count:
            await deadlines.hang(HOLIDAY_SECONDS)
        return await original(gateway, path)

    client.get_resource.side_effect = get
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        dhw_mode="LOW",
        assigned_to=("hc2",),
    )
    with pytest.raises(WriteError) as error:
        await coordinator.async_create_holiday(values)
    assert isinstance(error.value, WriteDeadlineExceeded), repr(error.value)
    assert client.put_resource_value.await_count == 1
    assert coordinator.data[f"{FREE}/startStop"].freshness is Freshness.STALE
    assert not coordinator._update_lock.locked()


async def test_other_errors_and_outside_cancellation_pass_unchanged(environment):
    coordinator, _client, _ = environment
    with pytest.raises(WriteValidationError):
        async with coordinator._write_transaction():
            raise WriteValidationError("refused")
    with pytest.raises(TimeoutError):
        async with coordinator._write_transaction():
            raise TimeoutError
    started = asyncio.Event()

    async def hold() -> None:
        async with coordinator._write_transaction():
            started.set()
            await _hang()

    task = asyncio.create_task(hold())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not coordinator._update_lock.locked()


async def test_holiday_list_at_its_deadline_is_read_with_the_next_cycle(
    hass, window_clock, deadlines
):
    """The deadline ends the change while its request hangs: the list is
    read with the next cycle. X131: the window clock stands still and the
    deadline ends only once the request is on its way, so a slow test
    machine cannot end the change before its request."""
    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )
    from custom_components.bosch_buderus_heating.holiday_writes import (
        HolidayWriteService,
    )
    from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
    from tests.test_calendar import _coordinator, _uid, _writable_holiday_resources

    coordinator = _coordinator(hass, _writable_holiday_resources())
    client = coordinator.client
    coordinator._holiday_write_service = HolidayWriteService(client, sleep=AsyncMock())
    client.get_resource.return_value = coordinator.data[HOLIDAY_LIST_PATH].resource

    async def hang_past_the_deadline(*_args: object, **_kwargs: object) -> None:
        window_clock.now += coordinator_module.HOLIDAY_WRITE_DEADLINE.total_seconds()
        deadlines.expire(HOLIDAY_SECONDS)
        await _hang()

    client.delete_holiday_period.side_effect = hang_past_the_deadline
    entity = BoschBuderusHolidayCalendar(coordinator)
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_delete_event(_uid(entity))
    assert isinstance(error.value.__cause__, WriteDeadlineExceeded)
    client.delete_holiday_period.assert_awaited_once()
    assert HOLIDAY_LIST_PATH in coordinator._urgent_reads
    assert not coordinator._update_lock.locked()


# D25: the time left is checked before the request.


class _Clock:
    """The loop time the send window sees; a slow read moves it on."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def window_clock():
    clock = _Clock()
    with (
        patch.object(write_window, "_now", clock),
        patch.object(write_window, "send_budget", REAL_BUDGET),
    ):
        yield clock


class _Deadlines:
    """The deadline of the coordinator's write transaction; a test ends it
    at the step it chooses instead of after some real time, and checks the
    length the coordinator gave it (RV-FIX-TH K1)."""

    def __init__(self) -> None:
        self.scopes: list[asyncio.Timeout] = []
        self.delays: list[float | None] = []

    def __call__(self, delay: float | None) -> asyncio.Timeout:
        scope = REAL_TIMEOUT(delay)
        self.scopes.append(scope)
        self.delays.append(delay)
        return scope

    def expire(self, seconds: float) -> None:
        """End the one deadline now; it was set to ``seconds``."""
        assert len(self.scopes) == 1, f"one deadline expected: {self.scopes}"
        assert self.delays == [seconds], (
            f"a deadline of {seconds:g} s expected: {self.delays}"
        )
        (scope,) = self.scopes
        scope.reschedule(asyncio.get_running_loop().time())

    async def hang(self, seconds: float) -> None:
        """A request that hangs past the deadline of ``seconds``: the
        deadline ends now, once the request is on its way (FIX-TH
        Laststabilität: a short deadline in real time ended the change
        before its PUT on a loaded machine)."""
        self.expire(seconds)
        await _hang()


@pytest.fixture
def deadlines() -> Iterator[_Deadlines]:
    """X131: only the coordinator gets the recording deadline."""
    recorded = _Deadlines()
    with patch.object(
        coordinator_module,
        "asyncio",
        SimpleNamespace(**{**vars(asyncio), "timeout": recorded}),
    ):
        yield recorded


def test_the_send_window_refuses_before_and_stops_after_a_request(window_clock):
    with write_window.send_window(60.0) as window:
        write_window.ensure_send_window(3.5)
        assert window.sent
        window_clock.now += 27.0
        # 33 s left, 30 s request and 3.5 s read-back needed: nothing more.
        with pytest.raises(WriteDeadlineExceeded):
            write_window.ensure_send_window(3.5)
    with write_window.send_window(60.0) as window:
        window_clock.now += 26.6
        with pytest.raises(WriteBusy):
            write_window.ensure_send_window(3.5)
        assert not window.sent
    # Outside a write transaction nothing is checked.
    write_window.ensure_send_window(1000.0)


@pytest.mark.parametrize(("slow", "sent"), [(45.0, False), (20.0, True)])
async def test_a_slow_check_before_a_write_sends_nothing(
    hass, window_clock, slow, sent
):
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    original = cloud.bulk

    async def bulk(gateway, paths, **kwargs):
        if not cloud.puts:
            window_clock.now += slow
        return await original(gateway, paths, **kwargs)

    coordinator.client.get_resources_bulk.side_effect = bulk
    if sent:
        await entity.async_set_temperature(temperature=20.5)
        assert cloud.puts == [(TARGET, 20.5)]
        return
    with pytest.raises(HomeAssistantError) as error:
        await entity.async_set_temperature(temperature=20.5)
    assert error.value.translation_key == "write_busy"
    assert isinstance(error.value.__cause__, WriteBusy)
    assert cloud.puts == []
    # Nothing was sent: the reading stays current.
    assert coordinator.data[TARGET].freshness is Freshness.FRESH
    assert coordinator.data[TARGET].available
    assert not coordinator._update_lock.locked()


async def test_a_write_stopped_before_its_request_keeps_the_reading(hass):
    """The deadline ends the transaction before the PUT went out."""
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    service = coordinator._write_service
    original = service.async_write_number

    async def slow(*args, **kwargs):
        await _hang()  # a slow check inside the service, before its PUT
        return await original(*args, **kwargs)

    with (
        patch.object(service, "async_write_number", side_effect=slow),
        patch.object(coordinator_module, "WRITE_TRANSACTION_DEADLINE", SHORT),
        pytest.raises(HomeAssistantError) as error,
    ):
        await entity.async_set_temperature(temperature=20.5)
    assert error.value.translation_key == "write_busy"
    assert cloud.puts == []
    assert coordinator.data[TARGET].freshness is Freshness.FRESH
    assert coordinator.data[TARGET].available
    assert TARGET not in coordinator._urgent_reads
    assert not coordinator._update_lock.locked()


async def test_a_slow_rrc_preflight_sends_nothing(environment, window_clock):
    coordinator, client, _ = environment
    wire_rrc(environment)
    original = client.get_resource.side_effect

    async def get(gateway, path):
        if not client.put_resource_value.await_count:
            window_clock.now += 45.0
        return await original(gateway, path)

    client.get_resource.side_effect = get
    with pytest.raises(WriteBusy):
        await coordinator.async_select_rrc_program(SELECTION, 7)
    client.put_resource_value.assert_not_awaited()
    assert coordinator.data[SELECTION].freshness is Freshness.FRESH
    stats = coordinator.rrc_write_stats.snapshot("core")
    assert stats["writes_sent"] == 0 and stats["writes_unconfirmed"] == 0
    # No guard is left pending: the next write starts normally.
    client.get_resource.side_effect = original
    await coordinator.async_select_rrc_program(SELECTION, 7)
    assert client.put_resource_value.await_count == 1


async def test_an_rrc_operation_stopped_before_its_request_counts_nothing(
    environment,
):
    """No stale reading and no unconfirmed write without a send."""
    coordinator, client, _ = environment
    wire_rrc(environment)
    original = client.get_resource.side_effect

    async def get(gateway, path):
        if not client.put_resource_value.await_count:
            await _hang()
        return await original(gateway, path)

    client.get_resource.side_effect = get
    with (
        patch.object(coordinator_module, "WRITE_TRANSACTION_DEADLINE", SHORT),
        pytest.raises(WriteBusy),
    ):
        await coordinator.async_select_rrc_program(SELECTION, 7)
    client.put_resource_value.assert_not_awaited()
    assert coordinator.data[SELECTION].freshness is Freshness.FRESH
    stats = coordinator.rrc_write_stats.snapshot("core")
    assert stats["writes_sent"] == 0 and stats["writes_unconfirmed"] == 0
    assert not coordinator._update_lock.locked()


async def test_a_slow_legacy_holiday_check_sends_nothing(environment, window_clock):
    coordinator, client, _ = environment
    state = wire_holidays(environment)
    original = client.get_resource.side_effect

    async def get(gateway, path):
        if not client.put_resource_value.await_count:
            window_clock.now += 160.0
        return await original(gateway, path)

    client.get_resource.side_effect = get
    values = replace(
        icom_write_values(state, FREE),
        start_date="2030-11-01",
        end_date="2030-11-03",
        assigned_to=("hc2",),
    )
    with pytest.raises(WriteBusy):
        await coordinator.async_create_holiday(values)
    client.put_resource_value.assert_not_awaited()
    client.put_icom_holiday_assignments.assert_not_awaited()
    assert not coordinator._update_lock.locked()


@pytest.mark.parametrize("operation", ["create", "delete", "update"])
async def test_a_slow_holiday_check_sends_nothing(hass, window_clock, operation):
    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )
    from custom_components.bosch_buderus_heating.holiday_writes import (
        HolidayWriteService,
    )
    from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
    from tests.test_calendar import _coordinator, _uid, _writable_holiday_resources

    coordinator = _coordinator(hass, _writable_holiday_resources())
    client = coordinator.client
    coordinator._holiday_write_service = HolidayWriteService(client, sleep=AsyncMock())
    listed = coordinator.data[HOLIDAY_LIST_PATH].resource

    async def slow(*_args, **_kwargs):
        window_clock.now += 160.0
        return listed

    client.get_resource.side_effect = slow
    entity = BoschBuderusHolidayCalendar(coordinator)
    with pytest.raises(HomeAssistantError):
        if operation == "create":
            await entity.async_create_event(
                dtstart=datetime(2030, 9, 1).date(),
                dtend=datetime(2030, 9, 8).date(),
                summary="New trip",
            )
        elif operation == "delete":
            await entity.async_delete_event(_uid(entity))
        else:
            event = (await entity.async_get_events(hass, *_span()))[0]
            await entity.async_update_event(
                _uid(entity),
                {"summary": "Away", "dtstart": event.start, "dtend": event.end},
            )
    client.create_holiday_period.assert_not_awaited()
    client.delete_holiday_period.assert_not_awaited()
    client.update_holiday_period.assert_not_awaited()
    assert HOLIDAY_LIST_PATH not in coordinator._urgent_reads
    assert not coordinator._update_lock.locked()


async def test_a_holiday_stopped_before_its_request_is_not_read_again(hass):
    """The deadline ends the holiday change before its request."""
    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )
    from custom_components.bosch_buderus_heating.holiday_writes import (
        HolidayWriteService,
    )
    from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
    from tests.test_calendar import _coordinator, _uid, _writable_holiday_resources

    coordinator = _coordinator(hass, _writable_holiday_resources())
    client = coordinator.client
    coordinator._holiday_write_service = HolidayWriteService(client, sleep=AsyncMock())
    client.get_resource.side_effect = _hang
    entity = BoschBuderusHolidayCalendar(coordinator)
    with (
        patch.object(coordinator_module, "HOLIDAY_WRITE_DEADLINE", SHORT),
        pytest.raises(HomeAssistantError),
    ):
        await entity.async_delete_event(_uid(entity))
    client.delete_holiday_period.assert_not_awaited()
    assert HOLIDAY_LIST_PATH not in coordinator._urgent_reads
    assert not coordinator._update_lock.locked()


def _span():
    from datetime import UTC

    return datetime(2000, 1, 1, tzinfo=UTC), datetime(2100, 1, 1, tzinfo=UTC)


# U-07: a polling cycle lets a waiting write go first between two requests.

POLLED = tuple(f"/system/sensors/temperatures/synthetic{n:02}" for n in range(40))


def _polling_write_plant(hass, *, slow_first=True):
    """A climate whose coordinator polls two batches; the first one hangs
    until released, every request is logged in order."""
    from datetime import UTC

    from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
    from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
    from tests.test_coordinator import _resource

    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    for path in POLLED:
        resource = _resource(path, 1.0)
        coordinator.resources[path] = resource
        coordinator.data[path] = ResourceSnapshot(resource, True, datetime.now(UTC))
        cloud.state[path] = replace(resource, value=2.0)
    coordinator._paths_by_group = {PollGroup.FAST: POLLED}
    log: list[tuple[str, object]] = []
    entered = asyncio.Event()
    release = asyncio.Event()
    if not slow_first:
        release.set()
    bulk, get, put = cloud.bulk, cloud.get, cloud.put

    async def logged_bulk(gateway, paths, **kwargs):
        log.append(("bulk", tuple(paths)))
        if paths[0] == POLLED[0]:
            entered.set()
            await release.wait()
        return await bulk(gateway, paths, **kwargs)

    async def logged_get(gateway, path, **kwargs):
        log.append(("get", path))
        return await get(gateway, path, **kwargs)

    async def logged_put(gateway, path, value):
        log.append(("put", path))
        return await put(gateway, path, value)

    coordinator.client.get_resources_bulk.side_effect = logged_bulk
    coordinator.client.get_resource.side_effect = logged_get
    coordinator.client.put_resource_value.side_effect = logged_put
    return coordinator, entity, cloud, log, entered, release


async def _settle(rounds: int = 20) -> None:
    for _ in range(rounds):
        await asyncio.sleep(0)


async def test_a_write_goes_first_between_two_batches_of_a_cycle(hass):
    coordinator, entity, cloud, log, entered, release = _polling_write_plant(hass)
    cycle = asyncio.create_task(coordinator.async_refresh())
    await entered.wait()
    write = asyncio.create_task(entity.async_set_temperature(temperature=20.5))
    await _settle()
    # The write waits for the batch on its way, nothing of it was sent yet.
    assert coordinator._poll_yield.writes_waiting == 1
    assert cloud.puts == []
    release.set()
    await write
    await cycle
    kinds = [kind for kind, _ in log]
    first, second = (
        index
        for index, (kind, paths) in enumerate(log)
        if kind == "bulk" and paths[0] in POLLED
    )
    # The first batch, then the whole write (its fresh read, one PUT, the
    # read-back), then the rest of the cycle.
    assert first == 0 and second == len(log) - 1
    assert kinds[first + 1 : second].count("put") == 1
    assert ("put", TARGET) in log[first + 1 : second]
    assert ("get", TARGET) in log[log.index(("put", TARGET)) :]
    assert cloud.puts == [(TARGET, 20.5)]
    assert coordinator.last_update_success
    # The cycle read every batch and keeps what the write confirmed.
    assert all(coordinator.data[path].resource.value == 2.0 for path in POLLED)
    assert coordinator.data[TARGET].resource.value == 20.5
    assert coordinator.data[TARGET].freshness is Freshness.FRESH
    assert not coordinator._update_lock.locked()


async def test_a_write_never_waits_for_the_whole_cycle(hass):
    """Five slow batches take longer than the write may wait for the lock;
    the write waits for one batch only and is never reported busy. One batch
    takes 0.3 s, the write may wait 1 s and the five batches take 1.5 s, so
    a busy test machine keeps both margins."""
    coordinator, entity, cloud, log, _entered, _release = _polling_write_plant(
        hass, slow_first=False
    )
    bulk = coordinator.client.get_resources_bulk.side_effect
    started = asyncio.Event()

    async def slow(gateway, paths, **kwargs):
        if paths[0] in POLLED:
            started.set()
            await asyncio.sleep(0.3)
        return await bulk(gateway, paths, **kwargs)

    coordinator.client.get_resources_bulk.side_effect = slow
    with (
        patch.object(
            coordinator, "_read_plan", replace(coordinator.read_plan, max_batch=8)
        ),
        patch.object(
            coordinator_module,
            "WRITE_LOCK_TIMEOUT",
            coordinator_module.timedelta(seconds=1.0),
        ),
    ):
        cycle = asyncio.create_task(coordinator.async_refresh())
        await started.wait()
        await entity.async_set_temperature(temperature=20.5)
        await cycle
    assert cloud.puts == [(TARGET, 20.5)]
    batches = [paths for kind, paths in log if kind == "bulk" and paths[0] in POLLED]
    assert len(batches) == 5
    assert coordinator.data[TARGET].resource.value == 20.5


async def test_a_refresh_asked_for_during_a_cycle_leaves_the_gap_to_writes(hass):
    """A refresh asked for while a cycle runs (the read soon after a
    confirmed change) starts only after that cycle: Home Assistant runs the
    refreshes of a coordinator one after the other. In the gap of a cycle
    only writes go first, and a write that comes during the second cycle
    still waits for one batch only, not for the rest of that cycle."""
    coordinator, entity, cloud, log, entered, release = _polling_write_plant(hass)
    bulk = coordinator.client.get_resources_bulk.side_effect
    later: list[asyncio.Task] = []

    async def bulk_with_a_later_write(gateway, paths, **kwargs):
        if paths[0] == POLLED[0] and len(later) == 0 and release.is_set():
            # The first batch of the second cycle: another change comes.
            later.append(
                asyncio.create_task(entity.async_set_temperature(temperature=21.0))
            )
            await _settle()
        return await bulk(gateway, paths, **kwargs)

    coordinator.client.get_resources_bulk.side_effect = bulk_with_a_later_write
    locked = coordinator._async_update_data_locked

    async def always_due():
        # The second refresh reads every reading again, like a cycle due
        # right after the first one.
        coordinator._next_update.clear()
        return await locked()

    coordinator._async_update_data_locked = always_due
    first = asyncio.create_task(coordinator.async_refresh())
    await entered.wait()
    second = asyncio.create_task(coordinator.async_refresh())
    await _settle()
    write = asyncio.create_task(entity.async_set_temperature(temperature=20.5))
    await _settle()
    release.set()
    await write
    await asyncio.gather(first, second)
    assert len(later) == 1
    await later[0]
    assert cloud.puts == [(TARGET, 20.5), (TARGET, 21.0)]
    batches = [
        index
        for index, (kind, paths) in enumerate(log)
        if kind == "bulk" and paths[0] in POLLED
    ]
    # Both cycles read both batches; each change went out right after the
    # batch on its way, the later one before the last batch of the second
    # cycle.
    assert len(batches) == 4
    puts = [index for index, (kind, _paths) in enumerate(log) if kind == "put"]
    assert batches[0] < puts[0] < batches[1]
    assert batches[2] < puts[1] < batches[3]
    assert coordinator.data[TARGET].resource.value == 21.0
    assert not coordinator._update_lock.locked()


async def test_a_reading_requested_before_a_write_is_not_published_over_it(hass):
    """The write runs before the cycle reads a failed item of a batch again;
    the batch's older reading of the written setting is not shown."""
    from custom_components.bosch_buderus_heating.pointt import BatchItemResult
    from custom_components.bosch_buderus_heating.resource_catalog import PollGroup

    coordinator, entity, cloud, log, _entered, _release = _polling_write_plant(
        hass, slow_first=False
    )
    coordinator._paths_by_group = {PollGroup.FAST: (TARGET, POLLED[0])}
    old = cloud.state[TARGET]
    in_flight = asyncio.Event()
    answer = asyncio.Event()

    async def bulk(gateway, paths, **kwargs):
        log.append(("bulk", tuple(paths)))
        if POLLED[0] in paths:
            in_flight.set()
            await answer.wait()
            # The setting answers (old value), the other item with a 5xx.
            return (
                BatchItemResult(gateway, TARGET, 200, resource=old),
                BatchItemResult(gateway, POLLED[0], 500),
            )
        return await cloud.bulk(gateway, paths, **kwargs)

    coordinator.client.get_resources_bulk.side_effect = bulk
    cycle = asyncio.create_task(coordinator.async_refresh())
    await in_flight.wait()
    write = asyncio.create_task(entity.async_set_temperature(temperature=20.5))
    await _settle()
    answer.set()
    await write
    await cycle
    assert cloud.puts == [(TARGET, 20.5)]
    # The write ran between the batch and the single read of its failed item.
    single = log.index(("get", POLLED[0]))
    assert log.index(("put", TARGET)) < single
    # The batch answered 19 before the write; the write's 20.5 stays.
    assert coordinator.data[TARGET].resource.value == 20.5
    assert coordinator.data[TARGET].freshness is Freshness.FRESH
    assert coordinator.resources[TARGET].value == 20.5
    assert coordinator.data[POLLED[0]].resource.value == 2.0


async def test_without_a_waiting_write_the_cycle_is_unchanged(hass):
    coordinator, _entity, _cloud, log, _entered, _release = _polling_write_plant(
        hass, slow_first=False
    )
    await coordinator.async_refresh()
    assert log == [("bulk", POLLED[:30]), ("bulk", POLLED[30:])]
    assert coordinator._cycle_writes.turns == 0


async def test_a_cycle_cancelled_while_it_gives_way_releases_nothing(hass):
    coordinator, _entity, _cloud, _log, entered, release = _polling_write_plant(hass)
    cycle = asyncio.create_task(coordinator.async_refresh())
    await entered.wait()
    hold = asyncio.Event()

    async def held_write():
        async with coordinator._write_transaction():
            hold.set()
            await asyncio.sleep(0.05)

    write = asyncio.create_task(held_write())
    await _settle()
    release.set()
    await hold.wait()
    # The write holds the lock now; the cycle waits for it and is stopped.
    cycle.cancel()
    await asyncio.gather(cycle, return_exceptions=True)
    await write
    assert not coordinator._update_lock.locked()
    # The next transaction gets the lock at once.
    async with coordinator._write_transaction():
        assert coordinator._update_lock.locked()
    assert not coordinator._update_lock.locked()


def test_the_write_lock_outlasts_one_read() -> None:
    from custom_components.bosch_buderus_heating.pointt.const import (
        READ_TOTAL_TIMEOUT,
    )

    assert coordinator_module.WRITE_LOCK_TIMEOUT.total_seconds() > READ_TOTAL_TIMEOUT
    assert (
        coordinator_module.WRITE_LOCK_TIMEOUT
        > coordinator_module.WRITE_TRANSACTION_DEADLINE
    )


async def test_the_time_of_a_write_does_not_count_against_the_cycle_budget(hass):
    from tests.test_poll_cycle_limits import Clock

    coordinator, entity, cloud, log, entered, release = _polling_write_plant(hass)
    clock = Clock()
    put = coordinator.client.put_resource_value.side_effect

    async def slow_put(gateway, path, value):
        # The write takes most of a minute on a slow cloud.
        clock.now += 55.0
        return await put(gateway, path, value)

    coordinator.client.put_resource_value.side_effect = slow_put
    with patch.object(coordinator_module, "monotonic", clock):
        cycle = asyncio.create_task(coordinator.async_refresh())
        await entered.wait()
        write = asyncio.create_task(entity.async_set_temperature(temperature=20.5))
        await _settle()
        release.set()
        await write
        await cycle
    assert cloud.puts == [(TARGET, 20.5)]
    # The cycle read its second batch after the write: not over budget.
    assert [paths for kind, paths in log if kind == "bulk" and paths[0] in POLLED] == [
        POLLED[:30],
        POLLED[30:],
    ]
    assert coordinator._cycles_over_budget == 0


async def test_a_read_a_write_asks_for_while_the_cycle_waits_stays_due(hass):
    """A write that wants a reading soon (an unconfirmed room controller
    change) keeps that wish, even if the cycle read the path before it."""
    coordinator, _entity, _cloud, _log, entered, release = _polling_write_plant(hass)
    cycle = asyncio.create_task(coordinator.async_refresh())
    await entered.wait()

    async def write_wanting_a_read():
        async with coordinator._write_transaction():
            coordinator._read_soon_after_write(POLLED[0])

    write = asyncio.create_task(write_wanting_a_read())
    await _settle()
    release.set()
    await write
    await cycle
    assert POLLED[0] in coordinator._urgent_reads


async def test_requests_of_a_write_get_the_write_timeout() -> None:
    """P03.1: the reads of a write transaction (fresh reads, read-backs) get
    the write limit and at most the time left."""
    from custom_components.bosch_buderus_heating.pointt import transport

    assert transport.request_timeout("GET", "gateways/g/resource/x").total == 60.0
    with write_window.send_window(45.0):
        assert transport.request_timeout("GET", "gateways/g/resource/x").total == 30.0
    with write_window.send_window(12.0):
        assert transport.request_timeout("POST", "bulk").total <= 12.0
    assert transport.request_timeout("POST", "bulk").total == 60.0


async def test_a_reading_closed_in_another_task_is_harmless() -> None:
    """U-07: the hook of a cycle that ended elsewhere is only cleared."""
    from custom_components.bosch_buderus_heating.pointt import transport
    from custom_components.bosch_buderus_heating.poll_yield import PollYield

    yielder = PollYield(asyncio.Lock())

    async def hook() -> None:
        return None

    async def cycle() -> None:
        yielder.open_reading(hook)

    await asyncio.create_task(cycle())
    yielder.close_reading()
    assert not yielder.may_give_way()
    assert transport._BETWEEN_ATTEMPTS.get() is None
