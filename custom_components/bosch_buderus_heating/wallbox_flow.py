"""The options step of wallboxes: authentication before a start.

A wallbox that requires authentication starts charging only after an
``authenticate`` command. The integration sends it only when the user
allows it here (off by default), with the optional authentication name the
vendor app keeps on the phone. The name is stored in the entry options and
never shown in diagnostics or logs.

The same step holds the opt-in history (off by default): the last charging
session and the monthly energy, see ``wallbox_history``.

X118: with more than one wallbox the step first asks which wallbox; its
settings are stored in its own block (``wallbox_options``), and a setting
missing there falls back to the setting of the entry. With a single wallbox
the form edits the setting of the entry, as before.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .ha_schema import validation as vol
from .notifications import installation_device
from .options_navigation import BACK, BACK_CHOICE, NAVIGATION, NavigatingOptionsFlow
from .wallbox import WallboxCoordinator
from .wallbox_control import label_valid
from .wallbox_options import (
    OPTION_AUTHENTICATE,
    OPTION_AUTHENTICATION_NAME,
    OPTION_WALLBOX_HISTORY,
    OPTION_WALLBOXES,
    settings_for_key,
    wallbox_key,
)

CHOICE_FIELD = "wallbox"


def wallboxes_of(entry: ConfigEntry[Any]) -> tuple[WallboxCoordinator, ...]:
    """The wallboxes the entry currently runs, for the options menu."""
    runtime = getattr(entry, "runtime_data", None)
    legacy = getattr(runtime, "wallboxes", None)
    if isinstance(legacy, tuple):
        return legacy
    connections = getattr(runtime, "connections", None)
    snapshot = getattr(connections, "snapshot", None)
    if connections is None or snapshot is None:
        return ()
    found = []
    for key in tuple(snapshot.bindings):
        value = connections.display_data(key)
        if isinstance(value, WallboxCoordinator):
            found.append(value)
    return tuple(found)


class WallboxOptionsFlow(NavigatingOptionsFlow):
    _entry: ConfigEntry[Any]
    # X118: the key of the wallbox the form edits; None: the entry setting.
    _wallbox_choice: str | None = None

    def _wallbox_choices(self) -> dict[str, WallboxCoordinator]:
        return {
            wallbox_key(coordinator.gateway.gateway_id): coordinator
            for coordinator in wallboxes_of(self._entry)
        }

    def _wallbox_label(self, coordinator: WallboxCoordinator, number: int) -> str:
        """The device name the user knows, never the cloud identifier."""
        device = installation_device(
            self.hass, self._entry.entry_id, coordinator.gateway.gateway_id
        )
        if device is not None and (name := device.name_by_user or device.name):
            return name
        return f"Wallbox {number}"

    async def async_step_wallbox(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            # Opened from the menu: with several wallboxes, choose one first.
            choices = self._wallbox_choices()
            if len(choices) > 1:
                return await self.async_step_wallbox_choice()
            # A single wallbox follows the setting of the entry.
            self._wallbox_choice = None
            return self._wallbox_form({})
        errors: dict[str, str] = {}
        allowed = user_input.get(OPTION_AUTHENTICATE) is True
        name = user_input.get(OPTION_AUTHENTICATION_NAME, "")
        name = name.strip() if isinstance(name, str) else ""
        if name and not label_valid(name, 64):
            errors[OPTION_AUTHENTICATION_NAME] = "wallbox_name_invalid"
            return self._wallbox_form(errors)
        self._save_wallbox_settings(
            {
                OPTION_AUTHENTICATE: allowed,
                OPTION_AUTHENTICATION_NAME: name,
                OPTION_WALLBOX_HISTORY: user_input.get(OPTION_WALLBOX_HISTORY) is True,
            }
        )
        return await self.async_return_to_menu("init", "wallbox_saved")

    async def async_step_wallbox_choice(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the wallbox whose settings the next form shows."""
        choices = self._wallbox_choices()
        selected = (user_input or {}).get(CHOICE_FIELD)
        if selected == BACK:
            return await self._show_menu("init")
        if isinstance(selected, str) and selected in choices:
            self._wallbox_choice = selected
            return self._wallbox_form({})
        if user_input is not None or len(choices) < 2:
            # The wallboxes changed while the dialog was open: start again.
            return await self.async_step_wallbox()
        labels = [
            self._wallbox_label(coordinator, number)
            for number, coordinator in enumerate(choices.values(), 1)
        ]
        # The number only where two wallboxes have the same name.
        options = [
            BACK_CHOICE,
            *(
                SelectOptionDict(
                    value=key,
                    label=f"{label} ({number})" if labels.count(label) > 1 else label,
                )
                for number, (key, label) in enumerate(
                    zip(choices, labels, strict=True), 1
                )
            ),
        ]
        return self.async_show_form(
            step_id="wallbox_choice",
            data_schema=vol.Schema(
                {
                    vol.Required(CHOICE_FIELD): SelectSelector(
                        SelectSelectorConfig(
                            options=options, translation_key=NAVIGATION
                        )
                    )
                }
            ),
        )

    def _wallbox_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        key = self._wallbox_choice
        if key is None:
            # The single wallbox: what applies to it, its own block included.
            key = next(iter(self._wallbox_choices()), None)
        options = settings_for_key(self._entry.options, key)
        stored_name = options.get(OPTION_AUTHENTICATION_NAME)
        return self.async_show_form(
            step_id="wallbox",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        OPTION_AUTHENTICATE,
                        default=options.get(OPTION_AUTHENTICATE) is True,
                    ): bool,
                    vol.Optional(
                        OPTION_AUTHENTICATION_NAME,
                        default=stored_name if isinstance(stored_name, str) else "",
                    ): str,
                    vol.Required(
                        OPTION_WALLBOX_HISTORY,
                        default=options.get(OPTION_WALLBOX_HISTORY) is True,
                    ): bool,
                }
            ),
            errors=errors,
        )

    def _save_wallbox_settings(self, settings: dict[str, object]) -> None:
        options = dict(self._entry.options)
        stored = options.get(OPTION_WALLBOXES)
        blocks: dict[str, Any] = (
            {key: value for key, value in stored.items() if isinstance(key, str)}
            if isinstance(stored, Mapping)
            else {}
        )
        if self._wallbox_choice is None:
            # The entry setting; the wallboxes running now follow it again.
            options.update(settings)
            for key in self._wallbox_choices():
                blocks.pop(key, None)
        else:
            blocks[self._wallbox_choice] = settings
        if blocks:
            options[OPTION_WALLBOXES] = blocks
        else:
            options.pop(OPTION_WALLBOXES, None)
        self.hass.config_entries.async_update_entry(self._entry, options=options)
