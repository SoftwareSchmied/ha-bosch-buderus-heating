"""Narrow contracts for ConnectKey heating and cooling zone controls."""

from __future__ import annotations

import math
import re
from functools import lru_cache

from .pointt import Resource
from .resource_catalog import additional_app_value

ZONE_MODE_PATTERN = r"^/zones/zone[^/:]+/(?:heating|cooling)/operationMode$"
ZONE_MANUAL_PATTERN = r"^/zones/zone[^/:]+/(?:heating|cooling)/manualRoomSetpoint$"
ZONE_TEMPORARY_PATTERN = (
    r"^/zones/zone[^/:]+/(?:heating|cooling)/temporaryRoomSetpoint$"
)
_ZONE_TEMPORARY = re.compile(ZONE_TEMPORARY_PATTERN)
ZONE_MODES = frozenset({"off", "manual", "auto"})
# S-29: the modes in the letter cases a zone may report them in; read like
# the lower case ones, and written only as offered.
ZONE_MODE_SPELLINGS = frozenset(
    spelling
    for mode in ZONE_MODES
    for spelling in (mode, mode.upper(), mode.capitalize())
)
_ZONE_CONTROLS = (re.compile(ZONE_MODE_PATTERN), re.compile(ZONE_MANUAL_PATTERN))


@lru_cache(maxsize=4096)
def is_zone_control(path: str) -> bool:
    """Keep RRC, legacy paths and temporary schedule overrides outside."""
    return any(pattern.fullmatch(path) for pattern in _ZONE_CONTROLS)


def is_zone_temporary(path: str) -> bool:
    """A zone's temporary setpoint; only the zone climate writes it."""
    return _ZONE_TEMPORARY.fullmatch(path) is not None


def zone_mode(value: object) -> str | None:
    """S-29: a zone mode in any letter case as "off", "manual" or "auto";
    None for any other value."""
    if not isinstance(value, str):
        return None
    mode = value.strip().casefold()
    return mode if mode in ZONE_MODES else None


def zone_control_issue(resource: Resource) -> str | None:
    """Validate each response using the same scalar rules as its sensor.

    S-29: a mode is read in any letter case, and a mode the zone does not
    offer now is still a valid reading (it is shown; only offered modes are
    written).
    """
    if resource.has_values:
        return "unsupported_schema"
    if additional_app_value(resource) is None:
        return "invalid_zone_reading"
    if resource.path.endswith("/operationMode"):
        if zone_mode(resource.value) is None:
            return "unknown_zone_mode"
    elif not resource.metadata.step_size_valid or (
        resource.metadata.step_size is not None
        and (
            not math.isfinite(resource.metadata.step_size)
            or resource.metadata.step_size <= 0
        )
    ):
        return "invalid_step"
    return None
