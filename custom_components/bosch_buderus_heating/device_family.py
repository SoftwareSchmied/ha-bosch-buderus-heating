"""P17.0: the device family and the bus of a system.

Several rules apply only to one family of devices (an iCom gateway, a WDDW2
electric water heater, an air conditioner, a K21 gateway) or to one bus
(``/system/bus``: EMS2_0, EMS1_0, CAN, MODBUS, No_Bus). The family comes from
the device type the cloud reports for the gateway, never from a model or
product name. Both end up in the write context (``ControlContext``).

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

from typing import Final

from .icom_profile import is_icom_device_type
from .name_match import same_name

FAMILY_ICOM: Final = "icom"
FAMILY_WDDW2: Final = "wddw2"
FAMILY_RAC: Final = "rac"
FAMILY_K21: Final = "k21"
FAMILY_OTHER: Final = "other"

BUS_PATH: Final = "/system/bus"
BUS_EMS2: Final = "EMS2_0"
BUS_EMS1: Final = "EMS1_0"
BUS_CAN: Final = "CAN"
BUS_MODBUS: Final = "MODBUS"
BUS_NONE: Final = "No_Bus"
KNOWN_BUSES: Final[tuple[str, ...]] = (
    BUS_EMS2,
    BUS_EMS1,
    BUS_CAN,
    BUS_MODBUS,
    BUS_NONE,
)

# P17.1: the gateway classes of the K21 and K21RF gateways, by device type.
K21_CLASSES: Final[tuple[str, ...]] = ("k21", "k21rf")


def k21_class(device_type: object) -> str | None:
    """``k21`` or ``k21rf`` when the reported device type is exactly that
    (case and surrounding spaces do not matter), else None. A model name that
    only contains "K21" never counts."""
    if not isinstance(device_type, str):
        return None
    key = device_type.strip().casefold()
    return key if key in K21_CLASSES else None


def family_of(device_type: object) -> str:
    """The device family of a gateway from its reported device type."""
    if is_icom_device_type(device_type):
        return FAMILY_ICOM
    if same_name(device_type, FAMILY_WDDW2):
        return FAMILY_WDDW2
    if same_name(device_type, FAMILY_RAC):
        return FAMILY_RAC
    if k21_class(device_type) is not None:
        return FAMILY_K21
    return FAMILY_OTHER


def context_family(device_type: object) -> str | None:
    """The family as the write context holds it: None for every gateway
    without rules of its own, so that their context stays the plain one."""
    family = family_of(device_type)
    return None if family == FAMILY_OTHER else family


def bus_of(value: object) -> str | None:
    """The known bus a reading of ``/system/bus`` names, in its usual
    spelling (case and separators do not matter); None for anything else."""
    for known in KNOWN_BUSES:
        if same_name(value, known):
            return known
    return None
