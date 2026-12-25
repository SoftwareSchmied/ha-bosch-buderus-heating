"""RRC 2.0 contract of the room and the name of a radio device (R-10).

Reads ``/devices/deviceN/zone`` and ``/devices/deviceN/name`` for every
listed radio device apart from the controller itself, after the leaves of
the other contracts and about once an hour. The selection of the room and
the text of the name are entities of their own (``rrc_device_room``,
``rrc_device_room_entities``); the raw name gets no generic entity, the
raw room a disabled diagnostic reading. Expected, untested on a real
controller.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from .poll_group import PollGroup
from .rrc_contract_base import RRC_ID, RrcContract
from .rrc_device_settings import SUBFOLDERS

NAME_LEAF: Final = "name"
ZONE_LEAF: Final = "zone"
LEAVES: Final = frozenset({NAME_LEAF, ZONE_LEAF})
DEVICE_NAME: Final = re.compile(rf"^/devices/device({RRC_ID})/{NAME_LEAF}$")
DEVICE_ZONE: Final = re.compile(rf"^/devices/device({RRC_ID})/{ZONE_LEAF}$")
# The controller lists itself as well; its room is the one it stands in.
CONTROLLER_KIND: Final = "thermostat"
KINDS: Final = tuple(kind for kind in SUBFOLDERS if kind != CONTROLLER_KIND)
ROOM_KEY: Final = "rrc_device_room"
NAME_KEY: Final = "rrc_device_name"
ROOM_LABEL: Final = ("Raum", "Room")

_NAME_PATTERN: Final = DEVICE_NAME.pattern
_ZONE_PATTERN: Final = DEVICE_ZONE.pattern

CONTRACT: Final = RrcContract(
    name="device_room",
    # Rarely changed; a change of its own is read back at once.
    poll_groups=MappingProxyType(
        {_NAME_PATTERN: PollGroup.HOURLY, _ZONE_PATTERN: PollGroup.HOURLY}
    ),
    # The raw name stays without a name: an unnamed text of a contract gets
    # no generic sensor (it would show the Base64 text).
    names=MappingProxyType({_ZONE_PATTERN: ROOM_LABEL}),
    entity_keys=MappingProxyType(
        {
            _NAME_PATTERN: MappingProxyType({"text": NAME_KEY}),
            _ZONE_PATTERN: MappingProxyType({"select": ROOM_KEY}),
        }
    ),
    # After the leaves of the other contracts, so a discovery limit drops
    # these first (``rrc.device_setting_paths``).
    device_leaves=MappingProxyType(dict.fromkeys(KINDS, (NAME_LEAF, ZONE_LEAF))),
    # The room's reading stays a disabled diagnostic one next to its
    # selection.
    read_only_mirrors=(_ZONE_PATTERN,),
    understood=(_NAME_PATTERN, _ZONE_PATTERN),
    default_enabled=MappingProxyType({_NAME_PATTERN: False, _ZONE_PATTERN: False}),
    categories=MappingProxyType({_NAME_PATTERN: "config", _ZONE_PATTERN: "config"}),
    icons=MappingProxyType(
        {_NAME_PATTERN: "mdi:form-textbox", _ZONE_PATTERN: "mdi:floor-plan"}
    ),
)
