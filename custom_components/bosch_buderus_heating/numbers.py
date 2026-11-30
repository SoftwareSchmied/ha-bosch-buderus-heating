"""Shared helpers for the numbers of a reading and of a value written.

``finite``, ``finite_number`` and ``finite_number_or_text`` are the one check
of a number in a reading: never a boolean, never NaN or infinity, and never a
whole number beyond the range of a float (an integer of 400 digits gives no
error, only no number). The local data port's numbers are exact (``Decimal``,
``local_api.json``): ``finite_number`` and ``finite_number_or_text`` take them
as a float, ``finite`` does not (it promises an int or float).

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
from decimal import Decimal
from typing import Final, TypeGuard

# The tolerance of a comparison with a limit (float noise of a conversion).
LIMIT_TOLERANCE: Final = 1e-7


def finite(value: object) -> TypeGuard[int | float]:
    """A number a float can hold: an int or float, no bool, no NaN or
    infinity and no whole number beyond the range of a float."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def finite_number(value: object) -> float | None:
    """The value as a float when it is a ``finite`` number or a finite
    ``Decimal`` a float can hold, else None."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    return float(value) if finite(value) else None


def finite_number_or_text(
    value: object, *, max_length: int | None = None
) -> float | None:
    """A ``finite`` number, or a text of one (at most ``max_length`` characters)
    as a float; else None."""
    if isinstance(value, str):
        if max_length is not None and len(value) > max_length:
            return None
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return finite_number(value)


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
