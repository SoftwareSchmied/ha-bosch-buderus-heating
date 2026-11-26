"""Comfort functions of the additional-cloud air conditioners (P21.2).

The unit reports its comfort functions as boolean ``*Enabled`` fields of its
state, for example ``ionizerEnabled`` or ``sleepEnabled``. Which ones exist
depends on the model and firmware, and whether one can be changed depends on
the current operation: while the unit is off, and for 5 to 60 seconds after
switching it on, it declares them read-only (``ro``). Each function becomes
one switch once the unit has declared it writable; a switch that existed
before stays, also while the unit is off or leaves the field out, and is then
shown as read-only or unavailable. Power and both swing directions are part
of the climate entity and get no switch. Functions that exclude each other
are left to the unit: only its reported state confirms a change.
"""

from __future__ import annotations

import re
from typing import Any, Final

from .metadata import metadata, writable
from .models import Device
from .rac import reported, supported

# Part of the climate entity: on/off and the two swing directions.
CLIMATE_FIELDS: Final = frozenset({"powerEnabled", "vSwingEnabled", "hSwingEnabled"})
# Known functions and their translation keys; the names follow the app.
KNOWN: Final = {
    "fullPowerEnabled": "full_power",
    "ionizerEnabled": "ionizer",
    "sleepEnabled": "sleep",
    "setbackEnabled": "setback",
    "ecoEnabled": "eco",
    "savePlusEnabled": "save_plus",
    "breezeAwayEnabled": "breeze_away",
    "displayEnabled": "display",
    "childLockEnabled": "child_lock",
}
# Settings of the unit rather than comfort functions.
SETTINGS: Final = frozenset({"displayEnabled", "childLockEnabled"})
_FIELD: Final = re.compile(r"[a-z][A-Za-z0-9]{0,40}Enabled")


def is_feature(field: object) -> bool:
    """A comfort function field: ``*Enabled``, not part of the climate entity."""
    return (
        isinstance(field, str)
        and _FIELD.fullmatch(field) is not None
        and field not in CLIMATE_FIELDS
    )


def value(device: Device, field: str) -> bool | None:
    """The reported state of a function; None when absent or not a boolean."""
    current = reported(device, field)
    return current if type(current) is bool else None


def changeable(device: Device, field: str) -> bool:
    """The unit declares the function writable now and reports its state."""
    return (
        is_feature(field)
        and value(device, field) is not None
        and writable(metadata(device, "state", field))
    )


def offered(device: Device) -> tuple[str, ...]:
    """The functions this unit offers as writable right now."""
    state = device.state.reported if device.state is not None else {}
    return tuple(sorted(field for field in state if changeable(device, field)))


def name(field: str) -> str:
    """A neutral name from the field name: ``breezeAwayEnabled`` -> Breeze away."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", field.removesuffix("Enabled"))
    return words.lower().capitalize()


def command_valid(device: Device, desired: dict[str, Any], expected_model: str) -> bool:
    """One function, on or off, only while the unit declares it writable."""
    if (
        not supported(device)
        or device.model != expected_model
        or device.state is None
        or len(desired) != 1
    ):
        return False
    field, wanted = next(iter(desired.items()))
    return type(wanted) is bool and changeable(device, field)
