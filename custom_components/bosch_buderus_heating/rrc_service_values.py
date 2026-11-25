"""Room controller service values: pure rules without Home Assistant.

Read only; nothing here is written. Each rule reads exactly the fields it
needs and treats any other shape as unknown, so a value is never guessed.

- How the heat generator is connected to the controller (``/system/info``):
  the first component with the token 8 decides; its type 205 is OpenTherm,
  206 IRTS, 211 on/off and 219 a heat interface unit, anything else (also an
  empty list or one the controller reports unavailable or unused) EMS. Only
  the token and the type number are read, never a version, serial number or
  name.
- The status icons of the controller (``/gateway/ui/icons``): a list of at
  most 16 texts; heating, hot water and the electric heater follow from the
  known icons, an unknown icon is only counted.
- The bus connection and, on a hybrid system, the compressor status and the
  smart grid mode.
- The hot water state the appliance reports with the hot water mode
  (``infoText``).

All of it is expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .component_rows import component_number
from .pointt import Resource

SYSTEM_INFO: Final = "/system/info"
HEAT_SOURCE_INFO: Final = "/heatSources/info"
HEAT_SOURCE_TYPE: Final = "/heatSources/type"
UI_ICONS: Final = "/gateway/ui/icons"
EMS_CONNECTION_TYPE: Final = "/system/interfaces/ems/connectionType"
HYBRID_COMPRESSOR_STATUS: Final = "/heatSources/hybrid/compressorStatus"
HYBRID_MAX_SUPPLY_TEMPERATURE: Final = "/heatSources/hybrid/maxSupplyTemp"
HYBRID_SMART_GRID_MODE: Final = "/heatSources/hybrid/smartGridMode"
HYBRID_PATHS: Final = (
    HYBRID_COMPRESSOR_STATUS,
    HYBRID_MAX_SUPPLY_TEMPERATURE,
    HYBRID_SMART_GRID_MODE,
)
# The heat source type that has the hybrid service values: exactly this
# text, not a hybrid with gas or oil.
HYBRID_TYPE: Final = "Hybrid"

# ------------------------------------------------- appliance connection
APPLIANCE_TOKEN: Final = 8
CONNECTIONS: Final = ("ems", "opentherm", "irts", "on_off", "hiu")
_CONNECTION_BY_TYPE: Final[Mapping[int, str]] = {
    205: "opentherm",
    206: "irts",
    211: "on_off",
    219: "hiu",
}
APPLIANCES: Final = ("no_appliance", "heat_pump", "ems", *CONNECTIONS[1:])
_MAX_COMPONENTS: Final = 64


def _component_list(resource: Resource | None) -> tuple[object, ...] | None:
    """The rows of a component list; empty when the controller reports the
    list unavailable or unused; None without a list."""
    if resource is None:
        return None
    metadata = resource.metadata
    if metadata.available is False or metadata.used is False:
        return ()
    if resource.values or resource.has_values:
        return tuple(resource.values[:_MAX_COMPONENTS])
    if isinstance(resource.value, list):
        return tuple(resource.value[:_MAX_COMPONENTS])
    return None


def appliance_connection(system_info: Resource | None) -> str | None:
    """How the heat generator is connected; None without a component list."""
    rows = _component_list(system_info)
    if rows is None:
        return None
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        if component_number(row.get("Tok")) != APPLIANCE_TOKEN:
            continue
        number = component_number(row.get("Id"))
        return _CONNECTION_BY_TYPE.get(number, "ems") if number is not None else "ems"
    return "ems"


def is_heat_pump(heat_source_type: Resource | None) -> bool:
    """Whether the heat source type is a heat pump (in any spelling)."""
    value = heat_source_type.value if heat_source_type is not None else None
    return (
        isinstance(value, str) and re.sub(r"[^a-z]", "", value.casefold()) == "heatpump"
    )


def appliance(
    connection: str,
    heat_source_info: Resource | None,
    heat_source_type: Resource | None,
) -> str:
    """The appliance shown with the connection: none when the heat source
    list is empty, a heat pump or EMS on the bus, else the connection."""
    if _component_list(heat_source_info) == ():
        return "no_appliance"
    if connection != "ems":
        return connection
    return "heat_pump" if is_heat_pump(heat_source_type) else "ems"


# ------------------------------------------------------------ status icons
MAX_ICONS: Final = 16
MAX_ICON_LENGTH: Final = 32
KNOWN_ICONS: Final = frozenset(
    {
        "eco on",
        "eco off",
        "ch on",
        "ch off",
        "ch on hp",
        "ch off hp",
        "dhw on",
        "dhw off",
        "standby",
        "no ems",
        "optimum start",
        "low_noise",
        "hyb_none",
        "hyb_hp",
        "hyb_appl",
        "hyb_both",
        "fireplace",
        "calendar",
        "away",
        "boost",
        "error",
        "warning",
        "maintenance",
        "locking",
        "eheater active",
        "mixed active",
        "cooling",
        "window_open",
    }
)
ICON_STATES: Final = ("heating", "hot_water", "electric_heater")
_ON: Final[Mapping[str, frozenset[str]]] = {
    "heating": frozenset({"ch on", "ch on hp"}),
    "hot_water": frozenset({"dhw on"}),
    "electric_heater": frozenset({"eheater active"}),
}
_OFF: Final[Mapping[str, frozenset[str]]] = {
    "heating": frozenset({"ch off", "ch off hp"}),
    "hot_water": frozenset({"dhw off"}),
}


def icon_list(resource: Resource | None) -> tuple[str, ...] | None:
    """The icons of a valid list: at most 16 texts of at most 32 characters
    each; None for anything else."""
    if resource is None:
        return None
    raw: object
    if isinstance(resource.value, list):
        raw = resource.value
    elif resource.has_values and not resource.has_value:
        raw = list(resource.values)
    else:
        return None
    if not isinstance(raw, list) or len(raw) > MAX_ICONS:
        return None
    if not all(isinstance(item, str) and len(item) <= MAX_ICON_LENGTH for item in raw):
        return None
    return tuple(raw)


def known_icons(icons: tuple[str, ...]) -> tuple[str, ...]:
    """The known icons of a list, each once, in their order."""
    return tuple(dict.fromkeys(item for item in icons if item in KNOWN_ICONS))


def unknown_icon_count(icons: tuple[str, ...]) -> int:
    return sum(item not in KNOWN_ICONS for item in icons)


def icon_state(icons: tuple[str, ...] | None, state: str) -> bool | None:
    """On, off or unknown: the electric heater is off in every valid list
    without its icon; heating and hot water need an icon either way."""
    if icons is None:
        return None
    present = set(icons)
    if present & _ON[state]:
        return True
    if state not in _OFF:
        return False
    if present & _OFF[state]:
        return False
    return None


# ------------------------------------------------------ connection, hybrid
EMS_CONNECTIONS: Final = ("wired", "wireless", "none")
COMPRESSOR_STATES: Final = (
    "low_outd_temp",
    "high_outd_temp",
    "highest_permitted_temp",
    "heat_up",
    "ok",
)
SMART_GRID_MODES: Final = ("blocked", "normal", "preferred", "forced")
_MAX_TEXT: Final = 32


def _text(resource: Resource | None) -> str | None:
    value = resource.value if resource is not None else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isprintable():
        return None
    return text[:_MAX_TEXT]


def ems_connection(resource: Resource | None) -> str | None:
    """``wired``, ``wireless`` or ``none``; another text as it is."""
    text = _text(resource)
    if text is None:
        return None
    known = text.casefold()
    return known if known in EMS_CONNECTIONS else text


def compressor_status(resource: Resource | None) -> str | None:
    """A known compressor status; another text as it is, never taken as OK."""
    text = _text(resource)
    if text is None:
        return None
    known = text.casefold()
    return known if known in COMPRESSOR_STATES else text


def smart_grid_mode(resource: Resource | None) -> str | None:
    """The whole numbers 0 to 3; anything else unknown."""
    value = resource.value if resource is not None else None
    if isinstance(value, str):
        text = value.strip()
        value = int(text) if text in {"0", "1", "2", "3"} else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if value != int(value) or not 0 <= value <= 3:
        return None
    return SMART_GRID_MODES[int(value)]


def is_hybrid(resource: Resource | None) -> bool:
    """Exactly the type ``Hybrid`` (no hybrid with gas or oil)."""
    return resource is not None and resource.value == HYBRID_TYPE


def hybrid_paths(resource: Resource) -> tuple[str, ...]:
    """The hybrid service values to read once the heat source type is read."""
    return (
        HYBRID_PATHS
        if resource.path == HEAT_SOURCE_TYPE and is_hybrid(resource)
        else ()
    )


# ------------------------------------------------------ hot water state
HOT_WATER_STATES: Final = ("off", "eco", "intelli", "comfort", "unknown")


def appliance_hot_water_state(resource: Resource | None) -> str | None:
    """The hot water state of the appliance: None without ``infoText``."""
    text = resource.info_text if resource is not None else None
    if text is None:
        return None
    known = text.strip().casefold()
    return known if known in HOT_WATER_STATES[:-1] else "unknown"
