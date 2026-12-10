"""Start times reported in minutes after midnight, shown as a time of day.

G1 (GA095, decision 4 B of 2026-12-08): the gateway reports the start time of
the thermal disinfection and the window of the silent mode as a number of
minutes after midnight. Their sensors show it as "HH:MM", with the minutes as
the attribute ``minutes_after_midnight``. A whole number from 0 to 1440
is a time (1440 is the end of the day, "24:00"); anything else is unknown,
never a guess. Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import math
from typing import Final

MINUTES_PER_DAY: Final = 1440
ATTRIBUTE: Final = "minutes_after_midnight"


def minutes_after_midnight(value: object) -> int | None:
    """The whole minutes after midnight of a reading, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or value != int(value):
        return None
    minutes = int(value)
    return minutes if 0 <= minutes <= MINUTES_PER_DAY else None


def text(value: object) -> str | None:
    """The reading as "HH:MM", else None."""
    minutes = minutes_after_midnight(value)
    if minutes is None:
        return None
    hours, rest = divmod(minutes, 60)
    return f"{hours:02d}:{rest:02d}"
