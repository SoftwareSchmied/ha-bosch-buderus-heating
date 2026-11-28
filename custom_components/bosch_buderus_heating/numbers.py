"""Shared helpers for numbers that are written to a device.

``snap_to_grid`` moves a value set in another unit onto the device's grid.
Home Assistant converts a target set in °F into the device's unit (70 °F is
21.11 °C), which never lies exactly on a grid in °C; the nearest grid value is
written instead. A maximum (or minimum) that is not on the grid itself must
not turn a value within the limits into a refusal: when the nearest grid value
lies just beyond such a limit, the last grid value within it is taken. A value
outside the limits stays outside and is refused by the write rules.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import math
from typing import Final

# The tolerance of a comparison with a limit (float noise of a conversion).
LIMIT_TOLERANCE: Final = 1e-7


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def snap_to_grid(
    value: float,
    base: float,
    step: float | None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    """``value`` on the nearest step counted from ``base``; unchanged without
    a usable step.

    With ``minimum``/``maximum``: a value within them stays within them.
    When the nearest grid value lies beyond a limit that is not on the grid,
    the last grid value within that limit is taken, if there is one.
    """
    if (
        step is None
        or not math.isfinite(step)
        or step <= 0
        or not math.isfinite(value)
        or not math.isfinite(base)
    ):
        return value
    snapped = round(base + round((value - base) / step) * step, 6)
    low = minimum if _finite(minimum) else None
    high = maximum if _finite(maximum) else None
    if (
        high is not None
        and snapped > high + LIMIT_TOLERANCE
        and value <= high + LIMIT_TOLERANCE
    ):
        below = round(base + math.floor((high - base) / step + 1e-9) * step, 6)
        if low is None or below >= low - LIMIT_TOLERANCE:
            snapped = below
    elif (
        low is not None
        and snapped < low - LIMIT_TOLERANCE
        and value >= low - LIMIT_TOLERANCE
    ):
        above = round(base + math.ceil((low - base) / step - 1e-9) * step, 6)
        if high is None or above <= high + LIMIT_TOLERANCE:
            snapped = above
    return snapped
