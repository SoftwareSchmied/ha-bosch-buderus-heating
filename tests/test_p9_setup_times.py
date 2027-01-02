"""Setup times of the local access like the regular reads (P9, PHASE9 §5.2).

A new connection (TCP and TLS) has 6 seconds and a request 10 seconds, as the
read client has since #186 and the vendor apps have. The setup probe, the
certificate check in the dialog and the sign-in port use the same values from
one source, so a slow but reachable gateway is not cut off by the setup
budget. Real exchanges over the loopback gateway and its TCP front
(tests/test_i186_local_recovery.py): a handshake after more than 2 seconds
and an answer after more than 5 seconds now complete, a hanging connection
ends after about 6 seconds. Some cases run with all times scaled down.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating import local_auth, local_read
from custom_components.bosch_buderus_heating import local_transport as transport
from custom_components.bosch_buderus_heating.local_auth import (
    AuthState,
    request_local_token,
)
from custom_components.bosch_buderus_heating.local_budget import LocalBudgetManager
from custom_components.bosch_buderus_heating.local_probe import (
    LocalEndpoint,
    ProbePath,
    ProbeStatus,
    TransportFailure,
    assess_local_probe,
)
from custom_components.bosch_buderus_heating.local_read import LocalReadLimits
from custom_components.bosch_buderus_heating.local_transport import (
    FailureStage,
    LocalTransportError,
    PortRole,
    inspect_local_certificate,
    read_local_probe,
)
from tests.test_i186_local_recovery import Front
from tests.test_local_auth import LABEL, PAYLOAD
from tests.test_local_auth import auth_gateway as auth_gateway
from tests.test_local_probe import CONTEXT, response
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import gateways as gateways
from tests.test_local_transport import wire_reply

pytestmark = pytest.mark.usefixtures("socket_enabled")
SETUP_KEY = "synthetic-setup-key"
# Time a busy test machine may add to a bound.
SLACK = 1.0
# An answer later than the 5 seconds per request before. aiohttp rounds a
# deadline of more than 5 seconds up to the next full second, so the answer
# comes more than 6 seconds after the request.
LATE_ANSWER = 6.5
# An address that refuses the connection (a documentation address).
REFUSING = "192.0.2.1"


@pytest.fixture
async def front(monkeypatch):
    result = Front(monkeypatch, asyncio.get_running_loop().time)
    yield result
    await result.close()


@pytest.fixture
async def budget(hass, tmp_path):
    manager = LocalBudgetManager(hass)
    manager._path = tmp_path / "budget.json"
    result = await manager.budget(CONTEXT)
    yield result
    await manager.close()


def _reply(delays: dict[ProbePath, float] | None = None, hang: ProbePath | None = None):
    """Answer each setup resource, after its delay; never answer ``hang``."""

    async def reply(raw, writer):
        path = ProbePath(raw.split(b" ")[1].decode())
        if path is hang:
            await asyncio.Event().wait()
        await asyncio.sleep((delays or {}).get(path, 0.0))
        writer.write(wire_reply(response(path).body))
        await writer.drain()

    return reply


async def _probe(binding, budget=None):
    loop = asyncio.get_running_loop()
    started = loop.time()
    if budget is None:
        exchange = await read_local_probe(
            CONTEXT, SETUP_KEY, binding, is_current=lambda: True
        )
    else:
        exchange = await read_local_probe(
            CONTEXT, SETUP_KEY, binding, is_current=lambda: True, budget=budget
        )
    return exchange, loop.time() - started


def _ready(exchange) -> bool:
    return (
        assess_local_probe(exchange.responses, current_context=CONTEXT).status
        == ProbeStatus.READY_FOR_IDENTITY_COMPARISON
    )


def _scale(monkeypatch, factor: float) -> None:
    """All setup times scaled down alike, derived as in the module."""
    connect = transport.CONNECT_TIMEOUT * factor
    request = transport.REQUEST_TIMEOUT * factor
    inspection = connect + transport.INSPECTION_MARGIN * factor
    monkeypatch.setattr(transport, "CONNECT_TIMEOUT", connect)
    monkeypatch.setattr(transport, "REQUEST_TIMEOUT", request)
    monkeypatch.setattr(transport, "INSPECTION_TIMEOUT", inspection)
    monkeypatch.setattr(transport, "EXCHANGE_TIMEOUT", inspection + request)
    monkeypatch.setattr(
        transport, "PROBE_TIMEOUT", inspection + len(ProbePath) * request
    )


# ------------------------------------------------------------ one source


def test_the_setup_has_the_times_of_the_regular_reads() -> None:
    limits = LocalReadLimits()
    assert transport.CONNECT_TIMEOUT == limits.connect == 6.0
    assert transport.REQUEST_TIMEOUT == limits.timeout == 10.0
    assert local_read.INSPECTION_MARGIN == transport.INSPECTION_MARGIN == 0.5
    assert transport.INSPECTION_TIMEOUT == 6.5
    assert transport.EXCHANGE_TIMEOUT == 16.5
    # One inspection and a request for each of the three setup resources.
    assert len(ProbePath) == 3
    assert transport.PROBE_TIMEOUT == 36.5
    # The sign-in port uses the same values, not copies of its own.
    assert local_auth.request_timeout is transport.request_timeout
    assert not hasattr(local_auth, "REQUEST_TIMEOUT")
    assert local_auth.EXCHANGE_TIMEOUT is transport.EXCHANGE_TIMEOUT
    assert not hasattr(transport, "PEER_TIMEOUT")
    timeout = transport.request_timeout()
    assert (timeout.total, timeout.connect) == (10.0, 6.0)


# ------------------------------------------- the real times over the front


@pytest.mark.parametrize("budgeted", [False, True], ids=["alone", "budgeted"])
async def test_a_handshake_after_more_than_two_seconds_passes_the_check(
    gateways, front, budget, budgeted
) -> None:
    """The case of the 2 seconds per address before: the certificate check
    of the dialog failed a gateway whose handshake took longer."""
    _, _, _, binding = await gateways()
    await front.start(LocalEndpoint.resource_port)
    front.set("slow_tls", 2.5)
    loop = asyncio.get_running_loop()
    started = loop.time()
    observation = await inspect_local_certificate(
        CONTEXT,
        PortRole.RESOURCES,
        is_current=lambda: True,
        budget=budget if budgeted else None,
    )
    assert observation.sha256 == binding.sha256
    assert loop.time() - started >= 2.4


async def test_an_address_that_refuses_leaves_its_time_to_the_next(
    gateways, front, monkeypatch
) -> None:
    """Two addresses share the time of a new connection by what is left: the
    first refuses at once, the second has more than half of it."""
    _, _, _, binding = await gateways()
    await front.start(LocalEndpoint.resource_port)
    front.set("slow_tls", 4.0)
    refused: list[str] = []
    connect = asyncio.open_connection

    async def open_connection(host, port, **kwargs):
        # The documentation address refuses at once, as without a listener.
        if host == REFUSING:
            refused.append(host)
            raise ConnectionRefusedError(host)
        return await connect(host, port, **kwargs)

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    monkeypatch.setattr(
        transport, "_resolve", AsyncMock(return_value=(REFUSING, "127.0.0.1"))
    )
    observation = await inspect_local_certificate(
        CONTEXT, PortRole.RESOURCES, is_current=lambda: True
    )
    assert observation.sha256 == binding.sha256
    assert observation.peer == "127.0.0.1"
    assert refused == [REFUSING]


@pytest.mark.parametrize(
    ("mode", "stage"),
    [
        ("tls_hang", FailureStage.TLS_HANDSHAKE),
        ("tcp_timeout", FailureStage.TCP_CONNECT),
    ],
)
async def test_a_hanging_connection_ends_after_the_time_of_a_new_connection(
    gateways, front, mode, stage
) -> None:
    await gateways()
    await front.start(LocalEndpoint.resource_port)
    front.set(mode)
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(LocalTransportError) as raised:
        await inspect_local_certificate(
            CONTEXT, PortRole.RESOURCES, is_current=lambda: True
        )
    elapsed = loop.time() - started
    assert raised.value.failure == TransportFailure.TIMEOUT
    assert raised.value.stage == stage
    assert elapsed >= transport.CONNECT_TIMEOUT - 0.1
    assert elapsed < transport.INSPECTION_TIMEOUT + SLACK


@pytest.mark.parametrize("budgeted", [False, True], ids=["alone", "budgeted"])
async def test_an_answer_after_more_than_five_seconds_completes_the_probe(
    gateways, budget, budgeted
) -> None:
    """The case of the 5 seconds per request before."""
    _, requests, _, binding = await gateways(_reply({ProbePath.BRAND: LATE_ANSWER}))
    exchange, elapsed = await _probe(binding, budget if budgeted else None)
    assert _ready(exchange), exchange
    assert len(requests) == 3
    assert elapsed >= LATE_ANSWER - 0.1


@pytest.mark.parametrize("budgeted", [False, True], ids=["alone", "budgeted"])
async def test_an_unreachable_gateway_fails_the_probe_after_the_connection_time(
    gateways, front, budget, budgeted
) -> None:
    """No answer to the TCP connection: the error after about 6 seconds."""
    _, requests, _, binding = await gateways()
    await front.start(LocalEndpoint.resource_port)
    front.set("tcp_timeout")
    exchange, elapsed = await _probe(binding, budget if budgeted else None)
    assert [item.failure for item in exchange.responses] == [TransportFailure.TIMEOUT]
    assert not requests
    assert elapsed >= transport.CONNECT_TIMEOUT - 0.1
    assert elapsed < transport.INSPECTION_TIMEOUT + SLACK


async def test_a_sign_in_answered_after_more_than_five_seconds_is_received(
    auth_gateway,
) -> None:
    async def slow(head, body, writer):
        await asyncio.sleep(LATE_ANSWER)
        writer.write(wire_reply(json.dumps(PAYLOAD).encode()))
        await writer.drain()

    requests, _, binding = await auth_gateway(slow)
    outcome = await request_local_token(
        CONTEXT, LABEL, binding, is_current=lambda: True
    )
    assert outcome.state == AuthState.RECEIVED, outcome
    assert len(requests) == 1


# ---------------------------------------- the whole probe, times scaled


@pytest.mark.parametrize("budgeted", [False, True], ids=["alone", "budgeted"])
async def test_a_slow_gateway_completes_within_the_probe_time(
    gateways, front, budget, budgeted, monkeypatch
) -> None:
    """Each step takes most of its time: every new connection a slow
    handshake, every answer most of a request's time. The whole probe still
    completes; it needs only one certificate inspection."""
    _scale(monkeypatch, 0.2)
    request = transport.REQUEST_TIMEOUT
    handshake = transport.CONNECT_TIMEOUT * 0.65
    answer = request - handshake - 0.4
    delays = dict.fromkeys(ProbePath, answer)
    _, requests, _, binding = await gateways(_reply(delays))
    await front.start(LocalEndpoint.resource_port)
    front.set("slow_tls", handshake)
    inspections = []
    inspect = transport._inspect

    async def counted(*args, **kwargs):
        inspections.append(args[1])
        return await inspect(*args, **kwargs)

    monkeypatch.setattr(transport, "_inspect", counted)
    exchange, elapsed = await _probe(binding, budget if budgeted else None)
    assert _ready(exchange), exchange
    assert len(requests) == 3 and len(inspections) == 1
    assert elapsed < transport.PROBE_TIMEOUT


@pytest.mark.parametrize("budgeted", [False, True], ids=["alone", "budgeted"])
async def test_the_longest_wait_is_the_probe_time(
    gateways, front, budget, budgeted, monkeypatch
) -> None:
    """A gateway that answers slowly and then stops: the error comes within
    the probe time (36.5 seconds unscaled), never later."""
    _scale(monkeypatch, 0.2)
    handshake = transport.CONNECT_TIMEOUT * 0.65
    answer = transport.REQUEST_TIMEOUT - handshake - 0.4
    reply = _reply(dict.fromkeys(ProbePath, answer), hang=ProbePath.SYSTEM)
    _, requests, _, binding = await gateways(reply)
    await front.start(LocalEndpoint.resource_port)
    front.set("slow_tls", handshake)
    exchange, elapsed = await _probe(binding, budget if budgeted else None)
    assert [item.status for item in exchange.responses[:2]] == [200, 200]
    assert exchange.responses[2].failure == TransportFailure.TIMEOUT
    assert len(requests) == 3
    assert elapsed < transport.PROBE_TIMEOUT + SLACK


async def test_a_later_resource_is_inspected_again_at_a_new_address(
    gateways, budget, monkeypatch
) -> None:
    """The inspected address is used again only while the endpoint still
    resolves to it; at another address the next resource inspects anew."""
    _, requests, _, binding = await gateways()
    # The first inspection, the second resource, the third resource (the
    # gateway moved), and the new inspection that finds it.
    addresses = iter([("127.0.0.1",), ("127.0.0.1",), ("192.0.2.7",), ("127.0.0.1",)])

    async def moving(endpoint):
        return next(addresses)

    monkeypatch.setattr(transport, "_resolve", moving)
    inspections = []
    inspect = transport._inspect

    async def counted(*args, **kwargs):
        inspections.append(args[1])
        return await inspect(*args, **kwargs)

    monkeypatch.setattr(transport, "_inspect", counted)
    exchange, _ = await _probe(binding, budget)
    assert _ready(exchange), exchange
    assert len(requests) == 3
    # The first resource, then the third after the address list changed.
    assert len(inspections) == 2
