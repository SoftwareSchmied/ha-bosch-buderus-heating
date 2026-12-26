"""The command layer of the access dialogs (plan 3.13, 4.2, 4.5; CH-06).

Each command works out from the stored configuration what one change stores
(``plan_*``: nothing is stored, nothing is sent) and ``ConfigurationManagement``
stores the result with exactly one ``_save``: one ``async_update_entry`` per
command, so the runtime never sees half a change (INV-05), and accesses and
bindings change only there (INV-37). A command refuses with
``ConfigurationError`` before anything is stored; ``None`` means "nothing to
change". Later commands of the access dialogs (for example ``cloud_change``)
come here as well.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Final, cast

from .access_behaviors import takes_api_key
from .access_types import forgettable_adapter, is_heating_cloud
from .configuration import (
    CLOUD_KIND,
    LOCAL_FAST_KEY,
    LOCAL_KIND,
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
    validate_local_fast,
)
from .const import PollingProfile
from .data import merge_token_data
from .icom_access import is_icom_connection
from .icom_profile import ICOM_PROFILE_KEY, ICOM_PROFILE_REVISION
from .pointt import AuthTokens
from .storage_compat import keeps_local_plant


@dataclass(frozen=True, slots=True)
class ConfigurationChange:
    """What one command stores: the whole data and options of the entry, and
    the minor version when the command raises it (None: unchanged)."""

    data: JsonObject
    options: JsonObject
    minor_version: int | None = None


def _section(data: JsonObject, name: str) -> dict[str, JsonObject]:
    return cast(dict[str, JsonObject], data[name])


def _revision(value: object) -> int:
    return value if type(value) is int else 0


def _change(before: ConfigurationSnapshot) -> tuple[JsonObject, JsonObject]:
    return before.to_data(), before.to_options()


def plan_set_enabled(
    before: ConfigurationSnapshot, connection_id: str, enabled: bool
) -> ConfigurationChange:
    """Switch an access on or off."""
    data, options = _change(before)
    _section(options, "connections")[connection_id]["enabled"] = enabled
    return ConfigurationChange(data, options)


def plan_polling_profile(
    before: ConfigurationSnapshot, connection_id: str, profile: PollingProfile
) -> ConfigurationChange:
    """The polling profile of a cloud access; the user's choice is never
    switched again (I1)."""
    if before.connections[connection_id].kind != CLOUD_KIND:
        raise ConfigurationError("unsupported_connection")
    data, options = _change(before)
    settings = _section(options, "connections")[connection_id]
    settings["polling_profile"] = profile.value
    settings[ICOM_PROFILE_KEY] = max(
        ICOM_PROFILE_REVISION, _revision(settings.get(ICOM_PROFILE_KEY))
    )
    return ConfigurationChange(data, options)


def plan_icom_profile(
    before: ConfigurationSnapshot, connection_id: str
) -> ConfigurationChange | None:
    """I1: switch a cloud access with an iCom gateway once to the
    cloud-friendly profile; None when there is nothing to switch."""
    connection = before.connections.get(connection_id)
    if connection is None or connection.kind != CLOUD_KIND:
        return None
    data, options = _change(before)
    settings = _section(options, "connections")[connection_id]
    if _revision(settings.get(ICOM_PROFILE_KEY)) >= ICOM_PROFILE_REVISION:
        return None
    if settings.get("polling_profile") == PollingProfile.CLOUD_FRIENDLY.value:
        return None  # nothing to switch; a later choice is marked then
    settings["polling_profile"] = PollingProfile.CLOUD_FRIENDLY.value
    settings[ICOM_PROFILE_KEY] = ICOM_PROFILE_REVISION
    return ConfigurationChange(data, options)


def plan_local_interval(
    before: ConfigurationSnapshot, connection_id: str, seconds: int
) -> ConfigurationChange:
    """The target interval of a local access (1 to 15 minutes)."""
    if before.connections[connection_id].kind != LOCAL_KIND:
        raise ConfigurationError("unsupported_connection")
    if type(seconds) is not int or not 60 <= seconds <= 900 or seconds % 60:
        raise ConfigurationError("invalid_local_interval")
    data, options = _change(before)
    _section(options, "connections")[connection_id]["local_interval"] = seconds
    return ConfigurationChange(data, options)


def plan_local_fast(
    before: ConfigurationSnapshot,
    connection_id: str,
    enabled: bool,
    paths: Collection[str],
) -> ConfigurationChange:
    """LAT01 C: the readings a K40/MX400 local access reads every 10 s (never
    an iCom access); the paths are kept when the choice is switched off."""
    connection = before.connections[connection_id]
    if connection.kind != LOCAL_KIND or is_icom_connection(connection.to_data()):
        raise ConfigurationError("unsupported_connection")
    # RV095B2 K4: a path given more than once is saved once.
    value = {"enabled": enabled, "paths": list(dict.fromkeys(paths))}
    validate_local_fast(value)
    data, options = _change(before)
    _section(options, "connections")[connection_id][LOCAL_FAST_KEY] = cast(
        JsonObject, value
    )
    return ConfigurationChange(data, options)


def plan_icom_host(
    before: ConfigurationSnapshot, connection_id: str, host: str, port: int
) -> ConfigurationChange:
    """P16.3: the new address of an iCom gateway, proved by the caller; the
    passwords and the identity stay."""
    from .icom_setup import normalize_icom_host

    connection = before.connections[connection_id]
    if connection.kind != LOCAL_KIND or not is_icom_connection(connection.to_data()):
        raise ConfigurationError("unsupported_connection")
    data, options = _change(before)
    record = _section(data, "connections")[connection_id]
    endpoint = cast(dict[str, Any], record["endpoint"])
    endpoint["host"] = normalize_icom_host(host)
    endpoint["port"] = port
    record["config_revision"] = cast(int, record["config_revision"]) + 1
    return ConfigurationChange(data, options)


def plan_local_address(
    before: ConfigurationSnapshot, connection_id: str, host: str
) -> ConfigurationChange:
    """A verified local access at a new address of the same gateway: only the
    host changes; the token, the certificate bindings and the read evidence
    stay (the caller proves the certificate first)."""
    from .local_credentials import load_local_access
    from .local_probe import LocalEndpoint

    connection = before.connections[connection_id]
    if connection.kind != LOCAL_KIND:
        raise ConfigurationError("unsupported_connection")
    try:
        access = load_local_access(connection.to_data())
        endpoint = LocalEndpoint(host)
    except ValueError:
        raise ConfigurationError("invalid_endpoint") from None
    if endpoint == access.endpoint:
        raise ConfigurationError("configuration_changed")
    data, options = _change(before)
    stored = _section(data, "connections")[connection_id]
    cast(JsonObject, stored["endpoint"])["host"] = endpoint.host
    return ConfigurationChange(data, options)


def plan_local_values(
    before: ConfigurationSnapshot, connection_id: str, enabled: bool
) -> ConfigurationChange:
    """Let paired local readings supply existing entities of linked targets."""
    if before.connections[connection_id].kind != LOCAL_KIND:
        raise ConfigurationError("unsupported_connection")
    if type(enabled) is not bool:
        raise ConfigurationError("invalid_local_values")
    data, options = _change(before)
    targets = {
        binding.target_id
        for binding in before.bindings.values()
        if binding.connection_id == connection_id
    }
    if not targets:
        raise ConfigurationError("binding_changed")
    for target_id in targets:
        _section(options, "targets")[target_id]["local_values"] = enabled
    return ConfigurationChange(data, options)


def plan_binding_enabled(
    before: ConfigurationSnapshot, connection_id: str, binding_id: str, enabled: bool
) -> ConfigurationChange:
    """Switch one binding of an access on or off."""
    binding = before.bindings.get(binding_id)
    if binding is None or binding.connection_id != connection_id:
        raise ConfigurationError("binding_changed")
    data, options = _change(before)
    _section(options, "bindings")[binding_id]["enabled"] = enabled
    return ConfigurationChange(data, options)


def plan_targets_enabled(
    before: ConfigurationSnapshot, connection_id: str, selected: set[str]
) -> ConfigurationChange:
    """Switch on exactly the selected bindings of an access."""
    bindings = {
        key
        for key, binding in before.bindings.items()
        if binding.connection_id == connection_id
    }
    if not selected.issubset(bindings):
        raise ConfigurationError("binding_changed")
    data, options = _change(before)
    for key in bindings:
        _section(options, "bindings")[key]["enabled"] = key in selected
    return ConfigurationChange(data, options)


def plan_forget_bindings(
    before: ConfigurationSnapshot, connection_id: str, binding_ids: set[str]
) -> ConfigurationChange:
    """Forget switched-off systems and devices of a cloud access (P50, R1).

    Only deselected systems (PointT) and devices of this access. Their
    targets, the Home Assistant devices and entities stay; a later sign-in
    no longer needs to see them.
    """
    options_before = _section(before.to_options(), "bindings")
    if not binding_ids or any(
        (binding := before.bindings.get(key)) is None
        or binding.connection_id != connection_id
        or not forgettable_adapter(binding.adapter)
        or options_before[key]["enabled"]
        for key in binding_ids
    ):
        raise ConfigurationError("binding_changed")
    data, options = _change(before)
    for key in binding_ids:
        # A forgotten system stays hidden (R1, P49b): never a stale mark.
        if not keeps_local_plant(before, key):
            _section(options, "targets")[before.bindings[key].target_id].pop(
                "local_plant", None
            )
        del _section(data, "bindings")[key]
        del _section(options, "bindings")[key]
    # The read orders lose the forgotten bindings in _save (storage_compat).
    return ConfigurationChange(data, options)


def plan_exchange_gateway(
    before: ConfigurationSnapshot, binding_id: str, old: str, new: str
) -> ConfigurationChange:
    """Let a confirmed new gateway continue the same system (P50).

    The target and the binding stay; the binding's locator, the target's
    gateway identity and its compatibility identity change together. The
    fault notification option moves along.
    """
    from .const import CONF_FAULT_NOTIFICATIONS
    from .notifications import gateway_notification_key

    binding = before.bindings.get(binding_id)
    if (
        binding is None
        or binding.adapter != "pointt"
        or cast(JsonObject, binding.to_data()["locator"]).get("value") != old
        or old == new
    ):
        raise ConfigurationError("binding_changed")
    data, options = _change(before)
    record = _section(data, "bindings")[binding_id]
    record["locator"] = {**cast(JsonObject, record["locator"]), "value": new}
    target = _section(data, "targets")[binding.target_id]
    target["identities"] = [
        {**item, "value": new, "evidence": "confirmed_exchange"}
        if item["namespace"] == "pointt_gateway" and item["value"] == old
        else item
        for item in cast(list[JsonObject], target["identities"])
    ]
    legacy = target.get("legacy_identity")
    if (
        isinstance(legacy, dict)
        and legacy.get("format") == "pointt_v3"
        and legacy.get("gateway_id") == old
    ):
        legacy["gateway_id"] = new
    notifications = options.get(CONF_FAULT_NOTIFICATIONS)
    old_key, new_key = gateway_notification_key(old), gateway_notification_key(new)
    if isinstance(notifications, dict) and old_key in notifications:
        moved = notifications.pop(old_key)
        notifications.setdefault(new_key, moved)
    return ConfigurationChange(data, options)


def plan_drop_local_identities(
    before: ConfigurationSnapshot, target_id: str
) -> ConfigurationChange | None:
    """Forget unused local identities of a target after an exchange (P50);
    identities a binding still uses stay. None when nothing changes."""
    target_record = before.targets.get(target_id)
    if target_record is None or target_record.kind == "local_installation":
        return None
    used = {
        cast(str, cast(JsonObject, binding.to_data()["locator"])["value"])
        for binding in before.bindings.values()
        if binding.target_id == target_id and binding.adapter == "k40_local"
    }
    data, options = _change(before)
    target = _section(data, "targets")[target_id]
    identities = cast(list[JsonObject], target["identities"])
    kept = [
        item
        for item in identities
        if item["namespace"] != "local_system_gateway" or item["value"] in used
    ]
    if len(kept) == len(identities):
        return None
    target["identities"] = cast(list[Any], kept)
    return ConfigurationChange(data, options)


def plan_remove(
    before: ConfigurationSnapshot, connection_id: str
) -> ConfigurationChange:
    """Remove an access with its bindings."""
    data, options = _change(before)
    del _section(data, "connections")[connection_id]
    del _section(options, "connections")[connection_id]
    removed = {
        key
        for key, binding in before.bindings.items()
        if binding.connection_id == connection_id
    }
    for key in removed:
        binding = before.bindings[key]
        # P16.1: an iCom access keeps its plant as well (a local access).
        if is_heating_cloud(binding.adapter) and not keeps_local_plant(before, key):
            # Never a stale mark. Otherwise the system keeps showing its
            # local readings (R1, P49b, INV-20): _save marks it (storage_compat).
            _section(options, "targets")[binding.target_id].pop("local_plant", None)
        del _section(data, "bindings")[key]
        del _section(options, "bindings")[key]
    # The read orders lose the removed bindings in _save (storage_compat).
    return ConfigurationChange(data, options)


def plan_icom_fingerprint(
    before: ConfigurationSnapshot, connection_id: str, renewed: tuple[str, str]
) -> ConfigurationChange | None:
    """The version reading a running iCom access recognises its gateway by,
    after a check by values confirmed it again with another reading. Only
    for an access recognised by values; None otherwise or when unchanged."""
    if connection_id not in before.connections:
        return None
    data, options = _change(before)
    raw = cast(JsonObject, cast(JsonObject, data["connections"])[connection_id])
    access = raw.get("icom_access")
    if not isinstance(access, dict) or access.get("identity") != "values":
        return None
    path, value = renewed
    if access.get("fingerprint") == {"path": path, "value": value}:
        return None
    access["fingerprint"] = {"path": path, "value": value}
    return ConfigurationChange(data, options)


def plan_icom_private_passcode(
    before: ConfigurationSnapshot,
    connection_id: str,
    gateway_password: str,
    private_password: str,
) -> ConfigurationChange | None:
    """R-12: the private password just set on a reset gateway, for an iCom
    access whose stored gateway password is the one it was set with; None
    when nothing fits."""
    from time import time

    from .icom_crypto import validate_private_password

    if connection_id not in before.connections:
        return None
    data, options = _change(before)
    raw = cast(JsonObject, cast(JsonObject, data["connections"])[connection_id])
    access, secrets = raw.get("icom_access"), raw.get("credentials")
    if (
        not is_icom_connection(raw)
        or not isinstance(access, dict)
        or not isinstance(secrets, dict)
        or secrets.get("gateway_password") != gateway_password
    ):
        return None
    secrets["private_password"] = validate_private_password(private_password)
    access["private_password_variant"] = "exact"
    access["verified_at"] = time()
    return ConfigurationChange(data, options)


def plan_reauthentication(
    before: ConfigurationSnapshot,
    connection_id: str,
    tokens: AuthTokens,
    evidence: JsonObject | None,
) -> ConfigurationChange:
    """A confirmed new sign-in of a cloud access: the new tokens, the next
    sign-in epoch and, the first time, the account it belongs to
    (``evidence``: the stored form of its hash, None when unknown)."""
    data, options = _change(before)
    connection = _section(data, "connections")[connection_id]
    connection["credentials"] = merge_token_data(
        cast(JsonObject, connection["credentials"]), tokens
    )
    connection["auth_epoch"] = before.connections[connection_id].auth_epoch + 1
    if connection.get("account_evidence") is None and evidence is not None:
        # Accepted by the stored account or its systems: later sign-ins
        # must match this account (only its hash is stored).
        connection["account_evidence"] = evidence
    return ConfigurationChange(data, options)


def plan_replace_key(
    before: ConfigurationSnapshot,
    connection_id: str,
    key: str,
    *,
    key_expiry: str | None,
    key_validity: str,
) -> ConfigurationChange:
    """A checked new key of an access that signs in with a key (Plan 6.3,
    3.13): the key, the next sign-in epoch (also for the same key: what the
    store of the request gate kept for the access is dropped with it), the
    stored expiry date (None: the key never expires) and the validity the
    user gave. Bindings and targets stay; missing gateways rest."""
    connection = before.connections.get(connection_id)
    if connection is None or not takes_api_key(connection.kind):
        raise ConfigurationError("unsupported_connection")
    data, options = _change(before)
    record = _section(data, "connections")[connection_id]
    record["credentials"] = {
        **cast(JsonObject, record.get("credentials") or {}),
        "api_key": key,
    }
    record["auth_epoch"] = connection.auth_epoch + 1
    settings = _section(options, "connections")[connection_id]
    if key_expiry is None:
        settings.pop("key_expiry", None)
    else:
        settings["key_expiry"] = key_expiry
    settings["key_validity"] = key_validity
    return ConfigurationChange(data, options)


def plan_proposal(
    proposed: ConfigurationSnapshot, *, minor_version: int | None = None
) -> ConfigurationChange:
    """A configuration a dialog built and checked in full (a new access, a
    selection), stored as it is."""
    return ConfigurationChange(
        proposed.to_data(), proposed.to_options(), minor_version=minor_version
    )


def plan_selection(data: JsonObject, options: JsonObject) -> ConfigurationChange:
    """A selection a dialog built from the access's current configuration."""
    return ConfigurationChange(data, options)


# Each method of ConfigurationManagement that stores a command, with the
# command it stores; each stores with exactly one save (CH-06).
COMMANDS: Final[dict[str, str]] = {
    "set_enabled": "plan_set_enabled",
    "set_polling_profile": "plan_polling_profile",
    "switch_icom_profile": "plan_icom_profile",
    "set_local_interval": "plan_local_interval",
    "set_local_fast": "plan_local_fast",
    "set_icom_host": "plan_icom_host",
    "set_local_address": "plan_local_address",
    "set_local_values": "plan_local_values",
    "set_binding_enabled": "plan_binding_enabled",
    "set_targets_enabled": "plan_targets_enabled",
    "forget_bindings": "plan_forget_bindings",
    "exchange_gateway": "plan_exchange_gateway",
    "drop_local_identities": "plan_drop_local_identities",
    "remove": "plan_remove",
    "update_icom_fingerprint": "plan_icom_fingerprint",
    "update_icom_private_password": "plan_icom_private_passcode",
    "_save_reauthentication": "plan_reauthentication",
    "replace_key": "plan_replace_key",
    "commit_local_access": "plan_proposal",
    "commit_selection": "plan_selection",
    "connect_cloud": "plan_proposal",
}
