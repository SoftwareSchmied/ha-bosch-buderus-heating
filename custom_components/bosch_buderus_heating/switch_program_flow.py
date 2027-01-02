"""Z2: native options dialogs for the PointT weekly switch programs.

Choose a program, then a weekday, then change, add or delete its switch
points, or copy a day onto other days. The changes collect in a draft of
the whole week; the last step shows the old and the new days and sends the
week once (``coordinator.async_write_switch_program``). Nothing is sent
before every rule of ``switch_program_edit`` holds.

Every program kind of ``switch_programs.KINDS`` is offered where its rules
allow a change; an absolute program (temperatures) gets a number field
instead of the level choice. The hot water week of an RRC room controller
(TP-19) is opened from the RRC dialog and uses the same steps with its own
write. The week step shows a read-only weekly view (TP-07) next to the text.

The programs of an air conditioner on a PointT gateway are offered with the
same steps; a switch point there has a mode, a temperature and a fan speed
(``aircon_program_rules``) and is written by the unit's own coordinator.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.helpers.selector import (
    BooleanSelector,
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

from .aircon import AirconCoordinator
from .aircon_entity import option_key
from .aircon_program_rules import (
    OFF,
    AirconRules,
    Setting,
    canonical_setting,
    parse_setting,
)
from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import grouped_entity_name
from .entry_runtime import runtime_of
from .entry_sources import (
    CLOUD_ACCOUNT_ABORT,
    SWITCH_PROGRAMS,
    pointt_coordinators,
    without_cloud_account,
)
from .ha_schema import validation as vol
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
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .resource_catalog import resource_name
from .schedule_week import ScheduleWeekSelector, week_days
from .switch_program_edit import (
    EditableProgram,
    circuit_path,
    copy_day,
    day_points,
    display_program,
    edit_issue,
    editable_program,
    kind_key,
    mode_change_targets,
    normalize_week,
    profile_issue,
    program_mode_path,
    replace_day,
    same_points,
    same_week,
    setpoint_text,
    value_issue,
    week_issue,
)
from .switch_program_selection import program_name
from .switch_program_sensor import sensor_kind
from .switch_programs import (
    DAYS,
    SwitchPoint,
    assess_switch_program,
    is_level_key,
    is_switch_program_path,
)
from .write_policies import ContractRejected
from .writes import ControlUnused, WriteBusy

_TIME = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])(?::00)?")
# The dialog error of each rule of ``week_issue``.
_ISSUE_ERRORS = {
    "empty_week": "switch_program_empty_week",
    "invalid_time": "switch_program_time",
    "off_raster": "switch_program_time",
    "duplicate_time": "switch_program_duplicate_time",
    "too_many_per_day": "switch_program_too_many_per_day",
    "too_many_in_all": "switch_program_too_many_in_all",
    "level_not_allowed": "switch_program_level",
    "value_not_allowed": "switch_program_value",
    "value_out_of_range": "switch_program_value",
    "value_off_step": "switch_program_value",
    "off_not_offered": "switch_program_value",
    "day_emptied": "switch_program_day_emptied",
    # R-06: the hot water program of a CAN system holds one segment a day.
    "one_segment_per_day": "switch_program_one_segment",
}
_ACTIONS = ("edit", "copy", "review")
# P06.5: the choice that leads from the level to the temperature of a point
# of a mixed program (never a level key).
TEMPERATURE_CHOICE = "#temperature"
# The dialog error of a refusal before sending, by its token.
_REFUSAL_ERRORS = {
    "circuit_breaker": "switch_program_paused",
    "program_mode_unknown": "switch_program_mode",
    "program_mode_not_level": "switch_program_mode",
    # P06.5/P06.6: the program type changed since it was shown.
    "program_mode_changed": "switch_program_mode_changed",
    **{f"program_{issue}": error for issue, error in _ISSUE_ERRORS.items()},
}


def schedule_refused_key(err: WriteRefused) -> str:
    """P03.3: the dialog error of a schedule the cloud refused; with HTTP 412
    it names the missing precondition, like the other write paths."""
    return (
        "write_refused_precondition" if err.precondition else "switch_program_rejected"
    )


def _refusal_error(err: WriteValidationError) -> str:
    """The dialog error of a write refused before anything was sent."""
    if isinstance(err, ControlUnused):
        return "switch_program_unused"
    if isinstance(err, ContractRejected) and err.reason in _REFUSAL_ERRORS:
        return _REFUSAL_ERRORS[err.reason]
    # Changed meanwhile, no current reading or no longer editable.
    return "switch_program_changed"


def _read_only_reason(
    resource: Resource, readings: dict[str, Resource], program_mode: Resource | None
) -> str | None:
    """P06.4: why a program read in a form that is not changed here is only
    shown, or ``None`` (a clean form, or one refused for another reason)."""
    assessment = assess_switch_program(resource)
    if not assessment.supported or assessment.read_only is None:
        return None
    issue = edit_issue(resource, readings, program_mode=program_mode)
    return issue if issue == assessment.read_only else None


def aircons_of(entry: ConfigEntry[Any]) -> tuple[AirconCoordinator, ...]:
    """The air conditioners the entry currently runs."""
    runtime = runtime_of(entry)
    legacy = getattr(runtime, "aircons", None)
    if isinstance(legacy, tuple):
        return legacy
    connections = getattr(runtime, "connections", None)
    snapshot = getattr(connections, "snapshot", None)
    if connections is None or snapshot is None:
        return ()
    return tuple(
        value
        for key in tuple(snapshot.bindings)
        if isinstance(value := connections.display_data(key), AirconCoordinator)
    )


@dataclass(frozen=True, slots=True)
class ProgramChoice:
    coordinator: BoschBuderusDataUpdateCoordinator | AirconCoordinator
    resource: Resource
    program: EditableProgram
    label: str
    # "dhw", "inactive" (another program of the circuit is active) or "active".
    hint: str
    # The translations of the level names: ``<category>.<key>`` whose
    # ``state``/``options`` hold one name per level.
    labels_key: str = "entity.sensor.heating_switch_program.state"
    # The write of a program that is not a PointT switch program (RRC hot
    # water); ``None`` writes through ``async_write_switch_program``.
    write: Callable[[tuple[SwitchPoint, ...]], Awaitable[object]] | None = None
    # A day without points has no level (RRC).
    mark_empty_days: bool = False
    # P06.4: a program shown in a form that is not changed here (the reason
    # as a token); it is listed with the week and the reason only.
    read_only: str | None = None
    # P07.4: resets the program to the device's default program (RRC hot
    # water); True when it changed, False when it stayed as it was.
    reset: Callable[[], Awaitable[bool]] | None = None


@dataclass(frozen=True, slots=True)
class ModeChoice:
    """P06.6: a heating circuit whose program type may be changed."""

    coordinator: BoschBuderusDataUpdateCoordinator
    resource: Resource
    targets: tuple[str, ...]
    label: str
    number: int
    circuit: str


def _number_label(level: str, decimal: str) -> str:
    """A setpoint number with the language's decimal sign, e.g. ``21,5 °C``."""
    try:
        number = float(level)
    except ValueError:
        return level
    return f"{number:g}".replace(".", decimal or ".") + " °C"


def _program_letter(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _day_key(day: int) -> str:
    return DAYS[day].lower()


class SwitchProgramOptionsFlow(NavigatingOptionsFlow):
    """Edit an EMS/iCom weekly program as a draft and send it once."""

    _entry: ConfigEntry
    _sp_choice: ProgramChoice | None = None
    _sp_offered: dict[str, ProgramChoice] | None = None
    _sp_draft: tuple[SwitchPoint, ...] = ()
    _sp_day: int | None = None
    _sp_point: int | None = None
    # P06.5: a mixed program's point is entered as a temperature.
    _sp_number_entry: bool = False
    # P06.6: the circuit whose program type is changed, and the new type.
    _sp_mode: ModeChoice | None = None
    _sp_mode_target: str | None = None

    def _switch_program_choices(self) -> dict[str, ProgramChoice]:
        coordinators = pointt_coordinators(self._entry, SWITCH_PROGRAMS) or ()
        result: dict[str, ProgramChoice] = {}
        for number, coordinator in enumerate(coordinators, 1):
            data = coordinator.data or {}
            if not any(is_switch_program_path(path) for path in data):
                continue
            readings = coordinator.switch_program_readings()
            language = coordinator.hass.config.language
            for path in sorted(data):
                snapshot = data[path]
                if (
                    not is_switch_program_path(path)
                    or not snapshot.available
                    or snapshot.freshness is not Freshness.FRESH
                ):
                    continue
                program = editable_program(
                    snapshot.resource,
                    readings,
                    program_mode=coordinator.switch_program_mode(path),
                )
                read_only = None
                if program is None:
                    read_only = _read_only_reason(
                        snapshot.resource,
                        readings,
                        coordinator.switch_program_mode(path),
                    )
                    program = (
                        display_program(snapshot.resource)
                        if read_only is not None
                        else None
                    )
                if program is None:
                    continue
                letter = _program_letter(path)
                circuit = circuit_path(path)
                kind = kind_key(path)
                label = grouped_entity_name(
                    coordinator, path, resource_name(path, language=language)
                )
                name = (
                    program_name(readings.get(f"{circuit}/switchPrograms/name{letter}"))
                    if kind == "heating"
                    else None
                )
                if name is not None:
                    label = f"{label} ({name})"
                if len(coordinators) > 1:
                    # The system by the name the user knows.
                    system = installation_name(
                        self.hass,
                        self._entry.entry_id,
                        coordinator.gateway.gateway_id,
                        number,
                    )
                    label = f"{system} / {label}"
                if read_only is not None:
                    hint = "read_only"
                elif kind == "dhw":
                    # P06.7: where the circuit reports its active program.
                    active = readings.get(f"{circuit}/activeSwitchProgram")
                    hint = (
                        "dhw_inactive"
                        if active is not None
                        and isinstance(active.value, str)
                        and active.value != letter
                        else "dhw"
                    )
                elif kind == "heating":
                    active = readings.get(f"{circuit}/activeSwitchProgram")
                    hint = (
                        "inactive"
                        if active is not None
                        and isinstance(active.value, str)
                        and active.value != letter
                        else "active"
                    )
                else:
                    hint = "active"
                result[f"{number}:{path}"] = ProgramChoice(
                    coordinator,
                    snapshot.resource,
                    program,
                    label,
                    hint,
                    labels_key=(
                        f"entity.sensor.{sensor_kind(snapshot.resource).translation_key}"
                        ".state"
                    ),
                    read_only=read_only,
                )
        result.update(self._aircon_program_choices())
        return result

    def _sp_mode_choices(self, text: str = "") -> dict[str, ModeChoice]:
        """P06.6: the heating circuits whose program type may be changed: a
        fresh reading of ``switchProgramMode`` that lists a type of the other
        kind, and programs a device profile does not keep as they are."""
        coordinators = pointt_coordinators(self._entry, SWITCH_PROGRAMS) or ()
        result: dict[str, ModeChoice] = {}
        for number, coordinator in enumerate(coordinators, 1):
            data = coordinator.data or {}
            readings = coordinator.switch_program_readings()
            language = coordinator.hass.config.language
            for path in sorted(data):
                if kind_key(path) != "heating" or not path.endswith("/A"):
                    continue
                mode = coordinator.switch_program_mode(path)
                mode_path = program_mode_path(path)
                targets = mode_change_targets(mode)
                if (
                    mode is None
                    or mode_path is None
                    or not targets
                    or profile_issue(data[path].resource, readings) is not None
                ):
                    continue
                label = grouped_entity_name(
                    coordinator, mode_path, resource_name(mode_path, language=language)
                )
                if len(coordinators) > 1:
                    system = installation_name(
                        self.hass,
                        self._entry.entry_id,
                        coordinator.gateway.gateway_id,
                        number,
                    )
                    label = f"{system} / {label}"
                result[f"mode:{number}:{mode_path}"] = ModeChoice(
                    coordinator,
                    mode,
                    targets,
                    f"{label} ({text})" if text else label,
                    number,
                    circuit_path(path),
                )
        return result

    def _sp_mode_current(self) -> ModeChoice | None:
        """The chosen circuit while its program type is still as shown."""
        choice = self._sp_mode
        if choice is None:
            return None
        current = next(
            (
                item
                for item in self._sp_mode_choices().values()
                if item.coordinator is choice.coordinator
                and item.resource == choice.resource
            ),
            None,
        )
        return None if current is None else choice

    async def _sp_mode_labels(self) -> dict[str, str]:
        """The translated program types."""
        entities = await async_get_translations(
            self.hass, self.hass.config.language, "entity", {DOMAIN}
        )
        prefix = (
            f"component.{DOMAIN}.entity.sensor.heating_circuit_switch_program_mode"
            ".state."
        )
        return {
            value: entities.get(f"{prefix}{value}", value)
            for value in ("level", "levels", "absolute")
        }

    def _aircon_program_choices(self) -> dict[str, ProgramChoice]:
        """The programs of the entry's air conditioners that may be changed."""
        result: dict[str, ProgramChoice] = {}
        language = self.hass.config.language
        for number, coordinator in enumerate(aircons_of(self._entry), 1):
            readings = coordinator.program_readings()
            for path in coordinator.program_paths():
                resource = coordinator.resource(path)
                program = (
                    editable_program(resource, readings)
                    if resource is not None
                    else None
                )
                if resource is None or program is None:
                    continue
                device = installation_name(
                    self.hass,
                    self._entry.entry_id,
                    coordinator.gateway.gateway_id,
                    number,
                )
                label = name_part(language, "name_part_program_aircon", number=path[-1])
                active = coordinator.program_active(path)
                result[f"aircon:{number}:{path}"] = ProgramChoice(
                    coordinator,
                    resource,
                    program,
                    f"{device} / {label}",
                    "aircon_inactive" if active is False else "aircon",
                    labels_key="entity.sensor.aircon_switch_program.state",
                    write=partial(coordinator.async_write_switch_program, resource),
                )
        return result

    def _sp_extra_choices(self) -> dict[str, ProgramChoice]:
        """Programs edited with these steps but chosen elsewhere (RRC hot
        water, TP-19); the RRC dialog provides them."""
        return {}

    def _sp_current(self) -> ProgramChoice | None:
        """The chosen program while it is still shown unchanged."""
        choice = self._sp_choice
        if choice is None or not any(
            current.coordinator is choice.coordinator
            and current.resource == choice.resource
            for current in (
                *self._switch_program_choices().values(),
                *self._sp_extra_choices().values(),
            )
        ):
            return None
        return choice

    async def _sp_labels(self) -> tuple[dict[str, str], dict[str, str]]:
        """The translated weekday and level names of this language."""
        language = self.hass.config.language
        prefix = f"component.{DOMAIN}."
        selectors = await async_get_translations(
            self.hass, language, "selector", {DOMAIN}
        )
        entities = await async_get_translations(self.hass, language, "entity", {DOMAIN})
        translations = {**selectors, **entities}
        days = {
            key: selectors.get(f"{prefix}selector.rrc_weekday.options.{key}", key)
            for key in (_day_key(day) for day in range(len(DAYS)))
        }
        choice = self._sp_choice
        if choice is None:
            return days, {}
        program = choice.program
        shown = {
            *program.levels,
            *(point.level for point in program.points),
            *(point.level for point in self._sp_draft),
        }
        if program.aircon is not None:
            decimal = selectors.get(
                f"{prefix}selector.switch_program_value.options.decimal_sign", "."
            )
            levels = {
                level: self._aircon_label(level, translations, decimal)
                for level in shown
            }
        elif program.numeric or program.mixed:
            off = selectors.get(
                f"{prefix}selector.switch_program_value.options.off", "off"
            )
            # The decimal sign of the language, from its translation file.
            decimal = selectors.get(
                f"{prefix}selector.switch_program_value.options.decimal_sign", "."
            )
            levels = {
                level: translations.get(f"{prefix}{choice.labels_key}.{level}", level)
                if program.mixed and is_level_key(level)
                else off
                if level in ("0.0", "off")
                else _number_label(level, decimal)
                for level in shown
            }
        else:
            levels = {
                level: translations.get(f"{prefix}{choice.labels_key}.{level}", level)
                for level in shown
            }
        return days, levels

    @staticmethod
    def _aircon_label(level: str, translations: dict[str, str], decimal: str) -> str:
        """A setting as text: the translated mode, temperature and fan speed."""
        setting = parse_setting(level)
        if setting is None:
            return level
        prefix = f"component.{DOMAIN}.entity."
        parts = [
            translations.get(
                f"{prefix}sensor.aircon_switch_program.state.{option_key(setting.mode)}",
                setting.mode,
            )
        ]
        if setting.temperature is not None:
            parts.append(_number_label(repr(setting.temperature), decimal))
        if setting.fan is not None:
            parts.append(
                translations.get(
                    f"{prefix}climate.pointt_air_conditioner.state_attributes"
                    f".fan_mode.state.{option_key(setting.fan)}",
                    setting.fan,
                )
            )
        return " · ".join(parts)

    @staticmethod
    def _points_text(
        points: tuple[SwitchPoint, ...],
        levels: dict[str, str],
        *,
        markdown: bool = True,
    ) -> str:
        """The points of a day as text; for a dialog description (Markdown)
        the level names are shown literally (D43: a level may be a raw value
        from the cloud), for a selection label as they are."""
        return (
            ", ".join(
                f"{point.minute // 60:02d}:{point.minute % 60:02d} "
                + (markdown_literal(label) if markdown else label)
                for point in points
                for label in (levels.get(point.level, point.level),)
            )
            or "∅"
        )

    def _sp_placeholders(self, choice: ProgramChoice) -> dict[str, str]:
        program = choice.program
        return {
            # D43: the label holds the program name from the cloud.
            "program": markdown_literal(choice.label),
            "per_day": str(program.max_switch_points_per_day),
            "total": str(program.max_switch_points),
            "raster": str(program.time_raster),
        }

    async def async_step_switch_programs(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choices = self._switch_program_choices()
        if not choices:
            return self.async_abort(
                reason=CLOUD_ACCOUNT_ABORT
                if without_cloud_account(self._entry)
                else "no_switch_programs"
            )
        if user_input is not None:
            if user_input.get("program") == BACK:
                return await self._show_menu("init")
            key = str(user_input.get("program", ""))
            if key.startswith("mode:"):
                # P06.6: change the program type of a heating circuit.
                mode_choice = self._sp_mode_choices().get(key)
                if mode_choice is None:
                    return self.async_abort(reason="switch_program_changed")
                self._sp_mode, self._sp_mode_target = mode_choice, None
                return await self.async_step_switch_program_mode()
            offered = self._sp_offered or choices
            choice = offered.get(str(user_input.get("program", "")))
            if choice is None or not any(
                current.coordinator is choice.coordinator
                and current.resource == choice.resource
                for current in choices.values()
            ):
                return self.async_abort(reason="no_switch_programs")
            self._sp_choice = choice
            self._sp_draft = choice.program.points
            return await self.async_step_switch_program_week()
        self._sp_offered = choices
        shown_only = ""
        if any(choice.read_only is not None for choice in choices.values()):
            shown_only = await self._sp_selector_text(
                "switch_program_list", "read_only"
            )
        modes = self._sp_mode_choices(
            await self._sp_selector_text("switch_program_list", "program_mode")
        )
        return self.async_show_form(
            step_id="switch_programs",
            data_schema=vol.Schema(
                {
                    vol.Required("program"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                BACK_CHOICE,
                                *(
                                    SelectOptionDict(
                                        value=key,
                                        label=(
                                            f"{choice.label} ({shown_only})"
                                            if choice.read_only is not None
                                            else choice.label
                                        ),
                                    )
                                    for key, choice in choices.items()
                                ),
                                *(
                                    SelectOptionDict(value=key, label=choice.label)
                                    for key, choice in modes.items()
                                ),
                            ],
                            mode=SelectSelectorMode.DROPDOWN,
                            translation_key=NAVIGATION,
                        )
                    ),
                }
            ),
        )

    async def async_step_switch_program_week(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice = self._sp_current()
        if choice is None:
            return self.async_abort(reason="switch_program_changed")
        if choice.read_only is not None:
            return await self._sp_read_only_week(choice, user_input)
        errors: dict[str, str] = {}
        if user_input is not None:
            action = user_input.get("action")
            day = next(
                (
                    index
                    for index in range(len(DAYS))
                    if _day_key(index) == user_input.get("day")
                ),
                None,
            )
            if action == "reset" and choice.reset is not None:
                # P07.4: only after its own confirmation.
                return await self.async_step_switch_program_reset_rrc_dhw()
            if action == "review":
                if same_week(
                    choice.program.path, self._sp_draft, choice.program.points
                ):
                    errors["base"] = "switch_program_no_changes"
                else:
                    return await self.async_step_switch_program_confirm()
            elif action in ("edit", "copy"):
                if day is None:
                    errors["day"] = "switch_program_day_required"
                else:
                    self._sp_day = day
                    if action == "edit":
                        return await self.async_step_switch_program_day()
                    return await self.async_step_switch_program_copy()
            else:
                errors["action"] = "switch_program_day_required"
        days, levels = await self._sp_labels()
        changed = {
            day
            for day in range(len(DAYS))
            if not same_points(day_points(self._sp_draft, day), choice.program.day(day))
        }
        week = "\n\n".join(
            f"**{days[_day_key(day)]}{' *' if day in changed else ''}:** "
            + self._points_text(day_points(self._sp_draft, day), levels)
            for day in range(len(DAYS))
        )
        step_id = {
            "dhw": "switch_program_week_dhw",
            "dhw_inactive": "switch_program_week_dhw_inactive",
            "inactive": "switch_program_week_inactive",
            "rrc_dhw": "switch_program_week_rrc_dhw",
            "aircon": "switch_program_week_aircon",
            "aircon_inactive": "switch_program_week_aircon_inactive",
        }.get(choice.hint, "switch_program_week")
        # TP-07: the same week as a read-only view; its value is not used.
        view = ScheduleWeekSelector(
            week_days(
                self._sp_draft,
                labels=levels,
                day_names=days,
                carry_over=choice.program.carry_over,
                mark_empty_days=choice.mark_empty_days,
                changed=frozenset(changed),
            )
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Optional("week_view"): view,
                    vol.Required("action"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                *_ACTIONS,
                                *(("reset",) if choice.reset is not None else ()),
                            ],
                            translation_key="switch_program_action",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Optional("day"): SelectSelector(
                        SelectSelectorConfig(
                            options=[_day_key(day) for day in range(len(DAYS))],
                            translation_key="rrc_weekday",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={**self._sp_placeholders(choice), "week": week},
        )

    async def _sp_read_only_week(
        self, choice: ProgramChoice, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """P06.4: the week of a program that is only shown, with the reason;
        no change is offered, continuing leads back to the list."""
        if user_input is not None:
            self._sp_choice = None
            return await self.async_step_switch_programs()
        days, levels = await self._sp_labels()
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        token = choice.read_only or ""
        reason = selectors.get(
            f"component.{DOMAIN}.selector.switch_program_read_only_reason"
            f".options.{token}",
            token,
        )
        week = "\n\n".join(
            f"**{days[_day_key(day)]}:** "
            + self._points_text(day_points(choice.program.points, day), levels)
            for day in range(len(DAYS))
        )
        view = ScheduleWeekSelector(
            week_days(
                choice.program.points,
                labels=levels,
                day_names=days,
                carry_over=choice.program.carry_over,
            )
        )
        return self.async_show_form(
            step_id="switch_program_week_read_only",
            data_schema=vol.Schema({vol.Optional("week_view"): view}),
            description_placeholders={
                "program": markdown_literal(choice.label),
                "week": week,
                # Own text (or a token), not a reading: no escaping.
                "reason": reason,
            },
        )

    async def async_step_switch_program_week_read_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_mode(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P06.6: choose the new program type of a heating circuit."""
        choice = self._sp_mode_current()
        if choice is None:
            return self.async_abort(reason="switch_program_changed")
        errors: dict[str, str] = {}
        if user_input is not None:
            target = user_input.get("target")
            if isinstance(target, str) and target in choice.targets:
                self._sp_mode_target = target
                return await self.async_step_switch_program_mode_confirm()
            errors["target"] = "switch_program_mode_changed"
        labels = await self._sp_mode_labels()
        current = str(choice.resource.value)
        schema = vol.Schema(
            {
                vol.Required("target"): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=target, label=labels.get(target, target)
                            )
                            for target in choice.targets
                        ],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        if self._with_draft and self._sp_mode_target in choice.targets:
            # Back from its confirmation: the type chosen there.
            schema = self.add_suggested_values_to_schema(
                schema, {"target": self._sp_mode_target}
            )
        return self.async_show_form(
            step_id="switch_program_mode",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "circuit": markdown_literal(choice.label),
                "current": markdown_literal(labels.get(current, current)),
            },
        )

    async def async_step_switch_program_mode_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P06.6: the explicit confirmation, then one write of the type."""
        choice, target = self._sp_mode_current(), self._sp_mode_target
        if choice is None or target is None or target not in choice.targets:
            return self.async_abort(reason="switch_program_changed")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "switch_program_mode_confirm_required"
            else:
                try:
                    await choice.coordinator.async_write_switch_program_mode(
                        choice.resource, target
                    )
                except RateLimited:
                    errors["base"] = "write_rate_limited"
                except AuthenticationError:
                    errors["base"] = "write_authentication_failed"
                except WriteValidationError:
                    # Changed meanwhile or no current reading: nothing sent.
                    errors["base"] = "switch_program_mode_changed"
                except WriteNotConfirmed:
                    errors["base"] = "switch_program_mode_not_confirmed"
                except WriteBusy:
                    errors["base"] = "write_busy"
                except WriteRefused as err:
                    errors["base"] = schedule_refused_key(err)
                except UnexpectedHttpStatus:
                    errors["base"] = "switch_program_rejected"
                except PointTError:
                    errors["base"] = "switch_program_failed"
                else:
                    self._sp_mode = self._sp_mode_target = None
                    return await self._sp_after_mode_change(choice)
        labels = await self._sp_mode_labels()
        current = str(choice.resource.value)
        return self.async_show_form(
            step_id="switch_program_mode_confirm",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            errors=errors,
            description_placeholders={
                "circuit": markdown_literal(choice.label),
                "current": markdown_literal(labels.get(current, current)),
                "target": markdown_literal(labels.get(target, target)),
            },
            last_step=True,
        )

    async def _sp_after_mode_change(self, choice: ModeChoice) -> ConfigFlowResult:
        """After a confirmed change of type: program A of the circuit as the
        gateway now reports it (to change, or only to view with the
        reason), else the list of schedules."""
        program = self._switch_program_choices().get(
            f"{choice.number}:{choice.circuit}/switchPrograms/A"
        )
        if program is None:
            return await self.async_step_switch_programs()
        self._sp_choice = program
        self._sp_draft = program.program.points
        return await self.async_step_switch_program_week()

    async def async_step_switch_program_week_inactive(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_week_dhw(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_week_dhw_inactive(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_week_rrc_dhw(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_week_aircon(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_reset_rrc_dhw(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """P07.4: reset the RRC hot water week to the controller's default
        program after an explicit confirmation; a draft is discarded."""
        choice = self._sp_current()
        if choice is None or choice.reset is None:
            return self.async_abort(reason="switch_program_changed")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get("confirm") is not True:
                errors["confirm"] = "switch_program_reset_confirm_required"
            else:
                try:
                    changed = await choice.reset()
                except RateLimited:
                    errors["base"] = "write_rate_limited"
                except AuthenticationError:
                    errors["base"] = "write_authentication_failed"
                except WriteValidationError as err:
                    errors["base"] = _refusal_error(err)
                except WriteNotConfirmed:
                    errors["base"] = "rrc_not_confirmed"
                except WriteBusy:
                    errors["base"] = "write_busy"
                except WriteRefused as err:
                    errors["base"] = schedule_refused_key(err)
                except UnexpectedHttpStatus:
                    errors["base"] = "switch_program_rejected"
                except PointTError:
                    errors["base"] = "switch_program_failed"
                else:
                    self._sp_choice = None
                    self._sp_draft = ()
                    return await self.async_return_to_menu(
                        "init",
                        "rrc_dhw_program_reset"
                        if changed
                        else "rrc_dhw_program_unchanged",
                        {"program": markdown_literal(choice.label)},
                    )
        return self.async_show_form(
            step_id="switch_program_reset_rrc_dhw",
            data_schema=vol.Schema(
                {vol.Required("confirm", default=False): BooleanSelector()}
            ),
            errors=errors,
            description_placeholders={"program": markdown_literal(choice.label)},
            last_step=True,
        )

    async def async_step_switch_program_week_aircon_inactive(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_week(user_input)

    async def async_step_switch_program_day(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice, day = self._sp_current(), self._sp_day
        if choice is None or choice.read_only is not None or day is None:
            return self.async_abort(reason="switch_program_changed")
        points = day_points(self._sp_draft, day)
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = user_input.get("point")
            if selected == "done":
                return await self.async_step_switch_program_week()
            # The limits count for the week as written (P06.5).
            written, _merged = normalize_week(choice.program.path, self._sp_draft)
            if selected == "add":
                if (
                    len(day_points(written, day))
                    >= choice.program.max_switch_points_per_day
                ):
                    errors["base"] = "switch_program_too_many_per_day"
                elif len(written) >= choice.program.max_switch_points:
                    errors["base"] = "switch_program_too_many_in_all"
                else:
                    self._sp_point = None
                    self._sp_number_entry = False
                    return await self.async_step_switch_program_point()
            elif isinstance(selected, str) and selected.isdecimal():
                index = int(selected)
                if index < len(points):
                    self._sp_point = index
                    # A mixed program's temperature is changed as one.
                    self._sp_number_entry = choice.program.mixed and not is_level_key(
                        points[index].level
                    )
                    return await self.async_step_switch_program_point()
                errors["base"] = "switch_program_changed"
            else:
                errors["base"] = "switch_program_changed"
        days, levels = await self._sp_labels()
        options = [
            SelectOptionDict(
                value=str(index),
                label=self._points_text((point,), levels, markdown=False),
            )
            for index, point in enumerate(points)
        ]
        options += [
            SelectOptionDict(value="add", label="+"),
            SelectOptionDict(value="done", label="←"),
        ]
        return self.async_show_form(
            step_id="switch_program_day",
            data_schema=vol.Schema(
                {
                    vol.Required("point"): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            translation_key="switch_program_point",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                **self._sp_placeholders(choice),
                "day": days[_day_key(day)],
                "points": self._points_text(points, levels),
            },
        )

    async def async_step_switch_program_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice, day = self._sp_current(), self._sp_day
        if choice is None or choice.read_only is not None or day is None:
            return self.async_abort(reason="switch_program_changed")
        points = day_points(self._sp_draft, day)
        index = self._sp_point
        if index is not None and index >= len(points):
            return self.async_abort(reason="switch_program_changed")
        original = points[index] if index is not None else None
        program = choice.program
        number_form = program.numeric or (program.mixed and self._sp_number_entry)
        errors: dict[str, str] = {}
        suggested = user_input
        if (
            user_input is not None
            and program.mixed
            and not number_form
            and user_input.get("delete") is not True
            and user_input.get("level") == TEMPERATURE_CHOICE
        ):
            # P06.5: on to the temperature of this point, keeping the time.
            time = user_input.get("time")
            if isinstance(time, str) and _TIME.fullmatch(time):
                self._sp_number_entry = number_form = True
                suggested, user_input = {"time": time}, None
            else:
                errors["time"] = "switch_program_time"
                user_input = None
        if user_input is not None:
            others = [
                point for position, point in enumerate(points) if position != index
            ]
            if index is not None and user_input.get("delete") is True:
                candidate = replace_day(self._sp_draft, day, others)
                issue = week_issue(candidate, program)
                if issue is None:
                    self._sp_draft = candidate
                    return await self.async_step_switch_program_day()
                errors["base"] = _ISSUE_ERRORS.get(issue, "switch_program_invalid")
            else:
                time = user_input.get("time")
                match = _TIME.fullmatch(time) if isinstance(time, str) else None
                level = self._sp_entered_level(program, user_input, number=number_form)
                if match is None:
                    errors["time"] = "switch_program_time"
                elif level is None or value_issue(level, program) is not None:
                    if program.aircon is not None:
                        errors["base"] = "switch_program_aircon_setting"
                    elif number_form:
                        errors["value"] = "switch_program_value"
                    else:
                        errors["level"] = "switch_program_level"
                else:
                    minute = int(match[1]) * 60 + int(match[2])
                    candidate = replace_day(
                        self._sp_draft,
                        day,
                        [*others, SwitchPoint(day, minute, str(level))],
                    )
                    issue = week_issue(candidate, program)
                    if issue is None:
                        self._sp_draft = candidate
                        return await self.async_step_switch_program_day()
                    error = _ISSUE_ERRORS.get(issue, "switch_program_invalid")
                    errors["time" if error == "switch_program_time" else "base"] = error
        days, levels = await self._sp_labels()
        time_selector = TextSelector(TextSelectorConfig(type=TextSelectorType.TIME))
        fields: dict[Any, Any] = {}
        if original is None:
            fields[vol.Required("time")] = time_selector
        else:
            fields[
                vol.Required(
                    "time",
                    default=f"{original.minute // 60:02d}:{original.minute % 60:02d}",
                )
            ] = time_selector
        if program.aircon is not None:
            fields.update(
                self._sp_aircon_fields(
                    program.aircon, original, await self._sp_aircon_labels()
                )
            )
        elif number_form:
            fields.update(self._sp_number_fields(program, original))
        else:
            level_options = [
                SelectOptionDict(value=level, label=levels.get(level, level))
                for level in program.levels
            ]
            if program.mixed:
                level_options.append(
                    SelectOptionDict(
                        value=TEMPERATURE_CHOICE,
                        label=await self._sp_selector_text(
                            "switch_program_value", "temperature"
                        ),
                    )
                )
            level_selector = SelectSelector(
                SelectSelectorConfig(
                    options=level_options,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
            if original is None or not is_level_key(original.level):
                fields[vol.Required("level")] = level_selector
            else:
                fields[vol.Required("level", default=original.level)] = level_selector
        if original is not None:
            fields[vol.Optional("delete", default=False)] = BooleanSelector()
        schema = vol.Schema(fields)
        return self.async_show_form(
            step_id=(
                "switch_program_point_aircon"
                if program.aircon is not None
                else "switch_program_point_value"
                if number_form
                else "switch_program_point"
            ),
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={
                **self._sp_placeholders(choice),
                **self._sp_range_placeholders(program),
                **(
                    {
                        "settings": self._sp_aircon_settings(
                            program.aircon, await self._sp_aircon_labels()
                        )
                    }
                    if program.aircon is not None
                    else {}
                ),
                "day": days[_day_key(day)],
            },
        )

    async def async_step_switch_program_point_value(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_point(user_input)

    async def async_step_switch_program_point_aircon(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_point(user_input)

    async def _sp_aircon_labels(self) -> dict[str, str]:
        """The translated mode and fan speed names (``mode.<token>``,
        ``fan.<token>``) and the decimal sign (``decimal``)."""
        language = self.hass.config.language
        prefix = f"component.{DOMAIN}."
        entities = await async_get_translations(self.hass, language, "entity", {DOMAIN})
        selectors = await async_get_translations(
            self.hass, language, "selector", {DOMAIN}
        )
        labels = {
            "decimal": selectors.get(
                f"{prefix}selector.switch_program_value.options.decimal_sign", "."
            )
        }
        for token in (OFF, "auto", "cool", "heat", "dry", "fanOnly"):
            labels[f"mode.{token}"] = entities.get(
                f"{prefix}entity.sensor.aircon_switch_program.state.{option_key(token)}",
                token,
            )
        for token in ("auto", "quiet", "low", "mid", "high", "turbo"):
            labels[f"fan.{token}"] = entities.get(
                f"{prefix}entity.climate.pointt_air_conditioner.state_attributes"
                f".fan_mode.state.{option_key(token)}",
                token,
            )
        return labels

    @staticmethod
    def _sp_aircon_settings(rules: AirconRules, labels: dict[str, str]) -> str:
        """The modes with their temperature ranges and fan speeds, as text."""
        decimal = labels.get("decimal", ".")
        lines: list[str] = []
        for mode in rules.offered:
            rule = rules.modes.get(mode)
            text = labels.get(f"mode.{mode}", mode)
            details: list[str] = []
            if rule is not None and rule.minimum is not None:
                assert rule.maximum is not None and rule.step is not None
                low = f"{rule.minimum:g}".replace(".", decimal)
                high = f"{rule.maximum:g}".replace(".", decimal)
                step = f"{rule.step:g}".replace(".", decimal)
                details.append(f"{low}-{high} °C ({step})")
            if rule is not None and rule.fans:
                details.append(
                    ", ".join(labels.get(f"fan.{fan}", fan) for fan in rule.fans)
                )
            lines.append(f"- {text}" + (f": {'; '.join(details)}" if details else ""))
        return "\n".join(lines)

    @staticmethod
    def _sp_aircon_fields(
        rules: AirconRules, original: SwitchPoint | None, labels: dict[str, str]
    ) -> dict[Any, Any]:
        """The mode, a temperature (where a mode has a range) and a fan speed
        (where a mode lists them)."""
        setting: Setting | None = (
            parse_setting(original.level) if original is not None else None
        )
        fields: dict[Any, Any] = {}
        mode_selector = SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=mode, label=labels.get(f"mode.{mode}", mode))
                    for mode in rules.offered
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
        if setting is None:
            fields[vol.Required("mode")] = mode_selector
        else:
            fields[vol.Required("mode", default=setting.mode)] = mode_selector
        ranged = [rule for rule in rules.modes.values() if rule.minimum is not None]
        if ranged:
            minimum = min(rule.minimum for rule in ranged if rule.minimum is not None)
            maximum = max(rule.maximum for rule in ranged if rule.maximum is not None)
            step = min(rule.step for rule in ranged if rule.step is not None)
            number = NumberSelector(
                NumberSelectorConfig(
                    min=minimum,
                    max=maximum,
                    step=step,
                    unit_of_measurement="°C",
                    mode=NumberSelectorMode.BOX,
                )
            )
            if setting is not None and setting.temperature is not None:
                fields[vol.Optional("value", default=setting.temperature)] = number
            else:
                fields[vol.Optional("value")] = number
        fans = tuple(
            dict.fromkeys(fan for rule in rules.modes.values() for fan in rule.fans)
        )
        if fans:
            fan_selector = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=fan, label=labels.get(f"fan.{fan}", fan))
                        for fan in fans
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
            if setting is not None and setting.fan is not None:
                fields[vol.Optional("fan", default=setting.fan)] = fan_selector
            else:
                fields[vol.Optional("fan")] = fan_selector
        return fields

    async def _sp_selector_text(self, selector: str, option: str) -> str:
        """One option text of a selector of this integration, in the
        language of Home Assistant (the option key as fallback)."""
        selectors = await async_get_translations(
            self.hass, self.hass.config.language, "selector", {DOMAIN}
        )
        return selectors.get(
            f"component.{DOMAIN}.selector.{selector}.options.{option}", option
        )

    @staticmethod
    def _sp_range_placeholders(program: EditableProgram) -> dict[str, str]:
        if not program.numeric and not program.mixed:
            return {}
        return {
            "minimum": f"{program.minimum:g}",
            "maximum": f"{program.maximum:g}",
            "step": f"{program.step:g}",
        }

    @staticmethod
    def _sp_number_fields(
        program: EditableProgram, original: SwitchPoint | None
    ) -> dict[Any, Any]:
        """A number field for a temperature, and "off" where it is offered."""
        assert program.minimum is not None and program.maximum is not None
        assert program.step is not None
        number = NumberSelector(
            NumberSelectorConfig(
                min=program.minimum,
                max=program.maximum,
                step=program.step,
                unit_of_measurement="°C",
                mode=NumberSelectorMode.BOX,
            )
        )
        fields: dict[Any, Any] = {}
        value: float | None = None
        if original is not None and original.level != program.off_value:
            try:
                value = float(original.level)
            except ValueError:
                value = None
        if value is None:
            fields[vol.Optional("value")] = number
        else:
            fields[vol.Optional("value", default=value)] = number
        if program.off_value is not None:
            switched_off = original is not None and original.level == program.off_value
            fields[vol.Optional("off", default=switched_off)] = BooleanSelector()
        return fields

    @staticmethod
    def _sp_entered_level(
        program: EditableProgram, user_input: dict[str, Any], *, number: bool = False
    ) -> str | None:
        """The setpoint text of the entered level or number, or ``None``.

        For an air conditioner the temperature and the fan speed count only
        where the chosen mode has them (a field left from another mode is
        ignored); ``off`` carries neither.
        """
        if program.aircon is not None:
            mode = user_input.get("mode")
            rule = program.aircon.modes.get(mode) if isinstance(mode, str) else None
            if mode == OFF:
                return OFF
            if rule is None:
                return None
            value = user_input.get("value") if rule.minimum is not None else None
            fan = user_input.get("fan") if rule.fans else None
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int | float)
            ):
                return None
            # Not rounded: an entry off the step is refused, never corrected.
            parts = [rule.mode]
            if value is not None:
                parts.append(repr(float(value)))
            if isinstance(fan, str):
                parts.append(fan)
            return canonical_setting(" ".join(parts))
        if not program.numeric and not number:
            level = user_input.get("level")
            return level if isinstance(level, str) else None
        if program.off_value is not None and user_input.get("off") is True:
            return program.off_value
        return setpoint_text(program, user_input.get("value"))

    async def async_step_switch_program_copy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice, day = self._sp_current(), self._sp_day
        if choice is None or choice.read_only is not None or day is None:
            return self.async_abort(reason="switch_program_changed")
        errors: dict[str, str] = {}
        targets = [index for index in range(len(DAYS)) if index != day]
        if user_input is not None:
            selected = user_input.get("days")
            chosen = [
                index
                for index in targets
                if isinstance(selected, list) and _day_key(index) in selected
            ]
            if not chosen:
                errors["days"] = "switch_program_day_required"
            else:
                candidate = copy_day(self._sp_draft, day, chosen)
                issue = week_issue(candidate, choice.program)
                if issue is None:
                    self._sp_draft = candidate
                    return await self.async_step_switch_program_week()
                errors["base"] = _ISSUE_ERRORS.get(issue, "switch_program_invalid")
        days, levels = await self._sp_labels()
        return self.async_show_form(
            step_id="switch_program_copy",
            data_schema=vol.Schema(
                {
                    vol.Required("days"): SelectSelector(
                        SelectSelectorConfig(
                            options=[_day_key(index) for index in targets],
                            translation_key="rrc_weekday",
                            multiple=True,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                **self._sp_placeholders(choice),
                "day": days[_day_key(day)],
                "points": self._points_text(day_points(self._sp_draft, day), levels),
            },
        )

    async def _sp_changes(self, choice: ProgramChoice) -> tuple[str, str]:
        """The changed days before and after, as text for the dialog."""
        days, levels = await self._sp_labels()
        before: list[str] = []
        after: list[str] = []
        # P06.5: "after" shows the week as it is written.
        written, _merged = normalize_week(choice.program.path, self._sp_draft)
        for day in range(len(DAYS)):
            old = choice.program.day(day)
            new = day_points(written, day)
            if same_points(old, new):
                continue
            label = days[_day_key(day)]
            before.append(f"**{label}:** {self._points_text(old, levels)}")
            after.append(f"**{label}:** {self._points_text(new, levels)}")
        return "\n\n".join(before), "\n\n".join(after)

    async def _sp_save_notes(self, choice: ProgramChoice) -> str:
        """P06.5: what saving changes beyond the draft, as text: points
        merged, repeated points cleaned up, levels and temperatures mixed."""
        _written, merged = normalize_week(choice.program.path, self._sp_draft)
        notes = assess_switch_program(choice.resource).notes
        tokens = [
            *(["merged"] if merged else []),
            *(
                ["duplicates"]
                if {"duplicate_switch_point", "duplicate_switch_point_same"}
                & set(notes)
                else []
            ),
            *(["mixed"] if choice.program.mixed else []),
        ]
        texts = [
            (await self._sp_selector_text("switch_program_save_note", token)).replace(
                "{count}", str(merged)
            )
            for token in tokens
        ]
        return "\n\n".join(f"- {text}" for text in texts)

    async def async_step_switch_program_confirm_notes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self.async_step_switch_program_confirm(user_input)

    async def async_step_switch_program_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        choice = self._sp_current()
        if choice is None or choice.read_only is not None:
            return self.async_abort(reason="switch_program_changed")
        before, after = await self._sp_changes(choice)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                if choice.write is not None:
                    await choice.write(self._sp_draft)
                else:
                    await choice.coordinator.async_write_switch_program(
                        choice.resource, self._sp_draft
                    )
            except RateLimited:
                errors["base"] = "write_rate_limited"
            except AuthenticationError:
                errors["base"] = "write_authentication_failed"
            except WriteValidationError as err:
                errors["base"] = _refusal_error(err)
            except WriteNotConfirmed:
                errors["base"] = "switch_program_not_confirmed"
            except WriteBusy:
                errors["base"] = "write_busy"
            except WriteRefused as err:
                errors["base"] = schedule_refused_key(err)
            except UnexpectedHttpStatus:
                errors["base"] = "switch_program_rejected"
            except PointTError:
                errors["base"] = "switch_program_failed"
            else:
                self._sp_choice = None
                # Back to the main menu, with the saved program and the
                # previous switch points as its note.
                return await self.async_return_to_menu(
                    "init",
                    "switch_program_saved",
                    {
                        # D43: the label holds the program name from the cloud.
                        "program": markdown_literal(choice.label),
                        "before": before,
                    },
                )
        notes = await self._sp_save_notes(choice)
        return self.async_show_form(
            # P06.5: with notes, the step that shows them before saving.
            step_id="switch_program_confirm_notes"
            if notes
            else "switch_program_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                **self._sp_placeholders(choice),
                "before": before,
                "after": after,
                **({"notes": notes} if notes else {}),
            },
            last_step=True,
        )
