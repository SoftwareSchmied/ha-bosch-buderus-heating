"""P84: \"Entdeckt\" of P81 (#169) against synthetic gateways on loopback.

A notice is hidden only when one TLS handshake shows the certificate a saved
local access confirmed. A gateway that stalls, speaks no TLS or presents a
foreign certificate keeps the notice; addresses outside the home network are
never contacted; concurrent announcements share one handshake; a result is
kept for ``CHECK_INTERVAL`` of simulated time, then checked anew.
"""

from __future__ import annotations

import asyncio
import ipaddress
from contextlib import suppress

import pytest
from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.bosch_buderus_heating import local_address as address
from custom_components.bosch_buderus_heating import local_transport as transport
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_flow import discovery_unique_id
from custom_components.bosch_buderus_heating.local_probe import SERVICE_TYPE
from tests.ha_test_helpers import MockConfigEntry
from tests.test_local_address import MOVED, configured, issues
from tests.test_local_address import down as down
from tests.test_local_address import lan as lan
from tests.test_local_discovery import discover
from tests.test_local_flow import journal as journal
from tests.test_local_flow import supported as supported
from tests.test_local_transport import certificates as certificates

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

ULA = "fd00::50"
PUBLIC = "203.0.113.50"


@pytest.fixture
def clock(monkeypatch):
    now = [5000.0]
    monkeypatch.setattr(address, "monotonic", lambda: now[0])
    return now


@pytest.fixture
async def silent(lan, monkeypatch):
    """Gateways that accept TCP but stall or answer without TLS."""
    servers, handlers = [], []

    async def start(announced: str, answer: bytes | None):
        async def handle(reader, writer):
            handlers.append(asyncio.current_task())
            lan.handshakes.append(announced)
            if answer is None:
                with suppress(Exception):
                    await asyncio.sleep(30)
            else:
                writer.write(answer)
                with suppress(OSError):
                    await writer.drain()
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        servers.append(server)
        lan.routes[announced] = server.sockets[0].getsockname()[1]

    monkeypatch.setattr(transport, "CONNECT_TIMEOUT", 0.3)
    monkeypatch.setattr(transport, "INSPECTION_TIMEOUT", 1.0)
    yield start
    for handler in handlers:
        handler.cancel()
    for server in servers:
        server.close()
        with suppress(Exception):
            await asyncio.wait_for(server.wait_closed(), 1)


def announcement(*hosts: str, name: str = "announced") -> ZeroconfServiceInfo:
    addresses = [ipaddress.ip_address(host) for host in hosts]
    return ZeroconfServiceInfo(
        ip_address=addresses[0],
        ip_addresses=addresses,
        port=9443,
        hostname=f"{name}.example.invalid.",
        type=SERVICE_TYPE,
        name=f"{name}.{SERVICE_TYPE}",
        properties={},
    )


async def announce(hass, info):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=info
    )


async def settled():
    # The loopback server notes a handshake once its handler runs.
    await asyncio.sleep(0.2)


def close_notices(hass):
    for progress in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        hass.config_entries.flow.async_abort(progress["flow_id"])


@pytest.mark.parametrize(
    "answer",
    [None, b"HTTP/1.1 400 Bad Request\r\n\r\n", b""],
    ids=["stalls", "no_tls", "closes"],
)
async def test_a_gateway_without_a_usable_handshake_keeps_the_notice(
    hass,
    supported,
    journal,
    lan,
    down,
    monkeypatch,
    certificates,
    silent,
    clock,
    answer,
):
    _, management, _ = await configured(hass, monkeypatch, certificates)
    before = management.current()
    down["down"] = False
    await silent(MOVED, answer)
    result = await discover(hass, host=MOVED, hostname="renamed.example.invalid.")
    assert result["type"] == FlowResultType.FORM
    close_notices(hass)
    # Within the interval the failed check is not repeated.
    clock[0] += address.CHECK_INTERVAL - 1
    result = await discover(hass, host=MOVED, hostname="renamed.example.invalid.")
    assert result["type"] == FlowResultType.FORM
    close_notices(hass)
    assert lan.handshakes == [MOVED]
    # After it, the address is checked once more.
    clock[0] += 1
    await discover(hass, host=MOVED, hostname="renamed.example.invalid.")
    close_notices(hass)
    assert lan.handshakes == [MOVED, MOVED] and not lan.requests
    assert not issues(hass) and management.current() == before


async def test_only_home_addresses_are_checked_ipv4_first_until_one_is_known(
    hass, supported, journal, lan, down, monkeypatch, certificates, clock
):
    _, _management, _ = await configured(hass, monkeypatch, certificates)
    down["down"] = False
    await lan.start(MOVED, 1)  # another device's certificate
    await lan.start(ULA, 0)  # the gateway's own one
    await lan.start(PUBLIC, 0)  # never contacted, whatever it presents
    result = await announce(hass, announcement(PUBLIC, ULA, MOVED))
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await settled()
    assert lan.handshakes == [MOVED, ULA] and not lan.requests
    # The kept result answers a repeated announcement without a handshake.
    result = await announce(hass, announcement(PUBLIC, ULA, MOVED, name="again"))
    assert result["reason"] == "already_configured"
    assert lan.handshakes == [MOVED, ULA]
    # Only a public address: no handshake, the notice stays.
    result = await announce(hass, announcement(PUBLIC, name="public"))
    assert result["type"] == FlowResultType.FORM
    assert lan.handshakes == [MOVED, ULA]


async def test_concurrent_announcements_share_one_handshake(
    hass, supported, journal, lan, down, monkeypatch, certificates, clock
):
    _, management, _ = await configured(hass, monkeypatch, certificates)
    before = management.current()
    down["down"] = False
    await lan.start(MOVED, 0)
    gate, entered = asyncio.Event(), asyncio.Event()
    original = address._handshake

    async def slow(endpoint):
        entered.set()
        await gate.wait()
        return await original(endpoint)

    monkeypatch.setattr(address, "_handshake", slow)
    flows = [
        hass.async_create_task(announce(hass, announcement(MOVED, name=f"n{n}")))
        for n in range(4)
    ]
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.sleep(0.05)
    assert not any(flow.done() for flow in flows)
    gate.set()
    results = await asyncio.wait_for(asyncio.gather(*flows), 10)
    await settled()
    assert {r["reason"] for r in results} == {"already_configured"}
    assert lan.handshakes == [MOVED] and not lan.requests
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert management.current() == before


async def test_a_cancelled_check_releases_the_budget_lock(
    hass, supported, journal, lan, down, monkeypatch, certificates, clock
):
    # Home Assistant stops while a check waits for the gateway: the next
    # announcement is checked normally.
    await configured(hass, monkeypatch, certificates)
    down["down"] = False
    await lan.start(MOVED, 0)
    gate = asyncio.Event()
    original = address._handshake

    async def stalled(endpoint):
        await gate.wait()
        return await original(endpoint)

    monkeypatch.setattr(address, "_handshake", stalled)
    task = hass.async_create_task(
        address.announced_gateway_known(hass, (address.LocalEndpoint(MOVED),))
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.setattr(address, "_handshake", original)
    assert not address._checks(hass).lock.locked()
    assert (
        address._checks(hass).recent_certificate(address.LocalEndpoint(MOVED)) is None
    )
    result = await announce(hass, announcement(MOVED))
    assert result["reason"] == "already_configured"
    await settled()
    assert lan.handshakes == [MOVED]


async def test_an_ignored_announcement_ends_before_any_handshake(
    hass, supported, journal, lan, down, monkeypatch, certificates, clock
):
    """RV5: a second gateway whose notice was ignored announces itself
    again: the flow ends at once, without a TLS handshake that would also
    use the shared budget of the address checks."""
    await configured(hass, monkeypatch, certificates)
    down["down"] = False
    await lan.start(MOVED, 1)  # another gateway, not set up
    ignored = announcement(MOVED, name="ignored")
    MockConfigEntry(
        domain=DOMAIN, source=SOURCE_IGNORE, unique_id=discovery_unique_id(ignored)
    ).add_to_hass(hass)
    result = await announce(hass, ignored)
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    await settled()
    assert lan.handshakes == [] and not lan.requests
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    # A notice that was not ignored is still checked and shown.
    result = await announce(hass, announcement(MOVED, name="shown"))
    assert result["type"] == FlowResultType.FORM
    await settled()
    assert lan.handshakes == [MOVED]
