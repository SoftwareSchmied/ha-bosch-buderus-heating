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


def full_hours_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """Refuse a duration that is no full hour where full hours apply.

    The controller comes from the current component list among the
    readings of the write (``/system/info``); without one only the limits
    decide.
    """
    hmi800 = icom_components(related.get(SYSTEM_INFO_PATH)).hmi800_hp_light
    if (
        not full_hours(resource.path, resource.metadata, hmi800_hp_light=hmi800)
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return None
    hours = value / FULL_HOUR
    return None if math.isclose(hours, round(hours), abs_tol=1e-9) else FULL_HOURS
