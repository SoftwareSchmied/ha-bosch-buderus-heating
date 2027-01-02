"""The Open Web API in the options dialog (Plan 6.3, 6.5; package OA-UX2).

The access menu of a key access has ten entries (Plan 6.5): test, on/off,
systems, "Search gateways", polling profile, "Manage key", the cloud change
of a system, forget, remove and "Back"; they come from its registry row
(``ui.menu``, OA-RES). This mixin brings the steps behind the ones of its
own kind:

- the key pages of the options (``KEY_ENTRY_WAYS``: "Add cloud access", the
  cloud change of a system, "Manage key"), with the menu of the key
  (``open_web_api_intro``) in front;
- "Add cloud access" with a checked key: the offer to switch a system of
  the app account at once (B-037, FR-05) or to keep the access resting;
- "Manage key": a new key (checked in the scope of the access, saved with
  ``apply_key``) or only its validity;
- "Search gateways": one ``GET /gateways``; new gateways join as systems,
  gateways of systems on the app account are named with the way to the
  cloud change.

Dark until the Open Web API is switched on (Plan 7.1): every step leads to
the main menu, no menu offers one of them and nothing is sent.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    DateSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import access_matrix as matrix
from .access_commands import CloudCheck, NewAccess, plant_gateway_id
from .access_types import access_type
from .cloud_change_flow import (
    KNOWN_REFUSALS,
    CloudChangeSteps,
    active_cloud_kind,
    web_gateway_class,
)
from .cloud_http import SecretValue
from .configuration import ConfigurationError, load_configuration
from .configuration_management import (
    ConfigurationManagement,
    ConnectionEdit,
    not_found_bindings,
    section,
)
from .const import CONF_GATEWAY_IDS
from .entry_runtime import runtime_of
from .gateway_exchange import module_fingerprints
from .ha_schema import validation as vol
from .open_web_api.client import GatewayEntry
from .open_web_api_flow import (
    KEYS_URL,
    KIND,
    PORTAL_URL,
    STEP_INTRO,
    STEP_KEY,
    STEP_KEY_STEPS,
    STEP_MISSING,
    STEP_SAVE_MISSING,
    KeyEntryPoint,
    OpenWebApiKeyPages,
    add_gateway_systems,
    gateway_label,
    held_elsewhere,
    new_access_parts,
    open_web_api_offered,
    served_gateways,
)
from .open_web_api_key_entry import (
    EXPIRES_FIELD,
    GATEWAY_NOT_IN_ACCOUNT,
    MISSING_NOT_CONFIRMED,
    RATE_LIMITED,
    VALIDITY_CHOICES,
    VALIDITY_FIELD,
    WRONG_ACCOUNT,
    KeyCheck,
    KeyEntryError,
    ListResult,
    apply_key,
    bound_gateways,
    changed_expiry,
    check_key,
    check_plant,
)
from .options_navigation import BACK
from .plant_labels import plant_choices
from .save_rules import refusal_reason

STEP_MANAGE: Final = "open_web_api_key_manage"
STEP_VALIDITY: Final = "open_web_api_key_validity"
STEP_ADDED: Final = "open_web_api_added"
STEP_ADD_SWITCH: Final = "open_web_api_add_switch"
STEP_ADD_ONLY: Final = "open_web_api_add_only"
STEP_RESCAN: Final = "open_web_api_rescan"
TARGET_FIELD: Final = "target"


def _portal_date(value: object) -> date | None:
    """The date of the portal's "Expires" as the date field gives it; an
    empty or unreadable field is no date."""
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _minor_for(before: Any) -> int:
    """The minor version a new key access needs (its registry row), never
    below the stored one."""
    row = access_type(KIND)
    needed = row.min_minor if row is not None and row.min_minor is not None else 0
    return max(int(before.minor_version), int(needed))


class OpenWebApiOptionsSteps(OpenWebApiKeyPages, CloudChangeSteps):
    """The steps of the Open Web API in the options dialog."""

    _owa_dark = "init"
    # The way the menu of the key was opened for and where its "Back" leads.
    _owa_way: KeyEntryPoint = KeyEntryPoint.ADD_ACCESS
    _owa_parent: str = "connection_add_cloud"
    # "Search gateways": the new gateways of the last list.
    _owa_found: tuple[GatewayEntry, ...] = ()

    if TYPE_CHECKING:
        _entry: ConfigEntry[Any]
        _connection_edit: ConnectionEdit | None

        def _management(self) -> ConfigurationManagement: ...

    # ------------------------------------------------------ the key menu
    def open_web_api_way(self, way: KeyEntryPoint, parent: str) -> None:
        """The menu of the key is opened for ``way``; "Back" leads to
        ``parent`` (hook OA-RES: another offer opens it the same way)."""
        self._owa_way, self._owa_parent = way, parent

    def cloud_change_credentials(self, kind: str) -> None:
        self.open_web_api_way(KeyEntryPoint.CLOUD_CHANGE, "cloud_change")

    def cloud_change_key_links(self) -> dict[str, str]:
        return {"keys_url": KEYS_URL}

    async def async_step_open_web_api_intro(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The menu of a new key: enter it, or the steps that get one."""
        if not open_web_api_offered():
            return await self._show_menu("init")
        self.open_key_pages(self._owa_way, STEP_INTRO)
        self._back_target = self._owa_parent
        return self.async_show_menu(
            step_id=STEP_INTRO,
            menu_options=[STEP_KEY, STEP_KEY_STEPS, BACK],
            description_placeholders={
                "gateways": served_gateways(),
                "minutes": str(matrix.OPEN_WEB_API_POLLING_MINUTES),
                "settings": str(matrix.OPEN_WEB_API_SETTINGS),
                "portal_url": PORTAL_URL,
            },
        )

    async def _owa_check_key(self, raw: object) -> KeyCheck:
        text = raw if isinstance(raw, str) else ""
        edit = self._connection_edit
        if self._owa_point is not KeyEntryPoint.MANAGE_KEY or edit is None:
            return await check_key(self.hass, text)
        snapshot = self._management().current()
        bound = set(bound_gateways(snapshot, edit.connection_id).values())
        return await check_key(
            self.hass,
            text,
            bound=tuple(sorted(bound)),
            access=(self._entry.entry_id, edit.connection_id),
        )

    async def _owa_checked(self) -> ConfigFlowResult:
        if self._owa_point is KeyEntryPoint.MANAGE_KEY:
            return await self._owa_replace_key(confirmed=())
        if self._owa_point is KeyEntryPoint.CLOUD_CHANGE:
            return await self._owa_for_cloud_change(self._cc_target)
        return await self.async_step_open_web_api_added()

    def _owa_new_access(self) -> NewAccess:
        key = cast(SecretValue, self._owa_key)
        record, settings = new_access_parts(key.reveal(), self._owa_validity or "")
        return NewAccess("connection_" + uuid4().hex, record, settings)

    async def _owa_for_cloud_change(self, target: str | None) -> ConfigFlowResult:
        """The checked new key for the cloud change of a system: its list
        has the gateway, one module read compares the system (G2)."""
        check, key = self._owa_check, self._owa_key
        snapshot = self._management().current()
        if target is None or check is None or key is None:
            return await self.async_step_cloud_change()
        gateway = plant_gateway_id(snapshot, target)
        found = next((g for g in check.offered if g.gateway_id == gateway), None)
        if gateway is None or found is None:
            self._owa_key = self._owa_check = None
            return self._owa_key_form({"base": GATEWAY_NOT_IN_ACCOUNT})
        fingerprints = module_fingerprints(self.hass, self._entry.entry_id)
        await fingerprints.async_load()
        try:
            modules = await check_plant(
                self.hass, key.reveal(), gateway, fingerprints.get(target)
            )
        except ConfigurationError as error:
            self._owa_key = self._owa_check = None
            return self._owa_key_form({"base": str(error)})
        self._cc_target = target
        self._cc_kind = KIND
        self._cc_edit = None
        return await self.cloud_change_new_access(
            self._owa_new_access(),
            CloudCheck(monotonic(), True, web_gateway_class(found), modules),
        )

    # ---------------------------------------------------- add the access
    def _owa_switchable(self) -> dict[str, str]:
        """The systems of the entry on another cloud whose gateway the
        checked key lists (target -> gateway)."""
        check = self._owa_check
        if check is None:
            return {}
        snapshot = self._management().current()
        listed = {gateway.gateway_id for gateway in check.offered}
        return {
            target_id: gateway
            for target_id in snapshot.targets
            if (gateway := plant_gateway_id(snapshot, target_id)) in listed
            and active_cloud_kind(snapshot, target_id) not in (None, KIND)
        }

    async def async_step_open_web_api_added(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """B-037: with the checked key, switch a system of the app account at
        once or keep the access resting; "Add" never moves a system."""
        if not open_web_api_offered() or self._owa_check is None:
            return await self._show_menu("init")
        switchable = self._owa_switchable()
        options = [STEP_ADD_SWITCH] if switchable else []
        options += [STEP_ADD_ONLY, STEP_INTRO]
        return self.async_show_menu(
            step_id=STEP_ADDED,
            menu_options=options,
            description_placeholders={
                "systems": ", ".join(f"…{g[-4:]}" for g in switchable.values())
                or "\u2013"
            },
        )

    async def async_step_open_web_api_add_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The system to switch with the checked key (one: at once)."""
        switchable = self._owa_switchable()
        if not switchable:
            return await self.async_step_open_web_api_added()
        self.open_cloud_change("connections")
        if user_input is None and len(switchable) > 1:
            return self.async_show_form(
                step_id=STEP_ADD_SWITCH,
                data_schema=vol.Schema(
                    {
                        vol.Required(
                            TARGET_FIELD, default=next(iter(switchable))
                        ): SelectSelector(
                            SelectSelectorConfig(
                                options=plant_choices(
                                    self.hass, self._entry.entry_id, switchable
                                ),
                                mode=SelectSelectorMode.LIST,
                            )
                        )
                    }
                ),
                back_to=STEP_ADDED,
            )
        target = (
            next(iter(switchable))
            if user_input is None
            else str(user_input.get(TARGET_FIELD, ""))
        )
        if target not in switchable:
            return await self.async_step_open_web_api_added()
        return await self._owa_for_cloud_change(target)

    async def async_step_open_web_api_add_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the access without a system: it rests (sends nothing) until
        a system is switched to it or a gateway is added."""
        if self._owa_check is None or self._owa_key is None:
            return await self._show_menu("init")
        management = self._management()
        before = management.current()
        # OA-RES (RV-OA-UX2 KL-7): the limit of the registry row.
        row = access_type(KIND)
        limit = row.max_per_entry if row is not None else None
        if limit is not None and limit <= sum(
            item.kind == KIND for item in before.connections.values()
        ):
            return self.async_abort(reason="cloud_already_connected")
        access = self._owa_new_access()
        data, options = before.to_data(), before.to_options()
        cast(dict[str, Any], data["connections"])[access.connection_id] = access.record
        cast(dict[str, Any], options["connections"])[access.connection_id] = (
            access.settings
        )
        try:
            proposed = load_configuration(
                before.owner_id, data, options, minor_version=_minor_for(before)
            )
            management.connect_cloud(before, proposed)
        except ConfigurationError as error:
            return self.async_abort(reason=refusal_reason(error))
        self._owa_key = self._owa_check = None
        return await self.async_return_to_menu("connections", "open_web_api_added")

    # ------------------------------------------------------- manage key
    async def async_step_open_web_api_key_manage(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """ "Manage key": a new key, its validity, the steps to a key."""
        edit = self._connection_edit
        if not open_web_api_offered() or edit is None:
            return await self._show_menu("init")
        self.open_key_pages(KeyEntryPoint.MANAGE_KEY, STEP_MANAGE)
        self._back_target = "connection"
        return self.async_show_menu(
            step_id=STEP_MANAGE,
            menu_options=[STEP_KEY, STEP_VALIDITY, STEP_KEY_STEPS, BACK],
        )

    async def async_step_open_web_api_key_validity(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Only the validity of the stored key: its expiry date counts from the
        day the key was made or is the date of the portal's "Expires"
        (RV-OA-UX2 W-1), never from today."""
        edit = self._connection_edit
        if not open_web_api_offered() or edit is None:
            return await self._show_menu("init")
        management = self._management()
        settings = section(management.current().to_options(), "connections").get(
            edit.connection_id, {}
        )
        errors: dict[str, str] = {}
        current = settings.get(VALIDITY_FIELD)
        if user_input is not None:
            validity = user_input.get(VALIDITY_FIELD)
            if validity not in VALIDITY_CHOICES:
                return self.async_abort(reason="configuration_changed")
            current = validity
            try:
                expiry = changed_expiry(
                    settings, str(validity), _portal_date(user_input.get(EXPIRES_FIELD))
                )
            except KeyEntryError as error:
                errors[EXPIRES_FIELD] = error.code
            else:
                try:
                    if management.edit(edit.connection_id) != edit:
                        raise ConfigurationError("configuration_changed")
                    management.set_key_validity(
                        edit, key_expiry=expiry, key_validity=str(validity)
                    )
                    self._connection_edit = management.edit(edit.connection_id)
                except ConfigurationError:
                    return self.async_abort(reason="configuration_changed")
                return await self.async_return_to_menu(
                    "connection", "key_validity_saved"
                )
        return self.async_show_form(
            step_id=STEP_VALIDITY,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        VALIDITY_FIELD,
                        default=current if current in VALIDITY_CHOICES else "unknown",
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=list(VALIDITY_CHOICES),
                            translation_key=VALIDITY_FIELD,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional(EXPIRES_FIELD): DateSelector(),
                }
            ),
            errors=errors,
            back_to=STEP_MANAGE,
        )

    def _owa_missing_of(self) -> list[str]:
        edit, check = self._connection_edit, self._owa_check
        if edit is None or check is None:
            return []
        snapshot = self._management().current()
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
        """The gateways the new key does not reach, named before it is
        saved (tolerant like the app, Plan 6.3)."""
        if self._owa_check is None:
            return await self.async_step_open_web_api_key_manage()
        return self.async_show_menu(
            step_id=STEP_MISSING,
            menu_options=[STEP_SAVE_MISSING, STEP_KEY],
            description_placeholders={
                "missing": ", ".join(f"…{g[-4:]}" for g in self._owa_missing_of())
            },
        )

    async def async_step_open_web_api_key_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._owa_check is None:
            return await self.async_step_open_web_api_key_manage()
        return await self._owa_replace_key(confirmed=self._owa_missing_of())

    async def _owa_replace_key(self, *, confirmed: Collection[str]) -> ConfigFlowResult:
        """Save the checked key of the access (apply_key, one save)."""
        edit, key, check = self._connection_edit, self._owa_key, self._owa_check
        if edit is None or key is None or check is None:
            return self.async_abort(reason="configuration_changed")
        try:
            await apply_key(
                self.hass,
                self._entry,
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
            return self.async_abort(reason="configuration_changed")
        except KeyEntryError:
            return self.async_abort(reason="configuration_changed")
        self._owa_key = self._owa_check = None
        restart = getattr(runtime_of(self._entry), "schedule_reauthentication", None)
        if callable(restart):
            self.hass.loop.call_soon(restart)
        self._connection_edit = self._management().edit(edit.connection_id)
        missing = not_found_bindings(self.hass, self._entry, edit.connection_id)
        # B-030: the page reminds to revoke the old key in the portal.
        return await self.async_return_to_menu(
            "connection",
            "key_replaced",
            {"count": str(len(missing)), "keys_url": KEYS_URL},
        )

    # --------------------------------------------------- search gateways
    async def open_web_api_rescan(self) -> ConfigFlowResult:
        """ "Search gateways" of a key access: one list; new gateways can be
        added as systems."""
        edit = self._connection_edit
        if not open_web_api_offered() or edit is None:
            return await self._show_menu("init")
        snapshot = self._management().current()
        record = snapshot.connections[edit.connection_id].to_data()
        credentials = record.get("credentials")
        key = credentials.get("api_key") if isinstance(credentials, dict) else None
        if not isinstance(key, str):
            return self.async_abort(reason="configuration_changed")
        bound = sorted(set(bound_gateways(snapshot, edit.connection_id).values()))
        check = await check_key(
            self.hass,
            key,
            bound=bound,
            access=(self._entry.entry_id, edit.connection_id),
        )
        if check.error == RATE_LIMITED:
            return await self.async_return_to_menu(
                "connection", "open_web_api_rescan_held"
            )
        if check.error is not None and check.error not in (GATEWAY_NOT_IN_ACCOUNT,):
            return await self.async_return_to_menu(
                "connection", "open_web_api_rescan_failed"
            )
        known = {
            gateway
            for target_id in snapshot.targets
            if (gateway := plant_gateway_id(snapshot, target_id)) is not None
        }
        owned = held_elsewhere(self.hass, self._entry.entry_id)
        self._owa_found = tuple(
            g for g in check.offered if g.gateway_id not in known | owned
        )
        elsewhere = [
            f"…{gateway[-4:]}"
            for target_id in snapshot.targets
            if (gateway := plant_gateway_id(snapshot, target_id))
            in {g.gateway_id for g in check.offered}
            and active_cloud_kind(snapshot, target_id) not in (None, KIND)
        ]
        if not self._owa_found:
            return await self.async_return_to_menu(
                "connection",
                "open_web_api_rescan_none",
                {"systems": ", ".join(elsewhere) or "\u2013"},
            )
        return await self.async_step_open_web_api_rescan()

    async def async_step_open_web_api_rescan(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The new gateways of the key to add as systems."""
        edit = self._connection_edit
        found = {gateway.gateway_id: gateway for gateway in self._owa_found}
        if edit is None or not found:
            return await self._show_menu("connection")
        if user_input is not None:
            chosen = user_input.get(CONF_GATEWAY_IDS)
            if not isinstance(chosen, list) or not set(chosen) <= set(found):
                return await self._show_menu("connection")
            if not chosen:
                return await self._show_menu("connection")
            try:
                self._owa_add_gateways(edit, chosen)
            except ConfigurationError as error:
                return self.async_abort(reason=refusal_reason(error, KNOWN_REFUSALS))
            self._owa_found = ()
            return await self.async_return_to_menu(
                "connection", "open_web_api_rescan_added", {"count": str(len(chosen))}
            )
        return self.async_show_form(
            step_id=STEP_RESCAN,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_GATEWAY_IDS, default=list(found)): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=key, label=gateway_label(item))
                                for key, item in found.items()
                            ],
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            back_to="connection",
        )

    def _owa_add_gateways(self, edit: ConnectionEdit, chosen: list[str]) -> None:
        """One save: a system per chosen gateway, bound to the access (the
        same identity as a system of the app account)."""
        management = self._management()
        before = management.current()
        if management.edit(edit.connection_id) != edit:
            raise ConfigurationError("configuration_changed")
        if set(chosen) & held_elsewhere(self.hass, self._entry.entry_id):
            raise ConfigurationError("cloud_target_owned")
        data, options = before.to_data(), before.to_options()
        add_gateway_systems(
            cast(dict[str, Any], data),
            cast(dict[str, Any], options),
            edit.connection_id,
            sorted(chosen),
        )
        proposed = load_configuration(
            before.owner_id, data, options, minor_version=_minor_for(before)
        )
        management.connect_cloud(before, proposed)
        self._connection_edit = management.edit(edit.connection_id)
