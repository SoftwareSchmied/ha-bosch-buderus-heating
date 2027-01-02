"""Native options dialogs for viewing and editing RRC weekly programs.

A heating program: change, add (TP-17) or delete switch points of one day;
each change is shown before and after and sent once for that day. A day
holds at most six points (a fixed limit, not reported by the controller);
several points can be deleted at once, down to an empty day (P07.2, like the
app; what the controller does on such a day is not confirmed). A day can be
copied to other days (P07.3, one write of the week). Where the controller
reports the program names as writable, programs are created, renamed, copied
and deleted (P07.6); special days are created and changed (P07.5). The hot
water week of the controller (TP-19) is opened here and edited with the
steps of the weekly programs (``switch_program_flow``), with its own write.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    DateSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.translation import async_get_translations

from . import rrc, rrc_events
from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .entry_sources import (
    CLOUD_ACCOUNT_ABORT,
    pointt_coordinators,
    without_cloud_account,
)
from .ha_schema import validation as vol
from .i18n import localize
from .markdown_text import markdown_literal
from .name_translations import name_part
from .notifications import installation_name
from .options_navigation import (
    BACK,
    BACK_CHOICE,
    NAVIGATION,
    NavigatingOptionsFlow,
)
from .pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .rrc_dhw import PROGRAM_WEEK as DHW_PROGRAM_WEEK
from .rrc_dhw_program import editable as editable_dhw_program
from .rrc_event_calendar import (
    async_controller_today,
    async_write_event,
    write_state,
)
from .rrc_events import EventFields, RrcEvent
from .rrc_program_admin import (
    CHANGED,
    INVALID_NAME,
    LAST,
    LIMIT,
    MAX_PROGRAMS,
    RrcProgramCopyPartial,
    name_of,
    name_path,
    program_name,
    suggested_name,
    zones_using,
)
from .rrc_programs import (
    APP_MAX_POINTS_PER_DAY,
    DAYS,
    WEEK,
    Schedule,
    SwitchPoint,
    copy_day,
    day_body,
    day_change,
    edit_point,
    parse_schedule,
    program_names,
    setback_note,
    sorted_week,
    week_body,
)
from .rrc_write import RrcWritePending
from .schedule_week import ScheduleWeekSelector, week_days
from .switch_program_flow import ProgramChoice, schedule_refused_key
from .switch_programs import SwitchPoint as SwitchPoint_
from .switch_programs import SwitchPoint as WeekPoint
from .write_policies import ContractRejected
from .writes import WriteBusy

# The dialog error of a day change the rules refuse, by its token.
_DAY_ERRORS = {
    "rrc_point_limit": "rrc_point_limit",
    "rrc_point_duplicate": "rrc_point_duplicate",
}
# What can be done with a heating schedule that can be changed: edit a day,
# or copy a day to other days (P07.3).
_SCHEDULE_ACTIONS = ("edit", "copy")
# The default of a new point: 12:00, 15 °C.
_NEW_MINUTE = 12 * 60
_NEW_TEMPERATURE = 15.0


def _refused_error(coordinator: BoschBuderusDataUpdateCoordinator) -> str:
    """The dialog error of a change refused before anything was sent.

    During the pause after repeated failed readings nothing may be sent;
    saying so is more useful than asking to reopen a program that did not
    change.
    """
    reason, _until = coordinator.control_status()
    return "switch_program_paused" if reason == "protection_pause" else "rrc_changed"


@dataclass(frozen=True, slots=True)
class ScheduleChoice:
    coordinator: BoschBuderusDataUpdateCoordinator
    resource: Resource
    schedule: Schedule
    label: str


def _point_label(point: SwitchPoint) -> str:
    return (
        f"{point.minute // 60:02d}:{point.minute % 60:02d} ({point.temperature:g} °C)"
    )


class RrcScheduleOptionsFlow(NavigatingOptionsFlow):
    """Keep weekly schedules separate from holiday dates and time zones."""

    _entry: ConfigEntry
    _rrc_choice: ScheduleChoice | None = None
    _rrc_point: int | None = None
    _rrc_day: str | None = None
    _rrc_offered: dict[str, ScheduleChoice] | None = None
    # The checked change (minute, temperature) shown before it is sent.
    _rrc_pending: tuple[int, float] | None = None
    # TP-17: "edit" a point, "add" one (``_rrc_pending``) or "delete" the
    # points of ``_rrc_delete`` (P07.2: one or several).
    _rrc_action: str = "edit"
    _rrc_delete: frozenset[int] = frozenset()
    # The form a change of a day was entered in (a point, a new point,
    # several points deleted): its page leads back to it.
    _rrc_form: str = "rrc_point"
    # P07.3: the week after a copied day, shown before it is sent, and the
    # days chosen for the copy.
    _rrc_week: tuple[SwitchPoint, ...] | None = None
    _rrc_copy_days: tuple[str, ...] = ()
    # P07.5: the controller whose special days are changed, the event shown
    # (``None`` for a new one) and the checked fields before sending.
    _rrc_events_of: BoschBuderusDataUpdateCoordinator | None = None
    _rrc_event_original: RrcEvent | None = None
    _rrc_event_fields: EventFields | None = None
    # P07.6: the controller a new program is created on.
    _rrc_admin_of: BoschBuderusDataUpdateCoordinator | None = None
    # TP-19: set here, kept by the weekly program steps (annotations only).
    _sp_choice: ProgramChoice | None
    _sp_draft: tuple[SwitchPoint_, ...]

    def _rrc_choices(self) -> dict[str, ScheduleChoice]:
        coordinators = pointt_coordinators(self._entry)
        if coordinators is None:
            return {}
        result: dict[str, ScheduleChoice] = {}
        for number, coordinator in enumerate(coordinators, 1):
            names = _program_names(coordinator)
            programs = (coordinator.data or {}).get(rrc.PROGRAM_LIST)
            # P07.6: a program no longer listed (deleted) is not offered.
            listed = rrc.listed_ids(programs.resource) if programs else None
            for path, snapshot in (coordinator.data or {}).items():
                match = WEEK.fullmatch(path)
                if (
                    match is None
                    or not snapshot.available
                    or snapshot.freshness is not Freshness.FRESH
                    or (listed is not None and int(match[1]) not in listed)
                ):
                    continue
                schedule = parse_schedule(snapshot.resource)
                if schedule is None:
                    continue
                # The controller's program name, as in the zone's program
                # select; the number without one. Shown as plain text in
                # the dialog descriptions (markdown_literal there).
                # The name alone; its number (as "Schedule 3") only without
                # a name or when another program has the same one.
                name = names.get(int(match[1]))
                numbered = name_part(
                    self.hass.config.language,
                    "name_part_program_aircon",
                    number=match[1],
                )
                if not name:
                    label = numbered
                elif list(names.values()).count(name) > 1:
                    label = f"{name} ({numbered})"
                else:
                    label = name
                if len(coordinators) > 1:
                    # The system by the name the user knows.
                    system = installation_name(
                        self.hass,
                        self._entry.entry_id,
                        coordinator.gateway.gateway_id,
                        number,
                    )
                    label = f"{system} / {label}"
                result[f"{number}:{path}"] = ScheduleChoice(
                    coordinator, snapshot.resource, schedule, label
                )
        return result

    def _sp_extra_choices(self) -> dict[str, ProgramChoice]:
        """TP-19: the hot water weeks of the RRC controllers that can be
        changed, for the steps of the weekly programs."""
        coordinators = pointt_coordinators(self._entry)
        if coordinators is None:
            return {}
        result: dict[str, ProgramChoice] = {}
        language = self.hass.config.language
        for number, coordinator in enumerate(coordinators, 1):
            for path, snapshot in sorted((coordinator.data or {}).items()):
                if (
                    DHW_PROGRAM_WEEK.fullmatch(path) is None
                    or not snapshot.available
                    or snapshot.freshness is not Freshness.FRESH
                ):
                    continue
                # P07.1: a heat pump alone offers Eco and Eco+ as well, with
                # the level names of the app.
                heat_pump = coordinator.rrc_heat_source_is_heat_pump()
                program = editable_dhw_program(snapshot.resource, heat_pump=heat_pump)
                if program is None:
                    continue
                label = name_part(language, "name_part_program_hot_water")
                if len(coordinators) > 1:
                    system = installation_name(
                        self.hass,
                        self._entry.entry_id,
                        coordinator.gateway.gateway_id,
                        number,
                    )
                    label = f"{system} / {label}"
                resource = snapshot.resource

                async def write(
                    points: tuple[Any, ...],
                    coordinator: BoschBuderusDataUpdateCoordinator = coordinator,
                    resource: Resource = resource,
                ) -> None:
                    await coordinator.async_write_rrc_dhw_program(resource, points)

                async def reset(
                    coordinator: BoschBuderusDataUpdateCoordinator = coordinator,
                    resource: Resource = resource,
                ) -> bool:
                    # P07.4: back to the controller's default program.
                    return await coordinator.async_reset_rrc_dhw_program(resource)

                result[f"dhw:{number}:{path}"] = ProgramChoice(
                    coordinator,
                    resource,
                    program,
                    label,
                    "rrc_dhw",
                    reset=reset,
                    labels_key=(
                        "selector.rrc_dhw_level_heat_pump.options"
                        if heat_pump
                        else "selector.rrc_dhw_level.options"
                    ),
                    write=write,
                )
        return result

    async def async_step_rrc_programs(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choices = self._rrc_choices()
        dhw = self._sp_extra_choices()
        special = self._rrc_event_choices()
        new = self._rrc_admin_choices()
        if not choices and not dhw and not special and not new:
            return self.async_abort(
                reason=CLOUD_ACCOUNT_ABORT
                if without_cloud_account(self._entry)
                else "no_rrc_schedules"
            )
        if user_input is not None:
            if user_input.get("program") == BACK:
                return await self._show_menu("init")
            selected = str(user_input.get("program", ""))
            if selected in new:
                # P07.6: a new program on this controller.
                self._rrc_admin_of = new[selected]
                return await self.async_step_rrc_program_new()
            if selected in special:
                # P07.5: the special days of this room controller.
                self._rrc_events_of = special[selected]
                self._rrc_event_original = None
                return await self.async_step_rrc_special_days()
            if selected in dhw:
                # TP-19: the steps of the weekly programs take over.
                program = dhw[selected]
                self._sp_choice = program
                self._sp_draft = program.program.points
                # Provided by the weekly program steps of the same options flow.
                step: Any = getattr(self, "async_step_switch_program_week")  # noqa: B009
                result: ConfigFlowResult = await step()
                return result
            offered = self._rrc_offered or choices
            choice = offered.get(selected)
            if choice is None or not any(
                current.coordinator is choice.coordinator
                and current.resource == choice.resource
                for current in choices.values()
            ):
                return self.async_abort(reason="no_rrc_schedules")
            self._rrc_choice = choice
            return await self.async_step_rrc_schedule()
        self._rrc_offered = choices
        special_label = (await self._rrc_selector_texts("rrc_special_day_choice")).get(
            "list", "special days"
        )
        new_label = (await self._rrc_selector_texts("rrc_program_admin")).get(
            "new", "new schedule"
        )
        return self.async_show_form(
            step_id="rrc_programs",
            data_schema=vol.Schema(
                {
                    vol.Required("program"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                BACK_CHOICE,
                                *(
                                    SelectOptionDict(value=key, label=choice.label)
                                    for key, choice in choices.items()
                                ),
                                *(
                                    SelectOptionDict(value=key, label=choice.label)
                                    for key, choice in dhw.items()
                                ),
                                *(
                                    SelectOptionDict(
                                        value=key,
                                        label=self._rrc_system_label(
                                            special_label, key, coordinator
                                        ),
                                    )
                                    for key, coordinator in special.items()
                                ),
                                *(
                                    SelectOptionDict(
                                        value=key,
                                        label=self._rrc_system_label(
                                            new_label, key, coordinator
                                        ),
                                    )
                                    for key, coordinator in new.items()
                                ),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key=NAVIGATION,
                        )
                    ),
                }
            ),
        )

    def _rrc_event_choices(self) -> dict[str, BoschBuderusDataUpdateCoordinator]:
        """P07.5: the room controllers whose special days can be written now
        (every event list read currently and validly)."""
        coordinators = pointt_coordinators(self._entry)
        if coordinators is None:
            return {}
        return {
            f"events:{number}": coordinator
            for number, coordinator in enumerate(coordinators, 1)
            if rrc_events.known_lists(getattr(coordinator, "resources", None) or {})
            and write_state(coordinator).writable
        }

    def _rrc_system_label(
        self, text: str, key: str, coordinator: BoschBuderusDataUpdateCoordinator
    ) -> str:
        """``text``, with several systems prefixed by the system's name."""
        coordinators = pointt_coordinators(self._entry) or ()
        if len(coordinators) < 2:
            return text
        system = installation_name(
            self.hass,
            self._entry.entry_id,
            coordinator.gateway.gateway_id,
            int(key.rsplit(":", 1)[1]),
        )
        return f"{system} / {text}"

    async def _rrc_selector_texts(self, selector: str) -> dict[str, str]:
        """The option texts of one selector of this integration."""
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector.{selector}.options."
        return {
            key.removeprefix(prefix): text
            for key, text in selectors.items()
            if key.startswith(prefix)
        }

    async def _rrc_event_texts(self) -> dict[str, str]:
        """The texts of a special day's label: its types and its days."""
        return {
            **await self._rrc_selector_texts("rrc_event_type"),
            **{
                f"text:{key}": text
                for key, text in (
                    await self._rrc_selector_texts("rrc_special_day_text")
                ).items()
            },
        }

    def _rrc_event_coordinator(self) -> BoschBuderusDataUpdateCoordinator | None:
        coordinator = self._rrc_events_of
        if coordinator is None or coordinator not in (
            pointt_coordinators(self._entry) or ()
        ):
            return None
        return coordinator

    async def async_step_rrc_special_days(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.5: a new special day or one of the listed ones."""
        coordinator = self._rrc_event_coordinator()
        if coordinator is None:
            return self.async_abort(reason="no_rrc_schedules")
        events = {
            f"ev{event.identifier}": event for event in write_state(coordinator).events
        }
        if user_input is not None:
            selected = user_input.get("event")
            if selected == BACK:
                return await self.async_step_rrc_programs()
            if selected != "new" and selected not in events:
                return self.async_abort(reason="no_rrc_schedules")
            self._rrc_event_original = events.get(str(selected))
            return await self.async_step_rrc_special_day()
        kinds = await self._rrc_event_texts()
        return self.async_show_form(
            step_id="rrc_special_days",
            data_schema=vol.Schema(
                {
                    vol.Required("event", default="new"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                BACK_CHOICE,
                                SelectOptionDict(value="new", label="new"),
                                *(
                                    SelectOptionDict(
                                        value=key, label=_event_label(event, kinds)
                                    )
                                    for key, event in events.items()
                                ),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key="rrc_special_day_choice",
                        )
                    ),
                }
            ),
        )

    async def async_step_rrc_special_day(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.5: type, name and days of a special day, like the app (a new
        one starts as an absence)."""
        coordinator = self._rrc_event_coordinator()
        if coordinator is None:
            return self.async_abort(reason="no_rrc_schedules")
        original = self._rrc_event_original
        today = await async_controller_today(coordinator)
        errors: dict[str, str] = {}
        if user_input is not None:
            fields = _event_fields(user_input, original, errors)
            if fields is not None:
                try:
                    rrc_events.check_dates(fields.start, fields.end, today)
                    if original is None or fields != original.fields:
                        # Checked here too, so that the days can be corrected
                        # in this form; the write checks again with fresh lists.
                        rrc_events.check_overlap(
                            fields,
                            write_state(coordinator),
                            ignore=original.identifier if original else None,
                        )
                except ContractRejected as err:
                    errors["base"] = err.reason
                else:
                    if original is not None and fields == original.fields:
                        errors["base"] = "switch_program_no_changes"
                    else:
                        self._rrc_event_fields = fields
                        return await self._rrc_special_day_confirm_form(coordinator)
        if user_input is None and self._with_draft and self._rrc_event_fields:
            # Back from its confirmation: the special day as entered.
            return self._rrc_special_day_form(
                today, errors, _event_values(self._rrc_event_fields)
            )
        return self._rrc_special_day_form(today, errors, user_input)

    def _rrc_special_day_form(
        self,
        today: date,
        errors: dict[str, str],
        values: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """The form of a special day, filled with ``values`` where given."""
        original = self._rrc_event_original
        kind = original.fields.kind if original is not None else rrc_events.TYPE_AWAY
        schema = vol.Schema(
            {
                vol.Required("type", default=kind.lower()): SelectSelector(
                    SelectSelectorConfig(
                        options=[_TYPE_KEYS[item] for item in _EVENT_TYPES],
                        translation_key="rrc_event_type",
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
                vol.Required(
                    "name",
                    default=(
                        (rrc_events.display_name(original.fields) or "")
                        if original is not None
                        else ""
                    ),
                ): TextSelector(),
                vol.Required(
                    "start",
                    default=(
                        original.fields.start if original is not None else today
                    ).isoformat(),
                ): DateSelector(DateSelectorConfig()),
                vol.Required(
                    "end",
                    default=(
                        original.fields.end if original is not None else today
                    ).isoformat(),
                ): DateSelector(DateSelectorConfig()),
            }
        )
        return self.async_show_form(
            step_id="rrc_special_day",
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
            last_step=False,
        )

    async def _rrc_special_day_confirm_form(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        fields = self._rrc_event_fields
        assert fields is not None
        kinds = await self._rrc_event_texts()
        original = self._rrc_event_original
        return self.async_show_form(
            step_id="rrc_special_day_confirm",
            data_schema=vol.Schema({}),
            errors=errors or {},
            description_placeholders={
                "before": markdown_literal(_fields_label(original.fields, kinds))
                if original is not None
                else "∅",
                "after": markdown_literal(_fields_label(fields, kinds)),
            },
            last_step=True,
        )

    async def async_step_rrc_special_day_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.5: one POST or PUT through the calendar's write; read back."""
        coordinator = self._rrc_event_coordinator()
        fields = self._rrc_event_fields
        if coordinator is None or fields is None:
            return self.async_abort(reason="no_rrc_schedules")
        if user_input is None:
            return await self._rrc_special_day_confirm_form(coordinator)
        original = self._rrc_event_original
        today = await async_controller_today(coordinator)
        errors: dict[str, str] = {}
        try:
            await coordinator.async_run_rrc_operation(
                rrc_events.EVENTS_ROOT,
                lambda: async_write_event(
                    coordinator, fields, today, original=original
                ),
                # A creation needs no reading of ``/events`` itself.
                require_snapshot=False,
            )
        except RateLimited:
            errors["base"] = "write_rate_limited"
        except AuthenticationError:
            errors["base"] = "write_authentication_failed"
        except (ContractRejected, RrcWritePending) as err:
            errors["base"] = (
                err.translation_key
                if err.translation_key in _EVENT_ERRORS
                else "rrc_event_changed"
            )
        except WriteValidationError:
            refused = _refused_error(coordinator)
            errors["base"] = (
                "rrc_event_changed" if refused == "rrc_changed" else refused
            )
        except WriteNotConfirmed:
            errors["base"] = "rrc_not_confirmed"
        except WriteBusy:
            errors["base"] = "write_busy"
        except WriteRefused:
            errors["base"] = rrc_events.REJECTED
        except PointTError:
            errors["base"] = "rrc_failed"
        else:
            self._rrc_event_fields = None
            self._rrc_event_original = None
            return await self.async_return_to_menu("init", "rrc_special_day_saved")
        if errors["base"] in _EVENT_INPUT_ERRORS:
            # The entered name or days: back to the filled form to correct.
            return self._rrc_special_day_form(today, errors, _event_values(fields))
        return await self._rrc_special_day_confirm_form(coordinator, errors)

    def _rrc_admin_choices(self) -> dict[str, BoschBuderusDataUpdateCoordinator]:
        """P07.6: the controllers on which a new program can be created now
        (U-14, fewer than 24 programs)."""
        coordinators = pointt_coordinators(self._entry)
        if coordinators is None:
            return {}
        result: dict[str, BoschBuderusDataUpdateCoordinator] = {}
        for number, coordinator in enumerate(coordinators, 1):
            if _admin_issue(coordinator) is not None:
                continue
            programs = (coordinator.data or {}).get(rrc.PROGRAM_LIST)
            listed = rrc.listed_ids(programs.resource) if programs else None
            if listed is not None and len(listed) < MAX_PROGRAMS:
                result[f"new:{number}"] = coordinator
        return result

    def _rrc_admin_coordinator(self) -> BoschBuderusDataUpdateCoordinator | None:
        coordinator = self._rrc_admin_of
        if coordinator is None or coordinator not in (
            pointt_coordinators(self._entry) or ()
        ):
            return None
        return coordinator

    async def _rrc_name_form(
        self,
        step_id: str,
        default: str,
        errors: dict[str, str],
        placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {vol.Required("name", default=default): TextSelector()}
            ),
            errors=errors,
            description_placeholders=placeholders or {},
            last_step=True,
        )

    async def _rrc_suggestion(
        self, coordinator: BoschBuderusDataUpdateCoordinator, base: str | None = None
    ) -> str:
        """A new program's name, like the app: a fixed text or ``base`` with
        the next free number."""
        if base is None:
            texts = await self._rrc_selector_texts("rrc_program_admin")
            base = texts.get("suggestion", "New schedule")
        return suggested_name(base, _program_names(coordinator).values())

    async def async_step_rrc_program_new(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.6: create a program with a name; one POST, read back."""
        coordinator = self._rrc_admin_coordinator()
        if coordinator is None:
            return self.async_abort(reason="no_rrc_schedules")
        errors: dict[str, str] = {}
        entered = None
        if user_input is not None:
            entered = user_input.get("name")
            try:
                name = program_name(entered)
                await coordinator.async_create_rrc_program(name)
            except Exception as err:
                errors["base"] = _admin_error(err, coordinator)
            else:
                self._rrc_admin_of = None
                return await self.async_return_to_menu(
                    "init", "rrc_program_created", {"name": markdown_literal(name.text)}
                )
        default = (
            entered
            if isinstance(entered, str)
            else await self._rrc_suggestion(coordinator)
        )
        return await self._rrc_name_form("rrc_program_new", default, errors)

    def _rrc_program_id(self) -> int | None:
        choice = self._rrc_choice
        match = WEEK.fullmatch(choice.resource.path) if choice is not None else None
        return int(match[1]) if match is not None else None

    async def async_step_rrc_program_rename(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.6: rename the chosen program; a name equal to the current one
        (also after shortening) sends nothing."""
        choice, identifier = self._rrc_choice, self._rrc_program_id()
        if choice is None or identifier is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        snapshot = (choice.coordinator.data or {}).get(name_path(identifier))
        shown = name_of(snapshot.resource if snapshot else None, identifier)
        errors: dict[str, str] = {}
        entered = None
        if user_input is not None:
            entered = user_input.get("name")
            try:
                name = program_name(entered)
                if name.text == shown:
                    errors["base"] = "switch_program_no_changes"
                else:
                    await choice.coordinator.async_rename_rrc_program(
                        identifier, shown, name
                    )
            except Exception as err:
                errors["base"] = _admin_error(err, choice.coordinator)
            if not errors:
                self._rrc_choice = None
                return await self.async_return_to_menu(
                    "init", "rrc_program_renamed", {"name": markdown_literal(name.text)}
                )
        default = entered if isinstance(entered, str) else (shown or "")
        return await self._rrc_name_form(
            "rrc_program_rename",
            default,
            errors,
            {"program": markdown_literal(choice.label)},
        )

    async def async_step_rrc_program_copy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.6: a new program with the week of the chosen one. Once its
        creation went out, the dialog never sends the same copy again: an
        open outcome ends on a page that says so."""
        choice, identifier = self._rrc_choice, self._rrc_program_id()
        if choice is None or identifier is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        errors: dict[str, str] = {}
        entered = None
        if user_input is not None:
            entered = user_input.get("name")
            try:
                name = program_name(entered)
                await choice.coordinator.async_copy_rrc_program(choice.resource, name)
            except RrcProgramCopyPartial, WriteNotConfirmed:
                # Created, or perhaps created: sending it again would make a
                # second program.
                self._rrc_choice = None
                return await self.async_return_to_menu(
                    "init",
                    "rrc_program_copy_partial",
                    {"name": markdown_literal(name.text)},
                )
            except Exception as err:
                errors["base"] = _admin_error(err, choice.coordinator)
            else:
                self._rrc_choice = None
                return await self.async_return_to_menu(
                    "init", "rrc_program_created", {"name": markdown_literal(name.text)}
                )
        own = _program_names(choice.coordinator).get(identifier)
        default = (
            entered
            if isinstance(entered, str)
            else await self._rrc_suggestion(choice.coordinator, own)
        )
        return await self._rrc_name_form(
            "rrc_program_copy",
            default,
            errors,
            {"program": markdown_literal(choice.label)},
        )

    async def async_step_rrc_program_delete(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.6: delete the chosen program after a confirmation; the zones
        that use it keep their assignment."""
        choice, identifier = self._rrc_choice, self._rrc_program_id()
        if choice is None or identifier is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "rrc_program_delete_confirm_required"
            elif _only_program(choice.coordinator, identifier):
                # S-17: the only schedule needs a confirmation of its own.
                return await self.async_step_rrc_program_delete_last()
            else:
                try:
                    await choice.coordinator.async_delete_rrc_program(identifier)
                except Exception as err:
                    errors["base"] = _admin_error(err, choice.coordinator)
                else:
                    self._rrc_choice = None
                    return await self.async_return_to_menu(
                        "init",
                        "rrc_program_deleted",
                        {"program": markdown_literal(choice.label)},
                    )
        zones = zones_using(choice.coordinator.resources, identifier)
        return self.async_show_form(
            step_id="rrc_program_delete",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            errors=errors,
            description_placeholders={
                "program": markdown_literal(choice.label),
                "zones": ", ".join(
                    markdown_literal(self._rrc_zone_label(choice.coordinator, zone))
                    for zone in zones
                )
                or "∅",
            },
            last_step=True,
        )

    async def async_step_rrc_program_delete_last(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """S-17: the second confirmation before the only program of the
        controller is deleted, like the app; it warns that the zones that
        use it then follow no program."""
        choice, identifier = self._rrc_choice, self._rrc_program_id()
        if choice is None or identifier is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "rrc_program_delete_confirm_required"
            else:
                try:
                    await choice.coordinator.async_delete_rrc_program(
                        identifier, last_confirmed=True
                    )
                except Exception as err:
                    errors["base"] = _admin_error(err, choice.coordinator)
                else:
                    self._rrc_choice = None
                    return await self.async_return_to_menu(
                        "init",
                        "rrc_program_deleted",
                        {"program": markdown_literal(choice.label)},
                    )
        zones = zones_using(choice.coordinator.resources, identifier)
        return self.async_show_form(
            step_id="rrc_program_delete_last",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            errors=errors,
            description_placeholders={
                "program": markdown_literal(choice.label),
                "zones": ", ".join(
                    markdown_literal(self._rrc_zone_label(choice.coordinator, zone))
                    for zone in zones
                )
                or "∅",
            },
            last_step=True,
        )

    def _rrc_zone_label(
        self, coordinator: BoschBuderusDataUpdateCoordinator, zone: int
    ) -> str:
        """A zone by its name from the controller, else by its number."""
        snapshot = (coordinator.data or {}).get(f"/zones/zn{zone}/name")
        named = rrc.display_name(snapshot.resource.value) if snapshot else None
        return named or (
            localize(self.hass.config.language, "RRC-Zone", "RRC zone") + f" {zone}"
        )

    async def async_step_rrc_schedule(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice = self._rrc_choice
        if choice is None:
            return await self.async_step_rrc_programs()
        if user_input is not None:
            if not choice.schedule.editable:
                # Only shown: back to the main menu.
                self._rrc_choice = None
                return await self.async_return_to_menu("init")
            action = user_input.get("action", "edit")
            admin = self._rrc_schedule_actions(choice)
            if action in ("rename", "copy_program", "delete") and action in admin:
                # P07.6: the program itself, after its own step.
                step = {
                    "rename": self.async_step_rrc_program_rename,
                    "copy_program": self.async_step_rrc_program_copy,
                    "delete": self.async_step_rrc_program_delete,
                }[action]
                return await step()
            day = next(
                (day for day in DAYS if day.lower() == user_input.get("day")), None
            )
            if day is None and user_input.get("day") is None:
                # P07.6: the day is needed only to edit or copy a day.
                return await self._rrc_schedule_form(
                    choice, {"day": "switch_program_day_required"}
                )
            if day is None:
                return self.async_abort(reason="no_rrc_schedules")
            self._rrc_day = day
            if action == "copy":
                # P07.3: the chosen day is the one copied.
                return await self.async_step_rrc_copy()
            return await self.async_step_rrc_day()
        return await self._rrc_schedule_form(choice)

    def _rrc_schedule_actions(self, choice: ScheduleChoice) -> tuple[str, ...]:
        """What can be done with a changeable schedule: edit or copy a day
        (P07.3) and, where the controller reports its program names as
        writable (P07.6, U-14), rename, copy or delete the program."""
        if _admin_issue(choice.coordinator) is not None:
            return _SCHEDULE_ACTIONS
        return (*_SCHEDULE_ACTIONS, "rename", "copy_program", "delete")

    async def _rrc_schedule_form(
        self, choice: ScheduleChoice, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        # P07.2: an empty day or week can be filled again.
        can_edit = choice.schedule.editable
        view = {vol.Optional("week_view"): await self._rrc_week_view(choice)}
        schema = (
            vol.Schema(
                {
                    **view,
                    vol.Optional("action", default="edit"): SelectSelector(
                        SelectSelectorConfig(
                            options=list(self._rrc_schedule_actions(choice)),
                            translation_key="rrc_schedule_action",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional("day"): SelectSelector(
                        SelectSelectorConfig(
                            # TP-17: every day, also one to add a first point.
                            options=[day.lower() for day in DAYS],
                            translation_key="rrc_weekday",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            )
            if can_edit
            else vol.Schema(view)
        )
        return self.async_show_form(
            step_id="rrc_schedule" if can_edit else "rrc_readonly",
            data_schema=schema,
            errors=errors or {},
            description_placeholders={
                "program": markdown_literal(choice.label),
                # P07.8: the efficiency note of a heat pump alone.
                "note": await self._rrc_notes(
                    self._rrc_setback(choice, choice.schedule.points)
                ),
                **{
                    day.lower(): ", ".join(
                        _point_label(point)
                        for point in choice.schedule.points
                        if point.day == day
                    )
                    or "∅"
                    for day in DAYS
                },
            },
        )

    async def _rrc_week_view(self, choice: ScheduleChoice) -> ScheduleWeekSelector:
        """TP-07: the program as a read-only weekly view; a day without
        points is marked as such, never as off."""
        prefix = f"component.{DOMAIN}.selector."
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        decimal = selectors.get(
            f"{prefix}switch_program_value.options.decimal_sign", "."
        )
        days = {
            day.lower(): selectors.get(
                f"{prefix}rrc_weekday.options.{day.lower()}", day
            )
            for day in DAYS
        }
        points = tuple(
            WeekPoint(DAYS.index(point.day), point.minute, f"{point.temperature:g}")
            for point in choice.schedule.points
        )
        labels = {
            point.level: point.level.replace(".", decimal) + " °C" for point in points
        }
        return ScheduleWeekSelector(
            week_days(points, labels=labels, day_names=days, mark_empty_days=True)
        )

    async def async_step_rrc_day(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice = self._rrc_choice
        if choice is None or self._rrc_day is None:
            return await self.async_step_rrc_programs()
        points = {
            str(index): point
            for index, point in enumerate(choice.schedule.points)
            if point.day == self._rrc_day
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            index = user_input.get("point")
            if index == BACK:
                return await self.async_step_rrc_schedule()
            if index == "add":
                if len(points) >= APP_MAX_POINTS_PER_DAY:
                    errors["base"] = "rrc_point_limit"
                else:
                    self._rrc_point = None
                    return await self.async_step_rrc_add()
            elif index == "delete" and points:
                # P07.2: several points at once.
                return await self.async_step_rrc_delete()
            elif index not in points:
                return self.async_abort(reason="no_rrc_schedules")
            else:
                self._rrc_point = int(index)
                return await self.async_step_rrc_point()
        options = [
            BACK_CHOICE,
            *(
                SelectOptionDict(value=index, label=_point_label(point))
                for index, point in points.items()
            ),
        ]
        if points:
            options.append(SelectOptionDict(value="delete", label="-"))
        if len(points) < APP_MAX_POINTS_PER_DAY:
            options.append(SelectOptionDict(value="add", label="+"))
        return self.async_show_form(
            step_id="rrc_day",
            data_schema=vol.Schema(
                {
                    vol.Required("point"): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            translation_key="rrc_point_choice",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders=self._rrc_day_placeholders(choice),
        )

    def _rrc_day_placeholders(self, choice: ScheduleChoice) -> dict[str, str]:
        day = self._rrc_day or ""
        return {
            "program": markdown_literal(choice.label),
            "points": ", ".join(
                _point_label(point) for point in choice.schedule.day_points(day)
            )
            or "∅",
            "per_day": str(APP_MAX_POINTS_PER_DAY),
        }

    async def async_step_rrc_delete(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.2: choose one or several points of the day to delete, down to
        an empty day; shown before and after before anything is sent."""
        choice, day = self._rrc_choice, self._rrc_day
        if choice is None or day is None:
            return await self.async_step_rrc_programs()
        points = {
            str(index): point
            for index, point in enumerate(choice.schedule.points)
            if point.day == day
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = user_input.get("points")
            chosen = (
                frozenset(int(key) for key in selected if key in points)
                if isinstance(selected, list)
                else frozenset()
            )
            if not chosen:
                errors["points"] = "rrc_points_required"
            else:
                self._rrc_action = "delete"
                self._rrc_delete = chosen
                self._rrc_form = "rrc_delete"
                return await self._rrc_day_confirm_form(choice)
        return self.async_show_form(
            step_id="rrc_delete",
            data_schema=self._rrc_with_draft(
                vol.Schema(
                    {
                        vol.Required("points"): SelectSelector(
                            SelectSelectorConfig(
                                options=[
                                    SelectOptionDict(
                                        value=key, label=_point_label(point)
                                    )
                                    for key, point in points.items()
                                ],
                                multiple=True,
                                mode=SelectSelectorMode.LIST,
                            )
                        ),
                    }
                )
            ),
            errors=errors,
            description_placeholders=self._rrc_day_placeholders(choice),
            last_step=False,
        )

    async def async_step_rrc_copy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.3: copy the chosen day to other days, like the app; their
        points are replaced, then the week is shown before and after."""
        choice, day = self._rrc_choice, self._rrc_day
        if choice is None or day is None or not choice.schedule.editable:
            return await self.async_step_rrc_programs()
        errors: dict[str, str] = {}
        targets = [other for other in DAYS if other != day]
        if user_input is not None:
            selected = user_input.get("days")
            chosen = [
                other
                for other in targets
                if isinstance(selected, list) and other.lower() in selected
            ]
            if not chosen:
                errors["days"] = "switch_program_day_required"
            else:
                week = copy_day(choice.schedule, day, chosen)
                try:
                    week_body(choice.schedule, week)
                except ContractRejected as err:
                    errors["base"] = _DAY_ERRORS.get(err.reason, "rrc_point_invalid")
                except WriteValidationError:
                    errors["base"] = "rrc_point_invalid"
                else:
                    if week == sorted_week(choice.schedule.points):
                        errors["base"] = "switch_program_no_changes"
                    else:
                        self._rrc_week = week
                        self._rrc_copy_days = tuple(other.lower() for other in chosen)
                        return await self._rrc_copy_confirm_form(choice)
        return self.async_show_form(
            step_id="rrc_copy",
            data_schema=self._rrc_with_draft(
                vol.Schema(
                    {
                        vol.Required("days"): SelectSelector(
                            SelectSelectorConfig(
                                options=[other.lower() for other in targets],
                                translation_key="rrc_weekday",
                                multiple=True,
                                mode=SelectSelectorMode.LIST,
                            )
                        ),
                    }
                ),
                {"days": list(self._rrc_copy_days)} if self._with_draft else None,
            ),
            errors=errors,
            description_placeholders={
                **self._rrc_day_placeholders(choice),
                "day": await self._rrc_day_name(day),
            },
            last_step=False,
        )

    async def _rrc_day_name(self, day: str) -> str:
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        return selectors.get(
            f"component.{DOMAIN}.selector.rrc_weekday.options.{day.lower()}", day
        )

    async def _rrc_copy_confirm_form(
        self, choice: ScheduleChoice, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """The changed days before and after a copy."""
        week = self._rrc_week or ()
        before: list[str] = []
        after: list[str] = []
        emptied = False
        for day in DAYS:
            old = choice.schedule.day_points(day)
            new = tuple(point for point in week if point.day == day)
            if sorted_week(old) == new:
                continue
            emptied = emptied or not new
            name = await self._rrc_day_name(day)
            before.append(
                f"**{name}:** " + (", ".join(_point_label(p) for p in old) or "∅")
            )
            after.append(
                f"**{name}:** " + (", ".join(_point_label(p) for p in new) or "∅")
            )
        note = await self._rrc_notes(
            [*(["empty_day"] if emptied else []), *self._rrc_setback(choice, week)]
        )
        return self.async_show_form(
            step_id="rrc_copy_confirm",
            data_schema=vol.Schema({}),
            errors=errors or {},
            description_placeholders={
                "program": markdown_literal(choice.label),
                "before": "\n\n".join(before),
                "after": "\n\n".join(after),
                "note": note,
            },
            last_step=True,
        )

    async def async_step_rrc_copy_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.3: send the whole week once; a refusal stays on this step."""
        choice, week = self._rrc_choice, self._rrc_week
        if choice is None or week is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        if user_input is None:
            return await self._rrc_copy_confirm_form(choice)
        errors: dict[str, str] = {}
        try:
            await choice.coordinator.async_write_rrc_week(choice.resource, week)
        except RateLimited:
            errors["base"] = "write_rate_limited"
        except AuthenticationError:
            errors["base"] = "write_authentication_failed"
        except ContractRejected as err:
            errors["base"] = _DAY_ERRORS.get(
                err.reason, _refused_error(choice.coordinator)
            )
        except WriteValidationError:
            errors["base"] = _refused_error(choice.coordinator)
        except WriteNotConfirmed:
            errors["base"] = "rrc_not_confirmed"
        except WriteBusy:
            errors["base"] = "write_busy"
        except WriteRefused as err:
            errors["base"] = schedule_refused_key(err)
        except PointTError:
            errors["base"] = "rrc_failed"
        else:
            self._rrc_choice = None
            self._rrc_week = None
            return await self.async_return_to_menu(
                "init",
                "rrc_schedule_saved",
                {"program": markdown_literal(choice.label)},
            )
        return await self._rrc_copy_confirm_form(choice, errors)

    @staticmethod
    def _rrc_setback(
        choice: ScheduleChoice, points: Iterable[SwitchPoint]
    ) -> list[str]:
        """P07.8: the efficiency note, only with a heat pump alone."""
        heat_pump = choice.coordinator.rrc_heat_source_is_heat_pump()
        return ["heat_pump_setback"] if setback_note(points, heat_pump) else []

    async def _rrc_notes(self, tokens: list[str]) -> str:
        """The notes of a change before it is sent (``selector.rrc_notes``),
        one paragraph each; empty without any."""
        if not tokens:
            return ""
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        prefix = f"component.{DOMAIN}.selector.rrc_notes.options."
        return "\n\n".join(selectors.get(prefix + token, token) for token in tokens)

    async def async_step_rrc_add(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """TP-17: a new point for the chosen day; shown before it is sent."""
        choice, day = self._rrc_choice, self._rrc_day
        if choice is None or day is None:
            return await self.async_step_rrc_programs()
        errors: dict[str, str] = {}
        if user_input is not None:
            minute, temperature = _entered(user_input, errors)
            if not errors:
                try:
                    day_body(
                        choice.schedule,
                        day,
                        day_change(choice.schedule, day, add=(minute, temperature)),
                    )
                except ContractRejected as err:
                    errors["base"] = _DAY_ERRORS.get(err.reason, "rrc_point_invalid")
                except WriteValidationError:
                    errors["base"] = "rrc_point_invalid"
                if not errors:
                    self._rrc_action = "add"
                    self._rrc_pending = (minute, temperature)
                    self._rrc_form = "rrc_add"
                    return await self._rrc_day_confirm_form(choice)
        taken = {point.minute for point in choice.schedule.day_points(day)}
        minute = _NEW_MINUTE
        while minute in taken and minute < 1435:
            # Five minutes later until the time is free.
            minute += 5
        schema = vol.Schema(
            {
                vol.Required(
                    "time", default=f"{minute // 60:02d}:{minute % 60:02d}"
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.TIME)),
                vol.Required("temperature", default=_NEW_TEMPERATURE): NumberSelector(
                    NumberSelectorConfig(
                        min=5,
                        max=30,
                        step=0.5,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="rrc_add",
            data_schema=self._rrc_with_draft(schema, user_input),
            errors=errors,
            description_placeholders=self._rrc_day_placeholders(choice),
            last_step=False,
        )

    async def _rrc_day_confirm_form(
        self, choice: ScheduleChoice, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Before and after of a day with a point added or points deleted."""
        day = self._rrc_day or ""
        before = choice.schedule.day_points(day)
        if self._rrc_action == "delete":
            new = day_change(choice.schedule, day, delete=self._rrc_delete)
        else:
            assert self._rrc_pending is not None
            new = day_change(choice.schedule, day, add=self._rrc_pending)
        after = sorted(new)
        week = (
            *(point for point in choice.schedule.points if point.day != day),
            *(SwitchPoint(day, minute, temperature) for minute, temperature in after),
        )
        # P07.2: a day left without points gets its own note; P07.8 the
        # efficiency note of the week after the change.
        note = await self._rrc_notes(
            [
                *(["empty_day"] if not after else []),
                *self._rrc_setback(choice, week),
            ]
        )
        return self.async_show_form(
            step_id="rrc_confirm",
            back_to=self._rrc_form,
            data_schema=vol.Schema({}),
            errors=errors or {},
            description_placeholders={
                "program": markdown_literal(choice.label),
                "before": ", ".join(_point_label(point) for point in before) or "∅",
                "after": ", ".join(
                    _point_label(SwitchPoint(day, minute, temperature))
                    for minute, temperature in after
                )
                or "∅",
                "note": note,
            },
            last_step=True,
        )

    async def async_step_rrc_readonly(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_rrc_schedule(user_input)

    async def async_step_rrc_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice, index = self._rrc_choice, self._rrc_point
        if choice is None or index is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        original = choice.schedule.points[index]
        errors: dict[str, str] = {}
        if user_input is not None and user_input.get("delete") is True:
            # P07.2: also the last point of a day (an empty day, like the app).
            try:
                day_body(
                    choice.schedule,
                    original.day,
                    day_change(choice.schedule, original.day, delete=index),
                )
            except ContractRejected as err:
                errors["base"] = _DAY_ERRORS.get(err.reason, "rrc_point_invalid")
            except WriteValidationError:
                errors["base"] = "rrc_point_invalid"
            if not errors:
                self._rrc_action = "delete"
                self._rrc_delete = frozenset((index,))
                self._rrc_day = original.day
                self._rrc_form = "rrc_point"
                return await self._rrc_day_confirm_form(choice)
        elif user_input is not None:
            minute, temperature = _entered(user_input, errors)
            if not errors:
                try:
                    edit_point(choice.schedule, index, minute, temperature)
                except WriteValidationError:
                    errors["base"] = "rrc_point_invalid"
            if not errors:
                # Before and after first, as for the heating schedules;
                # nothing is sent before it is confirmed.
                self._rrc_action = "edit"
                self._rrc_pending = (minute, temperature)
                self._rrc_form = "rrc_point"
                return await self._rrc_confirm_form(choice, original)
        return self._rrc_point_form(choice, original, errors, user_input)

    def _rrc_with_draft(
        self, schema: vol.Schema, values: dict[str, Any] | None = None
    ) -> vol.Schema:
        """``schema`` filled in with ``values``; back from the page of a
        change, with that change (the draft)."""
        if values is None and self._with_draft:
            values = self._rrc_draft()
        return self.add_suggested_values_to_schema(schema, values)

    def _rrc_draft(self) -> dict[str, Any]:
        """The change shown before sending, as the values of its form."""
        if self._rrc_action == "delete":
            if self._rrc_form == "rrc_point":
                return {"delete": True}
            return {"points": [str(index) for index in sorted(self._rrc_delete)]}
        if self._rrc_pending is None:
            return {}
        minute, temperature = self._rrc_pending
        return {
            "time": f"{minute // 60:02d}:{minute % 60:02d}",
            "temperature": temperature,
        }

    def _rrc_point_form(
        self,
        choice: ScheduleChoice,
        original: SwitchPoint,
        errors: dict[str, str],
        user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        schema = vol.Schema(
            {
                vol.Required(
                    "time",
                    default=f"{original.minute // 60:02d}:{original.minute % 60:02d}",
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.TIME)),
                vol.Required(
                    "temperature", default=original.temperature
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=5,
                        max=30,
                        step=0.5,
                        unit_of_measurement="°C",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Optional("delete", default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="rrc_point",
            data_schema=self._rrc_with_draft(schema, user_input),
            errors=errors,
            description_placeholders={"program": markdown_literal(choice.label)},
            last_step=False,
        )

    async def _rrc_confirm_form(
        self, choice: ScheduleChoice, original: SwitchPoint
    ) -> ConfigFlowResult:
        assert self._rrc_pending is not None
        minute, temperature = self._rrc_pending
        after = SwitchPoint(original.day, minute, temperature)
        index = self._rrc_point
        week = tuple(
            after if position == index else point
            for position, point in enumerate(choice.schedule.points)
        )
        note = await self._rrc_notes(self._rrc_setback(choice, week))
        return self.async_show_form(
            step_id="rrc_confirm",
            back_to="rrc_point",
            data_schema=vol.Schema({}),
            description_placeholders={
                "program": markdown_literal(choice.label),
                "before": _point_label(original),
                "after": _point_label(after),
                "note": note,
            },
            last_step=True,
        )

    async def async_step_rrc_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Send the confirmed change once; a refusal goes back to the point."""
        choice, index, pending = self._rrc_choice, self._rrc_point, self._rrc_pending
        if choice is None:
            return await self.async_step_rrc_programs()
        if choice.coordinator not in (pointt_coordinators(self._entry) or ()):
            return self.async_abort(reason="no_rrc_schedules")
        if self._rrc_action in ("add", "delete"):
            return await self._rrc_write_day(choice, user_input)
        if index is None or pending is None:
            return await self.async_step_rrc_programs()
        original = choice.schedule.points[index]
        if user_input is None:
            return await self._rrc_confirm_form(choice, original)
        minute, temperature = pending
        self._rrc_pending = None
        errors: dict[str, str] = {}
        try:
            await choice.coordinator.async_edit_rrc_program(
                choice.resource, index, minute, temperature
            )
        except RateLimited:
            errors["base"] = "write_rate_limited"
        except AuthenticationError:
            errors["base"] = "write_authentication_failed"
        except WriteValidationError:
            errors["base"] = _refused_error(choice.coordinator)
        except WriteNotConfirmed:
            errors["base"] = "rrc_not_confirmed"
        except WriteBusy:
            errors["base"] = "write_busy"
        except WriteRefused as err:
            errors["base"] = schedule_refused_key(err)
        except PointTError:
            errors["base"] = "rrc_failed"
        else:
            self._rrc_choice = None
            return await self.async_return_to_menu("init", "rrc_program_saved")
        entered = {
            "time": f"{minute // 60:02d}:{minute % 60:02d}",
            "temperature": temperature,
        }
        return self._rrc_point_form(choice, original, errors, entered)

    async def _rrc_write_day(
        self, choice: ScheduleChoice, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """TP-17: send the day with the point added or deleted, once."""
        day = self._rrc_day
        if day is None or (self._rrc_action == "add" and self._rrc_pending is None):
            return await self.async_step_rrc_programs()
        if user_input is None:
            return await self._rrc_day_confirm_form(choice)
        if self._rrc_action == "delete":
            points = day_change(choice.schedule, day, delete=self._rrc_delete)
        else:
            assert self._rrc_pending is not None
            points = day_change(choice.schedule, day, add=self._rrc_pending)
        errors: dict[str, str] = {}
        try:
            await choice.coordinator.async_write_rrc_day(choice.resource, day, points)
        except RateLimited:
            errors["base"] = "write_rate_limited"
        except AuthenticationError:
            errors["base"] = "write_authentication_failed"
        except ContractRejected as err:
            errors["base"] = _DAY_ERRORS.get(
                err.reason, _refused_error(choice.coordinator)
            )
        except WriteValidationError:
            errors["base"] = _refused_error(choice.coordinator)
        except WriteNotConfirmed:
            errors["base"] = "rrc_not_confirmed"
        except WriteBusy:
            errors["base"] = "write_busy"
        except WriteRefused as err:
            # P03.3: refused (HTTP 4xx); nothing changed, nothing sent again.
            errors["base"] = schedule_refused_key(err)
        except PointTError:
            errors["base"] = "rrc_failed"
        else:
            self._rrc_choice = None
            self._rrc_pending = None
            return await self.async_return_to_menu("init", "rrc_program_saved")
        return await self._rrc_day_confirm_form(choice, errors)


def _entered(user_input: dict[str, Any], errors: dict[str, str]) -> tuple[int, float]:
    """The entered time (minutes) and temperature; errors where invalid."""
    time = user_input.get("time")
    temperature = user_input.get("temperature")
    match = (
        re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])(?::00)?", time)
        if isinstance(time, str)
        else None
    )
    minute = int(match[1]) * 60 + int(match[2]) if match else -1
    if minute < 0 or minute % 5:
        errors["time"] = "rrc_time"
        return minute, 0.0
    if isinstance(temperature, bool) or not isinstance(temperature, int | float):
        errors["temperature"] = "rrc_temperature"
        return minute, 0.0
    return minute, float(temperature)


# P07.5: the types of a special day as the dialog offers them (an absence
# first, as a new event starts in the app) and their option keys.
_EVENT_TYPES = (rrc_events.TYPE_AWAY, *rrc_events.WEEKDAYS)
_TYPE_KEYS = {kind: kind.lower() for kind in _EVENT_TYPES}
# The refusals of an event write that the dialog names, by their token.
_EVENT_ERRORS = frozenset(
    {
        rrc_events.INVALID_NAME,
        rrc_events.INVALID_DATES,
        rrc_events.OVERLAP,
        rrc_events.REJECTED,
        rrc_events.PENDING,
        rrc_events.LISTS_UNREADABLE,
    }
)
# The refusals the special day form can correct: back to it.
_EVENT_INPUT_ERRORS = frozenset(
    {rrc_events.INVALID_NAME, rrc_events.INVALID_DATES, rrc_events.OVERLAP}
)


def _fields_label(fields: EventFields, kinds: dict[str, str]) -> str:
    """A special day as text: its name, days and type."""
    name = rrc_events.display_name(fields) or "?"
    kind = kinds.get(_TYPE_KEYS.get(fields.kind, fields.kind), fields.kind)
    if fields.start == fields.end:
        days = fields.start.isoformat()
    else:
        days = (
            kinds.get("text:days", "{start} - {end}")
            .replace("{start}", fields.start.isoformat())
            .replace("{end}", fields.end.isoformat())
        )
    return f"{name} ({days}, {kind})"


def _event_label(event: RrcEvent, kinds: dict[str, str]) -> str:
    return _fields_label(event.fields, kinds)


def _event_values(fields: EventFields) -> dict[str, Any]:
    """The form values that show ``fields`` again."""
    return {
        "type": _TYPE_KEYS.get(fields.kind, fields.kind.lower()),
        "name": rrc_events.display_name(fields) or "",
        "start": fields.start.isoformat(),
        "end": fields.end.isoformat(),
    }


def _event_fields(
    user_input: dict[str, Any], original: RrcEvent | None, errors: dict[str, str]
) -> EventFields | None:
    """The checked fields of a special day, or ``None`` with ``errors`` set.

    A name left as shown keeps its form as read; a new one is checked and
    encoded like in the calendar (1 to 32 bytes of printable UTF-8 text).
    """
    kind = next(
        (item for item in _EVENT_TYPES if _TYPE_KEYS[item] == user_input.get("type")),
        None,
    )
    if kind is None:
        errors["type"] = "rrc_event_type_invalid"
        return None
    name = user_input.get("name")
    try:
        if (
            original is not None
            and isinstance(name, str)
            and name.strip() == (rrc_events.display_name(original.fields) or "")
        ):
            encoded = original.fields.name
        else:
            encoded = rrc_events.encode_name(name)
    except ContractRejected:
        errors["name"] = rrc_events.INVALID_NAME
        return None
    try:
        start = date.fromisoformat(str(user_input.get("start")))
        end = date.fromisoformat(str(user_input.get("end")))
    except ValueError:
        errors["base"] = rrc_events.INVALID_DATES
        return None
    return EventFields(encoded, start, end, kind)


def _admin_issue(coordinator: BoschBuderusDataUpdateCoordinator) -> str | None:
    """P07.6: why programs are not managed on this gateway (U-14); a
    coordinator without room controller programs has none."""
    issue = getattr(coordinator, "rrc_program_admin_issue", None)
    return issue() if callable(issue) else "not_a_room_controller"


def _only_program(
    coordinator: BoschBuderusDataUpdateCoordinator, identifier: int
) -> bool:
    """Whether the shown program list holds this program and no other."""
    programs = (coordinator.data or {}).get(rrc.PROGRAM_LIST)
    listed = rrc.listed_ids(programs.resource) if programs is not None else None
    return listed == (identifier,)


def _admin_error(err: Exception, coordinator: BoschBuderusDataUpdateCoordinator) -> str:
    """P07.6: the dialog error of a program change that did not succeed."""
    if isinstance(err, RateLimited):
        return "write_rate_limited"
    if isinstance(err, AuthenticationError):
        return "write_authentication_failed"
    if isinstance(err, RrcWritePending):
        return "rrc_program_pending"
    if isinstance(err, ContractRejected) and err.reason in (LIMIT, INVALID_NAME, LAST):
        return err.reason
    if isinstance(err, ContractRejected) and err.reason == CHANGED:
        return "rrc_changed"
    if isinstance(err, WriteValidationError):
        return _refused_error(coordinator)
    if isinstance(err, WriteNotConfirmed):
        return "rrc_not_confirmed"
    if isinstance(err, WriteBusy):
        return "write_busy"
    if isinstance(err, WriteRefused):
        return schedule_refused_key(err)
    if isinstance(err, PointTError):
        return "rrc_failed"
    raise err


_PROGRAM_NAME = re.compile(rf"^/programs/pg({rrc.RRC_ID})/name$")


def _program_names(coordinator: BoschBuderusDataUpdateCoordinator) -> dict[int, str]:
    """The program names the zone program select shows (same source)."""
    snapshots = coordinator.data or {}
    programs = snapshots.get(rrc.PROGRAM_LIST)
    names: dict[int, Resource | None] = {}
    for path, snapshot in snapshots.items():
        match = _PROGRAM_NAME.fullmatch(path)
        if (
            match is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
        ):
            names[int(match[1])] = snapshot.resource
    return program_names(programs.resource if programs is not None else None, names)
