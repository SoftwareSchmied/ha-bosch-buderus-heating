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
- ``restart_home_assistant``: a new start of Home Assistant inside one test
  (the stores write what waits, as at a stop, and the next run builds the
  gate and the stores again from the files).

A larger plant (4 heating circuits, 2 hot water circuits, zones) comes from
``large_plant``: the synthetic K40 plant of the simulator with its circuits
copied under other IDs (no value of a real plant).

BBH_LONG_RUN_REPORT=<file> appends one JSON line per measured run (the
values of the report OA-LL: requests per purpose, the most in 24 h, the
intervals of the plan).
"""

from __future__ import annotations

import bisect
import copy
import json
import os
from collections import Counter
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any, Final
from urllib.parse import parse_qsl, urlsplit

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import (
    cloud_pauses,
    managed_open_web_api,
    request_gate,
    request_gate_store,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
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

DAY: Final = 86400.0
# q of the pinned contracts (default: 1000 per 24 h).
QUOTA: Final = 1000
# The clock step of a long run: the wake-up of every read plan (60 s).
STEP: Final = 60.0
REPORT: Final = "BBH_LONG_RUN_REPORT"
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
) -> SimGateway:
    """The synthetic plant of the simulator with ``heating`` heating
    circuits, ``dhw`` hot water circuits and ``zones`` zones: the documents of
    hc1 and dhw1 copied under the other IDs (values unchanged, all
    synthetic), each zone with the operation mode and the setpoint of hc1."""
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
    for number in range(1, zones + 1):
        for leaf, source in (
            ("heating/operationMode", "/heatingCircuits/hc1/operationMode"),
            ("heating/manualRoomSetpoint", "/heatingCircuits/hc1/manualRoomSetpoint"),
        ):
            path = f"/zones/zn{number}/{leaf}"
            gateway.add({**copy.deepcopy(documents[source]), "id": path})
    return gateway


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
) -> AsyncIterator[tuple[ModeHarness, RequestBook]]:
    """The harness in ``mode`` with the source of the Open Web API switched
    on (for this test only) and the book of its requests; ``local`` stands in
    for the local interface of the plant (one that can fail)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    harness = mode_harness(hass, mode, hass_storage=hass_storage, tmp_path=tmp_path)
    if plant is not None or profile != "k40-web":
        simulator_for(harness, plant or default_gateway(GATEWAY_ID), profile)
    if local is not None:
        harness.local = local
    book = RequestBook.attach(harness)
    async with harness:
        yield harness, book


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
