"""Privacy, polling, naming, and logical-device rules for PointT resources."""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from . import rrc, rrc_contract_dhw, rrc_contracts
from .circuit_watch import CIRCUIT_LIST_PATHS
from .dhw_safety import assess_dhw_safety, is_dhw_safety_path
from .energy_contracts import assess_energy, is_energy_collection
from .gateway_admin import CHANGING_PATHS as GATEWAY_CHANGING_PATHS
from .gateway_admin import OPT_IN_PATHS as GATEWAY_ADMIN_PATHS
from .gateway_admin import WIZARD_STEPS_PATH
from .heat_source_lists import ENTRY_LIST_PATTERN
from .i18n import localize
from .legacy_bus_controls import (
    APPLIANCE_TYPE_PATH,
    CAN_OUTDOOR_PATH,
    COMPRESSOR_PATH,
    HC_LEVEL_NAMES,
    SUMMARY_ALARM_PATH,
)
from .legacy_holidays import icom_delete_slot, icom_slot_field, is_legacy_holiday_path
from .name_translations import name_part
from .pointt import Resource
from .poll_group import PollGroup as PollGroup
from .read_contracts import assess_runtime, is_monitor_collection, is_runtime_path
from .softener_log import is_softener_log_path
from .start_counters import assess_start_counter, is_start_counter_path
from .startup_data import is_static_startup_resource
from .switch_programs import assess_switch_program, is_switch_program_path, program_kind
from .unit_contracts import canonical_unit, implied_unit, read_types, schema_units
from .water_softener import softener_capability, softener_schema_issue
from .write_policies import rrc_kwargs

if TYPE_CHECKING:
    from .local_only import LocalOnlyDefinition


class CapabilityMaturity(StrEnum):
    """Evidence level for exposing a discovered PointT capability."""

    OBSERVED = "observed"
    UNDERSTOOD = "understood"
    VERIFIED = "verified"
    WRITE_VERIFIED = "write_verified"


@dataclass(frozen=True, slots=True)
class FunctionGroup:
    """A resource group, never evidence of a separate PointT device."""

    kind: str
    logical_id: str
    name: str


@dataclass(frozen=True, slots=True)
class _EntitySchemaRule:
    """Expected live schema for an optional catalog resource."""

    pattern: re.Pattern[str]
    resource_types: frozenset[str]
    units: frozenset[str] = frozenset()
    # Whether a Celsius rule also takes Fahrenheit: only for a reading whose
    # entity takes its unit from the answer, never for one shown or written
    # in a fixed unit.
    fahrenheit: bool = True
    # Whether a reading without a unit matches as well (RV095: no stricter
    # than the unnamed reading it was before).
    unitless: bool = False

    def matches(self, resource: Resource) -> bool:
        """Return whether a resource matches the narrowly accepted schema.

        A decimal number may also come as a whole number; a unit matches in
        any reviewed spelling.
        """
        metadata = resource.metadata
        unit = implied_unit(resource.path, metadata.unit)
        units = (
            schema_units(self.units)
            if self.fahrenheit
            else frozenset(canonical_unit(item) for item in self.units)
        )
        return metadata.resource_type in read_types(self.resource_types) and (
            not self.units
            or canonical_unit(unit) in units
            or (self.unitless and not (unit or "").strip())
        )


_ADDITIONAL_SCALAR_RULES = (
    # The zone setpoints are shown in °C, written by the zone controls and
    # climates and confirmed by their number: Fahrenheit is no valid value.
    _EntitySchemaRule(
        re.compile(
            r"^/zones/zone[^/]+/(?:heating|cooling)/(?:manualRoomSetpoint|temporaryRoomSetpoint)$"
        ),
        frozenset({"floatValue"}),
        frozenset({"C"}),
        fahrenheit=False,
    ),
    _EntitySchemaRule(
        re.compile(r"^/zones/zone[^/]+/(?:heating|cooling)/operationMode$"),
        frozenset({"stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/dhwCircuits/[^/]+/dhwType$"),
        frozenset({"stringValue"}),
    ),
)


def is_additional_app_scalar(path: str) -> bool:
    """Recognize the separately reviewed zone and DHW scalar additions."""
    return any(rule.pattern.fullmatch(path) for rule in _ADDITIONAL_SCALAR_RULES)


def additional_app_value(resource: Resource) -> float | str | None:
    """Reject malformed samples and changed units on every state update."""
    if not resource.has_value or not _matches_optional_app_schema(resource):
        return None
    value = resource.value
    if resource.metadata.resource_type == "stringValue":
        return (
            value
            if isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable()
            else None
        )
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value in {32767, -32768}
        or not resource.metadata.numeric_error_states_valid
        or value in resource.metadata.numeric_error_values
    ):
        return None
    return float(value)


_PRIVATE_PATHS = frozenset(
    {
        "/gateway/serialId",
        "/gateway/thirdPartyLicenseInformation",
        "/gateway/tosAccepted",
        "/gateway/uuid",
        "/system/country",
        "/system/dateTime",
        "/system/info",
    }
)

_PRIVATE_PREFIXES = ("/gateway/wifi",)
# The firmware version and build of the Wi-Fi module identify nobody; they
# are shown like the gateway's own firmware version. Everything else below
# /gateway/wifi (network name, addresses, access points, pairing) stays
# private.
_PUBLIC_VERSION_PATHS = frozenset(
    {"/gateway/wifi/versionFirmware", "/gateway/wifi/versionFirmwareBuild"}
)
# The versions of the Wi-Fi and HomematicIP modules (disabled diagnostic
# sensors, read once).
MODULE_VERSION_PATHS = (
    *sorted(_PUBLIC_VERSION_PATHS),
    "/gateway/hmip/versionOS",
    "/gateway/hmip/versionApplication",
)

# B-06: the away status of a user of the automatic absence is read for its
# own binary sensor only: it never becomes a generic entity, and a stored
# inventory keeps only its description.
_AWAY_STATUS = re.compile(r"^/system/autoAway/users/us[1-9][0-9]?/awayStatus$")
_PRIVATE_PATTERNS = (
    re.compile(r"^/devices/[^/]+/(?:inclusionTime|sgtin)$", re.IGNORECASE),
    # R-25: the settings of the solar commissioning (address and port of the
    # inverter) and the inverter details; its state is shown on an air
    # conditioner (``aircon_pv_commissioning``).
    re.compile(
        r"^/pv/commissioning(?:/(?:params|inverterInfo)(?:/.*)?)?$", re.IGNORECASE
    ),
    _AWAY_STATUS,
)

# C8 (CT-E07, CT-F05): resources of RRC controllers that hold device keys,
# passwords, personal or location data. They are never requested, stored,
# polled or exported: ``/devices/devN`` lists the radio key (``dlk``) and the
# radio identifier (``sgtin``) of a device, the product lookup takes an
# identifier as its query, and the user and installer resources hold names,
# addresses, phone numbers and e-mail addresses.
_NEVER_READ_PATHS = frozenset({"/gateway/userPassword", "/system/autoAway/users/list"})
# The user entries of the automatic absence (``users/us1/name`` holds a first
# name, base64 coded) are personal data like the list; only each user's away
# status is read (B-06, ``_AWAY_STATUS``).
_NEVER_READ_USERS = r"^/system/autoAway/users(?:/.*)?$"
_NEVER_READ_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^/devices/dev[0-9]+(?:/.*)?$",
        r"^/devices/productLookup.*$",
        # N-23: the test resource of a gateway; what reading it does is not
        # known, and no known value lives below it.
        r"^/gateway/test(?:/.*)?$",
        r"^/devices/[^/]+/homematicip(?:/.*)?$",
        r"^/gateway/(?:user|installer)(?:/.*)?$",
        r"^/system/location(?:/.*)?$",
        _NEVER_READ_USERS,
    )
)

_OPT_IN_DIAGNOSTIC_PATHS = frozenset(
    {
        "/gateway/serialId",
        "/gateway/uuid",
        "/system/country",
        "/system/info",
        # R-39: the Wi-Fi signal and addresses, the acceptance of the terms
        # of use and the system time (``gateway_admin``).
        *GATEWAY_ADMIN_PATHS,
    }
)

# The holiday state a heating or hot water circuit reports itself
# (``…/holidayMode/activated``), shown by ``holiday_reported``.
HOLIDAY_REPORTED_PATTERN: Final = (
    r"^/(?:heatingCircuits/hc[1-9][0-9]{0,2}|dhwCircuits/dhw[1-9][0-9]{0,2})"
    r"/holidayMode/activated$"
)
_NO_ENTITY_PATHS = frozenset(
    {
        "/notifications",
        # P17b: the summary alarm of a CAN system feeds the faults only.
        SUMMARY_ALARM_PATH,
        "/devices",
        "/devices/list",
        "/solarCircuits",
        "/pool",
        "/ventilation",
        "/ventilation/zone1",
        "/zones",
        "/zones/configuration",
        "/zones/list",
        "/pv",
        "/pv/list",
        "/gateway",
        "/gateway/tzInfo",
        "/gateway/update",
        # P19-F4: the directory of the system's software update.
        "/system/update",
        # L-24: the status icons of a room controller give states of their
        # own (``rrc_system_entities``); the list itself is no entity.
        "/gateway/ui/icons",
        "/system",
        "/system/awayMode",
        "/system/sensors",
        "/system/sensors/temperatures",
        "/system/variableTariff",
        "/heatingCircuits",
        "/dhwCircuits",
        "/heatSources",
        "/heatSources/info",
        "/holidayMode/list",
        "/holidayMode/configuration",
        "/holidayMode/activeModes",
        "/holidayMode/activated",
        "/holidayMode/enabled",
    }
)

_NO_ENTITY_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^/devices/(?!list$)[^/]+$",
        r"^/solarCircuits/[^/]+$",
        r"^/ventilation/zone[^/]+$",
        r"^/zones/zone[^/]+$",
        # The holiday state of a circuit: its own binary sensor.
        HOLIDAY_REPORTED_PATTERN,
        # GA96 (Q4): the lists of a heat source; only their number of
        # entries is a sensor of its own (``heat_source_lists``).
        ENTRY_LIST_PATTERN,
    )
)


@dataclass(frozen=True, slots=True)
class RefusedContainerLeaf:
    """A cloud reading below a directory the cloud refuses (HTTP 403).

    The cloud answers the reading itself, but never lists it: its directory
    is refused or not listed, so discovery reads it directly (P19,
    ``discovery_containers.section_children`` and
    ``discovery.LATE_CONTAINER_CHILDREN``). A gateway without it answers
    403 or 404, and the path is read again with the next discovery, like any
    other missing optional path.
    """

    path: str
    # German, English; the other languages follow the English name (i18n).
    names: tuple[str, str]
    # The shape a reading must have to become an entity.
    resource_types: frozenset[str]
    units: frozenset[str] = frozenset()
    enabled: bool = True


# Readings behind a refused directory with a reviewed meaning. The name, unit
# and default enablement of each are those of the same local reading
# (``local_only``), so a plant with only the cloud shows it like a plant with
# a local access. Other readings found there are offered like any reading the
# integration does not know.
REFUSED_CONTAINER_LEAVES: tuple[RefusedContainerLeaf, ...] = (
    # P19: the electric power of the compressor (``/heatSources/compressor``
    # answers 403).
    RefusedContainerLeaf(
        "/heatSources/compressor/powerElecActual",
        ("Elektrische Leistung Kompressor", "Compressor electric power"),
        frozenset({"floatValue"}),
        frozenset({"W", "kW"}),
    ),
    # P19: the electric power of the auxiliary heater (``/heatSources/eHeater``
    # is not listed).
    RefusedContainerLeaf(
        "/heatSources/eHeater/powerElecActual",
        ("Leistung Zuheizer", "Auxiliary heater power"),
        frozenset({"floatValue"}),
        frozenset({"W", "kW"}),
    ),
)
_REFUSED_LEAF_PATHS = frozenset(leaf.path for leaf in REFUSED_CONTAINER_LEAVES)


def is_refused_container_leaf(path: str) -> bool:
    """Whether ``path`` is a known reading behind a refused directory."""
    return path in _REFUSED_LEAF_PATHS


@dataclass(frozen=True, slots=True)
class GapReading:
    """X123: a cloud reading of the gap analysis with a reviewed meaning.

    Discovery asks these readings since 0.9.3-beta.8 also below a refused
    directory (``discovery_containers``); before they had no name and were
    offered like any reading the integration does not know. Each has a name,
    the shape its value must have and its default enablement here; a reading
    in another shape gives no entity (its schema guard). The meaning is
    expected, untested on a real installation, except for the supply target
    of a heating circuit, which plants report as a temperature in °C, and
    the auxiliary heater modulation, which K40 gateways with firmware
    16.00.01 report in % (as a whole number).
    """

    # The path as in ``_APP_PATH_NAMES`` ("*" for exactly one circuit).
    template: str
    # German, English; the other languages follow the English name (i18n).
    names: tuple[str, str]
    resource_types: frozenset[str]
    units: frozenset[str] = frozenset()
    enabled: bool = True
    # A fixed period of the local reads in seconds (``icom_supplements``),
    # whatever the kind of the reading; None: the period of its kind.
    period: float | None = None
    # Whether the reading may also come without a unit (RV095).
    unitless: bool = False

    @property
    def pattern(self) -> str:
        """The regular expression of the paths of this reading."""
        return "^" + re.escape(self.template).replace(r"\*", "[^/]+") + "$"


_PRESSURES: Final = frozenset({"bar", "mbar", "hPa", "kPa", "Pa"})
GAP_READINGS: tuple[GapReading, ...] = (
    GapReading(
        "/heatSources/additionalHeater/powerElecActualModulation",
        ("Modulation Zuheizer", "Auxiliary heater modulation"),
        frozenset({"floatValue"}),
        frozenset({"%"}),
    ),
    GapReading(
        "/heatSources/fallbackOperation/status",
        ("Ersatzbetrieb", "Fallback operation"),
        frozenset({"stringValue"}),
    ),
    # A setting of the hybrid control, like its strategy: disabled.
    GapReading(
        "/heatSources/hybrid/controlType",
        ("Hybrid-Regelungsart", "Hybrid control type"),
        frozenset({"stringValue"}),
        enabled=False,
    ),
    GapReading(
        "/heatSources/hybrid/llhTemperature",
        ("Temperatur hydraulische Weiche", "Low loss header temperature"),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    GapReading(
        "/heatSources/hybrid/oduSystemPressure",
        ("Systemdruck Außeneinheit", "Outdoor unit system pressure"),
        frozenset({"floatValue"}),
        _PRESSURES,
    ),
    GapReading(
        "/heatingCircuits/*/targetSupplyTemp",
        ("Vorlauf-Solltemperatur", "Target supply temperature"),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    GapReading(
        "/heatingCircuits/*/heatingFlowSetpoint",
        ("Vorlauf-Sollwert Heizen", "Heating supply setpoint"),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    # P69 (#157): the pump at the heat source, in percent; the cloud offers it
    # on an iCom heat pump (before an unnamed, disabled reading).
    GapReading(
        "/heatSources/CHpumpModulation",
        ("Modulation Primärpumpe", "Primary pump modulation"),
        frozenset({"floatValue"}),
        frozenset({"%"}),
    ),
)


_TEMPERATURE: Final = frozenset({"C"})
_PERCENT: Final = frozenset({"%"})
_NUMBER: Final = frozenset({"floatValue"})
_TEXT: Final = frozenset({"stringValue"})
_POWER: Final = frozenset({"W", "kW"})
# P98 (#166): readings the cloud of iCom systems offers with a value that had
# no name (an unnamed, disabled reading before 0.9.4, or none for a text).
# By the owner's rule every value gets an entity: a clear meaning is enabled
# like its kind (the supply temperature setpoint of a heating circuit like
# the circuit's measured supply temperature; the power of the heat source,
# in total, for heating and for hot water, and the temperatures), an
# unclear one is disabled, named after its path and shown in its unit only.
# The total power repeats ``hs1/actualPower`` on a single heat source and the
# flue gas temperature may repeat ``/system/sensors/temperatures/chimney``;
# both stay, as the app shows them. The setpoint reports "off" of a heating
# or cooling circuit as the states ``off_heat`` and ``off_cool``
# (``pointt.parsers``).
# They belong to the list below, so a local iCom access reads them as well
# where the cloud refuses them; their entities keep the entity IDs of the
# unnamed readings (``entity_id_names``).
_ENERGY: Final = frozenset({"kWh"})
ICOM_NAMED_READINGS: tuple[GapReading, ...] = (
    GapReading(
        "/heatingCircuits/*/supplyTemperatureSetpoint",
        ("Vorlauf-Solltemperatur", "Supply temperature setpoint"),
        _NUMBER,
        _TEMPERATURE,
    ),
    GapReading(
        "/heatSources/actualPower",
        ("Aktuelle Leistung Wärmeerzeuger", "Heat source current power"),
        _NUMBER,
        _POWER,
    ),
    GapReading(
        "/heatSources/actualCHPower",
        ("Aktuelle Leistung Heizen", "Current heating power"),
        _NUMBER,
        _POWER,
    ),
    GapReading(
        "/heatSources/actualDHWPower",
        ("Aktuelle Leistung Warmwasser", "Current hot water power"),
        _NUMBER,
        _POWER,
    ),
    GapReading(
        "/heatSources/chimneyTemperature",
        ("Abgastemperatur Wärmeerzeuger", "Heat source flue gas temperature"),
        _NUMBER,
        _TEMPERATURE,
    ),
    GapReading(
        "/system/sensors/temperatures/hotWater_t2",
        ("Warmwassertemperatur 2", "Hot water temperature 2"),
        _NUMBER,
        _TEMPERATURE,
    ),
    # Unclear meaning: disabled, named after the path.
    GapReading(
        "/heatSources/burnerPowerSetpoint",
        ("Brennerleistung Sollwert", "Burner power setpoint"),
        _NUMBER,
        _POWER,
        enabled=False,
    ),
    GapReading(
        "/heatSources/gasAirPressure",
        ("Gas-Luft-Druck", "Gas air pressure"),
        _NUMBER,
        _PRESSURES,
        enabled=False,
    ),
    GapReading(
        "/heatSources/energyMonitoring/tankLevel",
        ("Energie-Monitoring Tankstand", "Energy monitoring tank level"),
        _NUMBER,
        _ENERGY,
        enabled=False,
    ),
    GapReading(
        "/heatSources/energyMonitoring/minTankLevel",
        (
            "Energie-Monitoring minimaler Tankstand",
            "Energy monitoring minimum tank level",
        ),
        _NUMBER,
        _ENERGY,
        enabled=False,
    ),
    GapReading(
        "/heatSources/energyMonitoring/maxTankLevel",
        (
            "Energie-Monitoring maximaler Tankstand",
            "Energy monitoring maximum tank level",
        ),
        _NUMBER,
        _ENERGY,
        enabled=False,
    ),
    GapReading(
        "/heatSources/energyMonitoring/correctionFactor",
        ("Energie-Monitoring Korrekturfaktor", "Energy monitoring correction factor"),
        _NUMBER,
        enabled=False,
    ),
    GapReading(
        "/heatSources/energyMonitoring/startDateTime",
        ("Energie-Monitoring Startzeit", "Energy monitoring start time"),
        _TEXT,
        enabled=False,
    ),
)
# P69 (#157): readings an iCom gateway answers locally while the cloud refuses
# them (HTTP 403) or never reaches them (below a directory it refuses). With a
# local iCom access they are read locally for the cloud entity of the same
# path (``icom_supplements``); a system without a cloud reads them with its
# tree. Each has a name, the shape its value must have and its default
# enablement; a reading in another shape gives no entity. The meaning is
# expected from the gateway's tree, untested with values on a real
# installation. A "*" stands for exactly one circuit; "hs*" for one heat
# source.
ICOM_LOCAL_READINGS: tuple[GapReading, ...] = (
    GapReading(
        "/heatingCircuits/*/pumpModulation",
        ("Pumpenmodulation", "Pump modulation"),
        _NUMBER,
        _PERCENT,
    ),
    GapReading(
        "/heatSources/applianceSupplyTemperature",
        ("Vorlauftemperatur Wärmeerzeuger", "Heat source supply temperature"),
        _NUMBER,
        _TEMPERATURE,
    ),
    GapReading(
        "/heatSources/supplyTemperatureSetpoint",
        ("Vorlauf-Solltemperatur Wärmeerzeuger", "Heat source supply setpoint"),
        _NUMBER,
        _TEMPERATURE,
    ),
    GapReading(
        "/system/sensors/temperatures/switch",
        ("Temperatur hydraulische Weiche", "Low loss header temperature"),
        _NUMBER,
        _TEMPERATURE,
    ),
    GapReading("/heatingCircuits/*/status", ("Kreisstatus", "Circuit status"), _TEXT),
    GapReading("/dhwCircuits/*/status", ("Kreisstatus", "Circuit status"), _TEXT),
    # The operating times are counters in minutes, shown in hours
    # (``read_contracts.is_runtime_path``).
    GapReading(
        "/dhwCircuits/*/workingTime",
        ("Betriebszeit", "Operating time"),
        _NUMBER,
        frozenset({"min"}),
    ),
    GapReading(
        "/dhwCircuits/*/waterFlow",
        ("Wasserdurchfluss", "Water flow"),
        _NUMBER,
        frozenset({"l/min", "L/min"}),
    ),
    GapReading(
        "/heatSources/workingTime/centralHeating",
        ("Betriebszeit Heizen", "Heating operating time"),
        _NUMBER,
        frozenset({"min"}),
    ),
    GapReading(
        "/heatSources/workingTime/secondBurner",
        ("Betriebszeit Zuheizer", "Auxiliary heater operating time"),
        _NUMBER,
        frozenset({"min"}),
    ),
    # Disabled: most likely the same as the heat source's supply temperature,
    # technical setpoints, static or settings shown only as a reading.
    GapReading(
        "/system/appliance/actualSupplyTemperature",
        ("Vorlauftemperatur Gerät", "Appliance supply temperature"),
        _NUMBER,
        _TEMPERATURE,
        enabled=False,
    ),
    GapReading(
        "/heatSources/burnerModulationSetpoint",
        ("Modulations-Sollwert", "Modulation setpoint"),
        _NUMBER,
        _PERCENT,
        enabled=False,
    ),
    GapReading(
        "/heatSources/powerSetpoint",
        ("Leistungs-Sollwert", "Power setpoint"),
        _NUMBER,
        _PERCENT,
        enabled=False,
    ),
    GapReading(
        "/heatSources/fanSpeed_setpoint",
        ("Lüfterdrehzahl-Sollwert", "Fan speed setpoint"),
        _NUMBER,
        frozenset({"rpm", "RPM", "1/min"}),
        enabled=False,
    ),
    GapReading(
        "/heatSources/nominalCHPower",
        ("Nennleistung Heizen", "Nominal heating power"),
        _NUMBER,
        frozenset({"kW"}),
        enabled=False,
    ),
    GapReading(
        "/heatSources/nominalDHWPower",
        ("Nennleistung Warmwasser", "Nominal hot water power"),
        _NUMBER,
        frozenset({"kW"}),
        enabled=False,
    ),
    GapReading(
        "/heatSources/ChimneySweeper",
        ("Schornsteinfeger-Betrieb", "Chimney sweeper mode"),
        _TEXT,
        enabled=False,
    ),
    GapReading(
        "/heatSources/hs*/actualModulation",
        ("Modulation", "Modulation"),
        _NUMBER,
        _PERCENT,
        enabled=False,
    ),
    GapReading(
        "/heatSources/hs*/flameStatus",
        ("Wärmeerzeuger aktiv", "Heat source active"),
        _TEXT,
        enabled=False,
    ),
    GapReading(
        "/heatingCircuits/*/fastHeatupFactor",
        ("Schnellaufheizung", "Fast heat-up factor"),
        _NUMBER,
        _PERCENT,
        enabled=False,
    ),
    GapReading(
        "/heatingCircuits/*/temperatureRoomSetpoint",
        ("Raum-Solltemperatur", "Room setpoint temperature"),
        _NUMBER,
        _TEMPERATURE,
        enabled=False,
    ),
    GapReading(
        "/system/minOutdoorTemp",
        ("Minimale Außentemperatur", "Minimum outdoor temperature"),
        _NUMBER,
        _TEMPERATURE,
        enabled=False,
    ),
    GapReading(
        "/system/systemType",
        ("Anlagenart", "System variant"),
        _TEXT,
        enabled=False,
    ),
    # The fuel or consumption recording of the appliance (writable on the
    # gateway, set by hand): no growing total.
    GapReading(
        "/heatSources/energyMonitoring/consumption",
        ("Verbrauch Energie-Monitoring", "Energy monitoring consumption"),
        _NUMBER,
        frozenset({"kWh"}),
        enabled=False,
    ),
    # The installer access and the consent to the logging of the gateway,
    # shown only (``/gateway`` is never written), every 15 minutes.
    GapReading(
        "/gateway/instAccess",
        ("Fachmannzugang", "Installer access"),
        _TEXT,
        period=900.0,
    ),
    GapReading(
        "/gateway/instWriteAccess",
        ("Fachmann-Schreibzugriff", "Installer write access"),
        _TEXT,
        period=900.0,
    ),
    GapReading(
        "/gateway/logging/userAcceptance",
        ("Protokollierung freigegeben", "Logging accepted"),
        _TEXT,
        period=900.0,
    ),
    *ICOM_NAMED_READINGS,
)
# G1 (GA095): readings the cloud of a K30/K40 heat pump offers with a value
# that had no name (an unnamed, disabled reading before). The compressor
# speed, the refrigerant circuit status and the primary supply temperature
# (TC1) take the names of the same local readings; the thermal disinfection
# those of the room controller. TC1 is enabled like the local reading; the
# speed and the status repeat enabled entities (the modulation and, with one
# refrigerant circuit, the compressor status) and stay disabled, and so do the
# settings (the disinfection day and start time, the air flow of each
# ventilation level). The levels min, red, nom, max, dem and off are the
# stages of a ventilation unit (moisture protection, reduced, nominal,
# intensive, demand, off). A "*" stands for exactly one circuit or heat
# source. Their entities keep the entity IDs of the unnamed readings
# (``entity_id_names``). RV095: no stricter than the unnamed readings were:
# TC1 also without a unit, the start time and a ventilation level in any unit
# (some units report the air flow in m³/h). A start time in another unit than
# minutes keeps its entity and shows unknown (``time_of_day``).
_WHOLE_NUMBER: Final = frozenset({"integerValue", "floatValue"})
# The names as whole literals, so the translation check finds each one.
_VENTILATION_LEVELS: Final = (
    (
        "min",
        "Lüftungsstufe: Feuchteschutz (min)",
        "Ventilation level: moisture protection (min)",
    ),
    (
        "red",
        "Lüftungsstufe: Reduzierte Lüftung (red)",
        "Ventilation level: reduced (red)",
    ),
    ("nom", "Lüftungsstufe: Nennlüftung (nom)", "Ventilation level: nominal (nom)"),
    (
        "max",
        "Lüftungsstufe: Intensivlüftung (max)",
        "Ventilation level: intensive (max)",
    ),
    ("dem", "Lüftungsstufe: Bedarfslüftung (dem)", "Ventilation level: demand (dem)"),
    ("off", "Lüftungsstufe: Aus", "Ventilation level: off"),
)
CLOUD_NAMED_READINGS: tuple[GapReading, ...] = (
    # In the unit it is reported in (%, on some gateways Hz).
    GapReading(
        "/heatSources/*/refrigerant/compressorActualSpeed",
        ("Kompressor-Istdrehzahl", "Compressor speed"),
        _WHOLE_NUMBER,
        frozenset(),
        enabled=False,
    ),
    GapReading(
        "/heatSources/*/refrigerant/status",
        ("Kältekreis-Status", "Refrigerant circuit status"),
        _TEXT,
        enabled=False,
    ),
    GapReading(
        "/heatSources/additionalHeater/flowTemp",
        ("Vorlauftemperatur primär (TC1)", "Primary supply temperature (TC1)"),
        _NUMBER,
        _TEMPERATURE,
        unitless=True,
    ),
    GapReading(
        "/dhwCircuits/*/tddayTime",
        (
            "Startzeit der thermischen Desinfektion",
            "Thermal disinfection start time",
        ),
        _NUMBER,
        frozenset(),
        enabled=False,
    ),
    GapReading(
        "/dhwCircuits/*/tdweekDay",
        ("Tag der thermischen Desinfektion", "Thermal disinfection day"),
        _TEXT,
        enabled=False,
    ),
    *(
        GapReading(
            f"/ventilation/*/ventilationLevels/{level}",
            (german, english),
            _NUMBER,
            frozenset(),
            enabled=False,
        )
        for level, german, english in _VENTILATION_LEVELS
    ),
)
_CLOUD_NAMED_PATTERNS = tuple(
    (re.compile(reading.pattern), reading) for reading in CLOUD_NAMED_READINGS
)


@lru_cache(maxsize=1024)
def cloud_named_reading(path: str) -> GapReading | None:
    """G1: the reviewed reading of ``CLOUD_NAMED_READINGS`` for a path."""
    return next(
        (
            reading
            for pattern, reading in _CLOUD_NAMED_PATTERNS
            if pattern.fullmatch(path)
        ),
        None,
    )


ENERGY_MONITORING_PATH: Final = "/heatSources/energyMonitoring/consumption"
# P98: the settings of the energy monitoring (set on the gateway): no total.
ENERGY_MONITORING_DIRECTORY: Final = "/heatSources/energyMonitoring/"
FAN_SPEED_SETPOINT_PATH: Final = "/heatSources/fanSpeed_setpoint"
_ICOM_LOCAL_PATTERNS = tuple(
    (re.compile(reading.pattern), reading) for reading in ICOM_LOCAL_READINGS
)


@lru_cache(maxsize=1024)
def icom_local_reading(path: str) -> GapReading | None:
    """P69: the reviewed reading of ``ICOM_LOCAL_READINGS`` for a path."""
    return next(
        (
            reading
            for pattern, reading in _ICOM_LOCAL_PATTERNS
            if pattern.fullmatch(path)
        ),
        None,
    )


_POWER_CONSTRAINTS = "/system/powerConstraints/"


def _named_spec(path: str) -> LocalOnlyDefinition | None:
    """G2: the documented reading the local access names for a path."""
    # Imported here: the local definitions read this module.
    from .local_only import named_spec

    return named_spec(path)


def local_state_definition(path: str) -> LocalOnlyDefinition | None:
    """P19-F1: the reviewed local definition a power constraint state from
    the cloud takes (X117: name, states, default enablement), else None."""
    if not path.startswith(_POWER_CONSTRAINTS):
        return None
    # Imported here: the local definitions read this module.
    from .power_constraint_states import definition

    return definition(path)


_VERIFIED_PATHS = frozenset(
    {
        "/heatSources/Source/eHeater/status",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/actualHeatDemand",
        "/heatSources/actualModulation",
        "/heatSources/actualSupplyTemperature",
        "/heatSources/compressor/status",
        "/heatSources/currentEmergencyMode",
        "/heatSources/passiveCooling/inflowTemp",
        "/heatSources/pvContactState",
        "/heatSources/returnTemperature",
        "/heatSources/smartFunction/active",
        "/heatSources/systemPressure",
        "/heatSources/standbyMode",
        "/system/powerLimitation/active",
        "/system/sensors/temperatures/outdoor_t1",
        "/system/silentMode/enabled",
    }
)

_WRITE_VERIFIED_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/heatingCircuits/[^/]+/operationMode$",
        r"^/heatingCircuits/[^/]+/maxFlowTemp$",
        r"^/heatSources/additionalHeater/operationMode$",
        r"^/system/silentMode/enabled$",
    )
)

_VERIFIED_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/heatingCircuits/[^/]+/(?:currentRoomSetpoint|currentSuWiMode|heatCoolMode|operationMode|overallStatus)$",
        r"^/dhwCircuits/[^/]+/(?:actualTemp|chargeRemainingTime|currentSetpoint|currentTemperatureLevel|operationMode|overallStatus|tdMode)$",
        r"^/heatSources/hs[^/]+/(?:actualPower|defrostActive|powerPercentage)$",
        r"^/heatSources/hs[^/]+/brineCircuit/(?:collectorInflowTemp|collectorOutflowTemp)$",
        r"^/heatSources/emon/(?:totalConsumption|chConsumption|dhwConsumption)$",
    )
)

# X117: the maintenance and locking state of the appliance (a heating system
# without a room controller); a room controller has entities of its own.
APPLIANCE_MAINTENANCE_PATTERN: Final = (
    r"^/system/appliance/(?:firstMaintenanceRequest|lockingError|maintenanceRequest)$"
)
# The two of them that read "true" or "false".
APPLIANCE_FLAG_PATTERN: Final = (
    r"^/system/appliance/(?:lockingError|maintenanceRequest)$"
)

_UNDERSTOOD_PATHS = frozenset(
    {
        "/notifications",
        "/devices",
        "/devices/list",
        "/dhwCircuits",
        "/gateway",
        "/gateway/brand",
        "/gateway/dateTime",
        "/gateway/dataProcessing/status",
        # The switch-off time of the gateway's LEDs (0: off), in no
        # established unit; shown as reported and, where the gateway reports
        # it writable, a number as well (R-35, ``gateway_settings``).
        "/gateway/leds/inactivityTimeout",
        "/gateway/serialId",
        "/gateway/swPrefix",
        "/gateway/tosAccepted",
        "/gateway/tzInfo",
        "/gateway/tzInfo/timeZone",
        "/gateway/update",
        # Readings of the automatic update (a text, shown as reported).
        "/gateway/update/enabled",
        "/gateway/update/lastCheck",
        "/gateway/update/lastUpdate",
        "/gateway/update/status",
        "/gateway/uuid",
        "/gateway/versionFirmware",
        # P19-F4: the software update of the system (``system_update``).
        "/system/update/status",
        "/system/update/report",
        "/gateway/versionHardware",
        # L-46: the completed setup wizard steps, a text (``gateway_admin``).
        WIZARD_STEPS_PATH,
        "/heatSources",
        "/heatSources/additionalHeater/operationMode",
        "/heatSources/additionalHeater/primary/type",
        "/heatSources/chStatus",
        "/heatSources/emStatus",
        "/heatSources/flameStatus",
        "/heatSources/info",
        "/heatSources/numberOfStarts",
        "/heatSources/systemPressureRange",
        "/heatSources/smartFunction/enabled",
        "/holidayMode/list",
        "/holidayMode/configuration",
        "/holidayMode/activeModes",
        "/holidayMode/activated",
        "/holidayMode/enabled",
        "/heatingCircuits",
        "/system",
        "/system/awayMode",
        "/system/awayMode/enabled",
        "/system/brand",
        "/system/bus",
        "/system/country",
        "/system/dateTime",
        "/system/globalSeasonOptimizer/currentMode",
        "/system/iSRC/supportStatus",
        "/system/info",
        "/system/sensors",
        "/system/sensors/temperatures",
        "/system/sensors/temperatures/outdoorTemperatureSource",
        "/system/type",
        "/system/variableTariff",
        "/system/variableTariff/supportStatus",
        # P19: the readings behind a refused directory.
        *_REFUSED_LEAF_PATHS,
    }
)

_UNDERSTOOD_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/heatingCircuits/hc\d+$",
        r"^/dhwCircuits/dhw\d+$",
        r"^/heatSources/hs\d+$",
        r"^/heatingCircuits/[^/]+/(?:activeSwitchProgram|controlType|heatingType|manualRoomSetpoint|maxFlowTemp|name|suWiSwitchMode|switchProgramMode)$",
        r"^/heatingCircuits/[^/]+/(?:switchPrograms|temperatureLevels)$",
        r"^/heatingCircuits/[^/]+/switchPrograms/(?:[^/]+|name[^/]+)$",
        r"^/heatingCircuits/[^/]+/temperatureLevels/[^/]+$",
        r"^/dhwCircuits/[^/]+/(?:activeSwitchProgram|charge|chargeDuration|name|reduceTempOnAlarm|singleChargeSetpoint)$",
        r"^/dhwCircuits/[^/]+/temperatureLevels$",
        r"^/dhwCircuits/[^/]+/temperatureLevels/[^/]+$",
        r"^/heatSources/[^/]+/(?:heatPumpType|numberOfStarts|supplyFlowCondenserTemp|type|workingTime)$",
        r"^/heatSources/emon/coolingConsumption$",
        r"^/heatingCircuits/[^/]+/(?:actualHumidity|actualSupplyTemp(?:erature)?|awayTemperature|boostDuration|boostMode|boostRemainingTime|boostTemperature|operationSetpoints|pumpModulation|roomtemperature|setpointOptimization|suWiCoolingThreshold|suWiThreshold|temporaryRoomSetpoint)$",
        r"^/heatingCircuits/[^/]+/(?:cooling/(?:controlType|manualRoomSetpoint|operationMode|outdoorThreshold|roomTempSetpoint|temporaryRoomSetpoint)|cooling/temperatureLevels/on|openWindowDetection/(?:enabled|status))$",
        r"^/dhwCircuits/[^/]+/(?:currentFriwaSupplyTemperature|friwaPrimaryPumpModulation|inletTemperature|learningWeek|manualsetpoint|monitorValues|numberOfShowersAvailable|operationSetpoints|outletTemperature|outTemp|safetyTemperature|volumeFlow|waterTotalConsumption)$",
        r"^/dhwCircuits/[^/]+/(?:recirculation/enabled|sensor/(?:airBoxTemperature|atmosphericPressure|exhaustFlueGasTemperature|externalTankTemperature|fanSpeed|gasFlow|heatExchangerFlueGasTemperature|heatExchangerTemperature|waterFlow))$",
        r"^/heatSources/(?:electricityTotalConsumption|gasTotalConsumption|numberOfRefrigerantCircuitsInstalled|poolSetpointTemperature|poolStatus|poolTemperature|type|workingTime/totalSystem)$",
        r"^/heatSources/hybrid/(?:activeHeatSource|bivalentSetpoint|controlStrategy|outdoorStatus|outdoorVariant|reminderDate|reminderEnable|reminderLapsed)$",
        # G1 (#138, #150): the heat pump's own counters under its heat source,
        # in total and for heating and hot water.
        r"^/heatSources/hs[^/]+/(?:electricityTotalConsumption|operationHours|emon/(?:total|ch|dhw)Consumption)$",
        r"^/heatSources/emon/poolConsumption$",
        r"^/system/(?:healthStatus|appliance/(?:enabled|model|versionFirmware)|iSRC/installationStatus|powerGuard/active|powerLimitation/active)$",
        # X117: the maintenance and locking state of the appliance.
        APPLIANCE_MAINTENANCE_PATTERN,
        r"^/system/(?:awayMode/temperature|energyTariff/(?:electricity|gas|oil|pv)|lowNoise/(?:duration|mode)|seasonOptimizer/(?:coolingThreshold|heatingThreshold|mode)|silentMode/(?:enabled|powerReduction|startTime|stopTime)|systemOfUnits)$",
        r"^/system/variableTariff/(?:currentPriceCatagorization|priceInfo|supportStatus|tariffId|(?:ch|dhw)/(?:currentOpmode|currentSetpoint|highPriceDelta|highPriceEnable|lowPriceDelta|lowPriceEnable|midPriceSetpoint|optimization|status))$",
        r"^/system/sensors/temperatures/(?:chimney|return|supply_t1|supply_t1_setpoint)$",
        r"^/solarCircuits/[^/]+(?:/(?:collectorTemperature|dhwTankBottomTemperature|maxCylinderTemperature|maxTemperatureReached|pumpModulation|solarYield))?$",
        r"^/pool/(?:additionalHeater/poolMode|currentTemp|enabled|setpointTemp)$",
        r"^/ventilation/(?:operationModes/manual/fanSetpoint|zone[^/]+(?:/(?:exhaustFanLevel|maxIndoorAirQuality|maxRelativeHumidity|operationMode|ventilationLevels|filter/(?:maxRunTime|remainingTime)|sensors/supplyTemp))?)$",
        # P22.2: the summer bypass release and its duration; their readings
        # are disabled by default (not in the default-enabled patterns below).
        r"^/ventilation/zone[^/]+/summerBypass/(?:duration|enable)$",
        # Read-only diagnostic readings of a ventilation unit, disabled by
        # default (not in the default-enabled patterns below).
        r"^/ventilation/zone[^/]+/(?:demand/(?:indoorAirQuality|relativeHumidity)|sensors/(?:exhaustTemp|extractTemp|internalAirQuality|internalHumidity|outdoorTemp))$",
        r"^/zones/zone[^/]+(?:/(?:averageActualHumidity|averageCurrentTemperature|childLock|currentRoomSetpoint|icon|name|(?:cool|heat|heatCool)/(?:manualRoomSetpoint|operationMode|temporaryRoomSetpoint)))?$",
        r"^/devices/(?!list$)[^/]+(?:/(?:actualHumidity|assignedHC|battery|errors|name|productName|rfTimeofConnectionLost|roomtemperature|signal|type|versionFirmware|zoneId))?$",
        r"^/pv/(?:enable|surplusAvailable)$",
        r"^/dhwCircuits/waterTotalConsumption$",
        # The tank temperature a solar circuit reports.
        r"^/solarCircuits/[^/]+/dhwTankTemperature$",
        # The versions of the Wi-Fi and HomematicIP modules.
        r"^/gateway/(?:wifi/versionFirmware(?:Build)?|hmip/version(?:OS|Application))$",
        # P17b (P17.2): the readings of an iCom system on a CAN bus (read
        # only there; expected, untested on a real installation).
        r"^/system/(?:appliance/type|sensors/outdoorTemperatures/t1)$",
        r"^/systemStates/compressor$",
        r"^/dhwCircuits/[^/]+/(?:activeDhwTimeProgram|extraDhw/(?:activationStatus|stopTemp))$",
        # X123: the readings of the gap analysis.
        *(reading.pattern for reading in GAP_READINGS),
        # P69: the readings an iCom gateway answers locally.
        *(reading.pattern for reading in ICOM_LOCAL_READINGS),
        # G1: the named readings of a K30/K40 cloud.
        *(reading.pattern for reading in CLOUD_NAMED_READINGS),
        # The holiday state a circuit reports itself: a binary sensor of its
        # own (``holiday_reported``), never a generic entity.
        HOLIDAY_REPORTED_PATTERN,
        # GA96 (Q4): the lists of a heat source: a count of their entries.
        ENTRY_LIST_PATTERN,
    )
)

_DEFAULT_ENABLED_PATHS = frozenset(
    {
        "/heatSources/Source/eHeater/status",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/actualHeatDemand",
        "/heatSources/actualModulation",
        "/heatSources/actualSupplyTemperature",
        "/heatSources/chStatus",
        "/heatSources/compressor/status",
        "/heatSources/currentEmergencyMode",
        "/heatSources/emStatus",
        "/heatSources/flameStatus",
        "/heatSources/numberOfStarts",
        "/heatSources/returnTemperature",
        "/heatSources/passiveCooling/inflowTemp",
        "/heatSources/pvContactState",
        "/heatSources/smartFunction/active",
        "/heatSources/systemPressure",
        "/heatSources/standbyMode",
        "/system/sensors/temperatures/outdoor_t1",
        # P17b (P17.2 b, d, i, j): a CAN system's outdoor temperature,
        # compressor, extra hot water state and active hot water program.
        CAN_OUTDOOR_PATH,
        COMPRESSOR_PATH,
        # P19: the readings behind a refused directory that are enabled.
        *(leaf.path for leaf in REFUSED_CONTAINER_LEAVES if leaf.enabled),
    }
)

_DEFAULT_ENABLED_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/heatingCircuits/[^/]+/(?:currentRoomSetpoint|currentSuWiMode|heatCoolMode|overallStatus)$",
        r"^/dhwCircuits/[^/]+/(?:actualTemp|chargeRemainingTime|currentSetpoint|currentTemperatureLevel|overallStatus|tdMode)$",
        r"^/heatSources/hs[^/]+/(?:actualPower|defrostActive|powerPercentage)$",
        r"^/heatSources/hs[^/]+/brineCircuit/(?:collectorInflowTemp|collectorOutflowTemp)$",
        r"^/heatSources/[^/]+/(?:numberOfStarts|supplyFlowCondenserTemp|workingTime)$",
        r"^/heatSources/emon/(?:totalConsumption|chConsumption|dhwConsumption|coolingConsumption)$",
        r"^/heatingCircuits/[^/]+/(?:actualHumidity|actualSupplyTemp(?:erature)?|boostMode|boostRemainingTime|boostTemperature|pumpModulation|roomtemperature|temporaryRoomSetpoint)$",
        r"^/heatingCircuits/[^/]+/(?:cooling/(?:operationMode|roomTempSetpoint|temporaryRoomSetpoint)|openWindowDetection/status)$",
        r"^/dhwCircuits/[^/]+/(?:currentFriwaSupplyTemperature|friwaPrimaryPumpModulation|inletTemperature|numberOfShowersAvailable|outletTemperature|outTemp|volumeFlow|waterTotalConsumption)$",
        r"^/dhwCircuits/[^/]+/(?:recirculation/enabled|sensor/(?:airBoxTemperature|atmosphericPressure|exhaustFlueGasTemperature|externalTankTemperature|fanSpeed|gasFlow|heatExchangerFlueGasTemperature|heatExchangerTemperature|waterFlow))$",
        r"^/heatSources/(?:electricityTotalConsumption|gasTotalConsumption|poolTemperature|workingTime/totalSystem)$",
        r"^/heatSources/hybrid/(?:activeHeatSource|outdoorStatus|reminderLapsed)$",
        r"^/heatSources/hs[^/]+/(?:electricityTotalConsumption|operationHours|emon/(?:total|ch|dhw)Consumption)$",
        r"^/heatSources/emon/poolConsumption$",
        r"^/system/(?:healthStatus|lowNoise/mode|powerGuard/active|powerLimitation/active|silentMode/enabled)$",
        APPLIANCE_MAINTENANCE_PATTERN,
        r"^/system/sensors/temperatures/(?:chimney|return|supply_t1|supply_t1_setpoint)$",
        r"^/solarCircuits/[^/]+/(?:collectorTemperature|dhwTankBottomTemperature|maxCylinderTemperature|maxTemperatureReached|pumpModulation|solarYield)$",
        r"^/pool/(?:currentTemp|enabled|setpointTemp)$",
        r"^/ventilation/(?:operationModes/manual/fanSetpoint|zone[^/]+/(?:exhaustFanLevel|maxIndoorAirQuality|maxRelativeHumidity|operationMode|ventilationLevels|filter/remainingTime|sensors/supplyTemp))$",
        r"^/zones/zone[^/]+/(?:averageActualHumidity|averageCurrentTemperature|childLock|currentRoomSetpoint|(?:cool|heat|heatCool)/(?:operationMode|temporaryRoomSetpoint))$",
        r"^/devices/(?!list$)[^/]+/(?:actualHumidity|battery|errors|rfTimeofConnectionLost|roomtemperature)$",
        r"^/pv/surplusAvailable$",
        r"^/dhwCircuits/waterTotalConsumption$",
        r"^/solarCircuits/[^/]+/dhwTankTemperature$",
        r"^/dhwCircuits/[^/]+/(?:activeDhwTimeProgram|extraDhw/activationStatus)$",
        # X123: the readings of the gap analysis that are enabled.
        *(reading.pattern for reading in GAP_READINGS if reading.enabled),
        # P69: the enabled readings an iCom gateway answers locally.
        *(reading.pattern for reading in ICOM_LOCAL_READINGS if reading.enabled),
        # G1: the enabled named readings of a K30/K40 cloud.
        *(reading.pattern for reading in CLOUD_NAMED_READINGS if reading.enabled),
    )
)

_APP_RESOURCE_SCHEMA_RULES = (
    # #81: the price deltas of the variable tariff are temperature
    # differences, in kelvin when the gateway reports no unit.
    _EntitySchemaRule(
        re.compile(
            r"^/system/variableTariff/(?:ch|dhw)/(?:highPriceDelta|lowPriceDelta)$"
        ),
        frozenset({"floatValue"}),
        frozenset({"C", "K"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^/heatSources/(?:currentEmergencyMode|pvContactState|standbyMode)$"
        ),
        frozenset({"stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^/heatSources/(?:additionalHeater/(?:operationMode|primary/(?:status|type))|smartFunction/(?:active|enabled))$"
        ),
        frozenset({"booleanValue", "stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/heatSources/passiveCooling/inflowTemp$"),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/heatSources/hs[^/]+/actualPower$"),
        frozenset({"floatValue"}),
        frozenset({"W", "kW"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/heatSources/hs[^/]+/powerPercentage$"),
        frozenset({"floatValue"}),
        frozenset({"%"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^/heatSources/hs[^/]+/brineCircuit/(?:collectorInflowTemp|collectorOutflowTemp)$"
        ),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/heatSources/hs[^/]+/defrostActive$"),
        frozenset({"booleanValue", "stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^(?:/heatingCircuits/[^/]+/(?:actualSupplyTemp(?:erature)?|awayTemperature|boostTemperature|roomtemperature|suWiCoolingThreshold|suWiThreshold|temporaryRoomSetpoint|cooling/(?:manualRoomSetpoint|outdoorThreshold|roomTempSetpoint|temporaryRoomSetpoint)|cooling/temperatureLevels/on)|/dhwCircuits/[^/]+/(?:currentFriwaSupplyTemperature|inletTemperature|manualsetpoint|outletTemperature|outTemp|sensor/(?:airBoxTemperature|exhaustFlueGasTemperature|externalTankTemperature|heatExchangerFlueGasTemperature|heatExchangerTemperature))|/system/(?:awayMode/temperature|sensors/temperatures/(?:chimney|return|supply_t1|supply_t1_setpoint)|seasonOptimizer/(?:coolingThreshold|heatingThreshold)|variableTariff/ch/(?:currentSetpoint|highPriceDelta|lowPriceDelta|midPriceSetpoint))|/heatSources/(?:hybrid/bivalentSetpoint|poolSetpointTemperature|poolTemperature)|/solarCircuits/[^/]+/(?:collectorTemperature|dhwTankBottomTemperature|maxCylinderTemperature)|/pool/(?:currentTemp|setpointTemp)|/ventilation/zone[^/]+/sensors/(?:supplyTemp|exhaustTemp|extractTemp|outdoorTemp)|/zones/zone[^/]+/(?:averageCurrentTemperature|currentRoomSetpoint|(?:cool|heat|heatCool)/(?:manualRoomSetpoint|temporaryRoomSetpoint))|/devices/(?!list$)[^/]+/roomtemperature)$"
        ),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^(?:/heatingCircuits/[^/]+/(?:actualHumidity|pumpModulation)|/dhwCircuits/[^/]+/(?:friwaPrimaryPumpModulation|sensor/fanSpeed)|/solarCircuits/[^/]+/pumpModulation|/zones/zone[^/]+/averageActualHumidity|/devices/(?!list$)[^/]+/(?:actualHumidity|battery|signal))$"
        ),
        frozenset({"floatValue"}),
        frozenset({"%"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/gateway/update/(?:enabled|lastCheck|lastUpdate)$"),
        frozenset({"stringValue"}),
    ),
    # The power reduction of the silent mode is a whole percentage the
    # gateway reports as an integer (``system_controls_extra``).
    _EntitySchemaRule(
        re.compile(r"^/system/silentMode/powerReduction$"),
        frozenset({"floatValue", "integerValue"}),
        frozenset({"%"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^(?:/heatingCircuits/[^/]+/(?:boostMode|openWindowDetection/(?:enabled|status)|setpointOptimization)|/dhwCircuits/[^/]+/recirculation/enabled|/heatSources/hybrid/(?:reminderEnable|reminderLapsed)|/system/(?:appliance/enabled|powerGuard/active|powerLimitation/active|silentMode/enabled)|/solarCircuits/[^/]+/maxTemperatureReached|/pool/enabled|/zones/zone[^/]+/childLock|/pv/(?:enable|surplusAvailable))$"
        ),
        frozenset({"booleanValue", "stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(r"^/solarCircuits/[^/]+/dhwTankTemperature$"),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    # P17b (P17.2 b, i): the temperatures of a CAN system in °C.
    _EntitySchemaRule(
        re.compile(
            r"^(?:/system/sensors/outdoorTemperatures/t1|/dhwCircuits/[^/]+/extraDhw/stopTemp)$"
        ),
        frozenset({"floatValue"}),
        frozenset({"C"}),
    ),
    # P17b (P17.2 i): "ON" while extra hot water runs (a text).
    _EntitySchemaRule(
        re.compile(r"^/dhwCircuits/[^/]+/extraDhw/activationStatus$"),
        frozenset({"stringValue"}),
    ),
    _EntitySchemaRule(
        re.compile(
            r"^/gateway/(?:wifi/versionFirmware(?:Build)?|hmip/version(?:OS|Application))$"
        ),
        frozenset({"stringValue"}),
    ),
    # P19: the readings behind a refused directory, in their reviewed shape.
    *(
        _EntitySchemaRule(
            re.compile(re.escape(leaf.path)), leaf.resource_types, leaf.units
        )
        for leaf in REFUSED_CONTAINER_LEAVES
    ),
    # X123: the readings of the gap analysis, in their reviewed shape.
    *(
        _EntitySchemaRule(
            re.compile(reading.pattern), reading.resource_types, reading.units
        )
        for reading in GAP_READINGS
    ),
    # P69: the readings an iCom gateway answers locally, in their reviewed
    # shape (the operating times by their read contract, before these rules).
    *(
        _EntitySchemaRule(
            re.compile(reading.pattern), reading.resource_types, reading.units
        )
        for reading in ICOM_LOCAL_READINGS
    ),
    # G1: the named readings of a K30/K40 cloud, in their reviewed shape.
    *(
        _EntitySchemaRule(
            re.compile(reading.pattern),
            reading.resource_types,
            reading.units,
            unitless=reading.unitless,
        )
        for reading in CLOUD_NAMED_READINGS
    ),
)

# A writable Home Assistant control already represents each of these resources.
# Keep the additional read-only mirror available for advanced users without
# showing the same setting twice on a fresh installation.
_READ_ONLY_CONTROL_MIRROR_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"^/system/awayMode/enabled$",
        r"^/system/silentMode/enabled$",
        r"^/heatingCircuits/[^/]+/(?:manualRoomSetpoint|maxFlowTemp|operationMode)$",
        r"^/heatSources/additionalHeater/operationMode$",
        r"^/heatingCircuits/[^/]+/temperatureLevels/(?:comfort2|eco)$",
        r"^/dhwCircuits/[^/]+/(?:charge|chargeDuration|operationMode|reduceTempOnAlarm|singleChargeSetpoint)$",
        r"^/dhwCircuits/[^/]+/temperatureLevels/(?:eco|high|low)$",
    )
)

_FAST_TOKENS = (
    "actual",
    "current",
    "status",
    "remaining",
    "demand",
    "modulation",
    "pressure",
    "temperature",
    "setpoint",
    "mode",
    "charge",
)

_STATIC_TOKENS = (
    "brand",
    "country",
    "heatingtype",
    "heatpumptype",
    "name",
    "swprefix",
    "type",
    "versionfirmware",
    "versionhardware",
)

_GERMAN_NAMES = {
    "activeSwitchProgram": "Aktives Zeitprogramm",
    "actualHeatDemand": "Aktuelle Wärmeanforderung",
    "actualModulation": "Aktuelle Modulation",
    "actualSupplyTemperature": "Vorlauftemperatur",
    # P22.1: the short name of a circuit's supply temperature.
    "actualSupplyTemp": "Vorlauftemperatur",
    "actualTemp": "Warmwasser-Isttemperatur",
    "actualPower": "Aktuelle Leistung",
    "brand": "Marke",
    "bus": "Systembus",
    "charge": "Extra-Warmwasser",
    "chargeDuration": "Dauer Extra-Warmwasser",
    "chargeRemainingTime": "Restzeit Extra-Warmwasser",
    "chStatus": "Heizbetrieb",
    "controlType": "Regelungsart",
    "collectorInflowTemp": "Sole-Eintrittstemperatur",
    "collectorOutflowTemp": "Sole-Austrittstemperatur",
    "country": "Land",
    "currentRoomSetpoint": "Wunschtemperatur",
    "currentSetpoint": "Aktueller Sollwert",
    "currentSuWiMode": "Aktueller Heiz-/Kühlstatus",
    "currentTemperatureLevel": "Aktuelles Temperaturniveau",
    "dateTime": "Datum und Uhrzeit",
    "defrostActive": "Abtauvorgang",
    "emStatus": "Energiemanagement-Status",
    "enabled": "Aktiviert",
    "actualHumidity": "Aktuelle Luftfeuchtigkeit",
    "activeHeatSource": "Aktiver Wärmeerzeuger",
    "assignedHC": "Zugeordneter Heizkreis",
    "atmosphericPressure": "Luftdruck",
    "averageActualHumidity": "Mittlere Luftfeuchtigkeit",
    "averageCurrentTemperature": "Mittlere Raumtemperatur",
    "battery": "Batteriestand",
    "bivalentSetpoint": "Bivalenzpunkt",
    "boostDuration": "Boost-Dauer",
    "boostMode": "Boost",
    "boostRemainingTime": "Verbleibende Boost-Zeit",
    "boostTemperature": "Boost-Temperatur",
    "childLock": "Kindersicherung",
    "collectorTemperature": "Kollektortemperatur",
    "currentFriwaSupplyTemperature": "Aktuelle FriWa-Vorlauftemperatur",
    "currentOpmode": "Aktuelle Betriebsart",
    "currentPriceCatagorization": "Aktuelle Preisstufe",
    "currentTemp": "Isttemperatur",
    "dhwTankBottomTemperature": "Speichertemperatur unten",
    "electricityTotalConsumption": "Stromverbrauch gesamt",
    "errors": "Störungen",
    "exhaustFanLevel": "Abluft-Lüfterstufe",
    "fanSetpoint": "Lüfter-Sollwert",
    "fanSpeed": "Lüfterdrehzahl",
    "filter": "Filter",
    "friwaPrimaryPumpModulation": "FriWa-Primärpumpe",
    "gasFlow": "Gasdurchfluss",
    "gasTotalConsumption": "Gasverbrauch gesamt",
    "healthStatus": "Anlagenzustand",
    "highPriceDelta": "Sollwertänderung bei hohem Preis",
    "highPriceEnable": "Hoher Preis aktiv",
    "inletTemperature": "Eintrittstemperatur",
    "installationStatus": "Installationsstatus",
    "learningWeek": "Lernwoche",
    "lowPriceDelta": "Sollwertänderung bei niedrigem Preis",
    "lowPriceEnable": "Niedriger Preis aktiv",
    "manualsetpoint": "Manueller Sollwert",
    "maxCylinderTemperature": "Maximale Speichertemperatur",
    "maxIndoorAirQuality": "Maximale Innenluftqualität",
    "maxRelativeHumidity": "Maximale relative Luftfeuchtigkeit",
    "maxRunTime": "Maximale Filterlaufzeit",
    "maxTemperatureReached": "Maximaltemperatur erreicht",
    "model": "Modell",
    "midPriceSetpoint": "Sollwert bei mittlerem Preis",
    "numberOfRefrigerantCircuitsInstalled": "Anzahl Kältemittelkreise",
    "numberOfShowersAvailable": "Verfügbare Duschen",
    "operationHours": "Betriebsstunden",
    "optimization": "Tarifoptimierung",
    "outletTemperature": "Austrittstemperatur",
    "outTemp": "Ausgangstemperatur",
    "poolMode": "Pool-Betriebsart",
    "poolSetpointTemperature": "Pool-Solltemperatur",
    "poolStatus": "Poolstatus",
    "poolTemperature": "Pooltemperatur",
    "powerReduction": "Leistungsreduzierung",
    "productName": "Produktname",
    "remainingTime": "Restlaufzeit",
    "rfTimeofConnectionLost": "Funkverbindung unterbrochen seit",
    "roomtemperature": "Raumtemperatur",
    "safetyTemperature": "Sicherheitstemperatur aktiv",
    "systemOfUnits": "Einheitensystem",
    "tariffId": "Tarif-ID",
    "setpointOptimization": "Sollwertoptimierung",
    "signal": "Signalstärke",
    "solarYield": "Solarertrag",
    "startTime": "Startzeit",
    "stopTime": "Endzeit",
    "surplusAvailable": "PV-Überschuss verfügbar",
    "totalSystem": "Betriebszeit Wärmeerzeuger gesamt",
    "ventilationLevels": "Lüftungsstufe",
    "volumeFlow": "Volumenstrom",
    "waterFlow": "Wasserdurchfluss",
    "waterTotalConsumption": "Wasserverbrauch gesamt",
    "zoneId": "Zonenzuordnung",
    "flameStatus": "Wärmeerzeuger aktiv",
    "heatCoolMode": "Heiz-/Kühlbetrieb",
    "heatingType": "Heizsystem",
    "heatPumpType": "Wärmepumpentyp",
    "manualRoomSetpoint": "Manueller Sollwert",
    "maxFlowTemp": "Maximale Vorlauftemperatur",
    "name": "Name",
    "numberOfStarts": "Anzahl der Starts",
    "operationMode": "Betriebsart",
    "overallStatus": "Betriebsstatus",
    "powerPercentage": "Aktuelle Leistung in Prozent",
    "reduceTempOnAlarm": "Temperaturabsenkung bei Störung",
    "returnTemperature": "Rücklauftemperatur",
    "serialId": "Seriennummer",
    "singleChargeSetpoint": "Solltemperatur Extra-Warmwasser",
    "supplyFlowCondenserTemp": "Austrittstemperatur Kondensator (TC3)",
    "switchProgramMode": "Art des Zeitprogramms",
    "systemPressure": "Systemdruck",
    "systemPressureRange": "Zulässiger Druckbereich",
    "tdMode": "Thermische Desinfektion",
    "timeZone": "Zeitzone",
    "type": "Anlagentyp",
    "uuid": "Gateway-ID",
    "versionFirmware": "Firmwareversion",
    "versionHardware": "Hardwareversion",
    "workingTime": "Betriebszeit",
    "outdoor_t1": "Außentemperatur",
    "outdoorTemperatureSource": "Quelle der Außentemperatur",
    "supportStatus": "Unterstützungsstatus",
    "info": "Systeminformationen",
    "swPrefix": "Softwarefamilie",
}

# The heat sources' supply temperature is the system supply ("system supply
# flow temperature" in the API documentation): behind a buffer cylinder it is
# the heating side's flow, not the heat pump's own flow (TC1). The name of a
# heating circuit's supply temperature stays. The heat sources' return
# temperature is the return into the heat source (TC0 of a heat pump), not
# the return of a heating circuit.
_GERMAN_PATH_NAMES = {
    "/gateway/dataProcessing/status": "Datenverarbeitungsstatus",
    "/gateway/dataProcessing/progress": "Fortschritt Datenverarbeitung",
    "/gateway/internetTimeStatus": "Status Internetzeit",
    "/heatSources/actualSupplyTemperature": "Vorlauftemperatur Anlage",
    "/heatSources/returnTemperature": "Rücklauf zum Wärmeerzeuger",
    "/heatSources/Source/eHeater/status": "Status elektrischer Zuheizer",
    "/heatSources/additionalHeater/operationMode": "Betriebsart des Zuheizers",
    "/heatSources/additionalHeater/primary/status": "Status des primären Zuheizers",
    "/heatSources/additionalHeater/primary/type": "Typ des primären Zuheizers",
    "/heatSources/compressor/status": "Status Kompressor",
    "/heatSources/currentEmergencyMode": "Notbetrieb",
    "/heatSources/passiveCooling/inflowTemp": "Frostschutztemperatur Kühlung",
    "/heatSources/pvContactState": "PV-Kontaktstatus",
    "/heatSources/smartFunction/active": "Smart Function aktiv",
    "/heatSources/smartFunction/enabled": "Smart Function aktiviert",
    "/heatSources/standbyMode": "Standby-Betrieb",
    "/system/awayMode/enabled": "Abwesenheitsmodus",
    "/system/appliance/enabled": "Anlage aktiviert",
    # X117: the maintenance and locking state of the appliance.
    "/system/appliance/maintenanceRequest": "Wartungsanforderung",
    "/system/appliance/firstMaintenanceRequest": "Erste Wartungsanforderung",
    "/system/appliance/lockingError": "Verriegelnde Störung",
    "/system/powerGuard/active": "Power Guard aktiv",
    "/system/powerLimitation/active": "Leistungsbegrenzung aktiv",
    "/system/silentMode/enabled": "Flüstermodus aktiviert",
    "/pv/enable": "Photovoltaik aktiviert",
    "/pv/surplusAvailable": "PV-Überschuss verfügbar",
    "/holidayMode/activeModes": "Aktive Urlaubsmodi",
    "/holidayMode/configuration": "Urlaubskonfiguration",
    "/holidayMode/list": "Urlaubszeiten",
    "/system/holidayMode": "Urlaubsmodus",
    "/system/globalSeasonOptimizer/currentMode": "Aktueller Heiz-/Kühlstatus",
    "/system/seasonOptimizer/mode": "Saisonumschaltung",
    "/system/iSRC/supportStatus": "iSRC-Unterstützung",
    "/system/iSRC/installationStatus": "iSRC-Installationsstatus",
    "/system/variableTariff/supportStatus": "Variabler Tarif \N{EN DASH} Unterstützung",
    # Heating and hot water each report these two: their readings say which.
    "/system/variableTariff/ch/optimization": "Tarifoptimierung Heizen",
    "/system/variableTariff/dhw/optimization": "Tarifoptimierung Warmwasser",
    "/system/variableTariff/ch/status": "Tarifstatus Heizen",
    "/system/variableTariff/dhw/status": "Tarifstatus Warmwasser",
    # P17b (P17.2 b, d): the names of the usual readings.
    CAN_OUTDOOR_PATH: "Außentemperatur",
    COMPRESSOR_PATH: "Status Kompressor",
    # P19: the readings behind a refused directory.
    **{leaf.path: leaf.names[0] for leaf in REFUSED_CONTAINER_LEAVES},
}

_ENGLISH_NAMES = {
    "activeSwitchProgram": "Active schedule",
    "actualHeatDemand": "Current heat demand",
    "actualModulation": "Current modulation",
    "actualSupplyTemperature": "Supply temperature",
    "actualSupplyTemp": "Supply temperature",
    "actualTemp": "Hot water temperature",
    "actualPower": "Current power",
    "brand": "Brand",
    "bus": "System bus",
    "charge": "Extra hot water",
    "chargeDuration": "Extra hot water duration",
    "chargeRemainingTime": "Extra hot water remaining time",
    "chStatus": "Central heating status",
    "controlType": "Control type",
    "collectorInflowTemp": "Brine inlet temperature",
    "collectorOutflowTemp": "Brine outlet temperature",
    "country": "Country",
    "currentRoomSetpoint": "Target temperature",
    "currentSetpoint": "Current setpoint",
    "currentSuWiMode": "Current heating/cooling status",
    "currentTemperatureLevel": "Current temperature level",
    "dateTime": "Date and time",
    "defrostActive": "Defrost active",
    "emStatus": "Energy management status",
    "enabled": "Enabled",
    "actualHumidity": "Current humidity",
    "activeHeatSource": "Active heat source",
    "assignedHC": "Assigned heating circuit",
    "atmosphericPressure": "Atmospheric pressure",
    "averageActualHumidity": "Average humidity",
    "averageCurrentTemperature": "Average room temperature",
    "battery": "Battery level",
    "bivalentSetpoint": "Bivalence point",
    "boostDuration": "Boost duration",
    "boostMode": "Boost",
    "boostRemainingTime": "Boost remaining time",
    "boostTemperature": "Boost temperature",
    "childLock": "Child lock",
    "collectorTemperature": "Collector temperature",
    "currentFriwaSupplyTemperature": "Current fresh-water supply temperature",
    "currentOpmode": "Current operation mode",
    "currentPriceCatagorization": "Current price category",
    "currentTemp": "Current temperature",
    "dhwTankBottomTemperature": "Tank bottom temperature",
    "electricityTotalConsumption": "Total electricity consumption",
    "errors": "Faults",
    "exhaustFanLevel": "Exhaust fan level",
    "fanSetpoint": "Fan setpoint",
    "fanSpeed": "Fan speed",
    "filter": "Filter",
    "friwaPrimaryPumpModulation": "Fresh-water primary pump",
    "gasFlow": "Gas flow",
    "gasTotalConsumption": "Total gas consumption",
    "healthStatus": "System health",
    "highPriceDelta": "High-price setpoint delta",
    "highPriceEnable": "High price enabled",
    "inletTemperature": "Inlet temperature",
    "installationStatus": "Installation status",
    "learningWeek": "Learning week",
    "lowPriceDelta": "Low-price setpoint delta",
    "lowPriceEnable": "Low price enabled",
    "manualsetpoint": "Manual setpoint",
    "maxCylinderTemperature": "Maximum cylinder temperature",
    "maxIndoorAirQuality": "Maximum indoor air quality",
    "maxRelativeHumidity": "Maximum relative humidity",
    "maxRunTime": "Maximum filter runtime",
    "maxTemperatureReached": "Maximum temperature reached",
    "model": "Model",
    "midPriceSetpoint": "Mid-price setpoint",
    "numberOfRefrigerantCircuitsInstalled": "Number of refrigerant circuits",
    "numberOfShowersAvailable": "Available showers",
    "operationHours": "Operating hours",
    "optimization": "Tariff optimization",
    "outletTemperature": "Outlet temperature",
    "outTemp": "Output temperature",
    "poolMode": "Pool mode",
    "poolSetpointTemperature": "Pool target temperature",
    "poolStatus": "Pool status",
    "poolTemperature": "Pool temperature",
    "powerReduction": "Power reduction",
    "productName": "Product name",
    "remainingTime": "Remaining time",
    "rfTimeofConnectionLost": "RF connection lost since",
    "roomtemperature": "Room temperature",
    "safetyTemperature": "Safety temperature active",
    "systemOfUnits": "System of units",
    "tariffId": "Tariff ID",
    "setpointOptimization": "Setpoint optimization",
    "signal": "Signal strength",
    "solarYield": "Solar yield",
    "startTime": "Start time",
    "stopTime": "Stop time",
    "surplusAvailable": "PV surplus available",
    "totalSystem": "Heat source total operating time",
    "ventilationLevels": "Ventilation level",
    "volumeFlow": "Volume flow",
    "waterFlow": "Water flow",
    "waterTotalConsumption": "Total water consumption",
    "zoneId": "Zone assignment",
    "flameStatus": "Heat source active",
    "heatCoolMode": "Heating/cooling mode",
    "heatingType": "Heating system",
    "heatPumpType": "Heat pump type",
    "manualRoomSetpoint": "Manual setpoint",
    "maxFlowTemp": "Maximum supply temperature",
    "name": "Name",
    "numberOfStarts": "Number of starts",
    "operationMode": "Operation mode",
    "overallStatus": "Operating status",
    "powerPercentage": "Current power percentage",
    "reduceTempOnAlarm": "Temperature reduction during fault",
    "returnTemperature": "Return temperature",
    "serialId": "Serial number",
    "singleChargeSetpoint": "Extra hot water setpoint",
    "supplyFlowCondenserTemp": "Condenser outlet temperature (TC3)",
    "switchProgramMode": "Schedule type",
    "systemPressure": "System pressure",
    "systemPressureRange": "Permitted pressure range",
    "tdMode": "Thermal disinfection",
    "timeZone": "Time zone",
    "type": "System type",
    "uuid": "Gateway ID",
    "versionFirmware": "Firmware version",
    "versionHardware": "Hardware version",
    "workingTime": "Operating time",
    "outdoor_t1": "Outdoor temperature",
    "outdoorTemperatureSource": "Outdoor temperature source",
    "supportStatus": "Support status",
    "info": "System information",
    "swPrefix": "Software family",
}

_ENGLISH_PATH_NAMES = {
    "/gateway/dataProcessing/status": "Data processing status",
    "/gateway/dataProcessing/progress": "Data processing progress",
    "/gateway/internetTimeStatus": "Internet time status",
    "/heatSources/actualSupplyTemperature": "System supply temperature",
    "/heatSources/returnTemperature": "Return to the heat source",
    "/heatSources/Source/eHeater/status": "Auxiliary heater status",
    "/heatSources/additionalHeater/operationMode": "Auxiliary heater operation mode",
    "/heatSources/additionalHeater/primary/status": "Primary auxiliary heater status",
    "/heatSources/additionalHeater/primary/type": "Primary auxiliary heater type",
    "/heatSources/compressor/status": "Compressor status",
    "/heatSources/currentEmergencyMode": "Emergency mode",
    "/heatSources/passiveCooling/inflowTemp": "Cooling frost protection temperature",
    "/heatSources/pvContactState": "PV contact status",
    "/heatSources/smartFunction/active": "Smart Function active",
    "/heatSources/smartFunction/enabled": "Smart Function enabled",
    "/heatSources/standbyMode": "Standby mode",
    "/system/awayMode/enabled": "Away mode",
    "/system/appliance/enabled": "System enabled",
    "/system/appliance/maintenanceRequest": "Maintenance request",
    "/system/appliance/firstMaintenanceRequest": "First maintenance request",
    "/system/appliance/lockingError": "Locking fault",
    "/system/powerGuard/active": "Power Guard active",
    "/system/powerLimitation/active": "Power limitation active",
    "/system/silentMode/enabled": "Silent mode enabled",
    "/pv/enable": "Photovoltaics enabled",
    "/pv/surplusAvailable": "PV surplus available",
    "/holidayMode/activeModes": "Active holiday modes",
    "/holidayMode/configuration": "Holiday configuration",
    "/holidayMode/list": "Holiday periods",
    "/system/holidayMode": "Holiday mode",
    "/system/globalSeasonOptimizer/currentMode": "Current heating/cooling status",
    "/system/seasonOptimizer/mode": "Season switching",
    "/system/iSRC/supportStatus": "iSRC support",
    "/system/iSRC/installationStatus": "iSRC installation status",
    "/system/variableTariff/supportStatus": "Variable tariff \N{EN DASH} support",
    "/system/variableTariff/ch/optimization": "Tariff optimization heating",
    "/system/variableTariff/dhw/optimization": "Tariff optimization hot water",
    "/system/variableTariff/ch/status": "Tariff status heating",
    "/system/variableTariff/dhw/status": "Tariff status hot water",
    CAN_OUTDOOR_PATH: "Outdoor temperature",
    COMPRESSOR_PATH: "Compressor status",
    **{leaf.path: leaf.names[1] for leaf in REFUSED_CONTAINER_LEAVES},
}

# T0 is the system supply sensor of a heat pump's controller. On a boiler
# without a low-loss header the same path is the boiler's own flow, so the
# code is only part of the name where a heat source reads as a heat pump
# (German, English).
_HEAT_PUMP_PATH_NAMES = {
    "/heatSources/actualSupplyTemperature": (
        "Vorlauftemperatur Anlage (T0)",
        "System supply temperature (T0)",
    ),
}


def named_by_plant_type(path: str) -> bool:
    """Whether the name of ``path`` depends on a heat pump in the plant."""
    return path in _HEAT_PUMP_PATH_NAMES


# The weekly programs of the further program kinds, by translation key.
_PROGRAM_ROOT = re.compile(r"^/(heatingCircuits|dhwCircuits|ventilation|zones)/[^/]+/")
_FURTHER_PROGRAM_NAMES = {
    "/heatingCircuits/*/cooling/switchPrograms/A": "name_part_program_cooling",
    "/zones/*/switchPrograms/heating": "name_part_program_zone_heating",
    "/zones/*/switchPrograms/cooling": "name_part_program_zone_cooling",
    "/ventilation/*/switchPrograms/cp": "name_part_program_ventilation",
    "/dhwCircuits/*/switchPrograms/program1": "name_part_program_hot_water",
}


def can_dhw_program_name(path: str) -> str | None:
    """The name of a CAN system's hot water program
    (``/dhwCircuits/dhwN/dhwTimePrograms/<name>``) as the gateway reports
    it; None for any other path."""
    kind = program_kind(path)
    if kind is None or kind.key != "legacy_bus_dhw":
        return None
    match = kind.pattern.fullmatch(path)
    return None if match is None else match["program"]


# Reviewed names whose meaning depends on the parent resource. A wildcard
# occupies exactly one circuit/zone ID, never an arbitrary suffix or subtree.
# Keep both languages together so a technical leaf such as "on" or "gas"
# cannot acquire the meaning of a different device family.
_APP_PATH_NAMES = {
    # P17b (P17.2 i, j): extra hot water and the active program of a CAN
    # system.
    "/dhwCircuits/*/extraDhw/activationStatus": (
        "Extra-Warmwasser aktiv",
        "Extra hot water active",
    ),
    "/dhwCircuits/*/extraDhw/stopTemp": (
        "Extra-Warmwasser Stopptemperatur",
        "Extra hot water stop temperature",
    ),
    "/dhwCircuits/*/extraDhw/time": (
        "Extra-Warmwasser Dauer",
        "Extra hot water duration",
    ),
    "/dhwCircuits/*/activeDhwTimeProgram": ("Aktives Zeitprogramm", "Active schedule"),
    "/heatingCircuits/*/switchPrograms/A": ("Zeitprogramm A", "Time program A"),
    "/heatingCircuits/*/switchPrograms/B": ("Zeitprogramm B", "Time program B"),
    "/dhwCircuits/*/switchPrograms/A": ("Zeitprogramm A", "Time program A"),
    "/dhwCircuits/*/switchPrograms/B": ("Zeitprogramm B", "Time program B"),
    "/heatSources/hybrid/controlStrategy": (
        "Hybrid-Regelungsstrategie",
        "Hybrid control strategy",
    ),
    "/heatSources/hybrid/outdoorStatus": (
        "Verbindungsstatus der Außeneinheit",
        "Outdoor unit connection status",
    ),
    "/heatSources/hybrid/outdoorVariant": (
        "Variante der Außeneinheit",
        "Outdoor unit variant",
    ),
    "/heatSources/hybrid/reminderDate": (
        "Energiepreis-Erinnerung: Datum",
        "Energy price reminder date",
    ),
    "/heatSources/hybrid/reminderEnable": (
        "Energiepreis-Erinnerung aktiviert",
        "Energy price reminder enabled",
    ),
    "/heatSources/hybrid/reminderLapsed": (
        "Energiepreis-Erinnerung fällig",
        "Energy price reminder due",
    ),
    # X123: the readings of the gap analysis.
    **{reading.template: reading.names for reading in GAP_READINGS},
    # The system sensors of an iCom system; the flue gas and the return
    # temperature are told apart from those of the heat source.
    "/system/sensors/temperatures/chimney": (
        "Abgastemperatur (Systemfühler)",
        "Flue gas temperature (system sensor)",
    ),
    "/system/sensors/temperatures/return": (
        "Rücklauftemperatur (Systemfühler)",
        "Return temperature (system sensor)",
    ),
    "/system/sensors/temperatures/supply_t1": (
        "Vorlauftemperatur T1",
        "Supply temperature T1",
    ),
    "/system/sensors/temperatures/supply_t1_setpoint": (
        "Vorlauf-Sollwert T1",
        "Supply setpoint T1",
    ),
    # The readings of the heating curve and the room influence of a circuit,
    # named like their controls (``control_presentation``).
    "/heatingCircuits/*/heatCurveMin": (
        "Heizkurve Fußpunkt",
        "Heating curve base point",
    ),
    "/heatingCircuits/*/heatCurveMax": (
        "Heizkurve Endpunkt",
        "Heating curve end point",
    ),
    "/heatingCircuits/*/roomInfluence": ("Raumeinfluss", "Room influence"),
    "/heatingCircuits/*/awayTemperature": (
        "Abwesenheitstemperatur",
        "Away temperature",
    ),
    "/heatingCircuits/*/temperatureLevels/awayTemperature": (
        "Abwesenheitstemperatur",
        "Away temperature",
    ),
    # A name apart from the cooling threshold next to the heating limit
    # (suWiCoolingThreshold), which a circuit may report as well.
    "/heatingCircuits/*/cooling/outdoorThreshold": (
        "Kühlen: Außentemperaturgrenze",
        "Cooling: outdoor temperature limit",
    ),
    "/heatingCircuits/*/cooling/roomTempSetpoint": (
        "Kühlen: Raum-Solltemperatur",
        "Cooling: room setpoint",
    ),
    "/heatingCircuits/*/cooling/temperatureLevels/on": (
        "Kühlen: Temperaturstufe",
        "Cooling: target temperature level",
    ),
    # Own names for the cooling paths of a circuit, so that they are not read
    # as the heating circuit's second operating mode, control type or setpoint.
    "/heatingCircuits/*/cooling/operationMode": (
        "Kühlen: Betriebsart",
        "Cooling: operation mode",
    ),
    "/heatingCircuits/*/cooling/controlType": (
        "Kühlen: Regelungsart",
        "Cooling: control type",
    ),
    "/heatingCircuits/*/cooling/manualRoomSetpoint": (
        "Kühlen: Manueller Sollwert",
        "Cooling: manual setpoint",
    ),
    "/heatingCircuits/*/cooling/temporaryRoomSetpoint": (
        "Kühlen: Vorübergehender Raum-Sollwert",
        "Cooling: temporary room setpoint",
    ),
    "/heatingCircuits/*/openWindowDetection/enabled": (
        "Fenster-offen-Erkennung",
        "Open window detection",
    ),
    "/heatingCircuits/*/suWiCoolingThreshold": (
        "Kühlbeginn Außentemperatur",
        "Cooling start outdoor temperature",
    ),
    "/heatingCircuits/*/suWiSwitchMode": (
        "Sommer-/Winterumschaltung",
        "Summer/winter switching",
    ),
    "/heatingCircuits/*/suWiThreshold": (
        "Heizgrenze Außentemperatur",
        "Heating limit outdoor temperature",
    ),
    "/heatingCircuits/*/temporaryRoomSetpoint": (
        "Vorübergehender Raum-Sollwert",
        "Temporary room setpoint",
    ),
    "/pool/setpointTemp": ("Pool-Solltemperatur", "Pool target temperature"),
    "/solarCircuits/*/pumpModulation": (
        "Modulation der Solarpumpe",
        "Solar pump modulation",
    ),
    "/system/energyTariff/electricity": ("Strompreis", "Electricity price"),
    "/system/energyTariff/gas": ("Gaspreis", "Gas price"),
    "/system/energyTariff/oil": ("Ölpreis", "Oil price"),
    "/system/energyTariff/pv": ("Einspeisevergütung", "Feed-in tariff"),
    "/system/lowNoise/mode": (
        "Leiser Betrieb: Betriebsart",
        "Low-noise operation mode",
    ),
    "/system/lowNoise/duration": (
        "Leiser Betrieb: Dauer",
        "Low-noise operation: duration",
    ),
    "/system/silentMode/powerReduction": (
        "Flüstermodus: Leistungsreduzierung",
        "Silent mode: power reduction",
    ),
    "/system/silentMode/startTime": (
        "Flüstermodus: Startzeit",
        "Silent mode: start time",
    ),
    "/system/silentMode/stopTime": (
        "Flüstermodus: Endzeit",
        "Silent mode: stop time",
    ),
    "/gateway/update/enabled": ("Automatische Updates", "Automatic updates"),
    "/gateway/update/lastCheck": ("Letzte Update-Prüfung", "Last update check"),
    "/gateway/update/lastUpdate": ("Letztes Update", "Last update"),
    "/gateway/leds/inactivityTimeout": (
        "LED-Abschaltzeit",
        "LED switch-off time",
    ),
    # R-39, L-46 (``gateway_admin``).
    "/gateway/wifi/rssi": ("WLAN-Signalstärke", "Wi-Fi signal strength"),
    "/gateway/wifi/ip/ipv4": ("WLAN-IPv4-Adresse", "Wi-Fi IPv4 address"),
    "/gateway/wifi/ip/ipv6": ("WLAN-IPv6-Adresse", "Wi-Fi IPv6 address"),
    "/gateway/wifi/mac": ("WLAN-MAC-Adresse", "Wi-Fi MAC address"),
    "/gateway/tosAccepted": (
        "Nutzungsbedingungen akzeptiert",
        "Terms of use accepted",
    ),
    "/system/dateTime": ("Systemzeit", "System time"),
    "/gateway/wizardStepsDone": (
        "Abgeschlossene Einrichtungsschritte",
        "Completed setup steps",
    ),
    "/system/seasonOptimizer/coolingThreshold": (
        "Kühlbeginn Außentemperatur",
        "Cooling start outdoor temperature",
    ),
    "/system/seasonOptimizer/heatingThreshold": (
        "Heizgrenze Außentemperatur",
        "Heating limit outdoor temperature",
    ),
    "/ventilation/*/sensors/supplyTemp": ("Zulufttemperatur", "Supply air temperature"),
    # P22.2: the manual release of the summer bypass, not its flap position.
    "/ventilation/*/summerBypass/enable": (
        "Sommer-Bypass-Freigabe",
        "Summer bypass release",
    ),
    "/ventilation/*/summerBypass/duration": (
        "Dauer Sommer-Bypass",
        "Summer bypass duration",
    ),
    "/ventilation/*/sensors/exhaustTemp": (
        "Fortlufttemperatur",
        "Exhaust air temperature",
    ),
    "/ventilation/*/sensors/extractTemp": (
        "Ablufttemperatur",
        "Extract air temperature",
    ),
    "/ventilation/*/sensors/outdoorTemp": (
        "Außenlufttemperatur",
        "Outdoor air temperature",
    ),
    "/ventilation/*/sensors/internalAirQuality": (
        "Luftqualität innen",
        "Indoor air quality",
    ),
    "/ventilation/*/sensors/internalHumidity": (
        "Luftfeuchtigkeit innen",
        "Indoor humidity",
    ),
    "/ventilation/*/demand/indoorAirQuality": (
        "Bedarf nach Luftqualität",
        "Air quality demand",
    ),
    "/ventilation/*/demand/relativeHumidity": (
        "Bedarf nach Luftfeuchtigkeit",
        "Humidity demand",
    ),
    "/system/awayMode/temperature": ("Abwesenheitstemperatur", "Away temperature"),
    "/dhwCircuits/*/sensor/airBoxTemperature": (
        "Lufttemperatur im Gerätegehäuse",
        "Casing air temperature",
    ),
    "/dhwCircuits/*/sensor/exhaustFlueGasTemperature": (
        "Abgastemperatur",
        "Exhaust gas temperature",
    ),
    "/dhwCircuits/*/sensor/externalTankTemperature": (
        "Externe Speichertemperatur",
        "External tank temperature",
    ),
    "/dhwCircuits/*/sensor/heatExchangerFlueGasTemperature": (
        "Abgastemperatur am Wärmetauscher",
        "Heat exchanger flue gas temperature",
    ),
    "/dhwCircuits/*/sensor/heatExchangerTemperature": (
        "Wärmetauschertemperatur",
        "Heat exchanger temperature",
    ),
    "/dhwCircuits/*/monitorValues": (
        "Warmwasser-Messwerte",
        "Hot water monitoring values",
    ),
    # The temperature and the flow of the water drawn at the taps of a hot
    # water circuit (a fresh water station); the same parts of other paths,
    # such as the flow of a brine circuit, keep their general names.
    "/dhwCircuits/*/outTemp": ("Zapftemperatur", "Tap water temperature"),
    "/dhwCircuits/*/volumeFlow": ("Zapfmenge", "Tap water flow"),
    "/solarCircuits/*/dhwTankTemperature": (
        "Speichertemperatur Solar",
        "Solar tank temperature",
    ),
    "/gateway/wifi/versionFirmware": ("WLAN-Firmwareversion", "Wi-Fi firmware version"),
    "/gateway/wifi/versionFirmwareBuild": (
        "WLAN-Firmware-Build",
        "Wi-Fi firmware build",
    ),
    "/gateway/hmip/versionOS": ("HmIP-Betriebssystemversion", "HmIP OS version"),
    "/gateway/hmip/versionApplication": (
        "HmIP-Anwendungsversion",
        "HmIP application version",
    ),
}

_SUBKEY_NAMES = {
    "absoluteHighPressure": "Absoluter Maximaldruck",
    # L-44: the current price category as low, neutral or high.
    "price_level": "(niedrig/neutral/hoch)",
    "boiler_auxiliary_electricity": "Kessel-Hilfsstrom",
    "burner": "Brenner",
    "ch": "Heizung",
    "compressor": "Stromverbrauch Wärmepumpe",
    "cooling": "Kühlung",
    "cur_percent": "Aktueller Update-Fortschritt",
    "cur_step": "Aktueller Update-Schritt",
    "dhw": "Warmwasser",
    "eheater": "Stromverbrauch elektrischer Zuheizer",
    "electricity": "Stromverbrauch",
    "environmental_energy": "Umweltenergie (berechnet)",
    "highPressureThreshold": "Obere Druckgrenze",
    "highSystemPressure": "Hoher Systemdruck",
    "lowPressureThreshold": "Untere Druckgrenze",
    "lowSystemPressure": "Niedriger Systemdruck",
    "nsteps": "Update-Schritte gesamt",
    "outputProduced": "Erzeugte Wärme",
    "percent": "Update-Fortschritt",
    "pool": "Poolheizung",
    "progress.cur_percent": "Aktueller Fortschritt",
    "progress.cur_step": "Aktueller Schritt",
    "progress.nsteps": "Schritte gesamt",
    "progress.percent": "Fortschritt",
    "shutOfPressureThreshold": "Abschaltdruck",
    "status.value": "Status",
    "total": "Gesamt",
    "value": "Status",
}

_ENGLISH_SUBKEY_NAMES = {
    "absoluteHighPressure": "Absolute maximum pressure",
    "price_level": "(low/neutral/high)",
    "boiler_auxiliary_electricity": "Boiler auxiliary electricity",
    "burner": "Burner",
    "ch": "Heating",
    "compressor": "Heat pump electricity consumption",
    "cooling": "Cooling",
    "cur_percent": "Current update progress",
    "cur_step": "Current update step",
    "dhw": "Hot water",
    "eheater": "Electric auxiliary heater consumption",
    "electricity": "Electricity consumption",
    "environmental_energy": "Environmental energy (calculated)",
    "highPressureThreshold": "Upper pressure limit",
    "highSystemPressure": "High system pressure",
    "lowPressureThreshold": "Lower pressure limit",
    "lowSystemPressure": "Low system pressure",
    "nsteps": "Total update steps",
    "outputProduced": "Heat produced",
    "percent": "Update progress",
    "pool": "Pool heating",
    "progress.cur_percent": "Current progress",
    "progress.cur_step": "Current step",
    "progress.nsteps": "Total steps",
    "progress.percent": "Progress",
    "shutOfPressureThreshold": "Shutdown pressure",
    "status.value": "Status",
    "total": "Total",
    "value": "Status",
}


def is_never_read(path: str) -> bool:
    """C8: a resource with keys or personal data that is never requested."""
    if _AWAY_STATUS.fullmatch(path):
        return False
    return path in _NEVER_READ_PATHS or any(
        pattern.fullmatch(path) for pattern in _NEVER_READ_PATTERNS
    )


def is_private_resource(path: str) -> bool:
    """Return whether a resource must never become an entity or diagnostic."""
    return (
        is_never_read(path)
        or path in _PRIVATE_PATHS
        or (path.startswith(_PRIVATE_PREFIXES) and path not in _PUBLIC_VERSION_PATHS)
        or any(pattern.fullmatch(path) for pattern in _PRIVATE_PATTERNS)
    )


def is_opt_in_diagnostic_resource(path: str) -> bool:
    """Return whether a private value may be exposed only when explicitly enabled."""
    return path in _OPT_IN_DIAGNOSTIC_PATHS


def is_read_only_control_mirror(path: str, *, rrc_plant: bool = False) -> bool:
    """Return whether a read-only entity duplicates an available control.

    ``rrc_plant``: the gateway is an RRC controller, whose contracts may
    declare further mirrors (S11).
    """
    return any(
        pattern.fullmatch(path) for pattern in _READ_ONLY_CONTROL_MIRROR_PATTERNS
    ) or (rrc_plant and rrc_contracts.is_mirror(path))


# The words of a reading name that denote an identifier, address, location or
# secret, in any spelling (ID, Id, Ssid, Mac ...). Shared by the local and the
# cloud readings. Words that only count as the last word of a name:
_PRIVATE_LAST_WORDS = frozenset(
    {
        "id",
        "ski",
        "ssid",
        "mac",
        "uuid",
        "fingerprint",
        "address",
        "key",
        "token",
        "pin",
        "user",
        "username",
        "owner",
        "location",
        "coordinates",
        "lat",
        "lon",
        "lng",
    }
)
# Since 0.9.0-alpha.2; like all words added since then, only for the last
# segment of a path when deciding whether a known entity is retired.
_ADDED_LAST_WORDS = frozenset({"ids", "addr"})
# Words that mark a name wherever they appear.
_PRIVATE_WORDS = frozenset(
    {
        "ip",
        "zip",
        "postal",
        "postcode",
        "gtin",
        "sgtin",
        "ean",
        "imei",
        "iban",
        "phone",
        "email",
        "password",
        "secret",
        "latitude",
        "longitude",
    }
)
_ADDED_WORDS = frozenset(
    {
        "latlong",
        "latlng",
        "gps",
        "identifier",
        "identifiers",
        "identification",
        "customer",
        "host",
        "hostname",
        "netmask",
        # C8: the key of a radio device (device link key).
        "dlk",
    }
)
_PRIVATE_WORD_PREFIXES = (
    "mac",
    "ipv",
    "serial",
    "passw",
    "cert",
    "uuid",
    "ssid",
    "latitud",
    "longitud",
    "coordinat",
    "postal",
    "imei",
    "iban",
    "secret",
)
_ADDED_WORD_PREFIXES = ("geoloc", "geopos", "bssid", "subnet", "ipaddr")
# "...Number" or "...Nr" after one of these words is a number that identifies.
_NUMBER_OWNERS = frozenset(
    {"house", "customer", "contract", "account", "order", "article", "part", "ser"}
)
_NUMBER_WORDS = frozenset({"number", "nr"})
_LONGITUDE_WORDS = frozenset({"long", "lng", "lon"})
# A code is private when it opens something.
_PRIVATE_CODE_WORDS = frozenset({"installer", "pairing", "access", "pin", "pass"})
_IP_VERSION = re.compile(r"ip(?:v?[46])(?![a-z])", re.IGNORECASE)
# "IDs" as one word ("gatewayIDs"), like "Ids".
_ID_PLURAL = re.compile(r"IDs(?![a-z])")
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", re.ASCII)
# Types of a single readable value; everything else is a structure, a list
# or configuration that feeds other features.
_UNKNOWN_VALUE_TYPES = frozenset({"floatValue", "integerValue", "stringValue"})
UNKNOWN_NUMBER = "number"
UNKNOWN_ENUM = "enum"
UNKNOWN_FLAG = "flag"
# G1 and G3 (GA095, decision 3 B): every other text, shown as reported, on
# every cloud gateway except an iCom gateway (K30/K40, ConnectKey, MX300 ...)
# and on a room controller.
UNKNOWN_TEXT = "text"
# G1: free texts that have a function of their own (the gateway clock).
_OWN_FUNCTION_TEXT: Final = re.compile(r"/gateway/(?:DateTime|dateTime)")


def identifier_name(name: str) -> bool:
    """A reading name that denotes an identifier, address, location or secret."""
    return _identifier_name(name, added=True)


def _earlier_identifier_name(name: str) -> bool:
    """The rules before 0.9.0-alpha.2, for the parents of a path."""
    return _identifier_name(name, added=False)


def _identifier_name(name: str, *, added: bool) -> bool:
    # "IPv4", "ipv6", "Ip4" as one word, whatever their spelling.
    last = _IP_VERSION.sub("_Ip_", name.rsplit(".", 1)[-1])
    if added:
        last = _ID_PLURAL.sub("Ids", last)
    spelled = _WORD.findall(last)
    words = [word.casefold() for word in spelled]
    if not words:
        return False
    if (
        words[-1] in _PRIVATE_LAST_WORDS
        or any(
            word in _PRIVATE_WORDS or word.startswith(_PRIVATE_WORD_PREFIXES)
            for word in words
        )
        or ("code" in words and not _PRIVATE_CODE_WORDS.isdisjoint(words))
    ):
        return True
    return (
        added
        and (
            words[-1] in _ADDED_LAST_WORDS
            # "moduleNo", "SerNo": "No" only as its own last word of a longer
            # name, never inside a word or at the start ("NoOfStarts").
            or (len(spelled) > 1 and spelled[-1] == "No")
            or any(
                word in _ADDED_WORDS or word.startswith(_ADDED_WORD_PREFIXES)
                for word in words
            )
            or ("lat" in words and not _LONGITUDE_WORDS.isdisjoint(words))
            or (
                len(words) > 1
                and words[-1] in _NUMBER_WORDS
                and words[-2] in _NUMBER_OWNERS
            )
            or words[-2:] == ["net", "mask"]
        )
    )


# A free text shows whatever the device sends, so the name of its path is
# checked more strictly than that of a number or a state (those keep the
# rules above, so no entity is lost): in any spelling, lower case, compound or
# plural, and in every part of the path. Identifiers and secrets stay out,
# states stay in (``_FREE_TEXT_STATE_WORDS``).
# A code is private when it opens or registers something.
_FREE_TEXT_CODE_OWNERS: Final = frozenset(
    {
        "activation",
        "registration",
        "auth",
        "pairing",
        "access",
        "installer",
        "install",
        "setup",
        "onboarding",
        "invite",
        "invitation",
        "claim",
        "otp",
        "pin",
        "pass",
        "verification",
        "security",
        "confirmation",
        "unlock",
        "reset",
        "connect",
        "qr",
    }
)
# Parts of a name anywhere in a word:
_FREE_TEXT_PRIVATE_PARTS: Final = re.compile(
    r"passw|passphrase|passcode|pwd|psk|wpa|credential|token|secret|apikey"
    r"|mail|phone|serial|login|logon|auth|session|cookie|bearer|jwt|iccid|imsi"
    r"|msisdn|cert|fingerprint|identif"
    # A code that opens or registers something, as one lower-case word
    # ("pincode", "pairingcode", "setupcode").
    rf"|(?:{'|'.join(sorted(_FREE_TEXT_CODE_OWNERS))})codes?"
    # Identifiers written as one lower-case word ("userid", "gwid",
    # "accesspointid", "extendedpanid", "deviceguid").
    r"|(?:user|device|gw|gateway|account|client|home|site|node|system|plant"
    r"|installation|customer|hardware|module|app|cloud|network|net|owner"
    r"|contract|tenant|accesspoint|pan|bridge|hub|radio|mesh|fabric)ids?$"
    r"|guids?$|udids?$"
)
# Whole words anywhere in the path: people, contact and address data, network
# addresses and short words for identifiers and secrets.
_FREE_TEXT_PRIVATE_WORDS: Final = frozenset(
    {
        "sn",
        "sno",
        "did",
        "pin",
        "otp",
        "nonce",
        "hash",
        "signature",
        "eui",
        "imei",
        "iban",
        "sim",
        "tel",
        "fax",
        "mobile",
        "url",
        "urls",
        "uri",
        "dns",
        "router",
        "host",
        "street",
        "city",
        "town",
        "address",
        "company",
        "person",
        "users",
        "dealer",
        "partner",
        "label",
        "labels",
        "nickname",
        "alias",
        "geo",
        "onboarding",
    }
)
# The last word of the last part: a name, a list of keys or identifiers, the
# address of the network's gateway.
_FREE_TEXT_PRIVATE_LAST_WORDS: Final = frozenset(
    {
        "name",
        "names",
        "key",
        "keys",
        "tokens",
        "ids",
        "secrets",
        "gateway",
        "contact",
        "contacts",
        # The address of a server or a network ("mqttServer", "meshLocalPrefix").
        "endpoint",
        "endpoints",
        "server",
        "servers",
        "broker",
        "prefix",
    }
)
# The last word of the last part that makes it a state, a mode, a type or a
# version ("authState", "simMode", "dealerMode"): such a text names no one,
# whatever the words before it (only the rules of every reading apply).
_FREE_TEXT_STATE_WORDS: Final = frozenset(
    {"state", "states", "status", "mode", "type", "enabled", "version"}
)
# A name of a product, model, type or time zone ("productName",
# "timeZoneName"), never of a person, a place or a device someone named.
_FREE_TEXT_TYPE_NAMES: Final = frozenset(
    {"product", "model", "type", "brand", "firmware", "software"}
)


@lru_cache(maxsize=4096)
def private_free_text(path: str) -> bool:
    """FX2: a path whose free text could carry an identifier, a secret, a
    name, contact or network data; never a free-text entity (cloud and local
    readings). Worked out once per path."""
    if _identifier_path(path):
        return True
    parts = [
        part for segment in path.strip("/").split("/") for part in segment.split(".")
    ]
    if not parts:
        return False
    leaf = [word.casefold() for word in _WORD.findall(parts[-1])]
    if leaf and (
        leaf[-1] in _FREE_TEXT_STATE_WORDS
        or (
            leaf[-1] == "name"
            and len(leaf) > 1
            and (
                leaf[-2] in _FREE_TEXT_TYPE_NAMES
                or "".join(leaf[:-1]).endswith("timezone")
            )
        )
    ):
        return False  # a state or a type: only the rules of every reading
    words: list[str] = []
    for part in parts:
        if _FREE_TEXT_PRIVATE_PARTS.search(part.casefold()):
            return True
        words.extend(word.casefold() for word in _WORD.findall(part))
    return bool(
        not _FREE_TEXT_PRIVATE_WORDS.isdisjoint(words)
        or identifier_name(parts[-1])
        or (leaf and (leaf[-1] in _FREE_TEXT_PRIVATE_LAST_WORDS or leaf[0] == "name"))
        or ("code" in leaf and not _FREE_TEXT_CODE_OWNERS.isdisjoint(words))
    )


@lru_cache(maxsize=4096)
def _identifier_in_a_part(path: str) -> bool:
    """Any part of a path names an identifier, by every rule; once per path
    (the sensor list is rebuilt after every changed cloud cycle)."""
    return any(identifier_name(part) for part in path.strip("/").split("/"))


def is_identifier_path(path: str) -> bool:
    """A path whose leaf or parents name an identifier, address or secret."""
    return _identifier_path(path)


# The number of the tariff an iCom tariff optimisation chose names a tariff,
# not a person, a device or an address: it is no identifier. Only this path;
# every other "ID" stays one.
_NOT_IDENTIFIER_PATHS: Final = frozenset({"/application/tbso/electricity/tariffID"})


def _identifier_path(path: str) -> bool:
    """An identifier in a path: the leaf by every rule, its parents only by
    the earlier ones, so a newer word never retires a whole subtree."""
    if path in _NOT_IDENTIFIER_PATHS:
        return False
    *parents, leaf = path.strip("/").split("/")
    return identifier_name(leaf) or any(
        _earlier_identifier_name(part) for part in parents
    )


def unknown_never_entity(resource: Resource) -> bool:
    """An unknown resource that can never become an entity, whatever its
    current value: private, an identifier, a name, a structure or
    configuration. Only these lose a registered entity (create-all)."""
    path = resource.path
    return bool(
        is_private_resource(path)
        or is_opt_in_diagnostic_resource(path)
        or path in _NO_ENTITY_PATHS
        or any(pattern.fullmatch(path) for pattern in _NO_ENTITY_PATTERNS)
        or _identifier_path(path)
        or path.endswith("/name")
        or resource.references
        or isinstance(resource.value, dict | list)
        or is_monitor_collection(path)
        or (
            resource.metadata.resource_type is not None
            and resource.metadata.resource_type not in _UNKNOWN_VALUE_TYPES
        )
    )


def unknown_entity_kind(
    resource: Resource, *, text: bool = False, rrc_plant: bool = False
) -> str | None:
    """Create-all (owner decision): the form of a cloud resource the
    integration does not know.

    A single number, a text with declared values or a true/false value
    becomes a read-only, disabled diagnostic sensor; never a control. With
    ``text`` (every cloud gateway except an iCom gateway, G1) and on a room
    controller (``rrc_plant``, G3), decision 3 B of 2026-12-08, every other
    text does as well, shown as reported; elsewhere free text stays out. The
    gateway clock and holiday periods have functions of their own.
    Identifiers, network and privacy data, names, lists, structures and
    configuration stay out; for a free text by the stricter rules of
    ``private_free_text``.
    A known resource in a shape its
    rules reject stays without an entity (its schema guard): an entity under
    its ID would replace the known entity's unit and statistics, and the
    known entity returns once the shape fits again.
    """
    path = resource.path
    known = capability_maturity(path) is not CapabilityMaturity.OBSERVED
    if known and not _named_in_another_unit(resource):
        return None  # known: its own rules and guards decide
    if (
        is_private_resource(path)
        or is_opt_in_diagnostic_resource(path)
        or path in _NO_ENTITY_PATHS
        or any(pattern.fullmatch(path) for pattern in _NO_ENTITY_PATTERNS)
        or _identifier_in_a_part(path)
        or path.endswith("/name")
        or resource.references
        or is_monitor_collection(path)
        or resource.values
        or resource.has_values
        or not resource.has_value
        or resource.metadata.resource_type not in _UNKNOWN_VALUE_TYPES
    ):
        return None
    value = resource.value
    if icom_delete_slot(path) is not None:
        # The delete marker of a holiday slot ("TRUE"/"FALSE", also 1/0):
        # on or off; a value that is neither shows unknown, never raw.
        return UNKNOWN_FLAG if isinstance(value, bool | int | float | str) else None
    if isinstance(value, bool):
        return UNKNOWN_FLAG
    if isinstance(value, int | float):
        return UNKNOWN_NUMBER if math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    if any(isinstance(item, str) for item in resource.metadata.allowed_values):
        return UNKNOWN_ENUM
    if value.strip().casefold() in ("true", "false"):
        return UNKNOWN_FLAG
    if not (text or rrc_plant):
        # Elsewhere free text stays out: it could carry an identifier.
        return None
    if _OWN_FUNCTION_TEXT.fullmatch(path) or is_legacy_holiday_path(path):
        # The gateway clock has its clock check, a holiday period its holiday
        # entities: no second sensor changing with every reading.
        return None
    if private_free_text(path):
        return None  # FX2: the stricter rules of a free text's path
    return UNKNOWN_TEXT


def _named_in_another_unit(resource: Resource) -> bool:
    """RV095B UPGRADE F2: a named reading of a K30/K40 cloud
    (``CLOUD_NAMED_READINGS``) of the reviewed type in a unit its rule
    rejects (TC1 in "%" or "K"). It was an unnamed reading in 0.9.4 and stays
    one: a disabled diagnostic number under the same unique ID, never an
    orphan. A reading of another type still gets no entity."""
    named = cloud_named_reading(resource.path)
    return (
        named is not None
        and resource.metadata.resource_type in read_types(named.resource_types)
        and not supports_entity(resource)
    )


def supports_entity(resource: Resource, *, rrc_plant: bool = False) -> bool:
    """Return whether the resource can yield at least one safe HA state."""
    return (
        capability_maturity(resource.path, **rrc_kwargs(rrc_plant))
        is not CapabilityMaturity.OBSERVED
        and not is_private_resource(resource.path)
        and resource.path not in _NO_ENTITY_PATHS
        and not any(pattern.fullmatch(resource.path) for pattern in _NO_ENTITY_PATTERNS)
        and not resource.references
        and not is_monitor_collection(resource.path)
        and resource.metadata.resource_type != "licenseInformation"
        and _matches_optional_app_schema(resource)
    )


def _matches_optional_app_schema(resource: Resource) -> bool:
    """Reject optional paths whose live type or unit is unexpected."""
    if rrc.scalar_field(resource.path):
        return rrc.scalar_value(resource) is not None
    if is_runtime_path(resource.path):
        return assess_runtime(resource).supported
    if is_dhw_safety_path(resource.path):
        return assess_dhw_safety(resource).supported
    if softener_capability(resource.path) is not None:
        return softener_schema_issue(resource) is None
    if is_start_counter_path(resource.path):
        return assess_start_counter(resource).supported
    if is_switch_program_path(resource.path):
        return assess_switch_program(resource).supported
    if local_state_definition(resource.path) is not None:
        # P19-F1: a text, as the same local reading.
        return resource.metadata.resource_type == "stringValue"
    for rule in _ADDITIONAL_SCALAR_RULES:
        if rule.pattern.fullmatch(resource.path):
            return (
                rule.matches(resource)
                and not resource.references
                and not resource.values
                and not isinstance(resource.value, dict | list)
            )
    for rule in _APP_RESOURCE_SCHEMA_RULES:
        if rule.pattern.fullmatch(resource.path):
            return rule.matches(resource)
    return True


@lru_cache(maxsize=4096)
def capability_maturity(path: str, *, rrc_plant: bool = False) -> CapabilityMaturity:
    """Return the curated evidence level for a concrete PointT path.

    On an RRC controller (``rrc_plant``) the paths of its contracts are
    understood (S11).
    """
    if rrc_plant and rrc_contracts.is_understood(path):
        return CapabilityMaturity.UNDERSTOOD
    if rrc.scalar_field(path):
        return CapabilityMaturity.UNDERSTOOD
    if is_switch_program_path(path):
        return CapabilityMaturity.UNDERSTOOD
    if softener_capability(path) is not None:
        return CapabilityMaturity.UNDERSTOOD
    if is_additional_app_scalar(path):
        return CapabilityMaturity.UNDERSTOOD
    if any(pattern.fullmatch(path) for pattern in _WRITE_VERIFIED_PATTERNS):
        return CapabilityMaturity.WRITE_VERIFIED
    if path in _VERIFIED_PATHS or any(
        pattern.fullmatch(path) for pattern in _VERIFIED_PATTERNS
    ):
        return CapabilityMaturity.VERIFIED
    if path in _UNDERSTOOD_PATHS or any(
        pattern.fullmatch(path) for pattern in _UNDERSTOOD_PATTERNS
    ):
        return CapabilityMaturity.UNDERSTOOD
    if local_state_definition(path) is not None:
        return CapabilityMaturity.UNDERSTOOD  # P19-F1
    return CapabilityMaturity.OBSERVED


_HEAT_SOURCE_ID = re.compile(r"^/heatSources/(hs\d+)(?:/|$)")
_HEAT_PUMP_TYPE = re.compile(r"^/heatSources/hs\d+/heatPumpType$")
SOURCE_TOTAL_PATHS = frozenset(
    {"/heatSources/numberOfStarts", "/heatSources/workingTime/totalSystem"}
)
FLAME_STATUS_PATH = "/heatSources/flameStatus"


def plant_duplicate_paths(paths: Iterable[str]) -> frozenset[str]:
    """Paths whose entities only repeat another entity on this plant.

    With exactly one heat source, the totals of all heat sources (starts and
    system run time) are the counters of that heat source. On a heat pump
    without a second heat source or a hybrid manager, the burner status
    follows the compressor. Such entities are created disabled; an entity
    that already exists keeps its setting, because Home Assistant applies an
    enabled default only when it registers an entity.
    """
    known = tuple(paths)
    sources = {
        match.group(1)
        for path in known
        if (match := _HEAT_SOURCE_ID.match(path)) is not None
    }
    duplicates: set[str] = set()
    if len(sources) == 1:
        duplicates.update(SOURCE_TOTAL_PATHS)
    if (
        len(sources) <= 1
        and any(_HEAT_PUMP_TYPE.fullmatch(path) for path in known)
        and not any(path.startswith("/heatSources/hybrid") for path in known)
    ):
        duplicates.add(FLAME_STATUS_PATH)
    return frozenset(duplicates)


# RV095 m16: a heat source's own collections of heating and hot water.
_HEAT_SOURCE_MODE_COLLECTION = re.compile(
    r"^/heatSources/hs\d+/emon/(ch|dhw)Consumption$"
)


def plant_repeated_collections(*plants: Mapping[str, Resource]) -> frozenset[str]:
    """Collections that count only what the gateway's collections count.

    With exactly one heat source and no hint of a hybrid system, the heat
    source's own collections of heating and hot water
    (``hs1/emon/chConsumption``) count what the gateway's collections of the
    same mode count (``/heatSources/emon/chConsumption``): their entities
    would repeat the same counters under the same names (an entity ID with
    "_2", the counters twice in the energy dashboard), so they get none. A
    hybrid system or several heat sources show them for each heat source,
    and so does a plant without the gateway's collection of that mode (a
    collection judged alone as well). The heat source's total
    (``totalConsumption``) keeps its entities, as before.

    RV095B: in doubt the counters stay. A hint of a hybrid system or of a
    boiler keeps them: a hybrid manager or its signals, a system or heat
    source type that names a hybrid system (``hybrid_evidence``), or a
    burner part in one of the gateway's collections (it may count the
    boiler). ``plants`` are the readings to judge and those of the whole
    plant; a hint in any of them counts.
    """
    from .local_only import hybrid_evidence, hybrid_path_counts

    readings = tuple(
        (path, resource) for plant in plants for path, resource in plant.items()
    )
    known = frozenset(path for path, _ in readings)
    sources = {
        match.group(1)
        for path in known
        if (match := _HEAT_SOURCE_ID.match(path)) is not None
    }
    if len(sources) != 1 or any(
        path.startswith("/heatSources/hybrid") for path in known
    ):
        return frozenset()
    if hybrid_evidence(
        (path, resource.value if resource.has_value else None)
        for path, resource in readings
        if hybrid_path_counts(path)
    ) or any(
        path.startswith(_GATEWAY_COLLECTIONS) and _reports_burner_part(resource)
        for path, resource in readings
    ):
        return frozenset()
    return frozenset(
        path
        for path in known
        if (match := _HEAT_SOURCE_MODE_COLLECTION.fullmatch(path)) is not None
        and f"{_GATEWAY_COLLECTIONS}{match.group(1)}Consumption" in known
    )


# The gateway's energy collections and the part that counts a boiler's burner
# (``burner_share.BURNER_PART``).
_GATEWAY_COLLECTIONS: Final = "/heatSources/emon/"
_BURNER_PART: Final = "burner"


def _reports_burner_part(resource: Resource) -> bool:
    """The collection names a burner part, whatever its value (0 as well)."""
    return is_energy_collection(resource) and any(
        key == _BURNER_PART for key, _ in assess_energy(resource).readings
    )


def entity_enabled_by_default(path: str, *, rrc_plant: bool = False) -> bool:
    """Apply the explicit user-facing default entity policy."""
    if rrc_plant and (enabled := rrc_contracts.default_enabled(path)) is not None:
        return enabled
    if rrc.scalar_field(path):
        return rrc.scalar_field(path) in {
            "temperatureActual",
            "temperatureHeatingSetpoint",
        }
    if softener_capability(path) is not None:
        return True
    if is_additional_app_scalar(path):
        return not path.endswith("/dhwType")
    if (local := local_state_definition(path)) is not None:
        return local.enabled  # P19-F1: as the same local reading
    if is_opt_in_diagnostic_resource(path) or is_read_only_control_mirror(
        path, **rrc_kwargs(rrc_plant)
    ):
        return False
    return path in _DEFAULT_ENABLED_PATHS or any(
        pattern.fullmatch(path) for pattern in _DEFAULT_ENABLED_PATTERNS
    )


# Read with the slow group so a firmware update while running is noticed (P22).
FIRMWARE_PATHS = ("/gateway/versionFirmware", "/system/appliance/versionFirmware")


# O50: cloud containers and lists that never become an entity. They only
# show new devices, zones or circuits, so an hourly read is enough.
_HOURLY_CONTAINER_PATHS = frozenset(
    {
        "/devices",
        "/devices/list",
        "/devices/inclusionWhitelist",
        "/solarCircuits",
        "/ventilation",
        "/zones/list",
        "/zones/configuration",
        "/heatSources/info",
    }
)
_HOURLY_CONTAINER_PATTERN = re.compile(r"^/(?:solarCircuits|ventilation)/[^/]+$")
# O40: settled cloud values that the 60-second group read only because their
# names contain "status" or "temperature".
_STATIC_SETTLED_PATHS = frozenset(
    {
        "/system/iSRC/installationStatus",
        "/system/variableTariff/supportStatus",
        # The module versions change with a firmware update only (the HmIP
        # application version, read before, keeps its interval).
        "/gateway/wifi/versionFirmware",
        "/gateway/wifi/versionFirmwareBuild",
        "/gateway/hmip/versionOS",
    }
)
# P11.4: the variable tariff of an iCom gateway (on/off and the tariff
# number) is read every hour, so a change made in the app shows without a
# restart; before 0.9.3 it was read once.
_HOURLY_SETTLED_PATHS = frozenset(
    {
        "/application/tbso/enable",
        "/application/tbso/electricity/tariffID",
        # P19-F4: the report of the system's last software update changes
        # only with an update.
        "/system/update/report",
    }
)
_SLOW_SETTLED_PATHS = frozenset(
    {
        "/system/sensors/temperatures/outdoorTemperatureSource",
        "/gateway/update/status",
        # P19-F4: the software update of the system, like the gateway's.
        "/system/update/status",
        # The automatic update changes rarely. The gateway clock stays in the
        # regular cycle: the hot water program level needs a fresh reading.
        "/gateway/update/enabled",
        "/gateway/update/lastCheck",
        "/gateway/update/lastUpdate",
        # GA96 (Q2): the installer access and the consent to the logging of
        # the gateway are shown only (never written), every
        # 15 minutes, also where the gateway reports them writable.
        "/gateway/instAccess",
        "/gateway/instWriteAccess",
        "/gateway/logging/userAcceptance",
        # L-46: the completed setup steps change with a setup in the app.
        WIZARD_STEPS_PATH,
    }
)
# X79: a circuit name the gateway reports writable is read again like the
# program names, so a name changed in the app shows and a change made here
# compares with the current one.
_WRITABLE_CIRCUIT_NAME = re.compile(r"/(?:heatingCircuits|dhwCircuits)/[^/]+/name")
# G1 (GA095): settings that change rarely: the day and start time of the
# thermal disinfection, the switch-off time of the gateway's LEDs and the
# air flow of each ventilation level (not the list of the levels, which the
# editor of the ventilation program reads). An hourly read is enough, also
# where the gateway reports them writable: a change made here is read back
# (R-28: a writable level air flow is a number; R-35: so is the LED
# switch-off time).
_HOURLY_SETTING_PATTERN = re.compile(
    r"/dhwCircuits/[^/]+/(?:tddayTime|tdweekDay)"
    r"|/gateway/leds/inactivityTimeout"
    r"|/ventilation/[^/]+/ventilationLevels/[^/]+"
)
# P89: the condenser outlet TC3 is the supply of the primary circuit spread
# and is read with its return and TC1, every minute.
_FAST_HEAT_SOURCE_PATTERN = re.compile(
    r"/heatSources/(?:passiveCooling/inflowTemp|hs[^/]+/(?:actualPower|defrostActive|powerPercentage|supplyFlowCondenserTemp|brineCircuit/(?:collectorInflowTemp|collectorOutflowTemp)))"
)
# P03.5 (F-06): live values read every minute, also when reported writable:
# the active heat source of a hybrid system, the fan level, air quality and
# humidity of a ventilation zone, and an active power limitation.
_FAST_LIVE_PATTERN = re.compile(
    r"/heatSources/hybrid/activeHeatSource"
    r"|/ventilation/[^/]+/(?:exhaustFanLevel|maxIndoorAirQuality|maxRelativeHumidity)"
    r"|/system/powerLimitation/active"
)
# X91: live measurements whose names carry none of the tokens of the minute
# group: the outlet temperature, flow and showers of a fresh water station,
# the water and gas flow and fan speed of a hot water appliance, the supply,
# return and flue gas temperatures of an iCom system, the flow temperature
# of the auxiliary heater and the air temperatures of a ventilation unit.
# P98 (#166): the second hot water temperature of an iCom system is read like
# the hot water temperature.
# X123 (P47B): the supply target of a heating circuit follows the heating
# curve like its heating supply setpoint and is read with it; reported
# writable, both are read with the controls.
_FAST_MEASURED_PATTERN = re.compile(
    r"/dhwCircuits/[^/]+/(?:outTemp|volumeFlow|numberOfShowersAvailable"
    r"|sensor/(?:waterFlow|gasFlow|fanSpeed))"
    r"|/system/sensors/temperatures/(?:supply_t1|return|chimney|hotWater_t2)"
    r"|/heatSources/additionalHeater/flowTemp"
    r"|/heatingCircuits/[^/]+/targetSupplyTemp"
    r"|/ventilation/[^/]+/sensors/(?:supplyTemp|exhaustTemp|extractTemp|outdoorTemp)"
)


def with_icom_unit(resource: Resource) -> Resource:
    """The resource with the unit an iCom gateway implies (``implied_unit``):
    a temperature it reports without a unit is in °C."""
    unit = implied_unit(resource.path, resource.metadata.unit, icom=True)
    if unit == resource.metadata.unit:
        return resource
    return replace(resource, metadata=replace(resource.metadata, unit=unit))


def poll_group(
    resource: Resource, *, rrc_plant: bool = False, icom: bool = False
) -> PollGroup:
    """Classify a discovered resource into a cloud-friendly cadence.

    On an RRC controller (``rrc_plant``) its contracts' groups come first.
    On an iCom gateway (``icom``) a temperature reported without a unit
    is classified like the same reading in °C, as its sensor shows it.
    """
    if icom:
        resource = with_icom_unit(resource)
    group = _poll_group(resource, rrc_plant)
    if (
        group in (PollGroup.FAST, PollGroup.CONTROL, PollGroup.SLOW)
        and (
            resource.path in _HOURLY_CONTAINER_PATHS
            or _HOURLY_CONTAINER_PATTERN.fullmatch(resource.path) is not None
        )
        and not supports_entity(resource, **rrc_kwargs(rrc_plant))
        # An RRC contract that reads a list for its entities (the zone list
        # for an open window and the standby, W1) keeps its own group.
        and not (rrc_plant and rrc_contracts.poll_group(resource.path) is not None)
    ):
        return PollGroup.HOURLY
    return group


# O51: control paths the climate entity of a heating circuit reads besides
# its own entities; with the hot water, holiday and calendar paths they keep
# the control pace while their own entities are disabled.
_CLIMATE_CONTROL_PATTERN = re.compile(
    r"/heatingCircuits/[^/]+/(?:operationMode|heatCoolMode|currentSuWiMode"
    r"|roomtemperature|manualRoomSetpoint|currentRoomSetpoint|temporaryRoomSetpoint)"
)
_CLIMATE_CONTROL_PATHS = frozenset(
    {"/system/seasonOptimizer/mode", "/system/globalSeasonOptimizer/currentMode"}
)


@lru_cache(maxsize=4096)
def slows_when_unused(path: str) -> bool:
    """O51: a control path whose entities are all disabled may use the slow
    group (15 minutes), except the holiday, calendar, climate and hot water
    paths (also those the entities of their own read)."""
    return not (
        path.startswith(("/holidayMode", "/dhwCircuits/"))
        or is_legacy_holiday_path(path)
        or path in _CLIMATE_CONTROL_PATHS
        or _CLIMATE_CONTROL_PATTERN.fullmatch(path) is not None
    )


def _poll_group(resource: Resource, rrc_plant: bool = False) -> PollGroup:
    if rrc_plant and (group := rrc_contracts.poll_group(resource.path)) is not None:
        return group
    if resource.path in FIRMWARE_PATHS:
        return PollGroup.SLOW
    if resource.path in GATEWAY_CHANGING_PATHS:
        # R-39: the Wi-Fi signal and the system time change all the time; the
        # gateway's addresses stay read once at the start.
        return PollGroup.SLOW
    if resource.path in CIRCUIT_LIST_PATHS and resource.references:
        # L-26: a circuit fitted later shows in its list; read once an hour.
        return PollGroup.HOURLY
    if rrc.scalar_field(resource.path):
        return PollGroup.CONTROL if resource.metadata.writable else PollGroup.FAST
    if rrc.PROGRAM.match(resource.path) or resource.path == rrc.PROGRAM_LIST:
        return (
            PollGroup.CONTROL
            if resource.path.endswith("/week") or resource.path == rrc.PROGRAM_LIST
            else PollGroup.STATIC
        )
    if is_runtime_path(resource.path):
        return PollGroup.SLOW
    if is_monitor_collection(resource.path):
        return PollGroup.STATIC
    if is_dhw_safety_path(resource.path):
        # Invalid samples must not stop an already discovered state recovering.
        return PollGroup.CONTROL if resource.metadata.writable else PollGroup.FAST
    if is_additional_app_scalar(resource.path):
        if resource.path.endswith("/dhwType"):
            return PollGroup.STATIC
        # Keep discovered live zone paths recoverable after a malformed sample,
        # including when a startup read rebuilds the coordinator's polling plan.
        return PollGroup.CONTROL if resource.metadata.writable else PollGroup.FAST
    if (softener := softener_capability(resource.path)) is not None:
        return PollGroup(softener.poll)
    if is_softener_log_path(resource.path):
        # P17.4: the regeneration log of a softener, with the slow readings.
        return PollGroup.SLOW
    if resource.path == "/swCircuits" or resource.path.startswith("/swCircuits/"):
        return PollGroup.STATIC
    if is_start_counter_path(resource.path):
        # An empty or malformed sample must not permanently stop recovery.
        return PollGroup.SLOW
    if is_switch_program_path(resource.path):
        return PollGroup.SLOW
    if is_static_startup_resource(resource):
        return PollGroup.STATIC
    # Historical failure lists are probed during discovery, but are not polled
    # repeatedly until the integration exposes a history feature that uses them.
    if resource.path.endswith("/failurelist"):
        return PollGroup.STATIC
    if resource.path.startswith("/holidayMode/") or is_legacy_holiday_path(
        resource.path
    ):
        return PollGroup.CONTROL
    if not _matches_optional_app_schema(resource):
        # The unexpected schema stays in redacted diagnostics. The path is
        # read once an hour, so a corrected answer of a later firmware is
        # seen without a new discovery.
        return PollGroup.HOURLY
    if resource.path in {
        "/heatSources/additionalHeater/operationMode",
        "/heatSources/smartFunction/enabled",
    }:
        return PollGroup.CONTROL
    if resource.path in ("/notifications", SUMMARY_ALARM_PATH) or (
        resource.path.endswith(("/activefailure", "/errors"))
    ):
        return PollGroup.NOTIFICATIONS
    if resource.references or is_private_resource(resource.path):
        return PollGroup.STATIC
    if resource.path == "/heatSources/systemPressureRange":
        return PollGroup.STATIC
    if resource.path in {
        "/gateway/dataProcessing/status",
        "/heatSources/additionalHeater/primary/type",
        "/system/appliance/model",
        "/system/appliance/versionFirmware",
        "/system/iSRC/supportStatus",
        rrc.PRODUCT_TYPE_PATH,
    }:
        return PollGroup.STATIC
    if resource.path in _STATIC_SETTLED_PATHS:
        return PollGroup.STATIC
    if resource.path in _HOURLY_SETTLED_PATHS:
        return PollGroup.HOURLY
    if resource.path in _SLOW_SETTLED_PATHS:
        return PollGroup.SLOW
    if _HOURLY_SETTING_PATTERN.fullmatch(resource.path):
        return PollGroup.HOURLY
    if "/emon/" in resource.path or resource.path.endswith(
        ("TotalConsumption", "/solarYield")
    ):
        return PollGroup.ENERGY
    if resource.path.endswith(
        ("/workingTime", "/numberOfStarts", "/operationHours", "/totalSystem")
    ):
        return PollGroup.SLOW
    if resource.path in {
        "/heatSources/pvContactState",
        "/heatSources/smartFunction/active",
    }:
        return PollGroup.FAST
    if _FAST_HEAT_SOURCE_PATTERN.fullmatch(resource.path):
        return PollGroup.FAST
    if _FAST_LIVE_PATTERN.fullmatch(resource.path):
        return PollGroup.FAST
    if not resource.metadata.writable and _FAST_MEASURED_PATTERN.fullmatch(
        resource.path
    ):
        return PollGroup.FAST
    if resource.metadata.writable and _WRITABLE_CIRCUIT_NAME.fullmatch(resource.path):
        return PollGroup.CONTROL
    tail = resource.path.rsplit("/", 1)[-1].lower()
    if tail in _STATIC_TOKENS:
        return PollGroup.STATIC
    if resource.metadata.writable:
        return PollGroup.CONTROL
    if any(token in tail for token in _FAST_TOKENS):
        return PollGroup.FAST
    return PollGroup.SLOW


_FUNCTION_GROUP_PATTERNS = (
    *(
        (re.compile(rf"^/{root}/({prefix}\d+)(?:/|$)", re.IGNORECASE), kind, label)
        for root, prefix, kind, label in (
            ("heatingCircuits", "hc", "heating_circuit", "Heizkreis"),
            ("dhwCircuits", "dhw", "hot_water_circuit", "Warmwasser"),
            ("heatSources", "hs", "heat_source", "Wärmeerzeuger"),
        )
    ),
    *(
        (re.compile(pattern, re.IGNORECASE), kind, label)
        for pattern, kind, label in (
            (rf"^/zones/(zn{rrc.RRC_ID})(?:/|$)", "rrc_zone", "RRC zone"),
            (r"^/swCircuits/([^/]+)(?:/|$)", "water_softener", "Water softener"),
            (r"^/solarCircuits/(sc[^/]+)(?:/|$)", "solar_circuit", "Solar circuit"),
            (
                r"^/ventilation/(zone[^/]+)(?:/|$)",
                "ventilation_zone",
                "Ventilation zone",
            ),
            (r"^/zones/(zone[^/]+)(?:/|$)", "room_zone", "Zone"),
            (r"^/devices/((?!list$)[^/]+)(?:/|$)", "room_device", "Room device"),
        )
    ),
)
_TRAILING_NUMBER = re.compile(r"(\d+)$")


@lru_cache(maxsize=4096)
def function_group_for_path(path: str) -> FunctionGroup | None:
    """Classify a PointT path without creating devices or proving presence."""
    for pattern, kind, label in _FUNCTION_GROUP_PATTERNS:
        match = pattern.match(path)
        if match:
            logical_id = match.group(1)
            number = _TRAILING_NUMBER.search(logical_id)
            suffix = number.group(1) if number else logical_id
            return FunctionGroup(kind, logical_id, f"{label} {suffix}")
    return None


# Preserve existing imports while distinguishing groups from real devices.
LogicalDevice = FunctionGroup
logical_device_for_path = function_group_for_path


_APP_PATH_ROOT = re.compile(
    r"^/(heatingCircuits|dhwCircuits|solarCircuits|ventilation)/[^/]+/"
)
_PROGRAM_NAME = re.compile(r"name[A-Z0-9]+")
_HEAT_SOURCE_TYPE = re.compile(r"/heatSources(?:/hs\d+)?/type")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@lru_cache(maxsize=4096)
def resource_name(
    path: str,
    subkey: str | None = None,
    *,
    language: str = "de",
    rrc_plant: bool = False,
    heat_pump: bool = False,
) -> str:
    """Return a localized user-facing name without exposing technical IDs.

    On an RRC controller (``rrc_plant``) its contracts' names come first. In a
    plant with a heat pump (``heat_pump``) a few names carry the sensor code
    of the heat pump's controller.
    """
    if (
        heat_pump
        and subkey is None
        and (names := _HEAT_PUMP_PATH_NAMES.get(path)) is not None
    ):
        return localize(language, *names)
    if (
        rrc_plant
        and subkey is None
        and (label := rrc_contracts.name(path, language)) is not None
    ):
        return label
    if (label := rrc.name(path, language)) is not None:
        return label
    if subkey is None and (local := local_state_definition(path)) is not None:
        return localize(language, *local.names)  # P19-F1: as the local reading
    if (softener := softener_capability(path)) is not None:
        if subkey == "low_salt":
            return name_part(language, "name_part_low_salt")
        return localize(language, softener.name_de, softener.name_en)
    if is_additional_app_scalar(path):
        if path.endswith("/dhwType"):
            return name_part(language, "name_part_hot_water_device_type")
        mode = (
            name_part(language, "name_part_mode_heating")
            if "/heating/" in path
            else name_part(language, "name_part_mode_cooling")
        )
        key = path.rsplit("/", 1)[-1]
        label = (
            name_part(language, "name_part_temporary_setpoint")
            if key == "temporaryRoomSetpoint"
            else _name(language, _GERMAN_NAMES, _ENGLISH_NAMES, key)
        )
        return f"{mode}: {label}"
    if subkey is None and (field := icom_slot_field(path)) is not None:
        # One name per holiday slot, with its number: every slot's reading
        # gets an entity ID of its own (before, each field had one name for
        # all slots, such as "Delete" or "Hc Mode").
        slot, leaf = field
        return name_part(language, _HOLIDAY_SLOT_NAMES[leaf], number=slot)
    tail = path.rsplit("/", 1)[-1]
    app_path = _APP_PATH_ROOT.sub(r"/\1/*/", path)
    if (local_reading := icom_local_reading(path)) is not None:
        base = localize(language, *local_reading.names)  # P69
    elif (cloud_reading := cloud_named_reading(path)) is not None:
        base = localize(language, *cloud_reading.names)  # G1
    elif (app_names := _APP_PATH_NAMES.get(app_path)) is not None:
        base = localize(language, *app_names)
    elif (
        program := _FURTHER_PROGRAM_NAMES.get(_PROGRAM_ROOT.sub(r"/\1/*/", path))
    ) is not None:
        base = name_part(language, program)
    elif (can_program := can_dhw_program_name(path)) is not None:
        # Each hot water program of a CAN system carries its own name.
        base = name_part(
            language, "name_part_program_can_hot_water", program=can_program
        )
    elif "/heatingCircuits/" in path and "/temperatureLevels/" in path:
        temperature_names = {
            "comfort2": name_part(language, "name_part_heating_temperature"),
            "eco": name_part(language, "name_part_setback_temperature"),
            # I194: the levels of an EMS1 or CAN bus ("High", "Frost" ...
            # before), named like their number controls.
            **{
                level: name_part(language, f"name_part_level_{level}")
                for level in HC_LEVEL_NAMES
            },
        }
        base = temperature_names.get(tail, _humanize(tail))
    elif "/dhwCircuits/" in path and "/temperatureLevels/" in path:
        temperature_names = {
            "eco": name_part(language, "name_part_start_threshold_eco_plus"),
            "high": name_part(language, "name_part_start_threshold_comfort"),
            "low": name_part(language, "name_part_start_threshold_eco"),
            "off": name_part(language, "name_part_setpoint_level_off"),
        }
        base = temperature_names.get(tail, _humanize(tail))
    elif _PROGRAM_NAME.fullmatch(tail):
        suffix = tail.removeprefix("name")
        base = name_part(language, "name_part_schedule_name", suffix=suffix)
    elif path in ("/gateway/update/status", "/system/update/status"):
        base = name_part(language, "name_part_software_update")
    elif path == "/system/update/report":
        base = name_part(language, "name_part_software_update_report")
    elif path in _ENGLISH_PATH_NAMES:
        base = _name(language, _GERMAN_PATH_NAMES, _ENGLISH_PATH_NAMES, path)
    elif (spec := _named_spec(path)) is not None:
        # The documented readings the local access names (G2): the same name
        # from the cloud ("Mixer Position", "Rf Error Cause" before).
        base = localize(language, *spec.names)
    elif _HEAT_SOURCE_TYPE.fullmatch(path) or path == APPLIANCE_TYPE_PATH:
        # The kind of heat source, told apart from the system type (P17b:
        # a CAN system reports it as its appliance type).
        base = name_part(language, "name_part_heat_source_type")
    elif tail in _ENGLISH_NAMES:
        base = _name(language, _GERMAN_NAMES, _ENGLISH_NAMES, tail)
    else:
        base = _humanize(tail)
    if "/emon/" in path:
        energy_domains = {
            "totalConsumption": name_part(language, "name_part_consumption_total"),
            "chConsumption": name_part(language, "name_part_consumption_heating"),
            "dhwConsumption": name_part(language, "name_part_consumption_hot_water"),
            "coolingConsumption": name_part(language, "name_part_consumption_cooling"),
        }
        domain = energy_domains.get(tail, base)
        if subkey is None:
            return domain
        subname = _subkey_name(language, subkey)
        if subkey == "outputProduced" and tail == "coolingConsumption":
            subname = name_part(language, "name_part_cooling_energy_produced")
        return f"{domain} \N{EN DASH} {subname}"
    if subkey is None:
        return base
    return f"{base} {_subkey_name(language, subkey)}"


# Readings that say heating or hot water since 0.9.3-beta.7 (both report
# them). A hot water reading had the same name as its heating reading, so
# Home Assistant gave it that entity ID with "_2": it gets the entity ID of
# its own name (hot water reading -> its heating reading). Since
# 0.9.3-beta.8 the heating reading gets the entity ID of its own name too
# (X114, ``entity_id_names``).
HOT_WATER_TARIFF_READINGS: Mapping[str, str] = MappingProxyType(
    {
        "/system/variableTariff/dhw/optimization": (
            "/system/variableTariff/ch/optimization"
        ),
        "/system/variableTariff/dhw/status": "/system/variableTariff/ch/status",
    }
)
_RENAMED_TARIFF_READINGS = frozenset(
    {*HOT_WATER_TARIFF_READINGS, *HOT_WATER_TARIFF_READINGS.values()}
)

# The readings of a holiday slot of the older format, named with the number
# of the slot (the name part of each field).
_HOLIDAY_SLOT_NAMES: Mapping[str, str] = MappingProxyType(
    {
        "delete": "name_part_holiday_delete",
        "hcMode": "name_part_holiday_heating",
        "dhwMode": "name_part_holiday_hot_water",
        "fixTemperature": "name_part_holiday_constant_temperature",
    }
)

# Which heat source of a hybrid system is active ("Active heat source").
# Some languages named it like "Heat source active" (/heatSources/flameStatus)
# next to it up to 0.9.3-beta.6; its name of then is a name part.
ACTIVE_HEAT_SOURCE_PATH = "/heatSources/hybrid/activeHeatSource"


def earlier_resource_name(path: str, language: str) -> str | None:
    """The name a renamed tariff reading had before, else None."""
    if path not in _RENAMED_TARIFF_READINGS:
        return None
    tail = path.rsplit("/", 1)[-1]
    if tail in _ENGLISH_NAMES:
        return _name(language, _GERMAN_NAMES, _ENGLISH_NAMES, tail)
    return _humanize(tail)


@dataclass(frozen=True, slots=True)
class EarlierName:
    """The name a reading had up to 0.9.3-beta.6, where another reading had
    the same name. ``numbered_only``: only the reading Home Assistant gave
    the entity ID with its number ("_2" ...) takes the one of its new name;
    one without the number keeps it."""

    name: str
    numbered_only: bool


def earlier_reading_name(
    path: str, language: str, *, rrc_plant: bool = False
) -> EarlierName | None:
    """The name of before of a reading that had the name of another reading
    up to 0.9.3-beta.6 and has one of its own now, else None.

    The hot water readings of the variable tariff had the names of their
    heating readings; the readings of the holiday slots of the older format
    had one name for all slots ("Delete", "Hc Mode" ...); the hot water
    setpoint of a room controller had the name of the measured hot water
    temperature; the active heat source of a hybrid system had, in a few
    languages, the name of "Heat source active"."""
    if path in HOT_WATER_TARIFF_READINGS:
        earlier = earlier_resource_name(path, language)
        return None if earlier is None else EarlierName(earlier, numbered_only=True)
    if (field := icom_slot_field(path)) is not None:
        return EarlierName(_humanize(field[1]), numbered_only=False)
    if path == ACTIVE_HEAT_SOURCE_PATH:
        earlier = name_part(language, "name_part_active_heat_source_until_beta6")
        return EarlierName(earlier, numbered_only=True)
    if rrc_plant:
        for pattern, names in rrc_contract_dhw.EARLIER_NAMES.items():
            if re.fullmatch(pattern, path):
                return EarlierName(localize(language, *names), numbered_only=True)
    return None


def _name(
    language: str, german: Mapping[str, str], english: Mapping[str, str], key: str
) -> str:
    """One entry of a German/English name table in the given language."""
    return localize(language, german[key], english[key])


def _subkey_name(language: str, subkey: str) -> str:
    if subkey in _ENGLISH_SUBKEY_NAMES:
        return _name(language, _SUBKEY_NAMES, _ENGLISH_SUBKEY_NAMES, subkey)
    return _humanize(subkey)


def configured_device_name(value: str) -> str | None:
    """Decode an optional PointT circuit name and reject control characters."""
    candidate = value.strip()
    if not candidate:
        return None
    try:
        encoded = base64.b64decode(candidate, validate=True)
    except binascii.Error, ValueError:
        encoded = b""
    if encoded and len(encoded) % 2 == 0 and b"\x00" in encoded:
        for encoding in ("utf-16-be", "utf-16-le"):
            try:
                decoded = encoded.decode(encoding).strip()
            except UnicodeDecodeError:
                continue
            if _valid_device_name(decoded):
                return decoded
    return candidate if _valid_device_name(candidate) else None


# FX2 (m3): a logical group's instance in a path ("hc1", "dhw2", "device3").
_GROUP_INSTANCE: Final = re.compile(r"[A-Za-z]*[0-9]+")


def path_below_group(path: str) -> tuple[str, tuple[str, ...]]:
    """The group of a path (its root and an instance: "dhwCircuits/dhw1")
    and its parts below it."""
    segments = path.strip("/").split("/")
    start = 2 if len(segments) > 2 and _GROUP_INSTANCE.fullmatch(segments[1]) else 1
    return "/".join(segments[:start]), tuple(segments[start:])


def qualified_text_name(
    path: str, *, language: str = "de", rrc_plant: bool = False
) -> str:
    """FX2 (m3): the name of a free text with the parts of its path between
    its group and its last word ("Thermal disinfect - State" with an en
    dash), for a text
    whose own name another reading of its group has already."""
    name = resource_name(path, language=language, rrc_plant=rrc_plant)
    parents = path_below_group(path)[1][:-1]
    return " \N{EN DASH} ".join(
        [
            *(
                _name(language, _GERMAN_NAMES, _ENGLISH_NAMES, part)
                if part in _ENGLISH_NAMES and part in _GERMAN_NAMES
                else _humanize(part)
                for part in parents
            ),
            name,
        ]
    )


def _humanize(value: str) -> str:
    words = _CAMEL_BOUNDARY.sub(" ", value)
    words = words.replace("_", " ").replace(".", " ").strip()
    return words[:1].upper() + words[1:] if words else "Wert"


def _valid_device_name(value: str) -> bool:
    return 1 <= len(value) <= 64 and all(character.isprintable() for character in value)
