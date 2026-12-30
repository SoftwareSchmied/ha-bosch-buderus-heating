"""The substitute matrix of package ON-4 (AENDERUNGEN 0f Nr. 26 and 27).

An AL or OL entry of the mode harness (tests/helpers/mode_harness.py) with
the source of the Open Web API switched on for the test (as
tests/test_open_web_api_recovery.py), the ordered bridge and a local
interface that answers a small, known plant (``MatrixLocal``):

- the paired readings of the plant (return, outdoor and hot water
  temperature, system pressure) with values of its own, so a state tells
  which access it came from;
- the hot gas temperature of the first heat pump (a local single value the
  app does not have) and the heat demand (a list the Open Web API does not
  have);
- the identity of the gateway; every other path is not found.

Home Assistant's wall clock does not move in the harness (LoopBridge adds
up its steps on its own), so a cloud reading would never outlive its
validity there (coordinator._expired compares with dt_util.utcnow).
``couple_ha_time`` lets dt_util.utcnow and datetime.now of the coordinator
(the time a cloud reading was received) follow the test time of the bridge
for one test: the validity of the cloud readings then runs out as on a
running system. ``Run`` notes the watched states after every step and which
paths the cloud of the entry read (the journal of the simulator, the
counters of the app cloud); ``couple_gate_clock`` puts the binding of the
request gate on the test clock as well.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, cast

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator, managed_open_web_api
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.models import ScalarValue
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.local_transport import LocalTransportError
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from tests.helpers.local_answers import HOT_GAS, TYPED
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    LocalServer,
    ModeHarness,
    mode_harness,
)
from tests.helpers.oa_ll_runs import IDENTITY_PATHS, answered, not_found
from tests.helpers.open_web_api_server import Bucket

STEP: Final = 60.0
# The paired reading of the matrix: read by both clouds and by the local
# access, its cloud copy at the slower rate (app) or not at all (Open Web
# API) while the local value is valid (coordinator._local_served).
PAIRED: Final = "/heatSources/returnTemperature"
PAIRED_ENTITY: Final = f"{GATEWAY_ID}:gateway:return_temperature"
# A reading both clouds have in their main readings that the local plant of
# a test may leave out (cloud only).
PRESSURE: Final = "/heatSources/systemPressure"
PRESSURE_ENTITY: Final = f"{GATEWAY_ID}:gateway:system_pressure"
HEAT_DEMAND: Final = "/heatSources/actualHeatDemand"
# The local answers (synthetic, none equal to a value of the clouds).
LOCAL_VALUES: Final[Mapping[str, tuple[float, str]]] = {
    "/system/sensors/temperatures/outdoor_t1": (4.25, "C"),
    PAIRED: (26.75, "C"),
    "/dhwCircuits/dhw1/actualTemp": (44.25, "C"),
    PRESSURE: (1.75, "bar"),
    HOT_GAS: (41.5, "C"),
}
# A paired counter of both clouds (working_time_heat_source): the seconds of
# the first heat pump per kind, as the gateway counts them.
WORKING_TIME: Final = "/heatSources/hs1/workingTime"
WORKING_TIME_ENTITY: Final = f"{GATEWAY_ID}:heatSources:hs1:workingTime:total"
# The local value of a path as the entity shows it.
SHOWN_LOCAL: Final = {path: str(value) for path, (value, _unit) in LOCAL_VALUES.items()}


class MatrixLocal(LocalServer):
    """The local interface of the matrix plant: ``down`` lets every probe
    and read fail as an unreachable interface does (time-out)."""

    def __init__(self, leave_out: Iterable[str] = ()) -> None:
        super().__init__()
        self.down = False
        self.answers: dict[str, tuple[Any, str | None]] = {
            path: answer
            for path, answer in LOCAL_VALUES.items()
            if path not in set(leave_out)
        }
        self.answers.update((path, (21, None)) for path in IDENTITY_PATHS)
        # Answers in the typed form of the interface (a counter of parts),
        # changed by a test as the counter of the plant goes on.
        self.documents: dict[str, dict[str, Any]] = {}
        # The paths read (answered or not), with the test time of the read.
        self.read_at: list[tuple[float, str]] = []

    async def probe(
        self, context: Any, token: Any, binding: Any, *, is_current: Any, budget: Any
    ) -> Any:
        if self.down:
            self.probes.append(context)
            raise LocalTransportError(TransportFailure.TIMEOUT)
        return await super().probe(
            context, token, binding, is_current=is_current, budget=budget
        )

    def client(self, clock: Any) -> type:
        server = self
        base: Any = super().client(clock)

        class Client(base):
            async def read(self, request: Any, **options: Any) -> Any:
                path = request.path
                server.read_at.append((self.monotonic(), path))
                if server.down:
                    self.reads.append(request)
                    return ReadResult(
                        request,
                        ReadState.PATH_ERROR,
                        None,
                        TransportFailure.TIMEOUT,
                        http_requests=1,
                    )
                if path in TYPED:
                    return await base.read(self, request, **options)
                document = server.documents.get(path)
                if document is not None:
                    self.reads.append(request)
                    now = self.monotonic()
                    observation = decode_resource(
                        request,
                        json.dumps({"id": path, **document}).encode(),
                        context=self.context.identity,
                        observed_at=dt_util.utcnow(),
                        observed_monotonic=now,
                    )
                    return replace(answered(request, now), observation=observation)
                self.reads.append(request)
                answer = server.answers.get(path)
                if answer is None:
                    return not_found(request)
                value, unit = answer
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


def counter_parts(harness: ModeHarness, path: str) -> list[dict[str, Any]]:
    """The parts of a counter in the cloud of the entry (both clouds count
    the same seconds: the harness gives the simulator the app's numbers)."""
    if harness.mode.startswith("O"):
        return deepcopy(list(harness.simulator.gateway.documents[path]["values"]))
    assert harness.app is not None
    return cast(list[dict[str, Any]], deepcopy(list(harness.app.tree[path].values)))


def count_on(
    harness: ModeHarness, local: MatrixLocal, path: str, part: str, amount: int
) -> None:
    """The counter of the plant goes on by ``amount`` in ``part`` and in its
    total: in the cloud of the entry and at the local interface alike (both
    read the same counter of the gateway)."""

    def on(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            {name: value + amount if name in (part, "total") else value}
            for item in parts
            for name, value in item.items()
        ]

    if harness.mode.startswith("O"):
        document = harness.simulator.gateway.documents[path]
        document["values"] = on(list(document["values"]))
    else:
        assert harness.app is not None
        resource = harness.app.tree[path]
        harness.app.tree[path] = replace(
            resource,
            values=tuple(on(cast(list[dict[str, Any]], list(resource.values)))),
        )
    if path in local.documents:
        local.documents[path]["values"] = on(local.documents[path]["values"])


def couple_ha_time(harness: ModeHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let dt_util.utcnow follow the test time of the bridge (module
    docstring); set before the harness starts."""
    bridge = harness.bridge

    def utcnow() -> datetime:
        return bridge.start + timedelta(seconds=bridge.elapsed)

    class Coupled(datetime):
        """datetime whose now() is the test time of the bridge."""

        @classmethod
        def now(cls, tz: Any = None) -> Any:
            moment = utcnow()
            return (
                moment.astimezone(tz)
                if tz is not None
                else moment.astimezone().replace(tzinfo=None)
            )

    monkeypatch.setattr(dt_util, "utcnow", utcnow)
    # Only the coordinator: it stamps the cloud readings it received.
    monkeypatch.setattr(coordinator, "datetime", Coupled)


def larger_quota(harness: ModeHarness, quota: int) -> None:
    """The simulated account with a larger request quota of the day (its
    RateLimit header says so): the plan of the Open Web API runs with its
    standard main interval of 15 min, and a cloud reading is valid for about
    45 min instead of 75 (a run of the matrix keeps TL-20)."""
    simulator = harness.simulator
    now = simulator.clock.monotonic()
    for gateway in simulator.gateways.values():
        old = gateway.buckets["default"]
        gateway.buckets["default"] = Bucket("default", quota, old.window, now)


def matrix_harness(
    hass: HomeAssistant,
    mode: str,
    *,
    hass_storage: dict[str, Any],
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    local: MatrixLocal,
    quota: int | None = None,
) -> ModeHarness:
    """The harness of a run of the matrix, not started yet: the source of
    the Open Web API on, the ordered bridge, the matrix plant as the local
    interface and Home Assistant's time on the test clock."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    harness = mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    harness.bridge.ordered = True
    harness.local = local
    if quota is not None:
        larger_quota(harness, quota)
    couple_ha_time(harness, monkeypatch)
    return harness


def couple_gate_clock(
    hass: HomeAssistant, harness: ModeHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The harness gives the request gate of the Open Web API the test clock,
    the binding of the gate to cloud_pauses keeps the system clock (an access
    pause in test time would read as over there): the binding follows the
    test clock as well, as both follow one clock on a running system. Call
    it once the gate is built."""
    binding = hass.data[managed_open_web_api.GATE_BINDING]
    monkeypatch.setattr(binding, "clock", harness.clock)


def plant_coordinator(harness: ModeHarness) -> Any:
    """The coordinator of the cloud of the entry (app or Open Web API)."""
    assert harness.entry is not None
    connections = harness.entry.runtime_data.connections
    for key in connections.snapshot.bindings:
        coordinator = getattr(connections.source_driver(key), "coordinator", None)
        if coordinator is not None and hasattr(coordinator, "read_plan"):
            return coordinator
    raise AssertionError("no cloud coordinator runs")


def main_interval(coordinator: Any) -> float:
    return float(coordinator.read_plan.intervals[PollGroup.FAST].total_seconds())


def cloud_value(harness: ModeHarness, path: str) -> str:
    """The value of a path in the cloud of the entry, as a state shows it."""
    if harness.mode.startswith("O"):
        return str(harness.simulator.gateway.documents[path]["value"])
    assert harness.app is not None
    return str(harness.app.tree[path].value)


def cloud_down(harness: ModeHarness, down: bool) -> None:
    """Let the cloud of the entry fail (the gateway of the Open Web API does
    not answer, the app cloud answers 503) or answer again."""
    if harness.mode.startswith("O"):
        harness.simulator.gateway.online = not down
        return
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        ServiceUnavailable,
    )

    assert harness.app is not None
    harness.app.bulk_error = ServiceUnavailable(503) if down else None


@dataclass(slots=True)
class Sample:
    """The state of an entity at a test time."""

    at: float
    state: str | None
    source: str | None

    @property
    def unavailable(self) -> bool:
        return self.state in (None, STATE_UNAVAILABLE)


@dataclass(slots=True)
class Run:
    """A run of the matrix: the samples of the watched entities after every
    step and the cloud reads of the watched paths per step."""

    harness: ModeHarness
    unique_ids: tuple[str, ...]
    paths: tuple[str, ...]
    entities: dict[str, str] = field(default_factory=dict)
    samples: dict[str, list[Sample]] = field(default_factory=dict)
    reads: list[tuple[float, str]] = field(default_factory=list)
    _journal: int = 0
    _calls: dict[str, int] = field(default_factory=dict)

    @classmethod
    def watch(
        cls,
        hass: HomeAssistant,
        harness: ModeHarness,
        unique_ids: Iterable[str],
        paths: Iterable[str],
    ) -> Run:
        """Watch the sensors with these unique IDs and the cloud reads of
        these paths from now on (a sensor the entry has not registered yet
        counts as without a state until it is there)."""
        run = cls(harness, tuple(unique_ids), tuple(paths))
        run._journal = len(harness.simulator.journal)
        run._calls = run._app_calls()
        run.sample()
        return run

    def _app_calls(self) -> dict[str, int]:
        app = self.harness.app
        if app is None:
            return {}
        counted: dict[str, int] = {}
        for (_kind, path), count in app.calls.items():
            if path in self.paths:
                counted[path] = counted.get(path, 0) + count
        return counted

    def sample(self) -> None:
        """Note the state of each watched entity and the cloud reads since
        the last sample at the time of the clock."""
        now = self.harness.clock.monotonic()
        hass = self.harness.hass
        registry = er.async_get(hass)
        for unique_id in self.unique_ids:
            if unique_id not in self.entities and (
                found := registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            ):
                self.entities[unique_id] = found
            entity_id = self.entities.get(unique_id)
            state = None if entity_id is None else hass.states.get(entity_id)
            self.samples.setdefault(unique_id, []).append(
                Sample(
                    now,
                    None if state is None else state.state,
                    None if state is None else state.attributes.get("source"),
                )
            )
        if self.harness.mode.startswith("O"):
            journal = self.harness.simulator.journal
            for entry in journal[self._journal :]:
                for path in self.paths:
                    if path in entry.paths or entry.resource == path:
                        self.reads.append((now, path))
            self._journal = len(journal)
        else:
            calls = self._app_calls()
            for path in self.paths:
                for _ in range(calls.get(path, 0) - self._calls.get(path, 0)):
                    self.reads.append((now, path))
            self._calls = calls

    async def run_for(self, seconds: float) -> None:
        """Let the clock run on in steps of a wake-up, sampling after each."""
        end = self.harness.clock.monotonic() + seconds
        while (left := end - self.harness.clock.monotonic()) > 1e-6:
            await self.harness.advance(min(STEP, left), step=STEP)
            self.sample()

    async def run_until(self, done: Any, limit: float, what: str) -> float:
        """Run in steps until ``done()`` holds, at most ``limit`` seconds;
        returns the test time it held from."""
        end = self.harness.clock.monotonic() + limit
        while not done():
            assert self.harness.clock.monotonic() < end, (what, self.recent())
            await self.run_for(STEP)
        return self.harness.clock.monotonic()

    def recent(self, count: int = 8) -> dict[str, Any]:
        """The last samples and reads (the message of a failed wait)."""
        return {
            "samples": {
                unique_id: [
                    (round(item.at), item.state, item.source) for item in items[-count:]
                ]
                for unique_id, items in self.samples.items()
            },
            "reads": [(round(at), path) for at, path in self.reads[-count:]],
        }

    def last(self, unique_id: str) -> Sample:
        return self.samples[unique_id][-1]

    def since(self, unique_id: str, start: float) -> list[Sample]:
        return [item for item in self.samples[unique_id] if item.at >= start]

    def read_times(
        self, path: str, start: float, end: float | None = None
    ) -> list[float]:
        return [
            at
            for at, item in self.reads
            if item == path and at >= start and (end is None or at <= end)
        ]
