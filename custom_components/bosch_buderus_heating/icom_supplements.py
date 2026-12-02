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
  its gap: measured values every minute, counters and texts every five
  minutes, the readings that are disabled by default every 15 minutes.
* A reading the gateway refuses as well (403, 404) is not asked again until
  the next survey of the tree (``icom_inventory``) answers it; one the
  survey answers with 403 or 404 is not read at all until a later survey
  answers it.
* A failed request (no answer, an unusable answer) is asked again after a
  minute at the latest and counts for the pauses of the access.
* A reading is shown for three of its periods after its last answer.

A system without a cloud reads its whole tree with the same rules
(``icom_plant``): there the list is not needed and nothing is read twice.

Pure logic: no Home Assistant import, no clock, no request.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from .pointt import Resource
from .resource_catalog import ICOM_LOCAL_READINGS, GapReading

# The periods of the readings, in seconds.
LIVE: Final = 60.0
SLOW: Final = 300.0
RARE: Final = 900.0
# A reading is shown this many of its periods after its last answer.
EXPIRY_PERIODS: Final = 3
# A failed request is asked again after at most this many seconds.
RETRY: Final = 60.0
# A defensive bound of the paths of one access, not a device limit.
MAX_PATHS: Final = 96
# The answers of the cloud's discovery (and of the survey) that say the path
# is not offered.
REFUSED: Final = frozenset({"http_403", "http_404"})
OK: Final = "ok"
PRIMARY_PUMP: Final = "/heatSources/CHpumpModulation"
_TEXTS: Final = frozenset({"stringValue"})
_COUNTER_UNITS: Final = frozenset({"min"})
# The circuit part of a template and the kind of circuit it stands for.
_CIRCUITS: Final = (
    ("/heatingCircuits/*/", "hc", "/heatingCircuits/"),
    ("/dhwCircuits/*/", "dhw", "/dhwCircuits/"),
    ("/heatSources/hs*/", "hs", "/heatSources/"),
)


def cadence(reading: GapReading) -> float:
    """The period of a reading: a disabled one slowly, a counter or a text
    every five minutes, a measured value every minute."""
    if not reading.enabled:
        return RARE
    if reading.resource_types <= _TEXTS or (
        reading.units and reading.units <= _COUNTER_UNITS
    ):
        return SLOW
    return LIVE


#: The templates of the list with their period ("*" for one circuit).
TEMPLATES: Final[tuple[tuple[str, float], ...]] = (
    *((reading.template, cadence(reading)) for reading in ICOM_LOCAL_READINGS),
    (PRIMARY_PUMP, LIVE),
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
        left the list is forgotten with its answer."""
        for path in tuple(self._items):
            if path not in paths:
                del self._items[path]
        for path, period in paths.items():
            item = self._items.get(path)
            if item is None:
                self._items[path] = _Item(period, now)
            else:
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
        item.reads += 1
        item.due = now + item.period

    def refused(self, path: str, code: str) -> None:
        """The gateway does not offer the path (403, 404): its value goes and
        it waits for the next survey of the tree."""
        item = self._items.get(path)
        if item is None:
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
        item.reads += 1
        item.due = now + item.period

    def survey(self, results: Mapping[str, str], now: float) -> None:
        """A survey of the tree ended: a path it answered is read again, one
        it refused (403, 404) is not read until a later survey answers it. A
        refused path the survey did not read is asked once more."""
        for path, item in self._items.items():
            result = results.get(path)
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
        """Paths, periods, ages and fixed codes; never a value."""
        current = self.current(now)
        return [
            {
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
            }
            for path, item in sorted(self._items.items())
        ]
