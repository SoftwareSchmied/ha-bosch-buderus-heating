"""RRC 2.0 contract of the readings without a function of their own (G3).

Owned by package G3 (GA095). Every text a room controller sends becomes a
read-only, disabled diagnostic sensor (owner decision GA095 question 3 = B):
identifiers and private data stay out (``resource_catalog``), and so does a
text another entity or function already shows (``OWN_READINGS``, the
mirrors, write policies and entity keys of the other contracts). This contract
only names these readings, so that two of them never share a name (and an
entity ID with "_2"), and reads them as often as they change.

Besides, the radio devices of the device list report two more leaves (GA095
question 7): the temperature gradient of a radiator valve (K/s) and the radio
protocol of each device. Both are read again, read only and disabled by
default; the gradient with the slow group, the protocol once.

The meanings come from the leaf names and the app of the manufacturer only,
not from a specification: the names stay close to the leaf names.
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final

from .poll_group import PollGroup
from .rrc_contract_base import RRC_ID, RrcContract
from .rrc_device_settings import SUBFOLDERS, VALVE

_HC: Final = r"/heatingCircuits/hc[1-9][0-9]{0,2}"
_DHW: Final = rf"/dhwCircuits/dhw{RRC_ID}"
_ZONE: Final = rf"/zones/zn{RRC_ID}"
_DEVICE: Final = rf"/devices/device{RRC_ID}"

CIRCUIT_TYPE: Final = rf"^{_HC}/type$"
ROOM_CONTROL_TYPE: Final = rf"^{_HC}/typeRoomControl$"
ZONE_HEATING_TYPE: Final = rf"^{_ZONE}/heatingType$"
DHW_STATE: Final = rf"^{_DHW}/state$"
SPLASH_SCREEN: Final = r"^/gateway/ui/splashScreen$"
UI_ECO: Final = r"^/gateway/ui/eco$"
FIRMWARE_BUILD: Final = r"^/gateway/versionFirmwareBuild$"
ZIGBEE_FIRMWARE: Final = r"^/gateway/zigbee/versionFirmware$"
DISPLAY_TYPE: Final = r"^/gateway/displayType$"
HOUSING_TYPE: Final = r"^/gateway/housingType$"
OPERATING_MODE: Final = r"^/gateway/operatingMode$"
CLOCK_TYPE: Final = r"^/gateway/time/clockType$"
TIME_CONNECTED: Final = r"^/gateway/time/connected$"
STARTUP: Final = r"^/gateway/time/startup$"
STARTUP_WIFI: Final = r"^/gateway/time/startupWifi$"
REGION: Final = r"^/gateway/region$"
LOCALISATION: Final = r"^/gateway/localisation$"
ECO_FACTOR_1: Final = r"^/gateway/eco/factor1$"
ECO_FACTOR_2: Final = r"^/gateway/eco/factor2$"
ECO_ITEM_1: Final = r"^/gateway/eco/item1$"
ECO_ITEM_2: Final = r"^/gateway/eco/item2$"
EMS_ENABLED: Final = r"^/system/interfaces/ems/enabled$"
# GA095 question 7: two leaves of each listed radio device.
TEMPERATURE_GRADIENT_LEAF: Final = f"{VALVE}/temperatureGradient"
PROTOCOL_LEAF: Final = "protocol"
# Read after every other leaf of every device: a discovery limit drops them
# first (``rrc.device_setting_paths``).
LATE_LEAVES: Final = frozenset({TEMPERATURE_GRADIENT_LEAF, PROTOCOL_LEAF})
TEMPERATURE_GRADIENT: Final = rf"^{_DEVICE}/{TEMPERATURE_GRADIENT_LEAF}$"
PROTOCOL: Final = rf"^{_DEVICE}/{PROTOCOL_LEAF}$"

# The texts of a room controller another entity or function shows: they get
# no generic text sensor. The clock (its deviation), the time zone offset
# (the calendars), the product type (the device model), the hot water
# system, the presence sensitivity, the coming-home flag and the heat source
# flag. The time zone and the icon of a zone (L-21, R-16) have selections
# and keep a disabled reading (``rrc_contract_settings``). Texts with a
# write policy, a mirror or an entity key of a contract are found through
# the contracts (``sensor``).
OWN_READINGS: Final = (
    r"^/gateway/(?:DateTime|dateTime)$",
    r"^/gateway/time/(?:current|timeZoneUtcOffset)$",
    r"^/gateway/productType$",
    rf"^{_DHW}/hotWaterSystem$",
    r"^/gateway/pirSensitivity$",
    r"^/system/autoAway/comingHome/(?:active|prediction)$",
    r"^/heatSources/enabled$",
)

NAMES: Final = MappingProxyType(
    {
        CIRCUIT_TYPE: ("Heizsystem-Typ", "Heating system type"),
        ROOM_CONTROL_TYPE: ("Art der Raumregelung", "Room control type"),
        ZONE_HEATING_TYPE: ("Heizsystem", "Heating system"),
        DHW_STATE: ("Zustand", "State"),
        SPLASH_SCREEN: ("Ruhebildschirm", "Splash screen"),
        UI_ECO: ("Eco-Anzeige", "Eco display"),
        FIRMWARE_BUILD: ("Firmware-Build", "Firmware build"),
        ZIGBEE_FIRMWARE: ("Zigbee-Firmware", "Zigbee firmware"),
        DISPLAY_TYPE: ("Displaytyp", "Display type"),
        HOUSING_TYPE: ("Gehäusetyp", "Housing type"),
        OPERATING_MODE: ("Betriebsart", "Operating mode"),
        CLOCK_TYPE: ("Uhrtyp", "Clock type"),
        TIME_CONNECTED: ("Zeitquelle verbunden", "Time source connected"),
        STARTUP: ("Startzeitpunkt", "Start-up time"),
        STARTUP_WIFI: ("Startzeitpunkt WLAN", "Wi-Fi start-up time"),
        REGION: ("Region", "Region"),
        LOCALISATION: ("Lokalisierung", "Localisation"),
        ECO_FACTOR_1: ("Eco-Faktor 1", "Eco factor 1"),
        ECO_FACTOR_2: ("Eco-Faktor 2", "Eco factor 2"),
        ECO_ITEM_1: ("Eco-Element 1", "Eco item 1"),
        ECO_ITEM_2: ("Eco-Element 2", "Eco item 2"),
        EMS_ENABLED: ("EMS-Schnittstelle aktiviert", "EMS interface enabled"),
        TEMPERATURE_GRADIENT: ("Temperaturgradient", "Temperature gradient"),
        PROTOCOL: ("Funkprotokoll", "Radio protocol"),
    }
)

# L-21, R-08: the readings that another contract offers as a selection
# (``rrc_contract_settings``, ``rrc_contract_circuit``).
CONTROLLED: Final = (SPLASH_SCREEN, ROOM_CONTROL_TYPE)

# Settings of the installer and properties of the hardware change rarely:
# read once per discovery. The other readings with the slow group; the
# operating mode of the gateway was read like a measurement before.
_STATIC: Final = (
    CIRCUIT_TYPE,
    ROOM_CONTROL_TYPE,
    ZONE_HEATING_TYPE,
    FIRMWARE_BUILD,
    ZIGBEE_FIRMWARE,
    DISPLAY_TYPE,
    HOUSING_TYPE,
    CLOCK_TYPE,
    REGION,
    LOCALISATION,
    PROTOCOL,
)
_SLOW: Final = (
    DHW_STATE,
    SPLASH_SCREEN,
    UI_ECO,
    OPERATING_MODE,
    TIME_CONNECTED,
    STARTUP,
    STARTUP_WIFI,
    ECO_FACTOR_1,
    ECO_FACTOR_2,
    ECO_ITEM_1,
    ECO_ITEM_2,
    EMS_ENABLED,
    TEMPERATURE_GRADIENT,
)

_SLOW_READINGS: Final = tuple(re.compile(pattern) for pattern in _SLOW)


def is_reading(path: str) -> bool:
    """A reading of this contract with the slow group: read once an hour
    while only disabled entities show it (coordinator, GA095 question 7)."""
    return any(pattern.fullmatch(path) for pattern in _SLOW_READINGS)


CONTRACT = RrcContract(
    name="readings",
    poll_groups=MappingProxyType(
        {
            **dict.fromkeys(_STATIC, PollGroup.STATIC),
            **dict.fromkeys(_SLOW, PollGroup.SLOW),
        }
    ),
    names=NAMES,
    # Read only and disabled by default, like every reading without a
    # meaning from a specification. A reading with a control of another
    # contract (``CONTROLLED``) is a configuration entity there; its
    # reading stays a disabled diagnostic mirror.
    default_enabled=MappingProxyType(dict.fromkeys(NAMES, False)),
    categories=MappingProxyType(
        {
            pattern: "config" if pattern in CONTROLLED else "diagnostic"
            for pattern in NAMES
        }
    ),
    # After the leaves of the device contract, so a discovery limit drops
    # these first.
    device_leaves=MappingProxyType(
        {
            kind: (
                (TEMPERATURE_GRADIENT_LEAF, PROTOCOL_LEAF)
                if subfolder == VALVE
                else (PROTOCOL_LEAF,)
            )
            for kind, subfolder in SUBFOLDERS.items()
        }
    ),
)
