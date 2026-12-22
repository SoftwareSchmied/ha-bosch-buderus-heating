"""RRC 2.0 contract of the system: status, maintenance, energy history.

Owned by work package W5. Empty tables change nothing; see
``docs/dev/rrc-packages.md`` for what each table does.

The system values are read only; nothing here is written (S9), with two
exceptions. R-01: whether the controller drives a heat generator
(``/heatSources/enabled``, "true"/"false") is a switch, a configuration
entity disabled by default, only while the controller reports it writable
and not unused or unavailable. Off means the controller works without a heat
generator (as a power supply only, for example on district heating): a heat
generator connected to it then gets no demand and the heating stays cold.
It is read fresh, written once and read back, never repeated; its binary
sensor stays. And the controller's temperature offset
(``/system/sensors/temperatures/offset``, P12.5) is a number, a configuration
entity disabled by default, only while the controller reports it writable
with limits in °C or K. Limits and step come from the metadata, a value off
the step is refused unsent, and a write is read fresh first, sent once and
read back. Its reading stays a disabled diagnostic sensor with the same ID.
The offset of a radio device (``rrc_contract_devices``) is another path
with another name; both may exist side by side.

The entities of these paths live in ``rrc_system_entities``; the generic sensor
of such a path stays a disabled diagnostic one (``read_only_mirrors``), so
an existing entity keeps its ID and nothing shows twice. The energy history
is no discovered resource at all: ``rrc_energy_statistics`` reads it with
its own bounded budget (P39), so ``/energy`` is no extra root here.

No optional leaves are probed below ``/system/appliance``: the TC100.2 tree
of issue 122 lists them as references, and a controller without them would
answer each probe with HTTP 500 at every discovery (P31).

A few service values are read once per discovery even when no container
names them (``optional_children``): whether the system needs a refill and
whether the heat generator is connected and its modulation (below
``/heatSources``, L-22: a controller without the modulation list is asked
for ``actualModulation`` instead, in the discovery), the
status icons (below ``/gateway``) and the bus connection (below
``/system``). A controller without them answers HTTP 500, which marks
the path as missing until the next discovery. The hybrid values follow
once the heat source type reads any hybrid type (``Hybrid``, ``Hybrid_Gas``
or ``Hybrid_Oil``, in any case; ``rrc_service_values.hybrid_paths``).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from . import rrc_service_values
from .i18n import localize
from .pointt import Resource
from .poll_group import PollGroup
from .rrc_contract_base import RrcContract
from .unit_contracts import TEMPERATURE_UNITS
from .write_policies import EnumWritePolicy, NumberWritePolicy

APPLIANCE: Final = "/system/appliance"
DISPLAY_CODE: Final = f"{APPLIANCE}/displayCode"
CAUSE_CODE: Final = f"{APPLIANCE}/causeCode"
LOCKING_ERROR: Final = f"{APPLIANCE}/lockingError"
BLOCKING_ERROR: Final = f"{APPLIANCE}/blockingError"
MAINTENANCE_REQUEST: Final = f"{APPLIANCE}/maintenanceRequest"
FIRST_MAINTENANCE_REQUEST: Final = f"{APPLIANCE}/firstMaintenanceRequest"
SYSTEM_PRESSURE: Final = f"{APPLIANCE}/systemPressure"
INDOOR_HUMIDITY: Final = "/system/sensors/humidity/indoor_h1"
INDOOR_AIR: Final = "/system/sensors/temperatures/indoorAirDigital"
INDOOR_CHIP: Final = "/system/sensors/temperatures/indoorChip"
INDOOR_BOARD: Final = "/system/sensors/temperatures/indoorPCB"
UPDATE_STATE: Final = "/gateway/update/state"
REFILL_NEEDED: Final = "/heatSources/refillNeeded"
HEAT_SOURCE_ENABLED: Final = "/heatSources/enabled"
SYSTEM_OFFSET: Final = "/system/sensors/temperatures/offset"
SYSTEM_OFFSET_PATTERN: Final = rf"^{SYSTEM_OFFSET}$"

# P12.5: a temperature difference, so °C and K count alike (the unit "K"
# of the policy keeps the absolute plausibility check of °C away from it).
# Limits and step from the metadata only (S3, S4); the number is built in
# ``rrc_system_entities``.
SYSTEM_OFFSET_POLICY: Final = NumberWritePolicy(
    SYSTEM_OFFSET_PATTERN,
    "K",
    0.5,
    enabled_by_default=False,
    strict_grid=True,
    create_entity=False,
    accepted_units=frozenset(
        unit for unit, native in TEMPERATURE_UNITS.items() if native in {"°C", "K"}
    ),
    plausible_range=(-30.0, 30.0),
)

HEAT_SOURCE_ENABLED_PATTERN: Final = rf"^{HEAT_SOURCE_ENABLED}$"
# R-01: the exact strings "true"/"false"; disabled by default, since off
# leaves a connected heat generator without demand.
HEAT_SOURCE_ENABLED_POLICY: Final = EnumWritePolicy(
    HEAT_SOURCE_ENABLED_PATTERN,
    frozenset({"stringValue"}),
    frozenset({"true", "false"}),
    known_only=True,
    enabled_by_default=False,
    options_rule="exact",
    fallback_options=("true", "false"),
    on_value="true",
    off_value="false",
    # Like the app: only while the controller reports it used and available.
    used_required=True,
)

# R-01: the name of the switch alone. The generic reading of the path keeps
# the name it had before the switch came ("Heat generator - Enabled") and its
# entity ID; next to the switch it says "(state)" (K-E3, ``state_twins``).
HEAT_SOURCE_SWITCH_NAME: Final = ("Wärmeerzeuger verbunden", "Heat generator connected")


def switch_label(path: str, language: str) -> str | None:
    """The name of a switch of this contract that its reading does not
    share; None for every other path."""
    if path == HEAT_SOURCE_ENABLED:
        return localize(language, *HEAT_SOURCE_SWITCH_NAME)
    return None


# The paths that get an entity of their own in ``rrc_system_entities``.
OWN_ENTITY_PATHS: Final = (
    DISPLAY_CODE,
    CAUSE_CODE,
    LOCKING_ERROR,
    BLOCKING_ERROR,
    MAINTENANCE_REQUEST,
    SYSTEM_PRESSURE,
    INDOOR_HUMIDITY,
    INDOOR_AIR,
    INDOOR_CHIP,
    INDOOR_BOARD,
    UPDATE_STATE,
    REFILL_NEEDED,
    HEAT_SOURCE_ENABLED,
    rrc_service_values.UI_ICONS,
    rrc_service_values.EMS_CONNECTION_TYPE,
    *rrc_service_values.HYBRID_PATHS,
    rrc_service_values.HEAT_SOURCE_MODULATION,
)


def _diagnostics(resources: Mapping[str, Resource]) -> Mapping[str, object]:
    """S12: the shape of the status icons, counted; no icon is named."""
    icons = rrc_service_values.icon_list(resources.get(rrc_service_values.UI_ICONS))
    return {
        "ui_icons": {
            "present": rrc_service_values.UI_ICONS in resources,
            "valid": icons is not None,
            "count": len(icons) if icons is not None else 0,
            "unknown_icon_count": (
                rrc_service_values.unknown_icon_count(icons) if icons is not None else 0
            ),
        }
    }


CONTRACT = RrcContract(
    name="system",
    enum_policies=(HEAT_SOURCE_ENABLED_POLICY,),
    number_policies=(SYSTEM_OFFSET_POLICY,),
    poll_groups=MappingProxyType(
        {
            # The pressure and the indoor humidity (L-16) like every other
            # measurement (at least 60 s), the status, maintenance and sensor
            # leaves with the slow group.
            r"/system/appliance/systemPressure": PollGroup.FAST,
            r"/system/appliance/(?:displayCode|causeCode|lockingError"
            r"|blockingError|maintenanceRequest|firstMaintenanceRequest)": (
                PollGroup.SLOW
            ),
            r"/system/sensors/humidity/indoor_h1": PollGroup.FAST,
            r"/system/sensors/temperatures/(?:indoorAirDigital|indoorChip"
            r"|indoorPCB|offset)": PollGroup.SLOW,
            r"/gateway/update/state": PollGroup.SLOW,
            # The status icons with the live values, the bus connection
            # with the slow group, the hybrid values like measurements.
            r"/gateway/ui/icons": PollGroup.FAST,
            r"/system/interfaces/ems/connectionType": PollGroup.SLOW,
            r"/heatSources/hybrid/(?:compressorStatus|maxSupplyTemp"
            r"|smartGridMode)": PollGroup.FAST,
            # L-22: the modulation list like a measurement.
            r"/heatSources/modulation": PollGroup.FAST,
        }
    ),
    read_only_mirrors=(*OWN_ENTITY_PATHS, SYSTEM_OFFSET_PATTERN),
    names=MappingProxyType(
        {
            SYSTEM_OFFSET_PATTERN: (
                "Temperatur-Offset des Reglers",
                "Controller temperature offset",
            ),
        }
    ),
    # R-01: the name of the switch, built from data (``switch_label``).
    texts=(HEAT_SOURCE_SWITCH_NAME,),
    entity_keys=MappingProxyType(
        {
            SYSTEM_OFFSET_PATTERN: MappingProxyType(
                {"number": "rrc_controller_temperature_offset"}
            ),
            HEAT_SOURCE_ENABLED_PATTERN: MappingProxyType(
                {"switch": "rrc_heat_source_connected"}
            ),
        }
    ),
    categories=MappingProxyType(
        {SYSTEM_OFFSET_PATTERN: "config", HEAT_SOURCE_ENABLED_PATTERN: "config"}
    ),
    # The reading stays disabled, with or without the number. X117: the
    # first maintenance request, enabled on other systems, stays disabled
    # here next to the controller's own maintenance entities.
    default_enabled=MappingProxyType(
        {
            SYSTEM_OFFSET_PATTERN: False,
            rf"^{FIRST_MAINTENANCE_REQUEST}$": False,
            # R-01: the generic reading beside the flag stays disabled.
            HEAT_SOURCE_ENABLED_PATTERN: False,
        }
    ),
    icons=MappingProxyType(
        {
            SYSTEM_OFFSET_PATTERN: "mdi:thermometer-plus",
            HEAT_SOURCE_ENABLED_PATTERN: "mdi:link-variant",
        }
    ),
    optional_children=MappingProxyType(
        {
            r"^/heatSources$": ("refillNeeded", "enabled", "modulation"),
            r"^/gateway$": ("ui/icons",),
            r"^/system$": ("interfaces/ems/connectionType",),
        }
    ),
    # The states of the status icons and the modulation list are known
    # readings: a former field entity of a list is never assumed below it.
    understood=(r"^/gateway/ui/icons$", r"^/heatSources/modulation$"),
    diagnostics=_diagnostics,
)
