"""A setpoint reported as switched off (P10.2, P10.3).

A value equal to an entry "off" of the state list the gateway reports for a
value (``ResourceMetadata.off_values``) is the setpoint "off", not a
temperature: sensors and numbers show it as unknown with the attribute
``reported_state: off``, and the heating circuit climate shows no target.
There is no general rule that 0 or less means off.

The one exception: an iCom heating circuit whose operating mode offers no
"off" is switched off with the setpoint 0 of its current mode. On such a
circuit 0 on its room setpoints means "off" as well, without a state list.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .hc_controls_extra import room_influence_off
from .numbers import finite
from .pointt import Resource

REPORTED_STATE: Final = "reported_state"
OFF: Final = "off"
# The setpoint that switches off an iCom heating circuit without an
# operating mode "off".
ICOM_OFF_VALUE: Final = 0.0
_CIRCUIT_SETPOINT: Final = re.compile(
    r"^(/heatingCircuits/[^/]+)/"
    r"(?:currentRoomSetpoint|manualRoomSetpoint|temporaryRoomSetpoint)$"
)


def _number(resource: Resource) -> float | None:
    value = resource.value
    if not resource.has_value or not finite(value):
        return None
    return float(value)


def declared_off(resource: Resource) -> bool:
    """The value equals an entry "off" of its reported state list."""
    value = _number(resource)
    return value is not None and any(
        value == marker for marker in resource.metadata.off_values
    )


def mode_path(path: str) -> str | None:
    """The operating mode of the heating circuit whose room setpoint
    ``path`` is, else None."""
    match = _CIRCUIT_SETPOINT.fullmatch(path)
    return f"{match[1]}/operationMode" if match is not None else None


def mode_without_off(mode: Resource | None) -> bool:
    """A reading of a circuit's operating mode that advertises its modes,
    without "off"."""
    if (
        mode is None
        or not mode.has_value
        or not isinstance(mode.value, str)
        or mode.metadata.resource_type != "stringValue"
    ):
        return False
    allowed = mode.metadata.allowed_values
    return bool(allowed) and OFF not in allowed


def icom_circuit_off(resource: Resource, mode: Resource | None) -> bool:
    """0 on a room setpoint of an iCom heating circuit without the mode
    "off" (``mode``: the circuit's operating mode reading). The caller
    checks that the gateway is an iCom gateway."""
    value = _number(resource)
    return (
        value == ICOM_OFF_VALUE
        and mode is not None
        and mode.path == mode_path(resource.path)
        and mode_without_off(mode)
    )


def reported_off(
    resource: Resource, *, icom: bool = False, mode: Resource | None = None
) -> bool:
    """Whether the reading is the setpoint "off" (either rule), or a room
    influence of 0 (GA96 Q6: no room influence)."""
    return (
        declared_off(resource)
        or (icom and icom_circuit_off(resource, mode))
        or room_influence_off(resource)
    )


# The setpoint the off command writes in each operating mode.
_MODE_SETPOINTS: Final = {
    "auto": "temporaryRoomSetpoint",
    "manual": "manualRoomSetpoint",
}
OFF_REFUSAL: Final = "write_validation_failed"


def setpoint_of_mode(root: str, mode: object) -> str | None:
    """The setpoint path that switches the circuit off in this mode."""
    name = _MODE_SETPOINTS.get(mode) if isinstance(mode, str) else None
    return f"{root}/{name}" if name is not None else None


def icom_off_check(
    resource: Resource, value: object, readings: Mapping[str, Resource]
) -> str | None:
    """P10.3: the rule of the off command, against the current readings of
    the write: exactly 0, on the setpoint of the circuit's current mode,
    while its modes offer no "off"."""
    path = mode_path(resource.path)
    if path is None:
        return OFF_REFUSAL
    mode = readings.get(path)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or value != ICOM_OFF_VALUE
        or mode is None
        or not mode_without_off(mode)
        or setpoint_of_mode(path.rsplit("/", 1)[0], mode.value) != resource.path
    ):
        return OFF_REFUSAL
    return None


def off_attributes() -> dict[str, str]:
    """The attribute of a value reported as "off"."""
    return {REPORTED_STATE: OFF}
