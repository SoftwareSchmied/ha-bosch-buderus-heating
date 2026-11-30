"""An XCU hybrid manager on a K30/K40 gateway with old firmware (P11.9).

When the first component at the hybrid place (token 83) of a K30/K40 is an
XCU hybrid manager (type 16) and the gateway firmware is older than
14.00.00, the gateway needs an update before the hybrid settings can be
changed: a repair notice asks for it, and the strategy and the energy
prices are not offered and not written until then. The readings stay.
Without a known gateway firmware nothing is locked; the diagnostics show
``gateway_update_required: null`` then.

Pure except for the cheap read of the plant model's last inputs.
"""

from __future__ import annotations

from typing import Final

from .plant_detection import HYBRID_PLACE, PlantInputs, platform_of, version_at_least

XCU_TYPE: Final = 16
MINIMUM_FIRMWARE: Final = "14.00.00"
ISSUE_KEY: Final = "hybrid_gateway_update_required"
_FAMILIES: Final = frozenset({"k30", "k40"})


def update_required(inputs: PlantInputs | None) -> bool | None:
    """True while an XCU first at the hybrid place of a K30/K40 needs a newer
    gateway firmware; None while that gateway's firmware is not known;
    False otherwise (also without the inputs)."""
    if inputs is None:
        return False
    if platform_of(inputs.gateway_class, inputs.platform) not in _FAMILIES:
        return False
    rows = [row for row in inputs.components if row.tok == HYBRID_PLACE]
    if not rows or rows[0].type_id != XCU_TYPE:
        return False
    if not inputs.gateway_firmware:
        return None
    return not version_at_least(inputs.gateway_firmware, MINIMUM_FIRMWARE)


def coordinator_update_required(coordinator: object) -> bool | None:
    """``update_required`` with the plant model's last inputs of a gateway."""
    from .plant_inputs import existing_tracker

    tracker = existing_tracker(coordinator)
    if tracker is None or not tracker.loaded:
        return False
    return update_required(tracker.last_inputs)
