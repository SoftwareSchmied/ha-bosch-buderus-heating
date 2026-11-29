"""X90: small items of the setup dialogs.

The iCom search of the setup ends within its own time budget, contacts only
home network addresses (tests/test_icom_address.py), the iCom forms offer the
typed passwords again after an error, and a listing with exactly one gateway
and no other device preselects it.
"""

from __future__ import annotations

from time import monotonic

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import icom_address, icom_client
from custom_components.bosch_buderus_heating.icom_address import (
    Candidate,
    setup_search,
)
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.icom_setup import IcomSetupError
from custom_components.bosch_buderus_heating.local_probe import (
    home_network_address,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from tests.test_cloud_setup import backend as backend
from tests.test_cloud_setup import connect_dialog, empty_entry, new_setup
from tests.test_icom_address import network
from tests.test_icom_local_only import loopback, open_form, submit
from tests.test_icom_source import GATEWAY_PASSWORD, PRIVATE_PASSWORD, gateway

__all__ = ("gateway", "loopback", "network")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


def _suggested(result) -> dict[str, object]:
    return {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }


def _default(result, name):
    key = next(key for key in result["data_schema"].schema if str(key) == name)
    return key.default() if callable(key.default) else None


async def test_the_setup_search_ends_within_its_own_budget(
    hass, gateway, network, monkeypatch
) -> None:
    announced, _calls = network
    gateway.hang = True  # a device that never answers
    announced.append(Candidate("127.0.0.1", gateway.port, "slow"))
    monkeypatch.setattr(icom_client, "REQUEST_TIMEOUT", 5.0)
    monkeypatch.setattr(icom_address, "SETUP_SEARCH_SECONDS", 0.5)
    started = monotonic()
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    # Cut within the check, not after the request's own 5 seconds.
    assert monotonic() - started < 3.0
    assert icom_address.diagnostics(hass)["checked"] == 1


@pytest.mark.parametrize(
    ("host", "home"),
    [
        ("192.168.1.10", True),
        ("10.1.2.3", True),
        ("172.20.0.5", True),
        ("169.254.3.4", True),
        ("127.0.0.1", False),
        ("203.0.113.5", False),
        ("224.0.0.251", False),
        ("0.0.0.0", False),
        ("gateway.local", False),
    ],
)
def test_only_home_network_addresses_are_candidates(host, home) -> None:
    assert home_network_address(host) is home


async def test_the_icom_setup_form_offers_the_typed_passwords_again(
    hass, gateway, loopback
) -> None:
    gateway.value(UUID_PATH, "999999")  # another gateway answers
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_other_id"}
    suggested = _suggested(result)
    assert suggested["gateway_password"] == GATEWAY_PASSWORD
    assert suggested["private_password"] == PRIVATE_PASSWORD
    # The first form offers nothing.
    assert not any(_suggested(await open_form(hass)).values())


async def test_the_only_gateway_is_preselected(hass, backend) -> None:
    backend.gateways.return_value = (Gateway("000123"),)
    backend.devices.return_value = ((), "account")
    result = await new_setup(hass)
    assert _default(result, "gateway_ids") == ["000123"]


@pytest.mark.parametrize(
    ("gateways", "devices"),
    [
        ((Gateway("000123"), Gateway("gateway-b")), ()),
        ((Gateway("000123"),), ("softener",)),
    ],
)
async def test_a_choice_is_never_preselected(hass, backend, gateways, devices) -> None:
    backend.gateways.return_value = gateways
    backend.devices.return_value = (devices, "account")
    result = await new_setup(hass)
    assert _default(result, "gateway_ids") is None


async def test_the_only_gateway_is_preselected_for_a_cloud_added_later(
    hass, backend
) -> None:
    backend.gateways.return_value = (Gateway("000123"),)
    backend.devices.return_value = ((), "account")
    result = await connect_dialog(hass, empty_entry(hass))
    assert result["step_id"] == "cloud_select"
    assert _default(result, "gateway_ids") == ["000123"]
