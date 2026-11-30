"""Extra hot water of a combination boiler starts with one hour (P09.3).

A combination boiler heats extra hot water for a fixed hour. It is the same
kind the water heater shows (``hot_water_type``: ``dhwType`` "COMBI" in any
letter case, X94). Where such a circuit reports its
extra hot water duration and that duration can be set to 60 minutes now,
switching extra hot water on first sets the duration to 60 minutes and then
starts it, each as its own write that is read back. If the duration is
refused or not confirmed, nothing is started. Without such a duration only
the start is written, as on every other circuit. Expected, untested on a
real installation.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from .entity_resources import fresh_resource
from .hot_water_type import COMBINATION_BOILER, component_rows, hot_water_type
from .pointt import Resource, WriteValidationError
from .writes import (
    CHARGE_DURATION_POLICY,
    assess_control,
    context_of,
    validate_control_value,
)

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_CHARGE: Final = re.compile(r"^(/dhwCircuits/[^/]+)/charge$")
COMBI_DURATION: Final = 60.0
START: Final = "start"


def combi_duration(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str, value: object
) -> Resource | None:
    """The duration to set before ``value`` is written to ``path``: the
    current extra hot water duration of a combination boiler when extra hot
    water is started and 60 minutes can be written now; None otherwise."""
    match = _CHARGE.fullmatch(path)
    if match is None or value != START:
        return None
    root = match[1]
    resources = coordinator.resources or {}
    kind = resources.get(f"{root}/dhwType")
    rows = component_rows(resources.get("/system/info"))
    if (
        kind is None
        or not kind.has_value
        or hot_water_type(root, rows, kind.value) != COMBINATION_BOILER
    ):
        return None
    duration = fresh_resource(coordinator, f"{root}/chargeDuration")
    if duration is None or duration.references:
        return None
    context = context_of(coordinator)
    assessment = assess_control(duration, context)
    if not assessment.eligible or assessment.policy is not CHARGE_DURATION_POLICY:
        return None
    try:
        validate_control_value(duration, COMBI_DURATION, context)
    except WriteValidationError:
        return None
    return duration
