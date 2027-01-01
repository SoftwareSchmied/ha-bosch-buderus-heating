"""Fault parsing, lifecycle tracking, and privacy-safe persistence."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections import Counter
from collections.abc import Callable, Collection, Container, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from . import fault_texts, rrc
from .const import DOMAIN
from .device_family import BUS_PATH, bus_of
from .i18n import localize
from .icom_profile import is_icom_device_type
from .legacy_bus_controls import BUS_CAN, SUMMARY_ALARM_ON, SUMMARY_ALARM_PATH
from .log_helpers import log_failure
from .name_match import same_name
from .pointt import Gateway, Resource
from .pointt.exceptions import ProtocolError, ResourceOmitted
from .pointt.models import BatchItemResult, JsonValue, no_answer_in_time
from .refusal_wave import without_waves

if TYPE_CHECKING:
    from .discovery import DiscoveryDiagnostics

FAULT_STORAGE_VERSION = 1
FAULT_STORAGE_SAVE_DELAY = 1.0
FAULT_RESOLUTION_CONFIRMATIONS = 2
# P42: without a new local error list for this long, the cloud decides alone
# again (as before P42); also the grace period after a restart. At least three
# local query intervals, so a slow interval or one missed reading never counts.
LOCAL_FAULT_MAX_AGE = timedelta(minutes=15)
LOCAL_FAULT_MISSED_READINGS = 3
# A1: how long a view that handed its baseline to a starting source shows it
# unchanged at most, unless the taking source tells whether it owns the
# baseline (P86: then as long as the hand-over lasts).
HAND_OVER_HOLD = LOCAL_FAULT_MAX_AGE
MAX_FAULT_ATTRIBUTES = 25
# FAULT-2: a required fault source that is gone for good stops blocking every
# resolution. Only two kinds of evidence count: it answers HTTP 404 on every
# read for this long (and at least this many reads, also across restarts), or
# a fully answered discovery no longer finds it.
# A 5xx answer, a timeout or a lost permission never counts.
FAULT_SOURCE_GONE_AFTER = timedelta(hours=24)
FAULT_SOURCE_GONE_READS = 2
# FAULT-2: a fault restored from a baseline without source evidence takes
# part in the normal resolution again once complete reads of every required
# source have not reported it for this long (and this many reads).
FAULT_UNVERIFIED_AFTER = timedelta(hours=24)
FAULT_UNVERIFIED_READS = 12
FAULT_SOURCE_ISSUE_PREFIX = "fault_source_removed_"
# The manufacturer's own search for error codes (the page the documentation
# links as well). No code text of it is kept here.
FAULT_CODE_SEARCH_URL = (
    "https://www.bosch-homecomfort.com/de/de/wohngebaeude/"
    "service-und-support/bosch-fehlercode-suche/"
)
# A wall clock set back by more than this no longer confirms a held state.
_CLOCK_SKEW = timedelta(seconds=60)
# 0f Nr. 27 (K-4 for the faults): the confirmation a hand-over passes to the
# next source of the gateway in this run of Home Assistant, per store of the
# baseline (RV-OA-LL round 19: not over a new start, P47: a source started
# after it shows no state until the cloud answers).
_HANDED: HassKey[dict[str, datetime]] = HassKey(f"{DOMAIN}_handed_fault_states")

_LOGGER = logging.getLogger(__name__)

_NOTIFICATIONS_PATH = "/notifications"
# P17b (P17.2 c): the summary alarm of an iCom gateway on a CAN bus is the
# fault source there; "ON" is one fault without a code.
SUMMARY_ALARM_COMPONENT = "summary_alarm"
_HEAT_SOURCE_PATH = re.compile(r"^/heatSources/([^/]+)(?:/|$)")
_DEVICE_PATH = re.compile(r"^/devices/([^/]+)(?:/|$)")
_ACTIVE_FAILURE_PATH = re.compile(r"^/heatSources/[^/]+/activefailure$", re.IGNORECASE)
_FAILURE_LIST_PATH = re.compile(r"^/heatSources/[^/]+/failurelist$", re.IGNORECASE)
_DEVICE_ERRORS_PATH = re.compile(r"^/devices/[^/]+/errors$", re.IGNORECASE)
# B3: the local device error lists of the documented device slots.
_LOCAL_DEVICE_ERRORS_PATH = re.compile(
    r"/devices/device([1-9]|[12][0-9]|3[0-2])/errors"
)
_DEVICE_ERROR_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
# B06: the only documented states of a device error that is an error at all;
# other ``allowedValues`` (such as a valve status) describe no error.
_DEVICE_ERROR_STATES = frozenset({"active", "inactive"})
MAX_DEVICE_ERRORS = 16
MAX_DEVICE_ERROR_LISTS = 32
# FAULT-2: discovery answers that a retry does not change. A refused access
# (403) can be temporary and says nothing about whether the path exists.
_FINAL_ANSWER = re.compile(r"http_4\d\d")
_RETRYABLE_ANSWERS = frozenset({"http_401", "http_403", "http_408", "http_429"})

_KNOWN_SUMMARIES: dict[tuple[str, str | None], dict[str, str]] = {
    ("6249", None): {
        "en": "Communication between indoor and outdoor unit interrupted",
        "de": "Kommunikation zwischen Innen- und Außeneinheit gestört",
    },
    ("1000", "A11"): {
        "en": "System configuration not confirmed",
        "de": "Systemkonfiguration nicht bestätigt",
    },
    ("1038", None): {
        "en": "Date or time value invalid",
        "de": "Zeit- oder Datumswert ungültig",
    },
    # CT-F01: the radio devices of an RRC 2.0 room controller report their
    # faults with display code A84 and these cause codes (expected, untested).
    ("1869", "A84"): {
        "en": "Radio connection to a device lost",
        "de": "Funkverbindung zu einem Gerät verloren",
    },
    ("1870", "A84"): {
        "en": "Battery of a radio device low",
        "de": "Batterie eines Funkgeräts schwach",
    },
    # A user replaced the batteries of a CR 20 RF room controller and the
    # code left the active faults (observed 2026-11-19).
    ("3161", None): {
        "en": "Battery of a radio device low (seen on a CR 20 RF)",
        "de": "Batterie eines Funkgeräts schwach (beobachtet an einem CR 20 RF)",
    },
    ("1871", "A84"): {
        "en": "Valve adaptation of a radiator thermostat pending",
        "de": "Ventiladaption eines Heizkörperthermostats steht aus",
    },
    ("1872", "A84"): {
        "en": "Valve of a radiator thermostat moves too stiffly",
        "de": "Ventil eines Heizkörperthermostats zu schwergängig",
    },
    ("1873", "A84"): {
        "en": "Valve travel of a radiator thermostat too large",
        "de": "Stellbereich eines Heizkörperthermostats zu groß",
    },
    ("1874", "A84"): {
        "en": "Valve travel of a radiator thermostat too small",
        "de": "Stellbereich eines Heizkörperthermostats zu klein",
    },
    # P01.5: the controller lost its connection to the heat generator.
    ("1876", "A84"): {
        "en": "Connection between controller and heat generator interrupted",
        "de": "Verbindung zwischen Regler und Wärmeerzeuger unterbrochen",
    },
    ("1879", "A84"): {
        "en": "Valve of a radiator thermostat in a wrong position",
        "de": "Ventil eines Heizkörperthermostats in Fehlstellung",
    },
    # CT-F01: low water pressure, with any display code (expected, untested).
    ("207", None): {
        "en": "Water pressure too low",
        "de": "Wasserdruck zu niedrig",
    },
    ("1017", None): {
        "en": "Water pressure too low",
        "de": "Wasserdruck zu niedrig",
    },
    ("2971", None): {
        "en": "Water pressure too low",
        "de": "Wasserdruck zu niedrig",
    },
}
# CT-F01: a radio device fault with a cause code without a text of its own.
RADIO_DISPLAY_CODE = "A84"
# Numeric notification classes are read per app family (beta.7), see
# ``_classify_numeric``. On a room controller classes 18 and 20 are
# maintenance and every other class is a fault at the user's display level 8.
_FAULT_DISPLAY_LEVEL = 8
_MAINTENANCE_CLASSES = frozenset({18, 20})
# SYSTEM-08: display levels below the user's (0 not displayed, 2 expert,
# 4 installer). S-23: a missing or other display level is information.
# On a room controller a notification with such a level and a
# numeric class other than 18 or 20 is information for the installer: it
# stays listed, but is no problem. Other gateways keep their classes at every
# level: the real K40 fault 6249 came with display level 4.
_HIDDEN_DISPLAY_LEVELS = frozenset({0, 2, 4})
# P01.2: the display levels by name; any other level is "unknown".
_DISPLAY_LEVELS = {8: "user", 4: "installer", 2: "expert", 0: "hidden"}
# P01.2: the flag of a current entry and of a history entry (`act`), compared
# exactly after trimming.
_ACTIVE_FLAG = "A"
_HISTORY_FLAG = "H"
_FLAG_TOKEN = re.compile(r"[A-Za-z0-9_.-]{1,16}")


class FaultSeverity(StrEnum):
    """Manufacturer-independent notification severity."""

    INFO = "info"
    MAINTENANCE = "maintenance"
    WARNING = "warning"
    FAULT = "fault"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class FaultFamily(StrEnum):
    """The app family whose rules read the notifications of a gateway."""

    HOMECOM = "homecom"
    ICOM = "icom"
    WATER_HEATER = "water_heater"
    WATER_SOFTENER = "water_softener"
    ROOM_CONTROLLER = "room_controller"
    AIR_CONDITIONER = "air_conditioner"


def fault_family(gateway: Gateway | None) -> FaultFamily:
    """The family of a gateway by its reported device type (or model).

    Everything not named here (K30, K40 and the other heating gateways) reads
    its notifications like the HomeCom family.
    """
    from .water_softener import is_water_softener

    device_type = gateway.device_type if gateway is not None else None
    if same_name(device_type, rrc.GATEWAY_DEVICE_TYPE):
        return FaultFamily.ROOM_CONTROLLER
    if is_icom_device_type(device_type):
        return FaultFamily.ICOM
    if same_name(device_type, "rac"):
        return FaultFamily.AIR_CONDITIONER
    if same_name(device_type, "wddw2"):
        return FaultFamily.WATER_HEATER
    if is_water_softener(gateway, {}):
        return FaultFamily.WATER_SOFTENER
    return FaultFamily.HOMECOM


# The heating gateways of the HomeCom family and iCom gateways: the single-room
# control and origin-8 codes apply to them (P01.4).
_HEATING_FAMILIES = frozenset({FaultFamily.HOMECOM, FaultFamily.ICOM})


class FaultTimeSource(StrEnum):
    """Origin of a fault timestamp."""

    DEVICE = "device"
    CLOUD = "cloud"
    HOME_ASSISTANT_OBSERVED = "home_assistant_observed"
    UNKNOWN = "unknown"


class FaultEventType(StrEnum):
    """Lifecycle transitions emitted by the tracker."""

    APPEARED = "appeared"
    RESOLVED = "resolved"


# R-33: the class of a general message (a warning, named as such).
GENERAL_MESSAGE_CLASS = "generic_error"

# SYSTEM-06: severities whose summary without a text of its own names the
# kind of message rather than an unknown fault.
_NOTICE_SEVERITIES = frozenset(
    {FaultSeverity.INFO, FaultSeverity.MAINTENANCE, FaultSeverity.WARNING}
)
_SEVERITY_LABELS = {
    FaultSeverity.INFO: {"en": "Information", "de": "Information"},
    FaultSeverity.MAINTENANCE: {"en": "Maintenance", "de": "Wartung"},
    FaultSeverity.WARNING: {"en": "Warning", "de": "Warnung"},
    FaultSeverity.FAULT: {"en": "Fault", "de": "Störung"},
    FaultSeverity.CRITICAL: {
        "en": "Critical fault",
        "de": "Kritische Störung",
    },
    FaultSeverity.UNKNOWN: {"en": "Unknown fault", "de": "Unbekannte Störung"},
}


@dataclass(frozen=True, slots=True)
class ActiveFault:
    """One normalized active PointT notification."""

    fingerprint: str
    code: str | None
    subcode: str | None
    severity: FaultSeverity
    pointt_class: str | None
    pointt_class_raw: str | None
    component_type: str | None
    component_id: str | None
    origin_raw: str | None
    display_level_raw: str | None
    occurrence_id: str | None
    occurred_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    time_source: FaultTimeSource
    source_resources: tuple[str, ...]
    # The family whose rules read the entry (None: a device error row).
    family: FaultFamily | None = None
    # U-02: no usable class (missing, no number, not above 0); counted as a
    # warning and marked, never as a fault.
    class_unknown: bool = False
    # P01.2: a history entry (`act` "H", on an iCom gateway any flag but "A"):
    # listed, but no active notification.
    history: bool = False
    # U-03: an `act` flag that is neither "A" nor "H" on a gateway that keeps
    # such an entry active; the flag as reported (bounded) or "other".
    unknown_act: str | None = None

    @property
    def display_level(self) -> str:
        """Who the gateway shows the notification to (P01.2)."""
        level = _whole_number(self.display_level_raw)
        return _DISPLAY_LEVELS.get(level, "unknown") if level is not None else "unknown"


@dataclass(frozen=True, slots=True)
class FaultLifecycleEvent:
    """A newly observed or resolved notification."""

    event_type: FaultEventType
    fault: ActiveFault
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class FaultParseResult:
    """Tolerant result for one PointT error resource."""

    faults: tuple[ActiveFault, ...]
    invalid_entries: int = 0
    # B06: device error rows as fingerprinted up to 0.9.0-alpha.3, so a
    # stored incident keeps its identity: (current, earlier) per active row,
    # and the earlier fingerprints of rows that are no fault any more.
    legacy_fingerprints: tuple[tuple[str, str], ...] = ()
    retired_fingerprints: tuple[str, ...] = ()


def is_fault_resource_path(path: str) -> bool:
    """Return whether a path can carry fault or notification data."""
    return bool(
        path in (_NOTIFICATIONS_PATH, SUMMARY_ALARM_PATH)
        or _ACTIVE_FAILURE_PATH.fullmatch(path)
        or _FAILURE_LIST_PATH.fullmatch(path)
        or _DEVICE_ERRORS_PATH.fullmatch(path)
    )


def _component_source(path: str) -> bool:
    """X101: the fault source of one component (a heat source's active
    failure or a device's error list), not the system's own lists."""
    return bool(
        _ACTIVE_FAILURE_PATH.fullmatch(path) or _DEVICE_ERRORS_PATH.fullmatch(path)
    )


def is_active_fault_resource_path(path: str) -> bool:
    """Return whether a path is authoritative for current notifications."""
    return bool(
        path in (_NOTIFICATIONS_PATH, SUMMARY_ALARM_PATH)
        or _ACTIVE_FAILURE_PATH.fullmatch(path)
        or _DEVICE_ERRORS_PATH.fullmatch(path)
    )


def fault_resource_candidates(
    resources: Mapping[str, Resource], *, device_type: str | None = None
) -> tuple[str, ...]:
    """Build bounded optional fault paths from actually discovered IDs.

    P17b (P17.2 c): an iCom gateway that reports the bus CAN has its summary
    alarm as a fault source as well; no other gateway reads it.
    """
    candidates = {_NOTIFICATIONS_PATH}
    if is_icom_device_type(device_type) and can_bus(resources):
        candidates.add(SUMMARY_ALARM_PATH)

    heat_source_root = resources.get("/heatSources")
    if heat_source_root is not None:
        for reference in heat_source_root.references:
            match = _HEAT_SOURCE_PATH.match(reference.path)
            identifier = _safe_identifier(match[1]) if match else None
            if (
                identifier is not None
                and re.fullmatch(r"hs\d+", identifier, re.IGNORECASE)
                and reference.path.rstrip("/") == f"/heatSources/{identifier}"
            ):
                candidates.add(f"/heatSources/{identifier}/activefailure")
                candidates.add(f"/heatSources/{identifier}/failurelist")

    for path in resources:
        match = _HEAT_SOURCE_PATH.match(path)
        if match and re.fullmatch(r"hs\d+", match[1], re.IGNORECASE):
            candidates.add(f"/heatSources/{match[1]}/activefailure")
            candidates.add(f"/heatSources/{match[1]}/failurelist")

    device_ids: set[str] = set()
    if rrc.profile_evidence(device_type, resources):
        # C8: the radio devices of an RRC controller have no fault resource;
        # their faults arrive in /notifications.
        return tuple(sorted(candidates))
    for path in resources:
        match = _DEVICE_PATH.match(path)
        identifier = _safe_identifier(match[1]) if match else None
        if identifier is not None and identifier.lower() not in {
            "inclusionwhitelist",
            "list",
            "uhc",
        }:
            device_ids.add(identifier)
    device_list = resources.get("/devices/list")
    if device_list is not None:
        listed_devices: Iterable[JsonValue] = device_list.values
        if not device_list.values and isinstance(device_list.value, list):
            listed_devices = device_list.value
        for value in listed_devices:
            if not isinstance(value, dict):
                continue
            for key in ("id", "deviceId", "device"):
                identifier = _safe_identifier(value.get(key))
                if identifier is not None:
                    device_ids.add(identifier)
                    break
    candidates.update(f"/devices/{identifier}/errors" for identifier in device_ids)
    return tuple(sorted(candidates))


def can_bus(resources: Mapping[str, Resource]) -> bool:
    """Whether the discovered ``/system/bus`` names the CAN bus."""
    bus = resources.get(BUS_PATH)
    return bus is not None and bus_of(bus.value) == BUS_CAN


def discovery_fully_answered(diagnostics: DiscoveryDiagnostics) -> bool:
    """A finished discovery in which every read path got a final answer.

    Final means the resource, or a client error that a retry does not change
    (such as HTTP 404). A refused access (401, 403), a 5xx answer, a timeout,
    a malformed or missing item, a rate limit or a stop at a bound means the
    tree may be incomplete, so its fault candidates must not count against a
    required source (FAULT-2).
    """
    if not diagnostics.completed:
        return False
    for item in diagnostics.paths.values():
        if item.discovered or item.read_policy != "normal":
            continue  # start-up leaves and the license are read elsewhere
        result = item.fallback_result or item.bulk_result
        if not _FINAL_ANSWER.fullmatch(result) or result in _RETRYABLE_ANSWERS:
            return False
    return True


def parse_fault_resource(
    resource: Resource,
    *,
    observed_at: datetime | None = None,
    room_controller: bool = False,
    family: FaultFamily | None = None,
) -> FaultParseResult:
    """Parse known fault fields while ignoring unknown vendor extensions.

    ``family`` selects the rules of the classes (HomeCom without one);
    ``room_controller`` reads the display levels of an RRC 2.0 room
    controller (SYSTEM-08) and stands for that family.
    """
    now = observed_at or datetime.now(UTC)
    if room_controller:
        family = FaultFamily.ROOM_CONTROLLER
    if not is_fault_resource_path(resource.path):
        return FaultParseResult(())
    if _FAILURE_LIST_PATH.fullmatch(resource.path):
        return FaultParseResult(())
    if resource.path == SUMMARY_ALARM_PATH:
        return _parse_summary_alarm(resource, now)

    raw_items: Iterable[JsonValue]
    if resource.values or resource.has_values:
        raw_items = resource.values
    elif resource.has_value and isinstance(resource.value, list):
        raw_items = resource.value
    elif resource.has_value and isinstance(resource.value, dict):
        raw_items = (resource.value,)
    elif resource.has_value and isinstance(resource.value, str | int | float):
        raw_items = ({"value": resource.value},)
    else:
        return FaultParseResult((), 1)

    faults: list[ActiveFault] = []
    invalid = 0
    legacy: list[tuple[str, str]] = []
    retired: list[str] = []
    device_errors = _DEVICE_ERRORS_PATH.fullmatch(resource.path) is not None
    for raw in raw_items:
        if not isinstance(raw, dict):
            invalid += 1
            continue
        if device_errors:
            earlier = _legacy_device_fingerprint(resource.path, raw)
            if _is_explicitly_inactive(raw) or not _is_active_device_error(raw):
                if earlier is not None:
                    retired.append(earlier)
                continue
            fault = _parse_device_error(resource.path, raw, now)
            if fault is None:
                invalid += 1
                continue
            faults.append(fault)
            if earlier is not None and earlier != fault.fingerprint:
                legacy.append((fault.fingerprint, earlier))
            continue
        if _is_explicitly_inactive(raw):
            continue
        parsed = _parse_fault_item(
            resource.path, raw, now, family or FaultFamily.HOMECOM
        )
        if parsed is None:
            invalid += 1
            continue
        faults.append(parsed)
    return FaultParseResult(tuple(faults), invalid, tuple(legacy), tuple(retired))


def _parse_summary_alarm(resource: Resource, now: datetime) -> FaultParseResult:
    """P17b (P17.2 c): only the exact value "ON" is an active alarm.

    It becomes one fault without a code and without an acknowledgement.
    "on", "OFF", an empty or any other value is no fault; the alarm says
    nothing more than that one exists.
    """
    if not resource.has_value or resource.value != SUMMARY_ALARM_ON:
        return FaultParseResult(())
    fault = ActiveFault(
        fingerprint=_fingerprint(f"{SUMMARY_ALARM_COMPONENT}|{SUMMARY_ALARM_PATH}"),
        code=None,
        subcode=None,
        severity=FaultSeverity.FAULT,
        pointt_class=None,
        pointt_class_raw=None,
        component_type=SUMMARY_ALARM_COMPONENT,
        component_id=None,
        origin_raw=None,
        display_level_raw=None,
        occurrence_id=None,
        occurred_at=None,
        first_seen_at=now,
        last_seen_at=now,
        time_source=FaultTimeSource.HOME_ASSISTANT_OBSERVED,
        source_resources=(SUMMARY_ALARM_PATH,),
        family=FaultFamily.ICOM,
    )
    return FaultParseResult((fault,))


def local_fault_resource(observation: object) -> Resource | None:
    """The local error list in the cloud's shape, so both give one fingerprint.

    Only ``/notifications`` (``errorList``) is used: its fields are the same on
    both interfaces. Device error lists stay unused until their meaning is
    confirmed on a real device. An iCom gateway's list (P16.4) keeps every
    field as the gateway sends it, the flag ``act`` and the time included.
    """
    from decimal import Decimal

    from .icom_plan import IcomFaultList
    from .local_api.models import FaultList

    data = getattr(observation, "data", None)
    request = getattr(observation, "request", None)
    if getattr(request, "path", None) != "/notifications":
        return None
    if isinstance(data, IcomFaultList):
        return Resource(
            "/notifications",
            values=tuple(dict(entry) for entry in data.entries),
            has_values=True,
        )
    if not isinstance(data, FaultList):
        return None

    def number(value: object) -> JsonValue:
        if isinstance(value, Decimal):
            return int(value) if value == value.to_integral_value() else float(value)
        return value  # type: ignore[return-value]

    return Resource(
        "/notifications",
        values=tuple(
            {
                "ccd": number(fault.cause_code),
                "dcd": fault.display_code,
                "orig": fault.origin,
                "dlv": fault.level,
                "fc": fault.fault_class,
            }
            for fault in data.faults
        ),
        has_values=True,
    )


@dataclass(frozen=True, slots=True)
class DeviceError:
    """One entry of a room device's own error list (B3), extra information.

    ``state`` is ``active`` or ``inactive`` when the entry reports one of
    these documented values and allows only these two, otherwise ``other``
    (for example a valve status whose meaning as an error is not documented).
    """

    device: int
    error_type: str
    state: str


def local_device_errors(
    observation: object,
) -> tuple[str, tuple[DeviceError, ...]] | None:
    """A local device error list (``deviceErrors``) as bounded entries (B3).

    Returns the path and its entries, or ``None`` for any other reading.
    Entries without a well-formed error type are left out. The entries are
    never part of the fault lifecycle: they create no fault, no event and no
    notification.
    """
    from .local_api.models import DeviceFaultList

    data = getattr(observation, "data", None)
    path = getattr(getattr(observation, "request", None), "path", None)
    if not isinstance(path, str) or not isinstance(data, DeviceFaultList):
        return None
    match = _LOCAL_DEVICE_ERRORS_PATH.fullmatch(path)
    if match is None:
        return None
    entries: list[DeviceError] = []
    for item in data.faults[:MAX_DEVICE_ERRORS]:
        error_type = item.type if isinstance(item.type, str) else ""
        if not _DEVICE_ERROR_TYPE.fullmatch(error_type):
            continue
        value = item.value.strip().casefold() if isinstance(item.value, str) else ""
        state = (
            value
            if value in _DEVICE_ERROR_STATES
            and _binary_device_error(list(item.allowed_values))
            else "other"
        )
        entries.append(DeviceError(int(match[1]), error_type, state))
    return path, tuple(entries)


def fault_summary(fault: ActiveFault, language: str | None) -> str:
    """Return an independently worded, localized summary."""
    if not fault.code and fault.component_type == SUMMARY_ALARM_COMPONENT:
        # P17b (P17.2 c): the summary alarm of a CAN system has no code.
        texts = fault_texts.SUMMARY_ALARM
        return localize(language, texts["de"], texts["en"])
    normalized_subcode = fault.subcode.upper() if fault.subcode else None
    exact = _KNOWN_SUMMARIES.get((fault.code or "", normalized_subcode))
    generic = _KNOWN_SUMMARIES.get((fault.code or "", None))
    if summary := exact or generic:
        return localize(language, summary["de"], summary["en"])
    if parts := _documented_summary(fault):
        return fault_texts.HINT_JOIN.join(
            localize(language, part["de"], part["en"]) for part in parts
        )
    if fault.family is FaultFamily.HOMECOM and fault_texts.single_room_range(
        fault.code
    ):
        # S-32: a code between the single-room groups has no text of its own.
        return localize(
            language,
            "Einzelraumregelung: Meldung (Code {code})",
            "Single-room control: message (code {code})",
        ).format(code=fault.code)
    # SYSTEM-06: a message that is no fault is never called one.
    if fault.severity in _NOTICE_SEVERITIES:
        if fault.class_unknown:
            # U-02: a warning only because its class is unknown says so.
            if not fault.code:
                return localize(
                    language, "Warnung, Klasse unbekannt", "Warning, class unknown"
                )
            return localize(
                language,
                "Warnung, Klasse unbekannt (Code {code})",
                "Warning, class unknown (code {code})",
            ).format(code=fault.code)
        if not fault.code:
            if fault.pointt_class == GENERAL_MESSAGE_CLASS:
                return localize(language, "Allgemeine Meldung", "General message")
            return fault_severity_label(fault.severity, language)
        if fault.severity is FaultSeverity.MAINTENANCE:
            text = localize(
                language,
                "Wartungsmeldung (Code {code})",
                "Maintenance message (code {code})",
            )
        elif fault.severity is FaultSeverity.WARNING:
            text = localize(language, "Warnung (Code {code})", "Warning (code {code})")
            if fault.pointt_class == GENERAL_MESSAGE_CLASS:
                # R-33: a general message is named as one.
                text = localize(
                    language,
                    "Allgemeine Meldung (Code {code})",
                    "General message (code {code})",
                )
        else:
            text = localize(
                language, "Information (Code {code})", "Information (code {code})"
            )
        return text.format(code=fault.code)
    if _device_error_row(fault):
        # X101: a row of a device's error list names its error type, which
        # is no fault code.
        return localize(
            language, "Gerätefehler ({error})", "Device error ({error})"
        ).format(error=fault.code)
    if normalized_subcode == RADIO_DISPLAY_CODE and fault.code:
        return localize(
            language,
            "Störung eines Funkgeräts (Code {code})",
            "Radio device fault (code {code})",
        ).format(code=fault.code)
    if fault.code:
        return localize(
            language, "Unbekannte Störung (Code {code})", "Unknown fault (code {code})"
        ).format(code=fault.code)
    return localize(language, "Unbekannte Störung", "Unknown fault")


def fault_code_search_url(fault: ActiveFault) -> str | None:
    """Return the official code search for a fault this integration cannot explain.

    Only a real fault with a code and no verified summary gets the link; the
    page, not this integration, names the causes. Notices (maintenance,
    warning, information) are no faults and get none, except a warning only
    because its class is unknown (U-02).
    """
    if (
        not fault.code
        # X101: an error type of a device's error list is no searchable code.
        or _device_error_row(fault)
        or (fault.code, fault.subcode.upper() if fault.subcode else None)
        in _KNOWN_SUMMARIES
        or (fault.code, None) in _KNOWN_SUMMARIES
    ):
        return None
    if _documented_summary(fault):
        # U-06: a summary of a documented meaning keeps the link.
        return FAULT_CODE_SEARCH_URL
    if fault.severity in _NOTICE_SEVERITIES and not fault.class_unknown:
        return None
    return FAULT_CODE_SEARCH_URL


def _device_error_row(fault: ActiveFault) -> bool:
    """X101: a row of a device's error list (B06), named by an error type
    such as ``defectiveTempSensor`` instead of a numeric code."""
    return (
        fault.family is None
        and not (fault.code or "").isdigit()
        and fault.component_type == "device"
    )


def _documented_summary(fault: ActiveFault) -> tuple[fault_texts.Texts, ...]:
    """The summary of a documented code under its conditions (P01.3-P01.6).

    Empty without one. 5061 has it on every gateway; the other tables only
    apply to their kind of gateway (and the origin or display code).
    """
    code = fault.code or ""
    if code == fault_texts.SAFETY_CODE:
        return (fault_texts.SAFETY,)
    display = fault_texts.display_code(fault.subcode)
    family = fault.family
    if family in _HEATING_FAMILIES:
        if fault.origin_raw == "8" and (texts := fault_texts.ORIGIN_8.get(code)):
            return (texts,)
        if texts := fault_texts.single_room(code):
            return (texts,)
    elif family is FaultFamily.ROOM_CONTROLLER:
        texts = fault_texts.ROOM_CONTROLLER.get(code)
        if texts is not None and display != RADIO_DISPLAY_CODE:
            if code in fault_texts.ROOM_CONTROLLER_WITHOUT_HINT:
                return (texts,)
            return (texts, fault_texts.INSTALLER_HINT)
    elif family is not None and (
        texts := _DISPLAY_CODE_SUMMARIES.get(family, {}).get(display)
    ):
        return (texts,)
    elif (
        family is FaultFamily.AIR_CONDITIONER
        and _whole_number(fault.pointt_class_raw) in fault_texts.WIFI_MODULE_CLASSES
    ):
        # L-37: classes 19 and 20 are a fault of the Wi-Fi module; a
        # refrigerant leak (by its display code, above) comes first.
        return (fault_texts.WIFI_MODULE,)
    return ()


# P01.7: an air conditioner names a refrigerant leak by its display code.
_AIR_CONDITIONER_SUMMARIES: Mapping[str, fault_texts.Texts] = dict.fromkeys(
    fault_texts.REFRIGERANT_LEAK_CODES, fault_texts.REFRIGERANT_LEAK
)


# P01.6: the summaries by display code of a water softener or water heater.
_DISPLAY_CODE_SUMMARIES: dict[FaultFamily, Mapping[str, fault_texts.Texts]] = {
    FaultFamily.WATER_SOFTENER: fault_texts.WATER_SOFTENER,
    FaultFamily.WATER_HEATER: fault_texts.WATER_HEATER,
    FaultFamily.AIR_CONDITIONER: _AIR_CONDITIONER_SUMMARIES,
}


def fault_severity_label(severity: FaultSeverity, language: str | None) -> str:
    """Return a localized display label while retaining stable enum values."""
    labels = _SEVERITY_LABELS[severity]
    return localize(language, labels["de"], labels["en"])


def no_active_faults_label(language: str | None) -> str:
    """Return the localized healthy-state label used in attributes."""
    return localize(language, "Keine aktiven Störungen", "No active faults")


def fault_store_key(entry_id: str, gateway_id: str) -> str:
    """The private fault baseline of one gateway, without its identifier."""
    gateway_digest = hashlib.sha256(gateway_id.encode()).hexdigest()[:16]
    return f"{DOMAIN}.faults.{entry_id}.{gateway_digest}"


async def async_remove_fault_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> None:
    """Delete the fault baseline of one gateway of a removed entry (STORE-5)."""
    await Store[dict[str, Any]](
        hass, FAULT_STORAGE_VERSION, fault_store_key(entry_id, gateway_id), private=True
    ).async_remove()


class FaultTracker:
    """Track active notifications without retaining raw cloud payloads."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        gateway_id: str,
        family: FaultFamily = FaultFamily.HOMECOM,
    ) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            FAULT_STORAGE_VERSION,
            fault_store_key(entry_id, gateway_id),
            private=True,
        )
        self._active: dict[str, ActiveFault] = {}
        self._absence_counts: Counter[str] = Counter()
        self._listeners: set[Callable[[FaultLifecycleEvent], None]] = set()
        self._event_observers: set[Callable[[FaultLifecycleEvent], None]] = set()
        self._state_listeners: set[Callable[[], None]] = set()
        self._pending_events: list[FaultLifecycleEvent] = []
        self._initialized = False
        self._supported_paths: set[str] = set()
        self._required_source_keys: set[str] = set()
        # Z2-H9: sources that have not answered yet and are read again.
        self._unanswered_source_keys: set[str] = set()
        self._unverified_restored: set[str] = set()
        # FAULT-2: source key -> (first of an unbroken run of 404 answers,
        # their number), and unverified fingerprint -> (first complete read
        # without it, number of such reads). Both are stored.
        self._sources_not_found: dict[str, tuple[datetime, int]] = {}
        self._unverified_unseen: dict[str, tuple[datetime, int]] = {}
        self._removed_sources = 0
        self._hass = hass
        self._entry_id = entry_id
        self._issue_id = (
            FAULT_SOURCE_ISSUE_PREFIX
            + entry_id
            + "_"
            + fault_store_key(entry_id, gateway_id).rsplit(".", 1)[-1]
        )
        self._has_valid_state = False
        # When the last complete read confirmed the state, and whether only
        # missing answers followed since: then that state stays shown within
        # ``state_limit`` (set by the coordinator). An explicit answer, invalid
        # entries or an ended source end it at once.
        self._confirmed_at: datetime | None = None
        self._hold = False
        self.state_limit: Callable[[datetime], timedelta | None] | None = None
        self._resource_results: dict[str, str] = {}
        self._last_successful_update: datetime | None = None
        self._last_parser_status = "not_run"
        self._parser_errors = 0
        self._save_schedule_failed = False
        # P42: the local error list as a second source of the same faults.
        self._local_attached = False
        self._local_valid = False
        self._local_faults: dict[str, ActiveFault] = {}
        self._local_absence: Counter[str] = Counter()
        self._local_last_reading: float | None = None
        # Monotonic seconds: a clock change never ends the local evidence.
        self._local_fresh_at: float | None = None
        self._local_max_age = LOCAL_FAULT_MAX_AGE.total_seconds()
        self._local_stale = False
        self._clock: Callable[[], float] = time.monotonic
        self._state_version = 0
        self._local_result = "not_attached"
        # The cloud's own entries of its latest read, by fingerprint (not
        # stored). With the local list's entries they decide whether a listed
        # entry is current or history (P01.2).
        self._cloud_faults: dict[str, ActiveFault] = {}
        # P49b: a plant view without any cloud. The local error list is the
        # only source: a current, complete list establishes the state and
        # confirms an absence alone. Set only by the local plant view.
        self.local_authority = False
        # Faults the local list has reported (restored or seen). Without a
        # cloud only these can be resolved by the list's silence: a fault only
        # the cloud knew stays pending instead of an invented all-clear.
        self._locally_known: set[str] = set()
        # P49b: the baseline was handed to the next source of the gateway;
        # this tracker no longer writes it.
        self._handed_over = False
        # The source attempt that took the baseline; only it may give it back,
        # never an older, overlapping attempt (review P49b).
        self._hand_over_owner: object | None = None
        # A1: the stored baseline was read (also when there was none).
        self._store_read = False
        # A1: when the baseline was handed over (monotonic seconds).
        self._handed_over_at: float | None = None
        # B3: the current local device error lists by path; extra
        # information only, never stored and never part of the lifecycle.
        self._device_errors: dict[str, tuple[DeviceError, ...]] = {}
        # B06: current fingerprint -> stored earlier fingerprint of a device
        # error incident stored by 0.9.0-alpha.3 or earlier. It keeps its
        # stored identity until it ends, so it is never announced again.
        self._aliases: dict[str, str] = {}
        # SYSTEM-08: the gateway is an RRC 2.0 room controller, by the same
        # resource evidence as ``rrc.profile_evidence``. Learnt from the
        # readings, kept once seen and stored with the baseline, so a restart
        # reads the display levels the same way from its first list.
        self.room_controller = family is FaultFamily.ROOM_CONTROLLER
        # The family by the gateway's device type (beta.7); a learnt room
        # controller takes precedence.
        self.family = family

    @property
    def reading_family(self) -> FaultFamily:
        """The family whose rules read this gateway's notifications."""
        return FaultFamily.ROOM_CONTROLLER if self.room_controller else self.family

    @property
    def device_errors(self) -> tuple[DeviceError, ...]:
        """Active entries of the current local device error lists (B3)."""
        return tuple(
            sorted(
                (
                    item
                    for entries in self._device_errors.values()
                    for item in entries
                    if item.state == "active"
                ),
                key=lambda item: (item.device, item.error_type),
            )
        )

    def process_device_errors(
        self, lists: Mapping[str, tuple[DeviceError, ...]]
    ) -> bool:
        """Replace the current local device error lists (B3).

        Shown next to the faults only: no fault appears or ends, nothing is
        announced or stored. True when the shown information changed.
        """
        current = dict(sorted(lists.items())[:MAX_DEVICE_ERROR_LISTS])
        if current == self._device_errors:
            return False
        self._device_errors = current
        self._notify_state_listeners()
        return True

    @property
    def active(self) -> tuple[ActiveFault, ...]:
        """Return active notifications in stable order (no history entries)."""
        return _ordered(item for item in self._active.values() if not item.history)

    @property
    def history(self) -> tuple[ActiveFault, ...]:
        """Listed history entries (P01.2), in stable order."""
        return _ordered(item for item in self._active.values() if item.history)

    @property
    def listed(self) -> tuple[ActiveFault, ...]:
        """Every listed notification: the active ones, then the history."""
        return self.active + self.history

    @property
    def active_faults(self) -> tuple[ActiveFault, ...]:
        """Return notifications that indicate an actionable system problem."""
        severities = {
            FaultSeverity.FAULT,
            FaultSeverity.CRITICAL,
            FaultSeverity.UNKNOWN,
        }
        return tuple(item for item in self.active if item.severity in severities)

    @property
    def has_supported_source(self) -> bool:
        """Return whether at least one current-fault resource is supported;
        a held state was confirmed by such a resource (also one a hand-over
        passed on, before this source read the resources itself)."""
        return bool(self._supported_active_paths()) or self.held

    @property
    def has_known_state(self) -> bool:
        """Keep known faults visible, but never infer health from unreadable data."""
        # The local list covers only part of the cloud's fault sources, so it
        # never stands in for an unreadable cloud read (P42), except in a view
        # without any cloud (P49b).
        return (
            bool(self.active_faults)
            or self._has_valid_state
            or self.held
            or (self.local_authority and self._local_current and self._local_valid)
        )

    @property
    def held(self) -> bool:
        """The last confirmed state is shown although no read confirmed it
        since: the requests only got no answer, within the validity limit.

        Nothing is resolved meanwhile; ``current_state_confirmed`` stays false.
        """
        until = self.held_until()
        return until is not None and datetime.now(UTC) <= until

    def held_until(self) -> datetime | None:
        """When a held state ends; None without one."""
        confirmed, limit_of = self._confirmed_at, self.state_limit
        if self._has_valid_state or not self._hold or confirmed is None:
            return None
        limit = limit_of(confirmed) if limit_of is not None else None
        if limit is None or datetime.now(UTC) < confirmed - _CLOCK_SKEW:
            return None
        return confirmed + limit

    @property
    def current_state_confirmed(self) -> bool:
        """Whether the last fault read fully confirmed the retained baseline.

        A fault the cloud no longer lists is still confirmed while a current
        local error list reports it (P42); one that no source reports any
        more is pending until its resolution.
        """
        local = self._local_current and self._local_valid
        if self.local_authority:
            # Without a cloud: every retained fault is in the current list.
            return local and set(self._active) <= set(self._local_faults)
        if not self._has_valid_state:
            return False
        return not any(
            count and not (local and fingerprint in self._local_faults)
            for fingerprint, count in self._absence_counts.items()
        )

    def async_add_state_listener(
        self, listener: Callable[[], None]
    ) -> Callable[[], None]:
        """Observe complete state updates without consuming lifecycle events."""
        self._state_listeners.add(listener)
        return lambda: self._state_listeners.discard(listener)

    def mark_unavailable(self, *, hold: bool = False) -> None:
        """Invalidate freshness without resolving any retained faults.

        ``hold``: the requests got no answer; the last confirmed state stays
        shown within its validity limit (``held``). Without it the evidence
        ends here (a stopped source).
        """
        if hold and self._holding_for_next_source():
            # P86: a cycle without an answer in the hand-over; the state
            # handed over stays shown until the taking source decides.
            return
        self._has_valid_state = False
        self._hold = self._hold and hold
        self._absence_counts.clear()
        self._notify_state_listeners()

    @property
    def state_version(self) -> int:
        """Changes with every state notification (for entity refreshes)."""
        return self._state_version

    def _notify_state_listeners(self) -> None:
        self._state_version += 1
        for listener in tuple(self._state_listeners):
            try:
                listener()
            except Exception as err:
                log_failure(
                    _LOGGER,
                    logging.ERROR,
                    "A fault-state observer could not update",
                    error=err,
                )

    @property
    def highest_severity(self) -> FaultSeverity | None:
        """Return the strongest currently active severity."""
        return max(
            (item.severity for item in self.active),
            key=_severity_rank,
            default=None,
        )

    async def async_load(self) -> None:
        """Restore the minimal active baseline used for restart deduplication."""
        try:
            data = await self._store.async_load()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The stored fault baseline could not be read",
                error=err,
            )
            return
        # Read (perhaps empty): a later first list is a real first baseline.
        self._store_read = True
        if not isinstance(data, dict):
            return
        if data.get("room_controller") is True:
            self.room_controller = True  # SYSTEM-08
        if not isinstance(data.get("active"), list):
            return
        restored: dict[str, ActiveFault] = {}
        for item in data["active"]:
            fault = _restore_fault(item)
            if fault is not None:
                restored[fault.fingerprint] = fault
        self._active = restored
        raw_keys = data.get("required_source_keys")
        if (
            isinstance(raw_keys, list)
            and raw_keys
            and all(
                isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key)
                for key in raw_keys
            )
        ):
            self._required_source_keys = set(raw_keys)
            pending = data.get("unverified_faults", [])
            self._unverified_restored = (
                {key for key in pending if isinstance(key, str) and key in restored}
                if isinstance(pending, list)
                else set(restored)
            )
        else:
            # Older stores lack source evidence. Reobserve those incidents before
            # permitting absence-based resolution; never invent an all-clear.
            self._unverified_restored = set(restored)
        self._sources_not_found = _restore_aging(
            data.get("sources_not_found"), self._required_source_keys
        )
        self._unverified_unseen = _restore_aging(
            data.get("unverified_unseen"), self._unverified_restored
        )
        local = data.get("local_faults")
        if isinstance(local, list) and all(isinstance(key, str) for key in local):
            # P42: the local list was attached before the restart. Its faults
            # stay until it confirms their absence (or stays silent for the
            # grace period), so a restart neither ends nor repeats them.
            self._local_attached = True  # grace starts with the first read
            self._local_faults = {
                key: restored[key] for key in local if key in restored
            }
            self._locally_known = set(self._local_faults)
            self._local_result = "restored"
        confirmed = self._hass.data.get(_HANDED, {}).pop(self._store.key, None)
        if confirmed is not None:
            # 0f Nr. 27 (K-4): the state of the source that handed over is
            # held within its validity (``held``) until this source's own
            # read decides; an explicit answer ends it as usual.
            self._confirmed_at, self._hold = confirmed, True
        self._initialized = True

    def async_add_listener(
        self, listener: Callable[[FaultLifecycleEvent], None]
    ) -> Callable[[], None]:
        """Subscribe to lifecycle transitions and drain setup-time events."""
        self._listeners.add(listener)
        pending = tuple(self._pending_events)
        self._pending_events.clear()
        for event in pending:
            self._notify_listener(listener, event)

        def remove_listener() -> None:
            self._listeners.discard(listener)

        return remove_listener

    async def async_flush(self) -> None:
        """Save incident identities before a dependent dismissal store is flushed."""
        if self._handed_over:
            return  # the next source owns the baseline (P49b)
        await self._store.async_save(self._serialize())

    async def async_close(self) -> None:
        """Finish pending baseline writes before another source replaces this one."""
        if self._initialized:
            await self.async_flush()

    async def async_hand_over(self, owner: object | None = None) -> None:
        """Save the baseline now and stop writing it (P49b).

        The next source of the same gateway loads it right after, so a later
        write of this tracker must never replace that source's baseline.
        ``owner`` is the taking source attempt; a newer attempt takes over
        the ownership of a baseline that is already handed over.
        """
        self._hand_over_owner = owner
        if self._handed_over:
            return
        if self._initialized:
            # 0f Nr. 27 (K-4): the state this view shows goes with the
            # baseline; the next source holds it within its validity until
            # its own read decides (the fault entities are added anew for it
            # and had no state until its first read of the faults).
            handed = self._hass.data.setdefault(_HANDED, {})
            handed.pop(self._store.key, None)
            confirmed = (
                self._confirmed_at if self._has_valid_state or self.held else None
            )
            if confirmed is not None:
                handed[self._store.key] = confirmed
            await self.async_flush()
        self._handed_over = True
        self._handed_over_at = self._clock()

    def discard(self) -> None:
        """A view that was never kept: it never writes the baseline (P49b)."""
        self._handed_over = True

    def _hand_over_pending(self) -> bool:
        """The baseline was handed over and the taking source has neither
        published nor given it back yet.

        P86: an owner that says whether it owns the baseline
        (``owns_baseline``) bounds the hold itself, however long its start
        takes (a cloud that fails or answers slowly); otherwise at most
        ``HAND_OVER_HOLD``, so a hand-over that is never ended cannot stop the
        view's fault display.
        """
        if not self._handed_over or self._handed_over_at is None:
            return False
        owns = getattr(self._hand_over_owner, "owns_baseline", None)
        if isinstance(owns, bool):
            return owns
        return self._clock() - self._handed_over_at <= HAND_OVER_HOLD.total_seconds()

    def _holding_for_next_source(self) -> bool:
        """The baseline was handed to a starting source (with an owner) that
        owns it: this tracker's display stays as it is (X152)."""
        return self._hand_over_owner is not None and self._hand_over_pending()

    @property
    def baseline_known(self) -> bool:
        """The stored baseline was read, or a cloud read set one (A1).

        Before that, a first local list must never become the baseline: it
        would replace the stored faults the local list does not report.
        """
        return self._store_read or self._initialized

    @property
    def local_list_current(self) -> bool:
        """A current, valid local error list takes part (P49b)."""
        return self._local_current and self._local_valid

    async def async_resume(self, owner: object | None = None) -> None:
        """The next source did not take over: write the baseline again and
        save it now, after that source's last write (P49b)."""
        if not self._handed_over or owner is not self._hand_over_owner:
            return  # not handed over, or a newer attempt holds it
        self._handed_over = False
        self._hand_over_owner = None
        if self._initialized:
            await self.async_flush()

    def async_add_event_observer(
        self, observer: Callable[[FaultLifecycleEvent], None]
    ) -> Callable[[], None]:
        """Observe future transitions without consuming the entity's event backlog."""
        self._event_observers.add(observer)
        return lambda: self._event_observers.discard(observer)

    def record_results(
        self,
        results: Iterable[BatchItemResult],
        *,
        observed_at: datetime | None = None,
        read_again: Container[str] | None = None,
        held: Collection[str] = (),
    ) -> None:
        """Record bounded capability outcomes without response bodies.

        ``read_again`` names the paths the cloud reads again (``None``: all
        of them, as in a cycle); only those keep a source without an answer
        waiting for one. ``held``: the paths described for the source (the
        whole read is judged as ``judged_refusals`` judges a run, X150): a
        404 of a fault source in a wave of these results is no answer while
        the tracker has a state to hold (RV-OA-LL round 19 (a), P4, P8); it
        stays held within its validity (``held``).
        """
        if self._holding_for_next_source():
            # P86: like the resources, the outcomes wait for the taking source
            # (a refused read never turns the handed-over state unknown).
            return
        now = observed_at or datetime.now(UTC)
        results = tuple(results)
        if self._has_valid_state or self.held:
            results = without_waves(results, held)[0]
        changed = self._learn_profile(
            (result.path, result.resource) for result in results
        )
        gone: set[str] = set()
        for result in results:
            if not is_fault_resource_path(result.path):
                continue
            active_source = is_active_fault_resource_path(result.path)
            if result.resource is None and active_source:
                self._absence_counts.clear()
                self._has_valid_state = False
                if not _no_answer(result):
                    self._hold = False
            if result.resource is not None:
                self._supported_paths.add(result.path)
                self._resource_results[result.path] = "success"
            elif result.status in (403, 404):
                # A previously readable source remains required for resolution.
                # Losing access is not evidence that its faults disappeared.
                self._resource_results[result.path] = str(result.status)
            elif result.status is not None:
                self._resource_results[result.path] = str(result.status)
            else:
                self._resource_results[result.path] = "error"
            if not active_source:
                continue
            key = _source_key(result.path)
            if _no_answer(result) and (read_again is None or result.path in read_again):
                # Z2-H9: no answer yet, and the cloud asks again: its list may
                # still report faults.
                self._unanswered_source_keys.add(key)
            else:
                self._unanswered_source_keys.discard(key)
            if result.resource is not None or not (
                result.status == 404
                or (result.status == 403 and _component_source(result.path))
            ):
                # FAULT-2: an answer, or any other error (5xx, timeout), ends
                # a run of 404 answers; only an unbroken run counts. X101: a
                # lasting 403 of a component's fault source (a heat source,
                # a device) counts like 404, so a source that stays forbidden
                # no longer keeps the fault state unknown for good; the
                # system's own lists never retire on a 403.
                changed |= self._end_not_found_run(result.path)
            elif key in self._required_source_keys:
                # Saved when the run starts; later reads only count.
                changed |= key not in self._sources_not_found
                if _advance_aging(
                    self._sources_not_found,
                    key,
                    now,
                    after=FAULT_SOURCE_GONE_AFTER,
                    reads=FAULT_SOURCE_GONE_READS,
                ):
                    gone.add(key)
        if gone:
            self._retire_sources(gone, "not_found")
        elif changed:
            self._schedule_save()

    def reconcile_discovery(
        self,
        resources: Mapping[str, Resource],
        *,
        observed_at: datetime | None = None,
    ) -> None:
        """Count required sources a fully answered discovery no longer finds.

        Call only when :func:`discovery_fully_answered` holds: then a source
        that is neither discovered nor a fault candidate of the discovered
        tree (for example the error list of a removed radio room device) is
        missing. Like a 404 answer it only counts towards the run of a gone
        source: it is retired once it has been missing for a day and at least
        twice, without an answer in between (FAULT-2).
        """
        now = observed_at or datetime.now(UTC)
        current = {
            _source_key(path)
            for path in (*resources, *fault_resource_candidates(resources))
            if is_active_fault_resource_path(path)
        }
        changed = self._learn_profile(resources.items())
        for path in resources:
            if is_active_fault_resource_path(path):
                # Discovered again: the source exists.
                changed |= self._end_not_found_run(path)
        gone: set[str] = set()
        for key in sorted(self._required_source_keys - current):
            changed |= key not in self._sources_not_found
            if _advance_aging(
                self._sources_not_found,
                key,
                now,
                after=FAULT_SOURCE_GONE_AFTER,
                reads=FAULT_SOURCE_GONE_READS,
            ):
                gone.add(key)
        if gone:
            self._retire_sources(gone, "not_discovered")
        elif changed:
            self._schedule_save()

    def _learn_profile(self, readings: Iterable[tuple[str, Resource | None]]) -> bool:
        """SYSTEM-08: note a room controller in these readings; True if new."""
        if self.room_controller:
            return False
        evidence = {
            path: resource
            for path, resource in readings
            if resource is not None
            and path.startswith(("/gateway/", "/zones/"))
            and (
                path in (rrc.PRODUCT_TYPE_PATH, rrc.ZONE_LIST)
                or rrc.ZONE.match(path) is not None
            )
        }
        if not evidence or not rrc.profile_evidence(None, evidence):
            return False
        self.room_controller = True
        return True

    def _end_not_found_run(self, path: str) -> bool:
        """The run of 404 answers of a source ends. True if it had one."""
        return self._sources_not_found.pop(_source_key(path), None) is not None

    def _retire_sources(self, keys: set[str], reason: str) -> None:
        """Stop requiring sources that are gone, and say so (FAULT-2).

        Faults only these sources reported then end like any other fault,
        after two complete reads of the remaining sources. The repair notice
        makes sure this never happens silently.
        """
        self._required_source_keys -= keys
        self._unanswered_source_keys -= keys
        for key in keys:
            self._sources_not_found.pop(key, None)
        self._removed_sources += len(keys)
        _LOGGER.warning(
            "%d fault source(s) of this system no longer exist (%s); faults "
            "that only they reported end after the next complete reads",
            len(keys),
            reason,
        )
        try:
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                self._issue_id,
                # The entry named here removes the note with itself.
                data={"entry_id": self._entry_id},
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="fault_source_removed",
                translation_placeholders={"count": str(self._removed_sources)},
            )
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The notice about a removed fault source failed",
                error=err,
            )
        self._schedule_save()
        self._notify_state_listeners()

    def record_unread_sources(self, paths: Iterable[str], *, read_again: bool) -> None:
        """Fault sources whose request failed as a whole (Z2-H9).

        Those the cloud reads again may still report faults; those it gives
        up on no longer count as waiting for an answer.
        """
        keys = {
            _source_key(path) for path in paths if is_active_fault_resource_path(path)
        }
        if read_again:
            self._unanswered_source_keys |= keys
        else:
            self._unanswered_source_keys -= keys

    def record_deferred_paths(self, paths: Iterable[str]) -> None:
        """Do not retain an all-clear when active sources could not be polled."""
        if self._holding_for_next_source():
            return  # P86: the handed-over state stays shown unchanged
        for path in paths:
            if is_active_fault_resource_path(path):
                self._absence_counts.clear()
                self._has_valid_state = False
                self._resource_results[path] = "deferred"

    def process_resources(
        self,
        resources: Mapping[str, Resource],
        *,
        successful_paths: set[str] | None = None,
        observed_at: datetime | None = None,
    ) -> tuple[FaultLifecycleEvent, ...]:
        """Apply one cycle, requiring complete success before resolving faults."""
        if self._holding_for_next_source():
            # X152: an iCom system read in full handed its baseline to its
            # cloud switched on again: its faults stay unchanged until that
            # source publishes or gives it back, so none is announced twice.
            return ()
        now = observed_at or datetime.now(UTC)
        self._expire_local()
        previous_sources = set(self._required_source_keys)
        previous_unverified = set(self._unverified_restored)
        # Saved when a run starts or ends, not for every counted read.
        previous_aging = self._aging_marks()
        successful = set(resources) if successful_paths is None else successful_paths
        for path in successful:
            if is_fault_resource_path(path):
                self._supported_paths.add(path)
                self._resource_results[path] = "success"
                if is_active_fault_resource_path(path):
                    self._end_not_found_run(path)

        parsed_faults: dict[str, ActiveFault] = {}
        invalid_entries = 0
        parsed_resources = 0
        seen: list[tuple[ActiveFault, str | None]] = []
        retired: set[str] = set()
        for path, resource in resources.items():
            if path not in successful or not is_active_fault_resource_path(path):
                continue
            parsed_resources += 1
            self._required_source_keys.add(_source_key(path))
            parsed = parse_fault_resource(
                resource, observed_at=now, family=self.reading_family
            )
            invalid_entries += parsed.invalid_entries
            earlier = dict(parsed.legacy_fingerprints)
            seen.extend(
                (fault, earlier.get(fault.fingerprint)) for fault in parsed.faults
            )
            retired.update(parsed.retired_fingerprints)
        migrated, new_aliases = self._apply_aliases(seen)
        for fault in migrated:
            self._unverified_restored.discard(fault.fingerprint)
            existing = parsed_faults.get(fault.fingerprint)
            parsed_faults[fault.fingerprint] = (
                fault if existing is None else _merge_faults(existing, fault)
            )
        for fingerprint in retired - set(parsed_faults):
            # B06: a stored device error row that is no fault any more was
            # seen; its absence is real, so it may end like any other fault.
            stored = self._active.get(fingerprint)
            if stored is not None and stored.component_type == "device":
                self._unverified_restored.discard(fingerprint)

        self._parser_errors += invalid_entries
        if parsed_resources:
            # Unrelated polling groups are not a new parser observation.
            self._last_parser_status = (
                "partial" if invalid_entries else "ok" if parsed_faults else "empty"
            )
            self._last_successful_update = now

        sources_complete = (
            bool(self._required_source_keys)
            and self._required_source_keys.issubset(
                _source_key(path)
                for path in resources
                if path in successful and is_active_fault_resource_path(path)
            )
            and not invalid_entries
        )
        if sources_complete:
            self._age_unverified(now)
        self._unverified_unseen = {
            fingerprint: aging
            for fingerprint, aging in self._unverified_unseen.items()
            if fingerprint in self._unverified_restored
        }
        complete = sources_complete and not self._unverified_restored
        if parsed_resources:
            self._has_valid_state = complete
            if complete:
                self._confirmed_at, self._hold = now, True
            else:
                self._absence_counts.clear()
                if invalid_entries:
                    self._hold = False
            # A partial read keeps what the missing sources reported last.
            self._cloud_faults = (
                dict(parsed_faults)
                if sources_complete
                else {**self._cloud_faults, **parsed_faults}
            )

        if not self._initialized:
            self._active = parsed_faults
            self._initialized = True
            self._schedule_save()
            self._notify_state_listeners()
            return ()

        events: list[FaultLifecycleEvent] = []
        changed = (
            previous_sources != self._required_source_keys
            or previous_unverified != self._unverified_restored
            or previous_aging != self._aging_marks()
            or self._save_schedule_failed
            or new_aliases  # store the corrected name of a migrated incident
        )
        for fingerprint, fault in parsed_faults.items():
            self._absence_counts.pop(fingerprint, None)
            event, listed = self._apply_sighting(fault, now, local=False)
            if event is not None:
                events.append(event)
            changed = changed or listed

        if complete:
            for fingerprint in set(self._active) - set(parsed_faults):
                self._absence_counts[fingerprint] = min(
                    self._absence_counts[fingerprint] + 1,
                    FAULT_RESOLUTION_CONFIRMATIONS,
                )
                if self._absence_counts[fingerprint] < FAULT_RESOLUTION_CONFIRMATIONS:
                    continue
                if not self._local_confirms_absence(fingerprint):
                    continue  # the local error list has not confirmed it (P42)
                fault = self._active.pop(fingerprint)
                self._absence_counts.pop(fingerprint, None)
                self._local_absence.pop(fingerprint, None)
                if not fault.history:  # a history entry ended before
                    events.append(
                        FaultLifecycleEvent(FaultEventType.RESOLVED, fault, now)
                    )
                changed = True

        if changed:
            self._schedule_save()
        for event in events:
            self._emit(event)
        self._notify_state_listeners()
        return tuple(events)

    def _age_unverified(self, now: datetime) -> None:
        """Count a complete read that did not report a restored fault (FAULT-2).

        A fault restored without source evidence is held until a source
        reports it again. One that no required source reports for a day of
        complete reads (for example one fixed while Home Assistant was off)
        takes part in the normal two-read resolution again.
        """
        for fingerprint in sorted(self._unverified_restored):
            if _advance_aging(
                self._unverified_unseen,
                fingerprint,
                now,
                after=FAULT_UNVERIFIED_AFTER,
                reads=FAULT_UNVERIFIED_READS,
            ):
                self._unverified_restored.discard(fingerprint)
                _LOGGER.info(
                    "A restored fault was not reported by any fault source for "
                    "a day; it ends after the next complete reads"
                )

    def _aging_marks(self) -> tuple[dict[str, datetime], dict[str, datetime]]:
        return (
            {key: since for key, (since, _) in self._sources_not_found.items()},
            {key: since for key, (since, _) in self._unverified_unseen.items()},
        )

    def _apply_aliases(
        self, seen: Iterable[tuple[ActiveFault, str | None]]
    ) -> tuple[list[ActiveFault], bool]:
        """Give device errors of stored incidents their stored identity (B06).

        Up to 0.9.0-alpha.3 a device error row was fingerprinted by its
        occurrence ID alone. A stored incident that is still reported keeps
        that fingerprint until it ends, so neither its event nor its
        notification repeats. Each stored incident is taken by one row only;
        a second device that shared it before is a fault of its own.
        """
        self._aliases = {
            current: stored
            for current, stored in self._aliases.items()
            if stored in self._active
        }
        items = sorted(
            seen, key=lambda item: (item[0].source_resources, item[0].fingerprint)
        )
        claimed = {fault.fingerprint for fault, _ in items}
        claimed.update(self._aliases.values())
        added = False
        result: list[ActiveFault] = []
        for fault, earlier in items:
            alias = self._aliases.get(fault.fingerprint)
            if (
                alias is None
                and earlier is not None
                and fault.fingerprint not in self._active
                and earlier not in claimed
                and (stored := self._active.get(earlier)) is not None
                and stored.component_type == "device"
            ):
                alias = self._aliases[fault.fingerprint] = earlier
                claimed.add(earlier)
                added = True
            result.append(fault if alias is None else replace(fault, fingerprint=alias))
        return result, added

    # ------------------------------------------------- P42: local error list

    @property
    def _local_current(self) -> bool:
        """The local list takes part: attached and not silent for too long."""
        return self._local_attached and not self._local_stale

    def _expire_local(self) -> None:
        """A local list without a new reading for too long stops blocking."""
        if not self._local_current:
            return
        now = self._clock()
        if self._local_fresh_at is None:
            self._local_fresh_at = now  # after a restart: the grace period starts
            return
        if now - self._local_fresh_at > self._local_max_age:
            self._local_stale = True
            self._local_valid = False
            self._local_absence.clear()
            self._local_result = "stale"
            self._schedule_save()  # a restart must not attach it again
            self._notify_state_listeners()

    def _local_confirms_absence(self, fingerprint: str) -> bool:
        return not self._local_current or (
            self._local_valid
            and fingerprint not in self._local_faults
            and self._local_absence[fingerprint] >= FAULT_RESOLUTION_CONFIRMATIONS
        )

    @property
    def _cloud_lists_faults(self) -> bool:
        """The cloud takes part with a fault source of its own.

        Not without a cloud (P49b), and not while the cloud has no fault
        source: it never answered one (refused, not found or not offered), or
        its sources are gone (FAULT-2). Then the local list is the only source
        of its faults and decides alone, as without a cloud. A list that got
        no answer yet (a server error, a limit, no answer in time, signing in
        due) and is read again still counts: it may report the faults, and
        the local list alone must not end one that it lists (Z2-H9).
        """
        return not self.local_authority and bool(
            self._required_source_keys or self._unanswered_source_keys
        )

    def _cloud_confirms_absence(self, fingerprint: str) -> bool:
        if not self._cloud_lists_faults:
            # No cloud fault source takes part (P49b): the list decides only
            # what it knows.
            return fingerprint in self._locally_known
        return (
            self._has_valid_state
            and self._absence_counts[fingerprint] >= FAULT_RESOLUTION_CONFIRMATIONS
        )

    def process_local(
        self,
        resource: Resource | None,
        *,
        reading: float | None,
        ready: bool,
        interval: float | None = None,
        observed_at: datetime | None = None,
    ) -> tuple[FaultLifecycleEvent, ...]:
        """Apply the local error list as a second source of the same faults.

        Only a new, current and complete local reading counts. A missing,
        late or unreadable answer never resolves anything, and a fault is
        resolved only when every taking-part source confirms its absence.
        ``resource`` is ``None`` while the access is ready but has no new list
        (for example a late reading after a timeout): no new evidence, so
        nothing changes. ``ready`` false suspends the local evidence.
        ``interval`` is the local list's query interval in seconds.
        """
        now = observed_at or datetime.now(UTC)
        initializing = False
        if not self._initialized:
            if not (self.local_authority and resource is not None and ready):
                return ()  # the stored baseline is not loaded yet
            # P49b: no stored baseline and no cloud. Like a first cloud read,
            # the first complete list is the baseline, without events.
            initializing = True
        if self._handed_over and (
            self._handed_over_at is None or self._hand_over_pending()
        ):
            # The next source of the gateway holds the baseline: this view
            # keeps showing it unchanged until that source publishes or gives
            # it back, so no fault is announced by both (A1). Bounded by the
            # hand-over (P86), so one that is never ended cannot stop the
            # view's fault display.
            self._expire_local()
            return ()
        was_current = self._local_current
        if resource is not None and ready:
            # Attached once it delivered a list; a gateway without one never
            # blocks the cloud's resolution.
            self._local_attached = True
        if not self._local_attached:
            return ()
        self._expire_local()
        if not ready:
            # No evidence while not ready, but the confirmations of earlier new
            # readings stay: brief pauses between readings never block forever.
            if self._local_valid:
                self._local_valid = False
                self._local_result = "no_answer"
                self._notify_state_listeners()
            return ()
        if resource is None:
            return ()  # ready, but no new list: keep the current evidence
        if reading is not None and reading == self._local_last_reading:
            return ()  # the same reading again: no new evidence
        self._local_last_reading = reading
        self._local_fresh_at = self._clock()
        self._local_stale = False
        self._local_max_age = max(
            LOCAL_FAULT_MAX_AGE.total_seconds(),
            LOCAL_FAULT_MISSED_READINGS * (interval or 0),
        )
        parsed = parse_fault_resource(
            resource, observed_at=now, family=self.reading_family
        )
        faults: dict[str, ActiveFault] = {}
        for fault in parsed.faults:
            existing = faults.get(fault.fingerprint)
            faults[fault.fingerprint] = (
                fault if existing is None else _merge_faults(existing, fault)
            )
        if initializing and parsed.invalid_entries:
            return ()  # only a complete first list becomes the baseline
        self._locally_known.update(faults)
        if initializing:
            self._active = dict(faults)
            self._local_faults = faults
            self._local_valid = not parsed.invalid_entries
            self._local_result = "partial" if parsed.invalid_entries else "success"
            self._initialized = True
            self._schedule_save()
            self._notify_state_listeners()
            return ()
        before = self._local_signature()
        # A changed local set is saved, so a restart knows which faults it held.
        # Also after attaching or returning from silence, which the store
        # does not know yet.
        changed = not was_current or set(faults) != set(self._local_faults)
        self._local_faults = faults
        self._local_valid = not parsed.invalid_entries
        self._local_result = "partial" if parsed.invalid_entries else "success"
        events: list[FaultLifecycleEvent] = []
        for fingerprint, fault in faults.items():
            self._local_absence.pop(fingerprint, None)
            if fingerprint in self._unverified_restored:
                # Seen again after a restart: verified, like a cloud sighting.
                self._unverified_restored.discard(fingerprint)
                changed = True
            event, listed = self._apply_sighting(fault, now, local=True)
            if event is not None:
                events.append(event)
            changed = changed or listed
        if self._local_valid:
            for fingerprint in set(self._active) - set(faults):
                self._local_absence[fingerprint] = min(
                    self._local_absence[fingerprint] + 1,
                    FAULT_RESOLUTION_CONFIRMATIONS,
                )
                if self._local_absence[
                    fingerprint
                ] < FAULT_RESOLUTION_CONFIRMATIONS or not (
                    self._cloud_confirms_absence(fingerprint)
                ):
                    continue
                fault = self._active.pop(fingerprint)
                self._absence_counts.pop(fingerprint, None)
                self._local_absence.pop(fingerprint, None)
                if not fault.history:  # a history entry ended before
                    events.append(
                        FaultLifecycleEvent(FaultEventType.RESOLVED, fault, now)
                    )
                changed = True
        else:
            self._local_absence.clear()
        if changed:
            self._schedule_save()
        for event in events:
            self._emit(event)
        if events or changed or self._local_signature() != before:
            # Only a real change refreshes the entities, not every reading.
            self._notify_state_listeners()
        return tuple(events)

    def _apply_sighting(
        self, fault: ActiveFault, now: datetime, *, local: bool
    ) -> tuple[FaultLifecycleEvent | None, bool]:
        """Record one source's entry of a fault, from the cloud or the local list.

        The other taking-part source's latest entry of the same fault is
        merged in, so both sources give the same result whichever reads
        last: an entry is current while any source reports it as current
        (P01.2), and a fault reported by both never alternates. Returns the
        lifecycle event (a new current entry appears, a current entry that
        became history is resolved, a history entry that is current again
        appears again; a first history entry never appears) and whether the
        listing changed.
        """
        fingerprint = fault.fingerprint
        if local:
            other = (
                self._cloud_faults.get(fingerprint)
                if self._cloud_lists_faults
                else None
            )
            seen = fault if other is None else _merge_faults(other, fault)
        else:
            other = self._local_faults.get(fingerprint) if self._local_current else None
            seen = fault if other is None else _merge_faults(fault, other)
        previous = self._active.get(fingerprint)
        if previous is None:
            self._active[fingerprint] = seen
            if seen.history:  # a first history entry never appears
                return None, True
            return FaultLifecycleEvent(FaultEventType.APPEARED, seen, now), True
        if (
            local
            and other is None
            and seen.history
            and not previous.history
            and self._cloud_lists_faults
            and not self._has_valid_state
        ):
            # The cloud has an error list of its own but has neither reported
            # this fault nor confirmed its state (after a restart, or while it
            # does not answer): like a missing entry, the local list alone
            # never ends a current fault here.
            seen = replace(seen, history=False)
        if previous.history and not seen.history:
            # A history entry that is current again is a new incident: its
            # times are those of the new entry, not of the one that ended.
            current = self._active[fingerprint] = replace(
                seen, first_seen_at=now, last_seen_at=fault.last_seen_at
            )
            return FaultLifecycleEvent(FaultEventType.APPEARED, current, now), True
        current = self._active[fingerprint] = replace(
            seen,
            first_seen_at=previous.first_seen_at,
            last_seen_at=fault.last_seen_at,
            occurred_at=previous.occurred_at or seen.occurred_at,
            time_source=(
                previous.time_source
                if previous.occurred_at is not None
                else seen.time_source
            ),
            source_resources=tuple(
                sorted(set(previous.source_resources) | set(seen.source_resources))
            ),
        )
        if current.history == previous.history:
            return None, False
        # P01.2: a current entry that became history has ended.
        return FaultLifecycleEvent(FaultEventType.RESOLVED, current, now), True

    def _local_signature(self) -> tuple[object, ...]:
        return (
            self._local_valid,
            self._local_result,
            frozenset(self._local_absence.items()),
        )

    def detach_local(self) -> None:
        """The local access is gone: the cloud decides alone again."""
        if not self._local_attached:
            return
        self._local_attached = self._local_valid = False
        self._local_faults = {}
        self._local_absence.clear()
        self._local_last_reading = None
        self._local_fresh_at = None
        self._local_stale = False
        self._local_result = "not_attached"
        self._schedule_save()
        self._notify_state_listeners()

    def diagnostics(self) -> dict[str, object]:
        """Return fault state without identifiers or unknown payloads."""
        severity_counts = Counter(item.severity.value for item in self.active)
        codes = sorted({item.code for item in self.active if item.code is not None})
        return {
            "supported": self.has_supported_source,
            "supported_resources": tuple(sorted(self._supported_paths)),
            "resource_results": dict(sorted(self._resource_results.items())),
            "active_notifications": len(self.active),
            "active_faults": len(self.active_faults),
            "severity_counts": dict(sorted(severity_counts.items())),
            # SYSTEM-08, P01.2: listed, but below the user's display level.
            "below_user_display_level": self._below_user_display_level,
            # P01.2: listed history entries.
            "history": len(self.history),
            "codes": tuple(codes[:MAX_FAULT_ATTRIBUTES]),
            "codes_truncated": len(codes) > MAX_FAULT_ATTRIBUTES,
            "last_successful_update": (
                self._last_successful_update.isoformat()
                if self._last_successful_update
                else None
            ),
            # The last confirmed state shown while reads get no answer.
            "state_held": self.held,
            "parser_status": self._last_parser_status,
            "parser_errors": self._parser_errors,
            "local_error_list": self._local_result,
            "local_faults": len(self._local_faults),
            # FAULT-2: counts only, never the hashed source keys.
            "fault_sources": {
                "required": len(self._required_source_keys),
                "not_found": len(self._sources_not_found),
                "removed": self._removed_sources,
                "unverified_faults": len(self._unverified_restored),
            },
            # B3: counts only, never device slots or error types.
            "device_errors": {
                "lists": len(self._device_errors),
                **{
                    state: sum(
                        item.state == state
                        for entries in self._device_errors.values()
                        for item in entries
                    )
                    for state in ("active", "inactive", "other")
                },
            },
        }

    @property
    def _below_user_display_level(self) -> int:
        return sum(
            _whole_number(item.display_level_raw) in _HIDDEN_DISPLAY_LEVELS
            for item in self.active
        )

    def _supported_active_paths(self) -> set[str]:
        return {
            path
            for path in self._supported_paths
            if is_active_fault_resource_path(path)
        }

    def _emit(self, event: FaultLifecycleEvent) -> None:
        for observer in tuple(self._event_observers):
            self._notify_listener(observer, event)
        if not self._listeners:
            self._pending_events.append(event)
            self._pending_events = self._pending_events[-50:]
            return
        for listener in tuple(self._listeners):
            self._notify_listener(listener, event)

    @staticmethod
    def _notify_listener(
        listener: Callable[[FaultLifecycleEvent], None], event: FaultLifecycleEvent
    ) -> None:
        try:
            listener(event)
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.ERROR,
                "Fault lifecycle listener failed for transition %s",
                event.event_type.value,
                error=err,
            )

    def _schedule_save(self) -> None:
        if self._handed_over:
            return
        try:
            self._store.async_delay_save(self._serialize, FAULT_STORAGE_SAVE_DELAY)
        except Exception as err:
            if not self._save_schedule_failed:
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "The fault baseline could not be queued for storage",
                    error=err,
                )
            self._save_schedule_failed = True
        else:
            self._save_schedule_failed = False

    def _serialize(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            # Every listed entry, the history entries included (P01.2).
            "active": [_serialize_fault(item) for item in self.listed],
            "required_source_keys": sorted(self._required_source_keys),
            "unverified_faults": sorted(self._unverified_restored),
            "sources_not_found": _serialize_aging(self._sources_not_found),
            "unverified_unseen": _serialize_aging(self._unverified_unseen),
        }
        if self._local_current:
            # Which faults the local list reported (P42), for a restart.
            data["local_faults"] = sorted(set(self._local_faults) & set(self._active))
        if self.room_controller:
            data["room_controller"] = True  # SYSTEM-08
        return data


def _no_answer(result: BatchItemResult) -> bool:
    """No answer for the source itself: a server error, a timeout, no answer in
    time (408, 499, like a gateway timeout) or a limit.

    A client error or invalid data is an answer: it ends a held state.
    """
    status = result.status
    if status is not None:
        return status in (401, 429) or no_answer_in_time(status) or 500 <= status <= 599
    error = result.error
    return not isinstance(error, ProtocolError) or isinstance(error, ResourceOmitted)


def _source_key(path: str) -> str:
    """Persist source identity without storing device identifiers or raw paths."""
    return hashlib.sha256(path.encode()).hexdigest()


def _advance_aging(
    table: dict[str, tuple[datetime, int]],
    key: str,
    now: datetime,
    *,
    after: timedelta,
    reads: int,
) -> bool:
    """Count one more piece of evidence; True once it lasted long enough.

    A clock that went back starts the run again, so a run begun at a wrong
    time far ahead cannot hold until that time comes round.
    """
    since, count = table.get(key, (now, 0))
    if now < since:
        since, count = now, 0
    count = min(count + 1, reads)
    table[key] = (since, count)
    return count >= reads and now - since >= after


def _serialize_aging(table: Mapping[str, tuple[datetime, int]]) -> dict[str, Any]:
    return {
        key: [since.isoformat(), count] for key, (since, count) in sorted(table.items())
    }


def _restore_aging(value: object, allowed: set[str]) -> dict[str, tuple[datetime, int]]:
    """Restore a stored run for known keys only; anything else starts anew."""
    if not isinstance(value, dict):
        return {}
    restored: dict[str, tuple[datetime, int]] = {}
    for key, item in value.items():
        if (
            key not in allowed
            or not isinstance(item, list)
            or len(item) != 2
            or not isinstance(item[0], str)
            or not isinstance(item[1], int)
            or isinstance(item[1], bool)
            or item[1] < 1
        ):
            continue
        try:
            since = datetime.fromisoformat(item[0])
        except ValueError:
            continue
        if since.tzinfo is None:
            continue
        restored[key] = (since, item[1])
    return restored


def _parse_fault_item(
    path: str,
    data: Mapping[str, JsonValue],
    now: datetime,
    family: FaultFamily = FaultFamily.HOMECOM,
) -> ActiveFault | None:
    code = _token(data.get("ccd", data.get("code", data.get("value"))))
    subcode = _token(data.get("dcd", data.get("subcode")))
    occurrence_id = _token(data.get("occurrenceId", data.get("occurrence_id")))
    class_raw = _token(data.get("fc", data.get("errorType", data.get("cat"))))
    origin = _token(data.get("orig", data.get("origin")))
    display_level = _token(data.get("dlv", data.get("displayLevel")))
    pointt_class, severity, class_unknown = _classify_notification(
        class_raw, display_level, family=family
    )
    if code == fault_texts.SAFETY_CODE or (
        family is FaultFamily.AIR_CONDITIONER
        and fault_texts.display_code(subcode) in fault_texts.REFRIGERANT_LEAK_CODES
    ):
        # P01.3: always critical, whatever its class or gateway says; P01.7:
        # so is a refrigerant leak an air conditioner reports.
        pointt_class, severity, class_unknown = "fatal", FaultSeverity.CRITICAL, False
    elif family in _HEATING_FAMILIES and fault_texts.single_room(code) is not None:
        # U-04: single-room control reports warnings, whatever their class.
        severity = FaultSeverity.WARNING
    elif family is FaultFamily.HOMECOM and fault_texts.single_room_range(code):
        # S-32: on a K30/K40 the codes between the groups as well.
        severity = FaultSeverity.WARNING
    component_type, component_id = _component_from_path(path)
    occurred_at = _parse_timestamp(data.get("t"), now)
    time_source = (
        FaultTimeSource.CLOUD
        if occurred_at is not None
        else FaultTimeSource.HOME_ASSISTANT_OBSERVED
    )
    if not any((code, subcode, occurrence_id, class_raw)):
        return None
    history, unknown_act = _activity(data, family)
    return ActiveFault(
        fingerprint=_fingerprint(
            _identity(
                code,
                subcode,
                occurrence_id,
                component_type,
                component_id,
                origin,
                class_raw,
            )
        ),
        code=code,
        subcode=subcode,
        severity=severity,
        pointt_class=pointt_class,
        pointt_class_raw=class_raw,
        component_type=component_type,
        component_id=component_id,
        origin_raw=origin,
        display_level_raw=display_level,
        occurrence_id=occurrence_id,
        occurred_at=occurred_at,
        first_seen_at=now,
        last_seen_at=now,
        time_source=time_source,
        source_resources=(path,),
        family=family,
        class_unknown=class_unknown,
        history=history,
        unknown_act=unknown_act,
    )


def _activity(
    data: Mapping[str, JsonValue], family: FaultFamily
) -> tuple[bool, str | None]:
    """Whether an entry is history, and an unknown `act` flag (P01.2).

    A room controller has no history: its flag is ignored. Without a flag,
    and with "A", an entry is current. "H" is history everywhere else. Any
    other flag is history on an iCom gateway and stays current, marked with
    the flag, on every other gateway (U-03).
    """
    if family is FaultFamily.ROOM_CONTROLLER or "act" not in data:
        return False, None
    raw = data["act"]
    if raw is None:
        return False, None
    flag = raw.strip() if isinstance(raw, str) else None
    if flag == _ACTIVE_FLAG:
        return False, None
    if flag == _HISTORY_FLAG or family is FaultFamily.ICOM:
        return True, None
    token = (
        _token(raw)
        if isinstance(raw, str | int | float) and not isinstance(raw, bool)
        else None
    )
    return False, token if token is not None and _FLAG_TOKEN.fullmatch(token) else (
        "other"
    )


def _identity(
    code: str | None,
    subcode: str | None,
    occurrence_id: str | None,
    component_type: str | None,
    component_id: str | None,
    origin: str | None,
    class_raw: str | None,
) -> str:
    # A vendor occurrence ID is the strongest available identity and remains
    # stable when the same incident is reported by more than one resource.
    # Without it, retain the component fields to avoid collapsing two real,
    # simultaneous faults that happen to share a manufacturer code.
    if occurrence_id is not None:
        return f"occurrence|{occurrence_id}"
    return "|".join(
        (
            code or "",
            subcode or "",
            component_type or "",
            component_id or "",
            origin or "",
            class_raw or "",
        )
    )


def _fingerprint(identity: str) -> str:
    return hashlib.sha256(identity.encode()).hexdigest()[:24]


def _binary_device_error(allowed: object) -> bool:
    """Whether a device error row allows only ``active`` and ``inactive``.

    Rows without ``allowedValues`` (an older shape) are not restricted.
    """
    if allowed is None:
        return True
    return (
        isinstance(allowed, list)
        and all(isinstance(item, str) for item in allowed)
        and {item.strip().casefold() for item in allowed} == _DEVICE_ERROR_STATES
    )


def _is_active_device_error(data: Mapping[str, JsonValue]) -> bool:
    """A device error row that reports an active error (B06).

    The documented rows (``errorType``, ``occurrenceId``, ``value``,
    ``allowedValues``) report each error type as ``active`` or ``inactive``;
    only an active row of such a two-state error is a fault. Other states,
    such as a valve status, describe no error.
    """
    value = data.get("value")
    return (
        isinstance(value, str)
        and value.strip().casefold() == "active"
        and _binary_device_error(data.get("allowedValues"))
    )


def _parse_device_error(
    path: str, data: Mapping[str, JsonValue], now: datetime
) -> ActiveFault | None:
    """One active device error row as a fault (B06), or None when unnamed.

    The error is named by ``errorType`` (``type`` in an older shape). Its
    identity is the device, the error type and the occurrence ID, because the
    occurrence ID alone is the same for one error type on every device.
    """
    code = _token(data.get("errorType")) or _token(data.get("type"))
    if code is None:
        return None
    raw_occurrence = data.get("occurrenceId", data.get("occurrence_id"))
    if isinstance(raw_occurrence, float) and raw_occurrence.is_integer():
        raw_occurrence = int(raw_occurrence)
    occurrence_id = _token(raw_occurrence)
    class_raw = _token(data.get("fc", data.get("cat")))
    pointt_class, severity = _classify(class_raw)
    component_type, component_id = _component_from_path(path)
    occurred_at = _parse_timestamp(data.get("t"), now)
    identity = "|".join(("device-error", component_id or "", code, occurrence_id or ""))
    return ActiveFault(
        fingerprint=_fingerprint(identity),
        code=code,
        subcode=None,
        severity=severity,
        pointt_class=pointt_class,
        pointt_class_raw=class_raw,
        component_type=component_type,
        component_id=component_id,
        origin_raw=None,
        display_level_raw=None,
        occurrence_id=occurrence_id,
        occurred_at=occurred_at,
        first_seen_at=now,
        last_seen_at=now,
        time_source=(
            FaultTimeSource.CLOUD
            if occurred_at is not None
            else FaultTimeSource.HOME_ASSISTANT_OBSERVED
        ),
        source_resources=(path,),
    )


def _legacy_device_fingerprint(path: str, data: Mapping[str, JsonValue]) -> str | None:
    """The fingerprint a device error row had up to 0.9.0-alpha.3 (B06).

    None when that version did not count the row as a fault either. Only used
    to keep the identity of incidents that are already stored.
    """
    value = data.get("value")
    if _is_explicitly_inactive(data) or (
        isinstance(value, str) and value.strip().casefold() == "inactive"
    ):
        return None
    code = _token(data.get("ccd", data.get("code", value)))
    if code is not None and code.casefold() == "active":
        code = _token(data.get("type")) or code
    subcode = _token(data.get("dcd", data.get("subcode")))
    occurrence_id = _token(data.get("occurrenceId", data.get("occurrence_id")))
    class_raw = _token(data.get("fc", data.get("errorType", data.get("cat"))))
    if not any((code, subcode, occurrence_id, class_raw)):
        return None
    component_type, component_id = _component_from_path(path)
    origin = _token(data.get("orig", data.get("origin")))
    return _fingerprint(
        _identity(
            code,
            subcode,
            occurrence_id,
            component_type,
            component_id,
            origin,
            class_raw,
        )
    )


def _is_explicitly_inactive(data: Mapping[str, JsonValue]) -> bool:
    """Recognize only unambiguous inactive markers from known wire variants."""
    for key in ("active", "isActive"):
        value = data.get(key)
        if value is False or value == 0:
            return True
        if isinstance(value, str) and value.strip().casefold() in {
            "false",
            "inactive",
            "no",
            "off",
            "resolved",
            "0",
        }:
            return True
    for key in ("resolved", "cleared"):
        value = data.get(key)
        if value is True or value == 1:
            return True
        if isinstance(value, str) and value.strip().casefold() in {
            "true",
            "yes",
            "on",
            "1",
        }:
            return True
    status = data.get("status", data.get("state"))
    return isinstance(status, str) and status.strip().casefold() in {
        "inactive",
        "resolved",
        "cleared",
        "closed",
    }


def _classify(value: str | None) -> tuple[str | None, FaultSeverity]:
    if value is None:
        return None, FaultSeverity.UNKNOWN
    normalized = value.strip().upper().replace(" ", "_").replace("-", "_")
    named = {
        "INFO": FaultSeverity.INFO,
        "INFORMATION": FaultSeverity.INFO,
        "MAINTENANCE": FaultSeverity.MAINTENANCE,
        "WARNING": FaultSeverity.WARNING,
        "LOCKING": FaultSeverity.FAULT,
        "BLOCKING": FaultSeverity.FAULT,
        "FAULT": FaultSeverity.FAULT,
        # R-33: a general message, a warning like in the app.
        "GENERIC_ERROR": FaultSeverity.WARNING,
        "FATAL": FaultSeverity.CRITICAL,
        "CRITICAL": FaultSeverity.CRITICAL,
    }
    if normalized in named:
        return normalized.lower(), named[normalized]
    # This is the one numeric class confirmed by the real K40 fault 6249.
    if normalized in {"12", "12.0"}:
        return "blocking", FaultSeverity.FAULT
    return None, FaultSeverity.UNKNOWN


def _classify_notification(
    value: str | None,
    display_level: str | None,
    *,
    family: FaultFamily = FaultFamily.HOMECOM,
) -> tuple[str | None, FaultSeverity, bool]:
    """``_classify`` plus the numeric classes of a notification, per family.

    Returns the class, the severity and whether the class is unknown. Only a
    class ``_classify`` leaves unknown is read as a number. A room controller
    keeps its own rule (``_classify_room_controller``); every other family
    reads the number with ``_classify_numeric`` whatever its display level
    says, and a missing class, one that is no number or not above 0 is a
    warning marked as unknown (U-02).
    """
    number = _whole_number(value)
    if family is FaultFamily.ROOM_CONTROLLER and number is not None:
        # Every numeric class of a room controller follows its own table,
        # class 12 included: below the user's display level it is
        # information (SYSTEM-08), like every class but 18 and 20.
        return (*_classify_room_controller(number, display_level), False)
    pointt_class, severity = _classify(value)
    if severity is not FaultSeverity.UNKNOWN:
        return pointt_class, severity, False
    if family is FaultFamily.ROOM_CONTROLLER:
        return (*_classify_room_controller(number, display_level), False)
    if number is None or number <= 0:
        return None, FaultSeverity.WARNING, True
    return (*_classify_numeric(number, family), False)


# R-33: from this class on a notification is a general message (a warning).
_GENERAL_MESSAGE_CLASS = 21


def _classify_numeric(number: int, family: FaultFamily) -> tuple[str, FaultSeverity]:
    """A numeric class above 0, read per app family (beta.7).

    1-6 locking and 7-12 blocking (both faults), 13-16 a warning, 17-20 a
    maintenance message, 21 and above a general message (``generic_error``),
    a warning like in the app (R-33). Water softeners use this table as
    well, although an older app layer ends maintenance at 18 there. Air
    conditioners (P01.7): maintenance only for 17 and 18; 19 and 20 stay
    faults (the Wi-Fi module, L-37), 21 and above a general message.
    """
    last_maintenance = 18 if family is FaultFamily.AIR_CONDITIONER else 20
    if number <= 6:
        return "locking", FaultSeverity.FAULT
    if number <= 12:
        return "blocking", FaultSeverity.FAULT
    if number <= 16:
        return "warning", FaultSeverity.WARNING
    if number <= last_maintenance:
        return "maintenance", FaultSeverity.MAINTENANCE
    if number < _GENERAL_MESSAGE_CLASS:
        return "generic_error", FaultSeverity.FAULT
    return "generic_error", FaultSeverity.WARNING


def _classify_room_controller(
    number: int | None, display_level: str | None
) -> tuple[str | None, FaultSeverity]:
    """A room controller: 18 and 20 are maintenance; every other numeric
    class is a fault at the user's display level 8 and information for the
    installer below it (SYSTEM-08).

    S-23, like the controller app: an entry without a display level or with
    one other than 0, 2, 4 or 8 is information (listed, no problem). A
    missing or unreadable class is a fault at display level 8 (the app takes
    it as a minor fault, class 16) and information at any other level."""
    level = _whole_number(display_level)
    if level != _FAULT_DISPLAY_LEVEL and level not in _HIDDEN_DISPLAY_LEVELS:
        return None, FaultSeverity.INFO
    if number is None:
        return (
            ("fault", FaultSeverity.FAULT)
            if level == _FAULT_DISPLAY_LEVEL
            else (None, FaultSeverity.INFO)
        )
    if number in _MAINTENANCE_CLASSES:
        return "maintenance", FaultSeverity.MAINTENANCE
    if level == _FAULT_DISPLAY_LEVEL:
        return "fault", FaultSeverity.FAULT
    return None, FaultSeverity.INFO


def _whole_number(value: str | None) -> int | None:
    """A token such as ``18`` or ``18.0`` as an integer, else None."""
    if value is None or not re.fullmatch(r"[0-9]{1,4}(?:\.0+)?", value):
        return None
    return int(value.split(".", 1)[0])


def _component_from_path(path: str) -> tuple[str | None, str | None]:
    heat_source = _HEAT_SOURCE_PATH.match(path)
    if heat_source and path not in {"/heatSources", "/heatSources/emon"}:
        return "heat_source", heat_source[1]
    device = _DEVICE_PATH.match(path)
    if device and device[1].lower() not in {"list", "uhc", "inclusionwhitelist"}:
        return "device", device[1]
    return "system", None


def _merge_faults(first: ActiveFault, second: ActiveFault) -> ActiveFault:
    # The higher severity wins; at the same severity a current entry before a
    # history entry, so a fault that occurred again carries its new time.
    preferred = (
        first
        if (_severity_rank(first.severity), not first.history)
        >= (_severity_rank(second.severity), not second.history)
        else second
    )
    return replace(
        preferred,
        # Current when any source reports it as current.
        history=first.history and second.history,
        component_type=(
            first.component_type
            if first.component_type not in (None, "system")
            else second.component_type
        ),
        component_id=first.component_id or second.component_id,
        source_resources=tuple(
            sorted(set(first.source_resources) | set(second.source_resources))
        ),
    )


def _parse_timestamp(value: JsonValue, now: datetime) -> datetime | None:
    parsed: datetime | None = None
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(value, int | float) and not isinstance(value, bool):
        seconds = float(value)
        if seconds > 10_000_000_000:
            seconds /= 1000
        try:
            parsed = datetime.fromtimestamp(seconds, UTC)
        except OverflowError, OSError, ValueError:
            return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        # SYSTEM-18: a time without a zone is the local time, as the
        # controller shows it; Home Assistant's time zone stands for it.
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    parsed = parsed.astimezone(UTC)
    minimum = datetime(2000, 1, 1, tzinfo=UTC)
    return parsed if minimum <= parsed <= now + timedelta(days=1) else None


def _token(value: JsonValue) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _safe_identifier(value: JsonValue | None) -> str | None:
    candidate = _token(value)
    if (
        candidate
        and candidate not in {".", ".."}
        and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", candidate)
    ):
        return candidate
    return None


def _severity_rank(severity: FaultSeverity) -> int:
    return {
        FaultSeverity.INFO: 0,
        FaultSeverity.MAINTENANCE: 1,
        FaultSeverity.WARNING: 2,
        FaultSeverity.UNKNOWN: 3,
        FaultSeverity.FAULT: 4,
        FaultSeverity.CRITICAL: 5,
    }[severity]


def _serialize_fault(fault: ActiveFault) -> dict[str, Any]:
    """Serialize only the normalized baseline required for restart deduplication."""
    return {
        "fingerprint": fault.fingerprint,
        "code": fault.code,
        "subcode": fault.subcode,
        "severity": fault.severity.value,
        "pointt_class": fault.pointt_class,
        "component_type": fault.component_type,
        "occurred_at": fault.occurred_at.isoformat() if fault.occurred_at else None,
        "first_seen_at": fault.first_seen_at.isoformat(),
        "last_seen_at": fault.last_seen_at.isoformat(),
        "time_source": fault.time_source.value,
        **({"family": fault.family.value} if fault.family is not None else {}),
        **({"class_unknown": True} if fault.class_unknown else {}),
        # P01.2: older entries have none of these and are current.
        **({"history": True} if fault.history else {}),
        **({"unknown_act": fault.unknown_act} if fault.unknown_act else {}),
        **(
            {"display_level": fault.display_level_raw}
            if _whole_number(fault.display_level_raw) is not None
            else {}
        ),
        # P01.4: the origin chooses some summaries; a short number only.
        **(
            {"origin": fault.origin_raw}
            if _whole_number(fault.origin_raw) is not None
            else {}
        ),
    }


def _restore_fault(value: object) -> ActiveFault | None:
    if not isinstance(value, dict):
        return None
    try:
        fingerprint = value["fingerprint"]
        severity = FaultSeverity(value["severity"])
        first_seen = datetime.fromisoformat(value["first_seen_at"])
        last_seen = datetime.fromisoformat(value["last_seen_at"])
        time_source = FaultTimeSource(value["time_source"])
    except KeyError, TypeError, ValueError:
        return None
    if not isinstance(fingerprint, str):
        return None
    occurred_raw = value.get("occurred_at")
    try:
        occurred = (
            datetime.fromisoformat(occurred_raw)
            if isinstance(occurred_raw, str)
            else None
        )
    except ValueError:
        occurred = None
    return ActiveFault(
        fingerprint=fingerprint,
        code=_stored_optional_string(value.get("code")),
        subcode=_stored_optional_string(value.get("subcode")),
        severity=severity,
        pointt_class=_stored_optional_string(value.get("pointt_class")),
        pointt_class_raw=None,
        component_type=_stored_optional_string(value.get("component_type")),
        component_id=None,
        origin_raw=_stored_level(value.get("origin")),
        occurrence_id=None,
        occurred_at=occurred,
        first_seen_at=first_seen,
        last_seen_at=last_seen,
        time_source=time_source,
        source_resources=(),
        family=_stored_family(value.get("family")),
        class_unknown=value.get("class_unknown") is True,
        history=value.get("history") is True,
        unknown_act=_stored_flag(value.get("unknown_act")),
        display_level_raw=_stored_level(value.get("display_level")),
    )


def _stored_flag(value: object) -> str | None:
    return value if isinstance(value, str) and _FLAG_TOKEN.fullmatch(value) else None


def _stored_level(value: object) -> str | None:
    return (
        value if isinstance(value, str) and _whole_number(value) is not None else None
    )


def _ordered(items: Iterable[ActiveFault]) -> tuple[ActiveFault, ...]:
    """Notifications in stable order: the strongest first."""
    return tuple(
        sorted(
            items,
            key=lambda item: (
                _severity_rank(item.severity),
                item.code or "",
                item.fingerprint,
            ),
            reverse=True,
        )
    )


def _stored_family(value: object) -> FaultFamily | None:
    """A stored family; an older entry or an unknown value has none."""
    try:
        return FaultFamily(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _stored_optional_string(value: object) -> str | None:
    return value if isinstance(value, str) else None
