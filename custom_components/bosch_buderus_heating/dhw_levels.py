"""The hot water level that is active now (P09.1, X71).

The level of the mode (comfort, eco, eco+), in a schedule the level of the
current switch point (``currentTemperatureLevel``), and on a combination
boiler always comfort; none while hot water is off. The water heater's
temperature control writes this level, and the reset of a writable current
setpoint is confirmed by its setpoint.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from .hot_water_type import COMBINATION_BOILER, hot_water_type
from .pointt import Resource

# The levels by their wire code (``eco`` is Eco+).
LEVELS: Final = ("high", "low", "eco")
# Modes that follow a schedule: the level of the current switch point.
PROGRAM_MODES: Final = ("ownprogram", "HCprogram")
# The codes of hot water off, on every gateway.
OFF_CODES: Final = frozenset({"Off", "off", "Always_Off"})


def active_level(
    code: object, *, off: bool, combi: bool, current_level: object
) -> str | None:
    """The level that is active in the mode ``code``; None while hot water
    is off (``off``) or the level is off or not known."""
    if not isinstance(code, str) or off:
        return None
    if combi:
        return "high"
    if code in LEVELS:
        return code
    if code in PROGRAM_MODES and isinstance(current_level, str):
        return current_level if current_level in LEVELS else None
    return None


def level_setpoint(root: str, readings: Mapping[str, Resource]) -> float | None:
    """The setpoint of the level that is active now, from ``readings`` (the
    circuit's mode, its current level, its type and its levels); None when
    one of them is missing or no number."""
    mode = readings.get(f"{root}/operationMode")
    if mode is None or not mode.has_value:
        return None
    current = readings.get(f"{root}/currentTemperatureLevel")
    kind = readings.get(f"{root}/dhwType")
    level = active_level(
        mode.value,
        off=isinstance(mode.value, str) and mode.value in OFF_CODES,
        combi=hot_water_type(root, (), kind.value if kind is not None else None)
        == COMBINATION_BOILER,
        current_level=current.value
        if current is not None and current.metadata.resource_type == "stringValue"
        else None,
    )
    reading = readings.get(f"{root}/temperatureLevels/{level}") if level else None
    if reading is None or not reading.has_value:
        return None
    value = reading.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)
