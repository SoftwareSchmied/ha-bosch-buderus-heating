"""P85 (P84 #5): the "Discovered" check keeps the certificate, not a verdict.

P81 hides the notice of an announced gateway when one TLS handshake shows a
certificate a saved local access confirmed, and keeps the result for
``CHECK_INTERVAL`` (five minutes). It kept only yes or no: after a local
access was removed, its gateway's announcements stayed hidden for up to five
minutes, and after one was added a notice could still show. Now the
certificate is kept and compared with the saved accesses each time, still
with one handshake per address and interval.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import local_address as address
from custom_components.bosch_buderus_heating.local_probe import LocalEndpoint
from tests.test_local_address import MOVED, fake_access

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

OWN = fake_access("own", "01" * 32, host="gateway.example.invalid")
OTHER = fake_access("other", "02" * 32, host="192.168.2.2")


@pytest.fixture
def setup(monkeypatch):
    """Saved accesses the test changes, a fixed clock and a counted
    handshake that presents the certificate of ``OWN``."""
    state = {"accesses": [OWN, OTHER], "handshakes": [], "now": 1000.0}
    monkeypatch.setattr(address, "_accesses", lambda hass: iter(state["accesses"]))
    monkeypatch.setattr(address, "monotonic", lambda: state["now"])

    async def handshake(endpoint):
        state["handshakes"].append(endpoint)
        return b"\x01" * 32

    monkeypatch.setattr(address, "_handshake", handshake)
    return state


async def known(hass):
    return await address.announced_gateway_known(hass, (LocalEndpoint(MOVED),))


async def test_a_removed_access_no_longer_hides_its_gateway(hass, setup):
    assert await known(hass)
    # The access of that gateway is removed; another one stays.
    setup["accesses"] = [OTHER]
    setup["now"] += 10
    assert not await known(hass)
    # Within the interval, without a second handshake.
    assert setup["handshakes"] == [LocalEndpoint(MOVED)]


async def test_an_added_access_hides_its_gateway_at_once(hass, setup):
    setup["accesses"] = [OTHER]
    assert not await known(hass)
    setup["accesses"] = [OTHER, OWN]
    setup["now"] += 10
    assert await known(hass)
    assert setup["handshakes"] == [LocalEndpoint(MOVED)]
    # After the interval the address is checked anew.
    setup["now"] += address.CHECK_INTERVAL
    assert await known(hass)
    assert len(setup["handshakes"]) == 2


async def test_an_address_without_a_handshake_stays_unknown(hass, setup, monkeypatch):
    async def nothing(endpoint):
        setup["handshakes"].append(endpoint)

    monkeypatch.setattr(address, "_handshake", nothing)
    assert not await known(hass)
    assert not await known(hass)
    assert setup["handshakes"] == [LocalEndpoint(MOVED)]
