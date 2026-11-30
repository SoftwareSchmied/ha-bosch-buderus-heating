"""How often the fault sources are read while notifications are active (X78)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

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
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry

NOTIFICATIONS = "/notifications"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
FAULT = {"ccd": "6249", "fc": "12", "occurrenceId": "f"}
# Maintenance interval expired (class 18: a maintenance message).
MAINTENANCE = {"ccd": "1018", "fc": "18", "occurrenceId": "m"}


def _list(*entries: dict[str, str]) -> Resource:
    return Resource(
        NOTIFICATIONS,
        values=entries,
        has_values=True,
        metadata=ResourceMetadata(resource_type="errorList"),
    )


def _plant(hass, profile: PollingProfile, *entries: dict[str, str]):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type="K40RF"), entry, profile
    )
    coordinator.update_interval = None
    listed = _list(*entries)
    outdoor = Resource(
        OUTDOOR,
        value=5.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    now = datetime.now(UTC)
    coordinator.resources = {NOTIFICATIONS: listed, OUTDOOR: outdoor}
    coordinator.data = {
        path: ResourceSnapshot(item, True, now)
        for path, item in coordinator.resources.items()
    }
    coordinator._paths_by_group = {
        PollGroup.NOTIFICATIONS: (NOTIFICATIONS,),
        PollGroup.FAST: (OUTDOOR,),
    }
    coordinator.last_update_success = True
    coordinator.faults.process_resources({NOTIFICATIONS: listed})

    def read(gateway_id, paths, *args, **kwargs):
        return tuple(
            BatchItemResult(
                "gateway-one",
                path,
                200,
                resource=coordinator.resources[path],
            )
            for path in paths
        )

    client.get_resources_bulk.side_effect = read
    return coordinator, client


async def _fault_reads(coordinator, client, minutes: int) -> int:
    clock = [1000.0]
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.monotonic",
        side_effect=lambda: clock[0],
    ):
        for _ in range(minutes):
            await coordinator.async_refresh()
            clock[0] += 60.0
    return sum(
        NOTIFICATIONS in call.args[1]
        for call in client.get_resources_bulk.await_args_list
    )


@pytest.mark.parametrize(
    "profile,entries,reads,interval",
    [
        # A real fault: every minute, with the cloud-friendly profile every two.
        (PollingProfile.STANDARD, (FAULT,), 10, 60),
        (PollingProfile.CLOUD_FRIENDLY, (FAULT,), 5, 120),
        # A maintenance message alone keeps the group's five minutes.
        (PollingProfile.STANDARD, (MAINTENANCE,), 2, 300),
        (PollingProfile.CLOUD_FRIENDLY, (MAINTENANCE,), 2, 300),
        (PollingProfile.STANDARD, (), 2, 300),
        # A fault beside the maintenance message counts.
        (PollingProfile.STANDARD, (MAINTENANCE, FAULT), 10, 60),
    ],
)
async def test_the_fault_sources_are_read_faster_only_for_a_real_fault(
    hass, profile, entries, reads, interval
) -> None:
    coordinator, client = _plant(hass, profile, *entries)
    assert len(coordinator.faults.active) == len(entries)
    assert await _fault_reads(coordinator, client, 10) == reads
    summary = coordinator.diagnostics_summary()
    assert summary["notification_poll_interval_seconds"] == interval


async def test_the_hold_of_the_fault_state_follows_that_interval(hass) -> None:
    """X78: a maintenance message no longer shortens the hold of the last
    confirmed state to three minutes."""
    confirmed = datetime.now(UTC)
    coordinator, _ = _plant(hass, PollingProfile.STANDARD, MAINTENANCE)
    assert coordinator._fault_state_limit(confirmed) >= timedelta(minutes=15)
    coordinator, _ = _plant(hass, PollingProfile.STANDARD, FAULT)
    assert coordinator._fault_state_limit(confirmed) < timedelta(minutes=4)
    coordinator, _ = _plant(hass, PollingProfile.CLOUD_FRIENDLY, FAULT)
    limit = coordinator._fault_state_limit(confirmed)
    assert timedelta(minutes=6) <= limit < timedelta(minutes=7)
