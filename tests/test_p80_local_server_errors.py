"""P80 (#168): a server error of a path that never gave a value.

Some gateways (MX400 15.00.01 with an RC120 RF) answer two radio paths they do
not support with a server error (5xx) instead of 404. Such an answer pauses
only that path, which then waits longer and longer; the access still pauses
for a server error of a path that gave a value and for two server errors in a
row. The fault list read before stays valid during a short pause.

The tests drive real polling cycles: the read client talks HTTPS to a loopback
gateway, the polling service schedules with a synthetic clock, and its
published states go through the local selection into the fault tracker.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from itertools import pairwise

import pytest

from custom_components.bosch_buderus_heating import local_read
from custom_components.bosch_buderus_heating.faults import (
    LOCAL_FAULT_MAX_AGE,
    FaultTracker,
    local_fault_resource,
)
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_polling import service as module
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    NOT_FOUND_RETRY,
    SERVER_ERROR_RETRY,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    ACCESS_BACKOFF,
    LocalPollingService,
)
from custom_components.bosch_buderus_heating.local_polling.storage import (
    LocalScheduleStore,
)
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadState,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.local_state import (
    LocalCondition,
    LocalSourceState,
)
from tests.test_local_api import example
from tests.test_local_keepalive import KEEP, reuse_client
from tests.test_local_keepalive import keepalive_gateway as keepalive_gateway
from tests.test_local_polling import no_discovery
from tests.test_local_probe import CONTEXT
from tests.test_local_read import clock as clock
from tests.test_local_read import payload
from tests.test_local_selection import TARGET, FakeRuntime
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import gateways as gateways
from tests.test_local_transport import wire_reply

pytestmark = pytest.mark.usefixtures("socket_enabled")

LIVE = tuple(
    request_for_path(f"/heatingCircuits/hc{number}/currentRoomSetpoint")
    for number in (1, 2, 3)
)
NOTIFICATIONS = request_for_path("/notifications")
RADIO = (
    request_for_path("/devices/device1/rfErrorCause"),
    request_for_path("/devices/device1/rfPairedStatus"),
)
RADIO_PATHS = frozenset(request.path for request in RADIO)
HOUR = 3600.0


class Gateway:
    """A loopback gateway like the one in #168: fast answers, two radio
    paths of a paired RC120 RF answer a server error."""

    def __init__(self, clock, radio=503):
        self.clock = clock
        self.radio = radio
        self.down = False  # every path answers 503 (an overloaded gateway)
        self.failing: set[str] = set()  # paths that answer 503 for now
        self.limited: set[str] = set()  # paths that answer 429 for now
        self.reads: dict[str, list[float]] = defaultdict(list)

    async def __call__(self, raw, writer, number):
        path = raw.split(b" ", 2)[1].decode()
        self.reads[path].append(self.clock())
        headers = dict(KEEP)
        if self.down or path in self.failing:
            status, body = 503, b"{}"
        elif path in self.limited:
            status, body = 429, b"{}"
            headers["Retry-After"] = "1800"
        elif path in RADIO_PATHS:
            status, body = self.radio, b"{}"
        elif path == NOTIFICATIONS.path:
            status, body = 200, json.dumps(example(path)).encode()
        else:
            status, body = 200, payload(path)
        writer.write(wire_reply(body, status=status, headers=headers))


class Faults:
    """The fault entities of a view without a cloud (P49b): they show a
    state only while the local error list is current."""

    def __init__(self, hass, clock):
        self.runtime = FakeRuntime([])
        self.state = None
        self.runtime.local_state = lambda binding: self.state
        self.selection = LocalSelection(self.runtime, TARGET)
        self.tracker = FaultTracker(hass, "entry", "gateway")
        self.tracker.local_authority = True
        self.tracker._clock = clock

    def publish(self, snapshot) -> None:
        """As the managed local source publishes and the coordinator applies
        the fault list (managed_local._publish, _local_faults_updated)."""
        self.state = LocalSourceState(
            CONTEXT.identity,
            snapshot.condition,
            snapshot.identity_confirmed,
            tuple(v.observation for v in snapshot.resources if v.observation),
            resources=snapshot.resources,
            problem=snapshot.problem,
        )
        ready, observation, interval = self.selection.fault_reading()
        self.tracker.process_local(
            local_fault_resource(observation) if observation is not None else None,
            reading=getattr(observation, "observed_monotonic", None),
            ready=ready,
            interval=interval,
        )

    @property
    def available(self) -> bool:
        # binary_sensor/sensor: without a cloud only a current list counts.
        return self.tracker.local_list_current


class Run:
    """Drives the polling service through real cycles on the synthetic clock
    and measures pauses, live gaps and the fault entities."""

    def __init__(self, service, clock, gateway, faults=None):
        self.service, self.clock, self.gateway, self.faults = (
            service,
            clock,
            gateway,
            faults,
        )
        self.pauses = 0
        self.paused_seconds = 0.0
        self.faults_unavailable_seconds = 0.0
        self.reasons: Counter[str] = Counter()
        self.pause_times: list[float] = []
        self.pause_lengths: list[float] = []
        self._paused = False
        self._paused_at: float | None = None

    def reset(self) -> None:
        """Measure from now on."""
        self.pauses, self.paused_seconds = 0, 0.0
        self.faults_unavailable_seconds = 0.0
        self.reasons.clear()
        self.pause_times.clear()

    async def idle(self) -> None:
        """Let the running reads end. Time passes for them as well: a read
        waits for the spacing between request headers on the service's
        clock, which would otherwise never move on."""
        for _ in range(3):
            await asyncio.sleep(0)
        for number in range(5000):
            if not self.service._workers:
                break
            await asyncio.sleep(0.001)
            if number % 10 == 9:
                self.clock.advance(0.05)
        for _ in range(3):
            await asyncio.sleep(0)

    def _observe(self) -> None:
        service = self.service
        paused = service.condition is LocalCondition.PAUSED
        # Every pause the service starts after a failed read, also one that
        # follows the previous pause at once.
        started = service._paused_at
        if paused and started is not None and started != self._paused_at:
            self._paused_at = started
            self.pauses += 1
            self.reasons[str(service.budget.pause_reason)] += 1
            self.pause_times.append(self.clock())
            self.pause_lengths.append(service.budget.pause_seconds)
        self._paused = paused
        if self.faults is not None:
            self.faults.publish(service.snapshot())

    async def run(self, seconds: float) -> None:
        service, clock = self.service, self.clock
        end = clock() + seconds
        await self.idle()
        self._observe()
        while clock() < end - 1e-9:
            now = clock()
            if service.condition is LocalCondition.PAUSED:
                wait = service.budget.pause_seconds
            elif service._workers:
                # LAT01: a read that started meanwhile holds its track; the
                # planner then waits for it to end, which only time brings.
                wait = 0.05
            else:
                wait = max(
                    service.planner.next_wake(now) - now,
                    service.budget.start_wait(now),
                )
            step = min(max(wait, 0.05), 30.0, end - now)
            if self._paused:
                self.paused_seconds += step
            if self.faults is not None and not self.faults.available:
                self.faults_unavailable_seconds += step
            clock.advance(step)
            service.wake()
            await self.idle()
            self._observe()

    def live_gap(self) -> float:
        """The longest time between two reads of a live value."""
        times = self.gateway.reads[LIVE[0].path]
        return max(b - a for a, b in pairwise(times))


async def _service(hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway):
    monkeypatch.setattr(module, "start_offset", lambda scope: 0)
    # Observations carry the time of the service's clock.
    monkeypatch.setattr(local_read, "monotonic", clock)
    _, _, binding = await keepalive_gateway(gateway)
    transport_client, budget = reuse_client(binding, clock)
    store = LocalScheduleStore(hass, "synthetic-scope")
    store._path = tmp_path / "schedule.json"
    service = LocalPollingService(
        CONTEXT,
        transport_client,
        budget,
        store,
        is_current=lambda: True,
        publish=lambda _snapshot: None,
        clock=clock,
    )
    no_discovery(service.planner)
    return service, transport_client


async def _confirmed_live(service, run) -> None:
    """Start with the live values and the fault list confirmed, as on a
    running system; the radio paths come from the search afterwards."""
    service.planner.hints((*LIVE, NOTIFICATIONS), run.clock())
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await run.run(30)
    records = service.inventory.records
    assert all(records[r.target].confirmed for r in (*LIVE, NOTIFICATIONS))
    run.reset()


# ------------------------------------------------- the pattern of #168


async def test_two_radio_paths_answering_5xx_no_longer_pause_the_access(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """Two hours of real cycles with the two radio paths always 503: no pause
    of the access, the live values keep their interval, the fault entities
    stay available, and the radio paths wait 15 minutes, then an hour.

    Before P80 the same run paused the access about twelve times an hour."""
    gateway = Gateway(clock)
    service, transport_client = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    faults = Faults(hass, clock)
    run = Run(service, clock, gateway, faults)
    try:
        await _confirmed_live(service, run)
        assert faults.available
        # The search finds the two paths at different times, as in #168.
        service.planner.hints(RADIO[:1], clock())
        await run.run(300)
        service.planner.hints(RADIO[1:], clock())
        await run.run(2 * HOUR - 300)
        measured = (
            run.pauses,
            run.paused_seconds,
            run.faults_unavailable_seconds,
            run.live_gap(),
            run.reasons,
            run.pause_times,
            {r.path: gateway.reads[r.path] for r in RADIO},
        )
        assert run.pauses == 0, measured
        assert run.paused_seconds == 0, measured
        assert run.faults_unavailable_seconds == 0, measured
        assert run.live_gap() <= 70, measured
        records = service.inventory.records
        for request in RADIO:
            record = records[request.target]
            assert not record.confirmed
            assert record.problem == ReadProblem.SERVICE_UNAVAILABLE
            times = gateway.reads[request.path]
            # Asked at the start, after 15 minutes and after another hour.
            assert len(times) == 3, times
            gaps = [round(b - a) for a, b in pairwise(times)]
            assert gaps[0] >= SERVER_ERROR_RETRY[0]
            assert gaps[1] >= SERVER_ERROR_RETRY[1]
            assert record.due - times[-1] == pytest.approx(SERVER_ERROR_RETRY[2], abs=1)
        health = transport_client.health()
        assert health["failures_by_class"] == {"http_5xx": 6}
        assert health["server_errors_by_template"] == {
            "/devices/{deviceId}/rfErrorCause": 3,
            "/devices/{deviceId}/rfPairedStatus": 3,
        }
    finally:
        await service.close()


async def test_radio_paths_answering_404_stay_as_before(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """The own plant (same MX400, no radio device): the radio paths answer
    404. Nothing changes: no pause, one, six hours and then weekly."""
    gateway = Gateway(clock, radio=404)
    service, transport_client = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        await _confirmed_live(service, run)
        service.planner.hints(RADIO, clock())
        await run.run(2 * HOUR)
        assert run.pauses == 0, (
            run.reasons,
            run.pause_times,
            transport_client.health(),
            transport_client.connection_reuse(),
        )
        for request in RADIO:
            record = service.inventory.records[request.target]
            assert record.problem == ReadProblem.NOT_FOUND
            assert len(gateway.reads[request.path]) == 2  # at once, after an hour
            assert record.failures == 2
        assert "server_errors_by_template" not in transport_client.health()
        assert NOT_FOUND_RETRY == 7 * 86400
    finally:
        await service.close()


# ------------------------------------------- real outages are still seen


async def test_a_5xx_of_a_confirmed_path_still_pauses_at_once(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    gateway = Gateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    faults = Faults(hass, clock)
    run = Run(service, clock, gateway, faults)
    try:
        await _confirmed_live(service, run)
        gateway.failing.add(LIVE[0].path)
        before = len(gateway.reads[LIVE[0].path])
        await run.run(65)
        assert len(gateway.reads[LIVE[0].path]) == before + 1
        assert run.pauses == 1
        assert run.reasons == {"service_unavailable": 1}
        # The value read before stays (a pause only slows the requests), and
        # so does the fault list within its own age (P80).
        record = service.inventory.records[LIVE[0].target]
        assert record.observation is not None
        assert run.faults_unavailable_seconds == 0
        assert faults.available
    finally:
        await service.close()


async def test_the_fault_list_stays_valid_only_within_its_maximum_age(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """A long pause (a rate limit with a Retry-After of 30 minutes): the
    fault entities keep their state for the 15 minutes the list read before
    is valid, then they are unavailable until a new list arrives."""
    gateway = Gateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    faults = Faults(hass, clock)
    run = Run(service, clock, gateway, faults)
    try:
        await _confirmed_live(service, run)
        gateway.limited.add(LIVE[0].path)
        await run.run(65)
        assert service.condition is LocalCondition.PAUSED
        assert service.budget.pause_reason == "rate_limited"
        assert faults.available
        await run.run(LOCAL_FAULT_MAX_AGE.total_seconds() - 180)
        assert service.condition is LocalCondition.PAUSED
        assert faults.available
        await run.run(300)
        assert service.condition is LocalCondition.PAUSED
        assert not faults.available
        gateway.limited.clear()
        await run.run(1800)
        assert service.condition is LocalCondition.READY
        assert faults.available
    finally:
        await service.close()


async def test_an_overloaded_gateway_pauses_within_two_answers(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """Every request answers 503 while only paths without a value are due
    (a new search): the second server error in a row pauses the access and
    the pauses grow as before."""
    gateway = Gateway(clock)
    gateway.down = True
    service, transport_client = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        service.planner.hints((*LIVE, NOTIFICATIONS), clock())
        await service.start()
        service.confirm_identity(CONTEXT.identity)
        await run.run(1)
        # Two answers in a row, and at most one more read already running.
        requests = sum(len(times) for times in gateway.reads.values())
        assert 2 <= requests <= 3
        assert service.condition is LocalCondition.PAUSED
        assert service.budget.pause_reason == "service_unavailable"
        # Only the first path waits like a path error; the others keep their
        # usual interval, so a new gateway is not held back after an outage.
        results = Counter(
            record.problem for record in service.inventory.records.values()
        )
        assert results[ReadProblem.SERVICE_UNAVAILABLE] == 1
        # Further failures grow the pause (60, 120, 300 s) as before, with
        # one read after each pause.
        await run.run(ACCESS_BACKOFF[0] + ACCESS_BACKOFF[1] + ACCESS_BACKOFF[2] - 1)
        requests = sum(len(times) for times in gateway.reads.values())
        assert run.pauses >= 3, run.pause_lengths
        assert requests <= run.pauses + 1
        assert max(run.pause_lengths) == pytest.approx(ACCESS_BACKOFF[2])
        gateway.down = False
        await run.run(ACCESS_BACKOFF[3] + 60)
        assert service.condition is LocalCondition.READY
        records = service.inventory.records
        assert all(records[r.target].confirmed for r in LIVE)
        assert transport_client.health()["failures_by_class"]["http_5xx"] == 4
    finally:
        await service.close()


async def test_two_new_paths_answering_5xx_in_a_row_pause_once(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """Both radio paths found by the same search answer 503 one after the
    other: the second one pauses (two server errors in a row) and keeps its
    usual interval once. When the two are due together again, the first is
    known for its server error and counts neither way, so nothing pauses any
    more."""
    gateway = Gateway(clock)
    service, transport_client = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        await _confirmed_live(service, run)
        service.planner.hints(RADIO, clock())
        await run.run(2 * HOUR)
        assert run.pauses == 1, (run.pause_times, dict(gateway.reads))
        records = service.inventory.records
        for request in RADIO:
            assert records[request.target].problem == ReadProblem.SERVICE_UNAVAILABLE
            assert records[request.target].failures == 3
        reads = sorted(len(gateway.reads[request.path]) for request in RADIO)
        assert reads == [3, 4]
        assert transport_client.health()["failures_by_class"] == {"http_5xx": 7}
    finally:
        await service.close()


async def test_an_explicit_read_of_a_path_without_a_value_pauses_nothing(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """A refresh after a cloud write can ask a path the local access never
    read: its server error ends only that read, not the access."""
    gateway = Gateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        await _confirmed_live(service, run)
        operation = service.request((RADIO[0],))
        await run.run(10)
        assert operation.done and operation.problem is None
        result = operation.results[RADIO[0].target]
        assert result.state is ReadState.PATH_ERROR and result.status == 503
        assert run.pauses == 0
        assert len(gateway.reads[RADIO[0].path]) == 1
    finally:
        await service.close()


async def test_after_a_restart_the_paths_keep_their_wait(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """The saved schedule keeps the problem and the stage of both radio
    paths; a new read client does not know them yet, so the two due
    together pause at most once, and their wait goes on growing."""
    gateway = Gateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        await _confirmed_live(service, run)
        service.planner.hints(RADIO, clock())
        await run.run(1800)  # read at the start and after 15 minutes
        assert run.pauses == 1
        stages = sorted(
            service.inventory.records[request.target].failures for request in RADIO
        )
        assert stages == [1, 2]
    finally:
        await service.close()
    for request in RADIO:
        assert len(gateway.reads[request.path]) == 2
    restarted, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(restarted, clock, gateway)
    try:
        await restarted.start()
        restarted.confirm_identity(CONTEXT.identity)
        records = restarted.inventory.records
        for request in RADIO:
            assert records[request.target].problem == ReadProblem.SERVICE_UNAVAILABLE
            assert not records[request.target].confirmed
        assert sorted(records[r.target].failures for r in RADIO) == stages
        await run.run(2 * HOUR)
        assert run.pauses <= 1
        assert all(records[r.target].confirmed for r in LIVE)
        for request in RADIO:
            assert records[request.target].failures == 3
            assert records[request.target].problem == ReadProblem.SERVICE_UNAVAILABLE
        reads = sorted(len(gateway.reads[request.path]) for request in RADIO)
        assert reads == [3, 4]
    finally:
        await restarted.close()


def test_a_pausing_5xx_moves_the_wait_only_of_a_path_known_for_it() -> None:
    """The server error that paused the access (the second in a row): a path
    that answered a server error before (saved over a restart) waits longer
    and longer; a path without such a history keeps its usual interval."""
    from custom_components.bosch_buderus_heating.local_polling.inventory import (
        ResourceInventory,
    )
    from custom_components.bosch_buderus_heating.local_read import ReadResult

    inventory = ResourceInventory(CONTEXT.identity)
    known, new = (inventory.add(request, 0) for request in RADIO)
    known.problem, known.failures = ReadProblem.SERVICE_UNAVAILABLE, 1
    for record in (known, new):
        inventory.accept(
            ReadResult(
                record.request,
                ReadState.ACCESS_ERROR,
                503,
                ReadProblem.SERVICE_UNAVAILABLE,
            ),
            100,
            started=100,
        )
    assert known.failures == 2 and known.due == 100 + SERVER_ERROR_RETRY[1]
    assert known.problem == ReadProblem.SERVICE_UNAVAILABLE
    assert new.failures == 0 and new.problem is None
    assert new.due == 100 + inventory.period(new.request)


# ------------------------------------------------------- the read client


async def test_the_client_rules_for_server_errors(gateways, clock) -> None:
    from tests.test_local_read import client

    statuses: list[int] = []

    async def reply(raw, writer):
        status = statuses.pop(0)
        headers = {"Retry-After": "7200"} if status == 503 else {}
        writer.write(
            wire_reply(
                payload() if status == 200 else b"{}", status=status, headers=headers
            )
        )
        await writer.drain()

    _, seen, _, binding = await gateways(reply)
    transport_client, budget = client(binding, clock)
    first, second = RADIO
    async with transport_client:
        # A path without a value: an error of this path only, also with a
        # Retry-After; the brake widens the spacing.
        statuses.append(503)
        result = await transport_client.read(first, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR and not result.stop_access
        assert result.status == 503
        assert result.problem == ReadProblem.SERVICE_UNAVAILABLE
        assert budget.pause_seconds == 0
        assert budget.start_spacing()["brake_reason"] == "server_error"
        # Another path without a value right after it: two in a row pause.
        clock.advance(2)
        statuses.append(500)
        result = await transport_client.read(second, unconfirmed=True)
        assert result.state is ReadState.ACCESS_ERROR
        assert budget.remaining_seconds == 60
        clock.advance(61)
        # A path already known for its server error never pauses.
        statuses.append(503)
        result = await transport_client.read(first, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR and budget.pause_seconds == 0
        # A path that gave a value: the access pauses, with its Retry-After.
        clock.advance(2)
        statuses.append(503)
        result = await transport_client.read(LIVE[0])
        assert result.state is ReadState.ACCESS_ERROR
        assert budget.remaining_seconds == 7200
        clock.advance(7201)
        # Any other answer ends a series: the next new path is alone again.
        statuses.extend((200, 502))
        assert (await transport_client.read(LIVE[1])).state is ReadState.SUCCESS
        clock.advance(2)
        result = await transport_client.read(
            request_for_path("/devices/device2/rfErrorCause"), unconfirmed=True
        )
        assert result.state is ReadState.PATH_ERROR
        # The server error of a known path counts neither way.
        statuses.extend((200, 503, 503))
        clock.advance(2)
        assert (await transport_client.read(LIVE[1])).state is ReadState.SUCCESS
        clock.advance(2)
        result = await transport_client.read(first, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR
        clock.advance(2)
        result = await transport_client.read(
            request_for_path("/devices/device3/rfPairedStatus"), unconfirmed=True
        )
        assert result.state is ReadState.PATH_ERROR and budget.pause_seconds == 0
        assert len(seen) == 9
        assert transport_client.health()["server_errors_by_template"] == {
            "/devices/{deviceId}/rfErrorCause": 4,
            "/devices/{deviceId}/rfPairedStatus": 2,
            "/heatingCircuits/{heatingCircuitId}/currentRoomSetpoint": 1,
        }


async def test_a_pause_ends_the_series_of_server_errors(gateways, clock) -> None:
    """RV5 (P83 B3): two new paths answer a server error one after the
    other; the second pauses the access. After the pause its own next server
    error is not the second in a row again: only that path waits, and it is
    known for its server error from then on. (A server error of another new
    path right after the pause still pauses: an overloaded gateway, see
    test_an_overloaded_gateway_pauses_within_two_answers.)"""
    from tests.test_local_read import client

    statuses: list[int] = []

    async def reply(raw, writer):
        writer.write(wire_reply(b"{}", status=statuses.pop(0)))
        await writer.drain()

    _, seen, _, binding = await gateways(reply)
    transport_client, budget = client(binding, clock)
    first, second = RADIO
    async with transport_client:
        statuses.extend((503, 503))
        result = await transport_client.read(first, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR
        clock.advance(2)
        result = await transport_client.read(second, unconfirmed=True)
        assert result.state is ReadState.ACCESS_ERROR
        assert budget.remaining_seconds == 60
        clock.advance(61)
        # The first answer after the pause: a server error of the path that
        # paused is an error of this path only.
        statuses.extend((503, 503))
        result = await transport_client.read(second, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR, result
        assert budget.pause_seconds == 0
        clock.advance(2)
        # Known for it now: never a pause, also right after another one.
        result = await transport_client.read(second, unconfirmed=True)
        assert result.state is ReadState.PATH_ERROR
        assert budget.pause_seconds == 0
        assert len(seen) == 4
        # A server error of a path that gave a value still pauses at once.
        statuses.append(503)
        clock.advance(2)
        result = await transport_client.read(LIVE[0])
        assert result.state is ReadState.ACCESS_ERROR
