"""The variable tariff of a K30/K40 as controls (P11.6, 0.9.3).

Where the gateway reports the settings of its variable tariff
(``/system/variableTariff/*``) as writable, they can be changed like in the
HomeCom Easy app:

- the heating setpoints: the mid-price setpoint and the absolute low-price and
  high-price setpoints. The gateway keeps the last two as deltas from the
  mid-price setpoint: low price = mid + ``ch/lowPriceDelta``, high price =
  mid - ``ch/highPriceDelta``. A new low-price or high-price setpoint writes
  its delta; a new mid-price setpoint writes the mid-price setpoint and then
  both deltas, so that the low-price and high-price setpoints stay where they
  were. All three are read again first and once more after the writes; the
  absolute setpoints are worked out again from that reading. When they do not
  match the input, the values read before are written back and the change
  ends with an error. The three numbers exist only while all three paths are
  writable and report both limits;
- the heating and hot water optimisation (``on``/``off``) and hot water at
  a high or a low price (``yes``/``no``) as switches, only with exactly
  these two advertised values;
- the tariff (``tariffId``) as a selection, only over a list the gateway
  advertises (without one it stays a reading).

Every control is a configuration entity of the system. The two
optimisations are enabled by default (X67); the other controls are created
disabled.
The readings stay as they were. Pure data without Home Assistant imports.
Expected, untested on a real installation.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from .i18n import localize
from .pointt import Resource
from .write_policies import EnumWritePolicy, NumberWritePolicy

ROOT: Final = "/system/variableTariff"
MID_PATH: Final = ROOT + "/ch/midPriceSetpoint"
LOW_DELTA_PATH: Final = ROOT + "/ch/lowPriceDelta"
HIGH_DELTA_PATH: Final = ROOT + "/ch/highPriceDelta"
SETPOINT_PATHS: Final = (MID_PATH, LOW_DELTA_PATH, HIGH_DELTA_PATH)
TARIFF_PATH: Final = ROOT + "/tariffId"
_STRING: Final = frozenset({"stringValue"})
# The step of a setpoint without an advertised one.
STEP: Final = 0.5
# Two setpoints closer than this are the same (float rounding).
TOLERANCE: Final = 1e-6

# Written only through the three numbers of this module (create_entity).
MID_POLICY: Final = NumberWritePolicy(
    r"^/system/variableTariff/ch/midPriceSetpoint$",
    "C",
    STEP,
    enabled_by_default=False,
    live_step=True,
    create_entity=False,
)
DELTA_POLICY: Final = NumberWritePolicy(
    r"^/system/variableTariff/ch/(?:low|high)PriceDelta$",
    "C",
    STEP,
    enabled_by_default=False,
    live_step=True,
    create_entity=False,
)


def _switch(
    pattern: str, on_value: str, off_value: str, *, enabled: bool = False
) -> EnumWritePolicy:
    return EnumWritePolicy(
        pattern,
        _STRING,
        frozenset({on_value, off_value}),
        known_only=True,
        options_rule="exact",
        on_value=on_value,
        off_value=off_value,
        enabled_by_default=enabled,
    )


# X67: the two optimisations are enabled by default; the price switches,
# the tariff and the setpoints stay disabled.
CH_OPTIMIZATION_POLICY: Final = _switch(
    r"^/system/variableTariff/ch/optimization$", "on", "off", enabled=True
)
DHW_OPTIMIZATION_POLICY: Final = _switch(
    r"^/system/variableTariff/dhw/optimization$", "on", "off", enabled=True
)
DHW_HIGH_PRICE_POLICY: Final = _switch(
    r"^/system/variableTariff/dhw/highPriceEnable$", "yes", "no"
)
DHW_LOW_PRICE_POLICY: Final = _switch(
    r"^/system/variableTariff/dhw/lowPriceEnable$", "yes", "no"
)
# Only over the advertised list (freely written text could be a wrong value).
TARIFF_POLICY: Final = EnumWritePolicy(
    r"^/system/variableTariff/tariffId$",
    _STRING,
    frozenset(),
    current_required=True,
    enabled_by_default=False,
)

ENUM_POLICIES: Final = (
    CH_OPTIMIZATION_POLICY,
    DHW_OPTIMIZATION_POLICY,
    DHW_HIGH_PRICE_POLICY,
    DHW_LOW_PRICE_POLICY,
    TARIFF_POLICY,
)
NUMBER_POLICIES: Final = (MID_POLICY, DELTA_POLICY)
_SWITCHES: Final = (
    (CH_OPTIMIZATION_POLICY, "vtn_ch_optimization"),
    (DHW_OPTIMIZATION_POLICY, "vtn_dhw_optimization"),
    (DHW_HIGH_PRICE_POLICY, "vtn_dhw_high_price_enable"),
    (DHW_LOW_PRICE_POLICY, "vtn_dhw_low_price_enable"),
)
SELECTION_KEY: Final = "vtn_tariff_id"


def switch_key(policy: object) -> str | None:
    """The translation key of one of the switches, else None."""
    return next((key for item, key in _SWITCHES if item is policy), None)


def switch_label(policy: object, language: object) -> str | None:
    """The name of an optimisation switch, which says what it optimises
    (heating or hot water both report ``optimization``); None for any other
    switch, which keeps the name of its reading."""
    if policy is CH_OPTIMIZATION_POLICY:
        return localize(
            language, "Tarifoptimierung Heizen", "Tariff optimization heating"
        )
    if policy is DHW_OPTIMIZATION_POLICY:
        return localize(
            language, "Tarifoptimierung Warmwasser", "Tariff optimization hot water"
        )
    return None


def selection_key(policy: object) -> str | None:
    """The translation key of the tariff selection, else None."""
    return SELECTION_KEY if policy is TARIFF_POLICY else None


class Setpoint(StrEnum):
    """The three numbers of the heating setpoints."""

    MID = "mid"
    LOW = "low"
    HIGH = "high"


TRANSLATION_KEYS: Final[Mapping[Setpoint, str]] = {
    Setpoint.MID: "vtn_mid_price_setpoint",
    Setpoint.LOW: "vtn_low_price_setpoint",
    Setpoint.HIGH: "vtn_high_price_setpoint",
}
# The last part of the unique ID (the absolute setpoints have no path).
UNIQUE_SUFFIXES: Final[Mapping[Setpoint, str]] = {
    Setpoint.MID: "system:variableTariff:ch:midPriceSetpoint:control",
    Setpoint.LOW: "system:variableTariff:ch:lowPriceSetpoint:control",
    Setpoint.HIGH: "system:variableTariff:ch:highPriceSetpoint:control",
}


def _number(resource: Resource | None) -> float | None:
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


@dataclass(frozen=True, slots=True)
class Setpoints:
    """The mid-price setpoint and the two deltas as the gateway keeps them."""

    mid: float
    low_delta: float
    high_delta: float

    @property
    def low(self) -> float:
        return _round(self.mid + self.low_delta)

    @property
    def high(self) -> float:
        return _round(self.mid - self.high_delta)

    def value(self, setpoint: Setpoint) -> float:
        return {
            Setpoint.MID: self.mid,
            Setpoint.LOW: self.low,
            Setpoint.HIGH: self.high,
        }[setpoint]

    def same_as(self, other: Setpoints) -> bool:
        """The same absolute setpoints (mid, low and high)."""
        return all(
            abs(self.value(item) - other.value(item)) <= TOLERANCE for item in Setpoint
        )


def _round(value: float) -> float:
    """Away from float noise (23 - 21.5 stays 1.5, 22.3 - 21 is 1.3)."""
    return round(value, 6)


def setpoints(readings: Mapping[str, Resource | None]) -> Setpoints | None:
    """The three values of these readings; None while one is missing."""
    mid, low, high = (_number(readings.get(path)) for path in SETPOINT_PATHS)
    if mid is None or low is None or high is None:
        return None
    return Setpoints(mid, low, high)


def target(setpoint: Setpoint, value: float, current: Setpoints) -> Setpoints:
    """The values after setting one absolute setpoint: a new mid-price
    setpoint keeps the low-price and high-price setpoints where they are.
    No value carries float noise (21.999999999999996 is 22)."""
    value = _round(value)
    if setpoint is Setpoint.MID:
        return Setpoints(
            value, _round(current.low - value), _round(value - current.high)
        )
    if setpoint is Setpoint.LOW:
        return Setpoints(current.mid, _round(value - current.mid), current.high_delta)
    return Setpoints(current.mid, current.low_delta, _round(current.mid - value))


def writes(
    setpoint: Setpoint, value: float, current: Setpoints
) -> tuple[tuple[str, float], ...]:
    """The requests, in the order of the app (mid, low delta, high delta);
    a value that stays the same is not sent."""
    after = target(setpoint, value, current)
    return tuple(
        (path, new)
        for path, new, old in (
            (MID_PATH, after.mid, current.mid),
            (LOW_DELTA_PATH, after.low_delta, current.low_delta),
            (HIGH_DELTA_PATH, after.high_delta, current.high_delta),
        )
        if abs(new - old) > TOLERANCE
    )


def limits(
    setpoint: Setpoint, readings: Mapping[str, Resource | None]
) -> tuple[float, float] | None:
    """The range of a number: the limits of the mid-price setpoint, else the
    limits of its delta around the current mid-price setpoint."""
    mid = readings.get(MID_PATH)
    mid_value = _number(mid)
    path = {
        Setpoint.MID: MID_PATH,
        Setpoint.LOW: LOW_DELTA_PATH,
        Setpoint.HIGH: HIGH_DELTA_PATH,
    }[setpoint]
    resource = readings.get(path)
    if resource is None:
        return None
    low, high = resource.metadata.minimum, resource.metadata.maximum
    if low is None or high is None:
        return None
    if setpoint is Setpoint.MID:
        return low, high
    if mid_value is None:
        return None
    if setpoint is Setpoint.LOW:
        return _round(mid_value + low), _round(mid_value + high)
    return _round(mid_value - high), _round(mid_value - low)


def is_control_path(path: str) -> bool:
    """Whether a path is one of the settings of this module."""
    return path in SETPOINT_PATHS or any(
        re.fullmatch(policy.path_pattern, path) for policy in ENUM_POLICIES
    )
