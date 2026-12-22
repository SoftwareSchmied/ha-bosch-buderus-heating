"""RRC 2.0 contract of further room controller settings (phase 9).

Expected, untested on a real controller; the paths and their JSON types were
seen on a TC100.2 (issue 122). See ``docs/dev/rrc-packages.md`` for what
each table does. Every control exists only where the controller reports the
path as writable, is disabled by default and is written like every contract
setting: read again right before the one request, then read back, never
repeated. The generic reading of each path stays a disabled diagnostic
sensor with its ID.

- Splash screen (L-21): a selection of "off", "weather" and "clock": the
  values the controller lists among them, or all three when it lists none
  (or an empty list).
- Time zone (L-21): its reading is a disabled diagnostic sensor; the
  selection offers the IANA time zone IDs (no free text), read once outside
  the event loop before the selections are built. The calendars keep
  reading the zone as before.
- Room icon (R-16): a selection of the icons the controller lists, or the
  fourteen room types of the app when it lists none; a current icon that is
  not offered is shown, choosing it sends nothing. Its reading is a disabled
  diagnostic sensor. The room name is a text entity of its own
  (``rrc_zone_names``); rooms are never created, deleted or paired.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from .rrc_contract_base import RRC_ID, RrcContract
from .rrc_contract_readings import SPLASH_SCREEN
from .time_zone_names import loaded_zone_name_set, loaded_zone_names
from .write_policies import EnumWritePolicy

TIME_ZONE: Final = r"^/gateway/time/timeZone$"
ZONE_ICON: Final = rf"^/zones/zn{RRC_ID}/icon$"
_STRING: Final = frozenset({"stringValue"})

# L-21: the splash screens the app offers.
SPLASH_SCREENS: Final = ("off", "weather", "clock")
# R-16: the room types of the app, as written on the wire.
ROOM_ICONS: Final = (
    "living room",
    "kitchen",
    "dining room",
    "storage",
    "tv room",
    "bedroom",
    "guest room",
    "kids room",
    "study",
    "bathroom",
    "others",
    "library",
    "hobby room",
    "laundry",
)

SPLASH_SCREEN_POLICY: Final = EnumWritePolicy(
    SPLASH_SCREEN,
    _STRING,
    frozenset(SPLASH_SCREENS),
    known_only=True,
    enabled_by_default=False,
    fallback_options=SPLASH_SCREENS,
    fallback_any_current=True,
    min_options=2,
)
# L-21: the IANA time zone IDs of this system, as the app offers the zones of
# the phone; read once outside the event loop (``time_zone_names``), the
# same names as the time zone of the gateway.
TIME_ZONE_POLICY: Final = EnumWritePolicy(
    TIME_ZONE,
    _STRING,
    frozenset(),
    known_only=True,
    enabled_by_default=False,
    fallback_any_current=True,
    known_source=loaded_zone_name_set,
    fallback_source=loaded_zone_names,
)
ZONE_ICON_POLICY: Final = EnumWritePolicy(
    ZONE_ICON,
    _STRING,
    frozenset(ROOM_ICONS),
    enabled_by_default=False,
    fallback_options=ROOM_ICONS,
    fallback_any_current=True,
    ignored_options=frozenset({""}),
    min_options=2,
    show_current=True,
)

CONTRACT = RrcContract(
    name="settings",
    enum_policies=(SPLASH_SCREEN_POLICY, TIME_ZONE_POLICY, ZONE_ICON_POLICY),
    names=MappingProxyType(
        {
            TIME_ZONE: ("Zeitzone", "Time zone"),
            ZONE_ICON: ("Raumsymbol", "Room icon"),
        }
    ),
    entity_keys=MappingProxyType(
        {
            SPLASH_SCREEN: MappingProxyType({"select": "rrc_splash_screen"}),
            TIME_ZONE: MappingProxyType({"select": "rrc_time_zone"}),
            ZONE_ICON: MappingProxyType({"select": "rrc_room_icon"}),
        }
    ),
    option_keys=MappingProxyType(
        {
            SPLASH_SCREEN: MappingProxyType({value: value for value in SPLASH_SCREENS}),
            ZONE_ICON: MappingProxyType(
                {value: value.replace(" ", "_") for value in ROOM_ICONS}
            ),
        }
    ),
    read_only_mirrors=(SPLASH_SCREEN, TIME_ZONE, ZONE_ICON),
    understood=(SPLASH_SCREEN, TIME_ZONE, ZONE_ICON),
    default_enabled=MappingProxyType({TIME_ZONE: False, ZONE_ICON: False}),
    categories=MappingProxyType({TIME_ZONE: "config", ZONE_ICON: "config"}),
    icons=MappingProxyType(
        {
            SPLASH_SCREEN: "mdi:monitor-shimmer",
            TIME_ZONE: "mdi:map-clock-outline",
            ZONE_ICON: "mdi:home-floor-0",
        }
    ),
)
