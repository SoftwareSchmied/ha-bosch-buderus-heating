"""X146: a survey of the local tree of an iCom gateway, for the diagnostics.

Once after the start (when the gateway was recognised) and then every 24
hours, the local access reads the directories of the gateway's tree and
every path they name, under the roots below, and a few paths that some
gateways answer without naming them (#157). It notes per path only how the
gateway answered: the result (``ok``, ``http_403``, ``http_404``, another
code), the type, the unit and whether it is writable. Never a value, an ID,
a serial number, a MAC address or a name; parts of a path that look like an
identifier are masked (``redaction.masked_path``). GA96 (Q4): of the lists of a
heat source (``heat_source_lists``) also the field names of their entries and
their number per kind.

The survey creates no entity and changes no reading; it is only shown in the
diagnostics of the entry. It is bounded (``MAX_PATHS`` reads, a depth of
``MAX_SEGMENTS`` path parts) and ends at the first sign of trouble; the
next attempt follows at the next date. The access decides when it reads
(icom_source): only while none of its own reads is due.

Pure logic: no Home Assistant import, no clock, no request.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from .heat_source_lists import document_structure
from .icom_client import IcomError, IcomProblem
from .pointt.redaction import masked_path

# The roots whose directories are read, as deep as MAX_SEGMENTS.
ROOTS: Final = (
    "/heatSources",
    "/heatingCircuits",
    "/dhwCircuits",
    "/solarCircuits",
    "/system",
    "/gateway",
    # P69: roots that public KM200/iCom tree lists name (a 404 is an answer
    # too): the application settings, the tariff service, the devices on
    # the bus and the states of a system on a CAN bus.
    "/application",
    "/gservice-tariff",
    "/devices",
    "/systemStates",
)
# Only the names of its first level: no recording is read.
RECORDINGS: Final = "/recordings"
# Read as well when no directory names them (#157: readings some heat pumps
# answer locally although the cloud does not list them).
CANDIDATES: Final = (
    "/heatSources/sensors/collectorInTemp",
    "/heatSources/sensors/collectorOutTemp",
    "/heatSources/sensors/compressorTemp",
    "/heatSources/sensors/evaporatorTemp",
    "/heatSources/CHpumpModulation",
    "/heatSources/applianceSupplyTemperature",
    "/heatSources/energyMonitoring/consumption",
    "/heatSources/Source/Compressor/power",
    # P69: further names of public iCom tree lists that a directory does not
    # always name.
    "/heatSources/cumulatedHeatEnergySecondBurner",
    "/heatSources/systemPressure",
    "/heatSources/poolStatus",
    "/heatSources/poolSetpointTemperature",
    "/heatSources/cooling",
    "/system/sensors/outdoorTemperatures/t1",
)
# Per heating circuit the gateway lists.
CIRCUIT_CANDIDATES: Final = ("/heatingCircuits/{hc}/pumpModulation",)
# Paths never read by the survey: the error list is read by the access
# anyway, the recordings only by name.
_SKIPPED: Final = ("/notifications", RECORDINGS + "/")
# Reads of one survey at most, and path parts at most (a defensive bound).
MAX_PATHS: Final = 400
MAX_SEGMENTS: Final = 6
# Of the paths the cloud refused (403), read at most this many.
MAX_CLOUD_FORBIDDEN: Final = 100
# Names of the first level of the recordings, at most.
MAX_RECORDING_NAMES: Final = 50
# Answers in a row that were no answer about the path (a server error, an
# empty or unusable answer) that end the survey.
FAILURES_IN_ROW: Final = 3
# The first survey after the gateway was recognised, then every PERIOD.
START_DELAY: Final = 600.0
PERIOD: Final = 86400.0

COMPLETE: Final = "complete"
LIMIT: Final = "limit_reached"

_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
_UNIT = re.compile(r"[A-Za-z0-9%°/.²³µ\- ]{1,12}")
_CIRCUIT = re.compile(r"hc[0-9]{1,3}")


def result_code(error: IcomError) -> str:
    """A failed read as a fixed code: ``http_<status>`` for an HTTP answer,
    else the category (``request_timeout``, ``empty_answer``, ...)."""
    if error.status is not None and error.problem in (
        IcomProblem.NOT_FOUND,
        IcomProblem.FORBIDDEN,
        IcomProblem.BUSY,
        IcomProblem.HTTP_ERROR,
    ):
        return f"http_{error.status}"
    return error.problem.value


def _token(value: object, pattern: re.Pattern[str]) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and pattern.fullmatch(value):
        return value
    return "other"


def _writeable(value: object) -> bool | None:
    if value in (1, True) and not isinstance(value, float):
        return True
    if value in (0, False) and not isinstance(value, float):
        return False
    return None


@dataclass(slots=True)
class _Entry:
    result: str
    listed: bool
    candidate: bool
    type: str | None = None
    unit: str | None = None
    writeable: bool | None = None
    children: int | None = None
    # GA96 (Q4): the form of a list of a heat source, never a value.
    structure: dict[str, object] | None = None


@dataclass(slots=True)
class _Run:
    started: float
    started_at: str
    queue: deque[str] = field(default_factory=deque)
    queued: set[str] = field(default_factory=set)
    listed: set[str] = field(default_factory=set)
    candidates: set[str] = field(default_factory=set)
    cloud_forbidden: frozenset[str] = frozenset()
    entries: dict[str, _Entry] = field(default_factory=dict)
    recordings: tuple[str, ...] | None = None
    failures_in_row: int = 0
    depth_skipped: int = 0
    ended: float | None = None
    end_reason: str | None = None
    over_limit: int = 0


class TreeInventory:
    """The survey of one local access: its schedule, its run and its result."""

    def __init__(self) -> None:
        # When the next survey is due (monotonic); None before the gateway
        # was recognised for the first time.
        self.due: float | None = None
        self._run: _Run | None = None
        self._last: _Run | None = None
        # P69: the surveys that ended by themselves (all read, or the bound).
        self.completed = 0

    def results(self) -> Mapping[str, str]:
        """P69: the result of every path the last survey that ended by itself
        read (the paths unmasked, for the access only; never in the
        diagnostics)."""
        run = self._last
        if run is None or run.end_reason not in (COMPLETE, LIMIT):
            return {}
        return {path: item.result for path, item in run.entries.items()}

    @property
    def running(self) -> bool:
        return self._run is not None

    def recognised(self, now: float) -> None:
        """The gateway was recognised: the first survey follows START_DELAY
        later (only once; later checks change nothing)."""
        if self.due is None:
            self.due = now + START_DELAY

    def wanted(self, now: float) -> bool:
        """Whether the survey has a read to make now (running, or due)."""
        return self._run is not None or (self.due is not None and now >= self.due)

    def begin(
        self,
        now: float,
        started_at: str,
        *,
        circuits: Iterable[str] = (),
        cloud_forbidden: Iterable[str] = (),
        extra_candidates: Iterable[str] = (),
    ) -> None:
        """Start a survey: the candidates first, then the paths the cloud
        refused, then the roots and what their directories name.

        ``extra_candidates``: P69, the paths the access reads for readings the
        cloud refuses (``icom_supplements``), so every survey answers them.
        """
        forbidden = frozenset(path for path in cloud_forbidden if isinstance(path, str))
        run = _Run(now, started_at, cloud_forbidden=forbidden)
        self._run = run
        self.due = now + PERIOD
        for path in (*CANDIDATES, *extra_candidates):
            self._add(run, path, candidate=True)
        for circuit in circuits:
            self._circuit_candidates(run, circuit)
        for path in sorted(forbidden)[:MAX_CLOUD_FORBIDDEN]:
            self._add(run, path)
        for path in (*ROOTS, RECORDINGS):
            self._add(run, path, listed=True)

    def next_path(self, now: float) -> str | None:
        """The next path to read; None (and the survey ends) when none is
        left or the bound is reached."""
        run = self._run
        if run is None:
            return None
        if not run.queue:
            self._end(run, now, COMPLETE)
            return None
        if len(run.entries) >= MAX_PATHS:
            run.over_limit = len(run.queue)
            self._end(run, now, LIMIT)
            return None
        return run.queue.popleft()

    def answered(self, path: str, document: Mapping[str, object]) -> None:
        """Note an answer: its type, unit and whether it is writable, and the
        paths its directory names (never a value)."""
        run = self._run
        if run is None:
            return
        run.failures_in_row = 0
        references = document.get("references")
        children: list[str] = []
        if isinstance(references, list):
            for item in references:
                child = item.get("id") if isinstance(item, Mapping) else None
                if isinstance(child, str) and child.startswith(path + "/"):
                    children.append(child)
        run.entries[path] = _Entry(
            "ok",
            path in run.listed,
            path in run.candidates,
            _token(document.get("type"), _TYPE),
            _token(document.get("unitOfMeasure"), _UNIT),
            _writeable(document.get("writeable")),
            len(children) if isinstance(references, list) else None,
            document_structure(path, document),
        )
        if path == RECORDINGS:
            run.recordings = tuple(
                sorted(
                    {
                        masked_path(child)[len(RECORDINGS) + 1 :]
                        for child in children
                        if "/" not in child[len(RECORDINGS) + 1 :]
                    }
                )[:MAX_RECORDING_NAMES]
            )
            return
        for child in children:
            run.listed.add(child)
            self._add(run, child, listed=True)
        if path == "/heatingCircuits":
            for child in children:
                circuit = child[len(path) + 1 :]
                if _CIRCUIT.fullmatch(circuit):
                    self._circuit_candidates(run, circuit)

    def refused(self, path: str, code: str) -> None:
        """The gateway does not offer the path (403, 404 and the like)."""
        run = self._run
        if run is None:
            return
        run.failures_in_row = 0
        run.entries[path] = _Entry(code, path in run.listed, path in run.candidates)

    def failed(self, path: str, code: str) -> bool:
        """An answer that says nothing about the path; True when the series
        of such answers ends the survey (the caller ends it)."""
        run = self._run
        if run is None:
            return False
        run.failures_in_row += 1
        run.entries[path] = _Entry(code, path in run.listed, path in run.candidates)
        return run.failures_in_row >= FAILURES_IN_ROW

    def abort(self, now: float, reason: str) -> None:
        """End a running survey early (a pause, a failure series, a stop); the
        next one follows at the next date. What it read so far is kept."""
        run = self._run
        if run is not None:
            run.over_limit = len(run.queue)
            self._end(run, now, reason)

    def _end(self, run: _Run, now: float, reason: str) -> None:
        run.ended, run.end_reason = now, reason
        self._run = None
        self._last = run
        if reason in (COMPLETE, LIMIT):
            self.completed += 1

    def _circuit_candidates(self, run: _Run, circuit: str) -> None:
        for template in CIRCUIT_CANDIDATES:
            self._add(run, template.replace("{hc}", circuit), candidate=True)

    def _add(
        self, run: _Run, path: str, *, listed: bool = False, candidate: bool = False
    ) -> None:
        if candidate:
            run.candidates.add(path)
        if listed:
            run.listed.add(path)
        if path in run.queued or not path.startswith("/") or "?" in path:
            return
        if path != RECORDINGS and any(
            path == skipped or path.startswith(skipped) for skipped in _SKIPPED
        ):
            return
        if path.count("/") > MAX_SEGMENTS:
            run.depth_skipped += 1
            return
        run.queued.add(path)
        run.queue.append(path)

    def diagnostics(
        self, now: float, cloud_forbidden: Iterable[str] = ()
    ) -> dict[str, object]:
        """The last survey (or the running one before any ended): masked
        paths and fixed codes, never a value."""
        running = self._run
        shown = self._last or running
        report: dict[str, object] = {
            "running": running is not None,
            "running_paths_read": len(running.entries) if running else None,
            "next_in_seconds": None
            if self.due is None or running is not None
            else max(0, round(self.due - now)),
            "period_hours": round(PERIOD / 3600),
            "max_paths": MAX_PATHS,
            "last_run": None,
            "recordings_names": None,
            "paths": [],
        }
        if shown is None:
            return report
        forbidden = set(shown.cloud_forbidden)
        forbidden.update(path for path in cloud_forbidden if isinstance(path, str))
        ended = shown.ended
        report["last_run"] = {
            "started_at": shown.started_at,
            "duration_seconds": None if ended is None else round(ended - shown.started),
            "paths_read": len(shown.entries),
            "end_reason": shown.end_reason,
            "not_read": shown.over_limit if ended is not None else None,
            "depth_limit_skipped": shown.depth_skipped,
            "by_result": dict(
                sorted(Counter(item.result for item in shown.entries.values()).items())
            ),
        }
        report["recordings_names"] = (
            list(shown.recordings) if shown.recordings is not None else None
        )
        report["paths"] = sorted(
            (
                {
                    "path": masked_path(path),
                    "result": item.result,
                    "type": item.type,
                    "unit": item.unit,
                    "writeable": item.writeable,
                    "children": item.children,
                    # A path read before the directory that names it counts
                    # as listed too (P69: before, only what was known when
                    # it was read).
                    "listed": item.listed or path in shown.listed,
                    "candidate": item.candidate,
                    "cloud_forbidden": path in forbidden,
                    **(
                        {"entry_structure": item.structure}
                        if item.structure is not None
                        else {}
                    ),
                }
                for path, item in shown.entries.items()
            ),
            key=lambda entry: str(entry["path"]),
        )
        return report
