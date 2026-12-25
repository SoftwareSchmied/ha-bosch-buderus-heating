"""R-10: the room and the name of a radio device of an RRC room controller.

The controller lists its radio devices with their room and name
(``/devices/list``); each device also has the two as leaves of its own,
``/devices/deviceN/zone`` (a number) and ``/devices/deviceN/name`` (Base64
text, like the room names). Both leaves are read for every listed radio
device apart from the controller itself, after all other leaves and about
once an hour. Where the controller reports them as writable:

- The room is a selection of the rooms of its list (``/zones/list``, named
  after them), disabled by default; never for a device the list marks as
  fixed in its room (``positioningMode`` "fixed"). A change reads the room
  fresh first and is refused, with nothing sent, when the controller shows
  another one by then; it is sent once as a whole number within the
  reported limits and read back, never repeated. The device list is read
  again after it.
- The name is a text entity, disabled by default, written like a room name
  (``rrc_zone_names``): 1 to 32 bytes of printable text, sent once as
  Base64 and read back decoded.

The raw name gets no generic entity (it shows in the text entity and as the
name of the device); the raw room stays a disabled diagnostic reading.
Pairing and removing devices stays in the app. Expected, untested on a real controller.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from . import rrc
from .numbers import finite_number
from .pointt import Resource
from .rrc_contract_device_room import CONTROLLER_KIND, DEVICE_NAME, DEVICE_ZONE
from .unit_contracts import NUMBER_TYPES
from .zone_radio_names import zone_number

# A device the list marks so stays in its room.
_FIXED: Final = "fixed"
# More rooms than any room controller has: no selection (memory protection).
_MAX_ROOMS: Final = 64
# The refusals of a device name, also the translation keys of the errors.
NAME_INVALID: Final = "rrc_device_name_invalid"
NAME_CHANGED: Final = "rrc_device_name_changed"
ROOM_OUTSIDE_LIMITS: Final = "zone_assignment_outside_limits"


def device_id(path: str) -> int | None:
    """The list ID of a room or name leaf, if the path is one."""
    match = DEVICE_ZONE.fullmatch(path) or DEVICE_NAME.fullmatch(path)
    return int(match.group(1)) if match else None


def _list_entry(
    resources: Mapping[str, Resource], identifier: int
) -> Mapping[str, object] | None:
    devices = resources.get(rrc.DEVICE_LIST)
    if devices is None or (identifiers := rrc.listed_ids(devices)) is None:
        return None
    assert isinstance(devices.value, list)  # checked by listed_ids
    for listed, item in zip(identifiers, devices.value, strict=True):
        if listed == identifier and isinstance(item, dict):
            return item
    return None


def _radio_entry(
    resources: Mapping[str, Resource], path: str
) -> Mapping[str, object] | None:
    """The list entry of a radio device that is not the controller itself."""
    if (identifier := device_id(path)) is None:
        return None
    entry = _list_entry(resources, identifier)
    kind = entry.get("type") if entry is not None else None
    if isinstance(kind, str) and kind.strip().casefold() == CONTROLLER_KIND:
        return None
    return entry


def listed_radio_device(resources: Mapping[str, Resource], path: str) -> bool:
    """A listed radio device that is not the controller itself."""
    return _radio_entry(resources, path) is not None


def movable(resources: Mapping[str, Resource], path: str) -> bool:
    """A listed radio device that is not the controller and that the list
    does not mark as fixed in its room."""
    entry = _radio_entry(resources, path)
    if entry is None:
        return False
    mode = entry.get("positioningMode")
    return not (isinstance(mode, str) and mode.strip().casefold() == _FIXED)


def room_options(resources: Mapping[str, Resource]) -> dict[str, int]:
    """The listed rooms as options (label to number), in their order: the
    number and the decoded name; empty without a valid, non-empty list."""
    rooms = resources.get(rrc.ZONE_LIST)
    if rooms is None or (identifiers := rrc.listed_ids(rooms)) is None:
        return {}
    if not identifiers or len(identifiers) > _MAX_ROOMS:
        return {}
    assert isinstance(rooms.value, list)  # checked by listed_ids
    options: dict[str, int] = {}
    for identifier, item in zip(identifiers, rooms.value, strict=True):
        if identifier < 1:
            continue
        name = rrc.display_name(item.get("name")) if isinstance(item, dict) else None
        options[f"{identifier}: {name}" if name else str(identifier)] = identifier
    return options


def room_offered(resource: Resource | None) -> bool:
    """A room leaf the controller reports as writable, as a number."""
    return (
        resource is not None
        and DEVICE_ZONE.fullmatch(resource.path) is not None
        and resource.metadata.writable
        and resource.metadata.resource_type in NUMBER_TYPES
        and rrc.available(resource)
        and resource.has_value
        and not resource.has_values
        and not isinstance(resource.value, bool)
        and isinstance(resource.value, int | float)
    )


def room_refusal(resource: Resource, number: int) -> str | None:
    """Why a room cannot be written, as a translation key, or None: outside
    the limits the controller reports for the value."""
    minimum = finite_number(resource.metadata.minimum)
    maximum = finite_number(resource.metadata.maximum)
    if (minimum is not None and number < minimum) or (
        maximum is not None and number > maximum
    ):
        return ROOM_OUTSIDE_LIMITS
    return None


def current_room(resource: Resource | None) -> int | None:
    """The room a reading names: a whole number from 1 on."""
    return zone_number(resource)
