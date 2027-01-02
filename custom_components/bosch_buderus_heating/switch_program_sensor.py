"""The program sensors of every program kind (pure, no Home Assistant).

A level program (heating circuit, hot water, cooling, ventilation) is an enum
sensor of the level in effect; an absolute program (heating circuit with
``switchProgramMode`` ``absolute``, zones) and the WDDW2 hot water program
show the scheduled temperature. A switched-off point (``"0.0"``, ``"off"``)
shows no temperature and the attribute ``scheduled: off``.

P06.5: a heating program that mixes levels and temperatures is an enum
sensor like a level program; its states are the levels and the
temperatures as text (``"21.5"``), a switched-off point (``"0.0"``) is
``off``.

S-37: points whose weekday is not known are listed as text in the attribute
``unassigned_switch_points``, never placed on a day. F-01: the hot water
program of a CAN system shows each day as it runs, from 00:00 on.

P06.1: while the circuit runs a value other than the programs A and B (such
as ``HP_OPTIMIZED``, no time program), the sensors of its programs A and B
carry the attribute ``active: false``; otherwise there is no such attribute.
The hot water programs of a CAN system carry ``active: true`` for the program
the current reading of ``activeDhwTimeProgram`` names and ``active: false``
for every other one; without a current text reading there is no such
attribute.

The sensor of a program the gateway reports as writable is enabled by
default: it is the target of the action ``set_switch_points``. Its kind is
taken from the reading it is created from; a reading of another kind later
shows no state until the entities are set up again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .pointt.models import Resource
from .switch_program_edit import (
    VENTILATION_LEVELS,
    allowed_levels,
    wddw2_range,
)
from .switch_program_selection import PROGRAMS, further_value_active
from .switch_programs import (
    DAYS,
    SwitchProgramAssessment,
    assess_switch_program,
    is_level_key,
    program_circuit,
    program_kind,
)

# The enum options every level program of a kind has, before its own levels.
KNOWN_LEVELS: dict[str, tuple[str, ...]] = {
    "heating_switch_program": ("comfort1", "comfort2", "comfort3", "eco", "off"),
    "dhw_switch_program": ("low", "eco", "high", "off"),
    "cooling_switch_program": ("on", "off"),
    "ventilation_switch_program": VENTILATION_LEVELS,
    # P17b (P17.2 j): the levels a CAN system's hot water program uses.
    "legacy_bus_dhw_switch_program": (),
}
_OFF = frozenset({"0.0", "off"})


@dataclass(frozen=True, slots=True)
class ProgramSensorKind:
    """How the sensor of one program is described."""

    translation_key: str
    numeric: bool


def sensor_kind(resource: Resource) -> ProgramSensorKind:
    """The sensor kind for the reading a program sensor is created from."""
    kind = program_kind(resource.path)
    key = kind.key if kind is not None else "heating"
    assessment = assess_switch_program(resource)
    if key == "wddw2":
        return ProgramSensorKind("wddw2_switch_program", True)
    if key == "zone" or assessment.value_type == "absolute":
        return ProgramSensorKind("absolute_switch_program", True)
    return ProgramSensorKind(f"{key}_switch_program", False)


def active_path(path: str) -> str | None:
    """The reading of the circuit that names its running program: the
    ``activeDhwTimeProgram`` of a CAN system's hot water program, the
    ``activeSwitchProgram`` of a heating or hot water program A/B; None for
    the other program kinds."""
    kind = program_kind(path)
    circuit = program_circuit(path)
    if kind is None or circuit is None:
        return None
    if kind.key == "legacy_bus_dhw":
        return f"{circuit}/activeDhwTimeProgram"
    if kind.key in ("heating", "dhw"):
        return f"{circuit}/activeSwitchProgram"
    return None


def enabled_by_default(resource: Resource) -> bool:
    """D9: a program the gateway reports as writable is the action's target."""
    return resource.metadata.writable and assess_switch_program(resource).supported


def options(resource: Resource, translation_key: str) -> list[str] | None:
    """The enum options of a level program: known levels, then its own (of
    a mixed program also its temperatures)."""
    if translation_key not in KNOWN_LEVELS:
        return None
    assessment = assess_switch_program(resource)
    used = (
        tuple(_enum_level(level) for level in assessment.levels)
        if assessment.value_type in ("level", "mixed")
        else ()
    )
    return list(dict.fromkeys((*KNOWN_LEVELS[translation_key], *used)))


def _enum_level(level: str) -> str:
    """A setpoint as an enum state: ``"0.0"`` of a mixed program is ``off``."""
    return "off" if level in _OFF and not is_level_key(level) else level


def state(
    assessment: SwitchProgramAssessment, numeric: bool, day: int, minute: int
) -> str | float | None:
    """The level, or the temperature, in effect; ``None`` without one.

    A reading of another kind than the sensor was created for has no state.
    """
    enum = assessment.value_type in ("level", "mixed")
    if not assessment.supported or enum == numeric:
        return None
    level = assessment.active_level(day, minute)
    if level is None or not numeric:
        return None if level is None else _enum_level(level)
    if level in _OFF:
        return None
    return float(level)


def attributes(
    resource: Resource,
    readings: Mapping[str, Resource],
    numeric: bool,
    day: int,
    minute: int,
    *,
    active: Resource | None = None,
) -> dict[str, object] | None:
    """The weekly switch points, the reported limits and the allowed
    setpoints; never a URI. ``active`` is a fresh reading of the circuit's
    active program (``active_path``), if any."""
    assessment = assess_switch_program(resource)
    if not assessment.supported:
        return None
    schedule = assessment.schedule()
    result: dict[str, object] = {
        "switch_points": {day_: schedule[day_] for day_ in DAYS if day_ in schedule},
        "max_switch_points": assessment.max_switch_points,
        "max_switch_points_per_day": assessment.max_switch_points_per_day,
        "time_raster_minutes": assessment.time_raster,
    }
    if assessment.unassigned:
        # S-37: points whose weekday is not known, never placed on a day.
        result["unassigned_switch_points"] = list(assessment.unassigned)
    if assessment.kind not in ("heating", "dhw") or assessment.value_type != "level":
        result["program_mode"] = assessment.value_type
    if assessment.value_type in ("level", "mixed"):
        levels = allowed_levels(resource.path, assessment, readings)
        if levels:
            result["allowed_levels"] = list(levels)
    if assessment.value_type == "degrees":
        bounds = wddw2_range(readings)
        if bounds is not None:
            result["min_setpoint"], result["max_setpoint"] = bounds
    elif assessment.value_type != "level":
        result["min_setpoint"] = assessment.minimum
        result["max_setpoint"] = assessment.maximum
        result["setpoint_step"] = assessment.step
    if numeric and assessment.value_type != "level":
        level = assessment.active_level(day, minute)
        if level in _OFF:
            result["scheduled"] = "off"
    if (
        assessment.kind in ("heating", "dhw")
        and resource.path.rsplit("/", 1)[-1] in PROGRAMS
        and further_value_active(active)
    ):
        # Neither program runs while the circuit has no time program.
        result["active"] = False
    if (running := _running_can_program(resource.path, active)) is not None:
        result["active"] = running
    return result


def _running_can_program(path: str, active: Resource | None) -> bool | None:
    """Whether the CAN hot water program ``path`` is the one the reading
    ``active`` (``activeDhwTimeProgram``) names; None for another program
    kind or without a text value. A name no program has makes every program
    not running, never one running."""
    kind = program_kind(path)
    if (
        kind is None
        or kind.key != "legacy_bus_dhw"
        or active is None
        or not active.has_value
        or not isinstance(active.value, str)
        or not active.value
    ):
        return None
    return path.rsplit("/", 1)[-1] == active.value
