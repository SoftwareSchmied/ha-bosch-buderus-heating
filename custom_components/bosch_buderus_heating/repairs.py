"""Repair flows for Bosch/Buderus Home Comfort."""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol, cast

from homeassistant.components.repairs import RepairsFlow
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlowContext,
    ConfigFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    # Home Assistant 2026.3 has no runtime alias; annotations stay lazy.
    from homeassistant.components.repairs import RepairsFlowResult

from .access_types import reauthenticates
from .cloud_change_notes import NO_VALUES, NO_VALUES_PREFIX, no_values_issue_id
from .configuration import CLOUD_KIND, ConfigurationError
from .configuration_access import EntryConfiguration
from .configuration_management import (
    TARGETS_NOT_FOUND_PREFIX,
    ConfigurationManagement,
    ConnectionEdit,
    not_found_bindings,
    section,
)
from .connection_runtime import (
    REAUTH_WAITING_KEY,
    REAUTH_WAITING_PREFIX,
    SourceContext,
)
from .const import (
    DOMAIN,
    FIRMWARE_ISSUE_PREFIX,
    GATEWAY_EXCHANGE_ISSUE_PREFIX,
    LOCAL_ADDRESS_ISSUE_PREFIX,
    LOCAL_START_ISSUE_PREFIX,
    MISSING_CONTROLS_ISSUE_PREFIX,
    PRECONDITION_ISSUE_PREFIX,
    RATE_LIMIT_ISSUE_PREFIX,
    SIGN_IN_ANSWER_LOST_ISSUE_PREFIX,
    SYSTEM_NOTICE_ISSUE_PREFIX,
    PollingProfile,
)
from .entry_reloads import OPTIONS as RELOAD_OPTIONS
from .entry_reloads import note_cause
from .entry_runtime import runtime_of
from .gateway_exchange import (
    ExchangeCheck,
    GatewayExchangeError,
    ModuleEvidence,
    async_check_exchange,
    async_exchange_gateway,
    module_fingerprints,
    short_id,
)
from .ha_schema import validation as vol
from .icom_address import ISSUE_PREFIX as ICOM_ADDRESS_PREFIX
from .icom_address import issue_id as icom_issue_id
from .icom_private_passcode import ISSUE_PREFIX as ICOM_PASSWORD_PREFIX
from .icom_private_passcode import TRANSLATION_KEY as ICOM_PASSWORD_TRANSLATION_KEY
from .icom_private_passcode import issue_id as icom_password_issue_id
from .local_only_cleanup import ISSUE_PREFIX as WITHOUT_SOURCE_PREFIX
from .local_only_cleanup import TRANSLATION_KEY as WITHOUT_SOURCE_KEY
from .local_only_cleanup import async_offered, async_remove_selected
from .local_only_cleanup import issue_id as without_source_issue_id
from .log_helpers import log_failure
from .managed_open_web_api import OPEN_WEB_API_KIND
from .open_web_api_flow import (
    KEYS_URL,
    STEP_KEY,
    STEP_KEY_STEPS,
    STEP_MISSING,
    STEP_SAVE_MISSING,
    KeyEntryPoint,
    OpenWebApiKeyPages,
    link_placeholders,
    open_web_api_offered,
)
from .open_web_api_key_entry import (
    GATEWAY_NOT_IN_ACCOUNT,
    MISSING_NOT_CONFIRMED,
    WRONG_ACCOUNT,
    KeyCheck,
    KeyEntryError,
    ListResult,
    apply_key,
    bound_gateways,
    check_key,
)
from .open_web_api_repairs import (
    ACCESS_ENDED_PREFIX,
    EXPIRES_SOON_PREFIX,
    NOT_SUPPORTED_PREFIX,
    READ_ONLY_PREFIX,
    TRANSLATION_KEYS,
    days_left,
)
from .repair_scope import repair_id

_LOGGER = logging.getLogger(__name__)


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the repair flow of a supported issue (plan 6.6, ``REPAIR_SPECS``).

    The issue's prefix names its spec; an unknown prefix, a note without a
    flow or data that do not fit the spec open ``InvalidRepairFlow``, never a
    silent fallback.
    """
    spec = repair_spec(issue_id)
    if spec is None:
        return InvalidRepairFlow()
    values: Mapping[str, Any] = data or {}
    entry_id = values.get("entry_id")
    entry = (
        hass.config_entries.async_get_entry(entry_id)
        if isinstance(entry_id, str)
        else None
    )
    context = RepairContext(hass, issue_id, values, entry_id, entry)
    if not spec.needs_entry:
        # A note that outlives its entry (the imported recordings).
        return spec.flow(context) if spec.flow is not None else InvalidRepairFlow()
    if not isinstance(entry_id, str):
        return InvalidRepairFlow()
    if entry is None or entry.version != 4:
        # An entry before version 4 (or one already removed) has its own
        # notes, one per entry; the flow aborts for a removed entry.
        builder = spec.legacy_flow
        return builder(context) if builder is not None else InvalidRepairFlow()
    if spec.flow is None or not spec.fits(context):
        return InvalidRepairFlow()
    return spec.flow(context)


type RepairScope = Literal["entry", "access", "binding", "gateway", "statistics"]
type BindingRule = Literal["required", "absent", "any"]


@dataclass(frozen=True, slots=True)
class RepairContext:
    """An issue as its repair is opened: its ID, its data and its entry."""

    hass: HomeAssistant
    issue_id: str
    data: Mapping[str, Any]
    entry_id: object
    entry: ConfigEntry[Any] | None

    @property
    def connection(self) -> object:
        return self.data.get("connection_id")

    @property
    def binding(self) -> object:
        return self.data.get("binding_id")


@dataclass(frozen=True, slots=True)
class RepairSpec:
    """One family of repair notes (plan 6.6).

    ``prefix``: the start of each issue ID of the family; ``scope``: what one
    note stands for; ``variants``: the translation key of each cause (the
    texts differ, the flow is the same); ``extra_fields``: issue data the
    flow needs besides entry, access and binding; ``kinds``: the kinds of
    access the note is for (None: any); ``persistent``: whether the note
    outlives a restart; ``binding``: whether the issue data name a binding;
    ``issue_id``: how the issue ID is built (None: ``repair_id`` over entry,
    access and binding); ``flow``: the flow for an entry of version 4,
    ``legacy_flow``: for an entry before version 4 or one already removed
    (None: the note is not fixable there); ``needs_entry``: False for a note
    that outlives its entry.
    """

    prefix: str
    scope: RepairScope
    variants: Mapping[str, str]
    extra_fields: tuple[str, ...] = ()
    kinds: frozenset[str] | None = None
    persistent: bool = False
    binding: BindingRule = "absent"
    issue_id: Callable[[RepairContext], str] | None = None
    flow: Callable[[RepairContext], RepairsFlow] | None = None
    legacy_flow: Callable[[RepairContext], RepairsFlow] | None = None
    needs_entry: bool = True

    def fits(self, context: RepairContext) -> bool:
        """The issue data name what the flow needs and the issue ID is the
        one the data give (an entry of version 4)."""
        connection, binding = context.connection, context.binding
        entry = context.entry
        if entry is None:
            return False
        if (
            self.scope in ("access", "binding")
            or self.issue_id is None
            or self.kinds is not None
        ) and not isinstance(connection, str):
            return False
        if self.binding == "required" and not isinstance(binding, str):
            return False
        if self.binding == "absent" and binding is not None:
            return False
        if any(
            not isinstance(context.data.get(name), str) for name in self.extra_fields
        ):
            return False
        if self.kinds is not None:
            if not isinstance(connection, str):
                return False
            try:
                stored = ConfigurationManagement(context.hass, entry).current()
            except ConfigurationError:
                return False
            access = stored.connections.get(connection)
            if access is None or access.kind not in self.kinds:
                return False
        if self.issue_id is not None:
            expected = self.issue_id(context)
        elif isinstance(connection, str):
            expected = repair_id(
                self.prefix,
                entry,
                connection,
                binding if isinstance(binding, str) else None,
            )
        else:
            return False
        return context.issue_id == expected


def repair_spec(issue_id: str) -> RepairSpec | None:
    """The spec whose prefix starts the issue ID (no prefix starts another)."""
    return next(
        (spec for prefix, spec in REPAIR_SPECS.items() if issue_id.startswith(prefix)),
        None,
    )


# Every confirmation starts with its form: Home Assistant hands the issue to
# the first step as input, which is no confirmation.


class InvalidRepairFlow(RepairsFlow):
    """Abort a repair whose config entry no longer exists."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Abort an invalid repair flow."""
        return self.async_abort(reason="entry_not_found")


class ManagedRepairFlow(RepairsFlow):
    """Change only the confirmed access or rediscover only its affected source."""

    def __init__(
        self, entry_id: str, issue_id: str, connection_id: str, binding_id: str | None
    ) -> None:
        self._entry_id, self._issue_id = entry_id, issue_id
        self._connection_id, self._binding_id = connection_id, binding_id
        self._edit: ConnectionEdit | None = None
        self._source: SourceContext | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from .managed_entry import ManagedEntry

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        try:
            manager = ConfigurationManagement(self.hass, entry)
            current = manager.edit(self._connection_id)
            if manager.current().connections[self._connection_id].kind != CLOUD_KIND:
                raise ConfigurationError("unsupported_connection")
            if user_input is None:
                self._edit = current
                if self._binding_id is not None:
                    runtime = getattr(entry, "runtime_data", None)
                    self._source = (
                        runtime.connections.source_context(self._binding_id)
                        if isinstance(runtime, ManagedEntry)
                        else None
                    )
                    if (
                        self._source is None
                        or self._source.generation.connection_id != self._connection_id
                    ):
                        raise ConfigurationError("binding_unavailable")
                return self.async_show_form(step_id="confirm")
            if self._edit != current:
                raise ConfigurationError("configuration_changed")
            if self._binding_id is None:
                manager.set_polling_profile(current, PollingProfile.CLOUD_FRIENDLY)
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            elif self._source is not None:
                self._source.runtime.restart_source(self._source)
            else:
                raise ConfigurationError("binding_unavailable")
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        return self.async_create_entry(data={})


class WaitingReauthRepairFlow(RepairsFlow):
    """B-076: sign in now to an access that waits while another access of the
    entry signs in again first. The open sign-in ends and is offered again
    afterwards; nothing is stored here."""

    def __init__(self, entry_id: str, connection_id: str) -> None:
        self._entry_id, self._connection_id = entry_id, connection_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from .managed_entry import ManagedEntry

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        runtime = runtime_of(entry)
        if (
            not isinstance(runtime, ManagedEntry)
            or self._connection_id not in runtime.connections.pending_reauthentication
        ):
            return self.async_abort(reason="not_waiting")
        if user_input is None:
            return self.async_show_form(step_id="confirm")
        if not runtime.connections.prefer_reauthentication(self._connection_id):
            return self.async_abort(reason="not_waiting")
        for flow in entry.async_get_active_flows(self.hass, {SOURCE_REAUTH}):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])
        entry.async_start_reauth(
            self.hass,
            context=cast(ConfigFlowContext, {"connection_id": self._connection_id}),
        )
        return self.async_create_entry(data={})


class _RetryableStart(Protocol):
    def retry_start(self) -> bool: ...


class LocalStartRepairFlow(RepairsFlow):
    """B01: try the failing start check of a local access again now.

    Home Assistant removes the note when the flow ends; it comes back with
    the next failed check, and a successful one keeps it away.
    """

    def __init__(self, entry_id: str, binding_id: str, problem: str) -> None:
        self._entry_id, self._binding_id = entry_id, binding_id
        self._problem = problem

    def _source(self) -> _RetryableStart | None:
        """The running local source of the note, if it still runs."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        runtime = getattr(getattr(entry, "runtime_data", None), "connections", None)
        lookup = getattr(runtime, "source_driver", None)
        driver = lookup(self._binding_id) if callable(lookup) else None
        if not callable(getattr(driver, "retry_start", None)):
            return None
        return cast(_RetryableStart, driver)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            return self.async_abort(reason="entry_not_found")
        source = self._source()
        if source is None:
            return self.async_abort(reason="configuration_changed")
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", description_placeholders={"code": self._problem}
            )
        if not source.retry_start():
            return self.async_abort(reason="configuration_changed")
        return self.async_create_entry(data={})


class IcomAddressRepairFlow(RepairsFlow):
    """P16.3: save the address an iCom gateway was found at, once confirmed.

    The gateway is proved there once more (its answer decrypts with the
    stored passwords) right before the address is saved.
    """

    def __init__(self, issue_id: str) -> None:
        self._issue_id = issue_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from . import icom_address

        item = icom_address.offered(self.hass, self._issue_id)
        if item is None:
            # Kept in memory only, for example gone after a restart.
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return self.async_abort(reason="p16_icom_address_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is True:
                outcome = await icom_address.apply(self.hass, self._issue_id)
                if outcome == "applied":
                    return self.async_create_entry(data={})
                return self.async_abort(reason=outcome)
            errors["base"] = "confirmation_required"
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            description_placeholders={
                "address": icom_address.address(item[2], item[3])
            },
            errors=errors,
        )


class IcomPrivatePasswordRepairFlow(RepairsFlow):
    """R-12: set a new private password on a gateway in the reset state.

    Offered only while the running access sees the gateway answer in that
    state; the gateway is checked once more right before the one request,
    and nothing is sent when it no longer is. A password that is set is never
    changed. The new password is saved only after a read confirmed it.
    """

    def __init__(self, entry_id: str, issue_id: str, connection_id: str) -> None:
        self._entry_id, self._issue_id = entry_id, issue_id
        self._connection_id = connection_id

    def _reset_access(self) -> Any:
        """The stored access of the connection while its gateway is reset."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        runtime = getattr(getattr(entry, "runtime_data", None), "connections", None)
        snapshot = getattr(runtime, "snapshot", None)
        lookup = getattr(runtime, "source_driver", None)
        if snapshot is None or not callable(lookup):
            return None
        for binding_id, binding in snapshot.bindings.items():
            if binding.connection_id != self._connection_id:
                continue
            driver = lookup(binding_id)
            access = getattr(driver, "access", None)
            if getattr(driver, "private_password_reset", False) is True and (
                access is not None
            ):
                return access
        return None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_password()

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession
        from homeassistant.helpers.selector import (
            TextSelector,
            TextSelectorConfig,
            TextSelectorType,
        )

        from .icom_private_passcode import (
            SET,
            async_set_private_password,
            valid_new_password,
        )

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        access = self._reset_access()
        if access is None:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return self.async_abort(reason="icom_password_not_reset")
        errors: dict[str, str] = {}
        if user_input is not None:
            new = user_input.get("new_password")
            if not valid_new_password(new):
                errors["new_password"] = "icom_password_invalid"
            elif user_input.get("repeat_password") != new:
                errors["repeat_password"] = "icom_password_mismatch"
            else:
                outcome = await async_set_private_password(
                    async_get_clientsession(self.hass), access, cast(str, new)
                )
                if outcome != SET:
                    return self.async_abort(reason=outcome)
                saved = ConfigurationManagement(
                    self.hass, entry
                ).update_icom_private_password(
                    self._connection_id, access.gateway_password, cast(str, new)
                )
                ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
                if saved is None:
                    return self.async_abort(reason="icom_password_set_not_saved")
                return self.async_create_entry(data={})
        hidden = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        return self.async_show_form(
            step_id="password",
            data_schema=vol.Schema(
                {
                    vol.Required("new_password"): hidden,
                    vol.Required("repeat_password"): hidden,
                }
            ),
            errors=errors,
        )


class LocalAddressRepairFlow(RepairsFlow):
    """Save the new address of a moved gateway after explicit confirmation.

    The address was proven by the certificate confirmed at setup; it is
    proven once more right before the change. Nothing is sent with a token.
    """

    def __init__(self, issue_id: str) -> None:
        self._issue_id = issue_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        from . import local_address

        item = local_address.candidate(self.hass, self._issue_id)
        if item is None:
            # Kept in memory only, for example gone after a restart.
            local_address.withdraw(self.hass, self._issue_id)
            return self.async_abort(reason="local_address_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is True:
                outcome = await local_address.apply_address(self.hass, self._issue_id)
                if outcome == "applied":
                    return self.async_create_entry(data={})
                return self.async_abort(reason=outcome)
            errors["base"] = "confirmation_required"
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            description_placeholders={
                "previous": item.previous.host,
                "address": item.endpoint.host,
            },
            errors=errors,
        )


class RateLimitRepairFlow(RepairsFlow):
    """Switch an affected entry to the cloud-friendly polling profile."""

    def __init__(self, entry_id: str, issue_id: str) -> None:
        self._entry_id = entry_id
        self._issue_id = issue_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Start the confirmation step."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Apply a lower request frequency after user confirmation."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        if user_input is None:
            return self.async_show_form(step_id="confirm")

        # GA96 (Q9): the changed setting is why the entry is set up anew.
        note_cause(self.hass, entry.entry_id, RELOAD_OPTIONS)
        changed = self.hass.config_entries.async_update_entry(
            entry,
            options=EntryConfiguration(entry).polling_options(
                PollingProfile.CLOUD_FRIENDLY
            ),
        )
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        if (
            not changed
            or entry.state is not ConfigEntryState.LOADED
            or not entry.update_listeners
        ):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data={})


class FirmwareCompatibilityRepairFlow(RepairsFlow):
    """Rediscover capabilities after a possible PointT firmware schema change."""

    def __init__(self, entry_id: str, issue_id: str) -> None:
        self._entry_id = entry_id
        self._issue_id = issue_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Start the rediscovery confirmation step."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Reload and let capability checks decide whether the issue remains."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        if user_input is None:
            return self.async_show_form(step_id="confirm")

        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data={})


class RecordingsStatisticsRepairFlow(RepairsFlow):
    """Delete the imported recordings of a removed entry's gateway."""

    def __init__(self, issue_id: str, digest: str) -> None:
        self._issue_id = issue_id
        self._digest = digest

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Start the confirmation step."""
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Delete only after the confirmation; nothing left, nothing done."""
        from .recordings.manager import async_imported_statistics

        found = (
            await async_imported_statistics(self.hass, self._digest)
            if "recorder" in self.hass.config.components
            else []
        )
        if not found:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return self.async_abort(reason="recordings_statistics_gone")
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", description_placeholders={"count": str(len(found))}
            )
        from homeassistant.components.recorder import get_instance

        get_instance(self.hass).async_clear_statistics(found)
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        return self.async_create_entry(data={})


class EntitiesWithoutSourceRepairFlow(RepairsFlow):
    """E16 (plan 3.16 rule 6): remove local entities without a possible source.

    The list appears only here: the entries the integration disabled that
    nobody uses (selected) and the entries beside a cloud sensor with
    another unit (8C-c, rule 7; removed only when selected), and the enabled
    entries nobody touched (AENDERUNGEN 0f no. 23; never selected, Home
    Assistant cannot tell about dashboards). Each is checked again right
    before it is removed.
    """

    REMOVE = "remove"
    REMOVE_UNIT_MISMATCH = "remove_unit_mismatch"
    REMOVE_ACTIVE = "remove_active"

    def __init__(self, entry_id: str, target_id: str, issue_id: str) -> None:
        self._entry_id, self._target_id = entry_id, target_id
        self._issue_id = issue_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            return self.async_abort(reason="entry_not_found")
        offered = await async_offered(self.hass, self._entry_id, self._target_id)
        if offered is None:
            return self.async_abort(reason="entities_without_source_unknown")
        if not offered.count:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
            return self.async_abort(reason="entities_without_source_gone")
        if user_input is None:
            fields: dict[Any, Any] = {}
            if offered.no_source:
                fields[vol.Optional(self.REMOVE, default=list(offered.no_source))] = (
                    _entity_choice(offered.no_source)
                )
            if offered.unit_mismatch:
                fields[vol.Optional(self.REMOVE_UNIT_MISMATCH, default=[])] = (
                    _entity_choice(offered.unit_mismatch)
                )
            if offered.active_untouched:
                fields[vol.Optional(self.REMOVE_ACTIVE, default=[])] = _entity_choice(
                    offered.active_untouched
                )
            return self.async_show_form(
                step_id="confirm",
                data_schema=vol.Schema(fields),
                description_placeholders={"count": str(offered.count)},
            )
        selected = {
            *(
                item
                for item in user_input.get(self.REMOVE, ())
                if item in offered.no_source
            ),
            *(
                item
                for item in user_input.get(self.REMOVE_UNIT_MISMATCH, ())
                if item in offered.unit_mismatch
            ),
            *(
                item
                for item in user_input.get(self.REMOVE_ACTIVE, ())
                if item in offered.active_untouched
            ),
        }
        await async_remove_selected(
            self.hass, self._entry_id, self._target_id, selected
        )
        left = await async_offered(self.hass, self._entry_id, self._target_id)
        if left is not None and left.count:
            # Home Assistant removes the note when a flow ends with an entry:
            # only once nothing is left (an empty choice or one group kept
            # leaves the note, with what is left).
            return self.async_abort(
                reason="entities_without_source_kept",
                description_placeholders={"count": str(left.count)},
            )
        return self.async_create_entry(data={})


def _entity_choice(entity_ids: tuple[str, ...]) -> SelectSelector:
    """A list of entity IDs to tick, each selected or not."""
    return SelectSelector(
        SelectSelectorConfig(
            options=list(entity_ids),
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )


def _without_source_flow(context: RepairContext) -> RepairsFlow:
    return EntitiesWithoutSourceRepairFlow(
        _entry_id(context), cast(str, context.data["target_id"]), context.issue_id
    )


# ------------------------------------------- the key of the Open Web API
STEP_INIT: Final = "init"
KEY_REPLACED: Final = "open_web_api_key_replaced"


class OpenWebApiKeyRepairFlow(OpenWebApiKeyPages, RepairsFlow):  # type: ignore[misc]
    """Plan 6.3, 6.6: "Replace key", the one flow of the notes "key expires
    soon" and "key may only read" (ways 6 and 7 of KEY_ENTRY_WAYS): a menu
    with the key form and the steps that get a key; the new key is checked
    in the scope of the access (one GET /gateways); the switched-on gateways
    it does not reach are named and confirmed before it is saved (tolerant
    like the app; they rest, ``not_listed``); one save with ``apply_key``.
    The page after the save reminds to revoke the old key in the developer
    portal. The key is never shown: a password field, never filled in, in
    no placeholder, error or log line."""

    _owa_dark = STEP_INIT

    def __init__(
        self, entry_id: str, issue_id: str, connection_id: str, point: KeyEntryPoint
    ) -> None:
        self._entry_id, self._issue_id = entry_id, issue_id
        self._connection_id, self._point = connection_id, point
        self._entry: ConfigEntry[Any] | None = None
        self._managed_edit: ConnectionEdit | None = None

    def _access(self) -> tuple[ConfigEntry[Any], ConnectionEdit] | None:
        """The entry and the edit of the access, while it is one with a key."""
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return None
        try:
            management = ConfigurationManagement(self.hass, entry)
            edit = management.edit(self._connection_id)
            kind = management.current().connections[self._connection_id].kind
        except ConfigurationError, KeyError:
            return None
        return (entry, edit) if kind == OPEN_WEB_API_KIND else None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        # Home Assistant hands the issue to the first step; it is no choice.
        if self.hass.config_entries.async_get_entry(self._entry_id) is None:
            return cast(ConfigFlowResult, self.async_abort(reason="entry_not_found"))
        found = self._access()
        if found is None or not open_web_api_offered():
            return cast(
                ConfigFlowResult, self.async_abort(reason="configuration_changed")
            )
        self._entry, self._managed_edit = found
        self.open_key_pages(self._point, STEP_INIT)
        # The page says why the note came (RV-OA-UX3 round 3: a fixable note
        # has no description of its own): the title and, for "expires soon",
        # the days left as the note names them (counted like the note when
        # it is gone).
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self._issue_id)
        days = dict(issue.translation_placeholders or {}).get("days") if issue else None
        if days is None:
            settings = section(
                ConfigurationManagement(self.hass, found[0]).current().to_options(),
                "connections",
            ).get(self._connection_id, {})
            left = days_left(settings, dt_util.now().date())
            days = str(left if left is not None else 0)
        return self.async_show_menu(
            step_id=STEP_INIT,
            menu_options=[STEP_KEY, STEP_KEY_STEPS],
            description_placeholders={
                **link_placeholders(self.hass.config.language),
                "title": found[0].title,
                "days": days,
            },
        )

    async def _owa_check_key(self, raw: object) -> KeyCheck:
        entry, edit = self._entry, self._managed_edit
        assert entry is not None and edit is not None
        snapshot = ConfigurationManagement(self.hass, entry).current()
        bound = set(bound_gateways(snapshot, edit.connection_id).values())
        return await check_key(
            self.hass,
            raw if isinstance(raw, str) else "",
            bound=tuple(sorted(bound)),
            access=(entry.entry_id, edit.connection_id),
        )

    async def _owa_checked(self) -> ConfigFlowResult:
        return await self._save(confirmed=())

    def _missing(self) -> list[str]:
        """The switched-on bound gateways the checked key does not reach."""
        entry, edit, check = self._entry, self._managed_edit, self._owa_check
        if entry is None or edit is None or check is None:
            return []
        snapshot = ConfigurationManagement(self.hass, entry).current()
        settings = section(snapshot.to_options(), "bindings")
        return sorted(
            {
                gateway
                for binding, gateway in bound_gateways(
                    snapshot, edit.connection_id
                ).items()
                if settings[binding].get("enabled")
                and check.results.get(gateway) is not ListResult.LISTED
            }
        )

    async def async_step_open_web_api_key_missing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The gateways the new key does not reach, named before it is saved
        (OA-UX-07)."""
        if self._owa_check is None:
            return await self.async_step_init()
        return self.async_show_menu(
            step_id=STEP_MISSING,
            menu_options=[STEP_SAVE_MISSING, STEP_KEY],
            description_placeholders={
                "missing": ", ".join(f"…{g[-4:]}" for g in self._missing())
            },
        )

    async def async_step_open_web_api_key_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the new key; the gateways named before rest."""
        if self._owa_check is None:
            return await self.async_step_init()
        return await self._save(confirmed=self._missing())

    async def _save(self, *, confirmed: Collection[str]) -> ConfigFlowResult:
        """Save the checked key of the access (apply_key, one save); the
        note ends, the page reminds to revoke the old key."""
        entry, edit = self._entry, self._managed_edit
        key, check = self._owa_key, self._owa_check
        if entry is None or edit is None or key is None or check is None:
            return cast(
                ConfigFlowResult, self.async_abort(reason="configuration_changed")
            )
        try:
            await apply_key(
                self.hass,
                entry,
                edit,
                key.reveal(),
                validity=self._owa_validity or "",
                check=check,
                confirmed=confirmed,
            )
        except ConfigurationError as error:
            reason = str(error)
            if reason == MISSING_NOT_CONFIRMED:
                return await self.async_step_open_web_api_key_missing()
            if reason == WRONG_ACCOUNT:
                self._owa_key = self._owa_check = None
                return self._owa_key_form({"base": GATEWAY_NOT_IN_ACCOUNT})
            return cast(
                ConfigFlowResult, self.async_abort(reason="configuration_changed")
            )
        except KeyEntryError:
            return cast(
                ConfigFlowResult, self.async_abort(reason="configuration_changed")
            )
        self._owa_key = self._owa_check = None
        # The managed entry starts the access again with the new key.
        restart = getattr(runtime_of(entry), "schedule_reauthentication", None)
        if callable(restart):
            self.hass.loop.call_soon(restart)
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        missing = not_found_bindings(self.hass, entry, edit.connection_id)
        return cast(
            ConfigFlowResult,
            self.async_abort(
                reason=KEY_REPLACED,
                description_placeholders={
                    "count": str(len(missing)),
                    "keys_url": KEYS_URL,
                },
            ),
        )


def _key_flow(point: KeyEntryPoint) -> Callable[[RepairContext], RepairsFlow]:
    def build(context: RepairContext) -> RepairsFlow:
        return OpenWebApiKeyRepairFlow(
            _entry_id(context), context.issue_id, _connection(context), point
        )

    return build


# Hook OA-RES (RESERVE.md 13): the issue data that name the access to sign in.
REAUTH_FIELD: Final = "reauth_connection_id"
REAUTH_OPEN: Final = "reauth_already_open"
REAUTH_STARTED: Final = "reauth_started"


class ReauthRedirectFlow(RepairsFlow):
    """Hook OA-RES (RESERVE.md 13): the fix of a note is the sign-in of
    another access of the same entry, named in the issue data
    (``reauth_connection_id``), for example the warning "backup active"
    that starts the sign-in of the app account. It starts the same
    reauthentication as Home Assistant's card; while a sign-in of the entry
    is open it only says so. Nothing is stored. It ends with an abort, not an
    entry: Home Assistant removes a note at every other end of a fix flow,
    and such a note names a state (the backup reads) that starting a sign-in
    does not end; the module that raised the note removes it once the state
    ends (RV-OA-UX3 KL-3)."""

    def __init__(self, entry_id: str, connection_id: str) -> None:
        self._entry_id, self._connection_id = entry_id, connection_id

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        try:
            stored = ConfigurationManagement(self.hass, entry).current()
            kind = stored.connections[self._connection_id].kind
        except ConfigurationError, KeyError:
            return self.async_abort(reason="configuration_changed")
        if not reauthenticates(kind):
            return self.async_abort(reason="configuration_changed")
        if any(entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
            return self.async_abort(reason=REAUTH_OPEN)
        if user_input is None:
            return self.async_show_form(step_id="confirm")
        entry.async_start_reauth(
            self.hass,
            context=cast(ConfigFlowContext, {"connection_id": self._connection_id}),
        )
        return self.async_abort(reason=REAUTH_STARTED)


def reauth_redirect_flow(context: RepairContext) -> RepairsFlow:
    """The flow of a note whose data name the access to sign in (hook
    OA-RES; no note uses it yet)."""
    target = context.data.get(REAUTH_FIELD)
    if not isinstance(target, str):
        return InvalidRepairFlow()
    return ReauthRedirectFlow(_entry_id(context), target)


_EVIDENCE_STEPS = {
    ModuleEvidence.MATCH: "evidence_match",
    ModuleEvidence.NO_MATCH: "evidence_no_match",
    ModuleEvidence.UNKNOWN: "evidence_unknown",
}


class GatewayExchangeRepairFlow(RepairsFlow):
    """P50, 3C: continue the same system with a new gateway, keep it separate
    or decide later. Without module evidence only after an explicit warning."""

    def __init__(
        self,
        entry_id: str,
        issue_id: str,
        connection_id: str,
        binding_id: str,
        new_gateway: str,
    ) -> None:
        self._entry_id, self._issue_id = entry_id, issue_id
        self._connection_id, self._binding_id = connection_id, binding_id
        self._new = new_gateway
        self._check: ExchangeCheck | None = None

    def _placeholders(self) -> dict[str, str]:
        check = self._check
        return {
            "old": short_id(check.old) if check is not None else "",
            "new": short_id(self._new),
        }

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        try:
            self._check = await async_check_exchange(
                self.hass, entry, self._connection_id, self._binding_id, self._new
            )
        except GatewayExchangeError as error:
            return self.async_abort(reason=error.reason)
        return self.async_show_menu(
            step_id=_EVIDENCE_STEPS[self._check.evidence],
            menu_options=["continue", "separate", "later"],
            description_placeholders=self._placeholders(),
        )

    async def async_step_continue(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self._check is None:
            return self.async_abort(reason="configuration_changed")
        if self._check.evidence is ModuleEvidence.MATCH:
            return await self.async_step_continue_match()
        return await self.async_step_continue_unverified()

    async def async_step_continue_match(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        check = self._check
        if check is None:
            return self.async_abort(reason="configuration_changed")
        if check.evidence is not ModuleEvidence.MATCH:
            return await self.async_step_continue_unverified()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is True:
                return await self._exchange()
            errors["base"] = "confirmation_required"
        return self.async_show_form(
            step_id="continue_match",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            description_placeholders=self._placeholders(),
            errors=errors,
        )

    async def async_step_continue_unverified(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if self._check is None:
            return self.async_abort(reason="configuration_changed")
        errors: dict[str, str] = {}
        if user_input is not None:
            if (
                user_input.get("confirm") is True
                and user_input.get("confirm_unverified") is True
            ):
                return await self._exchange()
            errors["base"] = "confirmation_required"
        return self.async_show_form(
            step_id="continue_unverified",
            data_schema=vol.Schema(
                {
                    vol.Required("confirm", default=False): BooleanSelector(),
                    vol.Required("confirm_unverified", default=False): (
                        BooleanSelector()
                    ),
                }
            ),
            description_placeholders=self._placeholders(),
            errors=errors,
        )

    async def _exchange(self) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_not_found")
        assert self._check is not None
        try:
            await async_exchange_gateway(self.hass, entry, self._check)
        except GatewayExchangeError as error:
            return self.async_abort(reason=error.reason)
        except Exception as err:
            log_failure(
                _LOGGER, logging.ERROR, "The gateway exchange failed", error=err
            )
            return self.async_abort(reason="exchange_failed")
        return self.async_create_entry(data={})

    async def async_step_separate(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="separate", description_placeholders=self._placeholders()
            )
        await module_fingerprints(self.hass, self._entry_id).async_decline(
            self._binding_id, self._new
        )
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        return self.async_create_entry(data={})

    async def async_step_later(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return self.async_abort(reason="later")


# ------------------------------------------------------------- the notes


def _recordings_flow(context: RepairContext) -> RepairsFlow:
    from .recordings.manager import statistics_issue_id

    digest = context.data.get("digest")
    if not isinstance(digest, str) or context.issue_id != statistics_issue_id(digest):
        return InvalidRepairFlow()
    return RecordingsStatisticsRepairFlow(context.issue_id, digest)


def _entry_id(context: RepairContext) -> str:
    return cast(str, context.entry_id)


def _connection(context: RepairContext) -> str:
    return cast(str, context.connection)


def _binding(context: RepairContext) -> str | None:
    binding = context.binding
    return binding if isinstance(binding, str) else None


def _managed_flow(context: RepairContext) -> RepairsFlow:
    return ManagedRepairFlow(
        _entry_id(context), context.issue_id, _connection(context), _binding(context)
    )


def _spec(prefix: str, scope: RepairScope, *keys: str, **fields: Any) -> RepairSpec:
    """A spec whose causes are its translation keys."""
    return RepairSpec(prefix, scope, {key: key for key in keys}, **fields)


# Every repair note of the integration (AR-06): its prefix, scope, causes with
# their translation keys and, for a fixable one, its flow. No prefix starts
# another. Issue IDs and translation keys are stored in Home Assistant and in
# all languages: they never change.
REPAIR_SPECS: Final[Mapping[str, RepairSpec]] = MappingProxyType(
    {
        spec.prefix: spec
        for spec in (
            _spec(
                "recordings_statistics_",
                "statistics",
                "recordings_statistics_left",
                extra_fields=("digest",),
                flow=_recordings_flow,
                needs_entry=False,
            ),
            _spec(
                GATEWAY_EXCHANGE_ISSUE_PREFIX,
                "binding",
                "gateway_exchange",
                extra_fields=("new_gateway",),
                binding="required",
                flow=lambda context: GatewayExchangeRepairFlow(
                    _entry_id(context),
                    context.issue_id,
                    _connection(context),
                    cast(str, context.binding),
                    cast(str, context.data["new_gateway"]),
                ),
            ),
            RepairSpec(
                LOCAL_START_ISSUE_PREFIX,
                "binding",
                {
                    "certificate": "local_start_certificate",
                    "incomplete": "local_start_incomplete",
                    "unrecognized": "local_start_unrecognized",
                    "response": "local_start_response",
                },
                extra_fields=("problem",),
                binding="required",
                flow=lambda context: LocalStartRepairFlow(
                    _entry_id(context),
                    cast(str, context.binding),
                    cast(str, context.data["problem"]),
                ),
            ),
            _spec(
                ICOM_PASSWORD_PREFIX,
                "access",
                ICOM_PASSWORD_TRANSLATION_KEY,
                issue_id=lambda context: icom_password_issue_id(
                    _entry_id(context), _connection(context)
                ),
                flow=lambda context: IcomPrivatePasswordRepairFlow(
                    _entry_id(context), context.issue_id, _connection(context)
                ),
            ),
            _spec(
                ICOM_ADDRESS_PREFIX,
                "access",
                "p16_icom_address_moved",
                binding="any",
                issue_id=lambda context: icom_issue_id(
                    _entry_id(context), _connection(context)
                ),
                flow=lambda context: IcomAddressRepairFlow(context.issue_id),
            ),
            _spec(
                LOCAL_ADDRESS_ISSUE_PREFIX,
                "access",
                "local_address_moved",
                flow=lambda context: LocalAddressRepairFlow(context.issue_id),
            ),
            RepairSpec(
                FIRMWARE_ISSUE_PREFIX,
                "binding",
                {"managed": "managed_firmware", "legacy": "incompatible_firmware"},
                binding="required",
                flow=_managed_flow,
                legacy_flow=lambda context: FirmwareCompatibilityRepairFlow(
                    _entry_id(context), context.issue_id
                ),
            ),
            RepairSpec(
                RATE_LIMIT_ISSUE_PREFIX,
                "access",
                {"managed": "managed_rate_limit", "legacy": "repeated_rate_limit"},
                flow=_managed_flow,
                legacy_flow=lambda context: RateLimitRepairFlow(
                    _entry_id(context), context.issue_id
                ),
            ),
            # Notes without a flow: the cause ends them, or a dialog does.
            _spec(
                TARGETS_NOT_FOUND_PREFIX,
                "access",
                "cloud_targets_not_found",
                persistent=True,
            ),
            _spec(SIGN_IN_ANSWER_LOST_ISSUE_PREFIX, "access", "sign_in_answer_lost"),
            _spec("unknown_local_access_", "access", "unknown_local_access"),
            # Plan 6.6: a kind of access or a role of a later version; two
            # active clouds of one plant (the resting binding).
            _spec("unknown_access_", "access", "unknown_access", binding="any"),
            _spec(
                "two_cloud_accesses_",
                "binding",
                "two_cloud_accesses",
                binding="required",
            ),
            _spec("local_certificate_changed_", "binding", "local_certificate_changed"),
            # Plan 4.5 step 10: the new cloud of a plant published nothing in
            # time; not fixable (the access menu is the way back).
            _spec(
                NO_VALUES_PREFIX,
                "gateway",
                NO_VALUES,
                extra_fields=("target_id",),
                issue_id=lambda context: no_values_issue_id(
                    _entry_id(context), cast(str, context.data["target_id"])
                ),
            ),
            _spec("icom_address_refused_", "access", "icom_address_refused"),
            RepairSpec(
                PRECONDITION_ISSUE_PREFIX,
                "gateway",
                {
                    "precondition": "gateway_precondition",
                    "personal_password": "gateway_precondition_personal_password",
                    "password_changed": "gateway_password_changed",
                },
            ),
            _spec(
                SYSTEM_NOTICE_ISSUE_PREFIX,
                "gateway",
                "system_loading",
                "system_not_detected",
            ),
            _spec(
                "room_controller_not_supported_",
                "gateway",
                "room_controller_not_supported",
            ),
            _spec(
                "hybrid_gateway_update_required_",
                "gateway",
                "hybrid_gateway_update_required",
            ),
            _spec(
                "cooling_gateway_update_required_",
                "gateway",
                "cooling_gateway_update_required",
            ),
            _spec(
                MISSING_CONTROLS_ISSUE_PREFIX,
                "gateway",
                "missing_controls",
                "missing_controls_pages",
            ),
            _spec("fault_source_removed_", "gateway", "fault_source_removed"),
            _spec("setup_unfinished_", "entry", "setup_unfinished"),
            _spec(
                "entity_ids_renamed_",
                "entry",
                "entity_ids_renamed",
                "entity_ids_renamed_pages",
            ),
            _spec(
                "entity_ids_kept_", "entry", "entity_ids_kept", "entity_ids_kept_pages"
            ),
            _spec(
                "local_only_entities_continued_",
                "gateway",
                "local_only_entities_continued",
            ),
            _spec("local_only_entities_kept_", "gateway", "local_only_entities_kept"),
            # E16 (plan 3.16 rule 6): one note per plant, removal by button.
            _spec(
                WITHOUT_SOURCE_PREFIX,
                "gateway",
                WITHOUT_SOURCE_KEY,
                extra_fields=("target_id",),
                issue_id=lambda context: without_source_issue_id(
                    _entry_id(context), cast(str, context.data["target_id"])
                ),
                flow=_without_source_flow,
            ),
            # OA-UX3 (Plan 6.6): the notes of an access with a key; both
            # fixable ones open "Replace key" (open_web_api_repairs.py).
            _spec(
                EXPIRES_SOON_PREFIX,
                "access",
                TRANSLATION_KEYS[EXPIRES_SOON_PREFIX],
                kinds=frozenset({OPEN_WEB_API_KIND}),
                flow=_key_flow(KeyEntryPoint.REPAIR_EXPIRES),
            ),
            _spec(
                READ_ONLY_PREFIX,
                "access",
                TRANSLATION_KEYS[READ_ONLY_PREFIX],
                kinds=frozenset({OPEN_WEB_API_KIND}),
                flow=_key_flow(KeyEntryPoint.REPAIR_READ_ONLY),
            ),
            _spec(
                NOT_SUPPORTED_PREFIX,
                "binding",
                TRANSLATION_KEYS[NOT_SUPPORTED_PREFIX],
                binding="required",
            ),
            _spec(ACCESS_ENDED_PREFIX, "access", TRANSLATION_KEYS[ACCESS_ENDED_PREFIX]),
            _spec(
                REAUTH_WAITING_PREFIX,
                "access",
                REAUTH_WAITING_KEY,
                flow=lambda context: WaitingReauthRepairFlow(
                    _entry_id(context), _connection(context)
                ),
            ),
        )
    }
)
