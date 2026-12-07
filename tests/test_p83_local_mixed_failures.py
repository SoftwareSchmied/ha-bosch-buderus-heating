"""P83: failure paths of the K30/K40 local access found by mixed failures.

A path that gave a value and then answers 404 is missing only for now: it is
asked again within an hour at the latest (X153), and its value stays
withdrawn until it answers again. These tests mix that with the other
failures a busy gateway gives (a server error that pauses the access, a
timeout) in real polling cycles (HTTPS loopback gateway, synthetic clock,
see test_p80_local_server_errors) and on the inventory itself.
"""

from __future__ import annotations

import json
from itertools import pairwise

import pytest

from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_polling import (
    inventory as inventory_module,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    SEEN_NOT_FOUND_RETRY,
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import (
    DECODE_FAILED,
    ReadProblem,
    ReadResult,
    ReadState,
)
from tests.test_local_api import EXAMPLES, example
from tests.test_local_keepalive import KEEP
from tests.test_local_keepalive import keepalive_gateway as keepalive_gateway
from tests.test_local_polling import missing, success
from tests.test_local_probe import CONTEXT
from tests.test_local_read import clock as clock
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import gateways as gateways
from tests.test_local_transport import wire_reply
from tests.test_p80_local_server_errors import (
    HOUR,
    LIVE,
    NOTIFICATIONS,
    Gateway,
    Run,
    _service,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")


def _rare_path():
    """A path with an example answer that is read less often than hourly
    (for example a version, read daily)."""
    inventory = ResourceInventory(CONTEXT.identity)
    for row in EXAMPLES:
        path = row["response"]["id"]
        try:
            request = request_for_path(path)
        except KeyError, ValueError:
            continue
        period = inventory.period(request)
        if period is not None and period > 4 * HOUR:
            return request
    raise AssertionError("no rarely read path with an example")


RARE = _rare_path()


class MixedGateway(Gateway):
    """The loopback gateway of P80; ``missing`` paths answer 404 for now."""

    def __init__(self, clock):
        super().__init__(clock)
        self.missing: set[str] = set()
        self.broken: set[str] = set()  # paths that answer 200 without JSON

    async def __call__(self, raw, writer, number):
        path = raw.split(b" ", 2)[1].decode()
        if path == RARE.path and path not in self.failing and not self.down:
            self.reads[path].append(self.clock())
            if path in self.broken:
                writer.write(wire_reply(b"no json", headers=dict(KEEP)))
            elif path in self.missing:
                writer.write(wire_reply(b"{}", status=404, headers=dict(KEEP)))
            else:
                body = json.dumps(example(path)).encode()
                writer.write(wire_reply(body, headers=dict(KEEP)))
            return
        await super().__call__(raw, writer, number)


async def test_a_path_missing_for_now_is_asked_within_an_hour_after_a_pause(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """A rarely read path answers 404 (missing for now), then once a server
    error that pauses the access: it is still asked again within an hour,
    not only after its own period (a day)."""
    gateway = MixedGateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        service.planner.hints((*LIVE, NOTIFICATIONS, RARE), clock())
        await service.start()
        service.confirm_identity(CONTEXT.identity)
        await run.run(30)
        record = service.inventory.records[RARE.target]
        assert record.confirmed
        gateway.missing.add(RARE.path)
        record.due = clock()  # its next read (a day later on a real system)
        await run.run(2 * HOUR)
        reads = gateway.reads[RARE.path]
        assert max(b - a for a, b in pairwise(reads[1:])) <= HOUR + 60, reads
        # One of the hourly questions meets a busy gateway: a server error
        # (the access pauses), then the path answers again.
        gateway.failing.add(RARE.path)
        before = len(reads)
        while len(gateway.reads[RARE.path]) == before:
            await run.run(60)
        failed_at = gateway.reads[RARE.path][-1]
        gateway.failing.clear()
        gateway.missing.clear()
        await run.run(2 * HOUR)
        later = [t for t in gateway.reads[RARE.path] if t > failed_at]
        assert later, (record.due - clock(), record.problem)
        assert later[0] - failed_at <= HOUR + 60
        assert service.inventory.view(record, clock(), source_ready=True).available
    finally:
        await service.close()


@pytest.mark.parametrize(
    "between",
    [
        ReadResult(RARE, ReadState.ACCESS_ERROR, 503, ReadProblem.SERVICE_UNAVAILABLE),
        ReadResult(RARE, ReadState.PATH_ERROR, None, TransportFailure.TIMEOUT),
    ],
    ids=["server_error", "timeout"],
)
def test_other_failures_keep_a_path_missing_for_now_withdrawn_and_hourly(between):
    """After a 404 of a path that gave a value, a server error or timeouts in
    between say nothing new about the path: its value stays withdrawn (it
    is not shown again as current), and it is asked again within an hour."""
    inventory = ResourceInventory(CONTEXT.identity)
    record = inventory.add(RARE, 0)
    inventory.accept(success(RARE, 0), 0)
    now = 10.0
    for _ in range(len(inventory_module.QUICK_RETRY) + 1):
        inventory.accept(missing(RARE), now)
        now = record.due
    assert record.due - (now - SEEN_NOT_FOUND_RETRY[-1]) <= SEEN_NOT_FOUND_RETRY[-1]
    for _ in range(3):
        inventory.accept(between, now, started=now)
        assert not inventory.view(record, now, source_ready=True).available
        assert not inventory.view(record, now + 1, source_ready=True).available
        assert record.due - now <= SEEN_NOT_FOUND_RETRY[-1], record
        now = record.due
    inventory.accept(success(RARE, now), now)
    assert inventory.view(record, now, source_ready=True).available


def _withdrawn_rare():
    """A rarely read path that gave a value and is missing for now."""
    inventory = ResourceInventory(CONTEXT.identity)
    record = inventory.add(RARE, 0)
    inventory.accept(success(RARE, 0), 0)
    now = 10.0
    for _ in range(len(inventory_module.QUICK_RETRY) + 1):
        inventory.accept(missing(RARE), now)
        now = record.due
    return inventory, record, now


@pytest.mark.parametrize(
    "other",
    [
        ReadResult(RARE, ReadState.PATH_ERROR, 200, DECODE_FAILED),
        ReadResult(RARE, ReadState.PATH_ERROR, 409, ReadProblem.CONFLICT),
        ReadResult(RARE, ReadState.PATH_ERROR, 400, ReadProblem.HTTP_ERROR),
    ],
    ids=["unreadable", "conflict", "other_status"],
)
def test_another_path_error_keeps_a_path_missing_for_now_hourly(other):
    """RV5 (P83 B2): while the value is withdrawn only a 403, 404 or 406
    replaces the stored reason. An unreadable answer or a conflict in
    between no longer ends "missing for now", so a server error that pauses
    the access afterwards still asks the path again within the hour, not
    after its own period (a day)."""
    inventory, record, now = _withdrawn_rare()
    assert inventory.period(RARE) > 4 * HOUR
    inventory.accept(other, now, started=now)
    assert record.problem == ReadProblem.NOT_FOUND
    assert record.due - now <= SEEN_NOT_FOUND_RETRY[-1]
    now = record.due
    inventory.accept(
        ReadResult(RARE, ReadState.ACCESS_ERROR, 503, ReadProblem.SERVICE_UNAVAILABLE),
        now,
        started=now,
    )
    assert record.due - now <= SEEN_NOT_FOUND_RETRY[-1], record
    assert not inventory.view(record, now, source_ready=True).available
    # Another missing answer keeps its reason; a value ends it.
    now = record.due
    inventory.accept(
        ReadResult(RARE, ReadState.PATH_ERROR, 403, ReadProblem.FORBIDDEN), now
    )
    assert record.problem == ReadProblem.FORBIDDEN
    now = record.due
    inventory.accept(success(RARE, now), now)
    assert record.problem is None
    assert inventory.view(record, now, source_ready=True).available


def test_a_path_without_a_value_keeps_the_reason_of_its_last_failure():
    """Only a withdrawn value keeps its reason: a path that never gave one
    shows the reason of its last answer, as before."""
    inventory = ResourceInventory(CONTEXT.identity)
    record = inventory.add(RARE, 0)
    inventory.accept(missing(RARE), 10)
    assert record.problem == ReadProblem.NOT_FOUND
    inventory.accept(
        ReadResult(RARE, ReadState.PATH_ERROR, 200, DECODE_FAILED), record.due
    )
    assert record.problem == DECODE_FAILED


async def test_an_unreadable_answer_then_a_pause_keeps_the_hourly_question(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch
) -> None:
    """RV5 (P83 B2) in real cycles: the rare path is missing for now, then
    answers once without JSON, then once with a server error that pauses
    the access: it is still asked again within the hour."""
    gateway = MixedGateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    try:
        service.planner.hints((*LIVE, NOTIFICATIONS, RARE), clock())
        await service.start()
        service.confirm_identity(CONTEXT.identity)
        await run.run(30)
        record = service.inventory.records[RARE.target]
        assert record.confirmed
        gateway.missing.add(RARE.path)
        record.due = clock()
        await run.run(2 * HOUR)
        assert record.problem == ReadProblem.NOT_FOUND
        for failure in (gateway.broken, gateway.failing):
            failure.add(RARE.path)
            before = len(gateway.reads[RARE.path])
            while len(gateway.reads[RARE.path]) == before:
                await run.run(60)
            failure.clear()
        failed_at = gateway.reads[RARE.path][-1]
        assert run.pauses >= 1
        await run.run(2 * HOUR)
        later = [t for t in gateway.reads[RARE.path] if t > failed_at]
        assert later, (record.due - clock(), record.problem)
        assert later[0] - failed_at <= HOUR + 60, later
        assert record.problem == ReadProblem.NOT_FOUND
        assert not service.inventory.view(record, clock(), source_ready=True).available
    finally:
        await service.close()
