"""Connection settings remain reachable while any or every source is offline."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any, cast

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.data_entry_flow import section as form_section
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
)

from .access_behaviors import takes_api_key
from .access_types import access_type, forgettable_adapter, is_cloud_kind
from .cloud_change_flow import cloud_change_offered
from .configuration import (
    CLOUD_KIND,
    LOCAL_KIND,
    ConfigurationError,
    local_values_choice_applies,
    local_values_enabled,
)
from .configuration_management import ConfigurationManagement, ConnectionEdit, section
from .connection_status import other_cloud_plants
from .const import PollingProfile
from .ha_schema import validation as vol
from .icom_access import is_icom_connection
from .icom_flow import icom_gateways
from .local_auth import token_management_available
from .local_enrollment import LocalEnrollmentError, enrollment_journal
from .local_support import setup_support
from .managed_open_web_api import async_access_removed
from .open_web_api_flow import KEYS_URL
from .options_navigation import BACK, NavigatingOptionsFlow
from .plant_labels import plant_choices
from .save_rules import refusal_reason

# The menu entry of the n-th connection (the menu lists them with their
# labels; the entries name no identifier).
_OPEN_PREFIX = "connection_open_"
# Entries with a translation of their own (only the placeholder of their
# label), so the menu, its "Back" included, follows the profile language.
# A longer list is shown with built labels instead.
MAX_LISTED = 12


class ConnectionOptionsFlow(NavigatingOptionsFlow):
    """Edit the explicitly selected connection without replacing the owner."""

    _entry: ConfigEntry[Any]
    _connection_edit: ConnectionEdit | None = None
    _connection_choices: dict[str, str] | None = None
    # LAT01 C: a choice of fast reads waiting for its confirmation (switch,
    # paths, chosen entities); a declined one opens the page with it again.
    _fast_pending: tuple[bool, tuple[str, ...], tuple[str, ...]] | None = None
    _fast_declined: tuple[bool, tuple[str, ...]] | None = None

    def _management(self) -> ConfigurationManagement:
        return ConfigurationManagement(self.hass, self._entry)

    def _save_refused(
        self, error: Exception, known: Collection[str] = ()
    ) -> ConfigFlowResult:
        """A save the save rules refuse names its rule (for example two active
        cloud accesses of one system), so does a refusal of ``known``; any
        other refusal: the configuration changed."""
        return self.async_abort(reason=refusal_reason(error, known))

    async def _open_connection(self, connection_id: str) -> ConfigFlowResult:
        try:
            self._connection_edit = self._management().edit(connection_id)
        except ValueError, KeyError:
            return self.async_abort(reason="configuration_changed")
        return await self.async_step_connection()

    async def async_step_connections(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The accesses as a menu, with a way back to the main menu."""
        management = self._management()
        try:
            snapshot = management.current()
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        if not snapshot.connections:
            return self.async_abort(reason="no_connections")
        from .connection_status import connection_label

        labels: dict[str, str] = {}
        choices: dict[str, str] = {}
        for number, (key, connection) in enumerate(snapshot.connections.items(), 1):
            # Kind, number and current state from existing data; never a brand.
            step = f"{_OPEN_PREFIX}{number}"
            choices[step] = key
            labels[step] = connection_label(
                self.hass, self._entry, key, connection, number
            )
            self.add_page_step(step, self._opener(key))
        self._connection_choices = choices
        self._connection_edit = None
        self._back_target = "init"
        # Another local access is added here as well (to a plant without one or
        # as a new plant without the cloud).
        # OA-UX2: the cloud change of a system, while two clouds are offered.
        if cloud_change_offered(snapshot):
            self.open_cloud_change("connections")
        extra = [
            *(["cloud_change"] if cloud_change_offered(snapshot) else []),
            *(
                [
                    "local_setup",
                    # X77: only while a plant fits an iCom access.
                    *(
                        ["icom_setup"]
                        if icom_gateways(self.hass, self._entry.entry_id, snapshot)
                        else []
                    ),
                ]
                if setup_support(self.hass) is not None
                else []
            ),
        ]
        if len(labels) <= MAX_LISTED:
            return self.async_show_menu(
                step_id="connections",
                menu_options=[*labels, *extra, BACK],
                description_placeholders=labels,
            )
        # Beyond the translated entries: labels as built (server language).
        return self.async_show_menu(
            step_id="connections",
            menu_options={
                **labels,
                **{item: await self._menu_label(item) for item in extra},
                BACK: await self._menu_label(BACK),
            },
        )

    def _opener(self, connection_id: str) -> Any:
        async def open_connection(
            user_input: dict[str, Any] | None = None,
        ) -> ConfigFlowResult:
            return await self._open_connection(connection_id)

        return open_connection

    async def _menu_label(self, option: str) -> str:
        from homeassistant.helpers.translation import async_get_translations

        from .const import DOMAIN

        translations = await async_get_translations(
            self.hass, self.hass.config.language, "options", {DOMAIN}
        )
        return translations.get(
            f"component.{DOMAIN}.options.step.connections.menu_options.{option}",
            option,
        )

    async def _connection_saved(self) -> ConfigFlowResult:
        """Back to the connection's menu after a saved change."""
        edit = self._connection_edit
        try:
            if edit is None:
                raise ConfigurationError("configuration_changed")
            self._connection_edit = self._management().edit(edit.connection_id)
        except ConfigurationError, ValueError, KeyError:
            return await self.async_return_to_menu("connections", "connection_saved")
        return await self.async_return_to_menu("connection", "connection_saved")

    async def async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        try:
            current = self._management().edit(edit.connection_id)
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        if current != edit:
            return self.async_abort(reason="configuration_changed")
        current_snapshot = self._management().current()
        connection = current_snapshot.connections[edit.connection_id]
        linked = any(
            binding.connection_id == edit.connection_id
            for binding in current_snapshot.bindings.values()
        )
        # X119: a local access of a later version can only be switched off or
        # removed here.
        usable = connection.unknown_access is None
        local = connection.kind == LOCAL_KIND and usable
        from .connection_status import connection_description, fast_menu_entry

        self._back_target = "connections"
        fast_entry, fast_count = fast_menu_entry(self._entry, edit.connection_id)
        if fast_entry != "local_fast":
            # LAT01 C: the entry names the state in its own translation.
            self.add_page_step(fast_entry, self.async_step_local_fast)
        return self.async_show_menu(
            step_id="connection",
            description_placeholders={
                "status": connection_description(
                    self.hass, self._entry, edit.connection_id
                ),
                "fast_count": str(fast_count),
            },
            menu_options=[
                *(["connection_test"] if usable else []),
                "connection_enabled",
                *(["connection_targets"] if usable else []),
                *(["local_polling"] if local else []),
                # LAT01 C: K40/MX400 only (an iCom access reads its own way).
                *(
                    [fast_entry]
                    if local and not is_icom_connection(connection.to_data())
                    else []
                ),
                *(
                    ["local_values"]
                    if local
                    and linked
                    # A system without a cloud is always shown and changed
                    # through its local access: no choice to offer.
                    and local_values_choice_applies(
                        current_snapshot, edit.connection_id
                    )
                    else []
                ),
                *(
                    ["local_setup"]
                    if local
                    and not is_icom_connection(connection.to_data())
                    and setup_support(self.hass) is not None
                    else []
                ),
                *(
                    ["icom_setup"]
                    if local
                    and is_icom_connection(connection.to_data())
                    and setup_support(self.hass) is not None
                    else []
                ),
                *(
                    ["local_tokens"]
                    if local and token_management_available(connection.to_data())
                    else []
                ),
                *self._kind_menu(current_snapshot, edit.connection_id),
                "connection_remove",
                BACK,
            ],
        )

    async def async_step_connection_test(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Read once on explicit request; changes nothing (P21)."""
        from .connection_status import test_connection

        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        code, values = await test_connection(self.hass, self._entry, edit.connection_id)
        # The outcome as a page of its own, in the profile language.
        return self.show_page(f"connection_test_{code}", "connection", values)

    async def async_step_connection_enabled(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        try:
            if user_input is not None:
                self._management().set_enabled(edit, user_input["enabled"])
                return await self._connection_saved()
            snapshot = self._management().current()
            enabled = section(snapshot.to_options(), "connections")[edit.connection_id][
                "enabled"
            ]
        except (ValueError, KeyError) as error:
            return self._save_refused(error)
        return self.async_show_form(
            step_id="connection_enabled",
            data_schema=vol.Schema(
                {vol.Required("enabled", default=enabled): BooleanSelector()}
            ),
        )

    def open_cloud_change(self, parent: str) -> None:
        """Start the cloud change of a system (cloud_change_flow); nothing
        without that dialog."""

    def _kind_menu(self, snapshot: Any, connection_id: str) -> list[str]:
        """The entries of the kind of a cloud access, from its registry row
        (OA-RES: never from its name): forget only with deselected
        systems, the cloud change only while two clouds are offered. A kind
        the dialogs do not offer keeps only the common entries (Plan 7.1)."""
        connection = snapshot.connections[connection_id]
        row = access_type(connection.kind)
        if row is None or row.role_in_plant != "cloud" or not row.offered:
            return []
        entries: list[str] = []
        for item in row.ui.menu:
            if item == "connection_forget" and not self._forgettable(
                snapshot, connection_id
            ):
                continue
            if item == "cloud_change":
                if not cloud_change_offered(snapshot):
                    continue
                self.open_cloud_change("connection")
                self._preselect_plant(snapshot, connection_id)
            entries.append(item)
        return entries

    def _preselect_plant(self, snapshot: Any, connection_id: str) -> None:
        """The cloud change opened from an access starts with its system."""

    @staticmethod
    def _forgettable(snapshot: Any, connection_id: str) -> dict[str, str]:
        """Deselected systems and devices of a cloud access, by binding (P50, R1)."""
        options = section(snapshot.to_options(), "bindings")
        return {
            key: str(cast(dict[str, Any], binding.to_data()["locator"])["value"])
            for key, binding in snapshot.bindings.items()
            if binding.connection_id == connection_id
            and forgettable_adapter(binding.adapter)
            and not options[key]["enabled"]
        }

    async def async_step_connection_forget(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Forget deselected systems, for example an exchanged gateway."""
        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        management = self._management()
        try:
            if management.edit(edit.connection_id) != edit:
                return self.async_abort(reason="configuration_changed")
            choices = self._forgettable(management.current(), edit.connection_id)
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        if not choices:
            return self.async_abort(reason="configuration_changed")
        if user_input is not None:
            selected = user_input.get("bindings")
            if not isinstance(selected, list) or not selected:
                return await self.async_step_connection()
            try:
                management.forget_bindings(edit, set(selected))
            except ConfigurationError:
                return self.async_abort(reason="configuration_changed")
            return await self._connection_saved()
        return self.async_show_form(
            step_id="connection_forget",
            data_schema=vol.Schema(
                {
                    vol.Required("bindings", default=[]): SelectSelector(
                        SelectSelectorConfig(
                            options=plant_choices(
                                self.hass, self._entry.entry_id, choices
                            ),
                            multiple=True,
                        )
                    )
                }
            ),
        )

    async def async_step_connection_targets(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        management = self._management()
        try:
            if management.edit(edit.connection_id) != edit:
                return self.async_abort(reason="configuration_changed")
            snapshot = management.current()
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        bindings = {
            key: binding
            for key, binding in snapshot.bindings.items()
            if binding.connection_id == edit.connection_id
        }
        if user_input is not None:
            selected = user_input.get("targets")
            if not isinstance(selected, list) or any(
                key not in bindings for key in selected
            ):
                return self.async_abort(reason="configuration_changed")
            try:
                management.set_targets_enabled(edit, set(selected))
            except ConfigurationError as error:
                return self._save_refused(error)
            return await self._connection_saved()
        options = section(snapshot.to_options(), "bindings")
        # The device names the user knows instead of the identifiers.
        choices = plant_choices(
            self.hass,
            self._entry.entry_id,
            {
                key: str(cast(dict[str, Any], item.to_data()["locator"])["value"])
                for key, item in bindings.items()
            },
        )
        # OA-UX-12: the systems another kind of cloud serves, with the way to
        # the cloud change (only with a choice of clouds).
        notes = other_cloud_plants(self.hass, self._entry, snapshot, edit.connection_id)
        return self.async_show_form(
            step_id="connection_targets_mixed" if notes else "connection_targets",
            description_placeholders={"notes": notes} if notes else None,
            back_to="connection" if notes else None,
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "targets",
                        default=[key for key in bindings if options[key]["enabled"]],
                    ): SelectSelector(
                        SelectSelectorConfig(options=choices, multiple=True)
                    )
                }
            ),
        )

    async def async_step_connection_targets_mixed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """OA-UX-12: the systems page with its notes (the same form)."""
        return await self.async_step_connection_targets(user_input)

    async def async_step_connection_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        try:
            if edit is None or self._management().edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
            snapshot = self._management().current()
            if not is_cloud_kind(snapshot.connections[edit.connection_id].kind):
                raise ConfigurationError("unsupported_connection")
            if user_input is not None:
                profile = PollingProfile(user_input["polling_profile"])
                self._management().set_polling_profile(edit, profile)
                return await self._connection_saved()
            current = section(snapshot.to_options(), "connections")[edit.connection_id][
                "polling_profile"
            ]
        except ValueError, KeyError:
            return self.async_abort(reason="configuration_changed")
        return self.async_show_form(
            step_id="connection_polling",
            data_schema=vol.Schema(
                {
                    vol.Required("polling_profile", default=current): SelectSelector(
                        SelectSelectorConfig(
                            options=[item.value for item in PollingProfile],
                            translation_key="polling_profile",
                        )
                    )
                }
            ),
        )

    async def async_step_local_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        errors = {}
        try:
            if edit is None or self._management().edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
            snapshot = self._management().current()
            if snapshot.connections[edit.connection_id].kind != LOCAL_KIND:
                raise ConfigurationError("unsupported_connection")
            current = section(snapshot.to_options(), "connections")[
                edit.connection_id
            ].get("local_interval", 60)
            if user_input is not None:
                value = user_input.get("interval")
                if type(value) not in (int, float) or value not in range(60, 901, 60):
                    errors["interval"] = "local_invalid_interval"
                else:
                    self._management().set_local_interval(
                        edit, int(cast(int | float, value))
                    )
                    return await self._connection_saved()
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        from .connection_status import entry_tree_readings

        tree = entry_tree_readings(self._entry, edit.connection_id)
        if tree is not None:
            # #166: the access reads the whole system for its view, at the
            # view's intervals: the view's counts, and no interval to set (it
            # stays saved for a cloud reading the system again).
            return self.show_page(
                "local_polling_tree",
                "connection",
                {"known": str(tree.known), "available": str(tree.available)},
            )
        from .managed_entry import ManagedEntry

        owner = getattr(self._entry, "runtime_data", None)
        states = (
            [
                owner.connections.local_state(key)
                for key, binding in snapshot.bindings.items()
                if binding.connection_id == edit.connection_id
            ]
            if isinstance(owner, ManagedEntry)
            else []
        )
        known = sum(
            len(state.last_observations) for state in states if state is not None
        )
        available = sum(
            len(state.current_observations) for state in states if state is not None
        )
        return self.async_show_form(
            step_id="local_polling",
            data_schema=vol.Schema(
                {
                    vol.Required("interval", default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=60,
                            max=900,
                            step=60,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={"known": str(known), "available": str(available)},
        )

    async def async_step_local_fast(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """LAT01 C: up to 10 values of a K40/MX400 access read every 10 s."""
        from .local_fast import fast_choice
        from .local_polling.capacity import fast_verdict
        from .local_polling.policy import FAST_LIMIT

        edit = self._connection_edit
        try:
            if edit is None or self._management().edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        choice = fast_choice(self.hass, self._entry, edit.connection_id)
        if choice is None:
            return self.async_abort(reason="configuration_changed")
        errors: dict[str, str] = {}
        percent = ""
        selected = choice.selected
        enabled = choice.enabled
        declined, self._fast_declined = self._fast_declined, None
        if user_input is None and declined is not None:
            # RV095B2 F6: the confirmation declined: the page shows the
            # choice just made, not the saved one.
            enabled = declined[0]
            selected = [item for item in declined[1] if item in choice.candidates]
        if user_input is not None:
            enabled = user_input.get("enabled") is True
            raw = user_input.get("entities", selected if choice.candidates else [])
            entities = [raw] if isinstance(raw, str) else list(raw or [])
            selected = [item for item in entities if isinstance(item, str)]
            paths = (
                choice.paths_of(selected) if choice.candidates else list(choice.paths)
            )
            if len(set(selected)) > FAST_LIMIT or len(paths) > FAST_LIMIT:
                errors["entities"] = "local_fast_too_many"
            elif any(item not in choice.candidates for item in selected):
                errors["entities"] = "local_fast_unsuitable"
            else:
                estimate = choice.estimate(paths) if enabled and paths else None
                verdict = fast_verdict(estimate.percent) if estimate else "ok"
                if estimate is not None and verdict == "overload":
                    errors["base"] = "local_fast_overload"
                    percent = str(estimate.percent)
                elif estimate is not None and verdict == "warn":
                    self._fast_pending = (enabled, tuple(paths), tuple(selected))
                    return self.async_show_form(
                        step_id="local_fast_confirm",
                        data_schema=vol.Schema(
                            {vol.Required("confirm", default=False): BooleanSelector()}
                        ),
                        description_placeholders={
                            "percent": str(estimate.percent),
                            "extra": _per_minute(estimate.extra_per_minute),
                        },
                    )
                else:
                    return await self._save_local_fast(enabled, paths)
        fields: dict[Any, Any] = {
            vol.Required("enabled", default=enabled): BooleanSelector()
        }
        if choice.candidates:
            fields[vol.Optional("entities", default=selected)] = EntitySelector(
                EntitySelectorConfig(
                    include_entities=list(choice.candidates), multiple=True
                )
            )
        notes, placeholders = _fast_notes(choice, choice.paths_of(selected))
        for name in notes:
            # A note is a section without fields: its heading and text come
            # from the translation, the placeholders hold numbers and IDs.
            fields[vol.Optional(name)] = form_section(
                vol.Schema({}), {"collapsed": False}
            )
        return self.async_show_form(
            step_id="local_fast",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={**placeholders, "percent": percent},
        )

    async def async_step_local_fast_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """LAT01 C: a choice that loads the data point track to 80-100 %."""
        pending, self._fast_pending = self._fast_pending, None
        if user_input is None or pending is None:
            return await self.async_step_local_fast()
        if user_input.get("confirm") is not True:
            self._fast_declined = (pending[0], pending[2])
            return await self.async_step_local_fast()
        return await self._save_local_fast(pending[0], pending[1])

    async def _save_local_fast(
        self, enabled: bool, paths: list[str] | tuple[str, ...]
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        try:
            if edit is None:
                raise ConfigurationError("configuration_changed")
            self._management().set_local_fast(edit, enabled, paths)
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        return await self._connection_saved()

    async def async_step_local_values(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose whether paired local readings supply existing entities."""
        edit = self._connection_edit
        try:
            if edit is None or self._management().edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
            snapshot = self._management().current()
            if snapshot.connections[edit.connection_id].kind != LOCAL_KIND:
                raise ConfigurationError("unsupported_connection")
            targets = {
                binding.target_id
                for binding in snapshot.bindings.values()
                if binding.connection_id == edit.connection_id
            }
            options = snapshot.to_options()
            current = any(
                local_values_enabled(snapshot, target, options) for target in targets
            )
            if user_input is not None:
                self._management().set_local_values(
                    edit, bool(user_input.get("enabled", False))
                )
                return await self._connection_saved()
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        return self.async_show_form(
            step_id="local_values",
            data_schema=vol.Schema(
                {vol.Required("enabled", default=current): BooleanSelector()}
            ),
        )

    async def async_step_connection_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("revoke") is True and not user_input.get("confirm"):
                # A revocation only comes with the removal: say so instead of
                # going back without a word. Nothing was sent.
                errors["base"] = "connection_remove_unconfirmed"
            elif not user_input.get("confirm"):
                return await self.async_step_connection()
            else:
                removed = (
                    self._management().current().connections.get(edit.connection_id)
                )
                if removed is not None and takes_api_key(removed.kind):
                    # B-030: one sentence reminds to revoke the key in the
                    # developer portal.
                    return await self._remove_access(
                        edit, "connection_removed_key", {"keys_url": KEYS_URL}
                    )
                return await self._remove_access(edit, "connection_removed")
        stored = self._management().current().connections.get(edit.connection_id)
        fields: dict[Any, Any] = {
            vol.Required("confirm", default=False): BooleanSelector()
        }
        if (
            stored is not None
            and stored.kind == LOCAL_KIND
            and token_management_available(stored.to_data())
        ):
            # Only on this explicit choice is a token of this integration
            # revoked on the gateway first; otherwise nothing is sent.
            fields[vol.Optional("revoke", default=False)] = BooleanSelector()
        if stored is not None and takes_api_key(stored.kind):
            # B-030: an access with a key reminds to revoke it in the portal.
            return self.async_show_form(
                step_id="connection_remove_key",
                data_schema=vol.Schema(fields),
                errors=errors,
                description_placeholders={"keys_url": KEYS_URL},
            )
        return self.async_show_form(
            # A cloud access explains what stays after the removal (R1, P49b).
            # An access removed meanwhile is refused when the form is submitted.
            step_id="connection_remove_cloud"
            if stored is not None and stored.kind == CLOUD_KIND
            else "connection_remove",
            data_schema=vol.Schema(fields),
            errors=errors,
        )

    async def _remove_access(
        self,
        edit: ConnectionEdit,
        reason: str,
        placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Remove the confirmed access; its menu note names the outcome."""
        try:
            management = self._management()
            if management.edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
            kind = management.current().connections[edit.connection_id].kind
            if kind == LOCAL_KIND:
                await enrollment_journal(self.hass).remove_access(management, edit)
            else:
                management.remove(edit)
        except LocalEnrollmentError:
            # The setup record could not be read or saved; nothing was
            # removed (FLOW-3).
            return self.async_abort(reason="local_storage_failed")
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        # What the request gate kept for the access goes with it (OA-M-18).
        await async_access_removed(
            self.hass, self._entry.entry_id, edit.connection_id, kind
        )
        self._connection_edit = None
        menu = "connections" if self._management().current().connections else "init"
        if placeholders is None:
            return await self.async_return_to_menu(menu, reason)
        return await self.async_return_to_menu(menu, reason, placeholders)

    async def async_step_connection_remove_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_connection_remove(user_input)

    async def async_step_connection_remove_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_connection_remove(user_input)


def _per_minute(value: float) -> str:
    """Reads per minute as the dialog shows them: a whole number (no decimal
    separator, which differs between languages)."""
    return str(round(value))


def _fast_notes(choice: Any, paths: list[str]) -> tuple[list[str], dict[str, str]]:
    """LAT01 C: the notes of the fast-read page and their placeholders.

    Every text is a translation (a section of the page); the placeholders
    hold only numbers and entity IDs, so the page follows the language of
    the user profile, not the one of the server.
    """
    from .local_fast import REASONS

    placeholders = {
        "now": "",
        "fast": "",
        "extra": "",
        "more_local": "",
        "pending": "",
        "unread": "",
        **{f"ignored_{reason}": "" for reason in REASONS},
    }
    notes: list[str] = []
    estimate = choice.estimate(paths) if choice.running else None
    if estimate is None:
        notes.append("load_unknown")
    else:
        notes.append("load")
        placeholders["now"] = str(estimate.base_percent)
        placeholders["fast"] = str(estimate.percent)
        placeholders["extra"] = _per_minute(estimate.extra_per_minute)
    if not choice.candidates:
        notes.append("no_choice")
    for reason in REASONS:
        labels = [label for label, why in choice.ignored.values() if why == reason]
        if labels:
            notes.append(f"ignored_{reason}")
            placeholders[f"ignored_{reason}"] = ", ".join(labels)
    if choice.unread:
        # RV095B2: saved values that stay chosen although the gateway has not
        # given them since the start or does not give them now.
        notes.append("unread")
        placeholders["unread"] = ", ".join(
            entity_id
            for entity_id, path in choice.candidates.items()
            if path in choice.unread
        )
    if choice.pending:
        notes.append("pending")
        placeholders["pending"] = str(len(choice.pending))
    if choice.more_local:
        notes.append("more_local")
        placeholders["more_local"] = str(len(choice.more_local))
    return notes, placeholders
