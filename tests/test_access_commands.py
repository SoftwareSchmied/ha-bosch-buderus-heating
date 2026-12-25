"""CH-06: every command that changes an entry stores it exactly once.

Recorded with the code before the command layer (R9): each saving method of
``ConfigurationManagement`` ends in one ``async_update_entry``; a command
that stored twice would hand two configurations to the runtime.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    convert_legacy_configuration,
)
from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.icom_access import icom_connection_data
from custom_components.bosch_buderus_heating.local_credentials import (
    StoredLocalAccess,
    import_local_token,
)
from custom_components.bosch_buderus_heating.local_probe import LocalEndpoint
from custom_components.bosch_buderus_heating.pointt import AuthTokens
from tests.ha_test_helpers import MockConfigEntry
from tests.test_configuration import OWNER, legacy, token

GATEWAYS = ("000123", "gateway-b", "gateway-c")
ICOM = "icom"
FINGERPRINT = ("/gateway/versionFirmware", "05.04.00")
GATEWAY_PASSWORD = "abcd-efgh-ijkl-mnop"


def _binding(data: dict[str, Any], gateway: str, adapter: str = "pointt") -> str:
    return next(
        key
        for key, item in data["bindings"].items()
        if item["adapter"] == adapter and item["locator"]["value"] == gateway
    )


def _local_on(data, options, gateway: str, key: str, record: dict[str, Any]) -> None:
    """A local access ``key`` on the system of ``gateway``."""
    target = data["bindings"][_binding(data, gateway)]["target_id"]
    identity = {"namespace": "local_system_gateway", "value": gateway}
    data["targets"][target]["identities"].append(
        {**identity, "evidence": "synthetic_reference"}
    )
    data["connections"][key] = {"kind": "k40_local", "auth_epoch": 0, **record}
    data["bindings"][key] = {
        "connection_id": key,
        "target_id": target,
        "adapter": "k40_local",
        "locator": identity,
        "link_evidence": {"basis": "synthetic_reference", "contract": "draft"},
    }
    options["connections"][key] = {"enabled": True}
    options["bindings"][key] = {"enabled": True}
    options["targets"][target]["read_order"].insert(0, key)


def entry_data() -> tuple[dict[str, Any], dict[str, Any]]:
    """An app account (three systems, one device), a K40 access on the first
    system, an iCom access on the second; the third system is switched off
    and keeps a local identity nobody uses."""
    snapshot = convert_legacy_configuration(
        OWNER, legacy(list(GATEWAYS), ["softener"]), {}
    )
    data, options = snapshot.to_data(), snapshot.to_options()
    _local_on(
        data,
        options,
        "000123",
        "local",
        {
            "config_revision": 1,
            **StoredLocalAccess(
                import_local_token("synthetic-local-" + "a" * 32),
                LocalEndpoint("mx400.example.invalid"),
                "0" * 64,
                None,
                "000123",
                1.0,
            ).to_data(),
        },
    )
    _local_on(
        data,
        options,
        "gateway-b",
        ICOM,
        {
            "config_revision": 1,
            **icom_connection_data(
                host="icom.example.invalid",
                gateway_password=GATEWAY_PASSWORD,
                private_password="private-secret",
                gateway_id="gateway-b",
                verified_at=1.0,
                fingerprint=("/gateway/versionFirmware", "05.03.00"),
            ),
        },
    )
    third_binding = _binding(data, "gateway-c")
    third = data["bindings"][third_binding]["target_id"]
    options["bindings"][third_binding]["enabled"] = False
    data["targets"][third]["identities"].append(
        {
            "namespace": "local_system_gateway",
            "value": "gateway-c",
            "evidence": "synthetic_reference",
        }
    )
    return data, options


def managed(hass) -> tuple[MockConfigEntry, ConfigurationManagement, str]:
    data, options = entry_data()
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OWNER,
        version=4,
        minor_version=2,
        data=deepcopy(data),
        options=deepcopy(options),
    )
    entry.add_to_hass(hass)
    manager = ConfigurationManagement(hass, entry)
    cloud = next(
        key
        for key, item in manager.current().connections.items()
        if item.kind == "singlekey_cloud"
    )
    return entry, manager, cloud


def _tokens() -> AuthTokens:
    return AuthTokens(
        access_token=token(),
        refresh_token="synthetic-refresh-2",
        expires_at=0.0,
        scope=("bacon",),
        token_type="Bearer",
    )


def _stored_gateway_secret(manager: ConfigurationManagement) -> str:
    record = manager.current().connections[ICOM].to_data()
    return str(record["credentials"]["gateway_password"])


def _proposal(manager: ConfigurationManagement):
    before = manager.current()
    return before, before


# Each saving command with valid arguments: (name, call).
COMMAND_CALLS: tuple[tuple[str, Callable[[ConfigurationManagement, str], Any]], ...] = (
    ("set_enabled", lambda m, c: m.set_enabled(m.edit(c), False)),
    (
        "set_polling_profile",
        lambda m, c: m.set_polling_profile(m.edit(c), PollingProfile.CLOUD_FRIENDLY),
    ),
    ("switch_icom_profile", lambda m, c: m.switch_icom_profile(c)),
    ("set_local_interval", lambda m, c: m.set_local_interval(m.edit("local"), 120)),
    (
        "set_local_fast",
        lambda m, c: m.set_local_fast(
            m.edit("local"), True, ["/heatSources/returnTemperature"]
        ),
    ),
    ("set_icom_host", lambda m, c: m.set_icom_host(m.edit(ICOM), "192.0.2.20", 80)),
    (
        "set_local_address",
        lambda m, c: m.set_local_address(m.edit("local"), "192.0.2.30"),
    ),
    ("set_local_values", lambda m, c: m.set_local_values(m.edit("local"), False)),
    (
        "set_binding_enabled",
        lambda m, c: m.set_binding_enabled(
            m.edit(c), _binding(m.current().to_data(), "000123"), False
        ),
    ),
    (
        "set_targets_enabled",
        lambda m, c: m.set_targets_enabled(
            m.edit(c), {_binding(m.current().to_data(), "000123")}
        ),
    ),
    (
        "forget_bindings",
        lambda m, c: m.forget_bindings(
            m.edit(c), {_binding(m.current().to_data(), "gateway-c")}
        ),
    ),
    (
        "exchange_gateway",
        lambda m, c: m.exchange_gateway(
            _binding(m.current().to_data(), "000123"), "000123", "000999"
        ),
    ),
    (
        "drop_local_identities",
        lambda m, c: m.drop_local_identities(
            m.current().to_data()["bindings"][
                _binding(m.current().to_data(), "gateway-c")
            ]["target_id"]
        ),
    ),
    ("remove", lambda m, c: m.remove(m.edit("local"))),
    (
        "update_icom_fingerprint",
        lambda m, c: m.update_icom_fingerprint(ICOM, FINGERPRINT),
    ),
    (
        "update_icom_private_password",
        lambda m, c: m.update_icom_private_password(
            ICOM, _stored_gateway_secret(m), "new-secret"
        ),
    ),
    ("commit_local_access", lambda m, c: m.commit_local_access(*_proposal(m))),
    (
        "commit_selection",
        lambda m, c: m.commit_selection(
            m.edit(c), m.current().to_data(), m.current().to_options()
        ),
    ),
    ("connect_cloud", lambda m, c: m.connect_cloud(*_proposal(m))),
    (
        "reauthentication",
        lambda m, c: m._save_reauthentication(m.edit(c), _tokens(), None, set()),
    ),
)


def count_saves(hass, call: Callable[[], Any]) -> tuple[Any, int]:
    """The result of ``call`` and how often it updated the entry."""
    original = hass.config_entries.async_update_entry
    calls: list[dict[str, Any]] = []

    def counting(entry, **changes):
        calls.append(changes)
        return original(entry, **changes)

    with patch.object(hass.config_entries, "async_update_entry", counting):
        result = call()
    return result, len(calls)


def _id(name: str) -> str:
    # Test names never carry the word of a secret (tests/helpers/name_words.py).
    return name.replace("password", "passcode")


@pytest.mark.parametrize(
    ("name", "call"), COMMAND_CALLS, ids=[_id(name) for name, _ in COMMAND_CALLS]
)
async def test_ch06_each_command_stores_the_entry_once(hass, name, call) -> None:
    """CH-06: each saving command of today ends in exactly one entry update and
    leaves a configuration that loads (revision counted once)."""
    _entry, manager, cloud = managed(hass)
    revision = manager.current().revision
    result, saves = count_saves(hass, lambda: call(manager, cloud))
    assert result not in (None, False), name
    assert saves == 1, name
    assert manager.current().revision == revision + 1, name
