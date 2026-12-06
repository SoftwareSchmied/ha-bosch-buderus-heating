"""P86: an iCom system whose cloud is switched on again during a cloud failure.

The cloud is switched on while its service fails (or only answers slowly):
the local view of the system keeps reading until the cloud delivers (P83).
Meanwhile the access shows "not reachable" instead of "starting", the fault
display of the view stays as it was handed over for as long as the hand-over
lasts (not only 15 minutes), and a fault that changes meanwhile is announced
once, by the cloud. Real platforms, the real PointT client against a synthetic
cloud and the simulated iCom gateway, as in test_p83_icom_switch_on; the
coordinators run real cycles. Only the monotonic clock of the view's fault
tracker is moved on, so the failure lasts longer than 15 minutes.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import callback

from custom_components.bosch_buderus_heating.connection_status import access_status
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.faults import (
    HAND_OVER_HOLD,
    FaultEventType,
)
from custom_components.bosch_buderus_heating.managed_pointt import PointTSource
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from tests.test_cloud_off_faults import NEW
from tests.test_connection_runtime import settle
from tests.test_icom_cloud_switched_off import (
    GATEWAY_ID,
    TreeBackend,
    access,
    bounded,
    cloud_publishes,
    registered,
    room_value,
    runtime,
    switch,
    tree_view,
    view,
)
from tests.test_icom_cloud_switched_off import plant as icom_plant
from tests.test_icom_local_faults import ACTIVE
from tests.test_icom_local_plant import ROOM
from tests.test_icom_source import fast, gateway
from tests.test_local_faults import ITEM, Steps
from tests.test_managed_pointt import binding_for, eventually, running

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast", "local_passes_at_once"
)
ERRORS = "/notifications"
LONGER = HAND_OVER_HOLD.total_seconds() + 60


@pytest.fixture(autouse=True)
def loaded_integration(hass):
    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.components.add(DOMAIN)


@asynccontextmanager
async def plant(hass, backend, gateway, **kwargs):
    """The iCom plant of test_icom_cloud_switched_off; the cloud account's
    second system is not selected, so the access shows this system alone."""
    async with icom_plant(hass, backend, gateway, **kwargs) as p:
        management = runtime(p).management
        for key, binding in runtime(p).snapshot.bindings.items():
            if (
                binding.adapter == "pointt"
                and binding.to_data()["locator"]["value"] != GATEWAY_ID
            ):
                management.set_binding_enabled(
                    management.edit(binding.connection_id), key, False
                )
        yield p


class Clock:
    """The monotonic clock of the view's fault tracker, moved on at will."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.monotonic() + self.offset


def announcements(hass):
    """The distinct "appeared" events of the notification entity (a state
    restored after a restart is the same event, not a new one)."""
    seen: set[str] = set()

    @callback
    def changed(event):
        new = event.data.get("new_state")
        if (
            new is not None
            and new.entity_id.startswith("event.")
            and new.attributes.get("event_type") == "appeared"
        ):
            seen.add(new.state)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    return seen


def cloud_binding(p):
    return binding_for(p.owner, GATEWAY_ID)


def attempt(connections, binding_id):
    """The running cloud attempt's coordinator (published or not)."""
    driver = connections.source_driver(binding_id)
    return getattr(driver, "coordinator", None)


async def cloud_answers(backend, connections, binding_id):
    """The cloud answers again; its next real cycle comes now instead of
    after its polling interval."""
    backend.status.pop("gateways")
    async with asyncio.timeout(30):
        while connections.source_phase(binding_id).value != "ready":
            coordinator = attempt(connections, binding_id)
            if coordinator is not None:
                await coordinator.async_refresh()
            await asyncio.sleep(0.05)


async def cloud_reads_errors(connections, binding_id, seen):
    """Real cycles of the published cloud source until it announced the
    fault (its error list is due every 5 minutes: made due now)."""
    async with asyncio.timeout(30):
        while not seen:
            coordinator = connections.source_data(binding_id)
            coordinator._next_update[PollGroup.NOTIFICATIONS] = 0.0
            await coordinator.async_refresh()
            await asyncio.sleep(0.05)


async def source_phase(hass, p):
    report = await async_get_config_entry_diagnostics(hass, p.entry)
    (item,) = [
        source
        for source in report["sources"]
        if source["adapter"] == "pointt" and source["enabled"]
    ]
    return item["phase"]


async def read_errors(gateway, view):
    """Real cycles of the view until it read the gateway's error list (its
    group is due every 5 minutes: made due now)."""
    before = gateway.count(ERRORS)
    for _ in range(20):
        view._next_update[PollGroup.NOTIFICATIONS] = 0.0
        await view.async_refresh()
        if gateway.count(ERRORS) > before:
            return
    raise AssertionError("the view never read the error list")


async def cloud_fails_at_switch_on(hass, p, backend, caplog):
    """Switch the cloud on while its gateway list fails (503): the source
    starts from its stored inventory without any value (P47)."""
    switch(p, False)
    current = await tree_view(hass, p)
    await eventually(lambda: access(p).tree_mode())
    await eventually(
        lambda: room_value(hass, p) not in (None, "unavailable", "unknown")
    )
    clock = Clock()
    current.faults._clock = clock
    backend.status["gateways"] = 503
    calls = len(backend.calls)
    caplog.clear()
    switch(p, True)
    await eventually(lambda: ("gateways",) in backend.calls[calls:])
    await eventually(lambda: "starting with the inventory" in caplog.text)
    await settle_more(hass)
    assert runtime(p).tree_handover(p.target) is current
    return current, clock


@bounded
async def test_a_long_cloud_failure_shows_unreachable_and_announces_a_fault_once(
    hass, gateway, caplog
):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        seen = announcements(hass)
        current, clock = await cloud_fails_at_switch_on(hass, p, backend, caplog)
        # B1: the running attempt tells that the cloud does not answer.
        await eventually(lambda: access_status(p.entry, p.cloud).state == "unreachable")
        assert await source_phase(hass, p) == "unavailable"
        # The entities keep their local values meanwhile.
        assert room_value(hass, p) not in (None, "unavailable", "unknown")
        await read_errors(gateway, current)
        assert current.faults.has_known_state
        # B7: a refused read of the error list in the hand-over does not turn
        # the fault state unknown; the display stays as it was handed over.
        gateway.path_status[ERRORS] = 404
        await read_errors(gateway, current)
        assert current.faults.has_known_state
        del gateway.path_status[ERRORS]
        # The failure lasts longer than 15 minutes, and a fault appears.
        clock.offset += LONGER
        gateway.documents[ERRORS] = {**gateway.documents[ERRORS], "values": [ACTIVE]}
        await read_errors(gateway, current)
        await read_errors(gateway, current)
        await settle_more(hass)
        assert seen == set()  # the view leaves it to the cloud
        assert current.faults.has_known_state
        assert access_status(p.entry, p.cloud).state == "unreachable"
        # The cloud answers again and takes over: one announcement.
        await cloud_answers(backend, runtime(p), cloud_binding(p))
        await eventually(lambda: runtime(p).tree_handover(p.target) is None, timeout=60)
        await eventually(lambda: len(seen) == 1)
        await eventually(lambda: access_status(p.entry, p.cloud).state == "connected")
        assert await source_phase(hass, p) == "ready"
        await settle_more(hass)
        assert len(seen) == 1


@bounded
async def test_a_slow_cloud_keeps_starting_and_announces_a_fault_once(
    hass, gateway, caplog
):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        seen = announcements(hass)
        switch(p, False)
        current = await tree_view(hass, p)
        await eventually(lambda: access(p).tree_mode())
        clock = Clock()
        current.faults._clock = clock
        # The cloud answers its gateway list, but its reads hang for now.
        backend.gates[GATEWAY_ID] = asyncio.Event()
        backend.entered.pop(GATEWAY_ID, None)
        switch(p, True)
        await eventually(lambda: GATEWAY_ID in backend.entered)
        await settle_more(hass)
        assert runtime(p).tree_handover(p.target) is current
        # The cloud is reached and still starts.
        assert access_status(p.entry, p.cloud).state == "starting"
        clock.offset += LONGER
        gateway.documents[ERRORS] = {**gateway.documents[ERRORS], "values": [ACTIVE]}
        await read_errors(gateway, current)
        await read_errors(gateway, current)
        await settle_more(hass)
        assert seen == set()
        assert room_value(hass, p) not in (None, "unavailable", "unknown")
        backend.gates.pop(GATEWAY_ID).set()
        await eventually(lambda: runtime(p).tree_handover(p.target) is None, timeout=60)
        await eventually(lambda: len(seen) == 1)
        await eventually(lambda: access_status(p.entry, p.cloud).state == "connected")
        await settle_more(hass)
        assert len(seen) == 1


@bounded
async def test_a_restart_in_the_hand_over_announces_a_fault_once(hass, gateway, caplog):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        seen = announcements(hass)
        current, clock = await cloud_fails_at_switch_on(hass, p, backend, caplog)
        clock.offset += LONGER
        gateway.documents[ERRORS] = {**gateway.documents[ERRORS], "values": [ACTIVE]}
        await read_errors(gateway, current)
        await settle_more(hass)
        assert seen == set()
        entry = p.entry
    # Home Assistant restarts while the cloud still fails.
    async with running(hass, backend, defaults=True, restart=entry) as (
        _,
        cloud,
        owner,
        _,
    ):
        await owner.start_platforms()
        await settle_more(hass)
        await eventually(lambda: access_status(entry, cloud).state == "unreachable")
        binding_id = binding_for(owner, GATEWAY_ID)
        await cloud_answers(backend, owner.connections, binding_id)
        await cloud_reads_errors(owner.connections, binding_id, seen)
        assert len(seen) == 1
        await eventually(lambda: access_status(entry, cloud).state == "connected")
        await settle_more(hass)
        assert len(seen) == 1


@bounded
async def test_switched_off_again_after_a_long_failure_the_view_announces_once(
    hass, gateway, caplog
):
    backend = TreeBackend(gateway)
    async with plant(hass, backend, gateway, cloud_on=True) as p:
        await eventually(lambda: cloud_publishes(p))
        await eventually(lambda: ROOM in registered(hass, p))
        seen = announcements(hass)
        current, clock = await cloud_fails_at_switch_on(hass, p, backend, caplog)
        clock.offset += LONGER
        gateway.documents[ERRORS] = {**gateway.documents[ERRORS], "values": [ACTIVE]}
        await read_errors(gateway, current)
        await settle_more(hass)
        assert seen == set()
        # The cloud is switched off again before it delivered: its attempt
        # gives the baseline back, and the view announces the fault, once.
        switch(p, False)
        await eventually(lambda: access_status(p.entry, p.cloud).state == "disabled")
        await settle_more(hass)
        assert view(p) is current or runtime(p).tree_handover(p.target) is current
        await read_errors(gateway, current)
        await eventually(lambda: len(seen) == 1)
        await read_errors(gateway, current)
        await settle_more(hass)
        assert len(seen) == 1


# ------------------------------------------------- the fault tracker alone


def test_a_cloud_attempt_owns_the_baseline_until_it_ends_without_publishing():
    attempt = PointTSource(MagicMock(), "binding", MagicMock())
    assert attempt.owns_baseline  # starting
    attempt._published = True
    attempt._closed = True
    assert attempt.owns_baseline  # took over: never given back
    attempt._published = False
    assert not attempt.owns_baseline  # ended without publishing


async def test_the_hold_lasts_as_long_as_the_taking_source_takes_over(hass):
    steps = Steps(hass)
    steps.cloud()  # the baseline: no fault, confirmed
    owner = SimpleNamespace(owns_baseline=True)
    await steps.tracker.async_hand_over(owner)
    steps.time += 2 * HAND_OVER_HOLD
    assert steps.cloud(ITEM) == ()  # shown unchanged, also after 15 minutes
    # B7: nothing of a cycle in the hand-over turns the state unknown.
    steps.tracker.record_results([BatchItemResult("gateway", ERRORS, 404)])
    steps.tracker.record_deferred_paths([ERRORS])
    steps.tracker.record_unread_sources([ERRORS], read_again=True)
    steps.tracker.mark_unavailable(hold=True)
    assert steps.tracker.has_known_state and not steps.tracker.active
    assert steps.tracker.current_state_confirmed
    # The taking source ended without publishing (it gave the baseline
    # back): the view goes on.
    owner.owns_baseline = False
    (event,) = steps.cloud(ITEM)
    assert event.event_type is FaultEventType.APPEARED


async def test_a_stopped_source_still_ends_the_evidence_in_the_hand_over(hass):
    steps = Steps(hass)
    steps.cloud()
    await steps.tracker.async_hand_over(SimpleNamespace(owns_baseline=True))
    steps.tracker.mark_unavailable()  # not "no answer": the evidence ends
    assert not steps.tracker.has_known_state


async def test_the_local_list_waits_as_long_as_the_taking_source_takes_over(hass):
    steps = Steps(hass)
    steps.tracker.local_authority = True
    steps.local(ITEM)  # the first complete list: the baseline
    owner = SimpleNamespace(owns_baseline=True)
    await steps.tracker.async_hand_over(owner)
    steps.time += 2 * HAND_OVER_HOLD
    assert steps.local(ITEM, NEW) == ()
    owner.owns_baseline = False
    (event,) = steps.local(ITEM, NEW)
    assert event.event_type is FaultEventType.APPEARED


async def settle_more(hass):
    for _ in range(3):
        await settle(hass)
        await asyncio.sleep(0.2)
