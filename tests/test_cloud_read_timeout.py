"""P03.1: a cloud read waits up to 60 s, a write 30 s (B-13, A-26).

Real polling cycles against a local HTTP server with the limits scaled down
to tenths of a minute (a read 0.6 s, a write 0.3 s): an answer after 0.45 s
(45 s at full scale) is read, a hanging cloud still ends the cycle, counts for
the breaker and halves the batches of an iCom gateway.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    PointTClient,
    Resource,
    ResourceMetadata,
    RetryPolicy,
    transport,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry
from tests.test_pointt_transport_and_client import serve

pytestmark = pytest.mark.usefixtures("socket_enabled")

PATHS = tuple(f"/system/sensors/temperatures/synthetic{n:02}" for n in range(20))


@pytest.fixture(autouse=True)
def scaled_timeouts(monkeypatch):
    monkeypatch.setattr(transport, "READ_TOTAL_TIMEOUT", 0.6)
    monkeypatch.setattr(transport, "WRITE_TOTAL_TIMEOUT", 0.3)


class SlowCloud:
    def __init__(self) -> None:
        self.delay = 0.45
        self.requests = 0

    async def bulk(self, request: web.Request) -> web.Response:
        self.requests += 1
        body = await request.json()
        await asyncio.sleep(self.delay)
        return web.json_response(
            [
                {
                    "gatewayId": "synthetic",
                    "resourcePaths": [
                        {
                            "resourcePath": path,
                            "serverStatus": 200,
                            "gatewayResponse": {
                                "status": 200,
                                "payload": {"value": 2, "type": "floatValue"},
                            },
                        }
                        for path in body[0]["resourcePaths"]
                    ],
                }
            ]
        )


def _coordinator(hass, client, device_type):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("synthetic", device_type=device_type), entry
    )
    coordinator.resources = {
        path: Resource(
            path, value=1, has_value=True, metadata=ResourceMetadata("floatValue")
        )
        for path in PATHS
    }
    coordinator.data = {
        path: ResourceSnapshot(resource, True, datetime.now(UTC))
        for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: PATHS}
    coordinator.last_update_success = True
    return coordinator


@pytest.mark.parametrize(("device_type", "halved"), [("icom", 15), ("MX300", 30)])
async def test_a_slow_answer_is_read_and_a_hanging_cloud_ends_the_cycle(
    hass, device_type, halved
) -> None:
    cloud = SlowCloud()
    async with (
        serve([("POST", "/bulk", cloud.bulk)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(
            session,
            "synthetic",
            base_url=url,
            retry_policy=RetryPolicy(base_delay=0.0, maximum_delay=0.0),
        )
        coordinator = _coordinator(hass, client, device_type)
        # 45 s at full scale: answered within the read limit.
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert all(coordinator.data[path].resource.value == 2 for path in PATHS)
        assert cloud.requests == 1

        # The cloud hangs: the read ends at its limit, once repeated.
        cloud.delay = 1.5
        coordinator._next_update = {}
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert cloud.requests == 3
        outcomes = client.metrics.snapshot()["outcomes"]
        assert outcomes == {"success": 1, "timeout": 2}
        # The breaker counts the failed cycle as before; the readings stay
        # shown within their validity limit (no answer, not ended).
        assert coordinator._gateway_failure_count == 1
        assert not any(coordinator.data[path].ended for path in PATHS)
        if coordinator._icom_bulk is not None:
            assert coordinator._icom_bulk.size == halved
