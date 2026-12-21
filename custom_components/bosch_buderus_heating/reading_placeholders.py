"""Values that are no reading: placeholders and, on iCom gateways, values
outside a plausible range.

A gateway reports some values that stand for "no measurement" rather than a
reading. Only unambiguous ones count here, so that no real measurement is
lost:

* a temperature of ±3276.7, ±3276.8, 32767, ±32768 (whole or decimal; 32768
  marks a short circuit of a sensor such as TC1);
* the air quality of a ventilation zone (``maxIndoorAirQuality``) below 0 or
  65535;
* the humidity of a ventilation zone (``maxRelativeHumidity``) outside 0 to
  100 % (0 and 100 are valid).

On an iCom gateway (KM200, KM100, KM50, MB LAN 2, ...) a reading is also shown
as unknown outside a plausible range: a temperature outside -100 to 200 °C
(flue gas, chimney and burner temperatures excepted; a solar collector only
below -100 °C), a negative percentage and a pressure outside 0 to 20 bar.
S-30: a temperature whose answer lists its states (``state``, such as the
open and short circuit of a sensor) has no range: only those states are no
reading. Other gateways keep every other value.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from typing import Final

from .numbers import finite_number as _number
from .unit_contracts import PRESSURE_UNITS, TEMPERATURE_UNITS

TEMPERATURE_PLACEHOLDERS: Final = frozenset(
    {3276.7, -3276.7, 3276.8, -3276.8, 32767.0, 32768.0, -32768.0}
)
AIR_QUALITY_UNKNOWN: Final = 65535
_AIR_QUALITY: Final = re.compile(r"/ventilation/zone[^/]+/maxIndoorAirQuality")
_VENTILATION_HUMIDITY: Final = re.compile(r"/ventilation/zone[^/]+/maxRelativeHumidity")

# The plausible range on iCom gateways, in °C and bar.
ICOM_TEMPERATURE_RANGE_C: Final = (-100.0, 200.0)
ICOM_PRESSURE_RANGE_BAR: Final = (0.0, 20.0)
# Flue gas, chimney and burner temperatures can lie above 200 °C.
_HOT_TEMPERATURES: Final = re.compile(r"fluegas|abgas|burner|chimney", re.IGNORECASE)
# A solar collector at standstill can lie far above 200 °C; only the lower
# bound holds for it.
_COLLECTOR: Final = re.compile(r"collector", re.IGNORECASE)
# P98: the gas air pressure of a burner is a small pressure difference, which
# may lie below 0; the range of the water pressure does not hold for it.
_PRESSURE_DIFFERENCE: Final = re.compile(r"/heatSources/gasAirPressure")
_PRESSURE_TO_BAR: Final = {
    "bar": 1.0,
    "mbar": 0.001,
    "hPa": 0.001,
    "kPa": 0.01,
    "Pa": 0.00001,
}


def is_placeholder(path: str, unit: str | None, value: object) -> bool:
    """Whether a reported value is an unambiguous placeholder, not a reading.

    ``unit`` is the unit as reported (any reviewed temperature spelling); the
    rule applies to every gateway.
    """
    number = _number(value)
    if number is None:
        return False
    if TEMPERATURE_UNITS.get(unit or "") is not None:
        return number in TEMPERATURE_PLACEHOLDERS
    if _AIR_QUALITY.fullmatch(path):
        return number < 0 or number == AIR_QUALITY_UNKNOWN
    if _VENTILATION_HUMIDITY.fullmatch(path):
        return not 0 <= number <= 100
    return False


def has_state_list(metadata: object) -> bool:
    """S-30: whether the answer of a reading lists numeric states (error
    markers such as open or short circuit, or an off value)."""
    return bool(
        getattr(metadata, "numeric_error_values", ())
        or getattr(metadata, "off_values", ())
    )


def outside_icom_range(
    path: str, unit: str | None, value: object, *, states: bool = False
) -> bool:
    """Whether a reading of an iCom gateway lies outside its plausible range.

    ``unit`` is the unit the reading is shown in: °C or °F for a temperature
    (a kelvin value is a difference and has no range here), "%" or a
    pressure unit (bar, mbar, hPa, kPa, Pa). ``states``: the answer lists
    its states (``has_state_list``); a temperature then has no range, its
    states are left out by the caller (S-30).
    """
    number = _number(value)
    if number is None:
        return False
    temperature = TEMPERATURE_UNITS.get(unit or "")
    if temperature in {"°C", "°F"}:
        if states or _HOT_TEMPERATURES.search(path):
            return False
        celsius = (number - 32.0) * 5 / 9 if temperature == "°F" else number
        low, high = ICOM_TEMPERATURE_RANGE_C
        if _COLLECTOR.search(path):
            return celsius < low
        return not low <= celsius <= high
    if unit == "%":
        return number < 0
    if (scale := _PRESSURE_TO_BAR.get(PRESSURE_UNITS.get(unit or "", ""))) is not None:
        if _PRESSURE_DIFFERENCE.fullmatch(path):
            return False
        low, high = ICOM_PRESSURE_RANGE_BAR
        return not low <= number * scale <= high
    return False
