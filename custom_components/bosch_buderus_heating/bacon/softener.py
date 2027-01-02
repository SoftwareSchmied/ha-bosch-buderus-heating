"""Readings and controls of the water softeners of the additional cloud (P18.2).

Field names and their kinds follow the device's own declarations: an entity
exists only for a field the device declares in its metadata, and a value is
shown only when it is a finite number (or the expected text or flag) within
the declared limits and with a unit that fits. Nothing is converted between
scales and no unit is guessed.

R-26: four fields are written, each alone and only where the device declares
it writable (``ro`` false): holiday mode, the salt alert threshold, the days
until a single regeneration (both within the declared limits) and a forced
regeneration (``regenerationEnabled`` true). R-27: ``regenerationEnabled``
tells whether a regeneration is running; while one runs, holiday mode and a
new forced regeneration are refused, as in the vendor's app.

Expected, untested on a real device.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from ..numbers import finite
from .metadata import metadata as metadata
from .metadata import writable
from .models import Device

# One family; the documented appliance types, never a user title.
FAMILIES: Final = {
    "water_softener": (
        "Aqua 4000 S",
        "aq_4000i_v2",
        "Aqua 5000 S",
        "aq_5000i_v2",
        "Aqua 8000 S",
        "aq_8000i_v2",
        "Logawater 400",
        "we_400i_v2",
        "Logawater 500",
        "we_500i_v2",
        "Logawater 800i",
        "we_800i_v2",
        "Water Softener Series",
        "ws_midea_unknown_v2",
    ),
}
# The regeneration phases, the same codes as on a gateway's water softener;
# the device may send them in any case.
PHASES: Final = (
    "normal",
    "refill",
    "brine_preparation",
    "brine_draw",
    "backwash",
    "rinse",
    "end",
)

type Kind = Literal[
    "percent",
    "volume",
    "flow",
    "days",
    "phase",
    "timestamp",
    "plain",
    "raw",
    "flag",
    "running",
]
type Section = Literal["sensor", "state"]


@dataclass(frozen=True, slots=True)
class Field:
    """One reading: where it comes from and how it is read."""

    section: Section
    wire: str
    kind: Kind


SENSORS: Final = {
    "salt_level": Field("sensor", "saltLevel", "percent"),
    "available_water": Field("sensor", "availableWater", "volume"),
    "water_flow": Field("sensor", "waterFlow", "flow"),
    "total_water_consumption": Field("sensor", "totalWaterConsumption", "volume"),
    "days_until_regeneration": Field("sensor", "daysUntilRegeneration", "days"),
    "regeneration_phase": Field("sensor", "regenerationPhase", "phase"),
    "regeneration_progress": Field("sensor", "regenerationProgress", "percent"),
    "regeneration_end": Field("sensor", "regenerationEndTimestamp", "timestamp"),
    "salt_alarm_level": Field("state", "lowSaltAlarmLevel", "percent"),
    "regeneration_time_of_day": Field("state", "regenerationTimeOfDay", "plain"),
    "single_regeneration_days": Field("state", "daysUntilSingleRegeneration", "days"),
    # R-27: the value as sent, disabled; see regeneration_running.
    "regeneration_enabled": Field("state", "regenerationEnabled", "raw"),
}
BINARY_SENSORS: Final = {
    "holiday": Field("state", "holidayEnabled", "flag"),
    # R-27: a regeneration is running.
    "regeneration_enabled": Field("state", "regenerationEnabled", "running"),
    # Derived from the salt level and the alert threshold, see low_salt.
    "low_salt": Field("sensor", "saltLevel", "percent"),
}
DIAGNOSTIC: Final = frozenset(
    {
        "salt_alarm_level",
        "regeneration_time_of_day",
        "single_regeneration_days",
        "regeneration_enabled",
    }
)
# Unit spellings -> the unit shown; compared without case. Other units are
# shown as the device sends them, without a device class.
UNITS: Final[dict[Kind, dict[str, str]]] = {
    "percent": {"%": "%"},
    "volume": {"l": "L", "liter": "L", "litre": "L", "m3": "m³", "m³": "m³"},
    "flow": {"l/min": "L/min", "l/h": "L/h", "m3/h": "m³/h", "m³/h": "m³/h"},
    "days": {"d": "d", "day": "d", "days": "d"},
}
# Seconds since 1970 of a plausible end time (2000 up to 2100): a value in
# milliseconds or a placeholder is no time.
_TIMESTAMP_RANGE: Final = (946_684_800, 4_102_444_800)
# Largest magnitude of any reading (rejects garbage, not a device limit).
_LIMIT: Final = 1e10


def family(device: Device) -> str | None:
    """Use the documented appliance type prefixes, never the user title."""
    if device.model:
        for name, prefixes in FAMILIES.items():
            if device.model.startswith(prefixes):
                return name
    return None


def declared(device: Device, field: Field) -> bool:
    return metadata(device, field.section, field.wire) is not None


def _value(device: Device, field: Field) -> Any:
    if field.section == "sensor":
        return device.sensor.get(field.wire)
    return device.state.reported.get(field.wire) if device.state else None


def _number(value: object, meta: dict[str, Any]) -> float | int | None:
    """A finite number (never a bool or text) within the declared limits."""
    if not finite(value) or not -_LIMIT <= value <= _LIMIT:
        return None
    number: float | int = value
    for key, lower in (("min", True), ("max", False)):
        bound = meta.get(key)
        if bound is None:
            continue
        if not finite(bound):
            return None
        if (number < bound) if lower else (number > bound):
            return None
    return number


def unit_of(meta: dict[str, Any]) -> str | None:
    """The declared unit as text, None when there is none."""
    unit = meta.get("unit")
    if not isinstance(unit, str) or not unit.strip() or len(unit) > 16:
        return None
    return unit.strip()


def known_unit(kind: Kind, unit: str | None) -> str | None:
    """The unit shown for a known spelling of this kind, else None."""
    return None if unit is None else UNITS.get(kind, {}).get(unit.casefold())


def phase_options(device: Device) -> list[str]:
    """The known phases the device declares; all known ones without a list."""
    meta = metadata(device, "sensor", "regenerationPhase")
    offered = meta.get("enum") if meta is not None else None
    if not isinstance(offered, list):
        return list(PHASES)
    names = {item.casefold() for item in offered if isinstance(item, str)}
    return [phase for phase in PHASES if phase in names]


def phase_code(value: object) -> str | None:
    """A known phase code in any case; anything else is no phase."""
    if not isinstance(value, str) or not value.isascii():
        return None
    code = value.strip().casefold()
    return code if code in PHASES else None


def unknown_phase(device: Device) -> bool:
    """Whether the device sends a phase that is not a known code."""
    value = device.sensor.get("regenerationPhase")
    return value is not None and phase_code(value) is None


def reading(device: Device, key: str) -> tuple[Any, str | None] | None:
    """The shown value and unit of a reading, None for no valid value."""
    field = SENSORS[key]
    meta = metadata(device, field.section, field.wire)
    if meta is None or family(device) is None:
        return None
    value = _value(device, field)
    if field.kind == "phase":
        code = phase_code(value)
        return (code, None) if code in phase_options(device) else None
    if field.kind == "raw":
        if type(value) is bool:
            return ("true" if value else "false"), None
        return (str(value), None) if type(value) is int else None
    number = _number(value, meta)
    if number is None:
        return None
    unit = unit_of(meta)
    if field.kind == "timestamp":
        low, high = _TIMESTAMP_RANGE
        if not low <= number <= high:
            return None
        return datetime.fromtimestamp(number, UTC), None
    if field.kind == "percent":
        if unit not in (None, "%") or not 0 <= number <= 100:
            return None
        return number, "%"
    if field.kind == "plain":
        return number, unit
    if number < 0:
        return None
    # A known spelling gets its device class; another unit is shown as sent.
    return number, known_unit(field.kind, unit) or unit


def flag(device: Device, key: str) -> bool | None:
    """A reported on/off state, only as a real boolean (a running
    regeneration also from the other spellings, see running)."""
    field = BINARY_SENSORS[key]
    if family(device) is None or not declared(device, field):
        return None
    value = _value(device, field)
    if field.kind == "running":
        return running(value)
    return value if type(value) is bool else None


# R-27: the texts of a running and of no running regeneration.
_RUNNING_TEXT: Final = {"true": True, "false": False}


def running(value: object) -> bool | None:
    """true, "true" or 1 is a running regeneration, false, "false" or 0 none;
    anything else is unknown."""
    if isinstance(value, str):
        return _RUNNING_TEXT.get(value.strip().casefold())
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    return None


def regeneration_running(device: Device) -> bool | None:
    return flag(device, "regeneration_enabled")


# R-26: the controls, each one field.
HOLIDAY: Final = "holidayEnabled"
FORCED_REGENERATION: Final = "regenerationEnabled"
NUMBERS: Final = {
    "salt_alarm_threshold": "lowSaltAlarmLevel",
    "scheduled_regeneration": "daysUntilSingleRegeneration",
}
# The units each number accepts (compared without case); none means the
# number's own unit.
_NUMBER_UNITS: Final = {
    "lowSaltAlarmLevel": ("%",),
    "daysUntilSingleRegeneration": ("d", "day", "days"),
}


@dataclass(frozen=True, slots=True)
class IntegerRange:
    minimum: int
    maximum: int
    step: int

    def accepts(self, value: object) -> bool:
        return (
            type(value) is int
            and self.minimum <= value <= self.maximum
            and (value - self.minimum) % self.step == 0
        )


def _whole(value: object) -> int | None:
    """A whole number, also as a float without a fraction; never a bool."""
    if type(value) is int:
        return value
    if isinstance(value, float) and finite(value) and value.is_integer():
        return int(value)
    return None


def number_range(device: Device, field: str) -> IntegerRange | None:
    """The declared limits of a number control: whole numbers, at least 0,
    a percentage at most 100; without both limits there is no control."""
    meta = metadata(device, "state", field)
    if meta is None or field not in _NUMBER_UNITS:
        return None
    unit = unit_of(meta)
    if unit is not None and unit.casefold() not in _NUMBER_UNITS[field]:
        return None
    minimum, maximum = _whole(meta.get("min")), _whole(meta.get("max"))
    step = _whole(meta.get("step", 1))
    ceiling = 100 if field == "lowSaltAlarmLevel" else 10_000
    if (
        minimum is None
        or maximum is None
        or step is None
        or not 0 <= minimum < maximum <= ceiling
        or not 1 <= step <= maximum - minimum
    ):
        return None
    return IntegerRange(minimum, maximum - (maximum - minimum) % step, step)


def number_value(device: Device, field: str) -> int | None:
    """The reported value of a number control within its limits."""
    limits = number_range(device, field)
    value = _whole(device.state.reported.get(field) if device.state else None)
    if limits is None or value is None:
        return None
    return value if limits.minimum <= value <= limits.maximum else None


def control_available(device: Device, field: str) -> bool:
    """The field is declared writable and its current value is known."""
    if family(device) is None or device.state is None:
        return False
    if not writable(metadata(device, "state", field)):
        return False
    if field == HOLIDAY:
        return type(device.state.reported.get(field)) is bool
    if field == FORCED_REGENERATION:
        return regeneration_running(device) is not None
    if field in NUMBERS.values():
        return number_value(device, field) is not None
    return False


def command_valid(device: Device, desired: dict[str, Any], expected_model: str) -> bool:
    """One field from fresh state, within the declared rules."""
    if device.model != expected_model or len(desired) != 1:
        return False
    field, value = next(iter(desired.items()))
    if not control_available(device, field):
        return False
    if field == HOLIDAY:
        return type(value) is bool and regeneration_running(device) is False
    if field == FORCED_REGENERATION:
        return value is True and regeneration_running(device) is False
    limits = number_range(device, field)
    return limits is not None and limits.accepts(value)


def _float32(value: float) -> int:
    """Both values as single-precision floats, then cut to whole numbers."""
    return int(struct.unpack("f", struct.pack("f", float(value)))[0])


# The alert threshold assumed when the device reports none, like the
# softeners on the other cloud (see water_softener.low_salt).
DEFAULT_SALT_ALARM_LEVEL: Final = 20.0


def low_salt(device: Device) -> bool | None:
    """The salt level at or below the alert threshold, both in %.

    Without a valid reported threshold 20 % is assumed; without a valid salt
    level there is no result.
    """
    level = reading(device, "salt_level")
    if level is None:
        return None
    threshold = reading(device, "salt_alarm_level")
    limit = DEFAULT_SALT_ALARM_LEVEL if threshold is None else threshold[0]
    return _float32(level[0]) <= _float32(limit)
