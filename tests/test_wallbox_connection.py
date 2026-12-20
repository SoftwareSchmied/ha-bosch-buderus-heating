"""P19.4: the Wi-Fi and LAN connection state of a wallbox gateway.

Synthetic data only: a fake client answers the two state paths. These tests
show the allowlist and the reading rules, not the values a real wallbox
reports (expected, untested on a real wallbox).
"""

import copy
import json
import logging
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest

from custom_components.bosch_buderus_heating.pointt import Gateway, PointTClient
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceForbidden,
    ResourceNotFound,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.wallbox_paths import (
    GATEWAY_READ_PATHS,
    GATEWAY_STATE_PATHS,
)
from custom_components.bosch_buderus_heating.wallbox import WallboxCoordinator
from custom_components.bosch_buderus_heating.wallbox_connection import (
    MAX_STATE_LENGTH,
)
from custom_components.bosch_buderus_heating.wallbox_entities import (
    SPECS,
    WallboxReading,
    cached_view,
)
from tests.test_wallbox_controls import GW, FakeWallbox, config, fixture

ROOT = "custom_components.bosch_buderus_heating"
WIFI, LAN = GATEWAY_STATE_PATHS
# L-30: the brand of the gateway, read like a state; not answered here.
BRAND = GATEWAY_READ_PATHS[-1]


def _spec(key):
    return next(spec for spec in SPECS if spec.key == key)


def state(path, value):
    return {"id": path, "type": "stringValue", "writeable": 0, "value": value}


class GatewayWallbox(FakeWallbox):
    """The fake wallbox, also answering the state paths of its gateway."""

    def __init__(self, data, gateway=None):
        super().__init__(data)
        self.gateway = gateway or {}

    async def get_wallbox_gateway_state(self, gateway, path):
        assert path in GATEWAY_READ_PATHS
        self.calls.append(("GET", path))
        self._fail(path)
        if path not in self.gateway:
            raise ResourceNotFound(path, 404)
        return copy.deepcopy(self.gateway[path])


async def started(hass, gateway, *, wanted=True):
    fake = GatewayWallbox(fixture(), gateway)
    coordinator = WallboxCoordinator(
        hass, fake, Gateway(GW, device_type="commodule"), config(hass)
    )
    await coordinator.async_refresh()
    if wanted:
        coordinator.want_leaves()
        await coordinator.async_refresh()
    return coordinator, fake


def asked(fake, path):
    return sum(call == ("GET", path) for call in fake.calls)


async def test_a_reported_state_shows_as_reported(hass):
    coordinator, fake = await started(
        hass, {WIFI: state(WIFI, "connected"), LAN: state(LAN, "disconnected")}
    )
    view = cached_view(coordinator)
    assert _spec("wifi_state").creatable(view)
    assert _spec("lan_state").creatable(view)
    assert WallboxReading(coordinator, _spec("wifi_state")).native_value == "connected"
    assert (
        WallboxReading(coordinator, _spec("lan_state")).native_value == "disconnected"
    )
    for key in ("wifi_state", "lan_state"):
        assert _spec(key).enabled is False
        assert _spec(key).category.value == "diagnostic"
    assert asked(fake, WIFI) == asked(fake, LAN) == 1


async def test_nothing_is_asked_before_the_platforms_want_it(hass):
    coordinator, fake = await started(
        hass, {WIFI: state(WIFI, "connected")}, wanted=False
    )
    for _ in range(3):
        await coordinator.async_refresh()
    assert asked(fake, WIFI) == 0


@pytest.mark.parametrize(
    "path",
    [
        "/gateway/wifi/mac",
        "/gateway/wifi/ssid",
        "/gateway/eth0/mac",
        "/gateway/uuid",
        "/gateway/wifi/state/../ssid",
        "gateway/wifi/state",
        "/rest/v1/cp0/info",
    ],
)
async def test_the_client_reads_the_two_state_paths_only(path):
    async with aiohttp.ClientSession() as session:
        client = PointTClient(session, "synthetic")
        client._request = AsyncMock(return_value={})
        with pytest.raises(ValueError):
            await client.get_wallbox_gateway_state(GW, path)
        assert not client._request.await_count
        await client.get_wallbox_gateway_state(GW, WIFI)
        await client.get_wallbox_gateway_state(GW, LAN)
        assert [call.args for call in client._request.await_args_list] == [
            ("GET", f"gateways/{GW}/resource/gateway/wifi/state"),
            ("GET", f"gateways/{GW}/resource/gateway/eth0/state"),
        ]


def test_the_allowlist_holds_no_network_names_or_addresses():
    assert GATEWAY_STATE_PATHS == ("/gateway/wifi/state", "/gateway/eth0/state")
    assert not any(
        word in path
        for path in GATEWAY_STATE_PATHS
        for word in ("mac", "ssid", "uuid", "ip")
    )


async def test_a_missing_path_creates_nothing_and_warns_nothing(hass, caplog):
    caplog.set_level(logging.WARNING)
    coordinator, fake = await started(hass, {LAN: state(LAN, "connected")})
    view = cached_view(coordinator)
    assert not _spec("wifi_state").creatable(view)
    assert _spec("lan_state").creatable(view)
    assert coordinator.connection.errors == {WIFI: "http_404", BRAND: "http_404"}
    assert not [record for record in caplog.records if "wifi" in record.getMessage()]
    # Not asked again, also while an entity would show it ...
    release = coordinator.demand_leaf(WIFI)
    coordinator.connection.next_due.clear()
    for _ in range(3):
        await coordinator.async_refresh()
    release()
    assert asked(fake, WIFI) == 1
    # ... until the wallbox reports new software.
    fake.info(softwareVersion="5.2.0")
    coordinator._next.clear()
    await coordinator.async_refresh()
    assert asked(fake, WIFI) == 2


@pytest.mark.parametrize(
    "value",
    ["x" * (MAX_STATE_LENGTH + 1), "", "  ", 1, None, True, ["connected"], "a\nb"],
)
async def test_an_unusable_value_creates_no_entity(hass, value):
    coordinator, _ = await started(hass, {WIFI: state(WIFI, value)})
    assert not _spec("wifi_state").creatable(cached_view(coordinator))
    assert WallboxReading(coordinator, _spec("wifi_state")).native_value is None


async def test_an_answer_for_another_path_is_refused(hass):
    coordinator, _ = await started(hass, {WIFI: state("/gateway/wifi/ssid", "x")})
    # X83: an unusable answer is asked again later; 404 stays refused.
    assert coordinator.connection.errors == {LAN: "http_404", BRAND: "http_404"}
    assert coordinator.connection.retry == {WIFI: "invalid_payload"}
    assert not _spec("wifi_state").creatable(cached_view(coordinator))


async def test_a_state_is_read_again_only_while_shown(hass):
    with (
        patch(ROOT + ".wallbox.monotonic", return_value=100) as now,
        patch(ROOT + ".wallbox_connection.monotonic", return_value=100) as later,
    ):
        coordinator, fake = await started(hass, {WIFI: state(WIFI, "connected")})
        assert asked(fake, WIFI) == 1
        # Not shown by an enabled entity: not read again, and outdated after
        # twice the information interval.
        for step in (900, 1801):
            now.return_value = later.return_value = 100 + step
            await coordinator.async_refresh()
        assert asked(fake, WIFI) == 1
        assert WallboxReading(coordinator, _spec("wifi_state")).native_value is None
        release = coordinator.demand_leaf(WIFI)
        now.return_value = later.return_value = 100 + 1802
        await coordinator.async_refresh()
        assert asked(fake, WIFI) == 2
        fake.gateway[WIFI] = state(WIFI, "disconnected")
        # Read again in the information interval (15 minutes), not before.
        now.return_value = later.return_value = 100 + 1802 + 600
        await coordinator.async_refresh()
        assert asked(fake, WIFI) == 2
        now.return_value = later.return_value = 100 + 1802 + 900
        await coordinator.async_refresh()
        assert asked(fake, WIFI) == 3
        reading = WallboxReading(coordinator, _spec("wifi_state"))
        assert reading.native_value == "disconnected"
        release()


async def test_a_transport_failure_ends_the_reads_but_not_the_wallbox(hass):
    fake = GatewayWallbox(fixture(), {WIFI: state(WIFI, "connected")})
    fake.errors[WIFI] = [ServiceUnavailable(503)]
    coordinator = WallboxCoordinator(
        hass, fake, Gateway(GW, device_type="commodule"), config(hass)
    )
    coordinator.want_leaves()
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.connection.errors == {}
    assert asked(fake, LAN) == 0
    await coordinator.async_refresh()
    assert coordinator.connection_state(WIFI) == "connected"


async def test_a_refused_path_is_kept_as_refused(hass):
    fake = GatewayWallbox(fixture(), {})
    fake.errors[WIFI] = ResourceForbidden(WIFI, 403)
    coordinator = WallboxCoordinator(
        hass, fake, Gateway(GW, device_type="commodule"), config(hass)
    )
    coordinator.want_leaves()
    await coordinator.async_refresh()
    assert coordinator.connection.errors == {
        WIFI: "http_403",
        LAN: "http_404",
        BRAND: "http_404",
    }


@pytest.mark.parametrize(
    "error",
    [ResourcePreconditionRequired(WIFI, 428), ResourcePasswordChanged(WIFI, 423)],
)
async def test_a_gateway_wide_refusal_is_asked_again(hass, error):
    """X83 in real cycles: 428 and 423 concern the whole gateway, not one
    path; the state is asked again in the next information interval and its
    entity appears once it answers."""
    with (
        patch(ROOT + ".wallbox.monotonic", return_value=100) as now,
        patch(ROOT + ".wallbox_connection.monotonic", return_value=100) as later,
    ):
        fake = GatewayWallbox(fixture(), {WIFI: state(WIFI, "connected")})
        fake.errors[WIFI] = [error]
        coordinator = WallboxCoordinator(
            hass, fake, Gateway(GW, device_type="commodule"), config(hass)
        )
        coordinator.want_leaves()
        await coordinator.async_refresh()
        assert coordinator.connection.errors == {LAN: "http_404", BRAND: "http_404"}
        assert coordinator.connection.retry == {WIFI: f"http_{error.status}"}
        assert not _spec("wifi_state").creatable(cached_view(coordinator))
        # Not before the information interval.
        now.return_value = later.return_value = 100 + 600
        await coordinator.async_refresh()
        assert asked(fake, WIFI) == 1
        now.return_value = later.return_value = 100 + 900
        await coordinator.async_refresh()
        assert asked(fake, WIFI) == 2
        assert coordinator.connection.retry == {}
        assert coordinator.connection_state(WIFI) == "connected"
        assert _spec("wifi_state").creatable(cached_view(coordinator))


async def test_the_diagnostics_name_paths_never_states(hass):
    coordinator, _ = await started(
        hass, {WIFI: state(WIFI, "connected-private"), LAN: state(LAN, "up")}
    )
    report = coordinator.diagnostics()
    assert report["connection"] == {
        "known": [LAN, WIFI],
        "refused": {BRAND: "http_404"},
        "retrying": {},
        "polled": [],
    }
    text = json.dumps(report)
    assert "connected-private" not in text
    assert '"up"' not in text
