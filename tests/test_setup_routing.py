"""X77: the setup dialogs lead to the fitting local setup.

"Cloud and local" with an iCom gateway continues with the iCom setup, the
connections menu offers the iCom setup only for a plant that fits, the K40
setup lists no iCom plant, and a gateway of a known plant ends the dialog
with the entry named, the token of the attempt revoked first.
"""

from __future__ import annotations

import json
import time
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import FlowType
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import local_flow as flow
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.discovery_inventory import (
    discovery_inventory,
)
from custom_components.bosch_buderus_heating.local_auth import (
    CLIENT_NAME,
    AuthProblem,
    GatewayToken,
    RevokeOutcome,
    RevokeState,
    TokenListOutcome,
)
from custom_components.bosch_buderus_heating.local_flow import NEW_PLANT
from custom_components.bosch_buderus_heating.local_transport import (
    CertificateObservation,
)
from custom_components.bosch_buderus_heating.pointt import Brand, Gateway
from tests.helpers.cloud_kind import app_account
from tests.test_cloud_setup import _redirect_from_result
from tests.test_cloud_setup import backend as backend
from tests.test_local_auth import LABEL
from tests.test_local_auth import auth_gateway as auth_gateway
from tests.test_local_enrollment import journal as journal
from tests.test_local_first import local_setup
from tests.test_local_flow import submit
from tests.test_local_flow import supported as supported
from tests.test_local_setup import TOKEN, registered
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import wire_reply

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

GATEWAY = "000123"


async def _cloud_and_local(hass, selected):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "cloud_local"}
    )
    result = await app_account(hass.config_entries.flow, result)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"brand": "buderus"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"redirect_url": _redirect_from_result(result, Brand.BUDERUS)},
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"gateway_ids": selected, "bacon_device_ids": []}
    )


async def test_cloud_and_local_with_an_icom_gateway_continues_with_its_setup(
    hass, backend, supported, journal
) -> None:
    backend.gateways.return_value = (
        Gateway(GATEWAY, device_type="iCom"),
        Gateway("gateway-b"),
    )
    result = await _cloud_and_local(hass, [GATEWAY])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    flow_type, flow_id = result["next_flow"]
    assert flow_type == FlowType.OPTIONS_FLOW
    shown = hass.config_entries.options.async_get(flow_id)
    # The iCom form (address and both passwords), never the K40 dialog.
    assert shown["step_id"] == "icom_access"
    # A new options dialog (the frontend's way) takes over the same setup.
    taken = await hass.config_entries.options.async_init(result["result"].entry_id)
    assert taken["step_id"] == "icom_access"


async def test_cloud_and_local_with_a_k40_continues_with_the_k40_setup(
    hass, backend, supported, journal
) -> None:
    backend.gateways.return_value = (
        Gateway(GATEWAY, device_type="rrc2"),
        Gateway("gateway-b", device_type="icom"),
    )
    # A selection with another gateway than an iCom one keeps the K40 setup.
    result = await _cloud_and_local(hass, [GATEWAY, "gateway-b"])
    _flow_type, flow_id = result["next_flow"]
    assert hass.config_entries.options.async_get(flow_id)["step_id"] == "local_target"


async def _known(hass, entry, device_type):
    inventory = discovery_inventory(hass, entry.entry_id)
    await inventory.async_load()
    inventory.remember_gateways((Gateway(GATEWAY, device_type=device_type),))


async def _connections_menu(hass, entry):
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await submit(hass, manager, result, {"next_step_id": "connections"})
    assert result["step_id"] == "connections"
    return result


async def test_the_icom_setup_is_offered_only_for_a_fitting_plant(
    hass, supported, journal
) -> None:
    entry, _, _, _ = registered(hass)
    # Type not known yet: offered as before.
    assert "icom_setup" in (await _connections_menu(hass, entry))["menu_options"]
    await _known(hass, entry, "rrc2")
    options = (await _connections_menu(hass, entry))["menu_options"]
    assert "icom_setup" not in options and "local_setup" in options
    await _known(hass, entry, "icom")
    assert "icom_setup" in (await _connections_menu(hass, entry))["menu_options"]


async def test_the_k40_setup_lists_no_icom_plant(hass, supported, journal) -> None:
    entry, _, _, target = registered(hass)
    await _known(hass, entry, "iCom")
    manager = hass.config_entries.options
    result = await _connections_menu(hass, entry)
    result = await submit(hass, manager, result, {"next_step_id": "local_setup"})
    # Only a new system fits: chosen without a question.
    assert result["step_id"] == "local_address"
    await _known(hass, entry, "rrc2")
    result = await _connections_menu(hass, entry)
    result = await submit(hass, manager, result, {"next_step_id": "local_setup"})
    assert result["step_id"] == "local_target"
    choices = next(iter(result["data_schema"].schema.values())).config["options"]
    assert target in [item["value"] for item in choices]


# ----------------------------------------------- a gateway of a known plant


async def test_a_typed_key_for_a_known_plant_ends_the_dialog(
    hass, supported, journal, monkeypatch
) -> None:
    entry, management, _, _ = registered(hass)
    before = management.current()
    listing = AsyncMock()
    monkeypatch.setattr(flow, "list_gateway_tokens", listing)
    _, result = await local_setup(hass, entry, target=NEW_PLANT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "local_plant_known"
    assert result["description_placeholders"] == {"entry": "My unchanged name"}
    # A typed token was never created here: nothing is revoked.
    listing.assert_not_awaited()
    assert all(record.resolved for record in await journal.records())
    assert management.current() == before


def _own(token_id, created):
    return GatewayToken(token_id, CLIENT_NAME, created)


async def _label_attempt(hass, entry, auth_gateway, monkeypatch):
    async def reply(head, body, writer):
        payload = {
            "access_token": TOKEN,
            "token_type": "Bearer",
            "scope": "open_api.read",
        }
        writer.write(wire_reply(json.dumps(payload).encode()))
        await writer.drain()

    calls, _, pin = await auth_gateway(reply)

    async def inspect(context, role, *, is_current, budget):
        return CertificateObservation(context, role, pin.sha256, "127.0.0.1", "TLSv1.3")

    monkeypatch.setattr(flow, "inspect_local_certificate", inspect)
    manager = hass.config_entries.options
    result = await _connections_menu(hass, entry)
    result = await submit(hass, manager, result, {"next_step_id": "local_setup"})
    result = await submit(hass, manager, result, {"target": NEW_PLANT})
    result = await submit(hass, manager, result, {"address": "gateway.example.invalid"})
    result = await submit(hass, manager, result, {"method": "label"})
    result = await submit(hass, manager, result, {"confirm": True})
    values = {"login": LABEL.login, "password": LABEL.password, "unlocked": True}
    result = await submit(hass, manager, result, values)
    assert len(calls) == 1
    assert result["step_id"] == "local_certificate_data"
    return await submit(hass, manager, result, {"confirm": True})


@pytest.mark.parametrize(
    ("listed", "outcome", "reason", "revoked"),
    [
        # The own token created last is this attempt's: revoked.
        ("clear", RevokeState.REVOKED, "local_plant_known_revoked", "fresh"),
        ("clear", RevokeState.ACCESS_ENDED, "local_plant_known_revoked", "fresh"),
        # The gateway kept it: the note says so.
        pytest.param(
            "clear",
            RevokeState.REJECTED,
            "local_plant_known_token_kept",
            "fresh",
            id="clear-rejected-kept-fresh",
        ),
        # No list, or no clear mark: nothing is sent.
        pytest.param(
            "none", None, "local_plant_known_token_kept", None, id="none-None-kept-None"
        ),
        pytest.param(
            "unexplained",
            None,
            "local_plant_known_token_kept",
            None,
            id="unexplained-None-kept-None",
        ),
        pytest.param(
            "tied", None, "local_plant_known_token_kept", None, id="tied-None-kept-None"
        ),
    ],
)
async def test_a_created_key_for_a_known_plant_is_revoked_first(
    hass,
    supported,
    journal,
    auth_gateway,
    monkeypatch,
    listed,
    outcome,
    reason,
    revoked,
) -> None:
    entry, management, _, _ = registered(hass)
    before = management.current()
    now = time.time()
    tokens = {
        "clear": (_own("older", now - 86400), _own("fresh", now - 2)),
        # An own token from far in the future: the clocks differ.
        "unexplained": (_own("fresh", now - 2), _own("future", now + 7200)),
        "tied": (_own("fresh", now - 2), _own("twin", now - 2)),
    }
    listing = AsyncMock(
        return_value=TokenListOutcome(tokens=tokens[listed])
        if listed in tokens
        else TokenListOutcome(problem=AuthProblem.TIMEOUT)
    )
    revoke = AsyncMock(return_value=RevokeOutcome(outcome or RevokeState.REVOKED))
    monkeypatch.setattr(flow, "list_gateway_tokens", listing)
    monkeypatch.setattr(flow, "revoke_gateway_token", revoke)
    result = await _label_attempt(hass, entry, auth_gateway, monkeypatch)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    assert result["description_placeholders"] == {"entry": "My unchanged name"}
    listing.assert_awaited_once()
    assert listing.await_args.args[1] == TOKEN  # signed in with its own token
    if revoked is None:
        revoke.assert_not_awaited()
    else:
        revoke.assert_awaited_once()
        assert revoke.await_args.args[1] == TOKEN
        assert revoke.await_args.args[3].token_id == revoked
    # The attempt is forgotten and nothing else changed; no retry loop.
    assert all(
        record.resolved and record.credentials is None
        for record in await journal.records()
    )
    assert management.current() == before


async def test_a_failing_revocation_still_ends_the_dialog(
    hass, supported, journal, auth_gateway, monkeypatch
) -> None:
    listing = AsyncMock(side_effect=OSError("no route"))
    monkeypatch.setattr(flow, "list_gateway_tokens", listing)
    entry, _, _, _ = registered(hass)
    result = await _label_attempt(hass, entry, auth_gateway, monkeypatch)
    assert result["reason"] == "local_plant_known_token_kept"
    assert all(record.resolved for record in await journal.records())
    assert len(ConfigurationManagement(hass, entry).current().connections) == 1
