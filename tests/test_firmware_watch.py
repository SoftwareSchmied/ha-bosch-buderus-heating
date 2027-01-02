"""P22: a firmware change while running checks the capabilities again."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.discovery_inventory import (
    MIN_RECOVERY_GAP_SECONDS,
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import (
    RequestTimeout,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.request_gate import (
    HELD_BY_LEVEL,
    HeldBack,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    FIRMWARE_PATHS,
    PollGroup,
    poll_group,
)
from tests.test_discovery_recovery import (
    COORDINATOR,
    Clock,
    Cloud,
    _coordinator,
    _inventory,
    container,
    leaf,
)

FIRMWARE = "/gateway/versionFirmware"
MODULATION = "/heatSources/actualModulation"
NEW = "/heatSources/compressorStatus"


def version(value: str) -> Resource:
    return Resource(
        FIRMWARE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def plant(firmware: str = "5.27") -> dict[str, Resource]:
    return {
        "/gateway": container("/gateway", FIRMWARE),
        FIRMWARE: version(firmware),
        "/heatSources": container("/heatSources", MODULATION),
        MODULATION: leaf(MODULATION, 40.0, "%"),
    }


@pytest.fixture
def clock():
    clock = Clock()
    with (
        patch(f"{COORDINATOR}.monotonic", clock),
        patch(f"{COORDINATOR}.fault_resource_candidates", return_value=()),
    ):
        yield clock


def test_firmware_versions_are_read_with_the_slow_group() -> None:
    for path in FIRMWARE_PATHS:
        resource = Resource(
            path, value="1", has_value=True, metadata=ResourceMetadata("stringValue")
        )
        assert poll_group(resource) is PollGroup.SLOW


async def test_firmware_change_while_running_discovers_once(
    hass: HomeAssistant, clock: Clock, caplog
) -> None:
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    assert coordinator.firmware.seen == {FIRMWARE: "5.27"}

    # Same version on the next slow poll: nothing happens.
    clock.now += 15 * 60
    await coordinator.async_refresh()
    assert coordinator.firmware.due is None

    # The gateway updated itself and offers a new resource.
    cloud.tree = plant("5.31")
    cloud.tree["/heatSources"] = container("/heatSources", MODULATION, NEW)
    cloud.tree[NEW] = Resource(
        NEW,
        value="heating",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )
    clock.now += 15 * 60
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
    assert "firmware changed while running" in caplog.text
    assert "5.31" not in caplog.text and "5.27" not in caplog.text
    assert NEW not in coordinator.resources  # discovered in the next cycle
    clock.now += 60
    with caplog.at_level(logging.INFO):
        await coordinator.async_refresh()
    assert NEW in coordinator.resources
    report = coordinator.firmware.diagnostics(clock.now)
    assert report["changes_while_running"] == 1
    assert report["discovery_result"] == "success"
    assert report["next_discovery_in_seconds"] is None
    assert "capabilities checked again after a firmware change" in caplog.text

    # No further discovery for the same version.
    sent = len(cloud.requests)
    clock.now += 15 * 60
    await coordinator.async_refresh()
    assert coordinator.firmware.due is None
    assert all(
        path in coordinator.resources
        for paths in cloud.requests[sent:]
        for path in paths
    )


async def test_firmware_discovery_waits_for_the_brake_and_retries(
    hass: HomeAssistant, clock: Clock
) -> None:
    from custom_components.bosch_buderus_heating.pointt import RequestTimeout

    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    cloud.tree[FIRMWARE] = version("5.31")
    clock.now += 15 * 60
    await coordinator.async_refresh()
    watch = coordinator.firmware
    assert watch.due is not None

    # The discovery meets a rate limit: postponed, no attempt used.
    cloud.down["/gateway"] = 429
    clock.now += 60
    await coordinator.async_refresh()
    assert watch.result == "postponed" and watch.attempts == 0
    assert watch.due == coordinator._cloud_backoff_until
    sent = len(cloud.requests)
    clock.now += 60  # still within the brake: nothing is sent
    await coordinator.async_refresh()
    assert len(cloud.requests) == sent

    # After the brake it fails once more (timeout) and is retried later.
    del cloud.down["/gateway"]
    cloud.request_errors["/gateway"] = RequestTimeout()  # the whole request fails
    clock.now = coordinator._cloud_backoff_until + 1
    await coordinator.async_refresh()  # a working poll first
    clock.now += 60
    await coordinator.async_refresh()
    assert watch.result == "failed" and watch.attempts == 1
    assert (
        watch.diagnostics(clock.now)["next_discovery_in_seconds"]
        == (RECOVERY_SCHEDULE[0])
    )
    assert coordinator.last_update_success  # the values stay


async def test_change_seen_together_with_a_rate_limit_waits_for_the_brake(
    hass: HomeAssistant, clock: Clock
) -> None:
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    cloud.tree[FIRMWARE] = version("5.31")
    cloud.down[MODULATION] = 429  # same cycle: one item is rate limited
    clock.now += 15 * 60
    await coordinator.async_refresh()
    assert coordinator.firmware.due is not None
    assert coordinator._cloud_backoff_until > clock.now
    del cloud.down[MODULATION]
    sent = len(cloud.requests)
    clock.now += 60
    await coordinator.async_refresh()
    assert len(cloud.requests) == sent  # no discovery during the brake


async def test_firmware_change_since_the_last_start_is_reported(
    hass: HomeAssistant, clock: Clock, caplog
) -> None:
    inventory = _inventory(hass)
    first = _coordinator(hass, Cloud(plant("5.27")), inventory)
    await first.async_refresh()
    with caplog.at_level(logging.INFO):
        restarted = _coordinator(hass, Cloud(plant("5.31")), inventory)
        await restarted.async_refresh()
    report = restarted.firmware.diagnostics(clock.now)
    assert report["changed_since_last_start"] is True
    assert report["changes_while_running"] == 0
    assert restarted.firmware.due is None  # start-up discovery already checked
    assert "firmware changed since the last start" in caplog.text


def test_only_well_formed_versions_are_compared() -> None:
    from custom_components.bosch_buderus_heating.firmware_watch import (
        firmware_values,
    )

    resources = {
        FIRMWARE: version("x" * 65),
        "/system/appliance/versionFirmware": Resource(
            "/system/appliance/versionFirmware",
            value=5,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue"),
        ),
    }
    assert firmware_values(resources) == {}
    assert firmware_values({FIRMWARE: version("05.31.00")}) == {FIRMWARE: "05.31.00"}


async def test_change_since_the_last_start_is_reported_after_an_inventory_start(
    hass: HomeAssistant, clock: Clock
) -> None:
    from datetime import UTC, datetime

    inventory = _inventory(hass)
    first = _coordinator(hass, Cloud(plant("5.27")), inventory)
    await first.async_refresh()
    stored = inventory.resources(first.gateway.gateway_id)
    restarted = _coordinator(hass, Cloud(plant("5.31")), inventory)
    restarted.start_from_inventory(
        stored,
        reason="gateway_list_timeout",
        age_seconds=600,
        seen=dict.fromkeys(stored, datetime(2026, 11, 5, tzinfo=UTC)),
    )
    for _ in range(3):  # the first poll, then the discovery
        clock.now += 60
        await restarted.async_refresh()
    assert restarted.startup_inventory_diagnostics(clock.now)["discovery_result"] == (
        "success"
    )
    report = restarted.firmware.diagnostics(clock.now)
    assert report["changed_since_last_start"] is True
    assert report["changes_while_running"] == 0
    assert restarted.firmware.due is None


async def test_failing_firmware_discovery_follows_the_schedule_and_gives_up(
    hass: HomeAssistant, clock: Clock
) -> None:
    from custom_components.bosch_buderus_heating.pointt import RequestTimeout

    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    cloud.tree[FIRMWARE] = version("5.31")
    clock.now += 15 * 60
    await coordinator.async_refresh()
    cloud.request_errors["/gateway"] = RequestTimeout()
    watch = coordinator.firmware
    clock.now += 60
    await coordinator.async_refresh()
    first_failure = clock.now
    for attempt, offset in enumerate(RECOVERY_SCHEDULE, start=1):
        assert watch.attempts == attempt
        if attempt == len(RECOVERY_SCHEDULE):
            break
        assert watch.result == "failed"
        assert watch.due == first_failure + offset  # counted from the first failure
        clock.now = watch.due
        await coordinator.async_refresh()
    assert watch.result == "given_up" and watch.due is None
    assert clock.now - first_failure == RECOVERY_SCHEDULE[-2]
    assert coordinator.last_update_success


async def test_failed_firmware_discovery_adds_no_other_requests(
    hass: HomeAssistant, clock: Clock
) -> None:
    """The cycle of a failed discovery neither searches nor confirms (P46/P47)."""
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.bosch_buderus_heating.pointt import RequestTimeout

    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud, _inventory(hass))
    await coordinator.async_refresh()
    cloud.tree[FIRMWARE] = version("5.31")
    clock.now += 15 * 60
    await coordinator.async_refresh()
    cloud.request_errors["/gateway"] = RequestTimeout()
    recover = AsyncMock()
    confirm = MagicMock()
    clock.now += 60
    with (
        patch.object(coordinator.discovery_recovery, "due", return_value=True),
        patch.object(coordinator, "_async_recover_missing", recover),
        patch.object(coordinator, "_confirm_inventory", confirm),
    ):
        await coordinator.async_refresh()
        assert coordinator.firmware.result == "failed"
        recover.assert_not_called()
        confirm.assert_not_called()
        assert not coordinator.startup_data.healthy
        # The next, working poll continues as usual.
        clock.now += 60
        await coordinator.async_refresh()
        recover.assert_called_once()
        confirm.assert_called_once()


async def test_firmware_discovery_waits_for_the_circuit_breaker(
    hass: HomeAssistant, clock: Clock
) -> None:
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    cloud.tree[FIRMWARE] = version("5.31")
    clock.now += 15 * 60
    await coordinator.async_refresh()
    coordinator._circuit_open_until = clock.now + 600
    clock.now += 60
    await coordinator.async_refresh()
    assert coordinator.firmware.attempts == 0
    assert cloud.requested("/gateway") == 1  # only the start-up discovery


# --------------------------------------------------------------------- local


@pytest.mark.parametrize(
    ("new", "minimum", "blocked"),
    [
        ("14.09.00", True, True),
        ("15.01.00", True, False),
        ("16.0.0-beta", True, False),
        # Not a K30/K40-class gateway: its versions have no minimum.
        ("14.09.00", False, False),
        ("01.00.01", False, False),
    ],
)
async def test_local_firmware_change_below_the_minimum_pauses_access(
    hass, tmp_path, monkeypatch, new, minimum, blocked
) -> None:
    from types import MappingProxyType

    from custom_components.bosch_buderus_heating.local_api.catalog import (
        request_for_path,
    )
    from custom_components.bosch_buderus_heating.local_budget import LocalReadBudget
    from custom_components.bosch_buderus_heating.local_polling import service as module
    from custom_components.bosch_buderus_heating.local_polling.service import (
        LocalPollingService,
    )
    from custom_components.bosch_buderus_heating.local_polling.storage import (
        LocalScheduleStore,
    )
    from custom_components.bosch_buderus_heating.local_state import LocalCondition
    from tests.test_local_budget import Clock as LocalClock
    from tests.test_local_polling import no_discovery, success
    from tests.test_local_polling_service import Client, advance, settle
    from tests.test_local_probe import CONTEXT

    monkeypatch.setattr(module, "start_offset", lambda scope: 0)
    clock = LocalClock()
    client = Client(clock)
    request = request_for_path(FIRMWARE)
    versions = iter(["15.00.01", new])

    def read(req):
        value = next(versions, new)
        return success(
            req,
            clock(),
            value=value,
            document=MappingProxyType({"id": FIRMWARE, "value": value}),
        )

    client.read = lambda req, **_options: _respond(client, read(req))
    store = LocalScheduleStore(hass, "synthetic-scope")
    store._path = tmp_path / "schedule.json"
    service = LocalPollingService(
        CONTEXT,
        client,
        LocalReadBudget(CONTEXT, clock=clock),
        store,
        is_current=lambda: True,
        publish=lambda snapshot: None,
        clock=clock,
        firmware_minimum=minimum,
    )
    no_discovery(service.planner)
    service.planner.hints((request,), clock())
    try:
        service.confirm_identity(CONTEXT.identity)
        await service.start()
        await settle()
        assert len(client.calls) == 1

        async def within(condition, seconds=5.0):
            # Real time, not only loop turns: the service may wait for its
            # store in an executor thread, which takes longer under load.
            for _ in range(int(seconds / 0.01)):
                if condition():
                    return True
                await asyncio.sleep(0.01)
            return condition()

        for _ in range(10):  # until the firmware is read again
            await advance(service, clock, 3600)
            if await within(lambda: len(client.calls) > 1, 1.0):
                break
        assert len(client.calls) >= 2
        # The service takes the new version and decides on the pause in the
        # same step; waiting for the version avoids waiting out a pause that
        # must not come.
        assert await within(lambda: service.planner.firmware == new, 2.0)
        assert (service.condition is LocalCondition.UNAVAILABLE) is blocked
        assert (service.snapshot().problem == "firmware_update_required") is blocked
    finally:
        await service.close()


# RV-OA-LL round 21 point 8 (P1, P7): a discovery a request gate holds back
# for longer than the day of the schedule, and the counter-check with a
# discovery that fails for real (a timeout).
HELD_FOR = RECOVERY_SCHEDULE[-1] + 3600
STEP = 60


def holding(held: bool) -> HeldBack | RequestTimeout:
    return HeldBack(HELD_BY_LEVEL) if held else RequestTimeout()


def with_new_part(firmware: str) -> dict[str, Resource]:
    tree = plant(firmware)
    tree["/heatSources"] = container("/heatSources", MODULATION, NEW)
    tree[NEW] = Resource(
        NEW,
        value="heating",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )
    return tree


async def cycles_while(coordinator, clock: Clock, seconds: float) -> list[bool]:
    """Cycles one STEP apart for ``seconds``; whether each one counted as a
    working cycle (``startup_data.healthy``)."""
    healthy = []
    end = clock.now + seconds
    while clock.now < end:
        clock.now += STEP
        await coordinator.async_refresh()
        assert coordinator.last_update_success  # the values stay
        healthy.append(coordinator.startup_data.healthy)
    return healthy


def spy_fresh(coordinator) -> list[object]:
    """The ``fresh`` option of each discovery the coordinator starts."""
    calls: list[object] = []
    discover = coordinator._discover_resources

    async def recorded(**options):
        if "fresh" in options:  # not the searches of missing parts
            calls.append(options["fresh"])
        return await discover(**options)

    coordinator._discover_resources = recorded
    return calls


@pytest.mark.parametrize("held", [True, False], ids=["held", "failed"])
async def test_oa_ll_s50_a_firmware_discovery_the_gate_holds_back_waits_for_it(
    hass: HomeAssistant, clock: Clock, held: bool
) -> None:
    """OA-LL-S50 (RV-OA-LL round 21 point 8; P1, P7, P8): a request gate
    holds the discovery after a firmware change back for longer than the day
    of the schedule. Nothing was sent: no attempt, no postponement, no failed
    cycle, and the discovery asks the gate again after the minimum gap
    (``deferred``), so it never gives up. Once the gate lets it go, the new
    capabilities arrive within the minimum gap. Only the first run starts
    anew; after a hold the discovery goes on with the run it began
    (coordinator decision). The counter-check: a timeout uses its attempts
    and gives up after the day, and its cycles count as failed."""
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    fresh = spy_fresh(coordinator)
    cloud.tree = with_new_part("5.31")
    cloud.request_errors["/gateway"] = holding(held)
    clock.now += 15 * 60
    await coordinator.async_refresh()  # the change is seen
    watch = coordinator.firmware
    assert watch.due is not None
    healthy = await cycles_while(coordinator, clock, HELD_FOR)
    failure = coordinator.last_failed_refresh.diagnostics()
    if not held:
        assert watch.result == "given_up"
        assert watch.attempts == len(RECOVERY_SCHEDULE)
        assert not all(healthy)
        assert failure is not None and failure["cycle_failed"]
        return
    assert all(healthy) and failure is None
    assert (watch.result, watch.attempts, watch.postponed) == ("deferred", 0, 0)
    report = watch.diagnostics(clock.now)
    assert 0 < report["next_discovery_in_seconds"] <= MIN_RECOVERY_GAP_SECONDS
    asked = cloud.requested("/gateway")
    assert len(RECOVERY_SCHEDULE) < asked <= HELD_FOR // MIN_RECOVERY_GAP_SECONDS + 1
    assert NEW not in coordinator.resources
    del cloud.request_errors["/gateway"]
    await cycles_while(coordinator, clock, MIN_RECOVERY_GAP_SECONDS)
    assert NEW in coordinator.resources
    assert (watch.result, watch.attempts) == ("success", 1)
    assert fresh[0] is True and len(fresh) > 2 and not any(fresh[1:]), fresh


@pytest.mark.parametrize("held", [True, False], ids=["held", "failed"])
async def test_oa_ll_s51_the_discovery_after_an_inventory_start_follows_the_gate(
    hass: HomeAssistant, clock: Clock, held: bool
) -> None:
    """OA-LL-S51 (RV-OA-LL round 21 point 8; P1, P7): the discovery after a
    start with the saved inventory is held back by a request gate for longer
    than the day of the schedule: no attempt, no failed cycle, asked again
    after the minimum gap (``deferred``). Once the gate lets it go, it runs
    within the minimum gap, not after the step of the schedule (up to a day).
    The counter-check: a timeout uses its attempts, and after the release the
    discovery still waits for the step of the schedule."""
    from datetime import UTC, datetime

    inventory = _inventory(hass)
    first = _coordinator(hass, Cloud(with_new_part("5.27")), inventory)
    await first.async_refresh()
    stored = inventory.resources(first.gateway.gateway_id)
    cloud = Cloud(with_new_part("5.27"))
    cloud.request_errors["/gateway"] = holding(held)
    coordinator = _coordinator(hass, cloud, inventory)
    coordinator.start_from_inventory(
        stored,
        reason="gateway_list_timeout",
        age_seconds=600,
        seen=dict.fromkeys(stored, datetime(2026, 11, 5, tzinfo=UTC)),
    )
    healthy = await cycles_while(coordinator, clock, HELD_FOR)
    report = coordinator.startup_inventory_diagnostics(clock.now)
    if held:
        assert all(healthy[1:]), healthy  # after the first poll of the start
        assert (report["discovery_result"], report["discovery_attempts"]) == (
            "deferred",
            0,
        )
        assert 0 < report["next_discovery_in_seconds"] <= MIN_RECOVERY_GAP_SECONDS
    else:
        assert not all(healthy[1:])
        assert report["discovery_result"] == "failed"
        assert report["discovery_attempts"] > 1
    del cloud.request_errors["/gateway"]
    await cycles_while(coordinator, clock, MIN_RECOVERY_GAP_SECONDS)
    result = coordinator.startup_inventory_diagnostics(clock.now)["discovery_result"]
    assert result == ("success" if held else "failed")


@pytest.mark.parametrize("held", [True, False], ids=["held", "failed"])
async def test_oa_ll_s52_a_rescan_the_gate_holds_back_is_deferred(
    hass: HomeAssistant, clock: Clock, held: bool
) -> None:
    """OA-LL-S52 (RV-OA-LL round 21 point 8; P1, P7, P4): a requested
    discovery the gate holds back is ``deferred``, not ``failed``: it stays
    planned, asks the gate again after the minimum gap and goes on with the
    run it began; its cycle is no failed cycle. Once the gate lets it go, it
    runs. The counter-check: a timeout ends it as ``failed``."""
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    fresh = spy_fresh(coordinator)
    cloud.tree = with_new_part("5.27")
    cloud.request_errors["/gateway"] = holding(held)
    assert coordinator.request_rescan() == "planned"
    healthy = await cycles_while(coordinator, clock, 2 * MIN_RECOVERY_GAP_SECONDS)
    if not held:
        assert coordinator.rescan_result == "failed"
        assert not all(healthy) and fresh == [True]
        return
    assert all(healthy)
    assert coordinator.rescan_result == "deferred"
    assert coordinator.rescan_state() == "running"  # still planned
    del cloud.request_errors["/gateway"]
    await cycles_while(coordinator, clock, MIN_RECOVERY_GAP_SECONDS)
    assert coordinator.rescan_result == "success"
    assert NEW in coordinator.resources
    assert fresh[0] is True and len(fresh) > 2 and not any(fresh[1:]), fresh


@pytest.mark.parametrize("held", [True, False], ids=["held", "failed"])
async def test_oa_ll_s54_a_held_discovery_leaves_its_cycle_to_the_reads(
    hass: HomeAssistant, clock: Clock, held: bool
) -> None:
    """OA-LL-S54 (RV-OA-LL round 21 A-N22-1; P1): while a request gate holds
    the discovery after a firmware change back, it asks the gate every 5
    minutes, and each of these cycles still reads as usual (the hold does
    not push the reads out). The counter-check: a discovery that fails for
    real still takes the place of the reads of its cycle."""
    cloud = Cloud(plant())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    cloud.tree = with_new_part("5.31")
    cloud.request_errors["/gateway"] = holding(held)
    clock.now += 15 * 60
    await coordinator.async_refresh()  # the change is seen
    read = []
    for _ in range(30):
        clock.now += STEP
        before = cloud.requested(MODULATION)
        await coordinator.async_refresh()
        read.append(cloud.requested(MODULATION) - before)
    assert cloud.requested("/gateway") > 1
    assert (0 not in read) is held, read


async def _respond(client, result):
    client.calls.append(result.request)
    return result
