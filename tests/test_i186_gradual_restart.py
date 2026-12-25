"""p9-i186: a gradual restart after a pause of the local access (#186).

After the probe read that ends a pause, the reads go on one at a time for a
few reads (ramp-up) before both tracks read again; the pause steps start
again from the first only after a run of working reads; a new connection
has 6 s and a read 10 s, like the vendor apps; and the keep-alive fallback
is short and never kept up by failures of a lost link.

Real polling cycles through the TCP front of test_i186_local_recovery (a
loopback gateway behind a weak link) and the scheduling double of
test_local_polling_service for the exact state changes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import local_read, managed_local
from custom_components.bosch_buderus_heating import local_transport as transport
from custom_components.bosch_buderus_heating.local_keepalive import (
    FALLBACK_SECONDS,
    LINK_FAILURE_WINDOW,
    ConnectionReuse,
    ReuseFailure,
)
from custom_components.bosch_buderus_heating.local_polling.service import (
    CONNECTION_BACKOFF,
    RAMP_UP_READS,
    STEADY_READS,
    STEADY_SECONDS,
)
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import (
    DEFAULT_READ_LIMITS,
    LocalReadLimits,
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.test_i186_local_recovery import (
    LIVE,
    SIGNAL,
    Concurrency,
    _cases,
    _client,
    _read,
    _started,
    _until_paused,
)
from tests.test_i186_local_recovery import front as front
from tests.test_local_keepalive import answer
from tests.test_local_keepalive import keepalive_gateway as keepalive_gateway
from tests.test_local_polling import REQUEST
from tests.test_local_polling_service import advance, settle
from tests.test_local_polling_service import setup as setup
from tests.test_local_probe import CONTEXT
from tests.test_local_read import clock as clock
from tests.test_local_transport import certificates as certificates

pytestmark = pytest.mark.usefixtures("socket_enabled")


def _source(service, client=None):
    source = managed_local.LocalSource(SimpleNamespace(closed=False), "local", None)
    source.service, source.client = service, client
    source.context = SimpleNamespace(configuration_current=True)
    return source


# ------------------------------------------- the ramp-up, step by step


async def test_the_ramp_up_after_the_probe_step_by_step(setup) -> None:
    """Probe, then RAMP_UP_READS reads one at a time, then normal; direct
    reads wait during the probe and the ramp-up; the diagnostics show the
    stage."""
    service, clock, client, _ = setup
    source = _source(service)
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    assert len(client.calls) == 1
    assert service.recovery_diagnostics()["stage"] == "normal"
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.TIMEOUT)
    await service._access_error(lost)
    assert service.recovery_diagnostics()["stage"] == "probe"
    assert service.condition is LocalCondition.PAUSED
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    # The probe read succeeded: available again, still one read at a time.
    assert len(client.calls) == 2
    assert service.condition is LocalCondition.READY
    assert not service.probing
    diagnostics = service.recovery_diagnostics()
    assert diagnostics == {
        "stage": "ramp_up",
        "ramp_up_reads_left": RAMP_UP_READS,
        "successes_in_row": 1,
        "pause_step": 1,
        "ramp_ups": 1,
        "ramp_ups_interrupted": 0,
    }
    assert source._recovery_diagnostics() == diagnostics
    # Between the reads of the ramp-up a direct read may go; while one of
    # them runs, it waits.
    assert source._probe_wait(REQUEST) is None
    for left in range(RAMP_UP_READS - 1, -1, -1):
        client.hold = asyncio.Event()
        await advance(service, clock, 61)
        assert service._workers and service.ramping
        busy = source._probe_wait(REQUEST)
        assert busy is not None and busy.problem == ReadProblem.BUSY
        client.hold.set()
        await settle()
        client.hold = None
        assert service.recovery_diagnostics()["ramp_up_reads_left"] == left
    assert not service.ramping
    assert service.recovery_diagnostics()["stage"] == "normal"
    client.hold = asyncio.Event()
    service.request((REQUEST,))
    await advance(service, clock, 1)
    assert service._workers
    # A normal read runs: a direct read may go beside it.
    assert source._probe_wait(REQUEST) is None
    client.hold.set()
    await settle()
    client.hold = None


async def test_a_read_without_an_answer_starts_the_ramp_up_again(setup) -> None:
    """A request without an answer in time (no pause) during the ramp-up:
    the ramp-up starts again from its first read and the run of working
    reads from zero; a working read then counts again."""
    service, clock, client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    await advance(service, clock, 61)
    assert service.recovery_diagnostics()["ramp_up_reads_left"] == RAMP_UP_READS - 1
    client.result = ReadResult(
        REQUEST, ReadState.PATH_ERROR, problem=TransportFailure.TIMEOUT, http_requests=1
    )
    await advance(service, clock, 61)
    diagnostics = service.recovery_diagnostics()
    assert diagnostics["ramp_up_reads_left"] == RAMP_UP_READS
    assert diagnostics["successes_in_row"] == 0
    assert service.condition is LocalCondition.READY
    client.result = None
    await advance(service, clock, 61)
    diagnostics = service.recovery_diagnostics()
    assert diagnostics["ramp_up_reads_left"] == RAMP_UP_READS - 1
    assert diagnostics["successes_in_row"] == 1


async def test_a_read_from_before_the_pause_does_not_end_the_probe(setup) -> None:
    """A read that started before the pause and succeeds after it says
    nothing about the link after the pause: the access still waits for its
    probe read, and the run of working reads does not grow."""
    service, clock, client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    client.hold = asyncio.Event()
    service.request((REQUEST,))
    await advance(service, clock, 1)
    assert service._workers
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    in_row = service.recovery_diagnostics()["successes_in_row"]
    client.hold.set()
    await settle()
    assert not service._workers
    assert service.recovery_diagnostics()["stage"] == "probe"
    assert service.recovery_diagnostics()["successes_in_row"] == in_row
    client.hold = None


async def test_a_pause_of_another_reader_ends_a_ramp_up(setup) -> None:
    service, clock, _client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    assert service.recovery_diagnostics()["stage"] == "ramp_up"
    await service.budget.pause(30, "connection")
    await advance(service, clock, 1)
    diagnostics = service.recovery_diagnostics()
    assert diagnostics["stage"] == "probe"
    assert diagnostics["ramp_ups_interrupted"] == 1


async def test_the_pause_steps_need_a_run_of_working_reads(setup) -> None:
    """STEADY_READS working reads alone are not enough within the first
    minute after the probe; the pause steps start again from the first once
    the run lasts STEADY_SECONDS."""
    service, clock, _client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    assert service._failures == 1
    # Further working reads within the first minute (as with a short
    # interval): no reset yet.
    for _ in range(STEADY_READS + 2):
        service.request((REQUEST,))
        await advance(service, clock, 1)
    assert service.recovery_diagnostics()["successes_in_row"] >= STEADY_READS
    assert service._failures == 1
    await advance(service, clock, STEADY_SECONDS)
    assert service._failures == 0


async def test_a_long_interval_still_needs_the_run_of_working_reads(setup) -> None:
    """A long interval (one read a minute): STEADY_SECONDS pass after the
    probe long before STEADY_READS working reads; the pause step stays until
    the last of them, then starts again from the first."""
    service, clock, _client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    probed_at = clock()
    assert service.recovery_diagnostics()["successes_in_row"] == 1
    while service.recovery_diagnostics()["successes_in_row"] < STEADY_READS - 1:
        await advance(service, clock, 61)
        assert clock() - probed_at > STEADY_SECONDS
        assert service._failures == 1
        assert service.recovery_diagnostics()["pause_step"] == 1
    await advance(service, clock, 61)
    assert service.recovery_diagnostics()["successes_in_row"] == STEADY_READS
    assert service._failures == 0


@pytest.mark.parametrize(
    ("broke_off", "restarts"),
    [(False, False), (True, True)],
    ids=["another_form", "broke_off"],
)
async def test_an_answer_of_another_form_counts_during_the_ramp_up(
    setup, broke_off, restarts
) -> None:
    """An answer the gateway sent complete, only in another form (another
    content type or charset), shows the link working: the ramp-up goes on.
    An answer that broke off starts the ramp-up again, like no answer."""
    service, clock, client, _ = setup
    await service.start()
    service.confirm_identity(CONTEXT.identity)
    await settle()
    lost = ReadResult(REQUEST, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT)
    await service._access_error(lost)
    await advance(service, clock, CONNECTION_BACKOFF[0] + 1)
    await advance(service, clock, 61)
    before = service.recovery_diagnostics()
    assert before["ramp_up_reads_left"] == RAMP_UP_READS - 1
    client.result = ReadResult(
        REQUEST,
        ReadState.PATH_ERROR,
        200,
        TransportFailure.INVALID_RESPONSE,
        http_requests=1,
        broke_off=broke_off,
    )
    await advance(service, clock, 61)
    client.result = None
    diagnostics = service.recovery_diagnostics()
    if restarts:
        assert diagnostics["ramp_up_reads_left"] == RAMP_UP_READS
        assert diagnostics["successes_in_row"] == 0
    else:
        assert diagnostics["ramp_up_reads_left"] == RAMP_UP_READS - 2
        assert diagnostics["successes_in_row"] == before["successes_in_row"]
    assert service.condition is LocalCondition.READY


# ------------------------------------- real cycles: a flapping link


async def test_a_link_lost_again_during_the_ramp_up_keeps_the_pause_steps_growing(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
) -> None:
    """The link answers the probe and fails again right after it, as on
    20 December: the pauses grow 60, 120, 300 s instead of starting again
    at 60 s after each single answer; each ramp-up counts as cut short.
    Once the link holds, the ramp-up completes and the steps start over."""
    service, client, _gateway, run = await _started(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, front
    )
    read = client.read

    async def flapping(*args, **kwargs):
        stage = service.recovery_diagnostics()["stage"]
        result = await read(*args, **kwargs)
        if stage == "probe" and result.state is ReadState.SUCCESS and flap:
            front.set("tls_hang")  # lost again right after the probe
        return result

    client.read = flapping
    flap = True
    try:
        run.reset()
        front.set("tls_hang")
        await _until_paused(run)
        for _ in range(4):
            front.set("up")
            await run.run(service.budget.pause_seconds + 0.01)
            await _until_paused(run)
        steps = [round(length) for length in run.pause_lengths]
        assert steps[:4] == [60, 120, 300, 300], steps
        diagnostics = service.recovery_diagnostics()
        assert diagnostics["ramp_ups"] == 4
        assert diagnostics["ramp_ups_interrupted"] == 4
        assert diagnostics["pause_step"] == len(CONNECTION_BACKOFF) + 1
        # The link holds again.
        flap = False
        front.set("up")
        reads = Concurrency(client)
        await run.run(service.budget.pause_seconds + 0.01)
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        assert service.recovery_diagnostics()["stage"] == "normal"
        reads.reset()
        reads.pair()
        service.request((*LIVE, SIGNAL))
        await run.run(5)
        assert reads.most == 2
        await run.run(STEADY_SECONDS + 10)
        assert service._failures == 0
        assert service.condition is LocalCondition.READY
    finally:
        await service.close()


# ----------------------------------------- timeouts like the vendor apps


def test_the_read_limits_are_those_of_the_apps() -> None:
    assert DEFAULT_READ_LIMITS.timeout == 10.0
    assert DEFAULT_READ_LIMITS.connect == 6.0
    assert DEFAULT_READ_LIMITS.connect_seconds == 6.0
    # Never more time for the connection than for the whole read.
    assert LocalReadLimits(timeout=0.4).connect_seconds == 0.4
    for connect in (0, -1, float("nan"), float("inf"), "6"):
        with pytest.raises(ValueError):
            LocalReadLimits(connect=connect)


@pytest.mark.parametrize(
    ("mode", "stage"), [("tls_hang", "tls_handshake"), ("tcp_timeout", "tcp_connect")]
)
@pytest.mark.parametrize("inspected", [False, True])
async def test_a_new_connection_has_the_connect_time_only(
    keepalive_gateway, clock, front, monkeypatch, mode, stage, inspected
) -> None:
    """A new connection fails after the connect time, well before the time
    of the whole read, and names its stage; also the separate certificate
    inspection of the first read (a wide margin of its deadline: the
    inspection itself has the connect time only). The limits leave seconds
    of room for a busy machine on both sides."""
    monkeypatch.setattr(local_read, "INSPECTION_MARGIN", 3.0)
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    transport_client._limits = LocalReadLimits(timeout=6.0, connect=1.0)
    async with transport_client:
        if not inspected:
            assert (
                await _read(transport_client, budget, clock)
            ).state is ReadState.SUCCESS
        front.set(mode)
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        (case,) = _cases(transport_client)
        assert case["stage"] == stage and case["inspection"] is inspected
        # After the connect time (1 s); well before the inspection's own
        # deadline (4 s) and the time of the whole read (6 s).
        assert 950 <= case["after_ms"] < 3500, case


async def test_a_stuck_inspection_ends_with_the_connect_time(
    keepalive_gateway, clock, front, monkeypatch
) -> None:
    """The deadline of a read during the certificate inspection is the
    connect time and its margin, not the time of the whole read."""

    async def stuck(*args, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(local_read, "INSPECTION_MARGIN", 0.2)
    transport_client, budget, _state = await _client(keepalive_gateway, clock, front)
    transport_client._limits = LocalReadLimits(timeout=6.0, connect=1.0)
    monkeypatch.setattr(transport, "_inspect", stuck)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.problem == TransportFailure.TIMEOUT
        (case,) = _cases(transport_client)
        assert case["inspection"] is True
        # The connect time and its margin (1.2 s), far from the whole read.
        assert 950 <= case["after_ms"] < 3500, case


async def test_after_the_connection_the_gateway_has_the_time_of_the_read(
    keepalive_gateway, clock, front
) -> None:
    """A slow handshake within the connect time and a gateway answer later
    than the connect time still succeed within the time of the read."""

    async def slow(raw, writer, number):
        await asyncio.sleep(1.5)
        answer(writer)

    transport_client, budget, _state = await _client(
        keepalive_gateway, clock, front, slow
    )
    transport_client._limits = LocalReadLimits(timeout=6.0, connect=1.0)
    front.set("slow_tls", 0.3)
    async with transport_client:
        result = await _read(transport_client, budget, clock)
        assert result.state is ReadState.SUCCESS, result
        assert transport_client.metrics.tls_inspections == 1


# --------------------------------------- the keep-alive fallback (G4)


def test_reuse_failures_with_a_lost_link_start_no_fallback(clock) -> None:
    reuse = ConnectionReuse(clock=clock)
    reuse.failed(ReuseFailure.CLOSED)
    reuse.failed(ReuseFailure.TIMEOUT)
    reuse.link_failed()  # the two before belong to the lost link
    reuse.failed(ReuseFailure.TIMEOUT)
    clock.advance(LINK_FAILURE_WINDOW - 1)
    reuse.failed(ReuseFailure.CLOSED)
    reuse.failed(ReuseFailure.CLOSED)
    assert reuse.keep_alive
    report = reuse.diagnostics(0)
    assert report["fallbacks"] == 0
    assert report["reuse_failures_with_link_failures"] == 3
    assert report["reuse_failures"] == {"closed": 3, "timeout": 2}
    # Long after the link failure, kept connections that fail count again.
    clock.advance(2)
    for _ in range(3):
        reuse.failed(ReuseFailure.CLOSED)
    assert not reuse.keep_alive
    assert reuse.diagnostics(0)["fallback_remaining_seconds"] == FALLBACK_SECONDS[0]


def test_a_lost_link_ends_a_running_fallback(clock) -> None:
    reuse = ConnectionReuse(clock=clock)
    for _ in range(3):
        reuse.failed(ReuseFailure.CLOSED)
    assert not reuse.keep_alive
    clock.advance(60)
    reuse.link_failed()
    assert reuse.keep_alive
    report = reuse.diagnostics(0)
    assert report["mode"] == "keep_alive" and not report["fallback_active"]
    assert report["fallbacks"] == 1
    assert report["fallbacks_ended_by_link_failure"] == 1
    # Without a fallback a link failure ends nothing.
    reuse.link_failed()
    assert reuse.diagnostics(0)["fallbacks_ended_by_link_failure"] == 1


async def _closed_kept(raw, writer, number):
    """The gateway closes a kept connection before its second answer."""
    if number == 2:
        return False
    answer(writer)
    return None


async def test_a_flapping_link_does_not_switch_to_a_new_connection_per_read(
    keepalive_gateway, clock, front
) -> None:
    """Real reads: each time the link comes back a kept connection fails
    and then a new one; three such failures within 15 minutes switched to
    a new connection per read for 6 hours before. Now they stay the link's."""
    transport_client, budget, _state = await _client(
        keepalive_gateway, clock, front, _closed_kept
    )
    async with transport_client:
        for _ in range(3):
            front.set("up")
            assert (
                await _read(transport_client, budget, clock)
            ).state is ReadState.SUCCESS
            clock.advance(max(budget.remaining_seconds, 1.0))
            kept = await transport_client.read(REQUEST)
            assert kept.problem == ReadProblem.REUSED_CONNECTION_CLOSED
            front.set("tls_hang")
            lost = await _read(transport_client, budget, clock)
            assert lost.problem == TransportFailure.TIMEOUT
        reuse = transport_client.connection_reuse()
        assert reuse["reuse_failures"] == {"closed": 3}
        assert reuse["fallbacks"] == 0 and reuse["mode"] == "keep_alive"
        assert reuse["reuse_failures_with_link_failures"] == 2
        assert transport_client.health()["failure_stages"] == {"tls_handshake": 3}


async def test_a_failed_new_connection_ends_the_fallback_and_keeps_the_probe_link(
    keepalive_gateway, clock, front
) -> None:
    """A fallback started by kept connections that fail while new ones work;
    then a handshake fails as well: the fallback ends at once, and after the
    pause the probe's connection serves the next read again."""
    transport_client, budget, _state = await _client(
        keepalive_gateway, clock, front, _closed_kept
    )
    async with transport_client:
        for _ in range(3):
            assert (
                await _read(transport_client, budget, clock)
            ).state is ReadState.SUCCESS
            clock.advance(max(budget.remaining_seconds, 1.0))
            kept = await transport_client.read(REQUEST)
            assert kept.problem == ReadProblem.REUSED_CONNECTION_CLOSED
        reuse = transport_client.connection_reuse()
        assert reuse["mode"] == "new_connection_per_read"
        front.set("tls_hang")
        lost = await _read(transport_client, budget, clock)
        assert lost.problem == TransportFailure.TIMEOUT
        reuse = transport_client.connection_reuse()
        assert reuse["mode"] == "keep_alive"
        assert reuse["fallbacks_ended_by_link_failure"] == 1
        front.set("up")
        reused = reuse["reused_connections"]
        assert (await _read(transport_client, budget, clock)).state is ReadState.SUCCESS
        clock.advance(max(budget.remaining_seconds, 1.0))
        await transport_client.read(REQUEST)
        # The read after the probe went over the probe's kept connection.
        assert transport_client.connection_reuse()["reused_connections"] == reused + 1
