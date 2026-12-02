"""X128 (rest): a failed request in the late discovery round and the hourly
check of the main paths.

(1) The late reads (below refused sections, the readings the cloud does not
list, the targeted reads) that a failed request left unread are searched
again on the schedule of the search for missing parts, not only after the
next start. A late read the cloud then answers without data (refused or not
there) is not searched any more. (2) On single readings (X111), a main path
that answers with an empty list is no data: no discovery is planned for it.

The cycles are real: a coordinator refreshes against a synthetic cloud with a
clock the tests move. Every value is synthetic.
"""

from __future__ import annotations

import logging

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.access_precondition import (
    ROOT_CHECK_PATHS,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.discovery import DiscoveryDiagnostics
from custom_components.bosch_buderus_heating.discovery_inventory import (
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    resource_error,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_precondition_428 import clock
from tests.test_precondition_icom_probe import (
    ANSWERING,
    _coordinator,
    _probe_report,
    _recovering_cloud,
    _root_checks,
    _run,
)
from tests.test_x128_can_round import (
    CAN_READS,
    GATEWAY_ID,
    LATE,
    CanCloud,
    _client,
    _discover,
)

# P69: the operating times below the refused ``/heatSources/workingTime`` of
# the CAN plant, read in the same late round (``section_children``); the
# cloud does not have them.
WORKING = frozenset(
    {
        "/heatSources/workingTime/centralHeating",
        "/heatSources/workingTime/secondBurner",
    }
)
UNREAD = LATE | WORKING
HEATER_POWER = "/heatSources/eHeater/powerElecActual"
FALLBACK = "/heatSources/fallbackOperation/status"
HOUR = 3600.0


def _cloud_with_heater(fail_with: frozenset[str] = LATE) -> CanCloud:
    """The CAN plant; the heater power exists, the fallback status not."""
    cloud = CanCloud(fail_with=fail_with)
    cloud.tree[HEATER_POWER] = Resource(
        HEATER_POWER,
        value=1.5,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="kW"),
    )
    return cloud


def _coordinator_for(
    hass: HomeAssistant, cloud: CanCloud
) -> BoschBuderusDataUpdateCoordinator:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass, _client(cloud), Gateway(GATEWAY_ID, device_type="icom"), entry
    )


async def test_the_discovery_names_the_late_reads_a_timeout_left_unread() -> None:
    report = DiscoveryDiagnostics()
    found = await _discover(_cloud_with_heater(), report)
    assert set(found) >= CAN_READS
    assert report.stop_reason == "complete"
    assert set(report.late_unread) == UNREAD
    # A discovery without a failure leaves nothing unread.
    clean = DiscoveryDiagnostics()
    await _discover(_cloud_with_heater(frozenset()), clean)
    assert clean.late_unread == ()
    # A new discovery starts without the old list.
    report.reset()
    assert report.late_unread == ()


async def test_late_reads_left_unread_are_searched_again_over_real_cycles(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    cloud = _cloud_with_heater()
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(coordinator.resources) >= CAN_READS
        assert HEATER_POWER not in coordinator.resources
        recovery = coordinator.discovery_recovery
        assert recovery.state == "pending"
        assert set(recovery.missing) == UNREAD
        assert set(recovery.missing.values()) == {"timeout"}
        diagnostics = recovery.diagnostics(now.now)
        assert diagnostics["missing"] == len(UNREAD)
        assert diagnostics["next_attempt_in_seconds"] == RECOVERY_SCHEDULE[0]
        # The cloud answers again; the search runs after its first wait.
        cloud.fail_with.clear()
        searched = len(cloud.batches)
        now.now += RECOVERY_SCHEDULE[0]
        with caplog.at_level(logging.INFO):
            await coordinator.async_refresh()
        assert coordinator.last_update_success
        searches = cloud.batches[searched:]
        assert any(set(batch) >= LATE for batch in searches)
        # The heater power is found and shown; the fallback status, which
        # the cloud does not have, is not searched any more.
        assert HEATER_POWER in coordinator.resources
        assert coordinator.data[HEATER_POWER].available
        assert FALLBACK not in coordinator.resources
        assert recovery.missing == {}
        assert recovery.state == "recovered"
        assert recovery.recovered == 1 and recovery.dropped == 1 + len(WORKING)
        # P44B: the log counts only the reading that answered as found again.
        assert "All 4 missing PointT resources were found again" not in caplog.text
        assert (
            "1 of 4 missing PointT resources were found again after 1 search(es); "
            "the cloud refuses or does not have the other 3" in caplog.text
        )
        # No further search; the heater power is read like every reading.
        after = len(cloud.batches)
        for _ in range(3):
            now.now += RECOVERY_SCHEDULE[-1]
            await coordinator.async_refresh()
        assert not any(FALLBACK in batch for batch in cloud.batches[after:])
        assert any(HEATER_POWER in batch for batch in cloud.batches[after:])
    await coordinator.async_shutdown()


@pytest.mark.parametrize("status", [403, 404])
async def test_late_reads_the_cloud_only_refuses_are_not_found_again(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """P44B: a search whose late reads all answer 403 or 404 ends without
    the log saying they were found again."""
    cloud = CanCloud(fail_with=LATE)
    assert not LATE & set(cloud.tree)
    if status == 403:
        cloud.forbidden |= LATE
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        recovery = coordinator.discovery_recovery
        assert set(recovery.missing) == UNREAD
        cloud.fail_with.clear()
        searched = len(cloud.batches)
        now.now += RECOVERY_SCHEDULE[0]
        with caplog.at_level(logging.INFO):
            await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert any(set(batch) >= LATE for batch in cloud.batches[searched:])
        assert not LATE & set(coordinator.resources)
        assert recovery.missing == {}
        assert recovery.recovered == 0 and recovery.dropped == len(UNREAD)
        assert "found again" not in caplog.text
        assert (
            "4 missing PointT resources are not searched any more after 1 "
            "search(es): the cloud refuses them or does not have them" in caplog.text
        )
        # Nothing is searched later on.
        after = len(cloud.batches)
        now.now += RECOVERY_SCHEDULE[-1]
        await coordinator.async_refresh()
        assert not any(LATE & set(batch) for batch in cloud.batches[after:])
    await coordinator.async_shutdown()


class LateAnswers(CanCloud):
    """The late reads answer with ``status`` once the timeouts are over,
    in a bulk request and in a single read."""

    def __init__(self, status: int) -> None:
        super().__init__(fail_with=LATE)
        self.status = status

    async def bulk(self, gateway: str, paths):
        paths = tuple(paths)
        if self.fail_with & set(paths) or not LATE & set(paths):
            return await super().bulk(gateway, paths)
        self.batches.append(paths)
        others = {
            item.path: item
            for item in await super().bulk(gateway, [p for p in paths if p not in LATE])
        }
        self.batches.pop()
        return tuple(
            BatchItemResult(
                gateway, path, self.status, error=resource_error(path, self.status)
            )
            if path in LATE
            else others[path]
            for path in paths
        )

    async def get(self, gateway: str, path: str, **kwargs) -> Resource:
        if path in LATE:
            raise resource_error(path, self.status)
        return await super().get(gateway, path, **kwargs)


@pytest.mark.parametrize(
    ("status", "searched"), [(401, True), (408, True), (406, False), (423, False)]
)
async def test_only_an_answer_about_the_reading_ends_the_search(
    hass: HomeAssistant, status: int, searched: bool
) -> None:
    """P61 K5: as in the regular poll, an authorization error of the single
    reading or no answer in time on the cloud side (401, 408) is no answer:
    the late read stays searched. A refusal or another answer about the
    reading itself (406, 423) ends its search like 403 and 404."""
    cloud = LateAnswers(status)
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        recovery = coordinator.discovery_recovery
        assert set(recovery.missing) == UNREAD
        assert recovery.late == UNREAD  # named apart in the warning (K6)
        cloud.fail_with.clear()
        searched_before = len(cloud.batches)
        now.now += RECOVERY_SCHEDULE[0]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert any(set(batch) >= LATE for batch in cloud.batches[searched_before:])
        if searched:
            # The operating times the cloud does not have are dropped.
            assert set(recovery.missing) == LATE
            assert recovery.dropped == len(WORKING) and recovery.state == "pending"
        else:
            assert recovery.missing == {}
            assert recovery.dropped == len(UNREAD)
    await coordinator.async_shutdown()


async def test_a_late_read_without_an_answer_stays_searched(
    hass: HomeAssistant,
) -> None:
    cloud = _cloud_with_heater()
    coordinator = _coordinator_for(hass, cloud)
    with clock() as now:
        await coordinator.async_refresh()
        recovery = coordinator.discovery_recovery
        assert set(recovery.missing) == UNREAD
        # The search itself times out again: nothing is dropped.
        now.now += RECOVERY_SCHEDULE[0]
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(recovery.missing) == UNREAD
        assert recovery.state == "pending"
    await coordinator.async_shutdown()


async def test_a_start_without_a_failed_late_round_plans_no_search(
    hass: HomeAssistant,
) -> None:
    cloud = _cloud_with_heater(frozenset())
    coordinator = _coordinator_for(hass, cloud)
    with clock():
        await coordinator.async_refresh()
        assert HEATER_POWER in coordinator.resources
        assert coordinator.discovery_recovery.state == "none"
        assert coordinator.discovery_recovery.missing == {}
    await coordinator.async_shutdown()


async def test_main_paths_that_answer_empty_lists_plan_no_discovery(
    hass: HomeAssistant,
) -> None:
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect

    def empty_roots(gateway, paths):
        if tuple(paths) == ROOT_CHECK_PATHS:
            return parse_batch_response(
                [
                    {
                        "gatewayId": gateway,
                        "resourcePaths": [
                            {
                                "resourcePath": path,
                                "serverStatus": 200,
                                "gatewayResponse": {
                                    "status": 200,
                                    "payload": {
                                        "id": path,
                                        "type": "refEnum",
                                        "references": [],
                                    },
                                },
                            }
                            for path in paths
                        ],
                    }
                ],
                gateway_id=gateway,
                requested_paths=paths,
            )
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = empty_roots
    # The empty lists are parsed as resources: only their content counts.
    parsed = empty_roots("gateway-one", ROOT_CHECK_PATHS)
    assert all(item.resource is not None for item in parsed)
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert set(coordinator.resources) == ANSWERING
        start = client.get_resources_bulk.await_count
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 1
        report = _probe_report(hass, coordinator)
        assert report["root_check_result"] == "no_data"
        assert report["reading_single_readings"] is True
        assert coordinator.rescan_result is None
        # No discovery: only the check and the readings in use were read.
        assert all(
            tuple(call[0][1]) == ROOT_CHECK_PATHS or set(call[0][1]) <= ANSWERING
            for call in client.get_resources_bulk.await_args_list[start:]
        )
        assert set(coordinator.resources) == ANSWERING
        # The next check follows an hour later, as after a refusal.
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 2
    await coordinator.async_shutdown()
