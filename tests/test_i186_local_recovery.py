"""#186: recovery of a K40/MX400 local access on a weak Wi-Fi link.

Real polling cycles (HTTPS loopback gateway, synthetic clock, see
test_p80_local_server_errors) through a TCP front that behaves like a gateway
that answers only now and then: it accepts the TCP connection but never
answers the TLS handshake, it does not answer the TCP connection at all (a
listening socket whose queue is full drops the SYN), or it answers the
handshake only after a delay. The reads use a short timeout so that a failed
read takes a fraction of a second of real time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating import (
    gateway_reachable,
    local_read,
    managed_local,
)
from custom_components.bosch_buderus_heating import local_transport as transport
from custom_components.bosch_buderus_heating.local_api.catalog import make_request
from custom_components.bosch_buderus_heating.local_polling import (
    service as service_module,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    ACCESS_BACKOFF,
    CONNECTION_BACKOFF,
    RAMP_UP_READS,
    STEADY_READS,
    STEADY_SECONDS,
)
from custom_components.bosch_buderus_heating.local_probe import (
    LocalEndpoint,
    TransportFailure,
)
from custom_components.bosch_buderus_heating.local_read import (
    LocalReadLimits,
    ReadProblem,
    ReadState,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.local_transport import FailureStage
from tests.test_local_api import example
from tests.test_local_keepalive import KEEP, always, reuse_client
from tests.test_local_keepalive import keepalive_gateway as keepalive_gateway
from tests.test_local_probe import CONTEXT
from tests.test_local_read import REQUEST
from tests.test_local_read import clock as clock
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import wire_reply
from tests.test_p80_local_server_errors import LIVE, Gateway, Run, _service

pytestmark = pytest.mark.usefixtures("socket_enabled")
SIGNAL_ID = "SC.HC1.FlowTempSetp"
SIGNAL = make_request(
    "/signals/{signalId}", parameters={"signalId": SIGNAL_ID}, signal_ids=(SIGNAL_ID,)
)

# A failed read waits this long in real time; the pauses use the synthetic
# clock.
LIMITS = LocalReadLimits(timeout=0.4)


class Front:
    """A TCP front of the loopback gateway, like a gateway on a weak link.

    Modes: ``up`` passes every byte on; ``tls_hang`` accepts the TCP
    connection and never answers the TLS handshake; ``tcp_timeout`` does not
    answer the TCP connection (the SYN is dropped); ``slow_tls`` passes the
    connection on after ``delay`` seconds; ``no_tls`` answers the TLS
    handshake with plain text (a TLS failure). A mode other than ``up`` also
    drops the connections kept open so far.
    """

    def __init__(self, monkeypatch, clock):
        self.monkeypatch, self.clock = monkeypatch, clock
        self.mode = "up"
        self.delay = 0.0
        self.accepted: list[tuple[float, str]] = []
        self._writers: set[asyncio.StreamWriter] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._fillers: list[socket.socket] = []

    async def start(self, target: int) -> None:
        self.target = target
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        # A listening socket with a full queue: further SYNs are dropped and
        # a connection attempt hangs as on a lost link.
        self.hole = socket.socket()
        self.hole.bind(("127.0.0.1", 0))
        self.hole.listen(0)
        address = self.hole.getsockname()
        for _ in range(3):
            filler = socket.socket()
            filler.setblocking(False)
            filler.connect_ex(address)
            self._fillers.append(filler)
        await asyncio.sleep(0.05)
        probe = socket.socket()
        probe.setblocking(False)
        probe.connect_ex(address)
        try:
            _, writable, _ = await asyncio.to_thread(
                __import__("select").select, [], [probe], [], 0.3
            )
            if writable and not probe.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                pytest.skip("this system accepts a connection on a full queue")
        finally:
            probe.close()
        self.set("up")

    def set(self, mode: str, delay: float = 0.0) -> None:
        self.mode, self.delay = mode, delay
        self.monkeypatch.setattr(
            LocalEndpoint,
            "resource_port",
            self.hole.getsockname()[1] if mode == "tcp_timeout" else self.port,
        )
        if mode != "up":
            for writer in tuple(self._writers):
                writer.transport.abort()

    def attempts(self, since: float = -1.0) -> int:
        return sum(at >= since for at, _ in self.accepted)

    async def _pipe(self, reader, writer) -> None:
        with suppress(OSError, asyncio.IncompleteReadError):
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        writer.transport.abort()

    async def _handle(self, reader, writer) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        self._writers.add(writer)
        mode = self.mode
        self.accepted.append((self.clock(), mode))
        upstream = None
        try:
            if mode == "tls_hang":
                with suppress(OSError):
                    while await reader.read(65536):
                        pass
                return
            if mode == "no_tls":
                with suppress(OSError):
                    await reader.read(65536)
                    writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                    await writer.drain()
                return
            if mode == "slow_tls":
                await asyncio.sleep(self.delay)
            up_reader, upstream = await asyncio.open_connection(
                "127.0.0.1", self.target
            )
            await asyncio.gather(
                self._pipe(reader, upstream), self._pipe(up_reader, writer)
            )
        finally:
            self._writers.discard(writer)
            writer.transport.abort()
            if upstream is not None:
                upstream.transport.abort()
            self._tasks.discard(task)

    async def close(self) -> None:
        self.server.close()
        for writer in tuple(self._writers):
            writer.transport.abort()
        for task in tuple(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.server.wait_closed()
        for filler in self._fillers:
            filler.close()
        self.hole.close()


@pytest.fixture
async def front(monkeypatch, clock):
    result = Front(monkeypatch, clock)
    yield result
    await result.close()


class SignalGateway(Gateway):
    """The gateway of P80 with one controller signal as well: the signal
    track and the data point track read side by side (LAT01)."""

    async def __call__(self, raw, writer, number):
        path = raw.split(b" ", 2)[1].decode()
        if path == SIGNAL.path and not self.down:
            self.reads[path].append(self.clock())
            # The answer form of the documented signal example.
            answer = {**example("/signals/SRC.RelativeTime"), "id": SIGNAL.path}
            body = json.dumps(answer).encode()
            writer.write(wire_reply(body, headers=dict(KEEP)))
            return
        await super().__call__(raw, writer, number)


class Concurrency:
    """The reads in flight at once, per phase of a test.

    A loopback read can end before the service starts its second read, so
    whether two reads overlap would depend on timing. After ``pair()`` the
    first read of the phase waits (up to two seconds of real time) until a
    second read is in flight, so both slots overlap exactly when the service
    starts the second read while the first one runs. A service that reads
    one at a time still shows one read at a time.
    """

    PAIR_WAIT = 2.0

    def __init__(self, client):
        self.now = 0
        self.most = 0
        self._pair: asyncio.Event | None = None
        read = client.read

        async def counted(*args, **kwargs):
            self.now += 1
            self.most = max(self.most, self.now)
            try:
                pair = self._pair
                if pair is not None:
                    if self.now >= 2:
                        pair.set()
                    elif not pair.is_set():
                        with suppress(TimeoutError):
                            await asyncio.wait_for(pair.wait(), self.PAIR_WAIT)
                return await read(*args, **kwargs)
            finally:
                self.now -= 1

        client.read = counted

    def pair(self) -> None:
        """Hold the first read of the next phase until a second one runs."""
        self._pair = asyncio.Event()

    def reset(self) -> None:
        self.most = self.now
        self._pair = None


async def _started(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, kind=None
):
    gateway = (kind or SignalGateway)(clock)
    service, client = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    client._limits = LIMITS
    await front.start(LocalEndpoint.resource_port)
    run = Run(service, clock, gateway)
    service.inventory.signal_ids = frozenset({SIGNAL_ID})
    service.planner.hints((*LIVE, SIGNAL), clock())
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await run.run(60)
    assert service.condition is LocalCondition.READY
    return service, client, gateway, run


async def _until_paused(run, limit: float = 120.0) -> None:
    service = run.service
    end = run.clock() + limit
    while service.budget.pause_seconds == 0 and run.clock() < end:
        await run.run(0.5)
    assert service.budget.pause_seconds > 0


# ------------------------------------------------------ F1: one probe read


@pytest.mark.parametrize("mode", ["tls_hang", "tcp_timeout"])
async def test_after_a_pause_only_one_probe_read_until_one_succeeds(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, mode
) -> None:
    service, client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    reads = Concurrency(client)
    try:
        # Both read slots are in use while the gateway answers (LAT01).
        reads.pair()
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        assert reads.most == 2
        front.set(mode)
        await _until_paused(run)
        for _ in range(3):
            # Each pause ends with a single read, which fails again.
            reads.reset()
            since = clock()
            await run.run(service.budget.pause_seconds + 0.01)
            await _until_paused(run)
            assert reads.most == 1, mode
            if mode == "tls_hang":
                assert front.attempts(since) == 1
        front.set("up")
        reads.reset()
        failures = service._failures
        starts: list[tuple[str, int]] = []
        counted = client.read

        async def staged(*args, **kwargs):
            # The recovery stage and the reads already running at each start.
            starts.append((service.recovery_diagnostics()["stage"], reads.now))
            return await counted(*args, **kwargs)

        client.read = staged
        before = len(gateway.reads[LIVE[0].path]) + len(gateway.reads[SIGNAL.path])
        await run.run(service.budget.pause_seconds + 0.01)
        # The probe read succeeded; the reads go on one at a time (p9-i186).
        assert reads.most == 1 and not service._probing
        assert starts[0] == ("probe", 0)
        assert len(gateway.reads[LIVE[0].path]) + len(gateway.reads[SIGNAL.path]) > (
            before
        )
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        # The ramp-up: RAMP_UP_READS further reads, each alone.
        ramp = [start for start in starts if start[0] == "ramp_up"]
        assert ramp == [("ramp_up", 0)] * RAMP_UP_READS, starts
        assert not service.ramping
        assert service.recovery_diagnostics()["stage"] == "normal"
        # Then both slots read again.
        reads.reset()
        reads.pair()
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        assert reads.most == 2
        assert service.condition is LocalCondition.READY
        # The pause steps start again from the first only after a run of
        # working reads a minute after the probe, not after one read.
        assert service._failures == failures > 0
        await run.run(STEADY_SECONDS + 10)
        assert service.recovery_diagnostics()["successes_in_row"] >= STEADY_READS
        assert service._failures == 0
    finally:
        await service.close()


# ------------------------------- F2: no extra inspection, same strict pin


async def _client(keepalive_gateway, clock, front, responder=always):
    _, state, binding = await keepalive_gateway(responder)
    await front.start(LocalEndpoint.resource_port)
    transport_client, budget = reuse_client(binding, clock, limits=LIMITS)
    return transport_client, budget, state


async def _read(transport_client, budget, clock):
    clock.advance(max(budget.remaining_seconds, 1.0))
    result = await transport_client.read(REQUEST)
    if result.problem == ReadProblem.REUSED_CONNECTION_CLOSED:
        # The kept connection the front dropped: read again at once, as the
        # polling service does, over a new connection.
        clock.advance(max(budget.remaining_seconds, 1.0))
        result = await transport_client.read(REQUEST)
    return result


async def test_a_slow_handshake_no_longer_fails_the_certificate_inspection(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    """The 2-second case: the separate inspection had less time than a read
    (2 of 5 seconds, here 0.1 of 0.4); a handshake in between failed it. The
    read client gives it the time of its own new connection, whatever the
    default of the setup is."""
    monkeypatch.setattr(transport, "CONNECT_TIMEOUT", 0.1)
    transport_client, budget, state = await _client(keepalive_gateway, clock, front)
    front.set("slow_tls", 0.2)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.SUCCESS, result
        assert transport_client.metrics.tls_inspections == 1
        assert len(state.requests) == 1


@pytest.mark.parametrize("mode", ["tls_hang", "tcp_timeout"])
async def test_a_timeout_at_the_same_address_needs_no_new_inspection(
    keepalive_gateway, clock, front, mode
) -> None:
    transport_client, budget, state = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        front.set(mode)
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.ACCESS_ERROR
        assert result.problem == TransportFailure.TIMEOUT
        assert budget.pause_seconds > 0
        attempts = front.attempts()
        front.set("up")
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        # One connection for the request only, no inspection before it.
        assert transport_client.metrics.tls_inspections == 1
        assert front.attempts() - attempts == 1
        assert len(state.requests) == 2


async def test_a_changed_certificate_after_a_timeout_is_still_refused(
    keepalive_gateway, clock, front
) -> None:
    """Without the inspection the request's own pin refuses another
    certificate before anything (the token) is sent, and the access stops."""
    transport_client, budget, state = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        front.set("tls_hang")
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        # The gateway comes back with another certificate at the same address.
        port = LocalEndpoint.resource_port
        _, replaced, _ = await keepalive_gateway(always, certificate=1)
        front.target = LocalEndpoint.resource_port
        LocalEndpoint.resource_port = port
        front.set("up")
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.ACCESS_ERROR
        assert result.problem == TransportFailure.TLS_CHANGED
        assert result.http_requests == 0 and not replaced.requests
        assert transport_client.metrics.tls_inspections == 1
        attempts = front.attempts()
        again = await _read(transport_client, budget, clock)
        assert again.problem == TransportFailure.TLS_CHANGED
        assert front.attempts() == attempts and not replaced.requests
        assert len(state.requests) == 1


async def test_after_an_inspection_the_request_has_the_full_time_of_a_read(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    """The first read needs the inspection and a new connection: two slow
    handshakes of 0.25 s each fit, although together they exceed 0.4 s and
    the margin of the inspection."""
    monkeypatch.setattr(local_read, "INSPECTION_MARGIN", 0.05)
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    front.set("slow_tls", 0.25)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.SUCCESS, result
        assert transport_client.metrics.tls_inspections == 1


# ------------------------------------ F3: at most 300 s for a lost link


def _pause_steps(run) -> list[float]:
    return [round(length) for length in run.pause_lengths]


@pytest.mark.parametrize("mode", ["tls_hang", "tcp_timeout"])
async def test_connection_failures_pause_at_most_five_minutes(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, mode
) -> None:
    """An hour without an answer: 60, 120, then 300 s for good, one probe
    each time; a rate limit or a server error still grows to 600 s."""
    service, client, _gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    try:
        assert CONNECTION_BACKOFF == (60.0, 120.0, 300.0)
        assert ACCESS_BACKOFF[-1] == 600.0
        run.reset()
        inspections = client.metrics.tls_inspections
        front.set(mode)
        await run.run(3600)
        steps = _pause_steps(run)
        assert steps[:3] == [60, 120, 300], steps
        assert set(steps[3:]) == {300}, steps
        assert max(run.pause_lengths) <= 300.0 + 1e-6
        assert set(run.reasons) == {"connection"}
        # One read per pause, each a single connection attempt (no second
        # read, no inspection before it).
        assert client.metrics.tls_inspections == inspections
        if mode == "tls_hang":
            # Both running reads failed together at the start of the outage;
            # after that exactly one attempt per pause.
            assert front.attempts(run.pause_times[0] + 1) == len(steps) - 1
    finally:
        await service.close()


async def test_server_errors_still_grow_to_ten_minutes(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    service, _client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    try:
        run.reset()
        gateway.down = True  # every path answers 503
        await run.run(3600)
        steps = _pause_steps(run)
        assert steps[:4] == [60, 120, 300, 600], steps
        assert set(run.reasons) == {"service_unavailable"}
    finally:
        await service.close()


# --------------------------- F5: available again only after a read succeeds


async def test_available_again_only_after_a_successful_read(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, caplog
) -> None:
    service, client, _gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    # The health history and its log line, fed like the managed source.
    source = managed_local.LocalSource(SimpleNamespace(closed=False), "local", None)
    monkeypatch.setattr(managed_local, "monotonic", clock)
    caplog.set_level(logging.INFO, logger=managed_local.__name__)
    observe = run._observe

    def observed() -> None:
        observe()
        source._note(service.condition, service.budget.pause_reason)

    run._observe = observed
    observed()
    starts: list[tuple[LocalCondition, object, object]] = []
    read = client.read

    async def watched(*args, **kwargs):
        # The state at the start of each read: the entities' view.
        starts.append(
            (
                service.condition,
                gateway_reachable.local_access((service.snapshot(),)),
                service.budget.pause_reason or service.recovering_reason,
            )
        )
        return await read(*args, **kwargs)

    client.read = watched
    try:
        front.set("tls_hang")
        await _until_paused(run)
        down_at = run.pause_times[0]
        starts.clear()
        await run.run(60 + 120 + 300 + 5)
        # Three probes failed; at each start the access still counted as
        # paused, with the reason of the pause, and the gateway as not
        # reachable through it.
        assert len(starts) == 3
        assert {item[0] for item in starts} == {LocalCondition.PAUSED}
        assert {item[1] for item in starts} == {(False, gateway_reachable.PAUSED)}
        assert {item[2] for item in starts} == {"connection"}
        assert not [r for r in caplog.records if "available again" in r.getMessage()]
        front.set("up")
        starts.clear()
        await run.run(service.budget.pause_seconds + 0.01)
        assert starts[0][0] is LocalCondition.PAUSED
        assert service.condition is LocalCondition.READY
        assert gateway_reachable.local_access((service.snapshot(),)) == (
            True,
            gateway_reachable.READY,
        )
        messages = [
            r.getMessage()
            for r in caplog.records
            if "available again" in r.getMessage()
        ]
        assert len(messages) == 1
        seconds = int(messages[0].rsplit(" ", 2)[1])
        assert seconds == pytest.approx(clock() - down_at, abs=5)
        # One pause in the history for the whole outage, not one per step.
        assert source._pauses.diagnostics()["pauses_total"] == 1
        assert [c["condition"] for c in source._changes][-2:] == ["paused", "ready"]
    finally:
        await service.close()


# ------------------------------- F4: the stage of a failure, no extra load


def _cases(transport_client) -> list[dict[str, object]]:
    return transport_client.health()["recent_failures"]


@pytest.mark.parametrize(
    ("mode", "stage"),
    [
        ("tls_hang", FailureStage.TLS_HANDSHAKE),
        ("tcp_timeout", FailureStage.TCP_CONNECT),
    ],
)
@pytest.mark.parametrize("inspected", [False, True])
async def test_a_timeout_names_its_stage(
    keepalive_gateway, clock, front, caplog, mode, stage, inspected
) -> None:
    """TCP or TLS, with and without the certificate inspection before."""
    caplog.set_level(logging.DEBUG, logger="custom_components.bosch_buderus_heating")
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        if not inspected:
            assert (
                await _read(transport_client, budget, clock)
            ).state is ReadState.SUCCESS
        attempts = front.attempts()
        front.set(mode)
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        health = transport_client.health()
        assert health["failure_stages"] == {stage.value: 1}
        (case,) = _cases(transport_client)
        assert case["stage"] == stage.value and case["failure"] == "request_timeout"
        assert case["inspection"] is inspected
        assert case["connection"] == (None if inspected else "new")
        assert 300 <= case["after_ms"] < 2000
        assert set(case) == {
            "at",
            "stage",
            "failure",
            "connection",
            "inspection",
            "after_ms",
        }
        assert "127.0.0.1" not in repr(health)
        assert any(
            f"failed at stage {stage.value} (request_timeout)" in r.getMessage()
            for r in caplog.records
        )
        # One connection attempt, nothing else sent for the stage.
        if mode == "tls_hang":
            assert front.attempts() - attempts == 1
        assert result.http_requests == 0


async def test_a_refused_connection_is_a_tcp_failure(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    transport_client, budget, _ = await _client(keepalive_gateway, clock, front)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        front.set("tls_hang")  # drops the kept connection
        monkeypatch.setattr(LocalEndpoint, "resource_port", port)
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.CONNECT
        assert transport_client.health()["failure_stages"] == {"tcp_connect": 1}


async def test_no_answer_to_a_sent_request_is_a_request_timeout(
    keepalive_gateway, clock, front
) -> None:
    async def silent(raw, writer, number):
        await asyncio.sleep(5)

    transport_client, budget, state = await _client(
        keepalive_gateway, clock, front, silent
    )
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.PATH_ERROR
        assert result.problem == TransportFailure.TIMEOUT
        assert len(state.requests) == 1
        assert transport_client.health()["failure_stages"] == {"request_timeout": 1}


async def test_an_answer_that_breaks_off_is_a_response_failure(
    keepalive_gateway, clock, front
) -> None:
    async def broken(raw, writer, number):
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b'Content-Length: 100\r\n\r\n{"id":'
        )
        await writer.drain()
        return False

    transport_client, budget, _ = await _client(keepalive_gateway, clock, front, broken)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.PATH_ERROR
        assert result.problem == TransportFailure.INVALID_RESPONSE
        assert result.broke_off
        assert transport_client.health()["failure_stages"] == {"response": 1}
        # No sign of a working link, and no answer either.
        assert not service_module._answered(result)
        assert service_module._unanswered(result)


@pytest.mark.parametrize(
    "content_type", ["text/html", "application/json; charset=latin-1"]
)
async def test_an_answer_of_another_form_shows_the_link_working(
    keepalive_gateway, clock, front, content_type
) -> None:
    """A complete answer with another content type or charset: the same
    problem code as an answer that broke off, but the gateway answered."""

    async def other(raw, writer, number):
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: "
            + content_type.encode()
            + b"\r\nContent-Length: 2\r\n\r\n{}"
        )
        await writer.drain()
        return False

    transport_client, budget, _ = await _client(keepalive_gateway, clock, front, other)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.PATH_ERROR
        assert result.problem == TransportFailure.INVALID_RESPONSE
        assert result.status == 200
        assert not result.broke_off
        assert service_module._answered(result)
        assert not service_module._unanswered(result)


async def test_a_changed_certificate_is_a_certificate_failure(
    keepalive_gateway, clock, front
) -> None:
    transport_client, budget, _ = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        port = LocalEndpoint.resource_port
        await keepalive_gateway(always, certificate=1)
        front.target = LocalEndpoint.resource_port
        LocalEndpoint.resource_port = port
        front.set("tls_hang")
        front.set("up")
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TLS_CHANGED
        assert transport_client.health()["failure_stages"] == {"certificate": 1}


async def test_the_failure_cases_are_bounded(keepalive_gateway, clock, front) -> None:
    transport_client, budget, _ = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        front.set("tls_hang")
        for _ in range(12):
            await _read(transport_client, budget, clock)
        assert len(_cases(transport_client)) == 10
        assert transport_client.health()["failure_stages"] == {"tls_handshake": 12}


async def test_a_closed_socket_remembers_whether_tcp_stood() -> None:
    """The socket of a new connection keeps the answer when it closes: the
    HTTP library may close it before the failed read looks at it."""
    server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    address = server.sockets[0].getsockname()
    try:
        connected = local_read._TracedSocket(socket.AF_INET, socket.SOCK_STREAM)
        connected.setblocking(False)
        await asyncio.get_running_loop().sock_connect(connected, address)
        assert connected.tcp_connected()
        connected.close()
        assert connected.tcp_seen is True and connected.tcp_connected()
        unused = local_read._TracedSocket(socket.AF_INET, socket.SOCK_STREAM)
        assert not unused.tcp_connected()
        unused.close()
        assert unused.tcp_seen is False and not unused.tcp_connected()
    finally:
        server.close()
        await server.wait_closed()


# ------------------- RV095B3: any answer of the gateway ends the probe


class AnsweringGateway(SignalGateway):
    """Answers every path with ``status`` while it is set."""

    def __init__(self, clock):
        super().__init__(clock)
        self.status: int | None = None

    async def __call__(self, raw, writer, number):
        if self.status is None:
            await super().__call__(raw, writer, number)
            return
        path = raw.split(b" ", 2)[1].decode()
        self.reads[path].append(self.clock())
        writer.write(wire_reply(b"{}", status=self.status, headers=dict(KEEP)))


def _answered_reads(gateway) -> int:
    return sum(len(times) for times in gateway.reads.values())


@pytest.mark.parametrize(
    ("state", "status", "problem", "answered"),
    [
        (ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND, True),
        (ReadState.PATH_ERROR, 400, ReadProblem.HTTP_ERROR, True),
        (ReadState.PATH_ERROR, 409, ReadProblem.CONFLICT, True),
        (ReadState.PATH_ERROR, 302, TransportFailure.REDIRECT, True),
        (ReadState.PATH_ERROR, 200, "decode_failed", True),
        (ReadState.PATH_ERROR, 403, ReadProblem.FORBIDDEN, False),
        (ReadState.PATH_ERROR, 408, TransportFailure.TIMEOUT, False),
        (ReadState.PATH_ERROR, 200, TransportFailure.TIMEOUT, False),
        (ReadState.PATH_ERROR, 200, TransportFailure.INVALID_RESPONSE, True),
        (ReadState.PATH_ERROR, None, TransportFailure.TIMEOUT, False),
        (ReadState.PATH_ERROR, 500, ReadProblem.SERVICE_UNAVAILABLE, False),
        (ReadState.PATH_ERROR, 503, ReadProblem.SERVICE_UNAVAILABLE, False),
        (ReadState.ACCESS_ERROR, 401, ReadProblem.AUTH_REQUIRED, False),
        (ReadState.ACCESS_ERROR, 429, ReadProblem.RATE_LIMITED, False),
        (ReadState.ACCESS_ERROR, None, TransportFailure.TLS, False),
        (ReadState.DEFERRED, None, ReadProblem.BUSY, False),
    ],
)
def test_which_answers_show_the_gateway_reachable(
    state, status, problem, answered
) -> None:
    result = local_read.ReadResult(REQUEST, state, status, problem)
    assert service_module._answered(result) is answered


@pytest.mark.parametrize(
    ("status", "problem", "broke_off", "unanswered"),
    [
        (408, ReadProblem.HTTP_ERROR, False, True),
        (None, TransportFailure.TIMEOUT, False, True),
        (200, TransportFailure.TIMEOUT, False, True),
        (200, TransportFailure.INVALID_RESPONSE, True, True),
        (200, TransportFailure.INVALID_RESPONSE, False, False),
        (200, TransportFailure.BODY_TOO_LARGE, False, False),
        (404, ReadProblem.NOT_FOUND, False, False),
        (503, ReadProblem.SERVICE_UNAVAILABLE, False, False),
    ],
)
def test_which_answers_count_as_unanswered(
    status, problem, broke_off, unanswered
) -> None:
    """Only no answer in time (also 408) and an answer that broke off."""
    result = local_read.ReadResult(
        REQUEST, ReadState.PATH_ERROR, status, problem, broke_off=broke_off
    )
    assert service_module._unanswered(result) is unanswered
    if broke_off:
        assert not service_module._answered(result)


@pytest.mark.parametrize(
    ("status", "reachable"),
    [(404, True), (400, True), (403, False), (408, False), (503, False)],
)
async def test_an_answer_of_the_gateway_ends_the_probe(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, status, reachable
) -> None:
    """A 404 or 400 over the pinned connection shows the gateway reachable:
    the probe ends without a successful read. 403 stays with the handling of
    a refused access, 408 counts as no answer in time and 503 pauses with
    its own backoff."""
    service, client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, AnsweringGateway
    )
    reads = Concurrency(client)
    try:
        front.set("tls_hang")
        await _until_paused(run)
        failures = service._failures
        gateway.status = status
        front.set("up")
        before = _answered_reads(gateway)
        reads.reset()
        await run.run(service.budget.pause_seconds + 0.01)
        # The probe read reached the gateway and got its answer.
        assert reads.most == 1
        assert _answered_reads(gateway) - before >= 1
        access = gateway_reachable.local_access((service.snapshot(),))
        if reachable:
            assert not service._probing
            assert service.condition is LocalCondition.READY
            assert service.recovering_reason is None
            assert access == (True, gateway_reachable.READY)
            # Only a working read resets the backoff.
            assert service._failures == failures
        else:
            assert service._probing
            assert service.condition is LocalCondition.PAUSED
            assert access == (False, gateway_reachable.PAUSED)
        if status == 503:
            assert service.budget.pause_reason == "service_unavailable"
    finally:
        await service.close()


# ------------- RV095B3: direct reads wait for the probe (recordings, system)


async def test_a_direct_read_waits_for_the_probe_read(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    service, client, _gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    source = managed_local.LocalSource(
        SimpleNamespace(closed=False),
        "local",
        SimpleNamespace(to_data=lambda: {"locator": {"value": "gateway"}}),
    )
    source.service, source.client = service, client
    source.context = SimpleNamespace(configuration_current=True)
    monkeypatch.setattr(managed_local, "PROBE_WAIT_SECONDS", 0.01)
    reads = Concurrency(client)
    try:
        assert source._probe_wait(LIVE[0]) is None
        front.set("tls_hang")
        await _until_paused(run)
        # The pause ends; the probe read starts and hangs in the handshake.
        clock.advance(service.budget.pause_seconds + 0.01)
        service.wake()
        for _ in range(50):
            await asyncio.sleep(0)
            if service._workers:
                break
        assert len(service._workers) == 1 and service.budget.pause_seconds == 0
        assert service.probing
        # The access still counts as paused, with the reason of the pause, for
        # the managed source as well (attribute of *Gateway reachable*).
        assert source.pause_reason == "connection"
        reads.reset()
        result = await source.read_explicit(LIVE[0])
        assert result is not None and result.state is ReadState.DEFERRED
        assert result.problem == ReadProblem.BUSY
        assert await source.read_system() == "busy"
        # No second read went to the gateway beside the probe.
        assert reads.most == 1
        await run.idle()
        front.set("up")
        await run.run(service.budget.pause_seconds + 0.01)
        assert service.condition is LocalCondition.READY
        assert not service.probing and source.pause_reason is None
        # p9-i186: during the ramp-up after the probe a direct read still
        # waits while one of its reads runs; the reads go one at a time. A
        # held read makes that moment certain.
        assert service.recovery_diagnostics()["stage"] == "ramp_up"
        held = asyncio.Event()
        read = client.read

        async def held_read(*args, **kwargs):
            await held.wait()
            return await read(*args, **kwargs)

        client.read = held_read
        try:
            service.request(LIVE)
            for _ in range(5000):
                await asyncio.sleep(0)
                if service._workers:
                    break
                # Time passes up to the next due read of the ramp-up.
                now = clock()
                clock.advance(min(max(service.planner.next_wake(now) - now, 0.01), 1.0))
                service.wake()
            assert service.ramping
            busy = source._probe_wait(LIVE[0])
            assert busy is not None and busy.problem == ReadProblem.BUSY
            assert len(service._workers) == 1
        finally:
            held.set()
            client.read = read
        await run.run(10)
        assert service.recovery_diagnostics()["stage"] == "normal"
        assert source._probe_wait(LIVE[0]) is None
    finally:
        await service.close()


# ------------- RV095B3: a pause of another reader ends with one probe read


async def test_a_pause_of_another_reader_ends_with_one_probe_read(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    """The start check or a stored pause: no failed read of the service, yet
    a single read probes the gateway after it, and the access counts as
    paused until that read succeeded."""
    service, client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    reads = Concurrency(client)
    starts: list[LocalCondition] = []
    read = client.read

    async def watched(*args, **kwargs):
        starts.append(service.condition)
        return await read(*args, **kwargs)

    client.read = watched
    try:
        reads.pair()
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        assert reads.most == 2
        assert service._paused_at is None
        await service.budget.pause(60, "connection")
        service.request((*LIVE, SIGNAL))
        await run.run(30)
        assert service.condition is LocalCondition.PAUSED
        reads.reset()
        starts.clear()
        before = _answered_reads(gateway)
        await run.run(service.budget.pause_seconds + 0.01)
        # One read at a time; the first one probed while the access still
        # counted as paused.
        assert reads.most == 1
        assert starts[0] is LocalCondition.PAUSED
        assert _answered_reads(gateway) - before >= 1
        assert service.condition is LocalCondition.READY and not service._probing
    finally:
        await service.close()


# ------------------------- RV095B3: gaps of the mutation check (LOCAL K4)


async def test_a_tls_failure_drops_the_inspected_peer(
    keepalive_gateway, clock, front
) -> None:
    """Only no answer in time or a refused connection keep the peer; after
    a TLS failure the next read inspects the certificate again."""
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    async with transport_client:
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        assert transport_client.metrics.tls_inspections == 1
        front.set("no_tls")
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.ACCESS_ERROR
        assert result.problem == TransportFailure.TLS
        front.set("up")
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        assert transport_client.metrics.tls_inspections == 2


async def test_the_inspection_shares_the_time_of_a_read_among_the_addresses(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    """With two addresses the first one, which never answers, gets half of
    the time; the second one still answers within the time of one read."""
    transport_client, _budget, _state = await _client(keepalive_gateway, clock, front)
    opened = asyncio.open_connection

    async def connect(host, port, **kwargs):
        if host == "192.0.2.1":
            await asyncio.sleep(30)
        return await opened(host, port, **kwargs)

    monkeypatch.setattr(asyncio, "open_connection", connect)
    monkeypatch.setattr(
        transport, "_resolve", AsyncMock(return_value=("192.0.2.1", "127.0.0.1"))
    )
    loop = asyncio.get_running_loop()
    async with transport_client:
        started = loop.time()
        observation = await transport._inspect(
            transport_client._context,
            transport.PortRole.RESOURCES,
            lambda: True,
            transport_client._binding.sha256,
            shared_seconds=1.0,
        )
        elapsed = loop.time() - started
    assert observation.peer == "127.0.0.1"
    assert 0.45 <= elapsed < 0.9, elapsed


async def test_the_inspection_refuses_another_certificate(
    keepalive_gateway, clock, front
) -> None:
    """The first read after a start inspects; a gateway with another
    certificate fails in the inspection itself, before a request connection
    is opened, and names the certificate stage."""
    transport_client, budget, state = await _client(keepalive_gateway, clock, front)
    port = LocalEndpoint.resource_port
    _, replaced, _ = await keepalive_gateway(always, certificate=1)
    front.target = LocalEndpoint.resource_port
    LocalEndpoint.resource_port = port
    async with transport_client:
        with pytest.raises(transport.LocalTransportError) as raised:
            await transport._inspect(
                transport_client._context,
                transport.PortRole.RESOURCES,
                lambda: True,
                transport_client._binding.sha256,
                shared_seconds=1.0,
            )
        assert raised.value.failure == TransportFailure.TLS_CHANGED
        assert raised.value.stage is FailureStage.CERTIFICATE
        attempts = front.attempts()
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TLS_CHANGED
        assert result.http_requests == 0
        # Only the inspection's connection: no request connection after it.
        assert front.attempts() - attempts == 1
        (case,) = _cases(transport_client)
        assert case["stage"] == "certificate" and case["inspection"] is True
        assert not replaced.requests and not state.requests


async def test_a_ready_connection_without_a_sent_request_is_a_request_timeout(
    keepalive_gateway, clock, front
) -> None:
    """TCP and TLS of the request connection completed, the request was not
    sent in time: the stage is the request, not the handshake."""

    async def silent(raw, writer, number):
        await asyncio.sleep(5)

    transport_client, budget, _state = await _client(
        keepalive_gateway, clock, front, silent
    )

    async def unseen(session, trace, params) -> None:
        return None

    # As if the deadline came after the connection and before the headers.
    transport_client._headers_sent = unseen
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        assert transport_client.health()["failure_stages"] == {"request_timeout": 1}


# ------------- B4: a timeout right after the inspection keeps the peer (N2)


@pytest.mark.parametrize("mode", ["tls_hang", "tcp_timeout"])
async def test_a_timeout_right_after_the_inspection_needs_no_second_inspection(
    keepalive_gateway, clock, front, monkeypatch, mode
) -> None:
    """The first read inspects the certificate at the only address; its own
    request then gets no answer in time. The next read pins the same
    certificate without inspecting it again, and the inspection resolved the
    address only once."""
    transport_client, budget, state = await _client(keepalive_gateway, clock, front)
    inspect = transport._inspect
    resolved = AsyncMock(wraps=transport._resolve)
    monkeypatch.setattr(transport, "_resolve", resolved)

    async def then_lost(*args, **kwargs):
        observation = await inspect(*args, **kwargs)
        front.set(mode)
        return observation

    monkeypatch.setattr(transport, "_inspect", then_lost)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.ACCESS_ERROR
        assert result.problem == TransportFailure.TIMEOUT
        assert transport_client.metrics.tls_inspections == 1
        assert resolved.await_count == 1
        monkeypatch.setattr(transport, "_inspect", inspect)
        front.set("up")
        attempts = front.attempts()
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        # One connection for the request only, no inspection before it.
        assert transport_client.metrics.tls_inspections == 1
        assert front.attempts() - attempts == 1
        assert len(state.requests) == 1


async def test_a_timeout_after_the_inspection_of_several_addresses_inspects_again(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    """With a second address the next read inspects again, so that another
    address can answer."""
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    monkeypatch.setattr(
        transport, "_resolve", AsyncMock(return_value=("127.0.0.1", "127.0.0.2"))
    )
    inspect = transport._inspect

    async def then_lost(*args, **kwargs):
        observation = await inspect(*args, **kwargs)
        front.set("tls_hang")
        return observation

    monkeypatch.setattr(transport, "_inspect", then_lost)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        assert transport_client.metrics.tls_inspections == 1
        monkeypatch.setattr(transport, "_inspect", inspect)
        front.set("up")
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        assert transport_client.metrics.tls_inspections == 2


# ---------- B4: the probe starts when a pause ends, without due work (N4)


async def test_a_pause_of_another_reader_ends_with_a_probe_without_due_work(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    """With a long interval nothing falls due when a short pause of another
    reader ends. The single probe read still starts when the pause ends; the
    access does not stand as paused until the next read is due."""
    service, client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    reads = Concurrency(client)
    try:
        service.inventory.interval = 900
        await run.run(65)
        records = [r for r in service.inventory.records.values() if r.confirmed]
        due = min(r.due for r in records)
        assert due > clock() + 100
        await service.budget.pause(30, "connection")
        await run.run(1)
        assert service.condition is LocalCondition.PAUSED
        reads.reset()
        before = _answered_reads(gateway)
        await run.run(service.budget.pause_seconds + 1)
        assert reads.most == 1
        assert _answered_reads(gateway) - before == 1
        assert service.condition is LocalCondition.READY and not service._probing
        # No further read until the records are due again.
        await run.run(due - clock() - 1)
        assert _answered_reads(gateway) - before == 1
    finally:
        await service.close()


async def test_a_probe_without_due_work_is_one_read_per_pause(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    """A probe read without an answer that counts (408) brings no second
    read forward: the next reads follow their own due times."""
    service, client, gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front, AnsweringGateway
    )
    reads = Concurrency(client)
    try:
        service.inventory.interval = 900
        await run.run(65)
        records = [r for r in service.inventory.records.values() if r.confirmed]
        assert min(r.due for r in records) > clock() + 100
        await service.budget.pause(30, "connection")
        await run.run(1)
        gateway.status = 408
        reads.reset()
        at = clock()
        await run.run(service.budget.pause_seconds + 5)
        # One path probes (and retries on its own rules); no other reading is
        # brought forward while the probe has no answer that counts.
        read = {
            path for path, times in gateway.reads.items() if times and times[-1] >= at
        }
        assert len(read) == 1
        assert reads.most == 1
        assert service.condition is LocalCondition.PAUSED and service._probing
    finally:
        await service.close()
