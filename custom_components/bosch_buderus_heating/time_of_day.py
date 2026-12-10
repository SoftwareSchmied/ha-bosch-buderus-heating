"""Start times reported as minutes after midnight (GA095 question 4 = B).

A few readings are a time of day in minutes after midnight (``mins``, for
example 210 for 03:30), not a duration. Their sensor shows the time as
"HH:MM" with the minutes as the attribute ``minutes_after_midnight``, without
a unit or device class. Pure: no Home Assistant import.
"""

from __future__ import annotations

import math
import re
from typing import Final

from .rrc_dhw import DISINFECTION_TIME

ATTRIBUTE: Final = "minutes_after_midnight"
MINUTES_PER_DAY: Final = 24 * 60
# The units a start time may carry; a missing unit counts as minutes.
UNITS: Final = frozenset({"", "mins", "min", "minutes"})
# The readings that are a start time: the thermal disinfection of a room
# controller's hot water circuit.
PATHS: Final[tuple[re.Pattern[str], ...]] = (DISINFECTION_TIME,)


def is_time_of_day_path(path: str) -> bool:
    """Whether a reading is a start time in minutes after midnight."""
    return any(pattern.fullmatch(path) for pattern in PATHS)


def minutes(value: object, unit: str | None = None) -> int | None:
    """The whole minutes after midnight of a reading, ``None`` for anything
    that is no time of the day (a text, a flag, a value outside 0 to 1439,
    another unit). Seconds in a fraction are cut off, like a clock shows
    them."""
    if (unit or "").strip().casefold() not in UNITS:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or not 0 <= value < MINUTES_PER_DAY:
        return None
    return int(value)


def text(value: int) -> str:
    """The time of day of whole minutes after midnight, as "HH:MM"."""
    hours, rest = divmod(value, 60)
    return f"{hours:02d}:{rest:02d}"
