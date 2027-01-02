"""The discovery of the Open Web API (plan 3.11; package OA-5b).

The Open Web API answers only the paths of its pinned specification (the
positive list): nothing is crawled and nothing is guessed. One discovery of a
gateway reads

1. ``/system/basicInfo`` alone (inside a bulk query it always answers 403);
2. the folders that name the IDs (``refEnum``: heating circuits, hot water
   circuits, heat sources, zones, devices, ventilation, solar circuits), up
   to ten in one bulk query; only their references are taken (the IDs the
   specification enumerates), nothing else is followed;
3. the leaves of the positive list with these IDs, ten per bulk query: the
   parts that feed entities first (heating and hot water circuits, heat
   sources, zones, system, notifications), the rest after;
4. the series under ``/recordings``, one folder per request (never in a bulk
   query), down only to series the integration knows: a folder lists only
   the series the plant has (a heat pump lists no ``electricity``), so no
   series is guessed.

Every request carries the purpose ``discovery`` (also the continuation that
asks the parts a wave left open, X150, E-U5) and goes through the provider
and its request gate, which keeps the discovery within its share: a request
the gate holds back (``RequestDeferred``) ends the run without a failure, and
the next run goes on. What is done is kept per pair (access, gateway) in the
store of the request gate (``ProgressStore``), so a restart continues where the
last run ended. A finished discovery is repeated weekly, after a firmware
change and when the user asks; after a restart the runtime source starts
from the inventory while it is at most seven days old (``inventory_usable``).

Without Home Assistant (R-15): the store of the progress, the inventory of
the descriptions and the clock come in from outside.
"""

from __future__ import annotations

import itertools
import logging
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Final, Protocol

from ..local_api.catalog import ResourceDefinition
from ..local_api.errors import LocalResourceError
from ..pointt.exceptions import (
    PathNotOffered,
    PointTError,
    RequestDeferred,
    ResourceError,
    ResourceForbidden,
    ResourceNotFound,
)
from ..pointt.models import BatchItemResult, Resource
from ..poll_group import PollGroup
from ..refusal_wave import without_waves
from ..request_gate import Purpose, Subset
from ._spec_catalog import WebCatalog
from .client import BASIC_INFO_PATH, MAX_QUERY_PATHS, QUERY_PATH, RECORDINGS_PATH

_LOGGER = logging.getLogger(__name__)

# The marks of the progress (store of the request gate, plan 3.13).
BASIC: Final = "basic"
SERIES: Final = "series"
IDS_PREFIX: Final = "ids:"
ID_PREFIX: Final = "id:"
PART_PREFIX: Final = "part:"
COMPLETE_PREFIX: Final = "complete:"
# X150 (RV-OA-LL round 18 F-2): a folder or a part refused in a wave (the
# answers judged like a cycle's request, ``judged_refusals``) stays open: the
# search of missing parts asks it again (``open_paths``) in a continuation of
# the finished run (purpose discovery, E-U5). Each run that met a wave is
# counted; in the MAX_WAVE_RUNS-th the refusals count (a wave that does not
# end).
WAVE_RUNS_PREFIX: Final = "waves:"
MAX_WAVE_RUNS: Final = 4
# A finished discovery is repeated after this long (D-22).
REDISCOVERY_SECONDS: Final = 7 * 86400
# After a restart the source starts from an inventory up to this old.
INVENTORY_START_SECONDS: Final = 7 * 86400
# The parts that feed entities, read first and in this order.
CORE_ROOTS: Final = (
    "/heatingCircuits",
    "/dhwCircuits",
    "/heatSources",
    "/zones",
    "/system",
    "/notifications",
)
# At most this many folders under /recordings are read in one discovery.
MAX_SERIES_FOLDERS: Final = 32
_FOLDER: Final = "RefEnum"


@dataclass(frozen=True, slots=True)
class PlantShape:
    """The circuits a plant has, for the first read plan (plan 3.11)."""

    heating_circuits: int
    dhw_circuits: int
    zones: int = 0


# The first build without an inventory assumes two heating circuits; after
# the first discovery the read plan is built once more with the real counts.
ASSUMED_SHAPE: Final = PlantShape(heating_circuits=2, dhw_circuits=1)
_SHAPE: Final = {
    "heatingCircuitId": "heating_circuits",
    "dhwCircuitId": "dhw_circuits",
    "zoneId": "zones",
}


def inventory_usable(age_seconds: int | None) -> bool:
    """Whether the runtime source starts from the inventory after a restart
    (at most seven days old) instead of waiting for a discovery."""
    return age_seconds is not None and 0 <= age_seconds <= INVENTORY_START_SECONDS


def needs_rebuild(
    built_with: PlantShape,
    discovered: PlantShape | None,
    *,
    built_counts: Mapping[PollGroup, int] | None = None,
    counts: Mapping[PollGroup, int] | None = None,
) -> bool:
    """Whether the read plan is built once more: the discovery found another
    shape than the one the plan was built with, or (plan 3.11) other numbers
    of paths per group (``counts`` of a complete discovery against the
    ``built_counts`` the plan was computed with)."""
    if counts is not None and built_counts is not None:
        wanted = {group: count for group, count in counts.items() if count}
        built = {group: count for group, count in built_counts.items() if count}
        if wanted != built:
            return True
    return discovered is not None and discovered != built_with


def core_subset(paths: Iterable[str]) -> Subset:
    """The subset of a discovery request for the gate (plan 3.12): core when
    every path lies under a root of the core parts (basicInfo, the ID
    folders and the parts of circuits, heat sources, zones and faults),
    else all; in level low only the core parts are asked."""
    return (
        Subset.CORE
        if all("/" + path.split("/")[1] in CORE_ROOTS for path in paths)
        else Subset.ALL
    )


class DiscoveryReader(Protocol):
    """The requests of the discovery (the provider of the Open Web API)."""

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        purpose: Purpose | None = None,
        subset: Subset = Subset.ALL,
    ) -> Resource: ...

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        purpose: Purpose | None = None,
        subset: Subset = Subset.ALL,
    ) -> tuple[BatchItemResult, ...]: ...


class ProgressStore(Protocol):
    """Where the progress of one pair (access, gateway) is kept."""

    def load(self) -> tuple[str, ...]: ...

    def save(self, done: Sequence[str]) -> None: ...


class GateProgressStore(Protocol):
    """The part of the store of the request gate that keeps the progress."""

    def discovery_progress(
        self, entry_id: str, connection_id: str, epoch: int, gateway_id: str
    ) -> tuple[str, ...]: ...

    def set_discovery_progress(
        self,
        entry_id: str,
        connection_id: str,
        epoch: int,
        gateway_id: str,
        done: Iterable[str],
    ) -> None: ...


class GateStoreProgress:
    """The progress in the store of the request gate (``discovery_progress``
    of ``request_gate_store``), for one access epoch and gateway."""

    def __init__(
        self,
        store: GateProgressStore,
        entry_id: str,
        connection_id: str,
        epoch: int,
        gateway_id: str,
    ) -> None:
        self._store = store
        self._key = (entry_id, connection_id, epoch, gateway_id)

    def load(self) -> tuple[str, ...]:
        return self._store.discovery_progress(*self._key)

    def save(self, done: Sequence[str]) -> None:
        self._store.set_discovery_progress(*self._key, done)


@dataclass(slots=True)
class DiscoveryResult:
    """What one run did: ``complete``, ``deferred`` (the gate held a request
    back), ``failed`` (an error ended it) or ``not_due``."""

    state: str
    found: dict[str, Resource] = field(default_factory=dict)
    sent: int = 0
    reason: str | None = None
    shape: PlantShape | None = None
    # RV-OA-LL rounds 14, 15: the answers of each bulk query of leaves; the
    # source judges their refusals (403, 404, 406) like the refusal of its
    # own reading (``judged_refusals``).
    leaf_answers: list[tuple[BatchItemResult, ...]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Layout:
    """What the specification says of the folders and leaves (per catalog)."""

    # A path parameter: its folder template and the IDs it may have.
    folders: Mapping[str, tuple[str, frozenset[str]]]
    leaves: tuple[ResourceDefinition, ...]


def _path_parameters(definition: ResourceDefinition) -> list[str]:
    return [p.name for p in definition.parameters if p.location == "path"]


@cache
def _layout(catalog: WebCatalog) -> _Layout:
    definitions = catalog.reads.definitions
    folder_templates = {
        item.template for item in definitions if _FOLDER in item.response_schemas
    }
    options: dict[str, set[str]] = {}
    folders: dict[str, str] = {}
    for item in definitions:
        if item.template.startswith(RECORDINGS_PATH):
            continue
        for parameter in item.parameters:
            if parameter.location != "path":
                continue
            options.setdefault(parameter.name, set()).update(
                str(value) for value in parameter.options
            )
            marker = "/{" + parameter.name + "}"
            parent = item.template.split(marker, 1)[0]
            if (
                parent in folder_templates
                and parent + marker in folder_templates
                and len(parent) < len(folders.get(parameter.name, parent + "/"))
            ):
                folders[parameter.name] = parent
    leaves = tuple(
        item
        for item in definitions
        if _FOLDER not in item.response_schemas
        and not item.template.startswith(RECORDINGS_PATH)
        and item.template not in (BASIC_INFO_PATH, QUERY_PATH)
    )
    return _Layout(
        {name: (folders[name], frozenset(options[name])) for name in folders},
        leaves,
    )


def _part(definition: ResourceDefinition, path: str) -> str:
    """The part of a leaf: a circuit, a heat source, a zone … with its ID,
    otherwise the first segment of its path."""
    names = _path_parameters(definition)
    if names:
        depth = definition.template.split("{" + names[0] + "}", 1)[0].count("/")
        return "/".join(path.split("/")[: depth + 1])
    return "/" + path.split("/")[1]


def _part_order(part: str) -> tuple[int, str]:
    root = "/" + part.split("/")[1]
    rank = CORE_ROOTS.index(root) if root in CORE_ROOTS else len(CORE_ROOTS)
    return (rank, part)


def recording_series(
    resources: Mapping[str, Resource], known: Collection[str]
) -> frozenset[str]:
    """The series a plant has: the known series the folders under
    ``/recordings`` list (stored in the inventory by the discovery)."""
    wanted = frozenset(known)
    return frozenset(
        reference.path
        for path, resource in resources.items()
        if path == RECORDINGS_PATH or path.startswith(RECORDINGS_PATH + "/")
        for reference in resource.references
        if reference.path in wanted
    )


class OpenWebApiDiscovery:
    """The discovery of one gateway through one access (module docstring)."""

    def __init__(
        self,
        reader: DiscoveryReader,
        catalog: WebCatalog,
        gateway_id: str,
        progress: ProgressStore,
        *,
        series_paths: Collection[str],
        on_found: Callable[[Mapping[str, Resource]], None] | None = None,
        note_search: Callable[[bool], None] | None = None,
        wall_clock: Callable[[], float] = time.time,
        held: Callable[[], Collection[str]] = tuple,
        refused: Callable[[], Collection[str]] = tuple,
    ) -> None:
        self._reader = reader
        self._catalog = catalog
        self._layout = _layout(catalog)
        self._gateway_id = gateway_id
        self._progress = progress
        self._series_paths = frozenset(series_paths)
        self._on_found = on_found
        self._note_search = note_search
        self._wall = wall_clock
        # The paths with a description standing for them (X150, the same
        # judgement as ``judged_refusals``).
        self._held = held
        # The paths the source refused: a continuation leaves them out, the
        # first run and the weekly one ask them (a find takes the refusal
        # back), the source asks them again after its retry time.
        self._refused = refused

    def __repr__(self) -> str:
        return "<OpenWebApiDiscovery>"

    # ------------------------------------------------------------ state
    def _done(self) -> list[str]:
        return list(self._progress.load())

    def completed_at(self) -> float | None:
        """The wall time the last discovery ended, None before."""
        for item in self._done():
            if item.startswith(COMPLETE_PREFIX):
                try:
                    return float(item.removeprefix(COMPLETE_PREFIX))
                except ValueError:
                    return None
        return None

    def due(self, *, firmware_changed: bool = False, requested: bool = False) -> bool:
        """Whether a discovery is to run: one not finished goes on; a
        finished one is repeated weekly, after a firmware change and on
        request (D-22)."""
        if firmware_changed or requested:
            return True
        finished = self.completed_at()
        return finished is None or self._wall() - finished >= REDISCOVERY_SECONDS

    def open_paths(self) -> tuple[str, ...]:
        """The folders and leaves a finished run left open after a wave (X150):
        the search of missing parts asks them again (not the refused ones)."""
        done = set(self._done())
        if self.completed_at() is None or not any(
            item.startswith(WAVE_RUNS_PREFIX) for item in done
        ):
            return ()
        ids, refused = self.ids(), self._refused()
        return (
            *itertools.chain.from_iterable(self._ready(ids).values()),
            *(
                path
                for part, path in self.plan(ids)
                if f"{PART_PREFIX}{part}" not in done and path not in refused
            ),
        )

    def _ready(self, ids: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
        """The folders of each path parameter not resolved yet whose own
        parameters are known."""
        ready: dict[str, list[str]] = {}
        for name, (template, _options) in sorted(self._layout.folders.items()):
            if name in ids:
                continue
            inner = [item.split("}", 1)[0] for item in template.split("{")[1:]]
            if any(item not in ids for item in inner):
                continue
            ready[name] = _expand(template, {key: ids[key] for key in inner})
        return ready

    def ids(self) -> dict[str, tuple[str, ...]]:
        """The IDs found so far, per path parameter."""
        found: dict[str, list[str]] = {}
        done = self._done()
        for item in done:
            if item.startswith(IDS_PREFIX):
                found.setdefault(item.removeprefix(IDS_PREFIX), [])
        for item in done:
            if item.startswith(ID_PREFIX):
                name, _, value = item.removeprefix(ID_PREFIX).partition("=")
                if name in found and value:
                    found[name].append(value)
        return {name: tuple(values) for name, values in found.items()}

    def shape(self) -> PlantShape | None:
        """The shape the discovery found; None before its circuits are known."""
        ids = self.ids()
        if "heatingCircuitId" not in ids or "dhwCircuitId" not in ids:
            return None
        return PlantShape(
            **{field: len(ids.get(name, ())) for name, field in _SHAPE.items()}
        )

    # ------------------------------------------------------------ run
    async def async_run(self, *, fresh: bool = False) -> DiscoveryResult:
        """One run: goes on from the progress, or starts anew when ``fresh``
        (firmware change, request) or the last discovery is a week old."""
        done = self._done()
        finished = self.completed_at()
        if fresh or (
            finished is not None and self._wall() - finished >= REDISCOVERY_SECONDS
        ):
            done, finished = [], None
            self._progress.save(done)
        elif finished is not None and not self.open_paths():
            return DiscoveryResult("not_due", shape=self.shape())
        result = DiscoveryResult("complete")
        try:
            # A finished run goes on with the parts a wave left open.
            await self._run(done, result, continuing=finished is not None)
        except RequestDeferred:
            # Not sent (plan 3.12): no failure; the next run goes on.
            result.state, result.reason = "deferred", "deferred"
        except _Incomplete:
            # An entry without a final answer: its folder or part stays
            # unmarked, the next run asks it again.
            result.state, result.reason = "failed", "incomplete"
        except PointTError as err:
            result.state, result.reason = "failed", type(err).__name__
            _LOGGER.debug("The discovery ended early: %s", type(err).__name__)
        result.shape = self.shape()
        return result

    async def _run(
        self, done: list[str], result: DiscoveryResult, *, continuing: bool
    ) -> None:
        """One run; ``continuing``: the continuation of a finished run with
        the parts a wave left open (X150). It asks with the purpose of the
        discovery (E-U5: the slot of a recovery probe stays for the probe of
        the pause), leaves the refused paths out, sets no new complete mark
        and notes no search (F-59)."""
        if BASIC not in done:
            await self._basic(result)
            self._mark(done, BASIC)
        # X150: whether refusals in a wave still leave their folder or part
        # open in this run (the MAX_WAVE_RUNS-th run in a wave takes them).
        runs = sum(item.startswith(WAVE_RUNS_PREFIX) for item in done) + 1
        waves = _Waves(self._held(), runs < MAX_WAVE_RUNS)
        try:
            ids = await self._resolve(done, result, waves)
            answered = await self._leaves(done, ids, result, waves, continuing)
        finally:
            if waves.met:
                self._mark(done, f"{WAVE_RUNS_PREFIX}{runs}")
        if SERIES not in done:
            await self._series(result)
            self._mark(done, SERIES)
        if continuing:
            return
        self._mark(done, f"{COMPLETE_PREFIX}{int(self._wall())}")
        if self._note_search is not None and answered is not None:
            self._note_search(answered == 0)

    def _mark(self, done: list[str], item: str) -> None:
        if item not in done:
            done.append(item)
        self._progress.save(done)

    def _found(self, result: DiscoveryResult, found: Mapping[str, Resource]) -> None:
        if not found:
            return
        result.found.update(found)
        if self._on_found is not None:
            self._on_found(dict(found))

    async def _basic(self, result: DiscoveryResult) -> None:
        """``/system/basicInfo`` is always read alone (G2)."""
        try:
            resource = await self._reader.get_resource(
                self._gateway_id,
                BASIC_INFO_PATH,
                purpose=Purpose.DISCOVERY,
                subset=Subset.CORE,
            )
        except ResourceError:
            result.sent += 1
            return
        result.sent += 1
        self._found(result, {BASIC_INFO_PATH: resource})

    async def _query(
        self,
        paths: Sequence[str],
        result: DiscoveryResult,
        *,
        subset: Subset,
    ) -> tuple[BatchItemResult, ...]:
        answered = await self._reader.query(
            self._gateway_id, list(paths), purpose=Purpose.DISCOVERY, subset=subset
        )
        result.sent += 1
        self._found(
            result,
            {
                item.path: item.resource
                for item in answered
                if item.resource is not None
            },
        )
        return answered

    async def _resolve(
        self,
        done: list[str],
        result: DiscoveryResult,
        waves: _Waves,
    ) -> dict[str, tuple[str, ...]]:
        """The IDs of every path parameter from their folders, folders of one
        level in bulk queries of up to ten; a folder refused in a wave stays
        open (``open_paths``)."""
        ids = self.ids()
        folders = self._layout.folders
        opened: set[str] = set()
        while True:
            ready = {
                name: paths
                for name, paths in self._ready(ids).items()
                if name not in opened
            }
            if not ready:
                break
            wanted = list(dict.fromkeys(itertools.chain(*ready.values())))
            listed: dict[str, list[str]] = {}
            pending: set[str] = set()
            answers = []
            for start in range(0, len(wanted), MAX_QUERY_PATHS):
                # The ID folders belong to the core parts.
                answered = await self._query(
                    wanted[start : start + MAX_QUERY_PATHS],
                    result,
                    subset=Subset.CORE,
                )
                answers.append(answered)
                for item in answered:
                    if not _final(item):
                        pending.add(item.path)
                    if item.resource is not None:
                        listed[item.path] = [
                            reference.path for reference in item.resource.references
                        ]
            waved = waves.refused(answers)
            incomplete = False
            for name, paths in ready.items():
                if pending.intersection(paths):
                    # A folder without a final answer: no IDs taken from it.
                    incomplete = True
                    continue
                if waved.intersection(paths):
                    opened.add(name)  # no IDs taken from a wave
                    continue
                allowed = folders[name][1]
                values = tuple(
                    dict.fromkeys(
                        child.rsplit("/", 1)[1]
                        for path in paths
                        for child in listed.get(path, ())
                        if child.rsplit("/", 1)[0] == path
                        and child.rsplit("/", 1)[1] in allowed
                    )
                )
                ids[name] = values
                # One item per ID (an item of the store holds 256 characters).
                done.extend(f"{ID_PREFIX}{name}={value}" for value in values)
                self._mark(done, f"{IDS_PREFIX}{name}")
            if incomplete:
                raise _Incomplete
        return ids

    def plan(self, ids: Mapping[str, Sequence[str]]) -> list[tuple[str, str]]:
        """Every leaf of the positive list with the IDs found, as (part,
        path), the parts that feed entities first."""
        leaves: list[tuple[str, str]] = []
        for definition in self._layout.leaves:
            names = _path_parameters(definition)
            allowed = {
                p.name: {str(option) for option in p.options}
                for p in definition.parameters
                if p.location == "path"
            }
            values = {
                name: tuple(
                    value
                    for value in ids.get(name, ())
                    if not allowed[name] or value in allowed[name]
                )
                for name in names
            }
            if any(not values[name] for name in names):
                continue
            for path in _expand(definition.template, values):
                if self._catalog.allows("GET", path):
                    leaves.append((_part(definition, path), path))
        leaves = list(dict.fromkeys(leaves))
        leaves.sort(key=lambda item: _part_order(item[0]))
        return leaves

    async def _leaves(
        self,
        done: list[str],
        ids: Mapping[str, Sequence[str]],
        result: DiscoveryResult,
        waves: _Waves,
        continuing: bool,
    ) -> int | None:
        """The leaves in bulk queries of up to ten; a part is done once each
        of its leaves answered for good (``_final``), and not refused in a
        wave (``_open_after_wave``, also when a request is held back).
        Returns how many leaves this run found (None when every part was done
        before)."""
        refused = self._refused() if continuing else ()
        pending = [
            (part, path)
            for part, path in self.plan(ids)
            if f"{PART_PREFIX}{part}" not in done and path not in refused
        ]
        if not pending:
            return None
        left: dict[str, int] = {}
        for part, _path in pending:
            left[part] = left.get(part, 0) + 1
        found = 0
        unfinished: set[str] = set()
        # Bundles of ten here only for the marks of the progress: the provider
        # keeps the limit of a bulk query itself. The core parts come first and
        # are never bundled with the rest (level low asks only them).
        core = [item for item in pending if core_subset((item[1],)) is Subset.CORE]
        rest = [item for item in pending if item not in core]
        chunks = [
            (items[start : start + MAX_QUERY_PATHS], subset)
            for items, subset in ((core, Subset.CORE), (rest, Subset.ALL))
            for start in range(0, len(items), MAX_QUERY_PATHS)
        ]
        try:
            for chunk, subset in chunks:
                answered = await self._query(
                    [path for _part, path in chunk], result, subset=subset
                )
                found += sum(item.resource is not None for item in answered)
                result.leaf_answers.append(answered)
                final = {item.path for item in answered if _final(item)}
                for part, path in chunk:
                    left[part] -= 1
                    if path not in final:
                        unfinished.add(part)
                    if left[part] == 0 and part not in unfinished:
                        done.append(f"{PART_PREFIX}{part}")
                self._progress.save(done)
        finally:
            # Also when the gate holds the rest back (RV-OA-LL round 21 A-1).
            self._open_after_wave(done, pending, result, waves)
        if unfinished:
            # The other parts are done; these are asked again next run.
            raise _Incomplete
        return found

    def _open_after_wave(
        self,
        done: list[str],
        pending: Sequence[tuple[str, str]],
        result: DiscoveryResult,
        waves: _Waves,
    ) -> None:
        """X150: a part with a leaf refused in a wave stays open (its mark
        goes, ``open_paths``)."""
        refused = waves.refused(result.leaf_answers)
        parts = {f"{PART_PREFIX}{part}" for part, path in pending if path in refused}
        if parts:
            done[:] = [item for item in done if item not in parts]
            self._progress.save(done)

    async def _series(self, result: DiscoveryResult) -> None:
        """The folders under /recordings, one request each, down only to the
        series the integration knows."""
        queue = [RECORDINGS_PATH]
        seen: set[str] = set()
        while queue and len(seen) < MAX_SERIES_FOLDERS:
            folder = queue.pop(0)
            if folder in seen:
                continue
            seen.add(folder)
            try:
                resource = await self._reader.get_resource(
                    self._gateway_id, folder, purpose=Purpose.DISCOVERY
                )
            except ResourceError:
                result.sent += 1
                continue
            result.sent += 1
            self._found(result, {folder: resource})
            for reference in resource.references:
                child = reference.path
                if child in self._series_paths or child in seen:
                    continue
                if self._folder(child) and any(
                    known.startswith(child + "/") for known in self._series_paths
                ):
                    queue.append(child)

    def _folder(self, path: str) -> bool:
        try:
            request = self._catalog.reads.request_for_path(path)
        except LocalResourceError:
            return False
        return _FOLDER in request.definition.response_schemas


@dataclass(slots=True)
class _Waves:
    """X150 in one run: the paths with a description standing for them, and
    whether a refusal in a wave still leaves its folder or part open."""

    held: Collection[str]
    open: bool
    met: bool = False

    def refused(self, answers: Sequence[tuple[BatchItemResult, ...]]) -> set[str]:
        """The paths refused in a wave among these answers (the folders of one
        level, the leaves of a run): only when all of them together are a
        wave, as ``judged_refusals`` judges a whole run. A query without data
        among answering ones leaves nothing open (its refusals wait in doubt,
        round 15): the run as a whole answered. None once the refusals count."""
        every = tuple(item for answered in answers for item in answered)
        if _wave(every, self.held) is None:
            return set()
        refused = {item.path for item in every if _refusal(item)}
        self.met = self.met or bool(refused)
        return refused if self.open else set()


class _Incomplete(Exception):
    """An entry of a bulk answer without a final answer (left out, doubled,
    a server error): its folder or part is asked again in the next run."""


def _final(item: BatchItemResult) -> bool:
    """Whether an entry answered for good: a resource, or a refusal that the
    next run would get as well (403, 404, a path not offered, another 4xx
    but a timeout or a rate limit)."""
    if item.resource is not None:
        return True
    if isinstance(item.error, (ResourceNotFound, ResourceForbidden, PathNotOffered)):
        return True
    status = item.status
    if status is None or status in (408, 429):
        return False
    return 400 <= status < 500


def _refusal(item: BatchItemResult) -> bool:
    """Whether an entry is a refusal of the reading (403, 404, 406): no
    resource and the Open Web API says it does not give the path."""
    if item.resource is not None:
        return False
    if isinstance(item.error, (ResourceNotFound, ResourceForbidden)):
        return True
    return item.status in (403, 404, 406)


def judged_refusals(
    result: DiscoveryResult, held: Collection[str]
) -> tuple[set[str], set[str]]:
    """RV-OA-LL round 15 (X150, P21.9): the leaves of a run the Open Web API
    refused, and those whose refusal came in a wave. The answers are judged
    like the requests of a cycle (``without_waves``; ``held``: the paths
    with a description standing for them): the leaves of the whole run
    together, then each query. A wave (a 404 of at least three described
    paths with no data anywhere, or 406 for every reading) follows a power
    cut or a gateway timeout and says nothing about a single path; the
    queries of a run mostly hold leaves the plant does not have, so a wave
    shows over the whole run rather than in one query."""
    every = tuple(item for answered in result.leaf_answers for item in answered)
    queries = [every] if _wave(every, held) is not None else result.leaf_answers
    refused: set[str] = set()
    waved: set[str] = set()
    for answered in queries:
        judged, _kind = without_waves(answered, _held(answered, held))
        for item, after in zip(answered, judged, strict=True):
            if _refusal(after):
                refused.add(item.path)
            elif _refusal(item):
                waved.add(item.path)
    return refused, waved


def _held(
    answered: tuple[BatchItemResult, ...], held: Collection[str]
) -> frozenset[str]:
    return frozenset(item.path for item in answered if item.path in held)


def _wave(answered: tuple[BatchItemResult, ...], held: Collection[str]) -> str | None:
    """The kind of the wave of these answers (``without_waves``), or None."""
    return without_waves(answered, _held(answered, held))[1]


def _expand(template: str, values: Mapping[str, Iterable[str]]) -> list[str]:
    names = [name for name in values if "{" + name + "}" in template]
    return [
        template.format_map(dict(zip(names, combination, strict=True)))
        for combination in itertools.product(*(tuple(values[name]) for name in names))
    ]
