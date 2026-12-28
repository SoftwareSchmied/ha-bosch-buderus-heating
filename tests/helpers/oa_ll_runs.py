"""Long runs of the coordinator of the Open Web API (package OA-LL, gate
G-W5, plan 8.1 "Budget-Laeufe").

A long run is the mode harness of OA-T1c (tests/helpers/mode_harness.py):
one config entry in O or OL with its coordinator, the simulator of OA-T0
(tests/helpers/open_web_api_server.py) and Home Assistant's timers on one
test clock (SteadyClock with LoopBridge); nothing goes to a network and
nothing waits in real time. The source of the Open Web API stays dark until
OA-ON (managed_open_web_api.source_offered); a long run switches it on for
the test only, as tests/test_open_web_api_source.py does. Nothing of the
shared helpers is changed: the harness gets its simulator and its booked
session as attributes of its own instance.

What a run measures:

- ``RequestBook``: every request a client of the entry sent to the
  simulator, with the purpose of its ticket of the request gate (the
  counter per purpose), the path and the paths of a bulk query;
- ``sliding_max``: the most requests in any window of 24 h (or another
  width), sliding over every request time;
- ``too_many``: the 429 answers of the simulator;
- ``freshness_gaps``: the longest time without an answer for each path;
- ``track_served_exits``: each reading of OL that leaves the slower cloud
  rate, with the source it is shown from then, the age of its local value
  and the state of the local access;
- ``restart_home_assistant``: a new start of Home Assistant inside one test
  (the stores write what waits, as at a stop, and the next run builds the
  gate and the stores again from the files).

A larger plant (4 heating circuits, 2 hot water circuits, zones) comes from
``large_plant``: the synthetic K40 plant of the simulator with its circuits
copied under other IDs (no value of a real plant). ``PairedLocal`` is the
local interface of a plant as the gateway has it (its paired readings);
in a run with it the reads due within a step run in that step (draining:
the time change fires again at the same instant; the local scheduler starts
each next pass with a timer of its own).

The tools of the runs: ``known_gap`` (a strict expected failure with its
owner) and ``slow_callbacks`` (the callbacks that hold the event loop).

BBH_LONG_RUN_REPORT=<file> appends one JSON line per measured run (the
values of the report OA-LL: requests per purpose, the most in 24 h, the
intervals of the plan).
"""

from __future__ import annotations

import asyncio
import bisect
import copy
import importlib
import json
import os
import sys
import time
from collections import Counter
from collections.abc import (
    AsyncIterator,
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
)
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qsl, urlsplit

import pytest
from homeassistant import loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame

from custom_components.bosch_buderus_heating import (
    cloud_pauses,
    local_budget,
    managed_open_web_api,
    request_gate,
    request_gate_store,
)
from custom_components.bosch_buderus_heating.local_api.models import ScalarValue
from custom_components.bosch_buderus_heating.local_polling.inventory import late_after
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.local_selection import eligible_path
from custom_components.bosch_buderus_heating.local_transport import LocalTransportError
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.fake_clock import LoopBridge
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    LocalServer,
    ModeHarness,
    mode_harness,
)
from tests.helpers.open_web_api_server import (
    GATEWAYS,
    QUERY,
    SimGateway,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.models.configuration_model import KEY
from tests.test_local_polling import missing, success

DAY: Final = 86400.0
# q of the pinned contracts (default: 1000 per 24 h).
QUOTA: Final = 1000
# The clock step of a long run: the wake-up of every read plan (60 s).
STEP: Final = 60.0
# The clock step of a run with a local access: the reads due within a step
# run in it (draining), so the step of the read plans serves as well.
LOCAL_STEP: Final = STEP
REPORT: Final = "BBH_LONG_RUN_REPORT"
# The test plugin of Home Assistant (renamed with HA 2026.12).
TEST_PLUGINS: Final = (
    "pytest_homeassistant.common",
    "pytest_homeassistant_custom_component.common",
)
# The readings a heating or hot water circuit of the larger plant shows.
CIRCUIT_READINGS: Final = (
    "currentRoomSetpoint",
    "roomtemperature",
    "actualHumidity",
)
HOT_WATER_READINGS: Final = (
    "currentSetpoint",
    "outTemp",
    "volumeFlow",
    "currentFriwaSupplyTemperature",
)
# Readings of the heat source a larger plant shows as well.
SOURCE_READINGS: Final = (
    "/heatSources/actualSupplyTemperature",
    "/heatSources/hs1/supplyFlowCondenserTemp",
    "/heatSources/hs1/returnFlowTemp",
    "/heatSources/hs1/refrigerant/compressorTemp",
    "/heatSources/hs1/refrigerant/suctionGasTemp",
    "/heatSources/hs1/refrigerant/highPressureTemp",
    "/heatSources/hs1/refrigerant/lowPressureTemp",
    "/heatSources/hs1/refrigerant/liquidPipeHeatingTemp",
    "/heatSources/sensors/evaporatorTemp_tl1",
    "/heatSources/sensors/evaporatorTemp_tl2",
)
# The most rounds of firing the time change again within one step
# (draining); a round that starts no local read ends it. An entry in L
# still searching its local catalog starts several hundred reads a step;
# a lower bound would hold back its regular reads.
DRAIN_ROUNDS: Final = 1000
DRAIN_SLACK: Final = timedelta(milliseconds=10)
# The most answers of one reading at one time of the clock (a regular read
# and a refresh may meet within one step).
SAME_TIME_ANSWERS: Final = 3


# The answers of the local tests (untyped factories).
answered: Final[Callable[..., ReadResult]] = success
not_found: Final[Callable[..., ReadResult]] = missing
# What the local interface of a plant answers besides its paired readings:
# the identity of the gateway and of the system.
IDENTITY_PATHS: Final = frozenset(
    {
        "/gateway/brand",
        "/gateway/versionFirmware",
        "/gateway/versionHardware",
        "/system/basicInfo",
        "/system/type",
    }
)


@dataclass(frozen=True, slots=True)
class Sent:
    """One request a client of the entry sent to the simulator."""

    at: float
    purpose: str | None
    method: str
    path: str
    paths: tuple[str, ...] = ()


@dataclass(slots=True)
class RequestBook:
    """Every request to the simulator with the purpose of its ticket."""

    clock: Any
    rows: list[Sent] = field(default_factory=list)

    @classmethod
    def attach(cls, harness: ModeHarness) -> RequestBook:
        """Count the requests of every client the harness builds from now on
        (set before the harness starts)."""
        book = cls(harness.clock)
        simulator = harness.simulator
        counted = simulator.counted_session

        def session(inner: Any) -> Any:
            return _BookedSession(counted(inner), book, simulator.base_url)

        simulator.counted_session = session  # type: ignore[method-assign, assignment]
        return book

    def note(self, method: str, url: str, params: Any) -> None:
        """Book one request with the purpose of the ticket it is sent under."""
        ticket = request_gate._TICKET.get()
        purpose = None if ticket is None else str(ticket.purpose)
        path = below_gateway(url)
        paths: tuple[str, ...] = ()
        if path == QUERY:
            query = params if isinstance(params, Mapping) else None
            paths = uris(
                query.items() if query is not None else parse_qsl(urlsplit(url).query)
            )
        self.rows.append(Sent(self.clock.monotonic(), purpose, method, path, paths))

    def gateway_rows(
        self, since: float | None = None, until: float | None = None
    ) -> list[Sent]:
        """The requests to the gateway within [since, until) (the list of
        gateways is a request of the platform and costs nothing)."""
        return [
            row
            for row in self.rows
            if row.path != GATEWAYS
            and (since is None or row.at >= since)
            and (until is None or row.at < until)
        ]

    def by_purpose(
        self, since: float | None = None, until: float | None = None
    ) -> Counter[str]:
        """The counter per purpose ("none": no ticket, a fault of the run)."""
        return Counter(row.purpose or "none" for row in self.gateway_rows(since, until))

    def times(
        self, since: float | None = None, until: float | None = None
    ) -> list[float]:
        return [row.at for row in self.gateway_rows(since, until)]


def below_gateway(url: str) -> str:
    """The path of a request below its gateway (or the platform path)."""
    path = urlsplit(url).path
    if path.startswith(GATEWAYS + "/"):
        return "/" + path[len(GATEWAYS) + 1 :].partition("/")[2]
    return path


def uris(query: Iterable[tuple[Any, Any]]) -> tuple[str, ...]:
    """The paths of a bulk query in the order of their numbers."""
    found = {
        int(str(name)[3:]): str(value)
        for name, value in query
        if str(name).startswith("uri") and str(name)[3:].isdigit()
    }
    return tuple(found[index] for index in sorted(found))


class _BookedSession:
    """The counted session of the simulator; each request booked first."""

    def __init__(self, inner: Any, book: RequestBook, base_url: str) -> None:
        self._inner, self._book, self._base_url = inner, book, base_url

    def request(self, method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        if str(url).startswith(self._base_url):
            self._book.note(method, str(url), kwargs.get("params"))
        return self._inner.request(method, url, *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def sliding_max(times: Iterable[float], width: float = DAY) -> tuple[int, float]:
    """The most requests in any window [t, t + width) and its start t; the
    windows that matter start at a request, so every request time is tried."""
    ordered = sorted(times)
    best, start = 0, ordered[0] if ordered else 0.0
    for index, moment in enumerate(ordered):
        count = bisect.bisect_left(ordered, moment + width, lo=index) - index
        if count > best:
            best, start = count, moment
    return best, start


def too_many(simulator: SimulatedOpenWebApi, since: float | None = None) -> int:
    """The 429 answers of the simulator (from a time of the clock on)."""
    return sum(
        1
        for entry in simulator.journal
        if entry.status == 429 and (since is None or entry.monotonic >= since)
    )


def freshness_gaps(
    simulator: SimulatedOpenWebApi,
    paths: Iterable[str],
    *,
    since: float,
    until: float,
) -> dict[str, float]:
    """For each path the longest time without an answer for it within
    [since, until]: from the start to the first answer, between two answered
    requests that held it and from the last one to the end."""
    answered: dict[str, list[float]] = {path: [] for path in paths}
    for entry in simulator.journal:
        if entry.status != 200 or not since <= entry.monotonic <= until:
            continue
        held = entry.paths or ((entry.resource,) if entry.resource else ())
        for path in held:
            if path in answered:
                answered[path].append(entry.monotonic)
    gaps = {}
    for path, moments in answered.items():
        points = [since, *sorted(moments), until]
        gaps[path] = max(later - earlier for earlier, later in pairwise(points))
    return gaps


def large_plant(
    gateway_id: str = GATEWAY_ID,
    gateway_type: str = "k40",
    *,
    heating: int = 4,
    dhw: int = 2,
    zones: int = 2,
    sources: int = 1,
) -> SimGateway:
    """The synthetic plant of the simulator with ``heating`` heating
    circuits, ``dhw`` hot water circuits, ``zones`` zones and ``sources``
    heat sources: the documents of hc1, dhw1 and hs1 copied under the other
    IDs (values unchanged, all synthetic), each zone with the operation mode
    and the setpoint of hc1."""
    gateway = default_gateway(gateway_id, gateway_type)
    documents = dict(gateway.documents)
    for prefix, name, count in (
        ("/heatingCircuits", "hc", heating),
        ("/dhwCircuits", "dhw", dhw),
    ):
        ids = [f"{name}{number}" for number in range(1, count + 1)]
        first = f"{prefix}/{ids[0]}/"
        for other in ids[1:]:
            for path, document in documents.items():
                if path.startswith(first):
                    new = f"{prefix}/{other}/" + path[len(first) :]
                    gateway.add({**copy.deepcopy(document), "id": new})
        folder = documents.get(prefix)
        if folder is not None:
            gateway.add(
                {
                    **copy.deepcopy(folder),
                    "references": [
                        {
                            "id": f"{prefix}/{item}",
                            "uri": "{baseUrl}" + prefix + "/" + item,
                        }
                        for item in ids
                    ],
                }
            )
    # Readings each circuit of a larger plant has beside its controls (the
    # specification names them; the synthetic plant shows none): floats
    # made from a measured reading of the plant.
    reading = documents["/heatSources/returnTemperature"]
    for prefix, name, count, leaves in (
        ("/heatingCircuits", "hc", heating, CIRCUIT_READINGS),
        ("/dhwCircuits", "dhw", dhw, HOT_WATER_READINGS),
    ):
        for number in range(1, count + 1):
            for leaf in leaves:
                path = f"{prefix}/{name}{number}/{leaf}"
                gateway.add({**copy.deepcopy(reading), "id": path})
    for path in SOURCE_READINGS:
        gateway.add({**copy.deepcopy(reading), "id": path})
    first_source = "/heatSources/hs1/"
    for number in range(2, sources + 1):
        for path, document in dict(gateway.documents).items():
            if path.startswith(first_source):
                new = f"/heatSources/hs{number}/" + path[len(first_source) :]
                gateway.add({**copy.deepcopy(document), "id": new})
    for number in range(1, zones + 1):
        for leaf, source in (
            ("heating/operationMode", "/heatingCircuits/hc1/operationMode"),
            ("heating/manualRoomSetpoint", "/heatingCircuits/hc1/manualRoomSetpoint"),
        ):
            path = f"/zones/zn{number}/{leaf}"
            gateway.add({**copy.deepcopy(documents[source]), "id": path})
    return gateway


def paired_paths(plant: SimGateway) -> frozenset[str]:
    """The readings of the plant its local interface supplies as well (the
    paired readings, local_selection.eligible_path)."""
    return frozenset(path for path in plant.documents if eligible_path(path))


class PairedLocal(LocalServer):
    """The local interface of a plant as the gateway has it: the paired
    readings of the plant (with the value and unit of its cloud document)
    and the identity paths answer, every other path is not found. The
    LocalServer of the harness answers every path the local catalog knows,
    so the local plan of a run would hold well over a hundred readings a
    minute and none of them would stay current (RV-OA-LL W-1)."""

    def __init__(self, plant: SimGateway) -> None:
        super().__init__()
        self.answers: dict[str, tuple[Any, str | None]] = {
            path: (
                plant.documents[path].get("value"),
                plant.documents[path].get("unitOfMeasure"),
            )
            for path in paired_paths(plant)
        }
        self.answers.update(
            (path, (21, None)) for path in IDENTITY_PATHS - self.answers.keys()
        )
        self.read_times: list[float] = []
        # The time of the clock of the last answer of each path, the answers
        # of each path at that time, and each path answered more than
        # SAME_TIME_ANSWERS times at one time (no local period is 0).
        self.answered_at: dict[str, float] = {}
        self.answers_at_once: dict[str, int] = {}
        self.repeated: list[tuple[float, str]] = []
        self.down = False
        self.failed = 0

    async def probe(
        self, context: Any, token: Any, binding: Any, *, is_current: Any, budget: Any
    ) -> Any:
        if self.down:
            self.failed += 1
            raise LocalTransportError(TransportFailure.TIMEOUT)
        return await super().probe(
            context, token, binding, is_current=is_current, budget=budget
        )

    def client(self, clock: Any) -> type:
        server = self
        base: Any = super().client(clock)

        class Client(base):
            async def read(self, request: Any, **_options: Any) -> Any:
                self.reads.append(request)
                server.read_times.append(self.monotonic())
                if server.down:
                    server.failed += 1
                    return ReadResult(
                        request,
                        ReadState.PATH_ERROR,
                        None,
                        TransportFailure.TIMEOUT,
                        http_requests=1,
                    )
                answer = server.answers.get(request.path)
                if answer is None:
                    return not_found(request)
                value, unit = answer
                now = self.monotonic()
                path = request.path
                once = server.answers_at_once
                same_time = server.answered_at.get(path) == now
                once[path] = once.get(path, 0) + 1 if same_time else 1
                if once[path] == SAME_TIME_ANSWERS + 1:
                    server.repeated.append((now, path))
                server.answered_at[path] = now
                if isinstance(value, float):
                    # The local interface answers numbers as decimals.
                    value = Decimal(str(value))
                return answered(
                    request,
                    self.monotonic(),
                    value=value,
                    data=ScalarValue(
                        value, unit, (), None, None, None, (), (), None, ()
                    ),
                    context=self.context.identity,
                )

        return Client


@dataclass(frozen=True, slots=True)
class ServedExit:
    """A reading that left the slower cloud rate (coordinator._local_served):
    when (the time of the test clock), the source the
    entry shows it from right after, the age of its last local answer and
    the age from which the local access counts it late (late_after of its
    target interval), the condition of the local access, and whether that
    access failed (PairedLocal.down) at the time."""

    at: float
    path: str
    shown: str | None
    local_age: float | None
    late_from: float | None
    condition: str | None
    failing: bool

    @property
    def stale(self) -> bool:
        """The local value was really late (or never answered)."""
        return (
            self.local_age is None
            or self.late_from is None
            or self.local_age > self.late_from
        )

    @property
    def explained(self) -> bool:
        """The cloud may read it again: the local value was late, or the
        local access failed or was not ready."""
        return self.stale or self.failing or self.condition != "ready"


def local_targets(harness: ModeHarness) -> tuple[dict[str, int], str | None]:
    """The target interval (s) of each reading of the local access of the
    entry, and the condition of that access (the first binding)."""
    assert harness.entry is not None
    runtime = harness.entry.runtime_data.connections
    targets: dict[str, int] = {}
    condition: str | None = None
    for key in runtime.snapshot.bindings:
        state = runtime.local_state(key)
        if state is None:
            continue
        condition = condition or str(state.condition)
        for view in state.resources:
            if view.target_interval_seconds is not None:
                targets[view.request.path] = view.target_interval_seconds
    return targets, condition


@dataclass(slots=True)
class ServedLog:
    """What left and entered the slower cloud rate after the start of the
    log: the readings at that rate then, each exit (ServedExit) and each
    entry (time of the clock, path)."""

    initial: frozenset[str]
    exits: list[ServedExit] = field(default_factory=list)
    entries: list[tuple[float, str]] = field(default_factory=list)

    def served_at(self, path: str, at: float) -> bool:
        """Whether the reading was at the slower rate at this time."""
        events = [(gone.at, False) for gone in self.exits if gone.path == path]
        events += [(when, True) for when, item in self.entries if item == path]
        state = path in self.initial
        for _when, entered in sorted(e for e in events if e[0] <= at):
            state = entered
        return state


def track_served_exits(
    harness: ModeHarness,
    coordinator: Any,
    local: PairedLocal,
    monkeypatch: pytest.MonkeyPatch,
) -> ServedLog:
    """Record each reading that leaves the slower cloud rate, in the pass
    that drops it (coordinator._update_local_served), with what the entry
    and the local access knew at that moment, and each that enters it."""
    log = ServedLog(frozenset(coordinator._local_served))
    update = coordinator._update_local_served

    def tracked() -> bool:
        before = set(coordinator._local_served)
        urgent: bool = update()
        now = harness.clock.monotonic()
        log.entries.extend(
            (now, path) for path in sorted(coordinator._local_served.keys() - before)
        )
        left = before - coordinator._local_served.keys()
        if not left:
            return urgent
        targets, condition = local_targets(harness)
        for path in sorted(left):
            shown = coordinator.display_snapshot(path)
            answered_at = local.answered_at.get(path)
            target = targets.get(path)
            log.exits.append(
                ServedExit(
                    at=now,
                    path=path,
                    shown=None if shown is None else str(shown.source),
                    local_age=None if answered_at is None else now - answered_at,
                    late_from=None if target is None else late_after(target),
                    condition=condition,
                    failing=local.down,
                )
            )
        return urgent

    monkeypatch.setattr(coordinator, "_update_local_served", tracked)
    return log


def simulator_for(
    harness: ModeHarness, plant: SimGateway, profile: str = "k40-web"
) -> SimulatedOpenWebApi:
    """Give the harness a simulator with this plant and contract profile
    (before it starts); the bridge waits for its requests in flight."""
    simulator = SimulatedOpenWebApi(
        profile=profile,
        clock=harness.clock,
        gateways=[plant],
        keys={KEY: "valid"},
    )
    harness.simulator = simulator
    harness.bridge = LoopBridge(harness.hass, harness.clock, busy=(simulator.busy,))
    return simulator


@asynccontextmanager
async def long_run(
    hass: HomeAssistant,
    mode: str,
    *,
    hass_storage: dict[str, Any],
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    plant: SimGateway | None = None,
    profile: str = "k40-web",
    local: LocalServer | None = None,
    own_task: bool = False,
) -> AsyncIterator[tuple[ModeHarness, RequestBook]]:
    """The harness in ``mode`` with the source of the Open Web API switched
    on (for this test only) and the book of its requests; ``local`` stands in
    for the local interface of the plant (one that can fail). With
    ``own_task`` the harness starts and stops in a task of its own (the
    measure of a blockade leaves out the steps of the test itself)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    harness = mode_harness(hass, mode, hass_storage=hass_storage, tmp_path=tmp_path)
    if plant is not None or profile != "k40-web":
        simulator_for(harness, plant or default_gateway(GATEWAY_ID), profile)
    if local is not None:
        harness.local = local
    if isinstance(local, PairedLocal):
        # Within a step the test clock stands still: any spacing of the local
        # budget (0.1 s to 1 s between two starts of a track) would let one
        # read through per pass, where a minute allows dozens; the reads due
        # within a step then run in it, one after the other.
        monkeypatch.setattr(local_budget, "MINIMUM_START_GAP", 0.0)
        monkeypatch.setattr(local_budget, "MAXIMUM_START_GAP", 0.0)
        monkeypatch.setattr(harness, "advance", draining(harness, local))
    book = RequestBook.attach(harness)
    if not own_task:
        async with harness:
            yield harness, book
        return
    await asyncio.create_task(harness.__aenter__())
    try:
        yield harness, book
    except BaseException:
        await asyncio.create_task(harness.__aexit__(*sys.exc_info()))
        raise
    await asyncio.create_task(harness.__aexit__(None, None, None))


def draining(
    harness: ModeHarness, local: PairedLocal
) -> Callable[..., Coroutine[Any, Any, None]]:
    """The step of the harness for a run with a local interface: after each
    step the time change fires again at the same instant until no further
    local read starts (at most DRAIN_ROUNDS times). A pass of the local
    service starts the next one with a timer of its own, which a step of the
    bridge fires only once; the clock stands still within the step, so the
    reads due in it would otherwise wait for the next step (one per track
    and step, far below the reads a minute allows). Before each round the
    requests to the simulator in flight end (LoopBridge.quiet, as before a
    step of the bridge): the time change fires every timer that is due
    within the test time, also the time-out of a request in flight. The
    local interface answers in the loop without a socket (PairedLocal), so
    nothing of it is in flight between two rounds. A reading answered more
    than SAME_TIME_ANSWERS times at one time of the clock fails the step at
    once: no local period is 0 (a regular read and a refresh may meet in one
    step), so a fault that reads it again and again within one step would
    only end after DRAIN_ROUNDS rounds of every step."""
    advance = harness.advance
    bridge = harness.bridge

    async def step_and_drain(seconds: float, *, step: float | None = None) -> None:
        remaining = seconds
        size = seconds if step is None or step <= 0 else step
        while remaining > 1e-9:
            part = min(size, remaining)
            await advance(part)
            remaining -= part
            for _ in range(DRAIN_ROUNDS):
                before = len(local.reads)
                await bridge.quiet()
                async_fire_time_changed(
                    harness.hass,
                    bridge.start + timedelta(seconds=bridge.elapsed) + DRAIN_SLACK,
                )
                await harness.hass.async_block_till_done()
                await bridge.quiet()
                if len(local.reads) == before:
                    break
            assert not local.repeated, (
                "read again and again at the same time of the clock:"
                f" {local.repeated[:5]}"
            )

    return step_and_drain


@asynccontextmanager
async def fresh_home_assistant() -> AsyncIterator[HomeAssistant]:
    """A Home Assistant of its own inside one test, as the fixture builds
    it (the test plugin is named pytest_homeassistant from HA 2026.12 on):
    a run in it shares no state of the integration with another run."""
    factory = None
    for name in TEST_PLUGINS:
        try:
            factory = importlib.import_module(name).async_test_home_assistant
            break
        except ImportError:
            continue
    assert factory is not None, "no test plugin of Home Assistant"
    async with factory(asyncio.get_running_loop()) as hass:
        hass.data.pop(loader.DATA_CUSTOM_COMPONENTS, None)
        frame.async_setup(hass)
        try:
            yield hass
        finally:
            # As the fixture ends its Home Assistant: the entries unload,
            # then it stops (its executor and its timers end with it).
            for entry in hass.config_entries.async_entries():
                if entry.state is ConfigEntryState.LOADED:
                    await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_stop(force=True)


def web_coordinator(harness: ModeHarness) -> OpenWebApiCoordinator | None:
    """The coordinator of the Open Web API source of the entry, if one runs."""
    assert harness.entry is not None
    connections = harness.entry.runtime_data.connections
    for key in connections.snapshot.bindings:
        driver = connections.source_driver(key)
        if isinstance(driver, OpenWebApiSource) and isinstance(
            driver.coordinator, OpenWebApiCoordinator
        ):
            return driver.coordinator
    return None


def gate(hass: HomeAssistant) -> request_gate.RequestGate | None:
    """The request gate of the Open Web API of this run of Home Assistant."""
    return hass.data.get(managed_open_web_api.GATE)


async def restart_home_assistant(harness: ModeHarness) -> None:
    """A new start of Home Assistant: the entry stops, the stores write what
    waits (the final write of a stop, OA-2b-S08) and the next run builds the
    request gate and the stores of the gate and of the pauses again from
    their files; then the entry starts and its sources start once."""
    hass = harness.hass
    assert harness.entry is not None
    await hass.config_entries.async_unload(harness.entry.entry_id)
    await hass.async_block_till_done()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()
    for key in (
        managed_open_web_api.GATE,
        managed_open_web_api.GATE_BINDING,
        managed_open_web_api._GATE_LOCK,
        request_gate_store._STORES,
        cloud_pauses._STORES,
    ):
        hass.data.pop(key, None)
    await hass.config_entries.async_setup(harness.entry.entry_id)
    await hass.async_block_till_done()
    await harness.sources_started()


def intervals_of(coordinator: Any) -> dict[str, float]:
    """The intervals of the plan a coordinator runs with, in seconds."""
    return {
        str(group): delta.total_seconds()
        for group, delta in coordinator.read_plan.intervals.items()
    }


def report(name: str, **values: Any) -> None:
    """One JSON line for the report of the package (BBH_LONG_RUN_REPORT)."""
    target = os.environ.get(REPORT)
    if not target:
        return
    with Path(target).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"run": name, **values}, default=str) + "\n")


# ------------------------------------------------------------------ tools
def known_gap(closed: bool, owner: str, reason: str) -> None:
    """A part of a run that holds only after a later package: an expected
    failure with its owner and reason while it is open; a failure once it is
    closed (strict: the marker must go)."""
    known_gaps((closed, owner, reason))


def known_gaps(*gaps: tuple[bool, str, str]) -> None:
    """Several known gaps of one run (closed, owner, reason): a failure as
    soon as one of them is closed, else an expected failure with all."""
    for closed, owner, reason in gaps:
        if closed:
            pytest.fail(f"known gap closed ({owner}: {reason}): remove the known gap")
    pytest.xfail("; ".join(f"{owner}: {reason}" for _closed, owner, reason in gaps))


SCHEDSTAT: Final = Path("/proc/thread-self/schedstat")


def cpu_waited() -> float:
    """Seconds the loop's thread waited for a free CPU so far (Linux)."""
    try:
        return int(SCHEDSTAT.read_text(encoding="ascii").split()[1]) / 1e9
    except OSError, ValueError, IndexError:
        return 0.0


def _steps_of(handle: Any, task: asyncio.Task[Any] | None) -> bool:
    """Whether the handle is a step of ``task`` (the test itself)."""
    owner = getattr(getattr(handle, "_callback", None), "__self__", None)
    return task is not None and owner is task


def described(handle: Any) -> str:
    """The handle, for a step of a task its coroutine and where it waits."""
    owner = getattr(getattr(handle, "_callback", None), "__self__", None)
    if isinstance(owner, asyncio.Task):
        coro: Any = owner.get_coro()
        frame = getattr(coro, "cr_frame", None)
        where = (
            "" if frame is None else f" at {frame.f_code.co_filename}:{frame.f_lineno}"
        )
        return f"{owner.get_name()}: {getattr(coro, '__qualname__', coro)}{where}"[:300]
    return repr(handle)[:300]


@contextmanager
def slow_callbacks(limit: float) -> Iterator[list[tuple[float, str]]]:
    """Every callback of the event loop that ran longer than ``limit``
    seconds, less the time its thread waited for a free CPU meanwhile (a
    loaded machine is no blockade; FIX-TH, as TL-20) and less the callbacks
    it ran inline, with its handle; the steps of the calling task (the test
    and its time changes) do not count."""
    slow: list[tuple[float, str]] = []
    original = asyncio.events.Handle._run
    caller = asyncio.current_task()
    # The time of the callbacks running inside the current one: a time
    # change of a test runs the due timers of Home Assistant inline.
    inner: list[float] = []

    def timed(handle: Any) -> None:
        began, waited = time.perf_counter(), cpu_waited()
        inner.append(0.0)
        try:
            original(handle)
        finally:
            nested = inner.pop()
            took = time.perf_counter() - began - (cpu_waited() - waited)
            if inner:
                inner[-1] += took
            own = took - nested
            if own > limit and not _steps_of(handle, caller):
                slow.append((round(own, 3), described(handle)))

    asyncio.events.Handle._run = timed  # type: ignore[method-assign, assignment]
    try:
        yield slow
    finally:
        asyncio.events.Handle._run = original  # type: ignore[method-assign]
