"""Further system settings: silent mode window, low-noise operation, pool (0.9.2).

Each function below has its own policy and its own gate. A control exists
only when the gateway reports the path, as writable and with the data the
policy needs (limits for a number, a list of values for a selection);
without that path nothing is created.

- The silent mode of the heat pump besides its switch: the power reduction
  in percent and the start and end time of the window. The two times are
  numbers in minutes; nothing is assumed about the day they count from.
  S-02 (premise 3): every spelling of minutes counts, in any letter case and
  also a missing unit (``time_of_day.UNITS``); another unit (hours) is
  refused. A limit the gateway does not report counts as 0 or 1425 minutes
  (23:45), the step is the reported one, else 15 minutes.
- The low-noise operation: its mode as a selection over the values the
  gateway advertises, and its duration as a number.
- The pool of the heat source: the target temperature
  (``/heatSources/poolSetpointTemperature``) and the mode of the auxiliary
  heater for the pool (``/pool/additionalHeater/poolMode``), as a selection
  over the advertised values.

All of them are created enabled (X67). No installation we know of reports
the low-noise and the pool paths. Pure data without Home Assistant imports.
Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from . import setting_tables, time_of_day
from .pointt import Resource
from .write_policies import EnumWritePolicy, NumberWritePolicy

# A whole number the gateway reports as an integer or as a float.
_NUMBER_TYPES: Final = frozenset({"integerValue", "floatValue"})
_STRING: Final = frozenset({"stringValue"})
MINUTES_PER_DAY: Final = 1440.0
# S-02: the limits of a time of the window the gateway does not report.
TIME_FALLBACK_BOUNDS: Final = (0.0, 1425.0)
# The steps when the gateway reports none: 15 minutes for the
# times of the window, 10 for the power reduction.
TIME_STEP_MINUTES: Final = 15.0
POWER_REDUCTION_STEP: Final = 10.0

POWER_REDUCTION_PATTERN: Final = r"^/system/silentMode/powerReduction$"
START_TIME_PATTERN: Final = r"^/system/silentMode/startTime$"
STOP_TIME_PATTERN: Final = r"^/system/silentMode/stopTime$"
LOW_NOISE_MODE_PATTERN: Final = r"^/system/lowNoise/mode$"
LOW_NOISE_DURATION_PATTERN: Final = r"^/system/lowNoise/duration$"
POOL_SETPOINT_PATTERN: Final = r"^/heatSources/poolSetpointTemperature$"
POOL_MODE_PATTERN: Final = r"^/pool/additionalHeater/poolMode$"

# A whole percentage; both limits within 0 and 100.
POWER_REDUCTION_POLICY: Final = NumberWritePolicy(
    POWER_REDUCTION_PATTERN,
    "%",
    POWER_REDUCTION_STEP,
    strict_grid=True,
    wire_integer=True,
    accepted_units=frozenset({"%"}),
    plausible_range=(0.0, 100.0),
    resource_types=_NUMBER_TYPES,
)


def _time(pattern: str) -> NumberWritePolicy:
    """A time of the window in whole minutes, both limits within one day."""
    return NumberWritePolicy(
        pattern,
        "mins",
        TIME_STEP_MINUTES,
        strict_grid=True,
        wire_integer=True,
        accepted_units=time_of_day.UNITS,
        units_any_case=True,
        # Shown in minutes whatever spelling the gateway reports.
        ui_unit_override="min",
        fallback_bounds=TIME_FALLBACK_BOUNDS,
        plausible_range=(0.0, MINUTES_PER_DAY),
        resource_types=_NUMBER_TYPES,
    )


START_TIME_POLICY: Final = _time(START_TIME_PATTERN)
STOP_TIME_POLICY: Final = _time(STOP_TIME_PATTERN)

# The duration unit comes from the gateway (seconds, minutes or hours).
LOW_NOISE_DURATION_POLICY: Final = NumberWritePolicy(
    LOW_NOISE_DURATION_PATTERN,
    "mins",
    1.0,
    strict_grid=True,
    wire_integer=True,
    resource_types=_NUMBER_TYPES,
)

# The pool target follows the advertised limits and step of the gateway;
# without a reported step it moves in steps of 0.5 (S-46).
POOL_SETPOINT_POLICY: Final = NumberWritePolicy(
    POOL_SETPOINT_PATTERN, "C", 0.5, live_step=True
)


def _selection(pattern: str) -> EnumWritePolicy:
    """A selection over the advertised values, whatever their codes: at
    least two of them, and the current one among them. No value is assumed."""
    return EnumWritePolicy(
        pattern,
        _STRING,
        frozenset(),
        min_options=2,
        current_required=True,
    )


LOW_NOISE_MODE_POLICY: Final = _selection(LOW_NOISE_MODE_PATTERN)
POOL_MODE_POLICY: Final = _selection(POOL_MODE_PATTERN)

ENUM_POLICIES: Final = (LOW_NOISE_MODE_POLICY, POOL_MODE_POLICY)
NUMBER_POLICIES: Final = (
    POWER_REDUCTION_POLICY,
    START_TIME_POLICY,
    STOP_TIME_POLICY,
    LOW_NOISE_DURATION_POLICY,
    POOL_SETPOINT_POLICY,
)
# The numbers whose unit is a duration (the others are not durations: the
# two times are points of a window).
DURATION_POLICIES: Final = frozenset({LOW_NOISE_DURATION_POLICY})

# Number pattern -> (translation key, German name).
_NUMBERS: Final = (
    (
        POWER_REDUCTION_PATTERN,
        "silent_mode_power_reduction",
        "Flüstermodus: Leistungsreduzierung",
    ),
    (START_TIME_PATTERN, "silent_mode_start_time", "Flüstermodus: Startzeit"),
    (STOP_TIME_PATTERN, "silent_mode_stop_time", "Flüstermodus: Endzeit"),
    (
        LOW_NOISE_DURATION_PATTERN,
        "low_noise_duration",
        "Leiser Betrieb: Dauer",
    ),
    (
        POOL_SETPOINT_PATTERN,
        "pool_heat_source_setpoint",
        "Pool-Solltemperatur (Wärmequelle)",
    ),
)
# Selection policy -> translation key.
_SELECTIONS: Final = (
    (LOW_NOISE_MODE_POLICY, "low_noise_mode"),
    (POOL_MODE_POLICY, "pool_additional_heater_mode"),
)
# The icon of each setting; the entities take the same from icons.json.
_ICONS: Final = (
    (POWER_REDUCTION_PATTERN, "mdi:volume-low"),
    (START_TIME_PATTERN, "mdi:clock-start"),
    (STOP_TIME_PATTERN, "mdi:clock-end"),
    (LOW_NOISE_DURATION_PATTERN, "mdi:timer-outline"),
    (POOL_SETPOINT_PATTERN, "mdi:pool-thermometer"),
    (LOW_NOISE_MODE_PATTERN, "mdi:volume-low"),
    (POOL_MODE_PATTERN, "mdi:pool"),
)


def number_identity(path: str) -> tuple[str, str] | None:
    """The translation key and the German name of one of the numbers."""
    return setting_tables.number_identity(_NUMBERS, path)


def selection_key(policy: object) -> str | None:
    """The translation key of one of the selections, else None."""
    return next((key for item, key in _SELECTIONS if item is policy), None)


def is_selection_path(path: str) -> bool:
    """Whether a path is one of the selections of this module."""
    return any(
        re.fullmatch(pattern, path)
        for pattern in (LOW_NOISE_MODE_PATTERN, POOL_MODE_PATTERN)
    )


def icon(path: str) -> str | None:
    """The icon of a setting of this module, else None."""
    return setting_tables.icon(_ICONS, path)


# Diagnostics: one entry per function with the pattern of its path.
_FUNCTIONS: Final = (
    ("silent_power_reduction", POWER_REDUCTION_PATTERN),
    ("silent_start_time", START_TIME_PATTERN),
    ("silent_stop_time", STOP_TIME_PATTERN),
    ("low_noise_mode", LOW_NOISE_MODE_PATTERN),
    ("low_noise_duration", LOW_NOISE_DURATION_PATTERN),
    ("pool_setpoint", POOL_SETPOINT_PATTERN),
    ("pool_mode", POOL_MODE_PATTERN),
)


def diagnostics(resources: Mapping[str, Resource]) -> dict[str, dict[str, int]]:
    """Counts only, per function: how many paths the gateway reports, how many
    are writable, and how many advertise a list or limits. No paths, no
    values."""
    return setting_tables.diagnostics(_FUNCTIONS, resources)
