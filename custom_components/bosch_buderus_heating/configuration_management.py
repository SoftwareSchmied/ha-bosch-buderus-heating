"""Atomic connection changes on current storage, without activating migration."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Any, cast

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .access_commands import (
    CloudChangeRequest,
    ConfigurationChange,
    cloud_bindings,
    plan_binding_enabled,
    plan_cloud_change,
    plan_drop_local_identities,
    plan_exchange_gateway,
    plan_forget_bindings,
    plan_icom_fingerprint,
    plan_icom_host,
    plan_icom_private_passcode,
    plan_icom_profile,
    plan_key_validity,
    plan_local_address,
    plan_local_fast,
    plan_local_interval,
    plan_local_values,
    plan_polling_profile,
    plan_proposal,
    plan_reauthentication,
    plan_remove,
    plan_replace_key,
    plan_selection,
    plan_set_enabled,
    plan_targets_enabled,
)
from .auth_lifecycle import (
    connection_backoff,
    connection_bacon_backoff,
    connection_resources,
    entry_refresh_in_progress,
    forget_connection_auth,
)
from .bacon.flow import discover
from .bacon.models import BaconError, account_key, token_subject
from .configuration import (
    CLOUD_KIND,
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
    load_configuration,
    validate_cloud_credentials,
)
from .configuration_access import EntryConfiguration
from .const import DOMAIN, PollingProfile
from .data import tokens_to_data
from .pointt import AuthTokens, PointTClient
from .repair_scope import repair_data, repair_id
from .save_rules import checked_save

# Switched-on systems a new sign-in did not find; they stay configured.
TARGETS_NOT_FOUND_PREFIX = "cloud_targets_not_found_"


def section(data: JsonObject, name: str) -> dict[str, JsonObject]:
    """Use a collection from an already validated snapshot."""
    return cast(dict[str, JsonObject], data[name])


def signed_in_account(tokens: AuthTokens) -> str | None:
    """Hash of the sign-in's account subject, or ``None`` if unreadable.

    Only the hash is ever stored, never the subject itself.
    """
    try:
        return account_key(token_subject(tokens.access_token))
    except BaconError:
        return None


def account_evidence(account: str | None) -> JsonObject | None:
    """The stored form of an account hash for a cloud connection."""
    return {"account_key": account} if account else None


def stored_account(connection: JsonObject) -> str | None:
    """The account hash a cloud access belongs to, if known.

    New accesses store it as account evidence; older ones still have the
    hash of the account their additional cloud devices were found with.
    """
    evidence = connection.get("account_evidence")
    if isinstance(evidence, dict):
        key = evidence.get("account_key")
        if isinstance(key, str) and key:
            return key
    legacy = connection.get("legacy_bacon_account")
    return legacy if isinstance(legacy, str) and legacy else None


def _not_found_issue_id(entry: ConfigEntry[Any], connection_id: str) -> str:
    return repair_id(TARGETS_NOT_FOUND_PREFIX, entry, connection_id)


@callback
def not_found_bindings(
    hass: HomeAssistant, entry: ConfigEntry[Any], connection_id: str
) -> tuple[str, ...]:
    """The bindings a repair note currently names as not found, if any."""
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, _not_found_issue_id(entry, connection_id)
    )
    value = (issue.data or {}).get("bindings") if issue is not None else None
    if not isinstance(value, str):
        return ()
    return tuple(key for key in value.split(",") if key)


@callback
def set_not_found_issue(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    connection_id: str,
    binding_ids: Collection[str],
) -> None:
    """Name switched-on systems a sign-in did not find; remove the note otherwise.

    Only existing, switched-on bindings of this access are named. The texts
    show the last four characters of each identifier, as the selection does.
    """
    issue_id = _not_found_issue_id(entry, connection_id)
    options = section(snapshot.to_options(), "bindings")
    kept = sorted(
        key
        for key in set(binding_ids)
        if (binding := snapshot.bindings.get(key)) is not None
        and binding.connection_id == connection_id
        and options[key]["enabled"]
    )
    if not kept:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    if tuple(kept) == not_found_bindings(hass, entry, connection_id):
        return
    names = ", ".join(
        str(cast(JsonObject, snapshot.bindings[key].to_data()["locator"])["value"])[-4:]
        for key in kept
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="cloud_targets_not_found",
        translation_placeholders={
            "title": entry.title,
            "count": str(len(kept)),
            "systems": names,
        },
        data={**repair_data(entry, connection_id), "bindings": ",".join(kept)},
    )


@callback
def sync_not_found_issues(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    *,
    found: Callable[[str], bool] = lambda _: False,
) -> None:
    """Keep the "not found" notes of an entry current.

    A system that delivers data again, was switched off, forgotten or whose
    access was removed is no longer named. Never sends a request.
    """
    registry = ir.async_get(hass)
    for (domain, issue_id), issue in tuple(registry.issues.items()):
        data = issue.data or {}
        if (
            domain != DOMAIN
            or not issue_id.startswith(TARGETS_NOT_FOUND_PREFIX)
            or data.get("entry_id") != entry.entry_id
        ):
            continue
        connection = data.get("connection_id")
        if not isinstance(connection, str) or connection not in snapshot.connections:
            ir.async_delete_issue(hass, DOMAIN, issue_id)
            continue
        listed = not_found_bindings(hass, entry, connection)
        set_not_found_issue(
            hass,
            entry,
            snapshot,
            connection,
            [key for key in listed if not found(key)],
        )


@callback
def clear_not_found_issues(hass: HomeAssistant, entry_id: str) -> None:
    """Every "not found" note of a removed entry, loaded or not."""
    registry = ir.async_get(hass)
    for domain, issue_id in tuple(registry.issues):
        issue = registry.issues[(domain, issue_id)]
        if (
            domain == DOMAIN
            and issue_id.startswith(TARGETS_NOT_FOUND_PREFIX)
            and (issue.data or {}).get("entry_id") == entry_id
        ):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


@dataclass(frozen=True, slots=True)
class ConnectionEdit:
    """An intent keeps its selected connection and ignores ordinary rotation."""

    owner_id: str = field(repr=False)
    connection_id: str = field(repr=False)
    signature: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class CloudChangeEdit:
    """G4 of the cloud change (Plan 4.5): what the dialog saw of the plant,
    of every access it involves (the accesses of its cloud bindings and the
    access of the target kind) and of their options."""

    owner_id: str = field(repr=False)
    target_id: str = field(repr=False)
    connection_id: str | None = field(repr=False)
    signature: str = field(repr=False)


class ConfigurationManagement:
    """Prepare validated changes and commit without an intervening await."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
        self.hass = hass
        self.entry = entry
        self._listeners: list[Callable[[ConfigurationSnapshot], None]] = []

    def current(self) -> ConfigurationSnapshot:
        if (
            self.hass.config_entries.async_get_entry(self.entry.entry_id)
            is not self.entry
        ):
            raise ConfigurationError("entry_removed")
        return load_configuration(
            self.entry.entry_id,
            self.entry.data,
            self.entry.options,
            version=self.entry.version,
            minor_version=self.entry.minor_version,
        )

    @callback
    def subscribe(
        self, listener: Callable[[ConfigurationSnapshot], None]
    ) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def edit(self, connection_id: str) -> ConnectionEdit:
        snapshot = self.current()
        connection = snapshot.connections.get(connection_id)
        if connection is None:
            raise ConfigurationError("connection_removed")
        data, options = snapshot.to_data(), snapshot.to_options()
        parameters = {
            key: value
            for key, value in connection.to_data().items()
            if key != "credentials"
        }
        bindings: JsonObject = {
            key: {"binding": record, "options": section(options, "bindings")[key]}
            for key, record in section(data, "bindings").items()
            if record["connection_id"] == connection_id
        }
        return ConnectionEdit(
            snapshot.owner_id,
            connection_id,
            json.dumps(
                [
                    parameters,
                    section(options, "connections")[connection_id],
                    bindings,
                    {
                        binding.target_id: snapshot.targets[binding.target_id].to_data()
                        for binding in snapshot.bindings.values()
                        if binding.connection_id == connection_id
                    },
                ],
                sort_keys=True,
                separators=(",", ":"),
            ),
        )

    def cloud_change_edit(
        self, target_id: str, connection_id: str | None = None
    ) -> CloudChangeEdit:
        """The start of a cloud change of one plant (G4): the revisions of both
        accesses, all bindings of the plant and the options of the target."""
        snapshot = self.current()
        if target_id not in snapshot.targets:
            raise ConfigurationError("binding_changed")
        if connection_id is not None and connection_id not in snapshot.connections:
            raise ConfigurationError("connection_removed")
        data, options = snapshot.to_data(), snapshot.to_options()
        involved = {
            snapshot.bindings[key].connection_id
            for key in cloud_bindings(snapshot, target_id)
        } | ({connection_id} if connection_id else set())
        signature = [
            {
                key: [
                    {
                        k: v
                        for k, v in section(data, "connections")[key].items()
                        if k != "credentials"
                    },
                    section(options, "connections")[key],
                ]
                for key in sorted(involved)
            },
            {
                key: [record, section(options, "bindings")[key]]
                for key, record in section(data, "bindings").items()
                if record["target_id"] == target_id
            },
            section(data, "targets")[target_id],
            section(options, "targets")[target_id],
        ]
        return CloudChangeEdit(
            snapshot.owner_id,
            target_id,
            connection_id,
            json.dumps(signature, sort_keys=True, separators=(",", ":")),
        )

    def _checked(self, edit: ConnectionEdit) -> ConfigurationSnapshot:
        if edit != self.edit(edit.connection_id):
            raise ConfigurationError("configuration_changed")
        return self.current()

    @callback
    def _save(
        self, data: JsonObject, options: JsonObject, *, minor_version: int | None = None
    ) -> ConfigurationSnapshot:
        before = self.current()
        data["revision"] = before.revision + 1
        target_minor = before.minor_version if minor_version is None else minor_version
        if target_minor < before.minor_version:
            raise ConfigurationError("unsupported_minor_version")
        # Plan 3.18: what is stored is what the released versions can read,
        # and a save breaks no rule anew (the relative rule, INV-03).
        snapshot, target_minor = checked_save(before, data, options, target_minor)
        if target_minor != before.minor_version:
            self.hass.config_entries.async_update_entry(
                self.entry,
                data=snapshot.to_data(),
                options=snapshot.to_options(),
                minor_version=target_minor,
            )
        else:
            self.hass.config_entries.async_update_entry(
                self.entry, data=snapshot.to_data(), options=snapshot.to_options()
            )
        # A switched-off, forgotten or removed system is no longer "not found".
        sync_not_found_issues(self.hass, self.entry, snapshot)
        for listener in tuple(self._listeners):
            listener(snapshot)
        return snapshot

    @callback
    def _commit(self, change: ConfigurationChange) -> ConfigurationSnapshot:
        """Store what one command of the command layer worked out: exactly one
        save (CH-06)."""
        return self._save(
            change.data, change.options, minor_version=change.minor_version
        )

    @callback
    def check_local_access_enabled(self) -> None:
        """Reject an unfinished public setup before changing runtime or storage."""
        from .config_flow import BoschBuderusConfigFlow
        from .local_credentials import LOCAL_STORAGE_MINOR_VERSION

        if (
            BoschBuderusConfigFlow.VERSION != 4
            or BoschBuderusConfigFlow.MINOR_VERSION < LOCAL_STORAGE_MINOR_VERSION
        ):
            raise ConfigurationError("local_setup_not_enabled")

    @callback
    def update_icom_fingerprint(
        self, connection_id: str, renewed: tuple[str, str]
    ) -> ConfigurationSnapshot | None:
        """Store the version reading a running iCom access recognises its gateway by.

        Called after a check by values confirmed the gateway again with another
        version reading (for example after a firmware update). Changes only the
        stored reading of an access recognised by values; None otherwise.
        """
        change = plan_icom_fingerprint(self.current(), connection_id, renewed)
        return None if change is None else self._commit(change)

    @callback
    def update_icom_private_password(
        self, connection_id: str, gateway_password: str, private_password: str
    ) -> ConfigurationSnapshot | None:
        """R-12: store the private password just set on a reset gateway.

        Only after a read confirmed it on the gateway; only for an iCom
        access whose stored gateway password is the one it was set with.
        The access starts again with it. None when nothing fits.
        """
        change = plan_icom_private_passcode(
            self.current(), connection_id, gateway_password, private_password
        )
        return None if change is None else self._commit(change)

    @callback
    def commit_local_access(
        self, before: ConfigurationSnapshot, proposed: ConfigurationSnapshot
    ) -> ConfigurationSnapshot:
        """Accept verified local data only after the flow advertises its format.

        HA acknowledges an in-memory update, not a synchronous disk transaction.
        No old token is revoked. The full proposal is built immediately before
        this call without an intervening await.
        """
        from .local_credentials import LOCAL_STORAGE_MINOR_VERSION

        self.check_local_access_enabled()
        if self.current() != before or proposed.owner_id != before.owner_id:
            raise ConfigurationError("configuration_changed")
        if (
            proposed.version != before.version
            or proposed.minor_version < LOCAL_STORAGE_MINOR_VERSION
            or proposed.minor_version < before.minor_version
        ):
            raise ConfigurationError("unsupported_minor_version")
        if proposed.minor_version != before.minor_version:
            if self.entry.state not in (
                ConfigEntryState.NOT_LOADED,
                ConfigEntryState.SETUP_IN_PROGRESS,
                ConfigEntryState.MIGRATION_ERROR,
            ):
                raise ConfigurationError("local_storage_upgrade_requires_stop")
            if entry_refresh_in_progress(self.hass, self.entry.entry_id):
                raise ConfigurationError("authentication_in_progress")
        return self._commit(
            plan_proposal(proposed, minor_version=proposed.minor_version)
        )

    @callback
    def commit_selection(
        self, edit: ConnectionEdit, data: JsonObject, options: JsonObject
    ) -> ConfigurationSnapshot:
        """Save a selection built from this connection's current configuration."""
        self._checked(edit)
        return self._commit(plan_selection(data, options))

    @callback
    def connect_cloud(
        self, before: ConfigurationSnapshot, proposed: ConfigurationSnapshot
    ) -> ConfigurationSnapshot:
        """Commit a new verified access without overwriting intervening changes."""
        if self.current() != before or proposed.owner_id != before.owner_id:
            raise ConfigurationError("configuration_changed")
        return self._commit(plan_proposal(proposed))

    @callback
    def set_enabled(self, edit: ConnectionEdit, enabled: bool) -> ConfigurationSnapshot:
        before = self._checked(edit)
        return self._commit(plan_set_enabled(before, edit.connection_id, enabled))

    @callback
    def set_polling_profile(
        self, edit: ConnectionEdit, profile: PollingProfile
    ) -> ConfigurationSnapshot:
        before = self._checked(edit)
        return self._commit(plan_polling_profile(before, edit.connection_id, profile))

    @callback
    def switch_icom_profile(self, connection_id: str) -> bool:
        """I1: switch an existing connection with an iCom gateway once to the
        cloud-friendly profile; True if it was switched.

        The revision is saved with it, so a later choice of the user (or a
        connection already on the profile) is never switched again.
        """
        change = plan_icom_profile(self.current(), connection_id)
        if change is None:
            return False
        self._commit(change)
        return True

    @callback
    def set_local_interval(
        self, edit: ConnectionEdit, seconds: int
    ) -> ConfigurationSnapshot:
        before = self._checked(edit)
        return self._commit(plan_local_interval(before, edit.connection_id, seconds))

    @callback
    def set_local_fast(
        self, edit: ConnectionEdit, enabled: bool, paths: Collection[str]
    ) -> ConfigurationSnapshot:
        """LAT01 C: the readings a K40/MX400 local access reads every 10 s.

        Only a K40/MX400 access (never an iCom access); the paths are kept
        when the choice is switched off. The running access takes the change
        without a restart.
        """
        before = self._checked(edit)
        return self._commit(plan_local_fast(before, edit.connection_id, enabled, paths))

    def set_icom_host(
        self, edit: ConnectionEdit, host: str, port: int
    ) -> ConfigurationSnapshot:
        """P16.3: the new address of an iCom gateway, proved by the caller.

        Only the address changes; the passwords and the identity stay.
        """
        before = self._checked(edit)
        return self._commit(plan_icom_host(before, edit.connection_id, host, port))

    @callback
    def set_local_address(
        self, edit: ConnectionEdit, host: str
    ) -> ConfigurationSnapshot:
        """Move a verified local access to a new address of the same gateway.

        Only the host changes. The token, both certificate bindings and the
        stored read evidence stay, so the running access checks the same
        certificate and gateway identity at the new address before any
        token is sent. The caller proves the certificate first.
        """
        before = self._checked(edit)
        return self._commit(plan_local_address(before, edit.connection_id, host))

    @callback
    def set_local_values(
        self, edit: ConnectionEdit, enabled: bool
    ) -> ConfigurationSnapshot:
        """Let paired local readings supply existing entities of linked targets."""
        before = self._checked(edit)
        return self._commit(plan_local_values(before, edit.connection_id, enabled))

    @callback
    def set_binding_enabled(
        self, edit: ConnectionEdit, binding_id: str, enabled: bool
    ) -> ConfigurationSnapshot:
        before = self._checked(edit)
        return self._commit(
            plan_binding_enabled(before, edit.connection_id, binding_id, enabled)
        )

    @callback
    def set_targets_enabled(
        self, edit: ConnectionEdit, selected: set[str]
    ) -> ConfigurationSnapshot:
        before = self._checked(edit)
        return self._commit(plan_targets_enabled(before, edit.connection_id, selected))

    @callback
    def forget_bindings(
        self, edit: ConnectionEdit, binding_ids: set[str]
    ) -> ConfigurationSnapshot:
        """Forget switched-off systems and devices of a cloud access (P50, R1).

        Only deselected systems (PointT) and devices of this access. Their
        targets, the Home Assistant devices and entities stay; a later sign-in
        no longer needs to see them.
        """
        before = self._checked(edit)
        return self._commit(
            plan_forget_bindings(before, edit.connection_id, binding_ids)
        )

    @callback
    def exchange_gateway(
        self, binding_id: str, old: str, new: str
    ) -> ConfigurationSnapshot:
        """Let a confirmed new gateway continue the same system (P50).

        The target and the binding stay; the binding's locator, the target's
        gateway identity and its compatibility identity change together. The
        fault notification option moves along. A local access stays until
        :meth:`drop_local_identities` after its removal.
        """
        return self._commit(plan_exchange_gateway(self.current(), binding_id, old, new))

    @callback
    def drop_local_identities(self, target_id: str) -> ConfigurationSnapshot | None:
        """Forget unused local identities of a target after an exchange (P50).

        The old gateway's local identity would block setting up a local access
        for the new gateway. Identities a binding still uses stay. None when
        nothing changed.
        """
        change = plan_drop_local_identities(self.current(), target_id)
        return None if change is None else self._commit(change)

    @callback
    def remove(self, edit: ConnectionEdit) -> ConfigurationSnapshot:
        before = self._checked(edit)
        result = self._commit(plan_remove(before, edit.connection_id))
        forget_connection_auth(self.hass, self.entry.entry_id, edit.connection_id)
        return result

    @callback
    def replace_key(
        self,
        edit: ConnectionEdit,
        key: str,
        *,
        key_expiry: str | None,
        key_validity: str,
    ) -> ConfigurationSnapshot:
        """A checked new key of an access that signs in with a key (Plan 6.3;
        open_web_api_key_entry.apply_key takes the lock of the entry first)."""
        before = self._checked(edit)
        return self._commit(
            plan_replace_key(
                before,
                edit.connection_id,
                key,
                key_expiry=key_expiry,
                key_validity=key_validity,
            )
        )

    @callback
    def set_key_validity(
        self, edit: ConnectionEdit, *, key_expiry: str | None, key_validity: str
    ) -> ConfigurationSnapshot:
        """Only the validity of the stored key and its expiry date (OA-UX2)."""
        before = self._checked(edit)
        return self._commit(
            plan_key_validity(
                before,
                edit.connection_id,
                key_expiry=key_expiry,
                key_validity=key_validity,
            )
        )

    @callback
    def cloud_change(
        self, edit: CloudChangeEdit, request: CloudChangeRequest
    ) -> ConfigurationSnapshot:
        """The cloud change of one plant with one save (Plan 4.5 step 6);
        the dialog's view of both accesses must be unchanged (G4). The
        caller holds the lock of the entry (cloud_change.async_cloud_change)."""
        if (
            edit != self.cloud_change_edit(edit.target_id, edit.connection_id)
            or request.target_id != edit.target_id
            or (
                request.new_access is None
                and request.connection_id != edit.connection_id
            )
        ):
            raise ConfigurationError("configuration_changed")
        return self._commit(plan_cloud_change(self.current(), request))

    async def async_reauthenticate(
        self,
        edit: ConnectionEdit,
        tokens: AuthTokens,
        *,
        request_guard: Callable[[], None] = lambda: None,
    ) -> ConfigurationSnapshot:
        """Confirm the account using the new authenticated session.

        A stored account (its hash) must match the sign-in; another account
        is refused. Without a stored account, at least one switched-on system
        or device must be listed (any assigned one while all are switched
        off), and an access without any system cannot be confirmed at all.
        Switched-off systems are not looked up and never block.
        Switched-on systems the listing lacks stay configured and are named in
        a repair note that explains how to forget them. Unavailable services
        leave the old credentials untouched and surface a retryable error.
        """

        def ensure_current() -> None:
            request_guard()
            self._checked(edit)

        ensure_current()
        before = self._checked(edit)
        if before.connections[edit.connection_id].kind != CLOUD_KIND:
            raise ConfigurationError("unsupported_connection")
        validate_cloud_credentials(tokens_to_data(tokens))
        configuration = EntryConfiguration(self.entry, edit.connection_id)
        selected = configuration.cloud_data()
        # A stored account must match; only without one do the systems the
        # sign-in can see confirm it.
        evidence = stored_account(before.connections[edit.connection_id].to_data())
        signed_in = signed_in_account(tokens)
        if evidence is not None and signed_in is not None and signed_in != evidence:
            raise ConfigurationError("reauth_wrong_account")
        confirmed = evidence is not None and signed_in == evidence
        assigned = {
            key: item
            for key, item in before.bindings.items()
            if item.connection_id == edit.connection_id
        }
        if not assigned:
            # Nothing left to look up: only the stored account can confirm it.
            if not confirmed:
                raise ConfigurationError("reauth_no_targets")
            ensure_current()
            return self._save_reauthentication(edit, tokens, signed_in, set())
        if any(item.adapter not in ("pointt", "bacon") for item in assigned.values()):
            raise ConfigurationError("unverifiable_targets")
        binding_options = section(before.to_options(), "bindings")
        enabled = {key for key in assigned if binding_options[key]["enabled"]}
        candidates = enabled or set(assigned)
        locators = {
            key: str(cast(JsonObject, item.to_data()["locator"])["value"])
            for key, item in assigned.items()
        }
        session = async_get_clientsession(self.hass)
        backoff = connection_backoff(self.hass, before.owner_id, edit.connection_id)
        resources = connection_resources(self.hass, before.owner_id, edit.connection_id)
        backoff.raise_if_active()
        visible: set[str] = set()
        if any(assigned[key].adapter == "pointt" for key in candidates):
            listed = await PointTClient(
                session,
                tokens.access_token,
                backoff=backoff,
                metrics=resources.metrics,
                request_semaphore=resources.semaphore,
                request_guard=ensure_current,
            ).get_gateways()
            gateway_ids = {item.gateway_id for item in listed}
            visible.update(
                key
                for key, item in assigned.items()
                if item.adapter == "pointt" and locators[key] in gateway_ids
            )
        # Switched-on devices are looked up to name missing ones; switched-off
        # ones only while no system has confirmed the account yet.
        if any(assigned[key].adapter == "bacon" for key in candidates) and (
            enabled or not visible
        ):
            ensure_current()
            # X108: the additional cloud has its own pause.
            bacon_backoff = connection_bacon_backoff(
                self.hass, before.owner_id, edit.connection_id
            )
            bacon_backoff.raise_if_active()
            try:
                visible_devices, account = await discover(
                    session,
                    tokens,
                    backoff=bacon_backoff,
                    request_semaphore=resources.semaphore,
                    request_guard=ensure_current,
                )
            except BaconError as error:
                if error.category == "rate_limited":
                    bacon_backoff.activate(error.retry_after)
                raise
            if account != selected.get("bacon_account"):
                raise ConfigurationError("reauth_wrong_account")
            visible.update(
                key
                for key, item in assigned.items()
                if item.adapter == "bacon" and locators[key] in visible_devices
            )
        if not confirmed and not visible & candidates:
            raise ConfigurationError("reauth_targets_missing")
        ensure_current()
        return self._save_reauthentication(edit, tokens, signed_in, enabled - visible)

    def _save_reauthentication(
        self,
        edit: ConnectionEdit,
        tokens: AuthTokens,
        signed_in: str | None,
        missing: set[str],
    ) -> ConfigurationSnapshot:
        latest = self._checked(edit)
        result = self._commit(
            plan_reauthentication(
                latest, edit.connection_id, tokens, account_evidence(signed_in)
            )
        )
        set_not_found_issue(self.hass, self.entry, result, edit.connection_id, missing)
        return result
