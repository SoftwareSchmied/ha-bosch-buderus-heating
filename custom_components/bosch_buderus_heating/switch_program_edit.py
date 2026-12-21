"""Z2: rules for changing a PointT weekly switch program (pure, no HA).

A program is always written as the whole week of ``{"dayOfWeek",
"setpoint", "time"}`` points: a raw JSON array, or for the WDDW2 hot water
program the object ``{"switchPoints": [...]}`` (``switch_programs.KINDS``).
Every rule here runs before anything is sent; the gateway's own reaction to
a program it does not like is unknown, so nothing is left for it to judge.

The rules follow what the gateway reports: the time raster, the points per
day and in all, the levels of the circuit (``temperatureLevels``, the cooling
level ``on``, the ventilation levels) or the range and step of an absolute
program. No fallback values are assumed: without a
reported limit, level set or range a program is shown, never changed.

A heating circuit program is changed only with a current reading of its
program type (``switchProgramMode``) that matches its points: a level
program as ``level``/``levels``, an absolute program as ``absolute``. A
program that mixes levels and temperatures (P06.5) needs a known type of
either kind that does not change until the write. The write reads it again
right before sending. A program the gateway reports as not used
(``used: false``) is not offered either. The program type itself is written
only by its own confirmed step (P06.6, ``switch_program_mode``).

When a heating or hot water week is written, it is normalized first, like
the app (P06.5, ``normalize_week``): sorted, a switch point with the same
value as the one before is left out, and when the first and the last point
of the week have the same value, the first one is left out. The limits
count for the normalized week.

S-06: a heating circuit whose program type reads empty or unknown has a
level program, like the app; S-09: an empty program of a circuit in
``absolute`` mode is changed as an absolute program.

R-06: the hot water program of a CAN system is written like the app: two
points a day (start and end of one segment), a day as read stays as read,
no normalization, only the level names it already uses (expected, untested).

An air conditioner's program (``aircon_program_rules``) is changed only with
a readable program configuration: its modes, temperature ranges and fan
speeds, and the limits of the program. The WDDW2 hot water program is
changed only while the unit is switched on, runs in schedule mode and has a
time zone (``wddw2_lock``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from . import aircon_program_rules
from .aircon_program_rules import AirconRules
from .legacy_holidays import SYSTEM_INFO_PATH, icom_components
from .pointt.models import JsonValue, Resource
from .start_counters import value_shape
from .switch_programs import (
    DAYS,
    MAX_SWITCH_POINTS,
    MINUTES_PER_DAY,
    SwitchPoint,
    SwitchProgramAssessment,
    ValueType,
    assess_switch_program,
    canonical_number,
    is_dhw_switch_program_path,
    is_level_key,
    is_switch_program_path,
    merge_repeated_levels,
    program_circuit,
    program_kind,
    segment_day,
)
from .ventilation_controls import VENTILATION_READ_ONLY, read_only_ventilation
from .write_policies import ControlContext


class ProgramReadings(dict[str, Resource]):
    """The readings of a gateway together with its write context.

    P17.6: the device family and the bus of the context decide some
    profile rules of a program (for example a read-only ventilation). A plain
    mapping has no context; then those rules do not apply.
    """

    __slots__ = ("control_context",)

    def __init__(
        self,
        readings: Mapping[str, Resource],
        control_context: ControlContext | None = None,
    ) -> None:
        super().__init__(readings)
        self.control_context = control_context


def _context_of(resources: Mapping[str, Resource]) -> ControlContext | None:
    context = getattr(resources, "control_context", None)
    return context if isinstance(context, ControlContext) else None


# The levels a heating circuit program may use; another level only where the
# program already uses it and the circuit lists it.
HEATING_LEVELS = frozenset({"eco", "comfort2"})
# The hot water levels a program may use where the circuit lists them.
DHW_LEVELS = frozenset({"off", "low", "eco", "eco_plus", "comfort", "high"})
# The cooling program: ``off`` is always available, ``on`` needs the circuit's
# cooling level ``on``.
COOLING_LEVELS = frozenset({"on", "off"})
# The known ventilation levels, as the endings of the references of
# ``ventilationLevels``.
VENTILATION_LEVELS = ("min", "red", "nom", "max", "dem", "off")
# The program types whose setpoints are level keys.
LEVEL_MODES = frozenset({"level", "levels"})
ABSOLUTE_MODES = frozenset({"absolute"})
# The program kinds whose weeks are normalized when written (P06.5).
NORMALIZED_KINDS = frozenset({"heating", "dhw"})
# R-06: the hot water program of a CAN system, written like the app (two
# points a day, one segment, no normalization; expected, untested).
SEGMENT_KIND = "legacy_bus_dhw"
# A day of it as it runs holds at most three points (00:00, start, end).
SEGMENT_POINTS_PER_DAY = 3
# The setpoint "off" of an absolute program: always offered in a heating
# circuit's program (P06.3, like the app), elsewhere only where the reading
# has it.
ABSOLUTE_OFF = "0.0"
_LEVEL_LEAF = re.compile(
    r"^(?P<circuit>/[^/]+/[^/]+)/temperatureLevels/(?P<key>[^/]+)$"
)
_WDDW2_RANGE = ("/dhwCircuits/dhw1/manualSetpoint", "/dhwCircuits/dhw1/manualsetpoint")
# What must hold before the WDDW2 program can be changed.
WDDW2_APPLIANCE = "/system/appliance/enabled"
WDDW2_OPERATION_MODE = "/dhwCircuits/dhw1/operationMode"
WDDW2_TIME_ZONE = "/gateway/tzInfo/timeZone"


def circuit_path(path: str) -> str:
    """The circuit of a program path, e.g. ``/heatingCircuits/hc1``."""
    return program_circuit(path) or path.rsplit("/switchPrograms/", 1)[0]


def kind_key(path: str) -> str | None:
    kind = program_kind(path)
    return None if kind is None else kind.key


def program_mode_path(path: str) -> str | None:
    """The program type of a heating circuit program; ``None`` otherwise."""
    if kind_key(path) != "heating":
        return None
    return f"{circuit_path(path)}/switchProgramMode"


def program_mode_issue(
    path: str, program_mode: Resource | None, value_type: ValueType | None = "level"
) -> str | None:
    """Why the program type of a current reading refuses a change, or ``None``.

    S-06: a reading with an empty or unknown text (or no value) counts as a
    level program, like the app; without a current reading, or with a value
    of another shape, the program type is unknown and nothing is changed.
    """
    if program_mode is None or program_mode.path != program_mode_path(path):
        return "program_mode_unknown"
    if program_mode.has_value and not isinstance(program_mode.value, str | None):
        # A value of another shape (a list, an object) is no type at all.
        return "program_mode_unknown"
    value = mode_text(path, program_mode)
    if value_type == "mixed":
        # P06.5: any known type; that it stays the same is checked on write.
        return None if value in LEVEL_MODES | ABSOLUTE_MODES else "program_mode_unknown"
    if value_type == "absolute":
        return None if value in ABSOLUTE_MODES else "program_mode_not_absolute"
    return "not_level_program" if value in ABSOLUTE_MODES else None


def mode_text(path: str, program_mode: Resource | None) -> str | None:
    """The text of a current reading of the program type of ``path``, if
    any; a value of another shape (a list, an object) names no type."""
    if program_mode is None or program_mode.path != program_mode_path(path):
        return None
    value = program_mode.value if program_mode.has_value else None
    return value if isinstance(value, str) else None


# P06.6: the kind of program a type stands for; a change of type goes to
# the other kind.
_MODE_KINDS = {"level": "level", "levels": "level", "absolute": "absolute"}


def mode_change_targets(mode: Resource | None) -> tuple[str, ...]:
    """P06.6: the program types a heating circuit's type may be changed to.

    Only with a reading of ``switchProgramMode`` that the gateway reports as
    writable, with valid flags and with ``allowedValues`` holding the current
    type and at least one known type of the other kind (temperature levels
    or temperatures); otherwise none. Never a value it does not list.
    """
    if (
        mode is None
        or not mode.has_value
        or not isinstance(mode.value, str)
        or mode.value not in _MODE_KINDS
    ):
        return ()
    metadata = mode.metadata
    if (
        not metadata.writable
        or not metadata.availability_flags_valid
        or metadata.available is False
        or metadata.used is False
        or mode.value not in metadata.allowed_values
    ):
        return ()
    current = _MODE_KINDS[mode.value]
    return tuple(
        value
        for value in dict.fromkeys(metadata.allowed_values)
        if isinstance(value, str)
        and value in _MODE_KINDS
        and _MODE_KINDS[value] != current
    )


def contract_of(path: str) -> str:
    """The counter bucket of a program write: the program kind."""
    return kind_key(path) or "heating"


@dataclass(frozen=True, slots=True)
class NumericRules:
    """What a number of a numeric program must satisfy."""

    minimum: float
    maximum: float
    step: float
    # The setpoint that switches off ("0.0", "off"), if it may be used.
    off_value: str | None
    numbers_as_text: bool
    # Whole degrees (WDDW2) instead of decimals.
    degrees: bool


@dataclass(frozen=True, slots=True)
class EditableProgram:
    """A program as shown for editing: its points, limits and setpoints."""

    path: str
    points: tuple[SwitchPoint, ...]
    max_switch_points: int
    max_switch_points_per_day: int
    time_raster: int
    levels: tuple[str, ...]
    kind: str = "heating"
    value_type: ValueType = "level"
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    # The setpoint that switches off ("0.0", "off"), if it may be used.
    off_value: str | None = None
    # Numbers are written as text (True) or as JSON numbers (False).
    numbers_as_text: bool | None = True
    # "array", "object" (WDDW2) or "value" (RRC hot water week).
    body: str = "array"
    carry_over: bool = True
    # Days that must keep at least one point (an RRC day as read).
    keep_days: frozenset[int] = frozenset()
    # The modes, ranges and fan speeds of an air conditioner's program.
    aircon: AirconRules | None = None
    # R-06: the points of a CAN hot water program as read (two a day).
    raw_points: tuple[SwitchPoint, ...] = ()

    @property
    def segments(self) -> bool:
        """R-06: one segment a day (the hot water program of a CAN system)."""
        return self.kind == SEGMENT_KIND

    def day(self, day: int) -> tuple[SwitchPoint, ...]:
        return day_points(self.points, day)

    @property
    def numeric(self) -> bool:
        """A temperature program (a number per point)."""
        return self.value_type in ("absolute", "degrees")

    @property
    def mixed(self) -> bool:
        """P06.5: levels and temperatures in one heating program."""
        return self.value_type == "mixed"


def day_points(points: Iterable[SwitchPoint], day: int) -> tuple[SwitchPoint, ...]:
    """The points of one weekday (Mo = 0), sorted by time."""
    return tuple(sorted((point for point in points if point.day == day), key=_minute))


def _minute(point: SwitchPoint) -> int:
    return point.minute


def sorted_points(points: Iterable[SwitchPoint]) -> tuple[SwitchPoint, ...]:
    return tuple(sorted(points, key=lambda point: (point.day, point.minute)))


def allowed_levels(
    path: str,
    assessment: SwitchProgramAssessment,
    resources: Mapping[str, Resource],
) -> tuple[str, ...]:
    """The levels a change of this program may use (never guessed).

    ``resources`` are the readings and discovered resources of the gateway;
    a level counts as listed when ``{circuit}/temperatureLevels/<key>`` is
    among them. A heating circuit has ``eco`` and ``comfort2``, cut to the
    listed ones as soon as the circuit lists any level (P06.2, like the
    app); a hot water circuit the listed keys of the known hot water levels.
    A level the program uses already stays usable only when the circuit
    lists it. A
    cooling program has ``off`` and, with a readable cooling level ``on``,
    ``on``; a ventilation program the known levels its unit lists. An
    absolute program has numbers instead of levels: none; a mixed one
    (P06.5) the levels of a heating program.
    """
    if assessment.value_type not in (None, "level", "mixed"):
        return ()
    circuit = circuit_path(path)
    kind = kind_key(path)
    used = frozenset(level for level in assessment.levels if is_level_key(level))
    if kind == SEGMENT_KIND:
        # R-06: the level names as read, never another one.
        allowed = used
    elif kind == "cooling":
        allowed = (
            COOLING_LEVELS
            if _readable_number(
                resources.get(f"{circuit}/cooling/temperatureLevels/on")
            )
            else frozenset()
        )
    elif kind == "ventilation":
        allowed = frozenset(
            ventilation_levels(resources.get(f"{circuit}/ventilationLevels"))
        )
    else:
        listed = frozenset(
            match["key"]
            for item in resources
            if (match := _LEVEL_LEAF.fullmatch(item)) is not None
            and match["circuit"] == circuit
        )
        allowed = (
            (DHW_LEVELS & listed) | (used & listed)
            if is_dhw_switch_program_path(path)
            else (HEATING_LEVELS | used) & listed
            if listed
            # A circuit that lists no level keeps the usual two.
            else HEATING_LEVELS
        )
    ordered = [level for level in assessment.levels if level in allowed]
    ordered += sorted(allowed - set(ordered))
    return tuple(ordered)


def ventilation_levels(resource: Resource | None) -> tuple[str, ...]:
    """The known ventilation levels a unit lists as references (usual order).

    An unknown ending is never offered; an empty list offers nothing.
    """
    if resource is None or not resource.references:
        return ()
    endings = {
        reference.path.rsplit("/", 1)[-1]
        for reference in resource.references
        if reference.path.startswith(f"{resource.path}/")
    }
    return tuple(level for level in VENTILATION_LEVELS if level in endings)


def _readable_number(resource: Resource | None) -> bool:
    if resource is None or not resource.has_value:
        return False
    value = resource.value
    return (
        not isinstance(value, bool)
        and isinstance(value, int | float)
        and math.isfinite(value)
        and resource.metadata.available is not False
    )


def wddw2_range(resources: Mapping[str, Resource]) -> tuple[float, float] | None:
    """The whole-degree range of the WDDW2 program from ``manualSetpoint``."""
    for path in _WDDW2_RANGE:
        resource = resources.get(path)
        if resource is None:
            continue
        low, high = resource.metadata.minimum, resource.metadata.maximum
        if (
            low is not None
            and high is not None
            and math.isfinite(low)
            and math.isfinite(high)
            and low < high
        ):
            return float(low), float(high)
    return None


def _text(resources: Mapping[str, Resource], path: str) -> str | None:
    resource = resources.get(path)
    if resource is None or not resource.has_value:
        return None
    return resource.value if isinstance(resource.value, str) else None


def wddw2_lock(resources: Mapping[str, Resource]) -> str | None:
    """Why the WDDW2 water heater's program cannot be changed now, or
    ``None``: the unit must be switched on,
    run in schedule mode and have a time zone. Without a reading of one of
    them the program is shown, never changed."""
    if _text(resources, WDDW2_APPLIANCE) != "on":
        return "unit_switched_off"
    if _text(resources, WDDW2_OPERATION_MODE) != "scheduling":
        return "not_schedule_mode"
    zone = _text(resources, WDDW2_TIME_ZONE)
    if zone is None or not zone.strip():
        return "time_zone_undefined"
    return None


def profile_issue(resource: Resource, resources: Mapping[str, Resource]) -> str | None:
    """A device profile that does not allow changing this program, or None.

    Checked before every other rule of ``edit_issue``; the token is the
    reason shown. The rules of a controller or a gateway family go here and
    read their evidence from ``resources``.
    """
    kind = program_kind(resource.path)
    if (
        kind is not None
        and kind.key == "heating"
        and icom_components(resources.get(SYSTEM_INFO_PATH)).hmi800_hp_light
    ):
        # P08.9 (U-19 q1, expected, untested): the heating circuit's week
        # program is kept with an HMI800 HP Light; hot water stays.
        return "hmi800_hp_light_profile"
    if (
        kind is not None
        and kind.key == "ventilation"
        and (context := _context_of(resources)) is not None
        and read_only_ventilation(context.family, context.bus)
    ):
        # P17.6: the ventilation of an iCom gateway or a ModBus bus is read
        # only; its program is shown, not edited.
        return VENTILATION_READ_ONLY
    return None


def edit_issue(
    resource: Resource | None,
    resources: Mapping[str, Resource],
    *,
    program_mode: Resource | None = None,
) -> str | None:
    """Why a program cannot be changed here, as a stable token, or ``None``.

    ``program_mode`` is the current reading of the heating circuit's
    ``switchProgramMode``. A level program of a circuit that reports one
    (its path is among ``resources``) needs it; an absolute program always
    needs it. Without a current reading the program is not offered
    (``program_mode_unknown``).
    """
    if resource is None or not is_switch_program_path(resource.path):
        return "not_switch_program"
    if (locked := profile_issue(resource, resources)) is not None:
        # A device profile that keeps this program as it is comes first.
        return locked
    assessment = assess_switch_program(
        resource, program_mode=mode_text(resource.path, program_mode)
    )
    if not assessment.supported:
        return assessment.reason or "unsupported"
    if assessment.read_only is not None:
        # Shown in a form that a change would not write back.
        return assessment.read_only
    metadata = resource.metadata
    if not metadata.writable:
        return "not_writable"
    if not metadata.availability_flags_valid:
        return "invalid_flags"
    if metadata.available is False:
        return "unavailable"
    if metadata.used is False:
        # Consistent with the write, which refuses such a program.
        return "not_used"
    if (
        kind_key(resource.path) == "wddw2"
        and (lock := wddw2_lock(resources)) is not None
    ):
        return lock
    mode_path = program_mode_path(resource.path)
    if mode_path is not None and (
        assessment.value_type in ("absolute", "mixed")
        or program_mode is not None
        or mode_path in resources
    ):
        issue = program_mode_issue(resource.path, program_mode, assessment.value_type)
        if issue is not None:
            return issue
    if assessment.value_type == "aircon":
        aircon = aircon_program_rules.rules(resource, resources)
        if isinstance(aircon, str):
            return aircon
        if _over_limit(assessment.points, aircon):
            return "program_over_limit"
        if any(
            aircon_program_rules.setting_issue(point.level, aircon) is not None
            or point.minute % aircon.time_raster
            for point in assessment.points
        ):
            return "point_out_of_range"
        return None
    if not assessment.limits_reported:
        return "program_limits_missing"
    if "program_over_limit" in assessment.notes:
        return "program_over_limit"
    if assessment.value_type in ("level", "mixed"):
        levels = allowed_levels(resource.path, assessment, resources)
        if not levels:
            return "levels_unknown"
        if any(
            level not in levels
            for level in assessment.levels
            if is_level_key(level) or assessment.value_type == "level"
        ):
            return "level_not_listed"
        if assessment.value_type == "level":
            return None
    rules = _numeric_rules(resource.path, assessment, resources)
    if isinstance(rules, str):
        return rules
    if any(
        value_issue(point.level, rules)
        for point in assessment.points
        if not is_level_key(point.level) or assessment.value_type != "mixed"
    ):
        return "point_out_of_range"
    return None


def _over_limit(points: Sequence[SwitchPoint], rules: AirconRules) -> bool:
    per_day = [0] * len(DAYS)
    for point in points:
        per_day[point.day] += 1
    return (
        len(points) > rules.max_switch_points
        or max(per_day) > rules.max_switch_points_per_day
    )


def _numeric_rules(
    path: str,
    assessment: SwitchProgramAssessment,
    resources: Mapping[str, Resource],
) -> NumericRules | str:
    """Range, step, off value and number form of a numeric program, or a token."""
    if assessment.value_type == "degrees":
        bounds = wddw2_range(resources)
        if bounds is None:
            return "program_range_missing"
        if assessment.numbers_as_text is None:
            # No number read yet: the form of a number is not known.
            return "number_format_unknown"
        return NumericRules(
            bounds[0], bounds[1], 1.0, "off", assessment.numbers_as_text, True
        )
    if assessment.minimum is None or assessment.maximum is None:
        return "program_range_missing"
    if assessment.step is None:
        return "program_step_missing"
    if assessment.numbers_as_text is None:
        return "number_format_unknown"
    # P06.3: "0.0" switches a heating circuit's program off; a zone program
    # uses it only where the reading already does.
    off = (
        ABSOLUTE_OFF
        if kind_key(path) == "heating" or ABSOLUTE_OFF in assessment.levels
        else None
    )
    return NumericRules(
        assessment.minimum,
        assessment.maximum,
        assessment.step,
        off,
        assessment.numbers_as_text,
        False,
    )


def numeric_rules(program: EditableProgram) -> NumericRules | None:
    """The number rules of an editable numeric (or mixed) program, ``None``
    for levels."""
    if not program.numeric and not program.mixed:
        return None
    assert program.minimum is not None and program.maximum is not None
    assert program.step is not None
    return NumericRules(
        program.minimum,
        program.maximum,
        program.step,
        program.off_value,
        bool(program.numbers_as_text),
        program.value_type == "degrees",
    )


def value_issue(level: object, program: EditableProgram | NumericRules) -> str | None:
    """Why one setpoint text is not allowed, as a token, or ``None``."""
    if isinstance(program, EditableProgram):
        if program.aircon is not None:
            return aircon_program_rules.setting_issue(level, program.aircon)
        rules = numeric_rules(program)
        if rules is None or (program.mixed and is_level_key(level)):
            # A mixed program's level keys are checked like a level program's.
            return (
                None
                if isinstance(level, str) and level in program.levels
                else "level_not_allowed"
            )
    else:
        rules = program
    if not isinstance(level, str):
        return "value_not_allowed"
    if rules.off_value is not None and level == rules.off_value:
        return None
    if level in (ABSOLUTE_OFF, "off"):
        return "off_not_offered"
    number = _number(level, degrees=rules.degrees)
    if number is None:
        return "value_not_allowed"
    if not rules.minimum <= number <= rules.maximum:
        return "value_out_of_range"
    steps = (number - rules.minimum) / rules.step
    if abs(steps - round(steps)) > 1e-6:
        return "value_off_step"
    return None


def _number(level: str, *, degrees: bool) -> float | None:
    if degrees:
        return float(level) if re.fullmatch(r"-?[0-9]{1,3}", level) else None
    if not re.fullmatch(r"-?[0-9]{1,3}\.[0-9]{1,2}", level):
        return None
    number = float(level)
    return number if canonical_number(number) == level else None


def setpoint_text(program: EditableProgram, value: object) -> str | None:
    """The setpoint text for a value entered for this program, or ``None``.

    A level stays a level; a number becomes ``"21.5"`` (absolute) or
    ``"45"`` (whole degrees), never rounded: an entry off the grid is
    refused by ``value_issue``.
    """
    if program.aircon is not None:
        return aircon_program_rules.canonical_setting(value)
    if not program.numeric and not (program.mixed and not is_level_key(value)):
        return value if isinstance(value, str) else None
    if isinstance(value, str):
        if value in (ABSOLUTE_OFF, "off"):
            return value
        try:
            value = float(value)
        except ValueError:
            return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value):
        return None
    if program.value_type == "degrees":
        return str(int(value)) if float(value).is_integer() else f"{value}"
    text = canonical_number(float(value))
    # An entry with more decimals than the canonical text holds is kept as
    # it is, so the step check refuses it instead of rounding it.
    return (
        text if math.isclose(float(text), float(value), abs_tol=1e-9) else repr(value)
    )


def editable_program(
    resource: Resource,
    resources: Mapping[str, Resource],
    *,
    program_mode: Resource | None = None,
) -> EditableProgram | None:
    """The program for the editor, or ``None`` where ``edit_issue`` refuses."""
    if edit_issue(resource, resources, program_mode=program_mode) is not None:
        return None
    assessment = assess_switch_program(
        resource, program_mode=mode_text(resource.path, program_mode)
    )
    kind = program_kind(resource.path)
    if assessment.value_type == "aircon":
        aircon = aircon_program_rules.rules(resource, resources)
        assert isinstance(aircon, AirconRules) and kind is not None
        return EditableProgram(
            resource.path,
            sorted_points(assessment.points),
            aircon.max_switch_points,
            aircon.max_switch_points_per_day,
            aircon.time_raster,
            aircon.offered,
            kind=kind.key,
            value_type="aircon",
            numbers_as_text=False,
            body=kind.body,
            carry_over=kind.carry_over,
            aircon=aircon,
        )
    assert assessment.max_switch_points is not None
    assert assessment.max_switch_points_per_day is not None
    assert assessment.time_raster is not None
    assert kind is not None and assessment.value_type is not None
    minimum = maximum = step = None
    off: str | None = None
    as_text: bool | None = True
    if assessment.value_type != "level":
        # Absolute and mixed (P06.5): the number rules.
        rules = _numeric_rules(resource.path, assessment, resources)
        assert isinstance(rules, NumericRules)
        minimum, maximum, step = rules.minimum, rules.maximum, rules.step
        off, as_text = rules.off_value, rules.numbers_as_text
    if assessment.segments:
        # R-06: the editor shows each day as it runs (up to three points);
        # every day keeps at least one point and is written as two.
        return EditableProgram(
            resource.path,
            sorted_points(assessment.points),
            SEGMENT_POINTS_PER_DAY * len(DAYS),
            SEGMENT_POINTS_PER_DAY,
            assessment.time_raster,
            allowed_levels(resource.path, assessment, resources),
            kind=kind.key,
            value_type="level",
            body=kind.body,
            carry_over=kind.carry_over,
            keep_days=frozenset(range(len(DAYS))),
            raw_points=assessment.raw_points,
        )
    return EditableProgram(
        resource.path,
        sorted_points(assessment.points),
        assessment.max_switch_points,
        assessment.max_switch_points_per_day,
        assessment.time_raster,
        allowed_levels(resource.path, assessment, resources),
        kind=kind.key,
        value_type=assessment.value_type,
        minimum=minimum,
        maximum=maximum,
        step=step,
        off_value=off,
        numbers_as_text=as_text,
        body=kind.body,
        carry_over=kind.carry_over,
    )


def display_program(resource: Resource) -> EditableProgram | None:
    """P06.4: a program shown in a form that is not changed here, for the
    read-only view of the dialog; ``None`` for a program not read at all.

    The limits it does not report are 0; nothing is ever written with it.
    """
    assessment = assess_switch_program(resource)
    kind = program_kind(resource.path)
    if (
        not assessment.supported
        or kind is None
        or assessment.value_type is None
        or assessment.value_type == "aircon"
    ):
        return None
    return EditableProgram(
        resource.path,
        sorted_points(assessment.points),
        assessment.max_switch_points or 0,
        assessment.max_switch_points_per_day or 0,
        assessment.time_raster or 0,
        assessment.levels,
        kind=kind.key,
        value_type=assessment.value_type,
        minimum=assessment.minimum,
        maximum=assessment.maximum,
        step=assessment.step,
        numbers_as_text=assessment.numbers_as_text,
        body=kind.body,
        carry_over=kind.carry_over,
    )


def week_issue(
    points: Sequence[SwitchPoint],
    program: EditableProgram,
) -> str | None:
    """The first rule a new week breaks, as a stable token, or ``None``.

    Times are whole minutes from 0 to 1439 on the reported raster, at most
    one point per time and day, no more points than reported per day and in
    all, only the program's levels (or numbers in its range and on its
    step), and at least one point in the week (an empty week would mean one
    level all week and is never sent). The limits count for the week as it
    is written (``normalize_week``, P06.5).
    """
    if not points:
        return "empty_week"
    seen: set[tuple[int, int]] = set()
    for point in points:
        if (
            not isinstance(point, SwitchPoint)
            or type(point.day) is not int
            or not 0 <= point.day < len(DAYS)
        ):
            return "invalid_day"
        if type(point.minute) is not int or not 0 <= point.minute < MINUTES_PER_DAY:
            return "invalid_time"
        if point.minute % program.time_raster:
            return "off_raster"
        if (point.day, point.minute) in seen:
            return "duplicate_time"
        seen.add((point.day, point.minute))
        issue = value_issue(point.level, program)
        if issue is not None:
            return issue if program.numeric or program.mixed else "level_not_allowed"
    if program.segments and any(
        day_points(points, day) and segment_pair(day, points) is None
        for day in range(len(DAYS))
    ):
        # R-06: a day holds one segment: 00:00 on one level, at most one
        # stretch on another and back to the first.
        return "one_segment_per_day"
    written = (
        wire_week(program.path, points)
        if program.segments
        else normalize_week(program.path, points)[0]
    )
    per_day = [0] * len(DAYS)
    for point in written:
        per_day[point.day] += 1
    if max(per_day) > program.max_switch_points_per_day:
        return "too_many_per_day"
    if len(written) > program.max_switch_points:
        return "too_many_in_all"
    if any(not per_day[day] for day in program.keep_days):
        return "day_emptied"
    return None


def segment_pair(
    day: int,
    points: Iterable[SwitchPoint],
    before: Sequence[SwitchPoint] = (),
) -> tuple[SwitchPoint, SwitchPoint] | None:
    """R-06: the two points written for one day of a CAN hot water program,
    or ``None`` for a day that is not one segment.

    ``points`` is the week as it runs, ``before`` the day's two points as
    read. A day that runs as read is written as read (no normalization); a
    day on one level keeps the start level as read with both times at 00:00
    (like deleting the segment in the app); a day that starts at 00:00 on
    one level and switches once or there and back gets its start and end.
    """
    canonical = merge_repeated_levels(list(day_points(points, day)))
    pair = tuple(before) if len(before) == 2 else None
    if pair is not None and segment_day(day, pair[0], pair[1]) == canonical:
        return pair[0], pair[1]
    if not canonical or canonical[0].minute:
        return None
    if len(canonical) == 1:
        start = pair[0].level if pair is not None else canonical[0].level
        return SwitchPoint(day, 0, start), SwitchPoint(day, 0, canonical[0].level)
    if len(canonical) == 2:
        return canonical[0], canonical[1]
    if len(canonical) == 3 and canonical[0].level == canonical[2].level:
        return canonical[1], canonical[2]
    return None


def replace_day(
    points: Iterable[SwitchPoint], day: int, new: Iterable[SwitchPoint]
) -> tuple[SwitchPoint, ...]:
    """The week with one day's points replaced."""
    kept = [point for point in points if point.day != day]
    return sorted_points([*kept, *(SwitchPoint(day, p.minute, p.level) for p in new)])


def copy_day(
    points: Iterable[SwitchPoint], source: int, targets: Iterable[int]
) -> tuple[SwitchPoint, ...]:
    """The week with the points of ``source`` copied onto ``targets``."""
    week = tuple(points)
    template = day_points(week, source)
    for target in sorted(set(targets) - {source}):
        week = replace_day(week, target, template)
    return week


def same_points(left: Iterable[SwitchPoint], right: Iterable[SwitchPoint]) -> bool:
    """Whether two weeks hold the same points, in any order."""
    first, second = tuple(left), tuple(right)
    return len(first) == len(second) and set(first) == set(second)


def _same_setpoint(left: str, right: str) -> bool:
    """Two setpoints with the same meaning: the same text, or the same
    number (compared as numbers, like the app)."""
    if left == right:
        return True
    if is_level_key(left) or is_level_key(right):
        return False
    try:
        return float(left) == float(right)
    except ValueError:
        return False


def normalize_week(
    path: str, points: Iterable[SwitchPoint]
) -> tuple[tuple[SwitchPoint, ...], int]:
    """P06.5: the week of a heating or hot water program as the app writes
    it, and the number of points left out.

    Sorted by day and time; a point with the same value as the one before is
    left out; when the first and the last point of the week then have the
    same value, the first one is left out (the last one carries over). At
    least one point stays. Other program kinds are only sorted.
    """
    week = sorted_points(points)
    if kind_key(path) not in NORMALIZED_KINDS:
        return week, 0
    kept: list[SwitchPoint] = []
    for point in week:
        if kept and _same_setpoint(kept[-1].level, point.level):
            continue
        kept.append(point)
    if len(kept) > 1 and _same_setpoint(kept[0].level, kept[-1].level):
        kept.pop(0)
    return tuple(kept), len(week) - len(kept)


def wire_week(path: str, points: Iterable[SwitchPoint]) -> tuple[SwitchPoint, ...]:
    """The week as it is written for the program ``path``, sorted.

    The two programs without carry-over start every day switched off, so
    their weeks are written in the form the units accept:

    - WDDW2: an ``off`` point at 00:00 says nothing and is left out.
    - Air conditioner: a day whose first point lies after 00:00 (or that
      has none) while the previous day (Sunday before Monday) ends with the
      unit on gets an explicit ``off`` at 00:00, so a unit that kept the
      last setting over midnight is off before the day's first point, as
      the program shows it. It counts against the limits like any point.

    - Heating and hot water: normalized (``normalize_week``, P06.5).
    - The hot water program of a CAN system (R-06): each day as it runs,
      without a point that repeats the level before; it is sent as two
      points a day (``encode_week``).

    Every other program is written as it is.
    """
    week = sorted_points(points)
    key = kind_key(path)
    if key in NORMALIZED_KINDS:
        return normalize_week(path, week)[0]
    if key == SEGMENT_KIND:
        return tuple(
            point
            for day in range(len(DAYS))
            for point in merge_repeated_levels(list(day_points(week, day)))
        )
    if key == "wddw2":
        return tuple(
            point for point in week if not (point.minute == 0 and point.level == "off")
        )
    if key != "aircon":
        return week
    by_day: list[list[SwitchPoint]] = [[] for _ in DAYS]
    for point in week:
        by_day[point.day].append(point)
    # A day without points ends switched off.
    ends = [day[-1].level if day else aircon_program_rules.OFF for day in by_day]
    added = [
        SwitchPoint(day, 0, aircon_program_rules.OFF)
        for day, points_of_day in enumerate(by_day)
        if (not points_of_day or points_of_day[0].minute > 0)
        and ends[day - 1] != aircon_program_rules.OFF
    ]
    return sorted_points((*week, *added))


def same_week(
    path: str, left: Iterable[SwitchPoint], right: Iterable[SwitchPoint]
) -> bool:
    """Whether two weeks of the program ``path`` are written the same."""
    return same_points(wire_week(path, left), wire_week(path, right))


def encode_week(
    points: Iterable[SwitchPoint], program: EditableProgram | None = None
) -> list[JsonValue]:
    """The wire points: the whole week sorted by day and time, with the
    fields in the order ``dayOfWeek``, ``setpoint``, ``time``.

    A number keeps the form the program was read in: text stays text, a
    JSON number stays a number. An air conditioner's point carries its
    ``parameters`` instead of a setpoint.
    """
    if program is not None and program.aircon is not None:
        return [
            aircon_program_rules.wire_point(DAYS[point.day], point.minute, point.level)
            for point in sorted_points(points)
        ]
    if program is not None and program.segments:
        # R-06: two points a day, start then end; a day as read stays so.
        week = tuple(points)
        wire: list[SwitchPoint] = []
        for day in range(len(DAYS)):
            before = [point for point in program.raw_points if point.day == day]
            pair = segment_pair(day, week, before)
            if pair is None:
                raise ValueError("A day of this program holds one segment")
            wire.extend(pair)
        return [
            {
                "dayOfWeek": DAYS[point.day],
                "setpoint": point.level,
                "time": point.minute,
            }
            for point in wire
        ]
    return [
        {
            "dayOfWeek": DAYS[point.day],
            "setpoint": _wire_setpoint(point.level, program),
            "time": point.minute,
        }
        for point in sorted_points(points)
    ]


def _wire_setpoint(level: str, program: EditableProgram | None) -> JsonValue:
    if program is None or not program.numeric or program.numbers_as_text:
        return level
    if level == "off":
        return level
    if program.value_type == "degrees":
        return int(level)
    return float(level)


def encode_body(
    points: Iterable[SwitchPoint], program: EditableProgram
) -> list[JsonValue] | dict[str, JsonValue]:
    """The PUT body: a raw array, or ``{"switchPoints": [...]}`` for WDDW2
    and air conditioners."""
    week = encode_week(points, program)
    if program.body == "object":
        return {"switchPoints": week}
    return week


def fingerprint(resource: Resource) -> tuple[object, ...] | None:
    """What must not change between showing a program and writing it.

    The points (in any order), the limits, the level reference, the range,
    the number form, the write permission and the flags; ``None`` for a
    program that is not supported.
    """
    assessment = assess_switch_program(resource)
    if not assessment.supported:
        return None
    reference = resource.program_fields.get("setpointProperty")
    metadata = resource.metadata
    return (
        resource.path,
        frozenset(assessment.points),
        len(assessment.points),
        assessment.max_switch_points,
        assessment.max_switch_points_per_day,
        assessment.time_raster,
        reference.get("id") if isinstance(reference, dict) else None,
        metadata.writable,
        metadata.available,
        metadata.used,
        metadata.availability_flags_valid,
        assessment.value_type,
        assessment.minimum,
        assessment.maximum,
        assessment.step,
        assessment.numbers_as_text,
        # R-06: the points as read of a CAN hot water program, in order.
        assessment.raw_points,
    )


def points_per_day(resource: Resource) -> list[int] | None:
    """Diagnostics: the number of points of each weekday, no times or levels."""
    assessment = assess_switch_program(resource)
    if not assessment.supported:
        return None
    counts = [0] * len(DAYS)
    for point in assessment.points:
        counts[point.day] += 1
    return counts


MAX_POINT_SHAPES = 4
_REVIEWED_POINT = "dict{dayOfWeek:str,setpoint:str,time:int}"


def program_shapes(resource: Resource) -> dict[str, object]:
    """Diagnostics (Block G): the kind, the form notes and the forms of the
    switch points of a program; key names and value types only, never a
    value, so one diagnostics file shows the form a gateway uses."""
    assessment = assess_switch_program(resource)
    raw = resource.program_fields.get("switchPoints")
    shapes = (
        sorted(
            {
                # The reviewed form is named, not spelled out.
                "reviewed" if shape == _REVIEWED_POINT else shape
                for shape in (value_shape(item) for item in raw[:MAX_SWITCH_POINTS])
            }
        )
        if isinstance(raw, list)
        else []
    )
    if len(shapes) > MAX_POINT_SHAPES:
        shapes = [*shapes[:MAX_POINT_SHAPES], "more"]
    return {
        "kind": kind_key(resource.path),
        "value_type": assessment.value_type,
        "notes": list(assessment.notes),
        "point_shapes": shapes,
    }
