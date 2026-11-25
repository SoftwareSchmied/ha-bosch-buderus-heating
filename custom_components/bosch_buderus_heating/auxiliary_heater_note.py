"""A note on energy values that leave out the auxiliary heater.

In a heat pump cascade whose primary auxiliary heater is driven by a 0-10 V
signal (``/heatSources/additionalHeater/primary/type`` ``electric_10v_xcu``
or ``fossil_10v_xcu``), the energy values of the heat pumps do not include
that heater. The sensors of the produced heat, of the electric heater and the
calculated performance factors then carry the attributes
``auxiliary_heater_not_included: true`` and ``auxiliary_heater_type``.
A single heat pump, a cascade with another heater type, an unknown system
type or no reported type gives no attribute; the values stay as they are.
"""

from __future__ import annotations

from typing import Final

from .plant_inputs import current_plant

AUXILIARY_HEATER_TYPE_PATH: Final = "/heatSources/additionalHeater/primary/type"
NOT_INCLUDED_TYPES: Final = frozenset({"electric_10v_xcu", "fossil_10v_xcu"})


def auxiliary_heater_note(coordinator: object) -> dict[str, object]:
    """The two attributes, or none (an empty mapping)."""
    plant = current_plant(coordinator)
    if plant is None or plant.cascade is not True:
        return {}
    resources = getattr(coordinator, "resources", None) or {}
    resource = resources.get(AUXILIARY_HEATER_TYPE_PATH)
    value = getattr(resource, "value", None)
    if not isinstance(value, str) or value.strip().casefold() not in NOT_INCLUDED_TYPES:
        return {}
    return {
        "auxiliary_heater_not_included": True,
        "auxiliary_heater_type": value.strip().casefold(),
    }
