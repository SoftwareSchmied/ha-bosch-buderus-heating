"""P16.4: the error list of a local iCom gateway as a second fault source.

The iCom list has the cloud's form (text numbers, the flag `act` and the
time `t`); it is passed on as it is, so the same fault from both sources is
one fault and a history entry stays history. The real cycles run against the
simulated gateway (real HTTP and encryption).
"""

from contextlib import suppress
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch_buderus_heating import faults as faults_module
from custom_components.bosch_buderus_heating.faults import (
    FAULT_SOURCE_GONE_AFTER,
    FaultEventType,
    FaultFamily,
    FaultTracker,
    local_fault_resource,
)
from custom_components.bosch_buderus_heating.icom_plan import (
    FAULT_PATH,
    IcomFaultList,
    fault_list,
    readings,
)
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    NOT_FOUND_RETRY,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import BatchItemResult, Resource
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RateLimited,
    RequestTimeout,
    ResourceError,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import flush_store
from tests.test_cloud_polling_plan import TICK, Clock, Cloud, _patched, _plant
from tests.test_fault_sources import HEAT_SOURCE, DiscoveryCloud
from tests.test_icom_source import build, fast, gateway, source, state, until
from tests.test_notification_notices import _shown, bell

__all__ = ("bell", "fast", "gateway")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
NOW = datetime(2026, 11, 25, 3, 0, tzinfo=UTC)
ACTIVE = {
    "cat": "1",
    "act": "A",
    "dcd": "A11",
    "ccd": "1010",
    "orig": "1",
    "t": "2026-11-24T21:10:00",
    "dlv": "8",
    "fc": "4",
}
HISTORY = {**ACTIVE, "act": "H", "dcd": "EA", "ccd": "227"}
# The entry of ACTIVE once it has ended: the same fault, marked as history.
ENDED = {**ACTIVE, "act": "H"}


def observation(*entries):
    return SimpleNamespace(
        request=request_for_path(FAULT_PATH),
        data=fault_list({"id": FAULT_PATH, "values": list(entries)}),
    )


def tracker(hass):
    item = FaultTracker(hass, "entry", "gateway", family=FaultFamily.ICOM)
    item._clock = lambda: 0.0
    return item


# ------------------------------------------------------------- the form


def test_the_list_keeps_every_field_of_an_entry_as_the_gateway_sends_it():
    document = {
        "id": FAULT_PATH,
        "type": "errorList",
        "values": [
            {**ACTIVE, "extra": "x", "nested": {"a": 1}, "fc": True},
            "not an entry",
        ],
    }
    found = fault_list(document)
    assert isinstance(found, IcomFaultList)
    first, second = found.entries
    # Unknown fields and a value that is no text or number are left out.
    assert first == {key: value for key, value in ACTIVE.items() if key != "fc"}
    # An unusable entry stays as an empty one: the list counts as incomplete.
    assert second == {}
    assert fault_list({"id": FAULT_PATH}) is None
    assert fault_list(["x"]) is None


def test_the_local_list_has_the_cloud_form_with_flag_and_time():
    resource = local_fault_resource(observation(ACTIVE, HISTORY))
    assert resource == Resource(
        FAULT_PATH, values=(dict(ACTIVE), dict(HISTORY)), has_values=True
    )
    # Another path never becomes an error list.
    other = SimpleNamespace(
        request=SimpleNamespace(path="/system/info"), data=IcomFaultList(())
    )
    assert local_fault_resource(other) is None


def test_the_same_fault_from_cloud_and_gateway_is_one_fault(hass):
    faults = tracker(hass)
    events = []
    faults.async_add_listener(events.append)
    cloud = Resource(FAULT_PATH, values=(dict(ACTIVE),), has_values=True)
    faults.process_resources({FAULT_PATH: cloud}, observed_at=NOW)
    faults.process_local(
        local_fault_resource(observation(ACTIVE)),
        reading=1.0,
        ready=True,
        interval=120,
        observed_at=NOW + timedelta(minutes=1),
    )
    assert len(faults.active) == 1 and events == []
    # An empty local list alone does not end it while the cloud reports it.
    for reading in (2.0, 3.0, 4.0):
        faults.process_local(
            local_fault_resource(observation()),
            reading=reading,
            ready=True,
            interval=120,
            observed_at=NOW + timedelta(minutes=reading),
        )
    assert len(faults.active) == 1


def test_a_history_entry_is_listed_but_never_active(hass):
    faults = tracker(hass)
    faults.local_authority = True
    faults.process_local(
        local_fault_resource(observation(ACTIVE, HISTORY)),
        reading=1.0,
        ready=True,
        interval=120,
        observed_at=NOW,
    )
    assert [item.code for item in faults.active] == ["1010"]
    assert [item.code for item in faults.history] == ["227"]


def test_the_plan_reads_the_error_list_once():
    paths = [request.path for request in readings(("hc1",), (), ()).requests]
    assert paths.count(FAULT_PATH) == 1


def test_an_answer_of_another_path_is_no_error_list():
    from custom_components.bosch_buderus_heating.icom_source import (
        _fault_observation,
    )

    with pytest.raises(ValueError):
        _fault_observation(
            request_for_path(FAULT_PATH), {"id": "/system", "values": []}, None
        )


# ---------------------------------------------------------- real cycles


async def test_the_gateway_s_list_reaches_the_fault_tracking_without_a_cloud(
    hass, gateway, fast
):
    gateway.documents[FAULT_PATH] = {
        "id": FAULT_PATH,
        "type": "errorList",
        "values": [ACTIVE, HISTORY],
    }
    p = build(hass, gateway)
    p.runtime.start()
    try:
        selection = LocalSelection(p.runtime, p.target)
        await until(hass, lambda: selection.fault_reading()[1] is not None)
        record = source(p)._records[FAULT_PATH]
        assert record.problem is None
        ready, reading, _interval = selection.fault_reading()
        assert ready
        # Without a cloud the local list decides: the active entry appears,
        # the history entry is listed only.
        faults = tracker(hass)
        faults.local_authority = True
        faults.process_local(
            local_fault_resource(reading),
            reading=reading.observed_monotonic,
            ready=ready,
            interval=120,
        )
        assert [item.code for item in faults.active] == ["1010"]
        assert [item.code for item in faults.history] == ["227"]
        # Published as the view of a fault list.
        assert any(view.request.path == FAULT_PATH for view in state(p).fault_views)
    finally:
        await p.runtime.close()


async def test_a_gateway_without_the_list_is_asked_again_after_a_week(
    hass, gateway, fast
):
    gateway.path_status[FAULT_PATH] = 404
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and FAULT_PATH in source(p)._records
                and source(p)._records[FAULT_PATH].absent
            ),
        )
        record = source(p)._records[FAULT_PATH]
        assert record.observation is None and record.problem == "not_found"
        assert record.due == pytest.approx(record.last_attempt + NOT_FOUND_RETRY)
        assert gateway.count(FAULT_PATH) == 1
    finally:
        await p.runtime.close()


async def test_an_unusable_list_fails_alone(hass, gateway, fast):
    gateway.documents[FAULT_PATH] = {"id": FAULT_PATH, "type": "errorList"}
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and FAULT_PATH in source(p)._records
                and source(p)._records[FAULT_PATH].problem is not None
            ),
        )
        assert source(p)._records[FAULT_PATH].problem == "local_decode_failed"
        assert LocalSelection(p.runtime, p.target).fault_reading()[1] is None
    finally:
        await p.runtime.close()


# -------------------------------------- current and history on the local list


class Sources:
    """The faults of one iCom gateway, fed by the cloud and the local list."""

    def __init__(self, hass, *, cloud=True):
        self.tracker = tracker(hass)
        self.tracker.local_authority = not cloud
        self.events = []
        self.tracker.async_add_listener(self.events.append)
        self.minute = 0
        self.reading = 0.0

    def _when(self):
        self.minute += 1
        return NOW + timedelta(minutes=self.minute)

    def local(self, *entries):
        self.reading += 1.0
        return self.tracker.process_local(
            local_fault_resource(observation(*entries)),
            reading=self.reading,
            ready=True,
            interval=120,
            observed_at=self._when(),
        )

    def cloud(self, *entries):
        resource = Resource(
            FAULT_PATH, values=tuple(dict(entry) for entry in entries), has_values=True
        )
        return self.tracker.process_resources(
            {FAULT_PATH: resource}, observed_at=self._when()
        )

    def kinds(self):
        return [event.event_type.value for event in self.events]

    def codes(self):
        """Codes of the current entries, the history and the faults that
        turn on System fault."""
        faults = self.tracker
        return (
            [item.code for item in faults.active],
            [item.code for item in faults.history],
            [item.code for item in faults.active_faults],
        )


def no_account(hass, *entries):
    """Set up without a cloud account: the local list decides from the start."""
    steps = Sources(hass, cloud=False)
    steps.local(*entries)  # the first complete list is the baseline
    return steps


def cloud_outage(hass, *entries):
    """The cloud reported the faults, then the view without it took over."""
    steps = Sources(hass)
    steps.cloud(*entries)
    steps.local(*entries)
    # As the plant view does when the cloud is gone (local list decides).
    ManagedPointTCoordinator._hold(
        SimpleNamespace(faults=steps.tracker, local_retained=False)
    )
    return steps


async def restarted(hass, steps, *, cloud=True):
    """The same gateway after a Home Assistant restart, from what it saved."""
    await flush_store(steps.tracker._store)
    again = Sources(hass, cloud=cloud)
    await again.tracker.async_load()
    return again


WITHOUT_CLOUD = pytest.mark.parametrize("start", [no_account, cloud_outage])


@WITHOUT_CLOUD
def test_without_the_cloud_an_entry_that_turns_history_ends_once(hass, start):
    steps = start(hass, ACTIVE)
    assert steps.codes() == (["1010"], [], ["1010"])
    for _ in range(3):
        steps.local(ENDED)
    assert steps.kinds() == ["resolved"]
    assert steps.events[0].fault.history
    assert steps.codes() == ([], ["1010"], [])
    assert steps.tracker.current_state_confirmed


@WITHOUT_CLOUD
def test_without_the_cloud_a_recurring_fault_appears_again(hass, start):
    steps = start(hass, ENDED)
    assert steps.codes() == ([], ["1010"], [])
    for _ in range(2):
        steps.local(ENDED, ACTIVE)
    assert steps.kinds() == ["appeared"]
    assert not steps.events[0].fault.history
    assert steps.codes() == (["1010"], [], ["1010"])


@WITHOUT_CLOUD
def test_without_the_cloud_a_new_history_entry_raises_no_event(hass, start):
    steps = start(hass)
    for _ in range(2):
        steps.local(ENDED)
    assert steps.kinds() == []
    assert steps.codes() == ([], ["1010"], [])


def test_with_the_cloud_an_entry_is_current_while_one_source_reports_it(hass):
    """Cloud and local list read in turn and disagree for a while: no event
    goes back and forth, each change is announced once."""
    steps = Sources(hass)
    steps.cloud(ACTIVE)
    steps.local(ACTIVE)
    # Last seen by the latest reading, whichever source it came from.
    assert steps.tracker.active[0].last_seen_at == NOW + timedelta(minutes=2)
    # The local list reports the end first; the cloud still reports it.
    for _ in range(3):
        steps.local(ENDED)
        steps.cloud(ACTIVE)
    assert steps.kinds() == []
    assert steps.codes() == (["1010"], [], ["1010"])
    steps.cloud(ENDED)
    assert steps.kinds() == ["resolved"]
    for _ in range(3):
        steps.local(ENDED)
        steps.cloud(ENDED)
    assert steps.kinds() == ["resolved"]
    assert steps.codes() == ([], ["1010"], [])
    # It recurs, first on the local list; the cloud still lists it as ended.
    steps.local(ENDED, ACTIVE)
    for _ in range(3):
        steps.cloud(ENDED)
        steps.local(ENDED, ACTIVE)
    assert steps.kinds() == ["resolved", "appeared"]
    assert steps.codes() == (["1010"], [], ["1010"])
    # Both report the end: it ends once.
    steps.cloud(ENDED)
    steps.local(ENDED)
    steps.cloud(ENDED)
    assert steps.kinds() == ["resolved", "appeared", "resolved"]
    # It recurs, first in the cloud; the local list still lists it as ended.
    steps.cloud(ACTIVE)
    for _ in range(2):
        steps.local(ENDED)
        steps.cloud(ACTIVE)
    assert steps.kinds() == ["resolved", "appeared", "resolved", "appeared"]
    assert steps.codes() == (["1010"], [], ["1010"])


def test_with_the_cloud_a_new_history_entry_raises_no_event(hass):
    steps = Sources(hass)
    steps.cloud(ACTIVE)
    steps.local(ACTIVE)
    steps.local(ACTIVE, HISTORY)  # the local list reports it first
    steps.cloud(ACTIVE, HISTORY)
    steps.local(ACTIVE, HISTORY)
    assert steps.kinds() == []
    assert steps.codes() == (["1010"], ["227"], ["1010"])


def test_a_silent_local_list_no_longer_keeps_an_entry_current(hass):
    steps = Sources(hass)
    steps.tracker._clock = lambda: steps.minute * 60.0
    steps.cloud(ACTIVE)
    steps.local(ACTIVE)
    steps.minute += 30  # no new local reading for longer than its maximum age
    steps.cloud(ENDED)
    assert steps.kinds() == ["resolved"]
    assert steps.codes() == ([], ["1010"], [])


def test_an_entry_the_cloud_no_longer_lists_follows_the_local_list(hass):
    steps = Sources(hass)
    steps.cloud(ACTIVE)
    steps.local(ACTIVE)
    steps.cloud()  # a complete cloud list without it
    steps.local(ENDED)
    assert steps.kinds() == ["resolved"]
    assert steps.codes() == ([], ["1010"], [])


def test_a_partial_cloud_read_keeps_what_the_cloud_reported_before(hass):
    """The cloud reported the end; a later read misses that source. The local
    list's end then agrees with the cloud's last report."""
    steps = Sources(hass)
    device = Resource("/devices/device3/errors", values=(), has_values=True)

    def cloud(*resources):
        return steps.tracker.process_resources(
            {resource.path: resource for resource in resources},
            observed_at=steps._when(),
        )

    def listing(*entries):
        return Resource(FAULT_PATH, values=tuple(map(dict, entries)), has_values=True)

    cloud(listing(ACTIVE), device)
    steps.local(ACTIVE)
    cloud(listing(ENDED), device)
    assert steps.kinds() == []  # the local list still reports it as current
    cloud(device)  # the error list is missing from this read
    assert not steps.tracker.current_state_confirmed
    steps.local(ENDED)
    assert steps.kinds() == ["resolved"]
    # Without a local list, the cloud's own end counts on a partial read too.
    cloud(listing(ACTIVE), device)
    assert steps.kinds() == ["resolved", "appeared"]
    steps.tracker.detach_local()
    cloud(listing(ENDED))
    assert steps.kinds() == ["resolved", "appeared", "resolved"]


async def test_after_a_restart_without_the_cloud_the_history_flag_continues(hass):
    first = no_account(hass, ACTIVE)
    await flush_store(first.tracker._store)  # the baseline is saved
    first.local(ENDED)
    assert first.kinds() == ["resolved"]
    second = await restarted(hass, first, cloud=False)
    assert second.codes() == ([], ["1010"], [])
    second.local(ENDED)
    second.local(ENDED)
    assert second.kinds() == []
    second.local(ENDED, ACTIVE)
    assert second.kinds() == ["appeared"]
    third = await restarted(hass, second, cloud=False)
    assert third.codes() == (["1010"], [], ["1010"])
    third.local(ENDED, ACTIVE)
    assert third.kinds() == []
    third.local(ENDED)
    assert third.kinds() == ["resolved"]


async def test_after_a_restart_the_local_list_waits_for_the_cloud(hass):
    """The cloud still reported the fault before the restart: the local list
    alone does not end it before the cloud has answered again."""
    first = Sources(hass)
    first.cloud(ACTIVE)
    first.local(ACTIVE)
    first.local(ENDED)
    assert first.kinds() == []
    second = await restarted(hass, first)
    second.local(ENDED)  # before the cloud's first read
    assert second.kinds() == []
    assert second.codes() == (["1010"], [], ["1010"])
    second.cloud(ACTIVE)
    second.local(ENDED)
    assert second.kinds() == []
    second.cloud(ENDED)
    second.local(ENDED)
    second.cloud(ENDED)
    assert second.kinds() == ["resolved"]
    assert second.codes() == ([], ["1010"], [])
    # Restarted again: the history entry stays history, before and after the
    # cloud's first read.
    third = await restarted(hass, second)
    assert third.codes() == ([], ["1010"], [])
    third.local(ENDED)
    third.cloud(ENDED)
    third.local(ENDED)
    assert third.kinds() == []
    assert third.codes() == ([], ["1010"], [])


async def test_without_the_cloud_the_bell_follows_the_history_flag(hass, bell):
    entry, coordinator, manager = await bell(notices=None)
    faults = coordinator.faults
    faults.family = FaultFamily.ICOM
    faults.local_authority = True
    faults._clock = lambda: 0.0
    events = []
    faults.async_add_listener(events.append)
    await manager.async_start()

    def feed(reading, *entries):
        faults.process_local(
            local_fault_resource(observation(*entries)),
            reading=float(reading),
            ready=True,
            interval=120,
            observed_at=NOW + timedelta(minutes=reading),
        )

    feed(1)  # the baseline: no faults
    feed(2, ENDED)
    await hass.async_block_till_done()
    assert _shown(hass, entry) is None
    feed(3, ENDED, ACTIVE)
    await hass.async_block_till_done()
    assert "Active faults: 1" in _shown(hass, entry)["message"]
    feed(4, ENDED)
    await hass.async_block_till_done()
    message = _shown(hass, entry)["message"]
    assert "Active faults: 1" not in message
    assert "1010" in message
    assert [event.event_type for event in events] == [
        FaultEventType.APPEARED,
        FaultEventType.RESOLVED,
    ]


async def test_the_gateway_s_history_flag_reaches_the_faults_in_real_cycles(
    hass, gateway, fast
):
    """The simulated gateway's list changes; each new reading goes through
    the coordinator's local fault hook."""
    p = build(hass, gateway)
    p.runtime.start()
    try:
        selection = LocalSelection(p.runtime, p.target)
        faults = tracker(hass)
        faults.local_authority = True
        events = []
        faults.async_add_listener(events.append)
        view = SimpleNamespace(faults=faults)

        async def gateway_lists(*entries):
            gateway.documents[FAULT_PATH] = {
                "id": FAULT_PATH,
                "type": "errorList",
                "values": list(entries),
            }

            def arrived():
                reading = selection.fault_reading()[1]
                return reading is not None and reading.data.entries == entries

            await until(hass, arrived)
            ManagedPointTCoordinator._local_faults_updated(view, selection)
            return [event.event_type.value for event in events]

        assert await gateway_lists(ACTIVE) == []
        assert [item.code for item in faults.active] == ["1010"]
        assert await gateway_lists(ENDED) == ["resolved"]
        assert not faults.active and not faults.active_faults
        assert await gateway_lists(ENDED, ACTIVE) == ["resolved", "appeared"]
        assert await gateway_lists(ENDED, ACTIVE, HISTORY) == ["resolved", "appeared"]
        assert [item.code for item in faults.active] == ["1010"]
        assert [item.code for item in faults.history] == ["227"]
    finally:
        await p.runtime.close()


async def test_during_a_cloud_outage_the_local_history_flag_waits_for_the_cloud(
    hass,
):
    """Real cloud cycles. While the cloud does not answer, the local list
    alone never ends a fault the cloud last reported as current; a fault both
    reported as ended ends with the local list. Nothing alternates."""
    clock = Clock()
    coordinator, cloud = _plant(hass, clock)
    faults = coordinator.faults
    faults.family = FaultFamily.ICOM
    faults._clock = clock
    events = []
    faults.async_add_listener(events.append)
    outage = False

    async def bulk(gateway_id, paths):
        answers = await Cloud.bulk(cloud, gateway_id, paths)
        return tuple(
            BatchItemResult(gateway_id, item.path, 503)
            if outage and item.path == FAULT_PATH
            else item
            for item in answers
        )

    coordinator.client.get_resources_bulk.side_effect = bulk
    # A single retry of the failed read fails as well.
    coordinator.client.get_resource.side_effect = ResourceError(FAULT_PATH, 503)

    async def cloud_lists(*entries):
        """A cloud cycle with this list. After an outage, the cycles until the
        cloud has read it again: a cloud that pauses requests nothing."""
        cloud.resources[FAULT_PATH] = Resource(
            FAULT_PATH, values=tuple(dict(entry) for entry in entries), has_values=True
        )
        for _ in range(30):
            reads = len(cloud.batches)
            clock.now += TICK
            coordinator._next_update[PollGroup.NOTIFICATIONS] = clock.now
            # A failed cycle raises, as Home Assistant's refresh sees it.
            with (
                _patched(clock)[0],
                _patched(clock)[1],
                _patched(clock)[2],
                suppress(UpdateFailed),
            ):
                coordinator.data = await coordinator._async_update_data()
            if outage or any(FAULT_PATH in paths for _, paths in cloud.batches[reads:]):
                return kinds()
        raise AssertionError("the cloud never read the list again")

    def local_lists(*entries):
        clock.now += TICK
        faults.process_local(
            local_fault_resource(observation(*entries)),
            reading=clock.now,
            ready=True,
            interval=60,
            observed_at=clock.utc(),
        )
        return kinds()

    def kinds():
        return [event.event_type.value for event in events]

    await cloud_lists(ACTIVE)  # the baseline
    await cloud_lists(ACTIVE)
    local_lists(ACTIVE)
    assert [item.code for item in faults.active] == ["1010"]
    outage = True
    for _ in range(3):
        await cloud_lists(ENDED)
        assert local_lists(ENDED) == []
    assert not faults.current_state_confirmed
    assert [item.code for item in faults.active_faults] == ["1010"]
    outage = False
    assert await cloud_lists(ENDED) == ["resolved"]
    assert local_lists(ENDED) == ["resolved"]
    # It recurs; then the cloud reports the end first and stops answering.
    assert await cloud_lists(ENDED, ACTIVE) == ["resolved", "appeared"]
    local_lists(ENDED, ACTIVE)
    assert await cloud_lists(ENDED) == ["resolved", "appeared"]
    outage = True
    await cloud_lists(ENDED)
    assert local_lists(ENDED) == ["resolved", "appeared", "resolved"]
    for _ in range(2):
        await cloud_lists(ENDED)
        local_lists(ENDED)
    assert kinds() == ["resolved", "appeared", "resolved"]
    assert not faults.active and [item.code for item in faults.history] == ["1010"]


class CloudCycles:
    """Real cloud cycles of a plant whose cloud error list answers ``status``
    (``None``: it answers normally, ``"timeout"``: no answer in time), next
    to readings of the local list."""

    def __init__(self, hass, *, status=None, baseline=()):
        self.clock = Clock()
        self.coordinator, self.cloud = _plant(hass, self.clock)
        self.faults = self.coordinator.faults
        self.faults.family = FaultFamily.ICOM
        self.faults._clock = self.clock
        self.events = []
        self.faults.async_add_listener(self.events.append)
        self.status = status
        self.reading = 0.0
        self.coordinator.client.get_resources_bulk.side_effect = self._bulk
        self.coordinator.client.get_resource.side_effect = self._single
        self.cloud.resources[FAULT_PATH] = Resource(
            FAULT_PATH, values=tuple(map(dict, baseline)), has_values=True
        )

    async def _bulk(self, gateway_id, paths):
        answers = await Cloud.bulk(self.cloud, gateway_id, paths)
        return tuple(
            self._failure(gateway_id, item.path)
            if self.status is not None and item.path == FAULT_PATH
            else item
            for item in answers
        )

    def _failure(self, gateway_id, path):
        if self.status == "timeout":
            return BatchItemResult(gateway_id, path, None, error=RequestTimeout())
        return BatchItemResult(gateway_id, path, self.status)

    async def _single(self, path, *args, **kwargs):
        if self.status == "timeout":
            raise RequestTimeout()
        error = ResourceNotFound if self.status == 404 else ResourceError
        raise error(path, self.status or 503)

    def _calendar(self):
        """The fault tracking's own calendar follows the test clock too."""
        clock = self.clock

        class Calendar(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.utc()

        return patch.object(faults_module, "datetime", Calendar)

    async def cycle(self, *, after=TICK):
        """One cloud cycle that is due to read the error list."""
        self.clock.now += after
        self.coordinator._next_update[PollGroup.NOTIFICATIONS] = self.clock.now
        with (
            _patched(self.clock)[0],
            _patched(self.clock)[1],
            _patched(self.clock)[2],
            self._calendar(),
            suppress(UpdateFailed),
        ):
            self.coordinator.data = await self.coordinator._async_update_data()
        return self.kinds()

    async def until_read(self):
        """Cloud cycles until the cloud has read its error list again; a
        cloud that pauses after a limit requests nothing meanwhile."""
        for _ in range(30):
            reads = len(self.cloud.batches)
            await self.cycle(after=10 * TICK)
            if any(FAULT_PATH in paths for _, paths in self.cloud.batches[reads:]):
                return self.kinds()
        raise AssertionError("the cloud never read its error list")

    def local(self, *entries):
        self.clock.now += TICK
        self.reading += 1.0
        with self._calendar():
            self.faults.process_local(
                local_fault_resource(observation(*entries)),
                reading=self.reading,
                ready=True,
                interval=60,
                observed_at=self.clock.utc(),
            )
        return self.kinds()

    def kinds(self):
        return [event.event_type.value for event in self.events]

    def codes(self):
        return (
            [item.code for item in self.faults.active],
            [item.code for item in self.faults.history],
        )


@pytest.mark.parametrize("status", [403, 404])
async def test_a_cloud_without_a_readable_error_list_leaves_the_end_to_the_local_list(
    hass, status
):
    """The cloud takes part, but its error list never answers: the local list
    is the only source of these faults. Its history flag ends a fault, and a
    fault it no longer lists ends after two new readings, each once."""
    plant = CloudCycles(hass, status=status)
    await plant.cycle()  # the baseline, without a cloud error list
    assert plant.local() == []
    assert plant.local(ACTIVE) == ["appeared"]
    await plant.cycle()
    assert plant.local(ENDED) == ["appeared", "resolved"]
    for _ in range(2):
        await plant.cycle()
        assert plant.local(ENDED) == ["appeared", "resolved"]
    assert plant.codes() == ([], ["1010"])
    # It recurs, then the gateway drops it from its list.
    assert plant.local(ENDED, ACTIVE) == ["appeared", "resolved", "appeared"]
    await plant.cycle()
    assert plant.local() == ["appeared", "resolved", "appeared"]
    await plant.cycle()
    assert plant.local() == ["appeared", "resolved", "appeared", "resolved"]
    for _ in range(2):
        await plant.cycle()
        plant.local()
    assert plant.kinds() == ["appeared", "resolved", "appeared", "resolved"]
    assert plant.codes() == ([], [])
    assert not plant.faults.active_faults


async def test_an_error_list_the_cloud_lost_leaves_the_end_to_the_local_list(hass):
    """The cloud reported the fault as current, then its error list is gone
    (not found for a day). Until then it still counts as current; once the
    list is gone, the local history flag ends it once."""
    plant = CloudCycles(hass, baseline=(ACTIVE,))
    await plant.cycle()  # the baseline
    plant.local(ACTIVE)
    assert plant.codes() == (["1010"], [])
    plant.status = 404
    await plant.cycle()
    for _ in range(3):
        assert plant.local(ENDED) == []  # the cloud's list still counts
    assert plant.codes() == (["1010"], [])
    await plant.cycle(after=FAULT_SOURCE_GONE_AFTER.total_seconds())
    assert not plant.faults._required_source_keys  # the cloud's list is gone
    assert plant.local(ENDED) == ["resolved"]
    for _ in range(2):
        await plant.cycle()
        plant.local(ENDED)
    assert plant.kinds() == ["resolved"]
    assert plant.codes() == ([], ["1010"])


@pytest.mark.parametrize("status", [401, 408, 429, 499, 500, 503, "timeout"])
async def test_an_unanswered_first_read_of_the_cloud_list_keeps_the_cloud_in_charge(
    hass, status
):
    """A new setup whose first read of the cloud error list gets no answer
    (signing in due, a limit, a server error, no answer in time): the cloud
    may still list the fault, so the local history flag alone does not end
    it. When the cloud answers with the fault still current, nothing ends and
    nothing appears again; once both report it as ended, it ends once."""
    plant = CloudCycles(hass, status=status, baseline=(ACTIVE,))
    await plant.cycle()  # the first cycle: the cloud's list gets no answer
    assert plant.local(ACTIVE) == ["appeared"]
    for _ in range(3):
        assert plant.local(ENDED) == ["appeared"]
    assert plant.codes() == (["1010"], [])
    plant.status = None
    assert await plant.until_read() == ["appeared"]  # still current there
    assert plant.codes() == (["1010"], [])
    plant.cloud.resources[FAULT_PATH] = Resource(
        FAULT_PATH, values=(dict(ENDED),), has_values=True
    )
    await plant.until_read()
    for _ in range(2):
        plant.local(ENDED)
        await plant.until_read()
    assert plant.kinds() == ["appeared", "resolved"]
    assert plant.codes() == ([], ["1010"])


@pytest.mark.parametrize("refusal", [403, 404])
async def test_an_unanswered_then_refused_cloud_list_leaves_the_end_to_the_local_list(
    hass, refusal
):
    """No answer first, then the cloud refuses its error list or does not
    find it: from then on the local list is the only source and ends the
    fault once."""
    plant = CloudCycles(hass, status=503, baseline=(ACTIVE,))
    await plant.cycle()
    assert plant.local(ACTIVE) == ["appeared"]
    assert plant.local(ENDED) == ["appeared"]  # the cloud may still answer
    plant.status = refusal
    await plant.cycle()
    assert plant.local(ENDED) == ["appeared", "resolved"]
    for _ in range(2):
        await plant.cycle()
        plant.local(ENDED)
    assert plant.kinds() == ["appeared", "resolved"]
    assert plant.codes() == ([], ["1010"])


def test_a_retired_source_no_longer_waits_for_an_answer(hass):
    """A device error list got no answer, then the discovery no longer finds
    it and it is retired, like the cloud's system list after a day of 404
    answers. Nothing waits for an answer any more: the local list ends the
    fault."""
    device = "/devices/device3/errors"
    faults = tracker(hass)
    events = []
    faults.async_add_listener(events.append)
    empty = Resource(FAULT_PATH, values=(), has_values=True)
    faults.process_resources(
        {FAULT_PATH: empty, device: Resource(device, values=(), has_values=True)},
        observed_at=NOW,
    )
    for at, answers in (
        (NOW, (404, 503)),
        # The device list is no longer read once the discovery lost it.
        (NOW + FAULT_SOURCE_GONE_AFTER, (404,)),
    ):
        faults.record_results(
            (
                BatchItemResult("gateway", path, status)
                for path, status in zip((FAULT_PATH, device), answers, strict=False)
            ),
            observed_at=at,
        )
        faults.reconcile_discovery({}, observed_at=at)
    assert not faults._required_source_keys  # both sources are retired
    for minute, entries in ((1, (ACTIVE,)), (2, (ENDED,))):
        faults.process_local(
            local_fault_resource(observation(*entries)),
            reading=float(minute),
            ready=True,
            interval=60,
            observed_at=NOW + FAULT_SOURCE_GONE_AFTER + timedelta(minutes=minute),
        )
    assert [event.event_type.value for event in events] == ["appeared", "resolved"]


class ProbeCloud(DiscoveryCloud):
    """The reference plant's tree without a readable system error list; the
    request with the heat source's fault list can fail as a whole."""

    def __init__(self, resources, answer):
        super().__init__(resources)
        self.failing[FAULT_PATH] = BatchItemResult("gateway-1", FAULT_PATH, 403)
        self.answer = answer
        self.probes = 0

    @property
    def answer(self):
        return self._answer

    @answer.setter
    def answer(self, answer):
        self._answer = answer
        self.failing.pop(HEAT_SOURCE, None)
        if isinstance(answer, BatchItemResult):
            self.failing[HEAT_SOURCE] = answer

    async def bulk(self, gateway, paths):
        if HEAT_SOURCE in paths:
            self.probes += 1
            if isinstance(self.answer, Exception):
                raise self.answer
        return await super().bulk(gateway, paths)


# X55: an explicit answer of the fault list (404) gives it up.
_GONE = BatchItemResult("gateway-1", HEAT_SOURCE, 404)


@pytest.mark.parametrize(
    ("answer", "given_up"),
    [
        # X55: no answer (a server error, a timeout) is read again later.
        (BatchItemResult("gateway-1", HEAT_SOURCE, 503), _GONE),
        (
            BatchItemResult("gateway-1", HEAT_SOURCE, None, error=RequestTimeout()),
            _GONE,
        ),
        (RequestTimeout(), _GONE),
        (BatchItemResult("gateway-1", HEAT_SOURCE, 429), _GONE),
        (RateLimited(retry_after=None), _GONE),
        # An explicit answer at the discovery: the local list decides at once.
        (_GONE, None),
    ],
    ids=["503", "item-timeout", "timeout", "429", "rate-limited", "404"],
)
async def test_a_fault_source_the_discovery_missed_counts_while_it_is_read_again(
    hass, answer, given_up
):
    """The cloud refuses its system error list, and the discovery gets no
    answer for the heat source's fault list. After a limit or no answer
    (X55) the cloud reads that list again, so it may still report the fault
    and the local history flag alone does not end it, until the cloud gives
    the list up. After an explicit answer the local list is the only source
    and ends the fault at once."""
    clock = Clock()
    coordinator, plant = _plant(hass, clock)
    cloud = ProbeCloud(dict(plant.resources), answer)
    coordinator.client.get_resources_bulk.side_effect = cloud.bulk
    coordinator.client.get_resource.side_effect = cloud.single
    faults = coordinator.faults
    faults.family = FaultFamily.ICOM
    faults._clock = clock
    events = []
    faults.async_add_listener(events.append)
    coordinator.resources = {}
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await coordinator._async_discover_data()
    assert cloud.probes == 1

    def local(*entries):
        clock.now += TICK
        faults.process_local(
            local_fault_resource(observation(*entries)),
            reading=clock.now,
            ready=True,
            interval=60,
            observed_at=clock.utc(),
        )
        return [event.event_type.value for event in events]

    assert local(ACTIVE) == ["appeared"]
    if given_up is None:
        assert local(ENDED) == ["appeared", "resolved"]
        return
    assert local(ENDED) == ["appeared"]
    # The cloud reads the list again after the pause and gives it up.
    cloud.answer = given_up
    for _ in range(30):
        clock.now += 10 * TICK
        with (
            _patched(clock)[0],
            _patched(clock)[1],
            _patched(clock)[2],
            suppress(UpdateFailed),
        ):
            coordinator.data = await coordinator._async_update_data()
        if cloud.probes > 1:
            break
    assert cloud.probes == 2
    assert local(ENDED) == ["appeared", "resolved"]


async def test_a_fault_source_that_keeps_failing_lets_the_local_list_decide(hass):
    """P08-F2 B: the heat source's fault list keeps answering 503. The cloud
    reads it again after 15 minutes, one hour and six hours, and then every
    six hours. Up to the third later read the local list alone does not end
    a fault; from then on it does, and the six-hourly reads that follow never
    hold it back again."""
    clock = Clock()
    coordinator, plant = _plant(hass, clock)
    cloud = ProbeCloud(
        dict(plant.resources), BatchItemResult("gateway-1", HEAT_SOURCE, 503)
    )
    coordinator.client.get_resources_bulk.side_effect = cloud.bulk
    coordinator.client.get_resource.side_effect = cloud.single
    faults = coordinator.faults
    faults.family = FaultFamily.ICOM
    faults._clock = clock
    events = []
    faults.async_add_listener(events.append)
    coordinator.resources = {}
    with _patched(clock)[0], _patched(clock)[1], _patched(clock)[2]:
        await coordinator._async_discover_data()
    assert cloud.probes == 1

    def local(*entries):
        clock.now += TICK
        faults.process_local(
            local_fault_resource(observation(*entries)),
            reading=clock.now,
            ready=True,
            interval=60,
            observed_at=clock.utc(),
        )
        return [event.event_type.value for event in events]

    async def until_probe(number):
        start = clock.now
        while cloud.probes < number:
            assert clock.now - start < 7 * 3600, "no further read of the source"
            clock.now += 10 * TICK
            with (
                _patched(clock)[0],
                _patched(clock)[1],
                _patched(clock)[2],
                suppress(UpdateFailed),
            ):
                coordinator.data = await coordinator._async_update_data()
        return clock.now - start

    assert local(ACTIVE) == ["appeared"]
    assert local(ENDED) == ["appeared"]
    for number in (2, 3):
        await until_probe(number)
        assert local(ENDED) == ["appeared"]
    # The third later read without an answer: the local list decides alone.
    waited = await until_probe(4)
    assert 6 * 3600 - 10 * TICK <= waited <= 6 * 3600 + 10 * TICK
    assert local(ENDED) == ["appeared", "resolved"]
    # Still read every six hours, without holding back a new fault's end.
    again = {**ACTIVE, "ccd": "1020", "t": "2026-11-25T02:30:00"}
    for number in (5, 6):
        waited = await until_probe(number)
        assert 6 * 3600 - 10 * TICK <= waited <= 6 * 3600 + 10 * TICK
        assert coordinator._fault_candidates_pending
        assert not faults._unanswered_source_keys
    kinds = local(again)
    assert kinds[-1] == "appeared"
    assert local({**again, "act": "H"})[-1] == "resolved"


# --------------------------------------------- the time of a recurring fault


@pytest.mark.parametrize("source", ["cloud", "local"])
def test_a_recurring_fault_carries_the_time_of_its_new_occurrence(hass, source):
    """A fault that ended and occurs again is a new incident: its event, its
    occurrence time and its first sighting are those of the new entry, from
    the cloud and from the local list alike."""
    from homeassistant.util import dt as dt_util

    again = {**ACTIVE, "t": "2026-11-25T02:30:00"}
    steps = Sources(hass, cloud=source == "cloud")
    feed = steps.cloud if source == "cloud" else steps.local
    feed(ACTIVE)  # the baseline
    for _ in range(2):
        feed(ENDED)
    assert steps.kinds() == ["resolved"]
    for _ in range(2):
        feed(ENDED, again)  # the gateway lists the old and the new entry
    assert steps.kinds() == ["resolved", "appeared"]
    appeared = steps.events[-1].fault
    (current,) = steps.tracker.active
    for fault in (appeared, current):
        assert dt_util.as_local(fault.occurred_at).replace(tzinfo=None) == (
            datetime(2026, 11, 25, 2, 30)
        )
        # First seen when it occurred again (the fourth reading), not at the
        # baseline.
        assert fault.first_seen_at == NOW + timedelta(minutes=4)


@pytest.mark.parametrize("order", ["old_first", "new_first"])
def test_the_current_entry_of_a_fault_listed_twice_gives_its_time(hass, order):
    """The same fault listed as history and as current: the current entry
    names the time, whichever comes first in the list."""
    from homeassistant.util import dt as dt_util

    again = {**ACTIVE, "t": "2026-11-25T02:30:00"}
    steps = Sources(hass)
    steps.cloud()  # the baseline: no faults
    entries = (ENDED, again) if order == "old_first" else (again, ENDED)
    steps.cloud(*entries)
    (fault,) = steps.tracker.active
    assert not fault.history
    assert dt_util.as_local(fault.occurred_at).replace(tzinfo=None) == (
        datetime(2026, 11, 25, 2, 30)
    )
