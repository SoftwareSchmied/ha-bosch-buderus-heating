"""Bounded discovery of the PointT resource reference tree."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from time import monotonic, time

from . import hybrid_low_noise, rrc_contracts
from .device_family import BUS_PATH, bus_of
from .discovery_containers import (
    MAX_SECTION_PROBES,
    REFUSED_STATUSES,
    ContainerProbe,
    ContainerProbes,
    DirectProbeDiagnostic,
    known_child_suffixes,
    section_children,
)
from .discovery_zones import (
    IDENTICAL_DEVICE_REFUSED,
    Admission,
    IdenticalDeviceRefusals,
    zone_side_paths,
)
from .holidays import HOLIDAY_RESOURCE_PATHS
from .icom_profile import is_icom_gateway
from .item_errors import ItemErrorLog
from .legacy_bus_controls import BUS_CAN, can_discovery_reads
from .legacy_holidays import (
    ICOM_FIELDS,
    ICOM_HOLIDAY_ROOT,
    WDDW2_HOLIDAY_PATH,
    is_icom_slot,
)
from .module_probes import (
    LIMIT_POLICY,
    MAX_MODULE_PROBES,
    SYSTEM_INFO_PATH,
    ModuleProbes,
    result_class,
)
from .pointt import (
    AuthenticationError,
    BatchItemResult,
    Gateway,
    PointTError,
    ProtocolError,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceError,
    ServiceUnavailable,
    SignInUnavailable,
    TransportError,
    UnexpectedHttpStatus,
)
from .pointt.const import MAX_BULK_PATHS
from .pointt.exceptions import RequestDeferred
from .pointt.redaction import diagnostic_resource_path, resource_path_template
from .resource_catalog import (
    MODULE_VERSION_PATHS,
    is_never_read,
    is_private_resource,
)
from .resource_client import ResourceClient
from .rrc import (
    DEVICE_LIST,
    PRODUCT_TYPE_PATH,
    PROGRAM_LIST,
    RRC_ID,
    ZONE,
    ZONE_LIST,
    catalog_paths,
    device_firmware_paths,
    device_setting_paths,
    in_device_scope,
    is_product_type,
    is_unread_event_entry,
    listed_ids,
    listed_paths,
    profile_evidence,
)
from .rrc_contract_absence import EVENT_LISTS
from .rrc_contract_energy import is_unread_energy_entry
from .rrc_contract_extras import next_away_status
from .rrc_service_values import hybrid_paths, modulation_fallback
from .softener_log import SOFTENER_LOG_SUFFIX
from .startup_data import LICENSE_PATH, StartupGatewayData, is_startup_path
from .system_components import load_table
from .variable_tariff import ICOM_TARIFF_PATHS
from .water_softener import (
    SOFTENER_CAPABILITIES,
    SOFTENER_CIRCUIT,
    SOFTENER_ROOT,
    is_water_softener,
)

_LOGGER = logging.getLogger(__name__)

ROOT_RESOURCE_PATHS: tuple[str, ...] = (
    "/notifications",
    "/gateway",
    "/system",
    "/heatingCircuits",
    "/dhwCircuits",
    "/heatSources",
    "/devices",
    "/solarCircuits",
    "/pool",
    "/ventilation",
    "/zones",
    "/pv",
    *HOLIDAY_RESOURCE_PATHS,
)

MAX_DISCOVERY_DEPTH = 8
MAX_DISCOVERY_RESOURCES = 512
# An HTTP 5xx answer to one individual fallback read concerns that path only.
# This many in a row, without any working answer in between, are treated as an
# outage of the cloud itself and end the discovery like a request-wide error.
MAX_CONSECUTIVE_FALLBACK_5XX = 3
# The same for roots and optional paths of a gateway that answers 5xx for
# the ones it does not have, while the cloud demonstrably answers (a resource
# in the same bulk answer): that many in a row end the discovery.
MAX_CONSECUTIVE_MISSING_5XX = 10
# #113 (RRC-01): the RRC lists come first, before every other pending path.
# The zone list shows RRC zones early, and the program list is the only source
# of the program selection. On a large tree the budget would otherwise end
# before these catalog and optional paths. This changes only the order: both
# paths were requested before as well, within the same budget.
PRIORITY_PATHS = frozenset({ZONE_LIST, PROGRAM_LIST})
# C8 (CT-B02): on an RRC controller the device list joins them. It is the
# only source of the radio devices; nothing else below /devices is read
# except one firmware leaf per listed device, at most this many.
RRC_PRIORITY_PATHS = frozenset({*PRIORITY_PATHS, DEVICE_LIST})
MAX_RRC_DEVICE_PROBES = 64
# W6: the setting leaves the contracts declare per listed device type, at
# most this many, read after every other path.
MAX_RRC_DEVICE_SETTING_PROBES = 192
# #131: once the shared budget is used up, optional probes and the direct
# reads below refused containers may go on with an allowance of their own,
# at most this many per discovery. A discovery that stays within the
# shared budget never uses it. Only the start-up discovery passes it.
MAX_EXTRA_PROBES = 400
# P19: the read policy of a refused direct read of a section or an unlisted
# directory: answered, so it does not make the tree look incomplete.
SECTION_REFUSED_POLICY = "optional_refused"


class DiscoveryPathSource(StrEnum):
    """How a path entered the bounded discovery queue."""

    ROOT = "root"
    REFERENCE = "reference"
    CATALOG = "catalog"
    OPTIONAL = "optional"


@dataclass(slots=True)
class DiscoveryPathDiagnostic:
    """Privacy-safe result for one requested resource path."""

    source: DiscoveryPathSource
    bulk_result: str = "not_attempted"
    fallback_reason: str | None = None
    fallback_result: str | None = None
    discovered: bool = False
    read_policy: str = "normal"

    @property
    def failed(self) -> bool:
        """Whether a finished bulk read remains unrecovered."""
        return (
            self.bulk_result not in ("not_attempted", "pending") and not self.discovered
        )


@dataclass(slots=True)
class DiscoveryDiagnostics:
    """Collect bounded discovery decisions for Home Assistant diagnostics."""

    paths: dict[str, DiscoveryPathDiagnostic] = field(default_factory=dict)
    completed: bool = False
    stop_reason: str = "not_started"
    depth_limit_reached: bool = False
    bulk_calls: int = 0
    device_profile: str = "generic"
    # C8: what showed an RRC controller (device_type, product_type, zones).
    rrc_evidence: tuple[str, ...] = ()
    # Containers whose known children were requested directly, because their
    # directory was refused, empty, or shorter than a sibling's.
    direct_probes: dict[str, DirectProbeDiagnostic] = field(default_factory=dict)
    direct_probes_over_limit: int = 0
    # #131: the allowance outside the shared budget, its use, and which
    # limit ended a discovery at ``resource_limit``.
    extra_probe_limit: int = 0
    extra_probes_requested: int = 0
    resource_limit_scope: str | None = None
    # A first discovery that showed its partial result while it ran.
    partial_publications: int = 0
    # The failed bulk items; kept over a rediscovery (see reset), because a
    # gateway that refuses every discovery is seen only through repeats.
    item_errors: ItemErrorLog = field(default_factory=ItemErrorLog)
    # The targeted reads (``module_probes``): what the rules saw and read,
    # and the results kept for the diagnostics (None before they ran).
    module_probes: dict[str, object] | None = None
    module_probe_results: tuple[dict[str, object], ...] | None = None
    # Per container the circuits it lists or how its read failed.
    listing_refs: dict[str, object] = field(default_factory=dict)
    # Components at a place that stands for an area, and whether it was found.
    area_check: dict[str, object] = field(default_factory=dict)
    # The batch (1 = first) in which ``/system/info`` was requested.
    system_info_bulk: int | None = None
    duration_seconds: float | None = None
    # X128: the late reads a failed request left unread (the paths of that
    # request without data and those still queued); the coordinator searches
    # them again like a part that is missing.
    late_unread: tuple[str, ...] = ()

    def reset(self) -> None:
        """Clear a previous run before rediscovery."""
        self.paths.clear()
        self.late_unread = ()
        self.module_probes = None
        self.module_probe_results = None
        self.listing_refs = {}
        self.area_check = {}
        self.system_info_bulk = None
        self.duration_seconds = None
        self.direct_probes.clear()
        self.direct_probes_over_limit = 0
        self.extra_probe_limit = 0
        self.extra_probes_requested = 0
        self.resource_limit_scope = None
        self.partial_publications = 0
        self.completed = False
        self.stop_reason = "running"
        self.depth_limit_reached = False
        self.bulk_calls = 0
        self.device_profile = "generic"
        self.rrc_evidence = ()

    def scheduled(self, path: str, source: DiscoveryPathSource) -> None:
        """Record the highest-priority source assigned to one path."""
        current = self.paths.get(path)
        if current is None:
            self.paths[path] = DiscoveryPathDiagnostic(source=source)
        elif _source_priority(source) < _source_priority(current.source):
            current.source = source

    def bulk_started(self, paths: tuple[str, ...]) -> None:
        """Record one logical batch call, separately from HTTP retries."""
        self.bulk_calls += 1
        for path in paths:
            self.paths[path].bulk_result = "pending"
        if SYSTEM_INFO_PATH in paths and self.system_info_bulk is None:
            self.system_info_bulk = self.bulk_calls

    def bulk_failed(self, paths: tuple[str, ...], error: PointTError) -> None:
        """Record a request-wide error for exactly the submitted batch."""
        self.stop_reason = _error_category(error)
        for path in paths:
            self.paths[path].bulk_result = self.stop_reason

    def bulk_result(self, result: BatchItemResult) -> None:
        """Record one parsed bulk-item result."""
        item = self.paths[result.path]
        item.bulk_result = _result_category(result)
        item.discovered = result.resource is not None
        self.item_errors.record((result,))

    def access_refusal(self) -> int | None:
        """428 or 423 when the cloud refused the data itself (#146, P01.8).

        Like ``precondition_required``, for both refusals: no path was
        discovered and the refused items are more than the other failures
        that are no routine refusal (403, 404, 406).
        """
        from .access_precondition import REFUSAL_STATUSES, refusal_status

        if any(item.discovered for item in self.paths.values()):
            return None
        statuses: list[int | None] = []
        for item in self.paths.values():
            refused = next(
                (
                    code
                    for code in REFUSAL_STATUSES
                    if item.bulk_result == f"http_{code}"
                ),
                None,
            )
            if refused is not None:
                statuses.append(refused)
            elif item.failed:
                result = item.fallback_result or item.bulk_result
                statuses.append(
                    int(result[5:])
                    if result in ("http_403", "http_404", "http_406")
                    else None
                )
        return refusal_status(statuses)

    def precondition_required(self) -> bool:
        """Whether the cloud refused the data itself with 428 (#146).

        True when no path was discovered, at least one answered 428 and the
        other failures that are no routine refusal (403, 404, 406) are fewer
        than the 428 ones: then a missing precondition explains the outcome,
        not an outage.
        """
        if any(item.discovered for item in self.paths.values()):
            return False
        refused = other = 0
        for item in self.paths.values():
            if item.bulk_result == "http_428":
                refused += 1
            elif item.failed and (item.fallback_result or item.bulk_result) not in (
                "http_403",
                "http_404",
                "http_406",
            ):
                other += 1
        return refused > other

    def fallback_started(self, path: str, reason: str) -> None:
        """Record one logical individual read, excluding transport retries."""
        self.paths[path].fallback_reason = reason

    def fallback_finished(self, path: str, result: str, *, discovered: bool) -> None:
        """Record the outcome of one individual fallback attempt."""
        item = self.paths[path]
        item.fallback_result = result
        item.discovered = discovered

    def snapshot(self) -> dict[str, object]:
        """Return aggregate counters; callers add selectively redacted paths."""
        items = tuple(self.paths.values())
        fallbacks = tuple(item for item in items if item.fallback_reason is not None)
        references = tuple(
            item for item in items if item.source is DiscoveryPathSource.REFERENCE
        )
        catalog = tuple(
            item for item in items if item.source is DiscoveryPathSource.CATALOG
        )
        optionals = tuple(
            item for item in items if item.source is DiscoveryPathSource.OPTIONAL
        )
        forbidden = sum(
            "http_403" in (item.bulk_result, item.fallback_result)
            and item.read_policy != SECTION_REFUSED_POLICY
            for item in items
        )
        return {
            "device_profile": self.device_profile,
            "rrc_evidence": list(self.rrc_evidence),
            "completed": self.completed,
            "stop_reason": self.stop_reason,
            "depth_limit_reached": self.depth_limit_reached,
            "attempts_scope": "logical_resource_reads",
            "bulk_calls": self.bulk_calls,
            "partial_publications": self.partial_publications,
            "paths_scheduled": len(items),
            "paths_requested": sum(
                item.bulk_result != "not_attempted" for item in items
            ),
            "resources_discovered": sum(item.discovered for item in items),
            "paths_failed": sum(item.failed for item in items),
            "advertised_references": len(references),
            "advertised_references_discovered": sum(
                item.discovered for item in references
            ),
            "catalog_paths": len(catalog),
            "catalog_paths_discovered": sum(item.discovered for item in catalog),
            "optional_paths": len(optionals),
            "optional_paths_discovered": sum(item.discovered for item in optionals),
            "extra_probe_limit": self.extra_probe_limit,
            "extra_probes_requested": self.extra_probes_requested,
            "resource_limit_scope": self.resource_limit_scope,
            "fallback_attempts": len(fallbacks),
            "fallback_successes": sum(
                item.fallback_result == "success" for item in fallbacks
            ),
            "fallback_failures": sum(
                item.fallback_result not in (None, "success") for item in fallbacks
            ),
            # CT-A02 (E03): answers that refuse access, apart from errors.
            "forbidden_paths": forbidden,
            "access_reason": self._access_reason(forbidden),
            "paths_not_read": dict(
                sorted(
                    Counter(
                        item.read_policy
                        for item in items
                        if item.read_policy in _NOT_READ_POLICIES
                    ).items()
                )
            ),
            **self._direct_probe_snapshot(),
            "duration_seconds": self.duration_seconds,
            "system_info_bulk": self.system_info_bulk,
            "listing_refs": dict(self.listing_refs),
            "area_check": dict(self.area_check),
            "module_probes": self.module_probes,
        }

    def _direct_probe_snapshot(self) -> dict[str, object]:
        """Which containers had their children requested directly, and why."""
        entries: list[dict[str, object]] = []
        scheduled = discovered = 0
        for container, record in sorted(
            self.direct_probes.items(),
            key=lambda entry: diagnostic_resource_path(entry[0]),
        ):
            probes = tuple(
                item
                for path in record.paths
                if (item := self.paths.get(path)) is not None
            )
            found = sum(item.discovered for item in probes)
            scheduled += len(probes)
            discovered += found
            entries.append(
                {
                    "container": diagnostic_resource_path(container),
                    "reason": record.reason,
                    "reference_containers": sorted(
                        diagnostic_resource_path(path) for path in record.references
                    ),
                    "paths_scheduled": len(probes),
                    "paths_requested": sum(
                        item.bulk_result != "not_attempted" for item in probes
                    ),
                    "resources_discovered": found,
                }
            )
        return {
            "direct_probe_containers": len(entries),
            "direct_probe_paths": scheduled,
            "direct_probe_paths_discovered": discovered,
            "direct_probe_paths_over_limit": self.direct_probes_over_limit,
            "direct_probes": entries,
        }

    def _access_reason(self, forbidden: int) -> str | None:
        """CT-A02 (E03): whether refused reads point to the sign-in's rights.

        A controller refuses some advertised paths as a matter of course
        (a TC100.2 about 35). Only a refused request, a discovery that found
        nothing but refusals, or refused zones point to the scope or the
        rights of the account.
        """
        if self.precondition_required():
            return "precondition_required"
        if self.stop_reason == "http_403" or (
            forbidden
            and (
                not any(item.discovered for item in self.paths.values())
                or any(
                    "http_403" in (item.bulk_result, item.fallback_result)
                    for path, item in self.paths.items()
                    if path in ("/zones", ZONE_LIST)
                )
            )
        ):
            return "scope_or_permission_denied"
        return "some_paths_forbidden" if forbidden else None


# C8: read policies of paths that were scheduled but deliberately not read.
_NOT_READ_POLICIES = frozenset(
    {
        IDENTICAL_DEVICE_REFUSED,
        "never_read_private",
        "outside_rrc_device_scope",
        "rrc_5xx_assumed_missing",
        "rrc_device_setting_limit",
        "rrc_event_entry",
        "optional_5xx_assumed_missing",
        LIMIT_POLICY,
    }
)


# Some gateways omit stable public resources from their reference trees or
# advertise an unreadable container around them. Keep these fallbacks narrow:
# every listed path is a known public resource and remains optional when a
# particular installation does not provide it.
OPAQUE_CONTAINER_CHILDREN: dict[str, tuple[str, ...]] = {
    # The LED switch-off time: a reading, and a number where the gateway
    # reports it writable (R-35).
    "/gateway": ("/gateway/dataProcessing/status", "/gateway/leds/inactivityTimeout"),
    "/system": (
        "/system/appliance/enabled",
        "/system/appliance/model",
        "/system/appliance/versionFirmware",
        "/system/awayMode/temperature",
        "/system/energyTariff/electricity",
        "/system/energyTariff/gas",
        "/system/energyTariff/oil",
        "/system/energyTariff/pv",
        "/system/globalSeasonOptimizer/currentMode",
        "/system/healthStatus",
        "/system/iSRC/installationStatus",
        "/system/iSRC/supportStatus",
        "/system/lowNoise/duration",
        "/system/lowNoise/mode",
        "/system/powerGuard/active",
        "/system/powerLimitation/active",
        "/system/seasonOptimizer/coolingThreshold",
        "/system/seasonOptimizer/heatingThreshold",
        "/system/seasonOptimizer/mode",
        "/system/sensors/temperatures/chimney",
        "/system/sensors/temperatures/return",
        "/system/sensors/temperatures/supply_t1",
        "/system/sensors/temperatures/supply_t1_setpoint",
        "/system/silentMode/enabled",
        "/system/silentMode/powerReduction",
        "/system/silentMode/startTime",
        "/system/silentMode/stopTime",
        "/system/systemOfUnits",
    ),
    "/system/variableTariff": (
        "/system/variableTariff/ch/currentSetpoint",
        "/system/variableTariff/ch/highPriceDelta",
        "/system/variableTariff/ch/lowPriceDelta",
        "/system/variableTariff/ch/midPriceSetpoint",
        "/system/variableTariff/ch/optimization",
        "/system/variableTariff/ch/status",
        "/system/variableTariff/currentPriceCatagorization",
        "/system/variableTariff/dhw/currentOpmode",
        "/system/variableTariff/dhw/highPriceEnable",
        "/system/variableTariff/dhw/lowPriceEnable",
        "/system/variableTariff/dhw/optimization",
        "/system/variableTariff/dhw/status",
        "/system/variableTariff/priceInfo",
        "/system/variableTariff/supportStatus",
        "/system/variableTariff/tariffId",
    ),
    "/heatSources": (
        "/heatSources/additionalHeater/operationMode",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/additionalHeater/primary/type",
        "/heatSources/chStatus",
        "/heatSources/compressor/status",
        "/heatSources/currentEmergencyMode",
        "/heatSources/electricityTotalConsumption",
        "/heatSources/gasTotalConsumption",
        "/heatSources/hybrid/activeHeatSource",
        "/heatSources/hybrid/bivalentSetpoint",
        "/heatSources/hybrid/controlStrategy",
        "/heatSources/hybrid/outdoorStatus",
        "/heatSources/hybrid/outdoorVariant",
        "/heatSources/hybrid/reminderDate",
        "/heatSources/hybrid/reminderEnable",
        "/heatSources/hybrid/reminderLapsed",
        "/heatSources/numberOfRefrigerantCircuitsInstalled",
        "/heatSources/Source/eHeater/status",
        "/heatSources/passiveCooling/inflowTemp",
        "/heatSources/poolSetpointTemperature",
        "/heatSources/poolStatus",
        "/heatSources/poolTemperature",
        "/heatSources/pvContactState",
        "/heatSources/smartFunction/active",
        "/heatSources/smartFunction/enabled",
        "/heatSources/standbyMode",
        "/heatSources/type",
        "/heatSources/workingTime/totalSystem",
    ),
    "/heatSources/emon": (
        "/heatSources/emon/totalConsumption",
        "/heatSources/emon/chConsumption",
        "/heatSources/emon/dhwConsumption",
        "/heatSources/emon/coolingConsumption",
        "/heatSources/emon/poolConsumption",
    ),
    "/dhwCircuits": ("/dhwCircuits/waterTotalConsumption",),
    "/solarCircuits": ("/solarCircuits/sc1",),
    "/pool": (
        "/pool/additionalHeater/poolMode",
        "/pool/currentTemp",
        "/pool/enabled",
        "/pool/setpointTemp",
    ),
    "/ventilation": (
        "/ventilation/operationModes/manual/fanSetpoint",
        "/ventilation/zone1",
    ),
    "/zones": (
        "/zones/configuration",
        "/zones/list",
    ),
    "/pv": (
        "/pv/enable",
        "/pv/list",
        "/pv/surplusAvailable",
    ),
}

# P19: readings whose directory the cloud often does not list: the electric
# power of the auxiliary heater and the fallback operation of a hybrid system.
# They are read once every other path of the discovery is read, so they never
# take the place of another read, by the rules of the sections' direct reads
# (``section_children``); a 403 or 404 answer leaves nothing.
LATE_CONTAINER_CHILDREN: dict[str, tuple[str, ...]] = {
    "/heatSources": (
        "/heatSources/eHeater/powerElecActual",
        "/heatSources/fallbackOperation/status",
    ),
}

_LATE_PATHS = frozenset(
    path for children in LATE_CONTAINER_CHILDREN.values() for path in children
)

_HEATING_CIRCUIT_PATH = re.compile(r"^/heatingCircuits/hc[^/]+$", re.IGNORECASE)
_DHW_CIRCUIT_PATH = re.compile(r"^/dhwCircuits/dhw[^/]+$", re.IGNORECASE)
_HEAT_SOURCE_PATH = re.compile(r"^/heatSources/hs[^/]+$", re.IGNORECASE)
_SOLAR_CIRCUIT_PATH = re.compile(r"^/solarCircuits/[^/]+$", re.IGNORECASE)
_VENTILATION_ZONE_PATH = re.compile(r"^/ventilation/zone[^/]+$", re.IGNORECASE)
_ZONE_PATH = re.compile(r"^/zones/zone[^/]+$", re.IGNORECASE)
_DEVICE_PATH = re.compile(r"^/devices/(?!list$)[^/]+$", re.IGNORECASE)

# Request these known resources for each advertised circuit independently of
# whether the circuit directory itself can be read.
_HEATING_CIRCUIT_CATALOG_SUFFIXES = (
    "/operationMode",
    "/manualRoomSetpoint",
    "/controlType",
    "/temperatureLevels",
    "/temperatureLevels/comfort2",
    "/temperatureLevels/eco",
)

_HEATING_CIRCUIT_OPTIONAL_SUFFIXES = (
    "/actualHumidity",
    "/actualSupplyTemperature",
    "/awayTemperature",
    "/boostDuration",
    "/boostMode",
    "/boostRemainingTime",
    "/boostTemperature",
    "/cooling/controlType",
    "/cooling/manualRoomSetpoint",
    "/cooling/operationMode",
    "/cooling/outdoorThreshold",
    "/cooling/roomTempSetpoint",
    "/cooling/temperatureLevels/on",
    "/cooling/temporaryRoomSetpoint",
    "/openWindowDetection/enabled",
    "/openWindowDetection/status",
    "/operationSetpoints",
    "/pumpModulation",
    "/roomtemperature",
    "/setpointOptimization",
    "/suWiCoolingThreshold",
    "/suWiThreshold",
    "/temporaryRoomSetpoint",
)

_DHW_CIRCUIT_OPTIONAL_SUFFIXES = (
    "/dhwType",
    "/switchPrograms/A",
    "/currentFriwaSupplyTemperature",
    "/friwaPrimaryPumpModulation",
    "/inletTemperature",
    "/learningWeek",
    "/manualsetpoint",
    "/monitorValues",
    "/numberOfShowersAvailable",
    "/operationSetpoints",
    "/outletTemperature",
    "/outTemp",
    "/recirculation/enabled",
    "/safetyTemperature",
    "/sensor/airBoxTemperature",
    "/sensor/atmosphericPressure",
    "/sensor/exhaustFlueGasTemperature",
    "/sensor/externalTankTemperature",
    "/sensor/fanSpeed",
    "/sensor/gasFlow",
    "/sensor/heatExchangerFlueGasTemperature",
    "/sensor/heatExchangerTemperature",
    "/sensor/waterFlow",
    "/volumeFlow",
    "/waterTotalConsumption",
)

# P06.7: an iCom gateway's active hot water program, read once per hot
# water circuit also where the circuit does not list it (like the app); an
# answer without it (404) is noted and not asked again until the next search.
# Other gateways only read it where it is listed.
_ICOM_DHW_CIRCUIT_SUFFIXES = ("/activeSwitchProgram",)

_HEAT_SOURCE_OPTIONAL_SUFFIXES = (
    "/actualPower",
    "/brineCircuit/collectorInflowTemp",
    "/brineCircuit/collectorOutflowTemp",
    "/defrostActive",
    "/electricityTotalConsumption",
    "/emon/totalConsumption",
    "/operationHours",
    "/powerPercentage",
)

_SOLAR_CIRCUIT_OPTIONAL_SUFFIXES = (
    "/collectorTemperature",
    "/dhwTankBottomTemperature",
    "/maxCylinderTemperature",
    "/maxTemperatureReached",
    "/pumpModulation",
    "/solarYield",
    "/dhwTankTemperature",
    # S-45: the total solar gain, read directly also where the circuit does
    # not list it (a 404 changes nothing).
    "/totalSolarGain",
)

_VENTILATION_ZONE_OPTIONAL_SUFFIXES = (
    "/exhaustFanLevel",
    "/filter/maxRunTime",
    "/filter/remainingTime",
    "/maxIndoorAirQuality",
    "/maxRelativeHumidity",
    "/operationMode",
    "/sensors/supplyTemp",
    "/ventilationLevels",
)

_ZONE_OPTIONAL_SUFFIXES = (
    "/averageActualHumidity",
    "/averageCurrentTemperature",
    "/childLock",
    "/currentRoomSetpoint",
    "/cooling/manualRoomSetpoint",
    "/cooling/operationMode",
    "/cooling/temporaryRoomSetpoint",
    "/heating/manualRoomSetpoint",
    "/heating/operationMode",
    "/heating/temporaryRoomSetpoint",
    "/cool/manualRoomSetpoint",
    "/cool/operationMode",
    "/cool/temporaryRoomSetpoint",
    "/heat/manualRoomSetpoint",
    "/heat/operationMode",
    "/heat/temporaryRoomSetpoint",
    "/heatCool/manualRoomSetpoint",
    "/heatCool/operationMode",
    "/heatCool/temporaryRoomSetpoint",
    "/icon",
    "/name",
)

_DEVICE_OPTIONAL_SUFFIXES = (
    "/actualHumidity",
    "/assignedHC",
    "/battery",
    "/errors",
    "/name",
    "/productName",
    "/rfTimeofConnectionLost",
    "/roomtemperature",
    "/signal",
    "/type",
    "/versionFirmware",
    "/zoneId",
)

# Every known child per circuit kind, for direct reads below a container
# that cannot be listed (#130); the always-requested children are included
# for nested containers such as ``cooling`` or ``temperatureLevels``.
_DIRECT_CHILD_SUFFIXES = known_child_suffixes(
    {
        "heatingCircuits": (
            *_HEATING_CIRCUIT_CATALOG_SUFFIXES,
            *_HEATING_CIRCUIT_OPTIONAL_SUFFIXES,
        ),
        "dhwCircuits": _DHW_CIRCUIT_OPTIONAL_SUFFIXES,
        "heatSources": _HEAT_SOURCE_OPTIONAL_SUFFIXES,
        "solarCircuits": _SOLAR_CIRCUIT_OPTIONAL_SUFFIXES,
        "ventilation": _VENTILATION_ZONE_OPTIONAL_SUFFIXES,
        "zones": _ZONE_OPTIONAL_SUFFIXES,
    }
)


async def async_discover_resources(
    client: ResourceClient,
    gateway_id: str,
    *,
    roots: tuple[str, ...] = ROOT_RESOURCE_PATHS,
    maximum_depth: int = MAX_DISCOVERY_DEPTH,
    maximum_resources: int = MAX_DISCOVERY_RESOURCES,
    diagnostics: DiscoveryDiagnostics | None = None,
    startup_data: StartupGatewayData | None = None,
    gateway: Gateway | None = None,
    rediscovery: bool = False,
    rrc_evidence: tuple[str, ...] = (),
    maximum_extra_probes: int = 0,
    on_progress: Callable[[dict[str, Resource]], None] | None = None,
    module_probe_limit: int = MAX_MODULE_PROBES,
    known_values: Mapping[str, Resource] | None = None,
) -> dict[str, Resource]:
    """Follow PointT references without escaping configured safety bounds.

    See ``_async_discover`` for the parameters. ``known_values``: values
    read outside the discovery that the targeted reads use (the number of
    refrigerant circuits is read once after the discovery). Afterwards, also
    after an error, the report holds the targeted reads (``module_probes``),
    the lists of the containers, the area check and the duration.
    """
    report = diagnostics or DiscoveryDiagnostics()
    probes = ModuleProbes(
        load_table(), never_read=is_never_read, limit=module_probe_limit
    )
    try:
        for path, resource in (known_values or {}).items():
            probes.observe(path, resource, None)
    except Exception:  # the targeted reads never stop a discovery
        _probes_failed(probes)
    started = monotonic()
    try:
        return await _async_discover(
            client,
            gateway_id,
            roots=roots,
            maximum_depth=maximum_depth,
            maximum_resources=maximum_resources,
            report=report,
            startup_data=startup_data,
            gateway=gateway,
            rediscovery=rediscovery,
            rrc_evidence=rrc_evidence,
            maximum_extra_probes=maximum_extra_probes,
            on_progress=on_progress,
            probes=probes,
        )
    finally:
        try:
            _finish_module_probes(report, probes, monotonic() - started)
        except Exception:  # the report of the targeted reads is optional
            _LOGGER.debug("Targeted reads not reportable", exc_info=True)


def _probes_failed(probes: ModuleProbes) -> None:
    """An unexpected error of the targeted reads ends only them (inactive
    reason `error`); the discovery goes on as without them."""
    _LOGGER.debug("Targeted reads stopped after an error", exc_info=True)
    probes.deactivate("error")


def _answered_circuit(probes: ModuleProbes, path: str) -> str | None:
    try:
        return probes.circuit_answered(path)
    except Exception:  # the targeted reads never stop a discovery
        _probes_failed(probes)
        return None


def _finish_module_probes(
    report: DiscoveryDiagnostics, probes: ModuleProbes, duration: float
) -> None:
    """Keep what the targeted reads saw and read in the report."""

    def outcome(path: str) -> str:
        item = report.paths.get(path)
        if item is None:
            return "skipped"
        return result_class(
            item.bulk_result, item.fallback_result, item.discovered, item.read_policy
        )

    def found(area: str) -> bool:
        return any(
            item.discovered and (path == area or path.startswith(f"{area}/"))
            for path, item in report.paths.items()
        )

    report.module_probes = probes.snapshot(outcome)
    report.module_probe_results = (
        probes.results(outcome, int(time())) if probes.evaluated else None
    )
    report.listing_refs = probes.listing_refs()
    report.area_check = probes.area_check(found)
    report.duration_seconds = round(duration, 1)


async def _async_discover(
    client: ResourceClient,
    gateway_id: str,
    *,
    roots: tuple[str, ...],
    maximum_depth: int,
    maximum_resources: int,
    report: DiscoveryDiagnostics,
    startup_data: StartupGatewayData | None,
    gateway: Gateway | None,
    rediscovery: bool,
    rrc_evidence: tuple[str, ...],
    maximum_extra_probes: int,
    on_progress: Callable[[dict[str, Resource]], None] | None,
    probes: ModuleProbes,
) -> dict[str, Resource]:
    """Follow PointT references without escaping configured safety bounds.

    ``rediscovery`` searches exactly the given subtrees again (P46): the device
    profile keeps its probes but does not widen the roots, and start-up values
    stay queued in the existing start-up state instead of resetting it.
    ``rrc_evidence`` is what earlier readings showed of an RRC controller;
    its profile then applies from the first request on.
    ``maximum_extra_probes``: the allowance outside ``maximum_resources``
    for optional probes and direct reads below refused containers, used
    only once ``maximum_resources`` is used up.
    ``on_progress`` is called with the resources found so far after each
    answered block of reads; it must not change them.
    ``probes``: the targeted reads (``module_probes``); they are read after
    every other path, and ``/system/info`` is read in the first batch.
    """
    if maximum_depth < 0 or maximum_resources < 1:
        raise ValueError("Discovery bounds must be positive")

    report.reset()
    report.extra_probe_limit = max(0, maximum_extra_probes)
    discovered: dict[str, Resource] = {}
    softener_profile = is_water_softener(gateway, discovered)
    if softener_profile:
        probes.deactivate("water_softener")
    icom_gateway = is_icom_gateway(gateway)
    # P06.7: path -> depth of the reads planned for after every other path.
    icom_dhw_reads: dict[str, int] = {}
    # P14: path -> depth of a contract's paths read after every other path.
    late_reads: dict[str, int] = {}
    if icom_gateway:
        probes.deactivate("icom")
    if rediscovery:
        probes.deactivate("search_for_missing_parts")
    # A known family changes probes, not the permission to follow advertised
    # references. Unknown gateways may advertise a softener circuit as well.
    allowed_roots = roots if rediscovery else (*roots, SOFTENER_ROOT)
    rrc_enabled = False
    # C8: an RRC 2.0 room controller (CT200, TC100.2 and their relatives).
    rrc_profile = False
    priority_paths = PRIORITY_PATHS
    if softener_profile:
        if not rediscovery:
            roots = ("/notifications", "/gateway", "/system", SOFTENER_ROOT)
        report.device_profile = "water_softener"
    if startup_data is not None and not rediscovery:
        startup_data.begin_discovery(
            maximum_resources=maximum_resources, maximum_depth=maximum_depth
        )
    priority_pending: dict[str, int] = {}
    referenced_pending: dict[str, int] = {}
    catalog_pending: dict[str, int] = {}
    optional_pending: dict[str, int] = {}
    # W6: device setting leaves come last, after every other path.
    device_pending: dict[str, int] = {}
    queues = (
        priority_pending,
        referenced_pending,
        catalog_pending,
        optional_pending,
        device_pending,
    )
    # ``/system/info`` is read in the first batch, right after the roots, so
    # the components are known early. Its later place among the references
    # stays empty (``info_slot``): every other path keeps its batch.
    first_batch: set[str] = set()
    info_slot = False
    # The targeted reads are being read: an error then ends only them.
    probe_phase = False
    probe_stop: str | None = None
    # X128: the request whose failure ended the targeted reads.
    stopped_batch: tuple[str, ...] = ()
    device_settings: set[str] = set()

    def outside_device_scope(path: str) -> bool:
        return _outside_rrc_device_scope(path) and path not in device_settings

    consecutive_5xx = 0
    processed: set[str] = set()
    depth_limited: set[str] = set()
    containers = ContainerProbes(
        _DIRECT_CHILD_SUFFIXES,
        known=report.paths.__contains__,
        records=report.direct_probes,
    )
    # #131: a leaf refused on one radio device is not requested again for
    # devices that list exactly the same children.
    identical = IdenticalDeviceRefusals()
    # #131: the mode and setpoint leaves of the zones join the next batch
    # like the RRC lists; this changes only their order.
    zone_sides: set[str] = set()
    # #131: the direct reads below refused or incomplete containers.
    direct_paths: set[str] = set()
    # P19: the direct reads below refused sections (``section_children``).
    section_paths: set[str] = set()
    # P19-F3: refused containers, for the contract leaves of a room
    # controller recognised after them.
    refused_containers: set[str] = set()

    # Directories the extra allowance read: what they list is read from it too.
    extra_parents: set[str] = set()

    def extra_eligible(path: str) -> bool:
        """A path the allowance outside the shared budget may read."""
        return (
            report.paths[path].source is DiscoveryPathSource.OPTIONAL
            or path in direct_paths
            or _below_any(path, extra_parents)
        )

    def admitted(
        queue: dict[str, int], limit: int, *, extra: bool = False
    ) -> dict[str, int]:
        """Up to ``limit`` queued paths for the next batch, in queue order.

        A path an identical device was refused leaves its queue unread; one
        that waits for the answer of an identical device stays queued.
        ``extra``: only paths the extra allowance may read.
        """
        chosen: dict[str, int] = {}
        for path, depth in tuple(queue.items()):
            if len(chosen) >= limit:
                break
            if extra and not extra_eligible(path):
                continue
            admission = identical.admit(path)
            if admission is Admission.SKIP:
                del queue[path]
                report.paths[path].read_policy = IDENTICAL_DEVICE_REFUSED
            elif admission is Admission.SEND:
                chosen[path] = depth
        return chosen

    def schedule(path: str, depth: int, source: DiscoveryPathSource) -> None:
        report.scheduled(path, source)
        if is_never_read(path):
            # CT-E07, CT-F05: device keys and personal data, on any gateway.
            report.paths[path].read_policy = "never_read_private"
            return
        if rrc_profile and outside_device_scope(path):
            report.paths[path].read_policy = "outside_rrc_device_scope"
            return
        if rrc_profile and is_unread_event_entry(path):
            # AWAY-01: the event lists are the only source of the events.
            report.paths[path].read_policy = "rrc_event_entry"
            return
        if rrc_profile and is_unread_energy_entry(path):
            # P39: the energy history is read by its own import only.
            report.paths[path].read_policy = "rrc_energy_history"
            return
        if path == LICENSE_PATH:
            report.paths[path].read_policy = "omitted_license"
            if startup_data is not None:
                startup_data.omit_license()
            return
        if startup_data is not None and is_startup_path(path):
            report.paths[path].read_policy = "startup_once"
            startup_data.schedule(
                path, depth, advertised=source is DiscoveryPathSource.REFERENCE
            )
            return
        if (
            path == SYSTEM_INFO_PATH
            and path in first_batch
            and path in processed
            and source is DiscoveryPathSource.REFERENCE
            and not info_slot
        ):
            hold_info_slot(depth)
            return
        if path in processed or path in identical.skipped:
            return
        depth = min(depth, *(queue.get(path, depth) for queue in queues))
        if depth > maximum_depth:
            depth_limited.add(path)
            report.depth_limit_reached = True
            return
        depth_limited.discard(path)
        report.depth_limit_reached = bool(depth_limited)
        target = (
            priority_pending
            if path in priority_paths or path in zone_sides
            else referenced_pending
            if path in first_batch
            else device_pending
            if path in device_settings
            else queues[1 + _source_priority(report.paths[path].source)]
        )
        for queue in queues:
            if queue is not target:
                queue.pop(path, None)
        target[path] = depth

    def hold_info_slot(depth: int) -> None:
        nonlocal info_slot
        info_slot = True
        referenced_pending[SYSTEM_INFO_PATH] = depth

    def schedule_module_probes() -> bool:
        """Plan the targeted reads once every other path is read (so they
        never take the place of another read); True when new ones were
        queued."""
        nonlocal probe_phase
        if any(queues[:-1]):
            return False
        # P06.7: the iCom hot water reads not planned or read meanwhile.
        first = {
            path: depth
            for path, depth in icom_dhw_reads.items()
            if path not in report.paths
        }
        if icom_gateway and not rediscovery and _can_bus(discovered):
            # P17b (P17.2): the readings of a CAN system, after every other
            # path; the active hot water program once its name is known.
            first.update(
                (path, path.count("/") - 1)
                for path in can_discovery_reads(discovered)
                if path not in report.paths
            )
        icom_dhw_reads.clear()
        for path, depth in first.items():
            schedule(path, depth, DiscoveryPathSource.OPTIONAL)
        if any(queues):
            # X128: in a round of their own, before the reads below refused
            # sections and the late paths: a failed request here fails the
            # discovery, which is repeated, instead of leaving them unread.
            return True
        # P14: the paths of a contract that reads last; P19: the reads below
        # refused sections and the readings the cloud does not list.
        pending = {
            path: depth
            for path, depth in late_reads.items()
            if path not in report.paths
        }
        late_reads.clear()
        for path, depth in pending.items():
            schedule(path, depth, DiscoveryPathSource.OPTIONAL)
        if any(path in section_paths or path in _LATE_PATHS for path in pending):
            # P19: like the targeted reads, a failed request now stops only
            # the reads that are left; what was found stays.
            probe_phase = True
        try:
            new = probes.plan(report.paths.__contains__)
            over_limit = probes.over_limit
        except Exception:  # the targeted reads never stop a discovery
            _probes_failed(probes)
            new, over_limit = [], {}
        if new:
            probe_phase = True
        for over in over_limit:
            if over not in report.paths:
                report.scheduled(over, DiscoveryPathSource.OPTIONAL)
                report.paths[over].read_policy = LIMIT_POLICY
        for planned in new:
            schedule(
                planned.path,
                planned.path.count("/") - 1,
                DiscoveryPathSource.OPTIONAL,
            )
        return any(queues)

    def schedule_direct(probes: list[ContainerProbe]) -> None:
        """#130: children of a container read without its directory."""
        for probe in probes:
            direct_paths.add(probe.path)
            schedule(
                probe.path,
                probe.depth,
                DiscoveryPathSource.CATALOG
                if probe.core
                else DiscoveryPathSource.OPTIONAL,
            )
        report.direct_probes_over_limit = len(containers.over_limit)

    def schedule_section(container: str, status: int | None) -> None:
        """P19: the known readings below a refused section directory, read
        directly as optional reads; a 403 or 404 answer leaves nothing."""
        if status not in REFUSED_STATUSES:
            return
        planned: list[str] = []
        for child in section_children(container):
            if child in report.paths or is_private_resource(child):
                continue
            if len(section_paths) >= MAX_SECTION_PROBES:
                report.scheduled(child, DiscoveryPathSource.OPTIONAL)
                report.paths[child].read_policy = LIMIT_POLICY
                continue
            section_paths.add(child)
            direct_paths.add(child)
            # Read once every other path is read, like the targeted reads.
            late_reads.setdefault(child, child.count("/") - 1)
            planned.append(child)
        if planned:
            record = report.direct_probes.setdefault(
                container, DirectProbeDiagnostic(reason=f"http_{status}")
            )
            record.paths.extend(planned)

    def enable_rrc_lists(depth: int) -> None:
        nonlocal rrc_enabled, allowed_roots
        if rrc_enabled:
            return
        rrc_enabled = True
        allowed_roots = (*allowed_roots, "/programs")
        schedule("/programs", depth, DiscoveryPathSource.CATALOG)
        schedule(PROGRAM_LIST, depth, DiscoveryPathSource.CATALOG)

    def enable_rrc_profile(evidence: str, depth: int) -> None:
        """C8 (CT-A03, CT-B02): a room controller, recognised by resources."""
        nonlocal rrc_profile, priority_paths
        if evidence not in report.rrc_evidence:
            report.rrc_evidence = (*report.rrc_evidence, evidence)
        if rrc_profile:
            return
        rrc_profile = True
        probes.deactivate("room_controller")
        priority_paths = RRC_PRIORITY_PATHS
        if not softener_profile:
            report.device_profile = "rrc2"
        # Probes queued before the controller was recognised (the device
        # tree comes before the zones) are dropped; none has been sent.
        for queue in queues:
            for pending_path in tuple(queue):
                if _outside_rrc_device_scope(pending_path):
                    del queue[pending_path]
                    report.paths[pending_path].read_policy = "outside_rrc_device_scope"
                    depth_limited.discard(pending_path)
                elif is_unread_event_entry(pending_path):
                    del queue[pending_path]
                    report.paths[pending_path].read_policy = "rrc_event_entry"
                    depth_limited.discard(pending_path)
                elif is_unread_energy_entry(pending_path):
                    del queue[pending_path]
                    report.paths[pending_path].read_policy = "rrc_energy_history"
                    depth_limited.discard(pending_path)
        report.depth_limit_reached = bool(depth_limited)
        if startup_data is not None:
            for withdrawn in startup_data.withdraw(_outside_rrc_device_scope):
                if (item := report.paths.get(withdrawn)) is not None:
                    item.read_policy = "outside_rrc_device_scope"
        if not rediscovery or any(
            root == "/devices" or root.startswith("/devices/") for root in roots
        ):
            schedule(DEVICE_LIST, depth, DiscoveryPathSource.CATALOG)
        if any(root == "/gateway" or root.startswith("/gateway/") for root in roots):
            # The versions of the Wi-Fi and HomematicIP modules, also when
            # the gateway does not list them (only with the gateway's tree).
            for version in MODULE_VERSION_PATHS:
                schedule(version, 2, DiscoveryPathSource.OPTIONAL)
        enable_contract_paths(depth)

    def enable_contract_paths(depth: int) -> None:
        """W2/W5: the roots and optional leaves the contracts add on an RRC
        controller; none without such contracts. A contract that reads last
        (P14, ``/energy``) has its root and fixed leaves read once every
        other path is read, so they never take the place of another read."""
        nonlocal allowed_roots
        late = {
            root
            for contract in rrc_contracts.registry().contracts
            if contract.read_last
            for root in contract.extra_roots
        }
        for extra in rrc_contracts.extra_roots():
            if rediscovery and not any(
                root == extra or root.startswith(f"{extra}/") for root in roots
            ):
                continue
            if extra not in allowed_roots:
                allowed_roots = (*allowed_roots, extra)
            if extra in late:
                late_reads.setdefault(extra, 0)
                for child in rrc_contracts.optional_children(extra):
                    late_reads.setdefault(child, 1)
                continue
            schedule(extra, 0, DiscoveryPathSource.CATALOG)
            # Its fixed leaves (W2: the event lists) are read also when the
            # root itself does not answer or does not name them.
            for child in rrc_contracts.optional_children(extra):
                schedule(child, 1, DiscoveryPathSource.OPTIONAL)
        # Containers read or refused before the controller was recognised.
        for container in (*discovered, *sorted(refused_containers)):
            for child in rrc_contracts.optional_children(container):
                schedule(child, depth + 1, DiscoveryPathSource.OPTIONAL)

    def schedule_children(path: str, depth: int) -> None:
        if (
            is_never_read(path)
            or (rrc_profile and _outside_rrc_device_scope(path))
            or (rrc_profile and is_unread_event_entry(path))
            or (rrc_profile and is_unread_energy_entry(path))
        ):
            return  # nothing below a path that is not read is probed either
        if ZONE.match(path):
            enable_rrc_profile("zones", depth + 1)
            enable_rrc_lists(depth + 1)
        if rrc_enabled:
            catalog_root = "/".join(path.split("/")[:3]) if ZONE.match(path) else path
            for child in catalog_paths(catalog_root):
                schedule(child, depth + 1, DiscoveryPathSource.CATALOG)
        if SOFTENER_CIRCUIT.fullmatch(path):
            for capability in SOFTENER_CAPABILITIES:
                schedule(
                    f"{path}/{capability.suffix}",
                    depth + 1,
                    DiscoveryPathSource.CATALOG,
                )
            # P17.4: the regeneration log, optional (a 404 leaves nothing).
            schedule(
                f"{path}/{SOFTENER_LOG_SUFFIX}", depth + 1, DiscoveryPathSource.OPTIONAL
            )
        if _HEATING_CIRCUIT_PATH.fullmatch(path):
            for suffix in _HEATING_CIRCUIT_CATALOG_SUFFIXES:
                schedule(f"{path}{suffix}", depth + 1, DiscoveryPathSource.CATALOG)
        if rrc_profile:
            for child in rrc_contracts.optional_children(path):
                schedule(child, depth + 1, DiscoveryPathSource.OPTIONAL)
        if (
            icom_gateway
            and not rediscovery
            and _DHW_CIRCUIT_PATH.fullmatch(path)
            and path != "/dhwCircuits/list"
        ):
            # P06.7: read after every other path (like the targeted reads),
            # so it never takes the place of another read.
            for suffix in _ICOM_DHW_CIRCUIT_SUFFIXES:
                icom_dhw_reads.setdefault(f"{path}{suffix}", depth + 1)
        for late in LATE_CONTAINER_CHILDREN.get(path, ()):
            if late not in report.paths:
                # Its failures count as missing like those of a section.
                section_paths.add(late)
                late_reads.setdefault(late, depth + 1)
        for fallback in _optional_children(path):
            if (
                softener_profile
                and path == "/system"
                and fallback
                not in {"/system/appliance/model", "/system/appliance/versionFirmware"}
            ):
                continue
            schedule(fallback, depth + 1, DiscoveryPathSource.OPTIONAL)

    for evidence in dict.fromkeys(
        (
            *rrc_evidence,
            *profile_evidence(gateway.device_type if gateway else None, {}),
        )
    ):
        enable_rrc_profile(evidence, 1)
    for root in roots:
        schedule(root, 0, DiscoveryPathSource.ROOT)
    if "/system" in roots and not softener_profile and not rediscovery:
        first_batch.add(SYSTEM_INFO_PATH)
        schedule(SYSTEM_INFO_PATH, 1, DiscoveryPathSource.OPTIONAL)
    if is_icom_gateway(gateway) and not rediscovery:
        # The variable tariff of an iCom gateway: two leaves, probed once.
        for tariff_path in ICOM_TARIFF_PATHS:
            schedule(tariff_path, 1, DiscoveryPathSource.OPTIONAL)

    if softener_profile and not rediscovery:
        schedule_children(f"{SOFTENER_ROOT}/sw1", 1)
    device_reads = 0
    extra_reads = 0
    # #131: the shared budget is used up; only the extra allowance reads.
    extra_mode = False
    while any(queues) or schedule_module_probes():
        # W6: the setting leaves of listed devices come after every other path
        # and have their own cap (MAX_RRC_DEVICE_SETTING_PROBES, applied when
        # they are scheduled) instead of a share of the overall budget, so a
        # large controller still reads the leaves of its last devices.
        device_frontier = not any(queues[:-1])
        if device_frontier:
            capacity = MAX_BULK_PATHS
        elif extra_mode:
            capacity = min(MAX_BULK_PATHS, report.extra_probe_limit - extra_reads)
        else:
            capacity = min(
                MAX_BULK_PATHS,
                maximum_resources - (len(processed) - device_reads - extra_reads),
            )
        if capacity <= 0:
            if not extra_mode and report.extra_probe_limit > 0:
                extra_mode = True
                continue
            report.stop_reason = "resource_limit"
            report.resource_limit_scope = (
                "extra_allowance" if extra_mode else "shared_budget"
            )
            break
        # Leave spare capacity unused so returned references are expanded before
        # catalog paths, and catalog paths before other optional probes. The
        # RRC lists join the next batch instead of needing a request of their own.
        identical.begin_batch()
        if extra_mode and not device_frontier:
            # Optional probes and direct reads only, in the usual order;
            # an advertised reference or catalog path waits for no one.
            frontier_entries: dict[str, int] = {}
            for queue in queues[:-1]:
                frontier_entries.update(
                    admitted(queue, capacity - len(frontier_entries), extra=True)
                )
            if not frontier_entries:
                if any(extra_eligible(path) for queue in queues[:-1] for path in queue):
                    continue  # paths an identical device was refused left
                report.stop_reason = "resource_limit"
                report.resource_limit_scope = "shared_budget"
                break
        else:
            frontier_entries = admitted(priority_pending, capacity)
            pending = next((queue for queue in queues[1:] if queue), priority_pending)
            if pending is not priority_pending and pending is not device_pending:
                frontier_entries.update(
                    admitted(pending, capacity - len(frontier_entries))
                )
            elif device_frontier:
                frontier_entries = admitted(device_pending, capacity)
        if SYSTEM_INFO_PATH in frontier_entries and SYSTEM_INFO_PATH in processed:
            # The empty place of ``/system/info``, read in the first batch.
            del frontier_entries[SYSTEM_INFO_PATH]
            for queue in queues:
                queue.pop(SYSTEM_INFO_PATH, None)
        if not frontier_entries:
            continue  # only paths an identical device was refused left
        # SYSTEM-12: a batch of probes that the 5xx rule may take as missing
        # carries one path read before. Its answer shows whether the cloud
        # answers at all; a path left out for it stays queued.
        sentinel = (
            _sentinel_path(discovered)
            if rrc_profile
            and frontier_entries
            and all(
                _rrc_may_be_missing(path, report.paths[path].source)
                for path in frontier_entries
            )
            else None
        )
        if sentinel is not None and len(frontier_entries) >= MAX_BULK_PATHS:
            del frontier_entries[next(reversed(frontier_entries))]
        if device_frontier:
            # Not charged to the shared distinct-path budget either.
            device_reads += len(frontier_entries)
        elif extra_mode:
            # Neither: charged to the extra allowance only.
            extra_reads += len(frontier_entries)
            report.extra_probes_requested = extra_reads
        elif startup_data is not None:
            frontier_entries = {
                path: frontier_entries[path]
                for path in startup_data.reserve_discovery(tuple(frontier_entries))
            }
            if not frontier_entries:
                # The shared budget, counted with the start-up reads, is used up.
                if report.extra_probe_limit > 0:
                    extra_mode = True
                    continue
                report.stop_reason = "resource_limit"
                report.resource_limit_scope = "shared_budget"
                break
        frontier = tuple(frontier_entries)
        for path in frontier:
            for queue in queues:
                queue.pop(path, None)
        processed.update(frontier)
        report.bulk_started(frontier)
        try:
            results = await client.get_resources_bulk(
                gateway_id, frontier if sentinel is None else (*frontier, sentinel)
            )
        except ProtocolError as err:
            _LOGGER.debug(
                "PointT discovery bulk envelope was unusable for %d paths: %s",
                len(frontier),
                type(err).__name__,
            )
            results = tuple(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=None,
                    error=err,
                )
                for path in frontier
            )
        except PointTError as err:
            report.bulk_failed(frontier, err)
            if probe_phase and not isinstance(err, AuthenticationError):
                # Only the targeted reads stop; what was found stays.
                probe_stop = _error_category(err)
                stopped_batch = frontier
                break
            raise
        for result in results:
            report.bulk_result(result)
        if any(result.status == 429 for result in results):
            report.stop_reason = "rate_limited"
            if not probe_phase:
                raise RateLimited(retry_after=None)
            probe_stop = "rate_limited"
            stopped_batch = frontier
            results = tuple(result for result in results if result.status != 429)
        answering: bool | None = None
        if sentinel is not None:
            answering = any(
                result.path == sentinel and result.resource is not None
                for result in results
            )
            results = tuple(result for result in results if result.path != sentinel)
        elif probe_phase:
            # Every other path was read: the cloud answers (the rule for
            # optional paths, ten 5xx answers in a row, applies).
            answering = True
        if any(result.resource is not None for result in results):
            # A bulk answer with resources shows that the cloud is answering.
            consecutive_5xx = 0
        try:
            results, consecutive_5xx = await _recover_invalid_bulk_results(
                client,
                gateway_id,
                results,
                diagnostics=report,
                consecutive_5xx=consecutive_5xx,
                rrc_profile=rrc_profile,
                answering=answering,
                sections=section_paths,
            )
        except PointTError as err:
            if not probe_phase or isinstance(err, AuthenticationError):
                raise
            # Only the targeted reads stop; the batch's own answers stay.
            probe_stop = _error_category(err)
            stopped_batch = frontier
            results = tuple(result for result in results if result.resource is not None)
        for result in results:
            depth = frontier_entries[result.path]
            resource = result.resource
            identical.answered(result.path, result.status)
            try:
                probes.observe(result.path, resource, result.status)
            except Exception:  # the targeted reads never stop a discovery
                _probes_failed(probes)
            if resource is None:
                if (
                    result.status == 403
                    and result.path in section_paths
                    and report.paths[result.path].source is DiscoveryPathSource.OPTIONAL
                ):
                    # P19: a refused direct read below a refused section, or
                    # of an unlisted directory, is an answer like 404: the
                    # tree is not taken as incomplete for it (FAULT-2).
                    report.paths[result.path].read_policy = SECTION_REFUSED_POLICY
                schedule_direct(containers.refused(result.path, result.status, depth))
                schedule_direct(
                    containers.program_list_missing(result.path, result.status, depth)
                )
                schedule_section(result.path, result.status)
                if rrc_profile and (fallback := modulation_fallback(result.path)):
                    # L-22: without the modulation list, the current
                    # modulation, as the app reads it.
                    schedule(fallback, 1, DiscoveryPathSource.OPTIONAL)
                if result.status in REFUSED_STATUSES:
                    # P19-F3: a refused container keeps the fixed leaves a
                    # contract reads below it (the night tariff below
                    # /system/energyTariff) also when the room controller is
                    # recognised only afterwards; once recognised, they are
                    # scheduled with the reference already.
                    refused_containers.add(result.path)
                _LOGGER.debug(
                    "Ignoring PointT discovery item %s: status=%s, error=%s (%s)%s",
                    resource_path_template(result.path),
                    result.status,
                    type(result.error).__name__ if result.error else "none",
                    result.error or "no parsed resource",
                    f", details={dict(result.error_details)}"
                    if result.error_details
                    else "",
                )
                continue
            discovered[result.path] = resource
            if extra_mode and not device_frontier:
                extra_parents.add(result.path)
            if (circuit := _answered_circuit(probes, result.path)) is not None:
                # R5: a hot water circuit the gateway does not list answers.
                schedule_direct(containers.probe_answered(circuit, depth - 1))
            if resource.path == ZONE_LIST and listed_ids(resource) is not None:
                enable_rrc_profile("zones", depth + 1)
                enable_rrc_lists(depth + 1)
            if resource.path == PRODUCT_TYPE_PATH and is_product_type(resource.value):
                enable_rrc_profile("product_type", depth)
            if rrc_profile and resource.path == DEVICE_LIST:
                # CT-B05: device IDs only from the list, never guessed.
                for child in device_firmware_paths(resource, MAX_RRC_DEVICE_PROBES):
                    schedule(child, depth + 1, DiscoveryPathSource.CATALOG)
                # W6: the contract leaves of each listed device type, bounded.
                for position, child in enumerate(device_setting_paths(resource)):
                    if position >= MAX_RRC_DEVICE_SETTING_PROBES:
                        report.scheduled(child, DiscoveryPathSource.OPTIONAL)
                        report.paths[child].read_policy = "rrc_device_setting_limit"
                        continue
                    device_settings.add(child)
                    schedule(child, depth + 1, DiscoveryPathSource.OPTIONAL)
            if rrc_profile:
                # L-25/R-05: the hybrid service values, on every hybrid type.
                for child in hybrid_paths(resource):
                    schedule(child, child.count("/") - 1, DiscoveryPathSource.OPTIONAL)
                # P11.11: the low-noise mode, on any hybrid.
                for child in hybrid_low_noise.probe_paths(resource):
                    schedule(child, child.count("/") - 1, DiscoveryPathSource.OPTIONAL)
                # B-06: the next user's away status once one answered.
                if (following := next_away_status(result.path)) is not None:
                    schedule(following, 4, DiscoveryPathSource.OPTIONAL)
            if resource.path == ZONE_LIST or rrc_enabled:
                for child in listed_paths(resource):
                    schedule(child, depth + 1, DiscoveryPathSource.REFERENCE)
                    schedule_children(child, depth + 1)
            if (
                not softener_profile
                and not rediscovery
                and is_water_softener(gateway, discovered)
            ):
                softener_profile = True
                report.device_profile = "water_softener"
                probes.deactivate("water_softener")
                schedule(SOFTENER_ROOT, 0, DiscoveryPathSource.CATALOG)
                schedule_children(f"{SOFTENER_ROOT}/sw1", 1)
            schedule_children(result.path, depth)
            identical.listed(result.path, resource)
            # #131: the mode and setpoints of each side a zone lists, before
            # the optional probes; the side directory itself may be refused.
            for child in zone_side_paths(result.path, resource):
                zone_sides.add(child)
                schedule(child, depth + 2, DiscoveryPathSource.CATALOG)
            for reference in resource.references:
                child = reference.path
                if not _is_allowed_reference(child, allowed_roots):
                    continue
                schedule(child, depth + 1, DiscoveryPathSource.REFERENCE)
                schedule_children(child, depth + 1)
            schedule_direct(containers.listed(result.path, resource, depth))
        if on_progress is not None:
            on_progress(discovered)
        if probe_stop is not None:
            break
    else:
        report.completed = not report.depth_limit_reached
        report.stop_reason = "complete" if report.completed else "depth_limit"
    if probe_stop is None and probe_phase and report.stop_reason == "resource_limit":
        probe_stop = "resource_limit"
    if probe_stop is not None:
        # Every other path was read; only the targeted reads stopped.
        report.resource_limit_scope = None
        report.completed = not report.depth_limit_reached
        report.stop_reason = "complete" if report.completed else "depth_limit"
        probes.interrupt(probe_stop)
        if stopped_batch:
            report.late_unread = _late_unread(report, stopped_batch, queues)
    return discovered


def _late_unread(
    report: DiscoveryDiagnostics,
    batch: tuple[str, ...],
    queues: tuple[dict[str, int], ...],
) -> tuple[str, ...]:
    """X128: the paths of the failed request without data and the paths
    still queued, each read normally (no policy kept it from being read).
    Not used when the targeted reads ended at the resource limit."""
    queued = (path for queue in queues for path in queue)
    return tuple(
        sorted(
            {
                path
                for path in (*batch, *queued)
                if (item := report.paths.get(path)) is not None
                and not item.discovered
                and item.read_policy == "normal"
            }
        )
    )


async def _recover_invalid_bulk_results(
    client: ResourceClient,
    gateway_id: str,
    results: tuple[BatchItemResult, ...],
    *,
    diagnostics: DiscoveryDiagnostics,
    consecutive_5xx: int = 0,
    rrc_profile: bool = False,
    answering: bool | None = None,
    sections: Collection[str] = (),
) -> tuple[tuple[BatchItemResult, ...], int]:
    """Retry every recoverable discovery item once with an individual read.

    Like the regular poll, an HTTP status answer to one read stays local to that
    path. Only no answer at all, authentication, a rate limit, or
    ``MAX_CONSECUTIVE_FALLBACK_5XX`` 5xx answers in a row end the discovery.
    Returns the results and the updated count of consecutive 5xx answers.

    CT-B06: an RRC controller answers HTTP 500 for a path it does not have.
    On that profile a 5xx answer to a catalog or optional probe neither
    counts towards the outage series nor ends it; the path is taken as
    missing. Roots and advertised references keep the rule. An item 5xx in
    the bulk answer to an optional probe or a contract zone detail leaf is
    taken as missing at once, without an individual read: such leaves are
    often absent, and the next discovery probes them again.

    SYSTEM-12: that rule needs a cloud that answers. A batch of nothing but
    such probes carries a path read before; ``answering`` is whether it
    answered (``None`` without one). If it did not and the batch brought no
    resource either, the parts are read one by one and their 5xx answers
    count: three in a row end the discovery as an outage, instead of every
    part being taken as missing.
    """
    if any(result.resource is not None for result in results):
        answering = True
    recovered: list[BatchItemResult] = []
    for result in results:
        fallback_reason = result.fallback_reason
        if fallback_reason is None:
            recovered.append(result)
            continue
        if (
            rrc_profile
            and answering is not False
            and fallback_reason == "item_5xx"
            and _rrc_missing_without_retry(
                result.path, diagnostics.paths[result.path].source
            )
        ):
            diagnostics.paths[result.path].read_policy = "rrc_5xx_assumed_missing"
            recovered.append(result)
            continue

        if (
            answering is not False
            and result.path in sections
            and diagnostics.paths[result.path].source is DiscoveryPathSource.OPTIONAL
        ):
            # P19: a reading below a refused section that fails (a timeout or
            # a server error) while the cloud answers counts as missing,
            # without an individual read; the next discovery reads it again.
            diagnostics.paths[result.path].read_policy = "optional_5xx_assumed_missing"
            recovered.append(result)
            continue

        if fallback_reason == "item_5xx" and result.path in ICOM_TARIFF_PATHS:
            # A tariff leaf the gateway does not answer counts as missing; it
            # neither counts towards the outage series nor ends it.
            diagnostics.paths[result.path].read_policy = "optional_5xx_assumed_missing"
            recovered.append(result)
            continue
        diagnostics.fallback_started(result.path, fallback_reason)
        _LOGGER.debug(
            "Retrying recoverable PointT discovery item %s with one individual "
            "GET: reason=%s, server_status=%s, gateway_status=%s, error=%s",
            resource_path_template(result.path),
            fallback_reason,
            result.server_status,
            result.gateway_status,
            result.error,
        )
        try:
            resource = await client.get_resource(
                gateway_id, result.path, fallback_reason=fallback_reason
            )
        except (AuthenticationError, TransportError) as err:
            status = _path_local_status(err)
            if status is None:
                category = _error_category(err)
                diagnostics.fallback_finished(result.path, category, discovered=False)
                diagnostics.stop_reason = category
                raise
            diagnostics.fallback_finished(
                result.path, f"http_{status}", discovered=False
            )
            if (
                status >= 500
                and rrc_profile
                and answering is not False
                and _rrc_may_be_missing(
                    result.path, diagnostics.paths[result.path].source
                )
            ):
                diagnostics.paths[result.path].read_policy = "rrc_5xx_assumed_missing"
                recovered.append(
                    BatchItemResult(gateway_id, result.path, status, error=err)
                )
                continue
            if status >= 500 and rrc_profile and _rrc_event_list(result.path):
                # VER-01: a listed event list is not taken as missing; it
                # stays unread, is searched again after the start and does
                # not end the discovery (nor a series of other answers).
                recovered.append(
                    BatchItemResult(gateway_id, result.path, status, error=err)
                )
                continue
            if status >= 500 and result.path == SYSTEM_INFO_PATH:
                # The component list is optional: like a tariff leaf, its 5xx
                # neither counts towards the outage series nor ends it.
                diagnostics.paths[
                    result.path
                ].read_policy = "optional_5xx_assumed_missing"
                recovered.append(
                    BatchItemResult(gateway_id, result.path, status, error=err)
                )
                continue
            if status >= 500:
                consecutive_5xx += 1
                limit = MAX_CONSECUTIVE_FALLBACK_5XX
                if (
                    not rrc_profile
                    and answering is True
                    and diagnostics.paths[result.path].source
                    in (DiscoveryPathSource.ROOT, DiscoveryPathSource.OPTIONAL)
                ):
                    # A gateway that answers 5xx for a root or an optional
                    # path it does not have (504 for /ventilation, 500 for
                    # /pool) while the bulk answer brought resources: the
                    # cloud answers, so a few such paths are taken as
                    # missing, as on a room controller. A root is searched
                    # again after the start.
                    diagnostics.paths[
                        result.path
                    ].read_policy = "optional_5xx_assumed_missing"
                    limit = MAX_CONSECUTIVE_MISSING_5XX
                if consecutive_5xx >= limit:
                    _LOGGER.debug(
                        "Ending PointT discovery after %d individual reads in a "
                        "row answered HTTP 5xx",
                        consecutive_5xx,
                    )
                    diagnostics.stop_reason = _error_category(err)
                    raise
            else:
                consecutive_5xx = 0
            recovered.append(
                BatchItemResult(gateway_id, result.path, status, error=err)
            )
            continue
        except ResourceError as err:
            diagnostics.fallback_finished(
                result.path, f"http_{err.status}", discovered=False
            )
            recovered.append(
                BatchItemResult(gateway_id, result.path, err.status, error=err)
            )
        except RequestDeferred:
            # Plan 3.12: a request gate held the read back, nothing was sent;
            # no answer about the path. The discovery ends here and goes on
            # with its next run.
            diagnostics.fallback_finished(result.path, "deferred", discovered=False)
            diagnostics.stop_reason = "deferred"
            raise
        except PointTError as err:
            diagnostics.fallback_finished(
                result.path, _error_category(err), discovered=False
            )
            recovered.append(BatchItemResult(gateway_id, result.path, None, error=err))
        else:
            diagnostics.fallback_finished(result.path, "success", discovered=True)
            recovered.append(
                BatchItemResult(gateway_id, result.path, 200, resource=resource)
            )
        # Any other answer ends a series of 5xx answers.
        consecutive_5xx = 0
    return tuple(recovered), consecutive_5xx


def _sentinel_path(discovered: dict[str, Resource]) -> str | None:
    """SYSTEM-12: a path this discovery has read, preferably a small single
    value (no list or structure, such as the zone or program list)."""
    return next(
        (
            path
            for path, resource in discovered.items()
            if resource.has_value
            and not resource.has_values
            and not resource.references
            and not isinstance(resource.value, list | dict)
        ),
        next(iter(discovered), None),
    )


def _rrc_may_be_missing(path: str, source: DiscoveryPathSource) -> bool:
    """CT-B06: a path whose HTTP 5xx answer an RRC controller gives when it
    does not have it: a catalog or optional probe, or a path below a root
    the contracts add.

    VER-01: an event list the controller names is never taken as missing: a
    sporadic 500 would hide its events from the calendar and from the
    overlap check of a new event."""
    if source in (DiscoveryPathSource.CATALOG, DiscoveryPathSource.OPTIONAL):
        return True
    return _below_rrc_extra_root(path) and not _rrc_event_list(path)


def _rrc_event_list(path: str) -> bool:
    """VER-01: one of the three event lists of a room controller."""
    return re.fullmatch(EVENT_LISTS, path) is not None


def _below_rrc_extra_root(path: str) -> bool:
    """AWAY-01: a path below a root the RRC contracts add (``/events``,
    ``/energy``); an HTTP 5xx there never ends the discovery."""
    return any(path.startswith(f"{root}/") for root in rrc_contracts.extra_roots())


def _rrc_missing_without_retry(path: str, source: DiscoveryPathSource) -> bool:
    """CT-B06: an optional probe or a contract detail leaf of a zone (W1),
    which an RRC controller without it answers with HTTP 500. The known zone
    fields and the other catalog paths keep their individual read."""
    if source is DiscoveryPathSource.OPTIONAL:
        return True
    if source is not DiscoveryPathSource.CATALOG:
        return False
    match = re.fullmatch(rf"/zones/zn{RRC_ID}/(.+)", path)
    return match is not None and match.group(1) in rrc_contracts.zone_fields()


def _path_local_status(error: PointTError) -> int | None:
    """The HTTP status of an answer that concerns only the requested path.

    ``None`` means the request as a whole failed: no answer (timeout, network,
    5xx without status), authentication, or a rate limit.
    """
    if isinstance(error, UnexpectedHttpStatus):
        return error.status
    if isinstance(error, ServiceUnavailable):
        return error.status
    return None


def _outside_rrc_device_scope(path: str) -> bool:
    """C8: a ``/devices`` path an RRC controller does not need to read."""
    return path.startswith("/devices/") and not in_device_scope(path)


def _can_bus(resources: Mapping[str, Resource]) -> bool:
    """P17b: whether the discovered ``/system/bus`` names the CAN bus."""
    bus = resources.get(BUS_PATH)
    return bus is not None and bus_of(bus.value) == BUS_CAN


def _optional_children(path: str) -> tuple[str, ...]:
    """Return narrowly curated optional paths below one discovered container."""
    fixed = OPAQUE_CONTAINER_CHILDREN.get(path, ())
    if path == "/system":
        fixed = (*fixed, ICOM_HOLIDAY_ROOT, WDDW2_HOLIDAY_PATH)
    if is_icom_slot(path):
        return tuple(f"{path}/{field}" for field in (*ICOM_FIELDS, "delete"))
    suffixes: tuple[str, ...] = ()
    if _HEATING_CIRCUIT_PATH.fullmatch(path):
        suffixes = _HEATING_CIRCUIT_OPTIONAL_SUFFIXES
    elif _DHW_CIRCUIT_PATH.fullmatch(path) and path != "/dhwCircuits/list":
        suffixes = _DHW_CIRCUIT_OPTIONAL_SUFFIXES
    if _HEAT_SOURCE_PATH.fullmatch(path):
        suffixes = _HEAT_SOURCE_OPTIONAL_SUFFIXES
    elif _SOLAR_CIRCUIT_PATH.fullmatch(path):
        suffixes = _SOLAR_CIRCUIT_OPTIONAL_SUFFIXES
    elif _VENTILATION_ZONE_PATH.fullmatch(path):
        suffixes = _VENTILATION_ZONE_OPTIONAL_SUFFIXES
    elif _ZONE_PATH.fullmatch(path):
        suffixes = _ZONE_OPTIONAL_SUFFIXES
    elif _DEVICE_PATH.fullmatch(path):
        suffixes = _DEVICE_OPTIONAL_SUFFIXES
    return (*fixed, *(f"{path}{suffix}" for suffix in suffixes))


def _below_any(path: str, parents: set[str]) -> bool:
    """Whether a path lies below one of ``parents``."""
    if not parents:
        return False
    position = path.rfind("/")
    while position > 0:
        if path[:position] in parents:
            return True
        position = path.rfind("/", 0, position)
    return False


def _is_allowed_reference(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == root or path.startswith(f"{root}/") for root in roots)


def _source_priority(source: DiscoveryPathSource) -> int:
    """Read advertised paths, then core catalog paths, then optional probes."""
    if source is DiscoveryPathSource.OPTIONAL:
        return 2
    return 1 if source is DiscoveryPathSource.CATALOG else 0


def _result_category(result: BatchItemResult) -> str:
    """Return a stable, payload-free discovery result category."""
    if result.resource is not None:
        return "success"
    if isinstance(result.error, ProtocolError):
        return "malformed"
    if result.status is not None:
        return f"http_{result.status}"
    if result.error is not None:
        return _error_category(result.error)
    return "unavailable"


def _error_category(error: PointTError) -> str:
    """Describe an error without its message, URL, or response body."""
    if isinstance(error, RequestDeferred):
        # Not sent (plan 3.12): neither a failure nor an answer.
        return "deferred"
    if isinstance(error, AuthenticationError):
        return "authentication_error"
    if isinstance(error, RateLimited):
        return "rate_limited"
    if isinstance(error, RequestTimeout):
        return "timeout"
    if isinstance(error, SignInUnavailable):
        return "sign_in_unavailable"
    if isinstance(error, ServiceUnavailable):
        return "service_unavailable"
    if isinstance(error, TransportError):
        return "transport_error"
    if isinstance(error, ProtocolError):
        return "malformed"
    if isinstance(error, ResourceError):
        return f"http_{error.status}"
    return "request_failed"


def error_category(error: PointTError) -> str:
    """Describe a request error by category, without message or payload."""
    return _error_category(error)
