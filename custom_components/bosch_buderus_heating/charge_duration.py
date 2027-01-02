"""The unit of the extra hot water duration is not settled on every gateway.

A room controller on a KM200 reports the duration in "mins" with limits
such as 225 to 960 (15 minutes would be 225, one hour 900), which suggests
a raw value in units of a fifteenth of a minute. Nothing confirms the scale
and no conversion is guessed: the control is created disabled, so it is
never written by accident, and the documentation lists it as unclear.

Where the shortest duration is an hour or more, or the system has the
controller HMI800 HP Light, the duration is set in full hours (P09.2).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Final

from .legacy_holidays import SYSTEM_INFO_PATH, icom_components
from .pointt import Resource, ResourceMetadata
from .pointt.models import JsonScalar

_PATH: Final = re.compile(r"^/dhwCircuits/[^/]+/chargeDuration$")
_MINUTES: Final = frozenset({"min", "mins", "minute", "minutes"})
# The shortest extra charge a plant offers is some minutes; a lower limit of
# two hours or more in "mins" cannot be a count of minutes.
UNCLEAR_MINIMUM: Final = 120.0
# P09.2: from a shortest duration of one hour on, and on a system with the
# controller HMI800 HP Light, the duration is set in full hours.
FULL_HOUR: Final = 60.0
FULL_HOURS: Final = "extra_hot_water_full_hours"
# X93: otherwise the duration is set in steps of 15 minutes.
QUARTER_HOUR: Final = 15.0


def _in_minutes(path: str, metadata: ResourceMetadata) -> bool:
    return (
        _PATH.fullmatch(path) is not None
        and isinstance(metadata.unit, str)
        and metadata.unit.strip().casefold() in _MINUTES
    )


def scale_is_unclear(path: str, metadata: ResourceMetadata) -> bool:
    """The duration reports minutes with a lower limit of two hours or more."""
    return (
        _in_minutes(path, metadata)
        and metadata.minimum is not None
        and metadata.minimum >= UNCLEAR_MINIMUM
    )


def hour_bounds(metadata: ResourceMetadata) -> tuple[float, float] | None:
    """The first and the last full hour within the limits, in minutes; None
    without limits or without a full hour between them."""
    minimum, maximum = metadata.minimum, metadata.maximum
    if (
        minimum is None
        or maximum is None
        or not math.isfinite(minimum)
        or not math.isfinite(maximum)
    ):
        return None
    low = math.ceil(minimum / FULL_HOUR - 1e-9) * FULL_HOUR
    high = math.floor(maximum / FULL_HOUR + 1e-9) * FULL_HOUR
    return (low, high) if low <= high else None


def full_hours(
    path: str, metadata: ResourceMetadata, *, hmi800_hp_light: bool = False
) -> bool:
    """P09.2: whether the extra hot water duration is set in full hours.

    A duration in minutes whose shortest value is one hour or more, or any
    such duration on a system with the controller HMI800 HP Light; there
    must be at least one full hour within the limits.
    """
    return (
        _in_minutes(path, metadata)
        and metadata.minimum is not None
        and (metadata.minimum >= FULL_HOUR or hmi800_hp_light)
        and hour_bounds(metadata) is not None
    )


def duration_grid_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """Refuse a duration off its grid: no full hour where full hours apply
    (P09.2), otherwise (X93) no multiple of 15 minutes, counted from 0 or
    from the shortest duration. S-13: with a shortest duration below an
    hour, also full hours plus a multiple of the shortest duration that
    leaves room for it in the hour (h·60 + k·min, the minutes 0 to
    60 - min), the grid the app offers. Only for a duration in minutes whose
    scale is clear; anything else is left to the limits.

    The controller comes from the current component list among the
    readings of the write (``/system/info``); without one only the limits
    decide about full hours.
    """
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return None
    hmi800 = icom_components(related.get(SYSTEM_INFO_PATH)).hmi800_hp_light
    if full_hours(resource.path, resource.metadata, hmi800_hp_light=hmi800):
        return None if _on_grid(value, FULL_HOUR) else FULL_HOURS
    metadata = resource.metadata
    if not _in_minutes(resource.path, metadata) or scale_is_unclear(
        resource.path, metadata
    ):
        return None
    minimum = metadata.minimum
    if _on_grid(value, QUARTER_HOUR) or (
        minimum is not None
        and math.isfinite(minimum)
        and (_on_grid(value - minimum, QUARTER_HOUR) or _on_hour_grid(value, minimum))
    ):
        return None
    return "write_validation_failed"


def _on_hour_grid(value: float, minimum: float) -> bool:
    """S-13: full hours plus k times the shortest duration (below an hour),
    the minutes within the hour from 0 to 60 minus the shortest duration."""
    if not 0 < minimum < FULL_HOUR:
        return False
    minutes = value - math.floor(value / FULL_HOUR + 1e-9) * FULL_HOUR
    if minutes < 0:
        minutes = 0.0
    return minutes <= FULL_HOUR - minimum + 1e-9 and _on_grid(minutes, minimum)


def _on_grid(value: float, step: float) -> bool:
    ticks = value / step
    return math.isclose(ticks, round(ticks), abs_tol=1e-9)
