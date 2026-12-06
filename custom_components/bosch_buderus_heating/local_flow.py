"""Native local setup dialogs on a retained owner, behind runtime readiness."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, cast

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryBaseFlow,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .cloud_configuration import cloud_snapshots, readable_entry_snapshots
from .configuration import LOCAL_KIND, ConfigurationError
from .configuration_management import ConfigurationManagement
from .const import DOMAIN
from .ha_schema import validation as vol
from .local_address import (
    announced_gateway_known,
    async_dismiss_known_discoveries,
    follow_address,
    saved_local_accesses,
)
from .local_auth import (
    AuthProblem,
    AuthState,
    LabelCredentials,
    RevokeState,
    list_gateway_tokens,
    rejection_status,
    revoke_gateway_token,
)
from .local_budget import LocalReadBudget, local_budget_manager
from .local_completion import LOCAL_FIRST, RecoveryStatus, ScopedIdentityContract
from .local_credentials import LocalCredentialError, TokenOrigin, load_local_access
from .local_discovery import (
    configured_discovery,
    discovery_endpoints,
    forget_discovery_flow,
    remember_discovery,
    single_discovery,
    track_discovery_flow,
)
from .local_enrollment import PendingEnrollment, enrollment_journal
from .local_handover import complete_local_setup
from .local_identity import ComparisonRefused
from .local_probe import LocalEndpoint, LocalProbeError, ProbeContext
from .local_setup import (
    LocalSetupEdit,
    LocalSetupProbeError,
    VerifiedLocalSetup,
    begin_local_setup,
    gateway_references,
    is_new_local_plant,
    new_local_plant_id,
    prepare_local_configuration,
    verify_local_setup,
)
from .local_setup_history import NOT_SENT, local_setup_history
from .local_support import setup_support
from .local_transport import (
    CertificateBinding,
    CertificateObservation,
    PortRole,
    inspect_local_certificate,
)
from .markdown_text import markdown_literal
from .plant_labels import plant_choices

_LOGGER = logging.getLogger(__name__)

# P49b step 7: the choice of a new plant set up from its local access alone.
NEW_PLANT = "new_plant"
# D22: a gateway found while entries exist can still start an entry of its own.
NEW_ENTRY = "new_entry"
# Steps after which another form follows ("Next"); the save step is the last.
_INTERMEDIATE_STEPS = frozenset(
    {
        "local_discovered",
        "local_owner",
        "local_target",
        "local_address",
        "local_method",
        "local_method_keep",
        "local_certificate",
        "local_auth",
        "local_token",
    }
)
# The unique ID of a discovery notice (never of an entry that holds an access).
DISCOVERY_UNIQUE_ID_PREFIX = "local_discovery_"
# A gateway still collecting its system information (for some minutes after
# a start) is asked again by the read check itself: at most this often, with
# this wait between two checks, and only within about a minute of the form
# request (a proxy in front of Home Assistant often ends a request after 60
# seconds). Then the dialog shows the cause, and the check can be repeated.
INCOMPLETE_SYSTEM_CHECKS = 4
INCOMPLETE_SYSTEM_WAIT_SECONDS = 15.0
INCOMPLETE_SYSTEM_LIMIT_SECONDS = 60.0


def local_error(error: object) -> str:
    """Render known categories only; exception text never reaches the frontend.

    Only this integration's own errors carry a code (ERR-8): the text of any
    other error, e.g. a ValueError("timeout") from a library, is no code.
    """
    if isinstance(error, BaseException) and not type(error).__module__.startswith(
        __package__ or __name__
    ):
        return "local_unexpected"
    return {
        "invalid_address": "local_invalid_address",
        "interface_required": "local_interface_required",
        "invalid_local_token": "local_invalid_token",
        "invalid_label_credentials": "local_invalid_credentials",
        "invalid_credentials": "local_invalid_credentials",
        "physical_confirmation_required": "local_unlock_required",
        "token_database_full": "local_token_database_full",
        "rate_limited": "local_rate_limited",
        "enrollment_retry_later": "local_rate_limited",
        "local_budget_deferred": "local_busy",
        "local_budget_capacity": "local_storage_failed",
        "local_budget_storage_failed": "local_storage_failed",
        "local_budget_closed": "local_storage_failed",
        "service_unavailable": "local_service_unavailable",
        "request_timeout": "local_timeout",
        "timeout": "local_timeout",
        "name_resolution_failed": "local_connection_failed",
        "dns": "local_connection_failed",
        "connection_failed": "local_connection_failed",
        "connection": "local_connection_failed",
        "certificate_untrusted": "local_certificate_changed",
        "tls": "local_certificate_changed",
        "certificate_changed": "local_certificate_changed",
        "token_rejected": "local_token_rejected",
        # The sign-in service (9442) answers 401/403 itself; the data port's
        # rejections arrive as token_rejected/resource_forbidden (P39).
        "unauthorized": "local_invalid_credentials",
        "resource_forbidden": "local_resource_forbidden",
        "forbidden": "local_auth_forbidden",
        "interface": "local_interface_required",
        "token_creation_uncertain": "local_creation_uncertain",
        "enrollment_completion_uncertain": "local_completion_uncertain",
        "redirect_rejected": "local_invalid_response",
        "http_error": "local_invalid_response",
        "identity_invalid": "local_invalid_response",
        "required_resource_missing": "local_missing_resource",
        "not_found": "local_missing_resource",
        "firmware_unverified": "local_unknown_firmware",
        "firmware_update_required": "local_old_firmware",
        "unsupported_brand": "local_unsupported_brand",
        "system_information_incomplete": "local_incomplete_system",
        "invalid_response": "local_invalid_response",
        "invalid_json": "local_invalid_response",
        "identity_contract_required": "local_identity_unverified",
        # P81 (#169): the cloud and the gateway could not be compared (not a
        # contradiction); a later attempt may succeed.
        "identity_incomparable": "local_identity_incomparable",
        "local_cloud_auth_required": "local_cloud_auth_required",
        "local_cloud_rate_limited": "local_cloud_rate_limited",
        "local_cloud_unavailable": "local_cloud_unavailable",
        "identity_contract_scope_changed": "local_identity_conflict",
        "local_plant_known": "local_plant_known",
        "local_identity_mismatch": "local_identity_conflict",
        "local_identity_conflict": "local_identity_conflict",
        "local_owner_conflict": "local_identity_conflict",
        "local_ambiguous": "local_identity_conflict",
        "configuration_changed": "local_configuration_changed",
        "entry_removed": "local_configuration_changed",
        "local_verification_expired": "local_configuration_changed",
        "enrollment_context_changed": "local_configuration_changed",
        "enrollment_already_pending": "local_pending_exists",
        "local_enrollment_storage_failed": "local_storage_failed",
        "local_save_outcome_uncertain": "local_completion_uncertain",
        "local_runtime_restart_failed": "local_completion_uncertain",
        # D21: codes real states can reach, each shown with the nearest text
        # instead of "unexpected".
        "local_already_connected": "local_identity_conflict",
        "local_stale_observation": "local_identity_unverified",
        "local_target_missing": "local_identity_unverified",
        "local_unverified_namespace": "local_identity_unverified",
        "local_target_unavailable": "local_configuration_changed",
        "local_target_changed": "local_configuration_changed",
        "unsupported_connection": "local_configuration_changed",
        "local_storage_upgrade_requires_stop": "local_busy",
        "authentication_in_progress": "local_busy",
        "unsupported_version": "local_storage_failed",
        "unsupported_minor_version": "local_storage_failed",
        "enrollment_journal_full": "local_storage_failed",
        "enrollment_storage_unconfirmed": "local_storage_failed",
        "invalid_enrollment_journal": "local_storage_failed",
        "response_too_large": "local_invalid_response",
        "duplicate_response": "local_invalid_response",
        "missing_response": "local_invalid_response",
        "wrong_resource": "local_invalid_response",
        "wrong_source": "local_invalid_response",
        "invalid_discovery": "local_invalid_response",
        "unsupported_discovery_port": "local_invalid_address",
        "no_usable_address": "local_invalid_address",
        "stale_observation": "local_configuration_changed",
    }.get(str(error), "local_unexpected")


def reported_local_error(error: BaseException) -> str:
    """The code of a failed step; an unexpected error is logged, without text."""
    code = local_error(error)
    if code == "local_unexpected":
        _LOGGER.warning(
            "A local setup step failed unexpectedly (%s)", type(error).__name__
        )
        _LOGGER.debug("Local setup step failure", exc_info=error)
    return code


def discovery_unique_id(info: ZeroconfServiceInfo) -> str:
    """A stable flow ID of one announced gateway service, without identifiers.

    Derived from the announced service name (or host name), never shown. Only
    lets HA ignore the notice; it does not establish a gateway identity.
    """
    announced = (info.name or info.hostname or "").strip().lower().rstrip(".")
    digest = hashlib.sha256(("zeroconf\0" + announced).encode()).hexdigest()
    return DISCOVERY_UNIQUE_ID_PREFIX + digest[:32]


def selection(choices: list[SelectOptionDict]) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=choices))


def translated_selection(values: list[str], key: str) -> SelectSelector:
    return SelectSelector(SelectSelectorConfig(options=values, translation_key=key))


class LocalSetupFlow(ConfigEntryBaseFlow):
    """Shared state machine for options and discovery, never a second owner."""

    _local_phase = ""
    _local_closed = False
    _local_owner_id: str | None = None
    _local_target: str | None = None
    _local_edit: LocalSetupEdit | None = None
    _local_record: PendingEnrollment | None = None
    _local_observation: CertificateObservation | None = None
    _local_resource_pin: CertificateBinding | None = None
    _local_auth_pin: CertificateBinding | None = None
    _local_task: asyncio.Task[None] | None = None
    _local_retry: Callable[[], Awaitable[None]] | None = None
    _local_error: str | None = None
    # The type of the last unexpected error, for the attempt history only.
    _local_unexpected: str | None = None
    # A failed stage noted already; the form that shows it adds no attempt.
    _local_noted: str | None = None
    # What reached the gateway in the last failed attempt, for the history.
    _local_detail: str | None = None
    # Seconds of a pause the gateway asked for, shown with the next form.
    _local_wait: int | None = None
    _local_address = ""
    _local_choices: tuple[LocalEndpoint, ...] = ()
    _local_discovery: ZeroconfServiceInfo | None = None
    _local_gateway = ""
    # FLOW-5: fingerprints confirmed in this dialog, by entry, address and port.
    _local_confirmed: dict[tuple[str, LocalEndpoint, PortRole], bytes] | None = None
    # X77: the gateway belongs to a known plant: the abort that ends the
    # dialog (with or without the fresh token revoked) and the entry's title.
    _local_known: tuple[str, str] | None = None

    def local_available(self) -> bool:
        return setup_support(self.hass) is not None

    def _local_found_address(self) -> str | None:
        """The address of the gateway this dialog was opened for, if any."""
        return self._local_choices[0].host if self._local_choices else None

    def _local_preselect(self, host: object) -> None:
        """Preselect the address a new entry's setup was started for."""
        if isinstance(host, str) and not self._local_choices:
            with suppress(ValueError):
                self._local_choices = (LocalEndpoint(host),)

    def _local_management(self) -> ConfigurationManagement:
        entry = self.hass.config_entries.async_get_entry(self._local_owner_id or "")
        if entry is None:
            raise ConfigurationError("entry_removed")
        return ConfigurationManagement(self.hass, entry)

    def _local_active(self) -> bool:
        if self._local_closed or not self.local_available():
            return False
        try:
            current = self._local_management().current()
            if self._local_edit is not None:
                self._local_edit.check(current)
        except ValueError:
            return False
        return True

    def _local_guard(self, phase: str) -> ConfigFlowResult | None:
        if not self.local_available():
            return self.async_abort(reason="local_setup_unavailable")
        if self._local_closed or self._local_phase != phase:
            return self.async_abort(reason="local_session_changed")
        return None

    def _local_reported(self, error: BaseException) -> str:
        """The shown code of a failed step; keeps an unexpected error's type."""
        code = reported_local_error(error)
        self._local_unexpected = (
            type(error).__name__ if code == "local_unexpected" else None
        )
        return code

    def _local_attempt(self, step: str, error: str | None) -> None:
        """Note an attempt in the entry's history: codes only, never data."""
        if not self._local_owner_id:
            return
        if self.hass.config_entries.async_get_entry(self._local_owner_id) is None:
            # Removed meanwhile: its deleted history must not come back.
            return
        if error == "local_unexpected" and self._local_unexpected:
            error = f"unexpected:{self._local_unexpected}"
        self._local_unexpected = None
        detail, self._local_detail = self._local_detail, None
        try:
            local_setup_history(self.hass, self._local_owner_id).add(
                step, error, detail=detail if error is not None else None
            )
        except Exception:  # the history only explains; it never stops a dialog
            _LOGGER.debug("Local setup attempt not noted")

    def _local_form(
        self,
        step: str,
        schema: vol.Schema | None = None,
        *,
        errors: dict[str, str] | None = None,
        placeholders: dict[str, str] | None = None,
        step_id: str | None = None,
    ) -> ConfigFlowResult:
        self._local_phase = step
        noted, self._local_noted = self._local_noted, None
        if errors and step != "local_retry":
            # The error the dialog shows now: the general one first.
            code = errors.get("base") or errors[min(errors)]
            if code != noted:
                self._local_attempt(step, code)
        return self.async_show_form(
            step_id=step_id or step,
            data_schema=schema or vol.Schema({}),
            errors=errors or {},
            description_placeholders=placeholders,
            last_step=False
            if step in _INTERMEDIATE_STEPS
            else True
            if step == "local_result"
            else None,
        )

    def _local_owner_entries(self) -> dict[str, ConfigEntry]:
        return {
            entry.entry_id: entry
            for entry in self.hass.config_entries.async_entries(
                DOMAIN, include_ignore=False
            )
            if entry.version == 4
        }

    def _local_unmigrated_entries(self) -> bool:
        """Whether an entry of another version exists (for example one whose
        update to the current version failed). It is no owner for local
        access, but the system is not new either: no new entry is offered."""
        return any(
            entry.version != 4
            for entry in self.hass.config_entries.async_entries(
                DOMAIN, include_ignore=False
            )
        )

    async def _local_new_entry(self) -> ConfigFlowResult:
        """Create an entry without any access; only the config flow can."""
        return self.async_abort(reason="local_existing_owner_required")

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        # Without any entry the integration is not set up yet, so the local
        # runtime cannot be ready: the new entry's own local setup checks it.
        owners = self._local_owner_entries()
        if owners and not self.local_available():
            return self.async_abort(reason="local_setup_unavailable")
        if not owners and self._local_unmigrated_entries():
            # An entry whose update failed: it, not the data supply, is why.
            return self.async_abort(reason="local_entry_not_updated")
        try:
            self._local_choices = remember_discovery(self.hass, discovery_info)
        except LocalProbeError, AttributeError:
            return self.async_abort(reason="local_discovery_invalid")
        if configured_discovery(self.hass, self._local_choices):
            return self.async_abort(reason="already_configured")
        # A configured gateway at a new address, proven by its certificate:
        # offered as a repair note, never as another gateway.
        if owners and await follow_address(self.hass, self._local_choices):
            return self.async_abort(reason="local_address_moved")
        # An ignored announcement (or one of an entry with its ID) ends here,
        # before the handshake below and its share of the address checks.
        if self.hass.config_entries.async_entry_for_domain_unique_id(
            DOMAIN, discovery_unique_id(discovery_info)
        ):
            return self.async_abort(reason="already_configured")
        # P81 (#169): a configured gateway announced at an address its access
        # does not use (saved as a host name, or a second address), proven by
        # the certificate confirmed at setup: no notice of a new gateway.
        if owners and await announced_gateway_known(self.hass, self._local_choices):
            return self.async_abort(reason="already_configured")
        # Lets the notice be ignored; an ignored announcement stays ignored.
        if await cast(ConfigFlow, self).async_set_unique_id(
            discovery_unique_id(discovery_info)
        ):
            return self.async_abort(reason="already_configured")
        if not track_discovery_flow(self.hass, self.flow_id, self._local_choices):
            return self.async_abort(reason="already_in_progress")
        # The one placeholder of the flow title; Home Assistant sets the same
        # one for a renewed sign-in (the entry title).
        self.context["title_placeholders"] = {"name": self._local_choices[0].host}
        if not owners:
            self._local_discovery = discovery_info
            return await self.async_step_local_discovered()
        return await self.async_step_local_setup()

    async def async_step_local_discovered(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """A gateway found without any entry: set up a new local-only entry."""
        if user_input is None:
            return self._local_form(
                "local_discovered",
                placeholders={"host": markdown_literal(self._local_choices[0].host)},
            )
        if self._local_phase != "local_discovered" or self._local_closed:
            return self.async_abort(reason="local_session_changed")
        if configured_discovery(self.hass, self._local_choices):
            return self.async_abort(reason="already_configured")
        if self._local_owner_entries():
            # An entry was added meanwhile: the gateway joins an existing one.
            if not self.local_available():
                return self.async_abort(reason="local_setup_unavailable")
            self._local_phase = ""
            return await self.async_step_local_setup()
        if self._local_unmigrated_entries():
            return self.async_abort(reason="local_entry_not_updated")
        if self._local_discovery is not None:
            # The notice may be older than the hint; the address step of the
            # new entry offers the found address again.
            with suppress(LocalProbeError, AttributeError):
                remember_discovery(self.hass, self._local_discovery)
        return await self._local_new_entry()

    async def async_step_local_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self.local_available():
            return self.async_abort(reason="local_setup_unavailable")
        if self._local_phase:
            return self.async_abort(reason="local_session_changed")
        entry = getattr(self, "_entry", None)
        if entry is not None:
            self._local_owner_id = entry.entry_id
            self._local_phase = "local_target"
            return await self.async_step_local_target()
        self._local_phase = "local_owner"
        return await self.async_step_local_owner()

    async def async_step_local_owner(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_owner"):
            return denied
        entries = self._local_owner_entries()
        if not entries:
            return self.async_abort(reason="local_existing_owner_required")
        # Only a discovered gateway may start an entry of its own here; the
        # options of an entry always add to that entry.
        offer_entry = self.source == "zeroconf"
        if user_input is not None:
            owner = user_input.get("owner")
            if owner == NEW_ENTRY and offer_entry:
                self._local_phase = ""
                if self._local_discovery is not None:
                    with suppress(LocalProbeError, AttributeError):
                        remember_discovery(self.hass, self._local_discovery)
                return await self._local_new_entry()
            if owner not in entries:
                return self.async_abort(reason="local_session_changed")
            self._local_owner_id = owner
            self._local_phase = "local_target"
            return await self.async_step_local_target()
        return self._local_form(
            "local_owner",
            vol.Schema(
                {
                    vol.Required("owner"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                *(
                                    SelectOptionDict(value=key, label=entry.title)
                                    for key, entry in entries.items()
                                ),
                                *(
                                    [SelectOptionDict(value=NEW_ENTRY, label=NEW_ENTRY)]
                                    if offer_entry
                                    else []
                                ),
                            ],
                            translation_key="local_owner",
                        )
                    )
                }
            ),
        )

    async def async_step_local_target(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_target"):
            return denied
        try:
            current = self._local_management().current()
        except ValueError:
            return self.async_abort(reason="local_session_changed")
        from .icom_flow import icom_plant

        targets = {
            key: target
            for key, target in current.targets.items()
            if target.kind in ("pointt_object", "local_installation")
            # X77: a plant with an iCom gateway has its own local setup.
            and not icom_plant(self.hass, self._local_owner_id or "", current, key)
        }
        selected_connection = getattr(self, "_connection_edit", None)
        if selected_connection is not None:
            targets = {
                key: target
                for key, target in targets.items()
                if any(
                    b.connection_id == selected_connection.connection_id
                    and b.target_id == key
                    for b in current.bindings.values()
                )
            }
        offer_new = selected_connection is None
        if not targets and not offer_new:
            return self.async_abort(reason="local_target_required")
        if not targets:
            # P49b step 7: an entry without any plant sets one up locally.
            user_input = {"target": NEW_PLANT}
        if user_input is None:
            # One installation fits: it is preselected (#137); a new system
            # stays a choice of its own.
            field = (
                vol.Required("target", default=next(iter(targets)))
                if len(targets) == 1
                else vol.Required("target")
            )
            return self._local_form(
                "local_target",
                vol.Schema(
                    {
                        field: SelectSelector(
                            SelectSelectorConfig(
                                options=[
                                    # The device name the user knows, not the
                                    # gateway identifier alone.
                                    *plant_choices(
                                        self.hass,
                                        current.owner_id,
                                        {
                                            key: str(
                                                cast(
                                                    list[dict[str, Any]],
                                                    target.to_data()["identities"],
                                                )[0]["value"]
                                            )
                                            for key, target in targets.items()
                                        },
                                    ),
                                    *(
                                        [
                                            SelectOptionDict(
                                                value=NEW_PLANT, label=NEW_PLANT
                                            )
                                        ]
                                        if offer_new
                                        else []
                                    ),
                                ],
                                # Fixed choices in the profile language.
                                translation_key="local_target",
                            )
                        )
                    }
                ),
            )
        if offer_new and user_input.get("target") == NEW_PLANT:
            try:
                records = await enrollment_journal(self.hass).records()
            except ValueError:
                return self.async_abort(reason="local_storage_failed")
            # An interrupted attempt for a new plant is resumed or discarded
            # first; otherwise a reserved target, created with the identity.
            self._local_record = next(
                (
                    r
                    for r in records
                    if r.owner_id == current.owner_id
                    and not r.resolved
                    and is_new_local_plant(current, r.target_id)
                ),
                None,
            )
            if self._local_record is not None:
                self._local_target = self._local_record.target_id
                self._local_phase = "local_pending"
                return await self.async_step_local_pending()
            self._local_target = new_local_plant_id()
            self._local_phase = "local_address"
            return await self.async_step_local_address()
        if user_input.get("target") not in targets:
            return self.async_abort(reason="local_session_changed")
        self._local_target = user_input["target"]
        try:
            records = await enrollment_journal(self.hass).records()
            self._local_record = next(
                (
                    r
                    for r in records
                    if r.owner_id == current.owner_id
                    and r.target_id == self._local_target
                    and not r.resolved
                ),
                None,
            )
        except ValueError:
            return self.async_abort(reason="local_storage_failed")
        if self._local_record is not None:
            self._local_phase = "local_pending"
            return await self.async_step_local_pending()
        self._local_phase = "local_address"
        return await self.async_step_local_address()

    async def async_step_local_address(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_address"):
            return denied
        errors = {}
        if user_input is not None:
            try:
                endpoint = LocalEndpoint(user_input.get("address", ""))
                current = self._local_management().current()
                bindings = [
                    b
                    for b in current.bindings.values()
                    if b.target_id == self._local_target and b.adapter == LOCAL_KIND
                ]
                self._local_edit = begin_local_setup(
                    current,
                    self._local_target or "",
                    endpoint,
                    connection_id=bindings[0].connection_id
                    if len(bindings) == 1
                    else None,
                )
                self._local_address = endpoint.host
            except ValueError as error:
                errors["address"] = self._local_reported(error)
            else:
                self._local_phase = "local_method"
                return await self.async_step_local_method()
        choices = tuple(
            dict.fromkeys((*self._local_choices, *discovery_endpoints(self.hass)))
        )
        # Custom values keep manual entry available even with no mDNS answers.
        # D22: the gateway this dialog was opened for, or the only one found
        # now, is preselected; any other address can still be chosen.
        preferred = (
            self._local_choices[0]
            if self._local_choices
            else single_discovery(self.hass)
        )
        found = (
            {"default": preferred.host}
            if preferred is not None and not self._local_address
            else {}
        )
        return self._local_form(
            "local_address",
            vol.Schema(
                {
                    vol.Required("address", **found): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=e.host, label=e.host)
                                for e in choices
                            ],
                            custom_value=True,
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_local_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_method"):
            return denied
        stored = self._stored_local_token()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("method") == "label":
                return await self._local_start(
                    lambda: self._local_inspect(PortRole.AUTHENTICATION)
                )
            if user_input.get("method") == "token":
                self._local_phase = "local_token"
                return await self.async_step_local_token()
            if user_input.get("method") == "keep" and stored is not None:
                # P39: after a certificate change the working token stays; it
                # is checked again against the newly confirmed certificate.
                assert self._local_edit is not None
                try:
                    self._local_record = await enrollment_journal(
                        self.hass
                    ).import_token(
                        self._local_edit,
                        stored,
                        current=self._local_management().current,
                        is_active=self._local_active,
                    )
                except (LocalCredentialError, ValueError) as error:
                    errors["base"] = self._local_reported(error)
                else:
                    return await self._local_start(
                        lambda: self._local_inspect(PortRole.RESOURCES)
                    )
            else:
                return self.async_abort(reason="local_session_changed")
        # A new sign-in with the device label comes first and is preselected.
        # Keeping the token trusts the newly confirmed certificate on first
        # use, so it is offered after it, with a warning (P39 review).
        methods = ["label", "keep", "token"] if stored else ["label", "token"]
        return self._local_form(
            "local_method_keep" if stored else "local_method",
            vol.Schema(
                {
                    vol.Required("method", default="label"): translated_selection(
                        methods, "local_method"
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_local_method_keep(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The method choice with the warning before keeping the stored token."""
        if self._local_phase == "local_method_keep":
            self._local_phase = "local_method"
        return await self.async_step_local_method(user_input)

    def _stored_local_token(self) -> str | None:
        """The working token of the local access being changed, if any."""
        edit = self._local_edit
        if edit is None:
            return None
        try:
            connection = (
                self._local_management()
                .current()
                .connections.get(edit.context.identity.connection_id)
            )
            if connection is None or connection.kind != LOCAL_KIND:
                return None
            access = load_local_access(connection.to_data())
            if access.endpoint != edit.context.endpoint:
                # Never hand this gateway's token to another address.
                return None
            return access.credentials.token
        except LocalCredentialError, ValueError, KeyError:
            return None

    async def _local_start(
        self, operation: Callable[[], Awaitable[None]]
    ) -> ConfigFlowResult:
        self._local_retry = operation
        origin = self._local_phase
        self._local_phase = "local_progress"
        self._local_error = None

        async def run() -> None:
            try:
                await operation()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._local_error = self._local_reported(error)
                if isinstance(error, ComparisonRefused):
                    # P81 (#169): which part of the comparison refused.
                    self._local_detail = error.reason
                self._local_phase = "local_retry"
                self._local_attempt(origin, self._local_error)
                self._local_noted = self._local_error
                if self._local_known is not None:
                    # X77: no retry can complete; the dialog ends instead.
                    self._local_phase = "local_plant_known"

        self._local_task = self.hass.async_create_task(run(), "local setup stage")
        try:
            await self._local_task
        except asyncio.CancelledError:
            if not self._local_closed:
                raise
        if self._local_closed or not self.local_available():
            return self.async_abort(reason="local_setup_unavailable")
        # Keep bounded I/O in the native form request. HA displays its loading
        # state; a fast result cannot precede a progress-event subscription.
        # Render the next form without input, so a certificate confirmation
        # can never become permission to save the connection.
        step = cast(
            Callable[[dict[str, Any] | None], Awaitable[ConfigFlowResult]],
            getattr(self, f"async_step_{self._local_phase}"),
        )
        return await step(None)

    def _local_previous_pin(self, role: PortRole) -> str | None:
        if self._local_edit is None:
            return None
        connection = (
            self._local_management()
            .current()
            .connections.get(self._local_edit.context.identity.connection_id)
        )
        if connection is None:
            return None
        try:
            access = load_local_access(connection.to_data())
        except ValueError:
            return None
        if access.endpoint != self._local_edit.context.endpoint:
            return None
        return (
            access.authentication_sha256
            if role == PortRole.AUTHENTICATION
            else access.resource_sha256
        )

    def _local_pin_key(
        self, context: ProbeContext, role: PortRole
    ) -> tuple[str, LocalEndpoint, PortRole]:
        # Each new attempt gets a new generation and possibly a new access
        # ID; the trust decision of the user is about this address and port.
        return context.identity.owner_id, context.endpoint, role

    def _local_session_pin(self, role: PortRole) -> bytes | None:
        """The fingerprint confirmed in this dialog for this address and port."""
        if self._local_edit is None or self._local_confirmed is None:
            return None
        return self._local_confirmed.get(
            self._local_pin_key(self._local_edit.context, role)
        )

    async def _local_pause(self) -> None:
        if self._local_record is not None:
            records = await enrollment_journal(self.hass).records()
            record = next(
                (
                    r
                    for r in records
                    if r.attempt_id == self._local_record.attempt_id and not r.resolved
                ),
                None,
            )
            if record is None:
                raise ConfigurationError("enrollment_context_changed")
            self._local_record = record
            if await enrollment_journal(self.hass).remaining_pause(record):
                raise ConfigurationError("enrollment_retry_later")

    async def _local_budget(self) -> LocalReadBudget:
        assert self._local_edit is not None
        return await local_budget_manager(self.hass).budget(
            self._local_edit.context, target_id=self._local_edit.target_id
        )

    async def _local_inspect(self, role: PortRole) -> None:
        await self._local_pause()
        assert self._local_edit is not None
        observation = await inspect_local_certificate(
            self._local_edit.context,
            role,
            is_current=self._local_active,
            budget=await self._local_budget(),
        )
        self._local_observation = observation
        if observation.sha256.hex() == self._local_previous_pin(
            role
        ) or observation.sha256 == self._local_session_pin(role):
            await self._local_accept_certificate()
        else:
            self._local_phase = "local_certificate"

    async def async_step_local_certificate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_certificate"):
            return denied
        observation = self._local_observation
        if observation is None or not self._local_active():
            return self.async_abort(reason="local_session_changed")
        if user_input is not None and user_input.get("confirm") is True:
            return await self._local_start(self._local_accept_certificate)
        errors = {}
        if user_input is not None:
            # Not confirmed: say so instead of showing the same page again.
            # Nothing is sent.
            errors["confirm"] = "local_certificate_unconfirmed"
        elif self._local_error:
            # Back here because the certificate changed during the sign-in.
            errors["base"] = self._local_error
            self._local_error = None
        return self._local_form(
            "local_certificate",
            vol.Schema({vol.Required("confirm", default=False): BooleanSelector()}),
            errors=errors,
            # The data port (after the sign-in) has a title of its own, so
            # the second certificate page is told apart from the first.
            step_id="local_certificate_data"
            if observation.role == PortRole.RESOURCES
            else None,
            placeholders={
                "host": markdown_literal(self._local_address),
                "port": str(observation.role.port),
                "fingerprint": observation.sha256.hex(),
                "previous": self._local_previous_pin(observation.role) or "?",
            },
        )

    async def async_step_local_certificate_data(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The certificate page of the data port."""
        return await self.async_step_local_certificate(user_input)

    async def _local_accept_certificate(self) -> None:
        observation = self._local_observation
        assert observation is not None and self._local_edit is not None
        if observation.context != self._local_edit.context or not self._local_active():
            raise ConfigurationError("configuration_changed")
        binding = CertificateBinding(
            observation.context, observation.role, observation.sha256
        )
        if self._local_confirmed is None:
            self._local_confirmed = {}
        self._local_confirmed[
            self._local_pin_key(observation.context, observation.role)
        ] = observation.sha256
        if observation.role == PortRole.AUTHENTICATION:
            self._local_auth_pin = binding
            self._local_phase = "local_auth"
        else:
            self._local_resource_pin = binding
            await self._local_verify()

    async def async_step_local_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_auth"):
            return denied
        errors = {}
        placeholders: dict[str, str] | None = None
        # What the person typed before a validation error, offered again so
        # only the missing switch has to be fixed. It lives in this call only:
        # it is never stored on the flow, in an entry or in a log.
        typed: dict[str, str] = {}
        if user_input is None and self._local_error:
            # The reason of the rejected attempt before (FLOW-5).
            errors["base"] = self._local_error
            self._local_error = None
            if errors["base"] == "local_rate_limited" and self._local_wait:
                errors["base"] = "local_rate_limited_wait"
                placeholders = {"seconds": str(self._local_wait)}
            self._local_wait = None
        if user_input is not None:
            # Spaces and line breaks at the edges come from copying; the label
            # itself has none. The pass may be typed in groups: spaces inside
            # it are left out too (like its dashes). The login is unchanged.
            login = str(user_input.get("login", "")).strip()
            password = "".join(str(user_input.get("password", "")).split())
            if user_input.get("unlocked") is not True:
                # Shown at the top as well: the switch is easy to overlook.
                errors["base"] = "local_unlock_confirm_required"
                errors["unlocked"] = "local_unlock_confirm_required"
                typed = {"login": login, "password": password}
                self._local_detail = NOT_SENT
            else:
                try:
                    label = LabelCredentials(login, password)
                except ValueError:
                    errors["base"] = "local_invalid_label_format"
                    typed = {"login": login, "password": password}
                    self._local_detail = NOT_SENT
                else:
                    # The retry callback never retains device-label credentials.
                    result = await self._local_start(lambda: self._local_create(label))
                    self._local_retry = self._local_resume_pending
                    return result
        schema = vol.Schema(
            {
                # The login is visible, so a typo can be seen; the pass
                # field has its own show and hide switch.
                vol.Required("login"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.TEXT)
                ),
                vol.Required("password"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Required("unlocked", default=False): BooleanSelector(),
            }
        )
        return self._local_form(
            "local_auth",
            self.add_suggested_values_to_schema(schema, typed) if typed else schema,
            errors=errors,
            placeholders=placeholders,
        )

    async def _local_create(self, label: LabelCredentials) -> None:
        assert self._local_edit is not None
        if self._local_auth_pin is None:
            # The sign-in port's certificate is not confirmed (again): check
            # it first; nothing is sent with the label.
            await self._local_inspect(PortRole.AUTHENTICATION)
            return
        journal = enrollment_journal(self.hass)
        self._local_record = await journal.create(
            self._local_edit,
            label,
            self._local_auth_pin,
            current=self._local_management().current,
            is_active=self._local_active,
        )
        if self._local_record.state != AuthState.RECEIVED:
            problem = self._local_record.problem
            self._local_error = local_error(problem)
            status = rejection_status(problem)
            self._local_detail = f"http_{status}" if status is not None else None
            if problem is AuthProblem.RATE_LIMITED:
                pause = await journal.remaining_pause(self._local_record)
                self._local_wait = math.ceil(pause) if pause > 0 else None
            if self._local_record.resolved:
                # FLOW-5: certainly no token; sign in again right away with
                # the certificate already confirmed.
                self._local_record = None
                if problem in (AuthProblem.CERTIFICATE_CHANGED, AuthProblem.TLS):
                    # Check the sign-in port again instead of repeating a
                    # sign-in that cannot work with the old certificate.
                    self._local_auth_pin = None
                    await self._local_inspect(PortRole.AUTHENTICATION)
                    return
                self._local_phase = "local_auth"
                return
            self._local_phase = "local_pending"
            return
        await self._local_inspect(PortRole.RESOURCES)

    async def async_step_local_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_token"):
            return denied
        errors = {}
        if user_input is not None:
            assert self._local_edit is not None
            try:
                self._local_record = await enrollment_journal(self.hass).import_token(
                    self._local_edit,
                    user_input.get("token"),
                    current=self._local_management().current,
                    is_active=self._local_active,
                )
            except LocalCredentialError:
                errors["token"] = "local_invalid_token"
            except ValueError as error:
                errors["base"] = self._local_reported(error)
            else:
                return await self._local_start(
                    lambda: self._local_inspect(PortRole.RESOURCES)
                )
        return self._local_form(
            "local_token",
            vol.Schema(
                {
                    vol.Required("token"): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    async def _local_resume_pending(self) -> None:
        records = await enrollment_journal(self.hass).records()
        self._local_record = next(
            (
                r
                for r in records
                if r.owner_id == self._local_owner_id
                and r.target_id == self._local_target
                and not r.resolved
            ),
            None,
        )
        if self._local_record is not None:
            self._local_phase = "local_pending"
        elif self._local_auth_pin is None:
            # After a changed certificate whose new check failed: retrying
            # means checking the sign-in port again, not a sign-in without
            # a confirmed certificate.
            await self._local_inspect(PortRole.AUTHENTICATION)
        else:
            self._local_phase = "local_auth"

    async def async_step_local_pending(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_pending"):
            return denied
        record = self._local_record
        if record is None:
            return self.async_abort(reason="local_session_changed")
        journal = enrollment_journal(self.hass)
        try:
            current = self._local_management().current()
            status = await journal.recovery_status(record.attempt_id, current)
            if status == RecoveryStatus.APPLIED:
                await async_dismiss_known_discoveries(self.hass)
                return self.async_abort(reason="local_setup_complete")
            actions = (
                ["continue", "discard", "later"]
                if status == RecoveryStatus.READY
                else ["discard", "later"]
            )
            errors = {"base": self._local_error} if self._local_error else {}
            if user_input is not None:
                action = user_input.get("action")
                if action == "later":
                    return self.async_abort(reason="local_pending_saved")
                if action == "discard":
                    if user_input.get("confirm") is not True:
                        errors["confirm"] = "local_confirmation_required"
                    else:
                        await journal.discard(
                            record.attempt_id, current.owner_id, confirmed=True
                        )
                        self._local_record = None
                        self._local_edit = None
                        self._local_resource_pin = self._local_auth_pin = None
                        self._local_phase = "local_address"
                        return await self.async_step_local_address()
                elif action == "continue" and status == RecoveryStatus.READY:
                    resumed = await journal.resume(record.attempt_id, current)
                    self._local_edit = resumed.edit
                    self._local_address = resumed.edit.context.endpoint.host
                    self._local_auth_pin = resumed.authentication_binding
                    return await self._local_start(
                        lambda: self._local_inspect(PortRole.RESOURCES)
                    )
                elif action not in actions:
                    return self.async_abort(reason="local_session_changed")
        except ValueError as error:
            if local_error(error) == "local_storage_failed":
                self._local_attempt("local_pending", "local_storage_failed")
                return self.async_abort(reason="local_storage_failed")
            return self.async_abort(reason="local_session_changed")
        if status == RecoveryStatus.CONFLICT:
            errors["base"] = "local_configuration_changed"
        return self._local_form(
            "local_pending",
            vol.Schema(
                {
                    vol.Required("action"): translated_selection(
                        actions, "local_pending_action"
                    ),
                    vol.Optional("confirm", default=False): BooleanSelector(),
                }
            ),
            errors=errors,
            placeholders={
                "seconds": str(math.ceil(await journal.remaining_pause(record)))
            },
        )

    async def _local_verify(self, *, final: bool = False) -> None:
        await self._local_pause()
        assert (
            self._local_edit is not None
            and self._local_resource_pin is not None
            and self._local_record is not None
            and self._local_record.credentials is not None
        )
        management = self._local_management()
        try:
            proof = await self._local_read_check(management)
        except LocalSetupProbeError as error:
            if error.retry_after_seconds is not None or str(error) in (
                "rate_limited",
                "service_unavailable",
            ):
                await enrollment_journal(self.hass).defer(
                    self._local_record.attempt_id,
                    management.current().owner_id,
                    error.retry_after_seconds
                    if error.retry_after_seconds is not None
                    else 60,
                )
            raise
        support = setup_support(self.hass)
        if support is None:
            raise ConfigurationError("configuration_changed")
        current = management.current()
        contract: ScopedIdentityContract | None
        target = current.targets.get(self._local_edit.target_id)
        if is_new_local_plant(current, self._local_edit.target_id) or (
            target is not None and target.kind == "local_installation"
        ):
            # P49b step 7: a plant without a cloud (new or kept); no source is
            # compared, a kept one must report its own local identity.
            contract = ScopedIdentityContract(
                current.owner_id,
                self._local_edit.target_id,
                proof.access.gateway_id,
                LOCAL_FIRST,
            )
        elif support.verify_identity is not None:
            contract = await support.verify_identity(
                current, self._local_edit.target_id, proof
            )
        else:
            contract = support.identity_contract(
                current, self._local_edit.target_id, proof.access.gateway_id
            )
        if contract is None:
            raise ConfigurationError("identity_contract_required")
        pairs = contract.verified_pairs(
            management.current(), self._local_edit.target_id, proof.access.gateway_id
        )
        try:
            prepare_local_configuration(
                self._local_edit,
                proof,
                cloud_snapshots(self.hass),
                verified_namespace_pairs=pairs,
                contract_id=contract.contract_id,
            )
        except ConfigurationError as error:
            if str(error) == "local_plant_known":
                # Never a new plant: this attempt can never complete. X77: the
                # token created for it is revoked first (the gateway's token
                # list is limited), then the attempt is forgotten.
                created = self._local_record.credentials.origin == TokenOrigin.CREATED
                revoked = created and await self._local_revoke_fresh(
                    proof.access.gateway_id
                )
                await enrollment_journal(self.hass).discard(
                    self._local_record.attempt_id, current.owner_id, confirmed=True
                )
                self._local_record = None
                self._local_known = (
                    "local_plant_known_revoked"
                    if revoked
                    else "local_plant_known_token_kept"
                    if created
                    else "local_plant_known",
                    self._known_entry_title(proof.access.gateway_id),
                )
            raise
        self._local_gateway = proof.access.gateway_id
        if final:
            await complete_local_setup(
                management,
                enrollment_journal(self.hass),
                self._local_record.attempt_id,
                proof,
                contract=contract,
            )
            self._local_attempt("local_result", None)
            self._local_phase = "local_done"
            await async_dismiss_known_discoveries(self.hass)
        else:
            self._local_phase = "local_result"

    async def _local_revoke_fresh(self, gateway_id: str) -> bool:
        """X77: revoke the token this attempt created, with that token.

        The gateway revokes only the token a request signs in with, so only
        this attempt's own token can go. It is the own token most likely
        created last (the mark of the token dialog, with the other saved
        accesses to this gateway); without a clear mark nothing is sent.
        Exactly one revocation, never repeated; any failure keeps the token.
        """
        record, edit, binding = (
            self._local_record,
            self._local_edit,
            self._local_auth_pin,
        )
        if (
            record is None
            or edit is None
            or binding is None
            or record.credentials is None
            or record.credentials.origin != TokenOrigin.CREATED
        ):
            return False
        from .local_token_flow import token_use

        token = record.credentials.token
        try:
            budget = await self._local_budget()
            listed = await list_gateway_tokens(
                edit.context,
                token,
                binding,
                is_current=self._local_active,
                budget=budget,
            )
            if listed.tokens is None:
                return False
            others = [
                (item.verified_at, item.credentials.origin == TokenOrigin.CREATED)
                for _entry_id, _connection_id, item in saved_local_accesses(self.hass)
                if item.gateway_id == gateway_id and item.credentials.token != token
            ]
            use = token_use(
                [item for item in listed.tokens if item.own],
                time.time(),
                created=True,
                other_accesses=others,
            )
            if len(use.this) != 1:
                return False
            outcome = await revoke_gateway_token(
                edit.context,
                token,
                binding,
                use.this[0],
                is_current=self._local_active,
                budget=budget,
            )
        except Exception as error:  # the dialog still ends with its note
            _LOGGER.debug(
                "The new token could not be revoked (%s)", type(error).__name__
            )
            return False
        return outcome.state in (RevokeState.REVOKED, RevokeState.ACCESS_ENDED)

    def _known_entry_title(self, gateway_id: str) -> str:
        """The title of the entry whose plant already has this gateway."""
        for entry, snapshot in readable_entry_snapshots(self.hass):
            if any(
                reference.value == gateway_id
                for reference in gateway_references((snapshot,))
            ):
                return entry.title
        return "?"

    async def async_step_local_plant_known(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """X77: the gateway belongs to a known plant; the dialog ends."""
        if denied := self._local_guard("local_plant_known"):
            return denied
        known = self._local_known
        if known is None:
            return self.async_abort(reason="local_session_changed")
        self._local_phase = ""
        return self.async_abort(
            reason=known[0],
            description_placeholders={"entry": markdown_literal(known[1])},
        )

    async def _local_read_check(
        self, management: ConfigurationManagement
    ) -> VerifiedLocalSetup:
        """The read check; a gateway still collecting its system information
        is asked again after a wait, as often as INCOMPLETE_SYSTEM_CHECKS and
        while the wait ends within INCOMPLETE_SYSTEM_LIMIT_SECONDS."""
        assert (
            self._local_edit is not None
            and self._local_resource_pin is not None
            and self._local_record is not None
            and self._local_record.credentials is not None
        )
        loop = asyncio.get_running_loop()
        deadline = loop.time() + INCOMPLETE_SYSTEM_LIMIT_SECONDS
        checks = 0
        while True:
            checks += 1
            try:
                return await verify_local_setup(
                    self._local_edit,
                    self._local_record.credentials,
                    self._local_resource_pin,
                    authentication_binding=self._local_auth_pin,
                    current=management.current,
                    is_active=self._local_active,
                    budget=await self._local_budget(),
                )
            except LocalSetupProbeError as error:
                if (
                    str(error) != "system_information_incomplete"
                    or checks >= INCOMPLETE_SYSTEM_CHECKS
                    or loop.time() + INCOMPLETE_SYSTEM_WAIT_SECONDS >= deadline
                ):
                    raise
            _LOGGER.debug(
                "The gateway is still collecting its system information; "
                "read check %d of %d follows",
                checks + 1,
                INCOMPLETE_SYSTEM_CHECKS,
            )
            await asyncio.sleep(INCOMPLETE_SYSTEM_WAIT_SECONDS)

    async def async_step_local_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_result"):
            return denied
        if user_input is not None:
            # OK saves; to keep nothing, the dialog is closed.
            return await self._local_start(lambda: self._local_verify(final=True))
        return self._local_form(
            "local_result",
            placeholders={
                "host": markdown_literal(self._local_address),
                "gateway": markdown_literal(self._local_gateway),
            },
        )

    async def async_step_local_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_retry"):
            return denied
        if self._local_record is not None:
            self._local_phase = "local_pending"
            return await self.async_step_local_pending(user_input)
        if user_input is not None and self._local_retry is not None:
            return await self._local_start(self._local_retry)
        return self._local_form(
            "local_retry", errors={"base": self._local_error or "local_unexpected"}
        )

    async def async_step_local_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if denied := self._local_guard("local_done"):
            return denied
        return self.async_abort(reason="local_setup_complete")

    @callback
    def async_remove(self) -> None:
        if (
            self._local_phase
            and self._local_owner_id
            and not self.context.get("handed_off")
        ):
            # P49b step 7: a closed local setup of an entry still without
            # any access asks to finish it.
            from .managed_entry import sync_setup_issue

            entry = self.hass.config_entries.async_get_entry(self._local_owner_id)
            if entry is not None:
                sync_setup_issue(self.hass, entry)
        forget_discovery_flow(self.hass, self.flow_id)
        self._local_closed = True
        if self._local_task is not None and not self._local_task.done():
            self._local_task.cancel()
        self._local_record = self._local_observation = None
        self._local_edit = None
        self._local_auth_pin = self._local_resource_pin = None
        self._local_confirmed = None
        self._local_retry = None
        self._local_discovery = None
        super().async_remove()
