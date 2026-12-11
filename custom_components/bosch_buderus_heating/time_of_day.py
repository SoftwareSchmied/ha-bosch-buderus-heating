"""Start times reported in minutes after midnight, shown as a time of day.

GA095 decision 4 B (2026-12-08): a few readings are a time of day in minutes
after midnight (``mins``, for example 210 for 03:30), not a duration. Their
sensor shows the time as "HH:MM" with the minutes as the attribute
``minutes_after_midnight``, without a unit, device class or statistics.

- The cloud of a K30/K40 heat pump (G1): the start time of the thermal
  disinfection (``/dhwCircuits/dhwN/tddayTime``) and the window of the
  silent mode (``/system/silentMode/startTime`` and ``stopTime``). Only a
  whole number in minutes (or without a unit) counts; 1440 is the end of the
  day ("24:00"). RV095: another unit (22 in hours) is unknown, never 00:22;
  minutes count in every spelling ("m", "Min", "MINUTES", "minute").
- A room controller (G3): the start time of the thermal disinfection
  (``/dhwCircuits/dhwN/thermalDisinfect/time``). Seconds in a fraction are
  cut off, like a clock shows them; 1440 is no start time.

Anything else is unknown, never a guess. Pure: no Home Assistant import.
"""

from __future__ import annotations

import math
import re
from typing import Final

from .rrc_dhw import DISINFECTION_TIME

ATTRIBUTE: Final = "minutes_after_midnight"
MINUTES_PER_DAY: Final = 24 * 60
# The units a start time may carry, in any letter case; a missing unit counts
# as minutes. The spellings of minutes of the unit contracts ("m", "mins") and
# the singular.
UNITS: Final = frozenset({"", "m", "min", "mins", "minute", "minutes"})
# G1: the times of the cloud of a K30/K40 heat pump, whole minutes.
CLOUD_TIMES: Final = re.compile(
    r"^(?:/dhwCircuits/[^/]+/tddayTime|/system/silentMode/(?:startTime|stopTime))$"
)
# The readings that are a time of day.
PATHS: Final[tuple[re.Pattern[str], ...]] = (DISINFECTION_TIME, CLOUD_TIMES)


def is_time_of_day_path(path: str) -> bool:
    """Whether a reading is a time of day in minutes after midnight."""
    return any(pattern.fullmatch(path) for pattern in PATHS)


def minutes(
    value: object,
    unit: str | None = None,
    *,
    whole: bool = False,
    end_of_day: bool = False,
) -> int | None:
    """The whole minutes after midnight of a reading, ``None`` for anything
    that is no time of the day (a text, a flag, another unit, a value outside
    0 to 1439, or to 1440 with ``end_of_day``). Seconds in a fraction are
    cut off, like a clock shows them; with ``whole`` a fraction is unknown."""
    if (unit or "").strip().casefold() not in UNITS:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or (whole and value != int(value)):
        return None
    last = MINUTES_PER_DAY if end_of_day else MINUTES_PER_DAY - 1
    if not 0 <= value < last + 1:
        return None
    return int(value)


def reading_minutes(path: str, value: object, unit: str | None) -> int | None:
    """The minutes after midnight of a time-of-day reading by the rule of its
    source: whole minutes up to the end of the day for the cloud of a K30/K40
    heat pump (G1), cut seconds before 24:00 in minutes for a room controller
    (G3)."""
    if CLOUD_TIMES.fullmatch(path):
        return minutes(value, unit, whole=True, end_of_day=True)
    return minutes(value, unit)


def text(value: int) -> str:
    """The time of day of whole minutes after midnight, as "HH:MM"."""
    hours, rest = divmod(value, 60)
    return f"{hours:02d}:{rest:02d}"
