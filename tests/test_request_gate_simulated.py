"""OA-2a: the request gate with the client of the Open Web API against the
simulated Open Web API (tests/helpers/open_web_api_server.py, values
synthetic, real HTTP on 127.0.0.1). Nothing reaches the Open Web API, the
manufacturer cloud or a heating; time comes from the injected SteadyClock.

The gate hears the answer headers through the header listener of the client
and is the request guard of its transport (the wiring of package OA-4a;
the client has no parameter for the guard yet, so the tests set it).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence

import aiohttp
import pytest

from custom_components.bosch_buderus_heating.cloud_http import (
    CloudHttpTransport,
    SecretValue,
    encode_gateway_id,
)
from custom_components.bosch_buderus_heating.gcra import BOOK_SLOTS, GcraBucket
from custom_components.bosch_buderus_heating.open_web_api.client import (
    OpenWebApiClient,
    open_web_api_rules,
    user_agent,
)
from custom_components.bosch_buderus_heating.open_web_api.errors import classify
from custom_components.bosch_buderus_heating.pointt.exceptions import PointTError
from custom_components.bosch_buderus_heating.request_gate import (
    HeldBack,
    Purpose,
    RequestGate,
    TicketMissing,
)
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    QUERY,
    SimulatedOpenWebApi,
)
from tests.test_request_gate import (
    ACCESS,
    GATEWAYS,
    POLICY,
    allowed,
    finished,
    scope_view,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
VERSION = "0.9.6-test"


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


def wired(
    sim: SimulatedOpenWebApi, session: aiohttp.ClientSession, gate: RequestGate
) -> OpenWebApiClient:
    """A client whose answers the gate hears and whose transport refuses a
    request without a ticket of the gate."""
    client = OpenWebApiClient(
        session,
        SecretValue(DEFAULT_KEY),
        allowed=allowed,
        user_agent=user_agent(VERSION),
        base_url=sim.base_url,
        header_listener=gate.observe,
        sleep=sim.clock.sleep,
        wall_clock=sim.clock.time,
    )
    client.transport._request_guard = gate.require_ticket
    return client


def gate_for(sim: SimulatedOpenWebApi, **options: object) -> RequestGate:
    return RequestGate(POLICY, clock=sim.clock, **options)  # type: ignore[arg-type]


async def read(
    gate: RequestGate,
    client: OpenWebApiClient,
    gateway: str,
    *,
    purpose: Purpose = Purpose.POLL_CORE,
    path: str = OUTDOOR,
) -> str:
    """One reading through the gate: "ok", the reason it was held back or
    the class of the error."""
    try:
        async with gate.admit(gateway, path, "GET", purpose):
            await client.get_resource(gateway, path)
    except HeldBack as err:
        return err.reason
    except PointTError as err:
        return type(err).__name__
    return "ok"


async def bulk(
    gate: RequestGate,
    client: OpenWebApiClient,
    gateway: str,
    paths: Sequence[str],
    purpose: Purpose,
) -> str:
    try:
        async with gate.admit(gateway, QUERY, "GET", purpose, paths=paths):
            await client.query(gateway, paths)
    except HeldBack as err:
        return err.reason
    except PointTError as err:
        return type(err).__name__
    return "ok"


def readable(sim: SimulatedOpenWebApi) -> list[str]:
    return [
        path
        for path, document in sim.gateway.documents.items()
        if path != BASIC_INFO
        and not path.startswith("/recordings")
        and document.get("type") != "refEnum"
        and allowed("GET", path)
    ]


# ------------------------------------------------------------ OA-U-21
async def test_oa_u21_no_request_leaves_without_a_ticket(open_web_api, session) -> None:
    """OA-U-21, AR-03 (INV-29, M-40): a spy on the transport: without an open
    ticket of the gate the transport raises TicketMissing and nothing reaches
    the server; with a ticket exactly one request goes out; the wired client
    obeys the same guard."""
    sim = open_web_api
    gate = gate_for(sim)
    gateway = sim.gateway.gateway_id
    transport = CloudHttpTransport(
        session,
        open_web_api_rules(
            header_observer=None, error_factory=lambda answer: classify(answer, now=0.0)
        ),
        base_url=sim.base_url,
        user_agent=user_agent(VERSION),
        request_guard=gate.require_ticket,
    )
    target = f"gateways/{encode_gateway_id(gateway)}{OUTDOOR}"
    with pytest.raises(TicketMissing):
        await transport.request("GET", target, SecretValue(DEFAULT_KEY))
    assert sim.journal == []
    async with gate.admit(gateway, OUTDOOR, "GET", Purpose.POLL_CORE):
        await transport.request("GET", target, SecretValue(DEFAULT_KEY))
    assert len(sim.journal) == 1
    with pytest.raises(TicketMissing):
        gate.require_ticket()
    client = wired(sim, session, gate)
    with pytest.raises(TicketMissing):
        await client.get_resource(gateway, OUTDOOR)
    assert len(sim.journal) == 1
    assert await read(gate, client, gateway) == "ok"
    assert len(sim.journal) == 2


# ------------------------------------------------------------ OA-F-08
async def test_oa_f08_a_429_pauses_the_gateway_for_retry_after(
    open_web_api, session
) -> None:
    """OA-F-08 (M-08): a 429 of the daily rule while reading pauses the
    gateway at least for Retry-After; nothing is sent in the pause, also
    after a restart; a local access (a gate without a policy) reads on; after
    the pause the reads come back."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = gate_for(sim)
    client = wired(sim, session, gate)
    assert await read(gate, client, gateway) == "ok"
    sim.consume_foreign(1050)
    asked = sim.gateway.buckets["default"].retry_after(sim.clock.monotonic())
    assert asked > 3000
    assert await read(gate, client, gateway) == "GatewayRateLimited"
    assert len(sim.journal) == 2
    paused = gate.paused_until(gateway)
    assert paused is not None
    assert paused - sim.clock.time() >= asked - 1
    sim.clock.advance(asked / 2)
    assert await read(gate, client, gateway) == "paused_gateway"
    restarted = gate_for(sim, restored=gate.snapshot())
    client = wired(sim, session, restarted)
    assert await read(restarted, client, gateway) == "paused_gateway"
    assert len(sim.journal) == 2
    local = RequestGate(None, clock=sim.clock)
    async with local.admit("local-plant", OUTDOOR, "GET", Purpose.POLL_CORE):
        pass
    sim.clock.advance(asked / 2 + 1)
    assert await read(restarted, client, gateway) == "ok"
    assert len(sim.journal) == 3


async def test_oa_f08_a_429_with_an_unreadable_header_is_never_repeated(
    open_web_api, session
) -> None:
    """OA-F-08 (M-73, B-091): a 429 with a rate limit header but no
    recognisable broken rule is no burst: the client does not send it again
    and the gateway pauses for Retry-After."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = gate_for(sim)
    client = wired(sim, session, gate)
    assert await read(gate, client, gateway) == "ok"
    sim.consume_foreign(1050)
    sim.header_mode = "broken"
    assert await read(gate, client, gateway) == "GatewayRateLimited"
    assert [entry.status for entry in sim.journal] == [200, 429]
    assert await read(gate, client, gateway) == "paused_gateway"
    assert len(sim.journal) == 2


# ------------------------------------------------------------ OA-F-37
async def test_oa_f37_a_cold_start_with_504_never_stops(open_web_api, session) -> None:
    """OA-F-37 (M-69, INV-31): after a start the gateway answers 504 (no
    header) over real cycles: one request at a time, every answer ends the
    wait, the probes follow the recovery policy (2 and 5 min, then the main
    interval); no request is held back; the first usable header settles the
    state."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = gate_for(sim)
    gate.set_cadence(gateway, 900.0, local_readings=False)
    client = wired(sim, session, gate)
    sim.gateway.online = False
    # Two at once while unknown: the second waits for the first answer.
    sim.hang_next = 1
    first = asyncio.ensure_future(read(gate, client, gateway))
    second = asyncio.ensure_future(read(gate, client, gateway))
    for _ in range(50):
        await asyncio.sleep(0)
    assert len(sim.journal) == 1
    sim.release()
    assert await asyncio.gather(first, second) == ["ServiceUnavailable"] * 2
    assert sim.max_concurrent == 1
    outcomes = []
    for delay in (120.0, 300.0, 900.0, 900.0, 900.0):
        sim.clock.advance(delay)
        outcomes.append(await finished(sim.clock, read(gate, client, gateway)))
    assert outcomes == ["ServiceUnavailable"] * 5
    assert scope_view(gate)["mode"] == "unknown"
    sim.gateway.online = True
    sim.clock.advance(900.0)
    assert await finished(sim.clock, read(gate, client, gateway)) == "ok"
    view = scope_view(gate)
    assert view["mode"] == "mirror"
    assert view["own_24h"]["poll_core"] == 8.0
    assert sim.max_concurrent == 1


# ------------------------------------------------------------ OA-2a-S13
async def test_oa_2a_s13_the_gateway_list_answers_to_the_ticket_of_the_access(
    open_web_api, session
) -> None:
    """OA-2a-S13 (RV-OA-2a W1, F-05): GET /gateways through the wired client:
    the answer belongs to the platform ticket of the access (no scope of its
    own, nothing in the diagnostics, no gateway book); a 429 of the list
    without header pauses every access."""
    sim = open_web_api
    gate = gate_for(sim)
    client = wired(sim, session, gate)
    async with gate.admit(ACCESS, GATEWAYS, "GET", Purpose.PROBE_USER) as ticket:
        assert await client.list_gateways()
    assert ticket.answered
    assert gate.diagnostics()["scopes"] == []
    assert gate.view("platform") is None
    sim.clock.advance(11)
    sim.platform_status_next.append(429)
    with pytest.raises(PointTError):
        async with gate.admit(ACCESS, GATEWAYS, "GET", Purpose.PROBE_USER):
            await client.list_gateways()
    assert gate.diagnostics()["access_paused"] is True
    assert await read(gate, client, sim.gateway.gateway_id) == "paused_access"


# ------------------------------------------------------------ OA-P-08
async def test_oa_p08_the_burst_rule_is_never_broken(open_web_api, session) -> None:
    """OA-P-08 (M-25): bulk queries of ten paths and single reads at once:
    the gate spaces them so that they keep the burst rule (10 paths per
    second as a GCRA bucket, as the server counts); the server never answers
    429."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = gate_for(sim)
    client = wired(sim, session, gate)
    paths = readable(sim)
    assert len(paths) >= 13
    work = [
        bulk(gate, client, gateway, paths[0:10], Purpose.POLL_CORE),
        bulk(gate, client, gateway, paths[-10:], Purpose.POLL_SETTINGS),
        bulk(gate, client, gateway, paths[3:13], Purpose.DISCOVERY),
        *(read(gate, client, gateway, purpose=Purpose.POLL_SETTINGS) for _ in range(5)),
    ]
    assert await asyncio.gather(*work) == ["ok"] * 8
    costs = [
        (entry.monotonic, len(entry.paths) if entry.resource == QUERY else 1)
        for entry in sim.journal
    ]
    assert [entry.status for entry in sim.journal] == [200] * 8
    burst = GcraBucket(10, 1.0)
    for moment, cost in costs:
        assert burst.wait_for(moment, cost) <= 0.05
        burst.take(moment, cost)


# ------------------------------------------------------------ OA-P-10
@pytest.mark.parametrize("profile", ["steady", "daily"])
async def test_oa_p10_steady_refill_and_a_day_change_never_429(
    session, socket_enabled, profile
) -> None:
    """OA-P-10 (M-24, M-63): one read a minute for 26 h against the measured
    steady refill and against the robustness profile with a reset at
    midnight: never a 429; the own book never holds more than 96 + 1
    slots."""
    clock = SteadyClock()
    async with SimulatedOpenWebApi(clock=clock, quota=profile) as sim:
        gateway = sim.gateway.gateway_id
        gate = gate_for(sim)
        client = wired(sim, session, gate)
        outcomes: set[str] = set()
        for minute in range(26 * 60):
            outcomes.add(await read(gate, client, gateway))
            if minute % 60 == 0:
                book = gate.snapshot()["scopes"][gateway]["book"]  # type: ignore[index]
                assert len({row[0] for row in book}) <= BOOK_SLOTS
            clock.advance(60)
        assert 429 not in {entry.status for entry in sim.journal}
        # In the daily profile a falls until midnight: the levels thin the reads.
        assert outcomes <= {"ok", "read_cap", "spacing"}
        assert len(sim.journal) > 750
