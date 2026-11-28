"""The devices of the device actions (gateway clock, CAN holiday, charge log).

The dialog offers the field ``device_id`` with a device selector. A call
from YAML or an older automation may name the devices as its target instead;
Home Assistant then adds them to the data under the same name. These actions
act on single devices only: areas, floors, labels or entities given as a
target are refused with a message, before anything is read or sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .ha_schema import validation as vol

# The fields of a target other than devices, as Home Assistant adds them to
# the call.
OTHER_TARGET_FIELD_NAMES: Final = ("entity_id", "area_id", "floor_id", "label_id")
# The field of the devices (in the dialog) and of a device target.
TARGET_FIELD_NAMES: Final = ("device_id", *OTHER_TARGET_FIELD_NAMES)
DEVICE_TARGET_FIELDS: Final = {
    vol.Optional(name): vol.All(cv.ensure_list, [cv.string])
    for name in TARGET_FIELD_NAMES
}


def target_devices(data: Mapping[str, Any]) -> list[str]:
    """The devices of the call; refused without one or with another target."""
    devices: list[str] = data.get("device_id") or []
    if not devices or any(data.get(name) for name in OTHER_TARGET_FIELD_NAMES):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="action_device_target_only"
        )
    return devices
