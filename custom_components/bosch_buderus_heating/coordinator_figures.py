"""X51: the figures of the coordinator diagnostics and the energy check of a
cycle: percentiles, rounded durations and shares, and whether an energy
counter went down.

Pure logic: no Home Assistant import.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from .energy_contracts import assess_energy, is_energy_collection
from .pointt import Resource


def _percentile(values: Iterable[float], share: float) -> float | None:
    """The nearest-rank percentile; None without values."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _rounded_duration(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None


def _percentage(successful: int, total: int) -> float | None:
    return round(successful / total * 100, 1) if total else None


# NRG-3: the produced heat of an energy collection is a net total that falls
# while the heat pump defrosts; its entity is a ``total``, not a
# ``total_increasing`` counter. Its decreases are counted on their own.
_PRODUCED_HEAT_PART = "outputProduced"


def _energy_decreases(previous: Resource, current: Resource) -> tuple[int, int]:
    """Counter resets and produced-heat decreases between two readings.

    Compared in kWh as the entities show them (``assess_energy``), so a unit
    change is no reset; a part without a valid reading in both is skipped.
    """
    if previous.path != current.path or not (
        is_energy_collection(previous) and is_energy_collection(current)
    ):
        return 0, 0
    before = _energy_kwh(previous)
    resets = decreases = 0
    for key, value in _energy_kwh(current).items():
        earlier = before.get(key)
        if (
            earlier is None
            or value >= earlier
            or math.isclose(value, earlier, rel_tol=1e-9, abs_tol=1e-9)
        ):
            continue
        if key == _PRODUCED_HEAT_PART:
            decreases += 1
        else:
            resets += 1
    return resets, decreases


def _energy_kwh(resource: Resource) -> dict[str, float]:
    """The valid parts of an energy collection, in kWh."""
    return {
        key: reading.value
        for key, reading in assess_energy(resource).readings
        if reading.value is not None
    }
