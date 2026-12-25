"""REC16: the cloud access heals itself after a long outage of name resolution.

On 11 Dec 2026 the name resolution of the Home Assistant host failed for
about five hours: every cloud address, the sign-in service included, could
not be resolved, while the gateway on the local network kept answering. The
access token expired in the middle of it. Synthetic replay: no real address,
token or identifier.
"""

import socket
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.abc import AbstractResolver, ResolveResult

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    Gateway,
    PointTClient,
    Resource,
    ResourceMetadata,
    RetryPolicy,
    ServiceUnavailable,
    TokenManager,
)
from custom_components.bosch_buderus_heating.pointt.session_manager import (
    NOT_SENT_RETRIES,
    REFRESH_RETRY_MAXIMUM_SECONDS,
)
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry
from tests.test_pointt_transport_and_client import serve

ROOT = "custom_components.bosch_buderus_heating"
PATH = "/heatingCircuits/hc1/roomtemperature"
OUTAGE_SECONDS = 5 * 3600
CYCLE_SECONDS = 60


class _HostResolver(AbstractResolver):
    """Resolves the test host only while the name resolution works."""

    def __init__(self) -> None:
        self.working = True
        self.attempts = 0

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        self.attempts += 1
        if not self.working:
            # What the host's resolver said all night: no answer at all.
            raise OSError(-3, "Try again")
        return [
            ResolveResult(
                hostname=host,
                host="127.0.0.1",
                port=port,
                family=socket.AF_INET,
                proto=0,
                flags=socket.AI_NUMERICHOST,
            )
        ]

    async def close(self) -> None:
        return None


def _answer(value: float) -> list[dict[str, object]]:
    return [
        {
            "gatewayId": "gateway",
            "resourcePaths": [
                {
                    "resourcePath": PATH,
                    "serverStatus": 200,
                    "gatewayResponse": {
                        "status": 200,
                        "payload": {"value": value, "type": "floatValue", "unit": "C"},
                    },
                }
            ],
        }
    ]


@pytest.mark.usefixtures("socket_enabled")
async def test_cloud_returns_after_hours_without_name_resolution(hass):
    """Sign-in and readings come back by themselves, within the usual waits."""
    now = 1000.0
    wall = [1_000_000.0]
    resolver = _HostResolver()
    gateway_requests = []
    persisted = []

    async def bulk(request):
        gateway_requests.append(request.method)
        return web.json_response(_answer(21))

    async def refresh(refresh_token, *, answer_timeout=None):
        if not resolver.working:
            # pointt/auth.py: a connection that could not be made.
            raise ServiceUnavailable(request_sent=False)
        assert refresh_token == "refresh"
        return AuthTokens("renewed", "refresh-2", wall[0] + 3600)

    oauth = AsyncMock()
    oauth.refresh.side_effect = refresh
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    # The access token ends one hour into the outage.
    manager = TokenManager(
        oauth,
        AuthTokens("valid", "refresh", wall[0] + 3600),
        persisted.append,
        clock=lambda: wall[0],
        retry_clock=lambda: now,
        sleep=AsyncMock(),
    )
    async with (
        serve([("POST", "/bulk", bulk)]) as url,
        aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                resolver=resolver, use_dns_cache=False, force_close=True
            )
        ) as session,
    ):
        client = PointTClient(
            session,
            manager,
            base_url=url.replace("127.0.0.1", "localhost"),
            retry_policy=RetryPolicy(base_delay=0, maximum_delay=0),
        )
        coordinator = BoschBuderusDataUpdateCoordinator(
            hass, client, Gateway("gateway"), entry
        )
        original = Resource(
            PATH,
            value=20,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
        )
        coordinator.resources = {PATH: original}
        coordinator.data = {PATH: ResourceSnapshot(original, True, datetime.now(UTC))}
        coordinator._paths_by_group = {PollGroup.FAST: (PATH,)}
        coordinator._next_update = {PollGroup.FAST: 0}
        with (
            patch(ROOT + ".coordinator.monotonic", side_effect=lambda: now),
            patch.object(entry, "async_start_reauth") as reauth,
            patch.object(hass.config_entries, "async_schedule_reload") as reload_entry,
        ):
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            assert len(gateway_requests) == 1

            resolver.working = False
            started = now
            while now - started < OUTAGE_SECONDS:
                now += CYCLE_SECONDS
                wall[0] += CYCLE_SECONDS
                await coordinator.async_refresh()
                assert not coordinator.last_update_success
            # No request reached anything, and the waits kept the attempts
            # few: the gateway breaker and the sign-in wait both hold.
            assert len(gateway_requests) == 1
            pauses = OUTAGE_SECONDS / APP_READ_PLAN.circuit_open.total_seconds()
            assert resolver.attempts <= pauses + APP_READ_PLAN.circuit_failures
            sign_in_waits = OUTAGE_SECONDS / REFRESH_RETRY_MAXIMUM_SECONDS
            assert oauth.refresh.await_count <= (1 + NOT_SENT_RETRIES) * (
                sign_in_waits + 4
            )
            assert manager.tokens.access_token == "valid"
            assert not manager.refresh_rejected

            # The name resolution works again; nothing else changes.
            resolver.working = True
            back = now
            while not coordinator.last_update_success:
                # At most one sign-in wait: the gateway breaker of the first
                # hour has long ended, and no reading counted against it later.
                assert now - back <= REFRESH_RETRY_MAXIMUM_SECONDS + CYCLE_SECONDS, (
                    "the cloud access did not heal itself"
                )
                now += CYCLE_SECONDS
                wall[0] += CYCLE_SECONDS
                await coordinator.async_refresh()
            snapshot = coordinator.data[PATH]
            assert snapshot.available
            assert snapshot.freshness is Freshness.FRESH
            assert snapshot.resource.value == 21
            assert manager.tokens.access_token == "renewed"
            assert [tokens.refresh_token for tokens in persisted] == ["refresh-2"]
            assert coordinator._gateway_failure_count == 0
            reauth.assert_not_called()
            reload_entry.assert_not_called()
        await coordinator.async_shutdown()
