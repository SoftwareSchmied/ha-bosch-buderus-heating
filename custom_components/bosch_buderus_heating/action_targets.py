"""The target of the device actions (gateway clock, CAN holiday, charge log).

The action editor offers areas, floors and labels as targets as well. These
actions act on single devices only: such a target is refused with a message,
before anything is read or sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .ha_schema import validation as vol

_OTHER_TARGETS: Final = ("entity_id", "area_id", "floor_id", "label_id")
# The fields of a target, as Home Assistant adds them to the call.
TARGET_FIELD_NAMES: Final = ("device_id", *_OTHER_TARGETS)
DEVICE_TARGET_FIELDS: Final = {
    vol.Optional(name): vol.All(cv.ensure_list, [cv.string])
    for name in TARGET_FIELD_NAMES
}


def target_devices(data: Mapping[str, Any]) -> list[str]:
    """The devices of the call; refused without one or with another target."""
    devices: list[str] = data.get("device_id") or []
    if not devices or any(data.get(name) for name in _OTHER_TARGETS):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="action_device_target_only"
        )
    return devices
