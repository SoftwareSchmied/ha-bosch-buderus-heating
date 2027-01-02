"""Hybrid plants: the control strategy and the energy prices as controls.

Pure data without Home Assistant imports, like ``write_policies``. The
generic write registry (``writes``) lists the two policies, so every write
goes through the same validated transaction: the setting is read again
right before the one request, then read back, never repeated.

What a hybrid plant reports (``/heatSources/hybrid/controlStrategy`` and
``/system/energyTariff/*``) is expected. Nothing here is confirmed on a
real installation yet; the strategy is enabled by default (X67), the
prices are created disabled.

* The strategy is a select over the advertised values the integration knows
  (an unknown value is never offered). Without ``allowedValues`` or with an
  empty list it offers the two basic strategies ``cost`` and
  ``maxRenewableShare`` (0.9.3); a current value that is neither shows as
  unknown. With fewer than two usable advertised values there is no control.
* The prices are numbers on the grid and within the limits the plant
  reports. A limit the plant does not report counts as 0 (lower) or 1000
  (upper) (S-01: offered like the app, which takes 0 and no upper limit;
  1000 is the narrower range). The step is the reported one, else 0.01. A
  value off the grid is refused, not rounded: the plant would store it
  rounded and the read-back would never confirm it. The unit is the one
  the plant reports, no unit when it reports none; nothing is converted.
* Gas and oil (0.9.3): on a K30/K40 and every other gateway each reported
  price, gas and oil also at the same time. On a room controller the heat
  source type decides: an oil hybrid offers the oil price and no gas price,
  a gas hybrid the gas price and no oil price, as long as its own price is
  reported; without a known fuel both. The feed-in tariff is the PV price
  (``energyTariff/pv``).
* The bivalence point and the price reminder are settings of their own
  (``hybrid_settings``).
* An XCU hybrid manager on a K30/K40 with a gateway firmware older than
  14.00.00 (``hybrid_gateway_update``): the strategy and the prices are not
  offered and not written until the gateway is updated (0.9.3).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Final

from .control_gaps import gaps_from
from .pointt import Resource, WriteValidationError
from .rrc_energy import HEAT_SOURCE_TYPE_PATH
from .write_policies import EnumWritePolicy, NumberWritePolicy

STRATEGY_PATH: Final = "/heatSources/hybrid/controlStrategy"
ELECTRICITY_PATH: Final = "/system/energyTariff/electricity"
GAS_PATH: Final = "/system/energyTariff/gas"
OIL_PATH: Final = "/system/energyTariff/oil"
FEED_IN_PATH: Final = "/system/energyTariff/pv"
PRICE_PATHS: Final = (ELECTRICITY_PATH, GAS_PATH, OIL_PATH, FEED_IN_PATH)
# The section of the prices; when it is missing as a whole, the repair notice
# names the price controls below it.
TARIFF_PATH: Final = "/system/energyTariff"
CONTROL_PATHS: Final = frozenset({STRATEGY_PATH, *PRICE_PATHS})

# The wire value of each strategy and the option key Home Assistant shows
# (lowercase, as the translation files need it). The meaning of each:
# "heatPumpOnly" is not "heat pump only" (the boiler still
# helps when the heat pump does not suffice) and "boilerOnly" switches the
# heat pump off.
STRATEGY_KEYS: Final[Mapping[str, str]] = {
    "cost": "cost",
    "maxRenewableShare": "max_renewable_share",
    "heatPumpOnly": "heat_pump_preferred",
    "environment": "environment",
    "boilerOnly": "boiler_only",
    "bivalentAlternativeMode": "bivalent_alternative",
    # A second spelling of the same strategy on some controllers.
    "bivalent_alternative": "bivalent_alternative",
}
STRATEGIES: Final = tuple(STRATEGY_KEYS)

TRANSLATION_KEY: Final = "hybrid_control_strategy"
PRICE_KEYS: Final[Mapping[str, str]] = {
    ELECTRICITY_PATH: "hybrid_electricity_price",
    GAS_PATH: "hybrid_gas_price",
    OIL_PATH: "hybrid_oil_price",
    FEED_IN_PATH: "hybrid_feed_in_price",
}

# Both limits must lie in this range (a price per kWh in any currency); a
# limit the plant does not report counts as the end of this range (S-01).
PRICE_RANGE: Final = (0.0, 1000.0)
# The step of a price without an advertised one.
PRICE_STEP: Final = 0.01

STRATEGY_POLICY: Final = EnumWritePolicy(
    r"^/heatSources/hybrid/controlStrategy$",
    frozenset({"stringValue"}),
    frozenset(STRATEGIES),
    known_only=True,
    min_options=2,
    # P11.8: the two basic strategies without a list of the plant.
    fallback_options=("cost", "maxRenewableShare"),
    fallback_any_current=True,
)
PRICE_POLICY: Final = NumberWritePolicy(
    r"^/system/energyTariff/(?:electricity|gas|oil|pv)$",
    "",
    PRICE_STEP,
    enabled_by_default=False,
    strict_grid=True,
    free_unit=True,
    plausible_range=PRICE_RANGE,
    fallback_bounds=PRICE_RANGE,
)

_SAFE_UNIT = re.compile(r"[\w%./°€$£ -]{1,16}")
_SAFE_TOKEN = re.compile(r"[A-Za-z0-9_-]{1,32}")


def is_price_path(path: str) -> bool:
    """Whether ``path`` is one of the energy price settings."""
    return path in PRICE_PATHS


def prices_explained(strategy: Resource | None) -> bool:
    """#138: whether the strategy explains energy prices the gateway does not
    offer: a strategy is reported and it is not ``cost`` (in any case). An
    MX300 offered no prices with ``maxRenewableShare``; a few minutes after
    the switch to ``cost`` they came back. Without a reported strategy
    nothing is explained.

    The coordinator passes the last reading of the strategy: one the gateway
    stops answering while running keeps explaining with its last value until
    the next start; a start without it finds no strategy, so nothing is
    explained then."""
    if strategy is None or not strategy.has_value:
        return False
    value = strategy.value
    if not isinstance(value, str) or not value.strip():
        return False
    return value.strip().casefold() != "cost"


def counts_as_price(path: str) -> bool:
    """#138: a missing path the strategy explains: a price, or the section of
    the prices as a whole (the repair notice names the prices below it)."""
    return path in PRICE_PATHS or path == TARIFF_PATH


def price_gaps_from(
    gaps: Mapping[str, datetime], explained: datetime | None
) -> dict[str, datetime]:
    """#138: count price gaps from the last time they were explained."""
    if explained is None:
        return dict(gaps)
    return gaps_from(
        gaps,
        {path: explained for path in gaps if counts_as_price(path)},
    )


# P11.10: the date of the energy price reminder counts only while the
# reminder is on ("on" or "true" in any case) and a date is set.
REMINDER_DATE_PATH: Final = "/heatSources/hybrid/reminderDate"
REMINDER_ENABLE_PATH: Final = "/heatSources/hybrid/reminderEnable"
_REMINDER_ON: Final = frozenset({"on", "true"})
_NO_DATE: Final = frozenset({"", "0000-00-00"})


def reminder_date_shown(date: object, enable: Resource | None) -> bool:
    """Whether the reminder date is shown: ``enable`` is a current reading
    of the reminder that is on, and the date is set (not empty, not the
    placeholder 0000-00-00). The date itself is never reformatted."""
    if not isinstance(date, str) or date.strip() in _NO_DATE:
        return False
    if enable is None or not enable.has_value:
        return False
    value = enable.value
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.casefold() in _REMINDER_ON


# P11.7: the fuel a heat source type of a room controller names.
_FUELS: Final[Mapping[str, str]] = {"hybridoil": "oil", "hybridgas": "gas"}


def heat_source_fuel(readings: Mapping[str, Resource]) -> str | None:
    """``oil`` or ``gas`` as the heat source type names it (``Hybrid_Oil``,
    ``Hybrid_Gas`` in any spelling), else None (also a plain ``Hybrid``)."""
    resource = readings.get(HEAT_SOURCE_TYPE_PATH)
    value = resource.value if resource is not None and resource.has_value else None
    if not isinstance(value, str):
        return None
    return _FUELS.get(re.sub(r"[^a-z]", "", value.casefold()))


class HybridGatewayUpdateRequired(WriteValidationError):
    """P11.9: the gateway needs a firmware update before the hybrid settings
    can be changed; nothing is sent."""


UPDATE_REQUIRED_KEY: Final = "hybrid_gateway_update_required"


def offered(
    path: str,
    readings: Mapping[str, Resource],
    *,
    rrc_plant: bool = False,
    update_required: bool | None = False,
) -> bool:
    """Whether a control of ``path`` is offered with these readings.

    Gas and oil: each reported price; only on a room controller
    (``rrc_plant``) whose heat source type names a fuel, the other fuel's
    price is left out while the price of its own fuel is reported. With
    ``update_required`` (P11.9) neither the strategy nor a price. Every
    other path is not decided here.
    """
    if update_required is True and path in CONTROL_PATHS:
        return False
    if not rrc_plant or path not in (GAS_PATH, OIL_PATH):
        return True
    fuel = heat_source_fuel(readings)
    if fuel is None:
        return True
    own, other = (OIL_PATH, GAS_PATH) if fuel == "oil" else (GAS_PATH, OIL_PATH)
    return not (path == other and own in readings)


def display_unit(unit: str | None) -> str | None:
    """The unit a price shows: the reported one, none when it is empty or
    not plain text (control characters, too long)."""
    if unit is None:
        return None
    text = unit.strip()
    return text if _SAFE_UNIT.fullmatch(text) else None


def _unit_class(unit: str | None) -> str:
    if unit is None:
        return "none"
    if not unit.strip():
        return "empty"
    return "text" if display_unit(unit) is not None else "other"


def _finite(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def diagnostics(resource: Resource) -> dict[str, object]:
    """What the diagnostics add for these paths: never a price or the
    current strategy, only the reported limits, step, unit class and the
    advertised strategies as plain tokens."""
    metadata = resource.metadata
    if resource.path == STRATEGY_PATH:
        tokens = sorted(
            {
                value
                for value in metadata.allowed_values
                if isinstance(value, str) and _SAFE_TOKEN.fullmatch(value)
            }
        )
        return {
            "advertised_options": tokens[:16],
            "advertised_option_count": len(metadata.allowed_values),
            "known_strategies": sorted(STRATEGIES),
        }
    return {
        "unit_class": _unit_class(metadata.unit),
        "step_size": _finite(metadata.step_size),
        "step_size_valid": metadata.step_size_valid,
        "minimum": _finite(metadata.minimum),
        "maximum": _finite(metadata.maximum),
    }
