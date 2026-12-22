"""R-11, L-18: the confirmed dialog steps for the installer settings of a
room controller (``rrc_installer``).

A setting is chosen from a list, its new value in a form that shows the
current one (for the heating system type also the current heating curve
values, which the change resets), and the change is sent only after a page
that names it and asks for a confirmation. No entity writes these settings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.translation import async_get_translations

from . import rrc_contracts
from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import is_rrc_plant
from .entry_sources import (
    CLOUD_ACCOUNT_ABORT,
    pointt_coordinators,
    without_cloud_account,
)
from .ha_schema import validation as vol
from .held_readings import cloud_usable
from .markdown_text import markdown_literal
from .notifications import installation_name
from .options_navigation import BACK, BACK_CHOICE, NAVIGATION, NavigatingOptionsFlow
from .pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .rrc_installer import (
    CHANGED,
    HEATING_TYPE,
    INVALID,
    InstallerSetting,
    async_write_setting,
    curve_paths,
    settings,
)
from .write_policies import ContractRejected
from .writes import WriteBusy

# The selector whose options name each setting's values.
_VALUE_SELECTORS = {
    HEATING_TYPE: "rrc_heating_type",
    "ems_interface": "rrc_ems_interface",
}


@dataclass(frozen=True, slots=True)
class InstallerChoice:
    """A setting of one room controller, as the dialog showed it."""

    coordinator: BoschBuderusDataUpdateCoordinator
    setting: InstallerSetting
    # The name of its system where there are several, else "".
    system: str


def fresh_readings(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, Resource]:
    """The current readings of a coordinator (available and fresh)."""
    return {
        path: snapshot.resource
        for path, snapshot in (coordinator.data or {}).items()
        if snapshot.available and snapshot.freshness is Freshness.FRESH
    }


class RrcInstallerOptionsFlow(NavigatingOptionsFlow):
    """The installer settings of the room controllers, each confirmed."""

    _entry: ConfigEntry
    _installer_choice: InstallerChoice | None = None
    _installer_value: str | None = None

    def _rrc_installer_choices(self) -> dict[str, InstallerChoice]:
        coordinators = pointt_coordinators(self._entry) or ()
        result: dict[str, InstallerChoice] = {}
        for number, coordinator in enumerate(coordinators, 1):
            # The readings first: without an installer setting among them the
            # gateway is never asked whether it is a room controller.
            found = settings(fresh_readings(coordinator))
            # Not while the cloud cannot be used (after its short hold): the
            # last readings are no longer current then.
            if (
                not found
                or not cloud_usable(coordinator)
                or not is_rrc_plant(coordinator)
            ):
                continue
            system = (
                installation_name(
                    self.hass,
                    self._entry.entry_id,
                    coordinator.gateway.gateway_id,
                    number,
                )
                if len(coordinators) > 1
                else ""
            )
            for setting in found:
                result[f"{number}:{setting.key}"] = InstallerChoice(
                    coordinator, setting, system
                )
        return result

    async def _installer_texts(self) -> dict[str, str]:
        """The names of the settings in the user's language."""
        texts = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector.rrc_installer_setting.options."
        return {
            key.removeprefix(prefix): text
            for key, text in texts.items()
            if key.startswith(prefix)
        }

    async def async_step_rrc_installer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The installer settings that can be changed now."""
        choices = self._rrc_installer_choices()
        if not choices:
            return self.async_abort(
                reason=CLOUD_ACCOUNT_ABORT
                if without_cloud_account(self._entry)
                else "no_rrc_installer_settings"
            )
        if user_input is not None:
            selected = str(user_input.get("setting", ""))
            if selected == BACK:
                return await self._show_menu("init")
            choice = choices.get(selected)
            if choice is None:
                return self.async_abort(reason="no_rrc_installer_settings")
            self._installer_choice = choice
            self._installer_value = None
            return await self.async_step_rrc_installer_value()
        texts = await self._installer_texts()
        return self.async_show_form(
            step_id="rrc_installer",
            data_schema=vol.Schema(
                {
                    vol.Required("setting"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                BACK_CHOICE,
                                *(
                                    SelectOptionDict(
                                        value=key, label=_label(choice, texts)
                                    )
                                    for key, choice in choices.items()
                                ),
                            ],
                            mode=SelectSelectorMode.LIST,
                            translation_key=NAVIGATION,
                        )
                    )
                }
            ),
        )

    def _installer_current(self) -> InstallerChoice | None:
        """The chosen setting while its controller is still set up."""
        choice = self._installer_choice
        if choice is None or choice.coordinator not in (
            pointt_coordinators(self._entry) or ()
        ):
            return None
        return choice

    async def _value_labels(self, choice: InstallerChoice) -> dict[str, str]:
        """The names of a setting's values in the user's language, as its
        selection shows them ("Radiators", "On")."""
        texts = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = (
            f"component.{DOMAIN}.selector."
            f"{_VALUE_SELECTORS[choice.setting.key]}.options."
        )
        return {
            key.removeprefix(prefix): text
            for key, text in texts.items()
            if key.startswith(prefix)
        }

    async def _installer_placeholders(
        self, choice: InstallerChoice, value: str | None = None
    ) -> dict[str, str]:
        """The current value (and a chosen new one) by their names and, for
        the heating type, the curve values. A value without a name shows as
        the controller reports it."""
        language = self.hass.config.language
        labels = await self._value_labels(choice)
        readings = fresh_readings(choice.coordinator)
        lines = []
        for path in curve_paths(readings) if choice.setting.key == HEATING_TYPE else ():
            resource = readings[path]
            name = rrc_contracts.name(path, language) or path
            unit = resource.metadata.unit or ""
            reading = resource.value if resource.has_value else "-"
            lines.append(f"- {markdown_literal(name)}: {reading} {unit}".rstrip())
        current = choice.setting.current
        placeholders = {
            "current": markdown_literal(labels.get(current, current)),
            "curve": "\n".join(lines) or "-",
        }
        if value is not None:
            placeholders["value"] = markdown_literal(labels.get(value, value))
        return placeholders

    async def async_step_rrc_installer_value(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The new value, with the current one (and the curve) shown."""
        choice = self._installer_current()
        if choice is None:
            return await self.async_step_rrc_installer()
        options = [
            value for value in choice.setting.options if value != choice.setting.current
        ]
        errors: dict[str, str] = {}
        if user_input is not None:
            value = user_input.get("value")
            if value in options:
                self._installer_value = str(value)
                return await self.async_step_rrc_installer_confirm()
            errors["value"] = INVALID
        default = self._installer_value if self._with_draft else None
        return self.async_show_form(
            step_id="rrc_installer_value",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "value", default=default if default in options else options[0]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.LIST,
                            translation_key=_VALUE_SELECTORS[choice.setting.key],
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders=await self._installer_placeholders(choice),
            last_step=False,
        )

    async def async_step_rrc_installer_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The confirmation; only then is the change sent, once."""
        choice = self._installer_current()
        value = self._installer_value
        if choice is None or value is None:
            return await self.async_step_rrc_installer()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "rrc_installer_confirm_required"
            else:
                try:
                    await async_write_setting(choice.coordinator, choice.setting, value)
                except Exception as err:
                    errors["base"] = _installer_error(err)
                else:
                    self._installer_choice = None
                    self._installer_value = None
                    return await self.async_return_to_menu(
                        "init", f"rrc_installer_{choice.setting.key}_changed"
                    )
        return self.async_show_form(
            step_id=f"rrc_installer_confirm_{choice.setting.key}",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            errors=errors,
            # The current and the new value by the names of the selection,
            # not as raw values ("true", "floor").
            description_placeholders=await self._installer_placeholders(choice, value),
            last_step=True,
        )

    async def async_step_rrc_installer_confirm_heating_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The confirmation page of the heating system type (its own text)."""
        return await self.async_step_rrc_installer_confirm(user_input)

    async def async_step_rrc_installer_confirm_ems_interface(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The confirmation page of the EMS interface (its own text)."""
        return await self.async_step_rrc_installer_confirm(user_input)


def _label(choice: InstallerChoice, texts: dict[str, str]) -> str:
    """A setting's name, with several systems prefixed by the system."""
    name = texts.get(choice.setting.key, choice.setting.key)
    return f"{choice.system} / {name}" if choice.system else name


def _installer_error(err: Exception) -> str:
    """The dialog error of a change that was not made or not confirmed."""
    if isinstance(err, ContractRejected) and err.reason in (CHANGED, INVALID):
        return err.reason
    if isinstance(err, RateLimited):
        return "write_rate_limited"
    if isinstance(err, AuthenticationError):
        return "write_authentication_failed"
    if isinstance(err, WriteNotConfirmed):
        return "rrc_not_confirmed"
    if isinstance(err, WriteBusy):
        return "write_busy"
    if isinstance(err, WriteRefused):
        return "write_refused"
    if isinstance(err, WriteValidationError):
        return CHANGED
    if isinstance(err, PointTError):
        return "rrc_failed"
    raise err
