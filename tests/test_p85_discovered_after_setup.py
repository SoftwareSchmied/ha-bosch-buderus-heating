"""P85 (P84 #4): a discovery notice closes once its gateway is set up.

A local access saved under a host name (or another address) left the notice
of its gateway's announcement open after the setup: only notices whose
address the access uses literally were closed. Now a notice whose address
presents the certificate confirmed at the setup closes as well (the check of
P81: the certificate kept from the announcement, or one handshake without a
request or token). A notice of another gateway, and one the user advanced,
stay.

Synthetic gateways on loopback present real certificates; the setup runs
through the real dialogs.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import local_flow as flow
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_local_address import MOVED, OTHER, access
from tests.test_local_address import down as down
from tests.test_local_address import lan as lan
from tests.test_local_discovery import discover, finish_options
from tests.test_local_flow import journal as journal
from tests.test_local_flow import registered, submit
from tests.test_local_flow import supported as supported
from tests.test_local_transport import certificates as certificates

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


def pinned_setup(monkeypatch, certificates, certificate=0):
    """The setup confirms a loopback certificate for the data port."""
    original = flow.inspect_local_certificate

    async def pinned(context, role, *, is_current, budget):
        observed = await original(context, role, is_current=is_current, budget=budget)
        return replace(observed, sha256=certificates[certificate][1])

    monkeypatch.setattr(flow, "inspect_local_certificate", pinned)


def pending(hass):
    return {
        r["flow_id"] for r in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    }


@pytest.mark.parametrize("advanced", [False, True])
async def test_the_notice_of_the_set_up_gateway_closes(
    hass, supported, journal, lan, down, monkeypatch, certificates, advanced
):
    entry, management, _, target = registered(hass)
    down["down"] = False
    await lan.start(MOVED, 0)  # the gateway being set up
    await lan.start(OTHER, 1)  # another gateway
    own = await discover(hass, host=MOVED, hostname="renamed.example.invalid.")
    other = await discover(
        hass, name="another", host=OTHER, hostname="other.example.invalid."
    )
    assert own["type"] == other["type"] == FlowResultType.FORM
    if advanced:
        own = await submit(
            hass, hass.config_entries.flow, own, {"owner": entry.entry_id}
        )
    pinned_setup(monkeypatch, certificates)
    await finish_options(hass, entry, target)
    # Saved under its host name, not the announced address.
    local = next(
        key
        for key, item in management.current().connections.items()
        if item.kind == "k40_local"
    )
    assert access(management, local).endpoint.host == "gateway.example.invalid"
    assert (own["flow_id"] in pending(hass)) is advanced
    assert other["flow_id"] in pending(hass)
    # Only handshakes, never a request or a token.
    assert not lan.requests
    assert set(lan.handshakes) <= {MOVED, OTHER}
