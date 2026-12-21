"""The fuel tank of an appliance as settings (L-43).

Pure data without Home Assistant imports, like ``write_policies``.

The tank level, its lower and upper limit, the consumption recording
(kWh) and the correction factor (no unit) under
``/heatSources/energyMonitoring`` and the same values of one heat source
(``/heatSources/hsN``) become numbers: configuration entities, disabled
by default, only where the plant reports them as writable with both limits;
the step is the reported one, else 0.1 (kWh) or 0.01 (factor). For example
the tank level after refuelling. The readings stay as they are.

Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from typing import Final

from .write_policies import NumberWritePolicy

_ROOT: Final = r"^/heatSources/(?:energyMonitoring|hs[^/]+)/"
ENERGY_POLICY: Final = NumberWritePolicy(
    _ROOT + r"(?:tankLevel|minTankLevel|maxTankLevel)$|"
    r"^/heatSources/energyMonitoring/consumption$",
    "kWh",
    0.1,
    enabled_by_default=False,
    live_step=True,
    accepted_units=frozenset({"kWh"}),
    ui_unit_override="kWh",
)
FACTOR_POLICY: Final = NumberWritePolicy(
    _ROOT + r"correctionFactor$",
    "",
    0.01,
    enabled_by_default=False,
    live_step=True,
    accepted_units=frozenset({"", "other"}),
    ui_unit_override="",
)
NUMBER_POLICIES: Final = (ENERGY_POLICY, FACTOR_POLICY)
_KEYS: Final = {
    "tankLevel": "fuel_tank_level",
    "minTankLevel": "fuel_tank_minimum",
    "maxTankLevel": "fuel_tank_maximum",
    "correctionFactor": "fuel_correction_factor",
    "consumption": "fuel_consumption",
}
_PATHS: Final = re.compile(
    _ROOT + r"(tankLevel|minTankLevel|maxTankLevel|correctionFactor)$"
    r"|^/heatSources/energyMonitoring/(consumption)$"
)


def number_key(path: str) -> str | None:
    """The translation key of a tank setting, else None."""
    match = _PATHS.fullmatch(path)
    if match is None:
        return None
    return _KEYS[match.group(1) or match.group(2)]


def is_tank_path(path: str) -> bool:
    """Whether a path is one of the tank settings."""
    return number_key(path) is not None
