"""Back navigation and result pages in the options dialog.

Every menu below the main menu (``init``) ends with a "Back" entry
(``back``) that leads to its parent menu. A settings form opened from a
menu ends with the switch "Back without saving" (field ``back``): switched
on, the button of the form leads back to that menu and nothing is saved. A
form opened from a list (a holiday, a schedule, a room controller program,
the controls of a system) leads back to that list the same way; a list that
opens its single entry at once is skipped, so the way back leads to the menu
the list was opened from. A form with a required field that starts empty
gets no switch: it could not be sent with the field left empty. A page that
shows a change before it is sent has the switch as well: it leads back to
the form the change was entered in, filled in with that change, and sends
nothing.
Home Assistant's dialog has no back button of its own, and what Esc does is
up to its frontend (it sends nothing to the integration), so the way back
has to be part of the form.

A finished action (a saved setting, a written holiday or program, a planned
search) shows its outcome on a short page of its own and then returns to its
menu with **OK**, so several things can be done in one session.

The outcome is a fixed translation (``options.step.result_<reason>``), so
Home Assistant shows it in the language of the user's profile; only values
such as times or names are filled in. The same holds for the result of a
connection test.

Settings that were saved through ``async_create_entry`` are written to the
entry directly before the page is shown; the effect is the same, the dialog
just stays open.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any, Final

from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    Selector,
)

from .ha_schema import validation as vol

BACK: Final = "back"
# The translation of the "Back" choice of a selection form (also in
# ``holiday_period``): a selection form has no menu entry, so its first
# choice leads back instead of closing the whole dialog with X.
NAVIGATION: Final = "navigation"
BACK_CHOICE: Final = SelectOptionDict(value=BACK, label=BACK)
# The step of the outcome of a finished action.
RESULT_PREFIX: Final = "result_"
# Every outcome a finished action can report, each with its own page text.
RESULT_REASONS: Final = frozenset(
    {
        "cloud_changed",
        "cloud_changed_key_removed",
        "component_devices_off",
        "component_devices_on",
        "connection_removed",
        "connection_removed_key",
        "connection_saved",
        "holiday_created",
        "holiday_deleted",
        "holiday_unchanged",
        "holiday_updated",
        "icom_connected",
        "icom_local_only_connected",
        "key_replaced",
        "key_validity_saved",
        "local_token_access_end_failed",
        "local_token_access_ended",
        "local_token_not_removed",
        "local_token_old_revoked_removed",
        "local_token_revoke_rejected",
        "local_token_revoke_unclear",
        "local_token_revoked",
        "local_token_revoked_removed",
        "local_tokens_changed",
        "notifications_saved",
        "open_web_api_added",
        "open_web_api_rescan_added",
        "open_web_api_rescan_failed",
        "open_web_api_rescan_held",
        "open_web_api_rescan_none",
        "reauth_successful",
        "reauth_successful_targets_missing",
        "recordings_delete_kept",
        "recordings_deleted",
        "recordings_import_off",
        "recordings_import_on",
        "rescan_partial",
        "rescan_paused",
        "rescan_planned",
        "rescan_running",
        "rescan_unavailable",
        "rrc_dhw_program_reset",
        "rrc_dhw_program_unchanged",
        "rrc_installer_ems_interface_changed",
        "rrc_installer_heating_type_changed",
        "rrc_program_copy_partial",
        "rrc_program_created",
        "rrc_program_deleted",
        "rrc_program_renamed",
        "rrc_program_saved",
        "rrc_schedule_saved",
        "rrc_special_day_saved",
        "switch_program_saved",
        "wallbox_saved",
    }
)

# The settings forms opened from a menu, and the forms opened from a list
# or from the choice of what to do, with the step "Back without saving"
# leads to. A form whose way back depends on the dialog (a wallbox chosen
# from a list) names it with ``back_to`` when it is shown.
FORM_PARENTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "components": "init",
        "connection_discover": "connection",
        "connection_enabled": "connection",
        "connection_forget": "connection",
        "connection_polling": "connection",
        "connection_targets": "connection",
        "local_fast": "connection",
        "local_polling": "connection",
        "local_values": "connection",
        "notifications": "init",
        "recordings": "init",
        "rescan": "init",
        "wallbox": "init",
        # Operating the system, chosen from the list of systems.
        "operate": "controls",
        # A holiday, or the holiday mode of a system, from the holiday list.
        "holiday": "holidays",
        "holiday_mode": "holidays",
        "legacy_holiday": "holidays",
        # A schedule from the list of schedules; a room controller's hot
        # water week is chosen from the room controller schedules.
        "switch_program_mode": "switch_programs",
        "switch_program_week": "switch_programs",
        "switch_program_week_aircon": "switch_programs",
        "switch_program_week_aircon_inactive": "switch_programs",
        "switch_program_week_dhw": "switch_programs",
        "switch_program_week_dhw_inactive": "switch_programs",
        "switch_program_week_inactive": "switch_programs",
        "switch_program_week_rrc_dhw": "rrc_programs",
        # What is done with a week, and a point chosen from its day.
        "switch_program_copy": "switch_program_week",
        "switch_program_reset_rrc_dhw": "switch_program_week",
        "switch_program_point": "switch_program_day",
        "switch_program_point_aircon": "switch_program_day",
        "switch_program_point_value": "switch_program_day",
        # A room controller program, a new one and its special days.
        "rrc_program_new": "rrc_programs",
        "rrc_schedule": "rrc_programs",
        "rrc_special_day": "rrc_special_days",
        # What is done with a room controller program, and a point of a day.
        "rrc_copy": "rrc_schedule",
        "rrc_program_copy": "rrc_schedule",
        "rrc_program_delete": "rrc_schedule",
        "rrc_program_delete_last": "rrc_schedule",
        "rrc_program_rename": "rrc_schedule",
        "rrc_add": "rrc_day",
        "rrc_delete": "rrc_day",
        "rrc_point": "rrc_day",
        # R-11, L-18: the new value of an installer setting from its list.
        "rrc_installer_value": "rrc_installer",
    }
)
# The pages that show a change before it is sent, and the form the change
# was entered in: "Back without saving" leads back to that form, filled in
# with the change (the draft). A page whose form depends on the change (a
# room controller point changed, added or deleted) names it with
# ``back_to`` when it is shown.
CONFIRM_FORMS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "recordings_delete": "recordings",
        "rrc_copy_confirm": "rrc_copy",
        "rrc_installer_confirm_ems_interface": "rrc_installer_value",
        "rrc_installer_confirm_heating_type": "rrc_installer_value",
        "rrc_special_day_confirm": "rrc_special_day",
        "switch_program_confirm": "switch_program_week",
        "switch_program_confirm_notes": "switch_program_week",
        "switch_program_mode_confirm": "switch_program_mode",
    }
)
CONFIRM_PAGES: Final = frozenset({*CONFIRM_FORMS, "rrc_confirm"})
# The lists that open their single entry at once, and the menu they were
# opened from: leaving that entry leads to the menu instead (the list would
# only open the same form again).
LIST_PARENTS: Final[Mapping[str, str]] = MappingProxyType(
    {"controls": "init", "holidays": "init"}
)
# Selectors for which Home Assistant fills in a required field without a
# value itself (the first choice, off, the lowest number). A date is not
# among them: the frontend of Home Assistant 2026.5 fills it in with a time
# (``YYYY-MM-DDT00:00:00``) that the date selector refuses, so a required
# date without a value counts as empty, like a time.
_FILLED_SELECTORS: Final = frozenset({"boolean", "number", "select"})

StepHandler = Callable[..., Awaitable[ConfigFlowResult]]
# Forms that always lead to another form: Home Assistant shows "Next"
# instead of the button that ends a dialog.
NEXT_STEPS: Final = frozenset(
    {
        "cloud_change",
        "cloud_retry",
        "connection_add_cloud",
        "connection_discover_retry",
        "controls",
        "holiday_gateway",
        "holidays",
        "icom_setup",
        "local_tokens",
        "open_web_api_add_switch",
        "rrc_add",
        "rrc_copy",
        "rrc_day",
        "rrc_delete",
        "rrc_installer",
        "rrc_installer_value",
        "rrc_programs",
        "rrc_schedule",
        "rrc_special_day",
        "rrc_special_days",
        "switch_program_copy",
        "switch_program_day",
        "switch_program_point",
        "switch_program_point_aircon",
        "switch_program_point_value",
        "switch_program_week",
        "switch_program_week_aircon",
        "switch_program_week_aircon_inactive",
        "switch_program_week_dhw",
        "switch_program_week_dhw_inactive",
        "switch_program_week_inactive",
        "switch_program_week_read_only",
        "switch_program_week_rrc_dhw",
        "switch_programs",
        "wallbox_choice",
    }
)


class NavigatingOptionsFlow(OptionsFlow):
    """The menu a ``back`` entry leads to and the page of a finished action."""

    _back_target: str = "init"
    # True while a form is shown again from the page of its change: it shows
    # that change (the draft) instead of the values read or saved.
    _with_draft: bool = False
    # Steps that exist only while their form or menu is shown: an entry of
    # the connections menu, the page of an outcome.
    _page_steps: dict[str, StepHandler] | None = None

    def async_show_form(self, **kwargs: Any) -> ConfigFlowResult:
        """An intermediate form says "Next" (its own choice stays); a
        settings form gets its way back to the menu or list it was opened
        from."""
        step_id = kwargs.get("step_id")
        back_to = kwargs.pop("back_to", None)
        if back_to is None and isinstance(step_id, str):
            back_to = FORM_PARENTS.get(step_id) or CONFIRM_FORMS.get(step_id)
        if (
            back_to is not None
            and isinstance(step_id, str)
            and not _needs_entry(kwargs.get("data_schema"))
            and self._offer_back(step_id, back_to)
        ):
            kwargs["data_schema"] = _with_back(kwargs.get("data_schema"))
        if step_id in NEXT_STEPS:
            kwargs.setdefault("last_step", False)
        return super().async_show_form(**kwargs)

    def _offer_back(self, step_id: str, target: str) -> bool:
        """The answer of ``step_id`` leads to ``target`` when the switch is on.

        Otherwise the step gets the answer without the switch, so no step
        has to know about it and nothing of it is ever saved. False for a
        flow without this step (nothing to lead back from).
        """
        name = f"async_step_{step_id}"
        handler = getattr(type(self), name, None)
        if handler is None:
            return False

        async def step(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
            if user_input is not None and BACK in user_input:
                user_input = dict(user_input)
                if user_input.pop(BACK) is True:
                    self._form_left(step_id)
                    if step_id in CONFIRM_PAGES:
                        return await self._back_to_draft(target)
                    return await self._leave_form(target)
            result: ConfigFlowResult = await handler(self, user_input)
            return result

        # Found before the class's own step (an instance attribute).
        self.__dict__[name] = step
        return True

    def _form_left(self, step_id: str) -> None:
        """Forget what a form kept for its answer; it was left unsaved."""

    async def _back_to_draft(self, form: str) -> ConfigFlowResult:
        """``form`` again, filled in with the change its page showed."""
        self._with_draft = True
        try:
            return await self._show_menu(form)
        finally:
            self._with_draft = False

    async def _leave_form(self, target: str) -> ConfigFlowResult:
        """``target`` again; a list that is not shown (it opens its single
        entry at once, or has nothing to offer any more) gives way to the
        menu it was opened from."""
        result = await self._show_menu(target)
        menu = LIST_PARENTS.get(target)
        if menu is not None and result.get("step_id") != target:
            return await self._show_menu(menu)
        return result

    def __getattr__(self, name: str) -> Any:
        """A step that exists only while its form or menu is shown."""
        steps = self.__dict__.get("_page_steps") or {}
        if name.startswith("async_step_"):
            step = steps.get(name.removeprefix("async_step_"))
            if step is not None:
                return step
        raise AttributeError(name)

    def add_page_step(self, step_id: str, handler: StepHandler) -> None:
        """Make ``async_step_<step_id>`` answer with ``handler``."""
        steps = dict(self.__dict__.get("_page_steps") or {})
        steps[step_id] = handler
        self._page_steps = steps

    async def async_step_back(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Return to the parent of the menu that offered ``back``."""
        target = self._back_target
        result: ConfigFlowResult = await getattr(self, f"async_step_{target}")()
        return result

    async def _show_menu(self, menu: str) -> ConfigFlowResult:
        result: ConfigFlowResult = await getattr(self, f"async_step_{menu}")()
        return result

    def show_page(
        self,
        step_id: str,
        menu: str,
        placeholders: Mapping[str, str] | None = None,
    ) -> ConfigFlowResult:
        """A page with a fixed text; **OK** leads to ``menu``."""

        async def leave(user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
            return await self._show_menu(menu)

        self.add_page_step(step_id, leave)
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({}),
            description_placeholders=dict(placeholders or {}),
        )

    async def async_return_to_menu(
        self,
        menu: str,
        reason: str | None = None,
        placeholders: Mapping[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Show ``menu`` again; with ``reason``, its outcome page first."""
        if reason is None:
            return await self._show_menu(menu)
        if reason not in RESULT_REASONS:
            raise ValueError(f"unknown outcome {reason}")
        return self.show_page(RESULT_PREFIX + reason, menu, placeholders)


def _needs_entry(schema: Any) -> bool:
    """Whether a required field of ``schema`` starts empty in the form.

    Home Assistant sends a form only with every required field filled, so
    such a form could not be left with the switch either.
    """
    for key, value in dict(getattr(schema, "schema", None) or {}).items():
        if isinstance(value, section):
            # Its fields count as the form's own.
            if _needs_entry(value.schema):
                return True
            continue
        if not isinstance(key, vol.Required):
            continue
        description = getattr(key, "description", None)
        suggested = (
            description.get("suggested_value")
            if isinstance(description, Mapping)
            else None
        )
        if suggested is not None:
            start = suggested
        elif key.default is not vol.UNDEFINED and callable(key.default):
            start = key.default()
        elif isinstance(value, Selector):
            kind, config = next(iter(value.serialize()["selector"].items()))
            if kind not in _FILLED_SELECTORS or (
                kind == "select" and not config.get("options")
            ):
                return True
            continue
        else:
            return True
        if start is None or start == "":
            return True
    return False


def _with_back(schema: Any) -> Any:
    """The form's fields and, last, the switch "Back without saving"."""
    fields = dict(schema.schema) if schema is not None else {}
    if any(str(key) == BACK for key in fields):
        raise ValueError("a form field is already called back")
    fields[vol.Optional(BACK, default=False)] = BooleanSelector()
    return (type(schema) if schema is not None else vol.Schema)(fields)
