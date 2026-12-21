"""P69 (#157): readings of an iCom gateway the cloud refuses, read locally.

An iCom gateway answers some readings locally that the cloud refuses (HTTP 403)
or never reaches (they lie below a directory the cloud refuses). For a fixed
list of reviewed readings (``resource_catalog.ICOM_LOCAL_READINGS`` and the
primary pump), the local access of a system with a cloud reads them itself,
but only while the cloud's discovery refused them (403 or 404) or never
reached them; a reading the cloud offers is never read locally. The value
feeds the entity the cloud's reading would have (the same unique ID, name and
rules), so a cloud that offers the reading later continues the same entity.

* The reads go through the access's own queue, one request at a time with
  its gap: measured values every two minutes (the shortest period of the
  local access, ``icom_source.MIN_INTERVAL``), counters (operating times,
  energy in kWh) and texts every five minutes, and so are the settings shown
  as readings (nominal powers, minimum outdoor temperature, correction
  factor, fast heat-up factor); the readings that are disabled by default
  every 15 minutes, and so are the installer access and logging readings of
  the gateway. The
  holiday state each circuit reports is read as well (its own binary
  sensor, disabled by default). GA96 (Q5): once Home Assistant knows the
  entities of a path, its use decides (``paced``): a path an enabled
  entity shows is read at the period of its kind, also one disabled by
  default that was enabled; one only disabled entities show every 15
  minutes. A path a calculated value combines (today the pump modulation
  of a heating circuit, for its activity) counts as used, also while its
  own entity is disabled, until the use changes; the calculation takes no
  answer older than three periods of a used path.
* A reading the gateway refuses as well (403, 404) is not asked again until
  the next survey of the tree (``icom_inventory``) answers it; one the
  survey answers with 403 or 404 is not read at all until a later survey
  answers it. X153 (#166): a reading that was answered before is missing only
  for now instead: asked again after 5 and 15 minutes, then hourly, and a
  survey's refusal does not stop its reads.
* A failed request (no answer, an unusable answer) is asked again after a
  minute at the latest and counts for the pauses of the access.
* A reading is shown for three of its periods after its last answer.

A system without a cloud reads its whole tree with the same rules
(``icom_plant``): there the list is not needed and nothing is read twice.

P72: the diagnostics tell per path why its entity shows no value
(``display``, a fixed code such as ``negative`` or ``off_marker``), worked
out with the rule functions the sensor applies; never the value.

Pure logic: no Home Assistant import, no clock, no request.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Final

from .legacy_holidays import reported_holiday
from .pointt import Resource
from .read_contracts import assess_runtime, is_runtime_path
from .reading_placeholders import has_state_list, is_placeholder, outside_icom_range
from .resource_catalog import (
    GAP_READINGS,
    HOLIDAY_REPORTED_PATTERN,
    ICOM_LOCAL_READINGS,
    GapReading,
    icom_local_reading,
    supports_entity,
)
from .setpoint_off import reported_off
from .unit_contracts import canonical_unit, implied_unit, read_types

# The periods of the readings, in seconds. GA96 (Q5): a measured value every
# two minutes, never faster than the local access reads anything
# (``icom_source.MIN_INTERVAL``).
LIVE: Final = 120.0
SLOW: Final = 300.0
RARE: Final = 900.0
# A reading is shown this many of its periods after its last answer.
EXPIRY_PERIODS: Final = 3
# A failed request is asked again after at most this many seconds.
RETRY: Final = 60.0
# X153 (#166): a path answered before and refused now is asked again after
# these delays (the last one from then on); the same steps as
# local_polling.inventory.SEEN_NOT_FOUND_RETRY, kept here so this module
# stays pure logic.
SEEN_NOT_FOUND_RETRY: Final = (300.0, 900.0, 3600.0)
# A defensive bound of the paths of one access, not a device limit.
MAX_PATHS: Final = 96
# The answers of the cloud's discovery (and of the survey) that say the path
# is not offered.
REFUSED: Final = frozenset({"http_403", "http_404"})
OK: Final = "ok"
PRIMARY_PUMP: Final = "/heatSources/CHpumpModulation"
_TEXTS: Final = frozenset({"stringValue"})
# The units of a counter: an operating time and an energy total.
_COUNTER_UNITS: Final = frozenset({"min", "Wh", "kWh", "MWh"})
# Settings an iCom gateway shows as readings: set by hand, they change
# rarely, so an enabled one is read like a counter.
_SETTINGS: Final = frozenset(
    {
        "/heatSources/nominalCHPower",
        "/heatSources/nominalDHWPower",
        "/system/minOutdoorTemp",
        "/heatSources/energyMonitoring/correctionFactor",
        "/heatingCircuits/*/fastHeatupFactor",
    }
)
# The circuit part of a template and the kind of circuit it stands for.
_CIRCUITS: Final = (
    ("/heatingCircuits/*/", "hc", "/heatingCircuits/"),
    ("/dhwCircuits/*/", "dhw", "/dhwCircuits/"),
    ("/heatSources/hs*/", "hs", "/heatSources/"),
)


def cadence(reading: GapReading) -> float:
    """The period of a reading: its own one if it has one, a disabled one
    every 15 minutes, a counter (minutes, energy), a text or a setting every
    five minutes, a measured value every two minutes (``LIVE``)."""
    if reading.period is not None:
        return reading.period
    if not reading.enabled:
        return RARE
    if (
        reading.resource_types <= _TEXTS
        or (reading.units and reading.units <= _COUNTER_UNITS)
        or reading.template in _SETTINGS
    ):
        return SLOW
    return LIVE


# The holiday state each circuit reports (``…/holidayMode/activated``): the
# cloud never reaches it (its directory is refused); its binary sensor is
# disabled by default.
HOLIDAY_TEMPLATES: Final = (
    "/heatingCircuits/*/holidayMode/activated",
    "/dhwCircuits/*/holidayMode/activated",
)
_HOLIDAY_REPORTED: Final = re.compile(HOLIDAY_REPORTED_PATTERN)

#: The templates of the list with their period ("*" for one circuit).
TEMPLATES: Final[tuple[tuple[str, float], ...]] = (
    *((reading.template, cadence(reading)) for reading in ICOM_LOCAL_READINGS),
    (PRIMARY_PUMP, LIVE),
    *((template, RARE) for template in HOLIDAY_TEMPLATES),
)


def _used_period(path: str, period: float) -> float:
    """The period of a path an enabled entity shows: its own fixed one, else
    the one of its kind (``cadence`` as if enabled by default)."""
    reading = icom_local_reading(path)
    if reading is None:
        # The primary pump, a measured value, and the holiday state (fixed).
        return LIVE if path == PRIMARY_PUMP else period
    return cadence(replace(reading, enabled=True))


def paced(
    paths: Mapping[str, float],
    *,
    unused: Collection[str],
    noted: Collection[str],
    inputs: Collection[str] = (),
) -> dict[str, float]:
    """GA96 (Q5): the period of each path by its use in Home Assistant.

    ``unused``: the paths only disabled entities show (``entity_use``),
    read every 15 minutes; ``noted``: the paths of the entities Home
    Assistant knows. A noted path an enabled entity shows is read at the
    period of its kind; a path no entity shows yet keeps its default period
    (``cadence``). ``inputs``: the paths a calculated value combined;
    they are used, also while their own entities are disabled."""
    found: dict[str, float] = {}
    for path, period in paths.items():
        if path in inputs:
            found[path] = _used_period(path, period)
        elif path in unused:
            found[path] = max(RARE, period)
        elif path in noted:
            found[path] = _used_period(path, period)
        else:
            found[path] = period
    return found


def listed(path: str) -> bool:
    """Whether a path is a reading of the list (P72: its entity is fed by
    the local access while the cloud does not offer it)."""
    return (
        path == PRIMARY_PUMP
        or icom_local_reading(path) is not None
        or _HOLIDAY_REPORTED.fullmatch(path) is not None
    )


def expand(circuits: Mapping[str, Iterable[str]]) -> dict[str, float]:
    """The paths of the list for the circuits found, with their period.

    A template of a kind of circuit the gateway does not list is left out.
    """
    found: dict[str, float] = {}
    for template, period in TEMPLATES:
        circuit = next(
            (item for item in _CIRCUITS if template.startswith(item[0])), None
        )
        if circuit is None:
            found.setdefault(template, period)
            continue
        prefix, kind, base = circuit
        rest = template[len(prefix) :]
        for identifier in circuits.get(kind, ()):
            found.setdefault(f"{base}{identifier}/{rest}", period)
    return dict(list(found.items())[:MAX_PATHS])


@dataclass(frozen=True, slots=True)
class CloudView:
    """What the cloud's last complete discovery knows of a system."""

    # The paths the cloud reads (its resources).
    offered: frozenset[str]
    # The result of each path the discovery asked (``http_403`` and so on).
    results: Mapping[str, str]


def wanted(paths: Mapping[str, float], cloud: CloudView) -> dict[str, float]:
    """The paths of the list the local access reads: those the cloud does not
    offer, because it refused them (403, 404) or never reached them."""
    found: dict[str, float] = {}
    for path, period in paths.items():
        if path in cloud.offered:
            continue
        result = cloud.results.get(path)
        if result is None or result in REFUSED:
            found[path] = period
    return found


# P72: why the entity of a path shows no value, as a fixed code (never the
# value). "shown": the last answer gives a value.
SHOWN: Final = "shown"
NO_ANSWER: Final = "no_answer"  # no answer with a value is held
EXPIRED: Final = "expired"  # the last answer is older than three periods
NULL: Final = "null"  # the answer holds no value ("value": null)
NEGATIVE: Final = "negative"  # below 0 where only 0 and above are readings
OUT_OF_RANGE: Final = "out_of_range"  # outside the plausible range
OFF_MARKER: Final = "off_marker"  # the entry "off" of its state list
ERROR_MARKER: Final = "error_marker"  # an error entry of its state list
INVALID_MARKERS: Final = "invalid_markers"  # a state list that is no list
PLACEHOLDER: Final = "placeholder"  # a value standing for "no measurement"
TYPE_MISMATCH: Final = "type_mismatch"  # another type than reviewed
UNIT_MISMATCH: Final = "unit_mismatch"  # another unit than reviewed
OTHER: Final = "other"
DISPLAY_CODES: Final = frozenset(
    {
        SHOWN,
        NO_ANSWER,
        EXPIRED,
        NULL,
        NEGATIVE,
        OUT_OF_RANGE,
        OFF_MARKER,
        ERROR_MARKER,
        INVALID_MARKERS,
        PLACEHOLDER,
        TYPE_MISMATCH,
        UNIT_MISMATCH,
        OTHER,
    }
)
# The reasons of the read contract of an operating time, as display codes.
_RUNTIME_REASONS: Final = {
    "missing_value": NULL,
    "not_numeric": TYPE_MISMATCH,
    "not_finite": OUT_OF_RANGE,
    "device_error_value": ERROR_MARKER,
    "invalid_error_metadata": INVALID_MARKERS,
    "unsupported_schema": TYPE_MISMATCH,
    "missing_unit": UNIT_MISMATCH,
    "unsupported_unit": UNIT_MISMATCH,
}
# The decimal markers a sensor never shows as a number (``_native_scalar``).
_SCALAR_MARKERS: Final = frozenset({32767.0, -32768.0})


def _reviewed_types(path: str) -> frozenset[str]:
    reading = icom_local_reading(path) or next(
        (item for item in GAP_READINGS if item.template == path), None
    )
    return read_types(reading.resource_types) if reading is not None else frozenset()


def display(resource: Resource) -> str:
    """P72: why the entity of an answer of the list shows no value (a fixed
    code), or ``shown``; never the value.

    The same rules in the same order as the sensor of an iCom gateway
    (``sensor.BoschBuderusSensor._native_reading``), with the same rule
    functions, for the entity this answer gives: the reviewed shape
    (``supports_entity``), the "off" of the state list (``setpoint_off``),
    the read contract of an operating time (``read_contracts``), the error
    markers of the state list (``pointt.parsers``), the placeholders and the
    plausible range of an iCom gateway (``reading_placeholders``). The
    rules themselves stay where they are.
    """
    path = resource.path
    if _HOLIDAY_REPORTED.fullmatch(path) is not None:
        # Its own binary sensor: on, off or unknown (``reported_holiday``).
        return SHOWN if reported_holiday(resource) is not None else OTHER
    unit = implied_unit(path, resource.metadata.unit, icom=True)
    if is_runtime_path(path):
        assessment = assess_runtime(resource)
        if not assessment.supported:
            return _RUNTIME_REASONS.get(assessment.reason or "", OTHER)
    elif not supports_entity(
        # The unit an iCom gateway implies, as the entity is built with it.
        resource
        if unit == resource.metadata.unit
        else replace(resource, metadata=replace(resource.metadata, unit=unit))
    ):
        if resource.metadata.resource_type in _reviewed_types(path):
            return UNIT_MISMATCH
        return TYPE_MISMATCH
    if reported_off(resource, icom=True):
        return OFF_MARKER
    if is_runtime_path(path):
        reading = assess_runtime(resource).reading(None)
        if reading.value is not None:
            return SHOWN
        if reading.reason == "out_of_range":
            value = resource.value
            if isinstance(value, int | float) and value < 0:
                return NEGATIVE
            return OUT_OF_RANGE
        return _RUNTIME_REASONS.get(reading.reason or "", OTHER)
    value = resource.value
    if value is None:
        return NULL
    if isinstance(value, bool | list | dict):
        return TYPE_MISMATCH
    if isinstance(value, float) and not math.isfinite(value):
        return OUT_OF_RANGE
    if isinstance(value, float) and value in _SCALAR_MARKERS:
        return PLACEHOLDER
    if isinstance(value, str):
        # A number reported as text is never shown as a number (P22).
        numeric = resource.metadata.resource_type in read_types(
            frozenset({"floatValue"})
        )
        return TYPE_MISMATCH if numeric else SHOWN
    if not isinstance(value, int | float):
        return TYPE_MISMATCH
    if value in resource.metadata.numeric_error_values:
        return ERROR_MARKER
    if is_placeholder(path, unit, value):
        return PLACEHOLDER
    shown_unit = canonical_unit(unit)
    if outside_icom_range(
        path, shown_unit, value, states=has_state_list(resource.metadata)
    ):
        return NEGATIVE if shown_unit == "%" else OUT_OF_RANGE
    return SHOWN


def device_code(resource: Resource) -> str | None:
    """P94: the name of the error entry of the state list the value is
    (``open``, ``short``, ``na``, ``low_flow`` ...), or None; never the value."""
    value = resource.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return next(
        (
            name
            for marker, name in resource.metadata.error_state_names
            if marker == value
        ),
        None,
    )


def display_with_code(resource: Resource) -> tuple[str, str | None]:
    """P94: the display code of an answer and, for an error marker, the name
    of its entry. An answer of an unexpected shape gives ``other``: the
    diagnostics stay available."""
    try:
        code = display(resource)
    except Exception:  # the report must stay available
        return OTHER, None
    return code, device_code(resource) if code == ERROR_MARKER else None


@dataclass(frozen=True, slots=True)
class SupplementReading:
    """A current local answer of one path of the list, in the cloud's form."""

    resource: Resource
    observed_at: datetime
    observed_monotonic: float
    period: float


@dataclass(slots=True)
class _Item:
    period: float
    due: float
    resource: Resource | None = None
    observed_at: datetime | None = None
    observed: float | None = None
    # The code of the gateway's last refusal (403, 404): not asked again
    # until a survey of the tree answers the path.
    absent: str | None = None
    problem: str | None = None
    failures: int = 0
    reads: int = 0
    # X153: answered once, so a refusal is missing only for now; the
    # refusals in a row since the last answer (the retry stage).
    seen: bool = False
    transient: int = 0


class SupplementReadings:
    """The schedule and the last answers of the paths of one access."""

    def __init__(self) -> None:
        self._items: dict[str, _Item] = {}

    def __bool__(self) -> bool:
        return bool(self._items)

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(self._items)

    def plan(self, paths: Mapping[str, float], now: float) -> None:
        """Read these paths from now on; a new one is due at once, one that
        left the list is forgotten with its answer. GA96 (Q5): a shorter
        period counts from the last answer (an entity just enabled is read
        at once if that is longer ago); a longer one from the next read."""
        for path in tuple(self._items):
            if path not in paths:
                del self._items[path]
        for path, period in paths.items():
            item = self._items.get(path)
            if item is None:
                self._items[path] = _Item(period, now)
                continue
            if period < item.period and item.absent is None and not item.transient:
                since = item.observed if item.observed is not None else now
                item.due = min(item.due, since + period)
            item.period = period

    def clear(self) -> None:
        self._items.clear()

    def due(self, now: float) -> list[str]:
        """The paths to read now, the longest waiting first."""
        ready = [
            (item.due, path)
            for path, item in self._items.items()
            if item.absent is None and item.due <= now
        ]
        return [path for _, path in sorted(ready)]

    def next_due(self) -> float | None:
        dues = [item.due for item in self._items.values() if item.absent is None]
        return min(dues) if dues else None

    def answered(self, path: str, resource: Resource, now: float, at: datetime) -> None:
        item = self._items.get(path)
        if item is None:
            return
        item.resource, item.observed_at, item.observed = resource, at, now
        item.absent, item.problem, item.failures = None, None, 0
        item.seen, item.transient = True, 0
        item.reads += 1
        item.due = now + item.period

    def refused(self, path: str, code: str, now: float) -> None:
        """The gateway does not offer the path (403, 404): its value goes and
        it waits for the next survey of the tree. X153: a path answered before
        is missing only for now: asked again after 5 and 15 minutes, then
        hourly; its last value stays until it expires."""
        item = self._items.get(path)
        if item is None:
            return
        if item.seen:
            stage = min(item.transient, len(SEEN_NOT_FOUND_RETRY) - 1)
            item.transient += 1
            item.problem = code
            item.reads += 1
            item.due = now + SEEN_NOT_FOUND_RETRY[stage]
            return
        item.resource = item.observed_at = item.observed = None
        item.absent, item.problem, item.failures = code, code, 0
        item.reads += 1

    def failed(self, path: str, code: str, now: float) -> None:
        """No usable answer: asked again after a minute at the latest; the
        last value stays until it expires."""
        item = self._items.get(path)
        if item is None:
            return
        item.failures += 1
        item.problem = code
        item.reads += 1
        item.due = now + min(RETRY, item.period)

    def undecodable(self, path: str, now: float) -> None:
        """An answer that is no reading: no value, asked again in a period."""
        item = self._items.get(path)
        if item is None:
            return
        item.resource = item.observed_at = item.observed = None
        item.problem = "local_decode_failed"
        # P85: the gateway answered the path, so it is no longer missing
        # (X153); a later refusal starts the retries anew.
        item.transient = 0
        item.reads += 1
        item.due = now + item.period

    def forget_refusals(self, now: float) -> None:
        """P85: a search on request (X154): the paths the gateway refused and
        those missing only for now (X153) are read again at once, not only
        after the next survey or an hour."""
        for item in self._items.values():
            if item.absent is not None:
                item.absent = item.problem = None
                item.due = now
            if item.transient:
                item.transient = 0
                item.due = now

    def survey(self, results: Mapping[str, str], now: float) -> None:
        """A survey of the tree ended: a path it answered is read again, one
        it refused (403, 404) is not read until a later survey answers it. A
        refused path the survey did not read is asked once more."""
        for path, item in self._items.items():
            result = results.get(path)
            if result in REFUSED and item.seen:
                # X153: answered before: its own reads decide.
                continue
            if result in REFUSED:
                item.resource = item.observed_at = item.observed = None
                item.absent = item.problem = result
            elif item.absent is not None and (result is None or result == OK):
                item.absent = item.problem = None
                item.due = now

    def current(self, now: float) -> dict[str, SupplementReading]:
        """The answers within their validity (three periods)."""
        found: dict[str, SupplementReading] = {}
        for path, item in self._items.items():
            if (
                item.resource is None
                or item.observed is None
                or item.observed_at is None
                or now - item.observed >= EXPIRY_PERIODS * item.period
            ):
                continue
            found[path] = SupplementReading(
                item.resource, item.observed_at, item.observed, item.period
            )
        return found

    def current_as_input(self, path: str, now: float) -> bool | None:
        """Whether the current answer of a path is young enough for a
        calculated value: within three periods of the path when used
        (``_used_period``), so a path a calculation starts to use never gives
        it an answer of the slower period of an unused one. None without a
        current answer (``current``)."""
        item = self._items.get(path)
        if item is None or item.resource is None or item.observed is None:
            return None
        age = now - item.observed
        if item.observed_at is None or age >= EXPIRY_PERIODS * item.period:
            return None
        used = min(item.period, _used_period(path, item.period))
        return age < EXPIRY_PERIODS * used

    def expiries(self, now: float) -> list[float]:
        """The seconds until each current answer expires."""
        return [
            item.observed + EXPIRY_PERIODS * item.period - now
            for item in self._items.values()
            if item.resource is not None
            and item.observed is not None
            and now - item.observed < EXPIRY_PERIODS * item.period
        ]

    def diagnostics(self, now: float) -> list[dict[str, object]]:
        """Paths, periods, ages and fixed codes; never a value. P72:
        ``display`` tells why the entity shows no value, or ``shown``; P94:
        ``device_code`` the name of the error entry of an ``error_marker``."""
        current = self.current(now)
        return [
            self._diagnostic(path, item, now, current)
            for path, item in sorted(self._items.items())
        ]

    @staticmethod
    def _diagnostic(
        path: str, item: _Item, now: float, current: Mapping[str, SupplementReading]
    ) -> dict[str, object]:
        if item.resource is None:
            code, name = NO_ANSWER, None
        elif path in current:
            code, name = display_with_code(item.resource)
        else:
            code, name = EXPIRED, None
        return {
            "path": path,
            "period_seconds": round(item.period),
            "state": "current"
            if path in current
            else "refused"
            if item.absent is not None
            else "waiting",
            "problem": item.problem,
            "age_seconds": None
            if item.observed is None
            else round(max(0.0, now - item.observed)),
            "reads": item.reads,
            # X153: a path answered before that is refused now.
            "transient_not_found": None
            if not item.transient
            else {
                "stage": item.transient,
                "next_in_seconds": round(max(0.0, item.due - now)),
            },
            "display": code,
            "device_code": name,
        }
