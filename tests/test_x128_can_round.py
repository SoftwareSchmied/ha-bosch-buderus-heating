"""X128: on an iCom gateway on a CAN bus, the readings of the CAN system and
the iCom hot water reads come in a discovery round of their own, before the
reads below refused sections and the readings the cloud does not list.

A failed request in the CAN round fails the discovery, which is repeated, so
the CAN readings are not left unread until the next start. A failed request
in the later round stops only that round; what was found stays. The tree is
the synthetic iCom fixture with the readings of a CAN system.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.discovery import (
    LATE_CONTAINER_CHILDREN,
    DiscoveryDiagnostics,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    RequestTimeout,
    Resource,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.pointt.parsers import resource_error
from tests.ha_test_helpers import MockConfigEntry
from tests.test_icom_legacy_bus_readings import (
    COMPRESSOR,
    DHW_PROGRAM,
    OUTDOOR,
    PROGRAM,
    plant,
)
from tests.test_precondition_428 import clock

GATEWAY_ID = "gateway-one"
LATE = frozenset(LATE_CONTAINER_CHILDREN["/heatSources"])
CAN_READS = frozenset({OUTDOOR, COMPRESSOR, PROGRAM})


class CanCloud:
    """Answers the synthetic CAN plant; a bulk request that contains a path
    of ``fail_with`` times out."""

    def __init__(self, fail_with: frozenset[str] = frozenset()) -> None:
        self.tree, self.forbidden = plant()
        self.fail_with = set(fail_with)
        self.batches: list[tuple[str, ...]] = []

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        paths = tuple(paths)
        self.batches.append(paths)
        if self.fail_with & set(paths):
            raise RequestTimeout()
        results = []
        for path in paths:
            if path in self.tree:
                results.append(BatchItemResult(gateway, path, 200, self.tree[path]))
                continue
            status = 403 if path in self.forbidden else 404
            results.append(
                BatchItemResult(
                    gateway, path, status, error=resource_error(path, status)
                )
            )
        return tuple(results)

    async def get(self, gateway: str, path: str, **_kwargs) -> Resource:
        if path in self.tree:
            return self.tree[path]
        raise ResourceNotFound(path, 404)

    def first_batch(self, paths: frozenset[str]) -> int:
        return min(
            index for index, batch in enumerate(self.batches) if paths & set(batch)
        )


def _client(cloud: CanCloud) -> AsyncMock:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    client.get_resource.side_effect = cloud.get
    return client


async def _discover(cloud: CanCloud, report: DiscoveryDiagnostics):
    return await async_discover_resources(
        _client(cloud),
        GATEWAY_ID,
        diagnostics=report,
        gateway=Gateway(GATEWAY_ID, device_type="icom"),
    )


async def test_the_can_readings_come_before_the_late_paths() -> None:
    cloud = CanCloud()
    report = DiscoveryDiagnostics()
    found = await _discover(cloud, report)
    assert CAN_READS | {DHW_PROGRAM} <= set(found)
    assert set(report.paths) >= LATE
    # No request mixes them; the CAN round is first.
    assert not any(
        (CAN_READS | {DHW_PROGRAM}) & set(batch) and LATE & set(batch)
        for batch in cloud.batches
    )
    assert cloud.first_batch(CAN_READS) < cloud.first_batch(LATE)
    assert cloud.first_batch(frozenset({DHW_PROGRAM})) < cloud.first_batch(LATE)
    assert report.stop_reason == "complete"


async def test_a_timeout_in_the_can_round_fails_the_discovery() -> None:
    cloud = CanCloud(fail_with=frozenset({OUTDOOR}))
    report = DiscoveryDiagnostics()
    with pytest.raises(RequestTimeout):
        await _discover(cloud, report)
    # The late round never ran.
    assert not any(LATE & set(batch) for batch in cloud.batches)


async def test_a_timeout_in_the_late_round_keeps_what_was_found() -> None:
    cloud = CanCloud(fail_with=LATE)
    report = DiscoveryDiagnostics()
    found = await _discover(cloud, report)
    assert CAN_READS | {DHW_PROGRAM} <= set(found)
    assert report.stop_reason == "complete"
    assert all(report.paths[path].bulk_result == "timeout" for path in LATE)
    assert not LATE & set(found)


async def test_a_timeout_in_the_can_round_is_repeated_over_real_cycles(
    hass: HomeAssistant,
) -> None:
    cloud = CanCloud(fail_with=frozenset({OUTDOOR}))
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, _client(cloud), Gateway(GATEWAY_ID, device_type="icom"), entry
    )
    with clock() as now:
        await coordinator.async_refresh()
        # The discovery failed: nothing half is shown, no CAN reading missing
        # for good.
        assert not coordinator.last_update_success
        assert not coordinator.resources
        assert OUTDOOR not in (coordinator.data or {})
        # The cloud answers again: the next attempt reads the CAN readings.
        cloud.fail_with.clear()
        now.now += 3600
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert CAN_READS | {DHW_PROGRAM} <= set(coordinator.resources)
        assert coordinator.data[OUTDOOR].available
    await coordinator.async_shutdown()
