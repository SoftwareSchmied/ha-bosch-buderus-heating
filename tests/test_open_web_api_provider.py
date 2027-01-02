"""OA-4a: the provider of the Open Web API with the request gate and the
client against the simulated Open Web API (tests/helpers/open_web_api_server.py,
values synthetic, real HTTP on 127.0.0.1). Nothing reaches the Open Web API,
the manufacturer cloud or a heating; time comes from the injected SteadyClock.

The client is wired as the connection wires it: the gate hears every answer
(header listener) and its transport refuses a request without a ticket of
the gate (request guard).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp
import pytest

from custom_components.bosch_buderus_heating import platform_gate, request_gate
from custom_components.bosch_buderus_heating.cloud_http import SecretValue
from custom_components.bosch_buderus_heating.open_web_api import client as client_module
from custom_components.bosch_buderus_heating.open_web_api import policy
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    GATEWAY_LIST_PAGE_PARAMETER,
    K30_WEB,
    K40_WEB,
    PLATFORM_ENDPOINTS,
    load_web_catalog,
)
from custom_components.bosch_buderus_heating.open_web_api.client import (
    GatewayEntry,
    GatewayKind,
    OpenWebApiClient,
    user_agent,
)
from custom_components.bosch_buderus_heating.open_web_api.phases import (
    AUTH_CONFIRM_SECONDS,
    ENDED_HINT_SECONDS,
    Phase,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    ENDED_CONFIRM_SECONDS,
    GATEWAY_LIST_SECONDS,
    UNSENT_RETRY_SECONDS,
    OpenWebApiProvider,
    entry_identity,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ApiKeyRejected,
    PathNotOffered,
    PointTError,
    ResourceForbidden,
    ServiceUnavailable,
    WriteRefused,
)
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
    GATEWAYS,
    QUERY,
    SimGateway,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.test_request_gate import (
    ACCESS,
    OUTDOOR,
    POLICY,
    READABLE,
    SETPOINT,
    allowed,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

VERSION = "0.9.6-test"
NEW_KEY = "owa-test-key-2b4d81"
SECOND = "100000002"
SUPPLY = "/dhwCircuits/dhw1/actualTemp"


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


def wired_client(
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    gate: RequestGate,
    *,
    key: str = DEFAULT_KEY,
    epoch: int = 0,
    **options: Any,
) -> OpenWebApiClient:
    settings: dict[str, Any] = {
        "allowed": allowed,
        "user_agent": user_agent(VERSION),
        "base_url": sim.base_url,
        "epoch": epoch,
        "header_listener": gate.observe,
        "request_guard": gate.require_ticket,
        "sleep": sim.clock.sleep,
        "wall_clock": sim.clock.time,
        "page_parameter": "page",
    }
    settings.update(options)
    return OpenWebApiClient(session, SecretValue(key), **settings)


def build(
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    *,
    gate: RequestGate | None = None,
    access: str = ACCESS,
    client_options: dict[str, Any] | None = None,
    **options: Any,
) -> OpenWebApiProvider:
    gate = gate or RequestGate(POLICY, clock=sim.clock)
    client = wired_client(sim, session, gate, **(client_options or {}))
    return OpenWebApiProvider(client, gate, access=access, clock=sim.clock, **options)


async def read(provider: OpenWebApiProvider, gateway: str, path: str = OUTDOOR) -> str:
    """One read: "ok", the reason it was held back or the class of the error."""
    try:
        await provider.get_resource(gateway, path, purpose=Purpose.POLL_SETTINGS)
    except HeldBack as err:
        return err.reason
    except PointTError as err:
        return type(err).__name__
    return "ok"


async def query(provider: OpenWebApiProvider, gateway: str, *paths: str) -> str:
    try:
        await provider.query(gateway, list(paths), purpose=Purpose.POLL_SETTINGS)
    except HeldBack as err:
        return err.reason
    except PointTError as err:
        return type(err).__name__
    return "ok"


def lists(sim: SimulatedOpenWebApi) -> int:
    return sum(entry.path == GATEWAYS for entry in sim.journal)


def to_gateway(sim: SimulatedOpenWebApi, gateway: str | None = None) -> int:
    return (
        len(sim.requests(gateway))
        if gateway
        else sum(entry.gateway_id is not None for entry in sim.journal)
    )


def phase_trail(
    provider_box: list[OpenWebApiProvider],
) -> tuple[list[Phase], Callable[[], None]]:
    seen: list[Phase] = []

    def changed() -> None:
        phase = provider_box[0].phase
        if not seen or seen[-1] is not phase:
            seen.append(phase)

    return seen, changed


# ------------------------------------------------------------ 401
async def test_oa_f01_a_confirmed_401_stops_every_request_until_a_new_key(
    open_web_api, session
) -> None:
    """OA-F-01, OA-I-10, OA-F-35 (M-16, M-17, M-72): a single 401 holds the
    access (no further request, no budget burnt); one GET /gateways after
    five minutes confirms it and asks for a new key once; from then on every
    request raises ApiKeyRejected without sending, until a new key."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    box: list[OpenWebApiProvider] = []
    seen, changed = phase_trail(box)
    provider = build(sim, session, on_state=changed)
    box.append(provider)
    assert await read(provider, gateway) == "ok"
    sim.set_key(DEFAULT_KEY, "revoked")
    assert await read(provider, gateway) == "key_unconfirmed"
    assert provider.holding and provider.phase is Phase.READY
    sent = len(sim.journal)
    for _cycle in range(3):
        assert await read(provider, gateway) == "key_unconfirmed"
        sim.clock.advance(60)
    sim.clock.advance(AUTH_CONFIRM_SECONDS - 181)
    assert await read(provider, gateway) == "key_unconfirmed"
    assert len(sim.journal) == sent  # M-16: nothing sent while held
    sim.clock.advance(1)
    assert await read(provider, gateway) == "ApiKeyRejected"
    assert provider.phase is Phase.AUTH_REQUIRED
    assert [entry.path for entry in sim.journal[sent:]] == [GATEWAYS]
    assert seen.count(Phase.AUTH_REQUIRED) == 1  # M-17: asked once
    sim.clock.advance(86400)
    for _cycle in range(3):
        assert await read(provider, gateway) == "ApiKeyRejected"
    with pytest.raises(ApiKeyRejected):
        await provider.list_gateways(fresh=True)
    with pytest.raises(ApiKeyRejected):
        await provider.put(gateway, SETPOINT, 21.5)
    assert len(sim.journal) == sent + 1
    assert seen.count(Phase.AUTH_REQUIRED) == 1
    sim.set_key(NEW_KEY, "valid")
    provider.replace_key(SecretValue(NEW_KEY), 1)
    assert await read(provider, gateway) == "ok"
    assert provider.phase is Phase.READY and not provider.holding


async def test_oa_f35_a_good_answer_ends_the_hold_of_a_single_401(
    open_web_api, session
) -> None:
    """OA-F-35 (M-72): a 401 the confirmation does not repeat (the list
    answers) asks for no key; the access goes on."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.set_key(DEFAULT_KEY, "revoked")
    assert await read(provider, gateway) == "key_unconfirmed"
    sim.set_key(DEFAULT_KEY, "valid")
    sim.clock.advance(AUTH_CONFIRM_SECONDS)
    assert await provider.async_confirm_key()
    assert provider.phase is Phase.READY and not provider.holding
    assert await read(provider, gateway) == "ok"
    assert lists(sim) == 1


async def test_oa_f02_the_category_comes_from_the_stored_expiry(
    open_web_api, session
) -> None:
    """OA-F-02: as OA-F-01; the category of the confirmed 401 says
    "expired" when the stored expiry date has passed, else "invalid"."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    sim.set_key(DEFAULT_KEY, "revoked")
    found = []
    for expired in (False, True):
        provider = build(
            sim,
            session,
            key_expired=lambda expired=expired: expired,
            access=f"{ACCESS}-{expired}",
        )
        assert await read(provider, gateway) == "key_unconfirmed"
        sim.clock.advance(AUTH_CONFIRM_SECONDS)
        with pytest.raises(ApiKeyRejected) as caught:
            await provider.get_resource(gateway, OUTDOOR)
        found.append(caught.value.category)
        assert provider.diagnostics()["phase"] == "auth_required"
    assert found == ["invalid", "expired"]


async def test_oa_f03_a_key_revoked_during_a_put_is_a_clear_error_never_repeated(
    open_web_api, session
) -> None:
    """OA-F-03: a 401 to a PUT is raised as it is (a clear error, not
    "held back"), the write is never sent again, and the access holds."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.set_key(DEFAULT_KEY, "revoked")
    error: PointTError | None = None
    try:
        await provider.put(gateway, SETPOINT, 21.5)
    except PointTError as err:
        error = err
    assert isinstance(error, ApiKeyRejected), error  # not "held back"
    puts = [entry for entry in sim.journal if entry.method == "PUT"]
    assert len(puts) == 1
    assert provider.holding and provider.permission == "unknown"
    with pytest.raises(HeldBack):
        await provider.put(gateway, SETPOINT, 21.5)
    assert len([entry for entry in sim.journal if entry.method == "PUT"]) == 1


async def test_oa_i21_a_401_of_the_old_key_after_a_key_change_is_dropped(
    open_web_api, session
) -> None:
    """OA-I-21, OA-F-28 (M-43): a 401 and a 403 to requests sent with the old
    key before a key change change nothing: no hold, no reauthentication,
    the permission stays."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    box: list[OpenWebApiProvider] = []
    seen, changed = phase_trail(box)
    provider = build(sim, session, on_state=changed)
    box.append(provider)
    assert await read(provider, gateway) == "ok"
    sim.hang_next = 1
    pending = asyncio.create_task(read(provider, gateway))
    for _turn in range(200):
        if sim.concurrent:
            break
        await asyncio.sleep(0.005)
    assert sim.concurrent == 1
    sim.set_key(DEFAULT_KEY, "revoked")
    sim.set_key(NEW_KEY, "valid")
    provider.replace_key(SecretValue(NEW_KEY), 1)
    sim.release()
    assert await pending == "stale_key"
    assert not provider.holding and Phase.AUTH_REQUIRED not in seen
    assert await read(provider, gateway) == "ok"
    assert lists(sim) == 0  # no confirmation was asked


async def test_oa_f28_a_403_to_a_put_of_the_old_key_keeps_the_permission(
    open_web_api, session
) -> None:
    """OA-F-28 (M-43): a 403 to a PUT sent with the old key, answered after
    the key change, does not make the new key read-only."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    sim.set_key(DEFAULT_KEY, "read_only")
    provider = build(sim, session)
    sim.hang_next = 1
    pending = asyncio.create_task(provider.put(gateway, SETPOINT, 21.5))
    for _turn in range(200):
        if sim.concurrent:
            break
        await asyncio.sleep(0.005)
    sim.set_key(NEW_KEY, "valid")
    provider.replace_key(SecretValue(NEW_KEY), 1)
    sim.release()
    with pytest.raises(WriteRefused):
        await pending
    assert provider.permission == "unknown"


# ------------------------------------------------------------ permission
async def test_oa_u33_the_first_403_to_a_put_makes_the_key_read_only(
    open_web_api, session
) -> None:
    """OA-U-33 (M-68): a good PUT makes the key read-write, the first 403 to
    a PUT read-only; a 403 to a GET never changes it; a new key starts at
    "unknown"; the snapshot keeps it for the same key epoch only."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    changes: list[bool] = []
    provider = build(sim, session, on_change=changes.append)
    sim.gateway.fail(OUTDOOR, 403)
    assert await read(provider, gateway) == "ResourceForbidden"
    assert provider.permission == "unknown"  # M-68
    await provider.put(gateway, SETPOINT, 21.5)
    assert provider.permission == "read_write"
    sim.set_key(DEFAULT_KEY, "read_only")
    with pytest.raises(WriteRefused):
        await provider.put(gateway, SETPOINT, 22.0)
    assert provider.permission == "read_only"
    assert len(sim.journal) == 3  # never repeated
    snapshot = provider.snapshot()
    assert snapshot == {"version": 1, "epoch": 0, "permission": "read_only"}
    assert changes == [True, True]
    again = build(sim, session, restored=snapshot)
    assert again.permission == "read_only"
    newer = build(sim, session, restored=snapshot, client_options={"epoch": 1})
    assert newer.permission == "unknown"
    sim.set_key(NEW_KEY, "valid")
    provider.replace_key(SecretValue(NEW_KEY), 1)
    assert provider.permission == "unknown"


# ------------------------------------------------------------ two gateways
async def test_oa_i24_errors_of_one_gateway_leave_the_other_reading(
    open_web_api, session
) -> None:
    """OA-I-24 (M-57, INV-35): one key, two gateways: a 504, a 422 and a 429
    of one change only its own state (or pause); the other reads on and the
    phase of the access stays."""
    sim = open_web_api
    first = sim.gateway.gateway_id
    second = sim.add_gateway(default_gateway(SECOND))
    provider = build(sim, session)
    assert await read(provider, first) == "ok"
    assert await read(provider, SECOND) == "ok"
    second.fail(OUTDOOR, 429)
    assert await read(provider, SECOND) in ("GatewayRateLimited", "BurstLimited")
    assert provider.binding_state(SECOND) == "ok"
    assert await read(provider, first) == "ok"
    assert provider.phase is Phase.READY
    sim.clock.advance(3600)
    second.online = False
    assert await read(provider, SECOND) == "ServiceUnavailable"
    assert provider.binding_state(SECOND) == "gateway_offline"
    assert provider.binding_state(first) == "ok"
    assert provider.phase is Phase.READY
    assert await read(provider, first) == "ok"
    second.online = True
    second.fail(OUTDOOR, 422)
    assert await read(provider, SECOND) == "GatewayUnsupported"
    assert provider.binding_state(SECOND) == "gateway_unsupported"
    assert provider.binding_state(first) == "ok"
    assert provider.phase is Phase.READY
    assert await read(provider, first) == "ok"


async def test_oa_f13_a_504_makes_only_this_gateway_offline_without_a_storm(
    open_web_api, session
) -> None:
    """OA-F-13: a 504 makes this gateway offline; each read sends one request
    (no repeat, no storm); its next answer makes it ok again."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.gateway.online = False
    for cycle in range(1, 4):
        assert await read(provider, gateway) == "ServiceUnavailable"
        assert to_gateway(sim) == cycle
        sim.clock.advance(60)
    assert provider.binding_state(gateway) == "gateway_offline"
    assert provider.phase is not Phase.UNAVAILABLE
    sim.gateway.online = True
    assert await read(provider, gateway) == "ok"
    assert provider.binding_state(gateway) == "ok"


async def test_oa_f12_a_server_error_is_not_repeated_and_the_access_recovers(
    open_web_api, session
) -> None:
    """OA-F-12: a 503 that reached the server is never repeated by the
    provider; the access is unavailable until the next good answer; the gate
    books the request."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = RequestGate(POLICY, clock=sim.clock)
    provider = build(sim, session, gate=gate)
    assert await read(provider, gateway) == "ok"
    sim.gateway.fail(OUTDOOR, 503)
    assert await read(provider, gateway) == "ServiceUnavailable"
    assert len(sim.journal) == 2
    assert provider.phase is Phase.UNAVAILABLE
    view = gate.view(gateway)
    assert view is not None and sum(view.book.values()) >= 2
    sim.clock.advance(3600)
    assert await read(provider, gateway) == "ok"
    assert provider.phase is Phase.READY


async def test_oa_f19_a_request_that_never_left_is_sent_once_more(
    open_web_api, session
) -> None:
    """OA-F-19 (Plan 3.7, MERKER): a request that never left (no connection,
    DNS, TLS: request_sent False) is sent once more with a new ticket after
    a short wait; the server sees one request."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = RequestGate(POLICY, clock=sim.clock)
    provider = build(sim, session, gate=gate)
    client = provider._client
    real = client.get_resource
    tickets: list[object] = []

    async def flaky(gateway_id: str, path: str) -> Any:
        gate.require_ticket()
        tickets.append(request_gate._TICKET.get())
        if len(tickets) == 1:
            raise ServiceUnavailable(request_sent=False)
        return await real(gateway_id, path)

    client.get_resource = flaky  # type: ignore[method-assign]
    start = sim.clock.monotonic()
    assert await read(provider, gateway) == "ok"
    assert len(tickets) == 2 and tickets[0] is not tickets[1]
    assert sim.clock.monotonic() - start >= UNSENT_RETRY_SECONDS
    assert len(sim.journal) == 1
    assert provider.phase is Phase.READY


async def test_oa_f19_a_refused_connection_is_tried_twice_then_unavailable(
    open_web_api, session
) -> None:
    """OA-F-19: with no server at all, the request is tried twice (both
    never left), the access is unavailable, and it recovers with the next
    good answer as in the app cloud."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = RequestGate(POLICY, clock=sim.clock)
    provider = build(
        sim, session, gate=gate, client_options={"base_url": "http://127.0.0.1:9"}
    )
    start = sim.clock.monotonic()
    assert await read(provider, gateway) in ("ServiceUnavailable", "RequestTimeout")
    assert sim.clock.monotonic() - start == pytest.approx(UNSENT_RETRY_SECONDS)
    assert provider.phase is Phase.UNAVAILABLE
    view = gate.view(gateway)
    assert view is None or sum(view.book.values()) == 0  # never booked
    assert sim.journal == []


async def test_oa_s_no_request_of_the_client_leaves_without_a_ticket(
    open_web_api, session
) -> None:
    """OA-4a-S03 (RV-OA-1 K6): the client of the provider carries the ticket
    guard and the header listener of the gate: a request past the gate
    leaves nothing at the server."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    with pytest.raises(TicketMissing):
        await provider._client.get_resource(gateway, OUTDOOR)
    assert sim.journal == []
    assert await read(provider, gateway) == "ok"
    view = provider._gate.view(gateway)
    assert view is not None and not view.unknown  # the gate heard the headers


# ------------------------------------------------------------ 422
async def test_oa_f07_a_422_is_checked_after_15_min_1_h_6_h_then_daily(
    open_web_api, session
) -> None:
    """OA-F-07, OA-F-32, OA-F-35: a 422 makes the gateway unsupported; it
    sends nothing but one probe of /system/basicInfo when a check is due
    (15 min, 1 h, 6 h, then daily); the repair follows the failed 6-h check;
    a gateway that answers again is ok."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.gateway.gateway_type = "unsupported"
    assert await read(provider, gateway) == "GatewayUnsupported"
    assert provider.binding_state(gateway) == "gateway_unsupported"
    probes = []
    for wait in (900.0, 3600.0, 21600.0, 86400.0):
        before = len(sim.journal)
        sim.clock.advance(wait - 1)
        assert await read(provider, gateway) == "gateway_unsupported"
        assert len(sim.journal) == before  # not due: nothing sent
        sim.clock.advance(1)
        assert await read(provider, gateway) == "gateway_unsupported"
        probes.append([entry.resource for entry in sim.journal[before:]])
        if wait < 21600.0:
            assert not provider.unsupported_repair(gateway)
    assert probes == [[BASIC_INFO]] * 4
    assert provider.unsupported_repair(gateway)
    sim.gateway.gateway_type = "k40"
    sim.clock.advance(86400.0)
    assert await read(provider, gateway) == "ok"
    assert provider.binding_state(gateway) == "ok"
    assert not provider.unsupported_repair(gateway)


# ------------------------------------------------------------ 403
async def test_oa_f05_a_gateway_missing_in_the_list_is_looked_for_hourly(
    open_web_api, session
) -> None:
    """OA-F-05, OA-F-33, OA-F-36: a 403 to a whole query asks the list once;
    a missing gateway is not_listed and sends nothing; the list is asked at
    most hourly; a new gateway in the account is not taken over; listed
    again, it reads."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.key_gateways[DEFAULT_KEY] = set()
    assert await query(provider, gateway, OUTDOOR, SUPPLY) == "ResourceForbidden"
    assert provider.binding_state(gateway) == "not_listed"
    assert lists(sim) == 1
    sim.add_gateway(default_gateway(SECOND))
    sim.key_gateways[DEFAULT_KEY] = {SECOND}
    for _cycle in range(5):
        sim.clock.advance(360.0)
        assert await query(provider, gateway, OUTDOOR) == "not_listed"
    assert lists(sim) == 1 and to_gateway(sim) == 1
    sim.clock.advance(1800.0)
    assert await query(provider, gateway, OUTDOOR) == "not_listed"
    assert lists(sim) == 2 and to_gateway(sim) == 1
    assert provider.binding_state(SECOND) == "ok"  # no automatic rebinding
    sim.key_gateways[DEFAULT_KEY] = {gateway, SECOND}
    sim.clock.advance(3600.0)
    assert await query(provider, gateway, OUTDOOR) == "ok"
    assert provider.binding_state(gateway) == "ok" and lists(sim) == 3


async def test_oa_f36_a_listed_gateway_that_refuses_is_access_denied(
    open_web_api, session
) -> None:
    """OA-F-36 (M-OA-4a-29, M-OA-4a-30): a 403 to a whole query of a listed
    gateway makes it access_denied (probed daily); a 403 to single entries
    only takes those paths out until the next search: they are not asked
    until then."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.gateway.entry_status[SUPPLY] = 403
    assert await query(provider, gateway, OUTDOOR, SUPPLY) == "ok"
    assert provider.forbidden(gateway) == {SUPPLY}
    assert provider.binding_state(gateway) == "ok"
    # The refused path is answered without asking until the next search
    # (RV-OA-4a W-1), in a bulk query and as a single read.
    sent = len(sim.journal)
    results = await provider.query(
        gateway, [OUTDOOR, SUPPLY], purpose=Purpose.POLL_SETTINGS
    )
    assert [item.path for item in results] == [OUTDOOR, SUPPLY]
    assert isinstance(results[1].error, ResourceForbidden)
    assert await read(provider, gateway, SUPPLY) == "ResourceForbidden"
    assert [entry.paths for entry in sim.journal[sent:]] == [(OUTDOOR,)]
    provider.note_search(gateway, all_not_found=False)
    assert provider.forbidden(gateway) == frozenset()
    sent = len(sim.journal)
    assert await query(provider, gateway, OUTDOOR, SUPPLY) == "ok"
    assert [entry.paths for entry in sim.journal[sent:]] == [(OUTDOOR, SUPPLY)]
    sim.gateway.fail(QUERY, 403, times=None)
    assert await query(provider, gateway, OUTDOOR) == "ResourceForbidden"
    assert provider.binding_state(gateway) == "access_denied"
    assert lists(sim) == 1
    sent = len(sim.journal)
    sim.clock.advance(86400.0 - 1)
    assert await query(provider, gateway, OUTDOOR) == "access_denied"
    assert len(sim.journal) == sent
    sim.gateway.path_status.clear()
    sim.clock.advance(1)
    assert await query(provider, gateway, OUTDOOR) == "ok"
    assert [entry.resource for entry in sim.journal[sent:]] == [BASIC_INFO, QUERY]


# ------------------------------------------------------------ 404
async def test_oa_f35_a_404_withdraws_a_path_only_after_two_cycles(
    open_web_api, session
) -> None:
    """OA-F-35 (M-72): a 404 withdraws a path only when a second one comes
    at least an hour after the first; then the path is no longer asked, also
    not inside a bulk query."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    sim.gateway.drop(SUPPLY)
    assert await read(provider, gateway, SUPPLY) == "PathNotOffered"
    sim.clock.advance(3600.0 - 1)
    assert await read(provider, gateway, SUPPLY) == "PathNotOffered"
    assert provider.withdrawn(gateway) == frozenset()
    sim.clock.advance(1)
    assert await read(provider, gateway, SUPPLY) == "PathNotOffered"
    assert provider.withdrawn(gateway) == {SUPPLY}
    sent = len(sim.journal)
    with pytest.raises(PathNotOffered):
        await provider.get_resource(gateway, SUPPLY)
    results = await provider.query(gateway, [SUPPLY, OUTDOOR])
    assert [item.path for item in results] == [SUPPLY, OUTDOOR]
    assert isinstance(results[0].error, PathNotOffered)
    assert [entry.paths for entry in sim.journal[sent:]] == [(OUTDOOR,)]


# ------------------------------------------------------------ F-59
async def test_oa_f34_the_end_of_the_open_web_api_is_only_a_hint_until_confirmed(
    open_web_api, session
) -> None:
    """OA-F-34: (a) seven days of auth_required with a valid expiry date give
    the neutral hint, with no request in these days; (c) searches with only
    404 count as "ended" only after a second one an hour later and a list
    that refuses the key; a list that answers ends nothing."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session)
    assert await read(provider, gateway) == "ok"
    provider.note_search(gateway, all_not_found=True)
    assert not await provider.async_check_ended()
    assert lists(sim) == 0  # not due: no request
    sim.clock.advance(ENDED_CONFIRM_SECONDS)
    assert not await provider.async_check_ended()  # the list answers
    assert lists(sim) == 1
    provider.note_search(gateway, all_not_found=True)
    sim.clock.advance(ENDED_CONFIRM_SECONDS + GATEWAY_LIST_SECONDS)
    sim.set_key(DEFAULT_KEY, "revoked")
    assert await provider.async_check_ended()
    assert provider.access_ended and lists(sim) == 2
    sim.clock.advance(AUTH_CONFIRM_SECONDS)
    assert await read(provider, gateway) == "ApiKeyRejected"
    sent = len(sim.journal)
    assert not provider.ended_hint
    sim.clock.advance(ENDED_HINT_SECONDS)
    assert provider.ended_hint
    assert len(sim.journal) == sent


async def test_oa_f34_an_expired_key_never_gives_the_hint(
    open_web_api, session
) -> None:
    """OA-F-34 (a): with the stored expiry date passed, seven days of
    auth_required are an expired key, not the end of the Open Web API."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    provider = build(sim, session, key_expired=lambda: True)
    sim.set_key(DEFAULT_KEY, "expired")
    assert await read(provider, gateway) == "key_unconfirmed"
    sim.clock.advance(AUTH_CONFIRM_SECONDS)
    assert await read(provider, gateway) == "ApiKeyRejected"
    sim.clock.advance(ENDED_HINT_SECONDS * 2)
    assert not provider.ended_hint


# ------------------------------------------------------------ the list
async def test_oa_s_the_list_is_kept_for_an_hour_and_read_page_by_page(
    open_web_api, session
) -> None:
    """OA-4a-S04 (MERKER): the list of gateways is kept for an hour (a
    dialog asks a fresh one at most every 10 s); without a confirmed page
    parameter only the first page is read and the diagnostics say more
    pages exist; an answer that ignores the parameter ends the reading."""
    sim = open_web_api
    for index in range(2, 13):
        sim.add_gateway(SimGateway(f"1000000{index:02d}", "k40"))
    provider = build(sim, session, client_options={"page_parameter": None})
    entries = await provider.list_gateways()
    assert len(entries) == 10 and lists(sim) == 1
    assert provider.diagnostics()["gateway_list"]["more_pages"] is True
    sim.clock.advance(3599)
    await provider.list_gateways()
    assert lists(sim) == 1
    await provider.list_gateways(fresh=True)
    assert lists(sim) == 2
    await provider.list_gateways(fresh=True)
    assert lists(sim) == 2  # fresh means at most every 10 s
    paged = build(sim, session, access="paged")
    found: tuple[GatewayEntry, ...] = ()
    raised: PointTError | None = None
    try:  # each page with a ticket of its own, without waiting 10 s
        found = await paged.list_gateways()
    except PointTError as err:
        raised = err
    assert raised is None, raised
    assert len(found) == 12
    assert paged.diagnostics()["gateway_list"]["more_pages"] is False
    ignored = build(
        sim, session, access="ignored", client_options={"page_parameter": "pg"}
    )
    before = lists(sim)
    assert len(await ignored.list_gateways()) == 10
    assert lists(sim) - before == 2  # page 1 answered as page 0: stop
    assert ignored.diagnostics()["gateway_list"]["more_pages"] is True


def test_oa_s_the_identity_of_a_new_entry_names_no_gateway() -> None:
    """OA-4a-S05: the unique ID of a new entry with the Open Web API only is
    that of the installation; the title names the type of the first gateway
    the Open Web API serves, never its ID."""
    gateways = [
        GatewayEntry("200000002", "icom", GatewayKind.ICOM),
        GatewayEntry("100000001", "K40RF", GatewayKind.K40),
    ]
    found = entry_identity("flow-1", gateways)
    assert found.unique_id == "installation_flow-1"
    assert found.title == "Home Comfort K40"
    assert entry_identity("flow-2", gateways[:1]).title == "Home Comfort"
    assert "100000001" not in repr(found)


# ------------------------------------------------------------ budgets
async def test_oa_i07_accesses_of_different_gateways_keep_separate_budgets(
    open_web_api, session
) -> None:
    """OA-I-07 (budget part): two accesses of different gateways share the
    gate but not a budget; two accesses of the same gateway share it (the
    limit is per gateway)."""
    sim = open_web_api
    first = sim.gateway.gateway_id
    sim.add_gateway(default_gateway(SECOND))
    gate = RequestGate(POLICY, clock=sim.clock)
    one = build(sim, session, gate=gate, access="access-1")
    two = build(sim, session, gate=gate, access="access-2")
    assert await read(one, first) == "ok"
    assert await read(two, SECOND) == "ok"
    first_view, second_view = gate.view(first), gate.view(SECOND)
    assert first_view is not None and second_view is not None
    assert sum(first_view.book.values()) == 1 == sum(second_view.book.values())
    assert await read(two, first) == "ok"
    view = gate.view(first)
    assert view is not None and sum(view.book.values()) == 2


# ------------------------------------------------------------ diagnostics
async def test_oa_i30_the_diagnostics_hold_no_key_gateway_or_request_id(
    open_web_api, session
) -> None:
    """OA-I-30 (M-71): the diagnostics of the provider number the gateways,
    hold neither the key nor a gateway or request ID, and send nothing."""
    sim = open_web_api
    first = sim.gateway.gateway_id
    second = sim.add_gateway(default_gateway(SECOND))
    provider = build(sim, session)
    await provider.list_gateways()
    assert await read(provider, first) == "ok"
    second.online = False
    assert await read(provider, SECOND) == "ServiceUnavailable"
    sent = len(sim.journal)
    report = provider.diagnostics()
    text = json.dumps(report)
    assert len(sim.journal) == sent
    for secret in (DEFAULT_KEY, first, SECOND):
        assert secret not in text
    for entry in sim.journal:
        request_id = entry.headers.get("x-request-id")
        assert request_id is None or request_id not in text
    assert "requestId" not in text and "request_id" not in text
    assert [item["gateway"] for item in report["gateways"]] == [1, 2]
    assert report["gateways"][1]["binding_state"] == "gateway_offline"
    assert report["gateway_list"]["count"] == 2
    assert report["permission"] == "unknown" and report["phase"] == "ready"


async def test_oa_ux2_s29_the_diagnostics_show_other_programs_and_the_explained_part(
    open_web_api, session
) -> None:
    """OA-UX2-S29 (TOR-KL KL-T4): after a restart the budget of a gateway in
    the diagnostics holds the use of other programs of 24 hours and the part
    of the reconciled shortfall it explains, as numbers only (no key, no
    gateway ID); use of other programs seen later raises the first only."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    wall = sim.clock.time()
    saved = {
        "version": request_gate.SNAPSHOT_VERSION,
        "scopes": {
            gateway: {
                "quota": 1000,
                "window": 86400.0,
                "tat": None,
                "book": [],
                "pause_until": None,
                "cooldowns": {},
                "foreign": [[wall - 1800, 200.0]],
            }
        },
    }
    gate = RequestGate(POLICY, clock=sim.clock, restored=saved)
    provider = build(sim, session, gate=gate)
    await provider.list_gateways()
    sim.consume_foreign(300, gateway)
    assert await read(provider, gateway) == "ok"
    report = provider.diagnostics()
    budget = report["gateways"][0]["budget"]
    assert (budget["foreign"], budget["explained"]) == (200.0, 200.0), budget
    assert budget["book"]["reconciled"] >= 300, budget
    sim.consume_foreign(50, gateway)
    sim.clock.advance(900)
    assert await read(provider, gateway) == "ok"
    budget = provider.diagnostics()["gateways"][0]["budget"]
    assert (budget["foreign"], budget["explained"]) == (250.0, 200.0), budget
    text = json.dumps(provider.diagnostics())
    assert DEFAULT_KEY not in text and gateway not in text


# ------------------------------------------------------------ RV-W3
async def test_oa_s_one_ticket_covers_exactly_one_request(
    open_web_api, session
) -> None:
    """OA-4a-S12 (RV-W3 W1, Plan 3.7): a second request under one ticket of
    the gate raises TicketMissing and leaves nothing at the server; the one
    repeat after a burst 429 of the same ticket goes under it."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = RequestGate(POLICY, clock=sim.clock)
    client = wired_client(sim, session, gate)
    async with gate.admit(gateway, OUTDOOR, "GET", Purpose.POLL_SETTINGS):
        await client.get_resource(gateway, OUTDOOR)
        raised: BaseException | None = None
        try:
            await client.get_resource(gateway, OUTDOOR)
        except PointTError as err:
            raised = err
    assert isinstance(raised, TicketMissing), raised
    assert len(sim.journal) == 1
    # Another program with the key used up the rule per second: one burst
    # 429, one repeat after its wait.
    await sim.clock.sleep(1.0)
    other = OpenWebApiClient(
        session,
        SecretValue(DEFAULT_KEY),
        allowed=allowed,
        user_agent=user_agent(VERSION),
        base_url=sim.base_url,
        sleep=sim.clock.sleep,
        wall_clock=sim.clock.time,
    )
    for _request in range(10):
        await other.get_resource(gateway, OUTDOOR)
    start = len(sim.journal)
    raised = None
    try:
        async with gate.admit(gateway, SETPOINT, "PUT", Purpose.WRITE):
            await client.put_resource_value(gateway, SETPOINT, 21.5)
    except PointTError as err:
        raised = err
    assert raised is None, raised
    assert [entry.status for entry in sim.journal[start:]] == [429, 204]


async def test_oa_s_each_bulk_query_has_its_own_ticket(open_web_api, session) -> None:
    """OA-4a-S16 (RV-W3 W1): more than ten paths are asked in queries of at
    most ten, each with its own ticket and its own entry in the book."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    gate = RequestGate(POLICY, clock=sim.clock)
    provider = build(sim, session, gate=gate)
    paths = READABLE[:15]
    results = await provider.query(gateway, paths, purpose=Purpose.POLL_SETTINGS)
    assert [item.path for item in results] == paths
    assert [len(entry.paths) for entry in sim.journal] == [10, 5]
    view = gate.view(gateway)
    assert view is not None and sum(view.book.values()) == 2


async def test_oa_s_a_burst_429_of_the_platform_allows_its_one_repeat() -> None:
    """OA-4a-S17 (RV-OA-4a K-1, M-OA-4a-31): a burst 429 to a request of the
    platform (GET /gateways) lets the client send that request once more
    under its ticket, as for a gateway; a third one raises TicketMissing."""
    gate = RequestGate(POLICY, clock=SteadyClock())
    burst = {
        "ratelimit": '"default";a=500;w=87, "burst";a=0;w=1',
        "ratelimit-policy": '"default";q=1000;w=86400, "burst";q=10;w=1',
    }
    raised: BaseException | None = None
    async with gate.admit(ACCESS, GATEWAYS, "GET", Purpose.DISCOVERY):
        gate.require_ticket(object())
        gate.observe(ACCESS, burst, 429)
        try:
            gate.require_ticket(object())
        except TicketMissing as err:
            raised = err
        assert raised is None, raised
        try:
            gate.require_ticket(object())
        except TicketMissing as err:
            raised = err
    assert isinstance(raised, TicketMissing), raised


def test_oa_s_a_platform_gate_takes_either_fetch_or_fetch_pages() -> None:
    """OA-4a-S18 (RV-OA-4a K-6): a platform gate reads the list with one
    request (``fetch``) or page by page (``fetch_pages``), never both and
    never neither."""
    gate = RequestGate(POLICY, clock=SteadyClock())

    async def fetch() -> int:
        return 1

    async def fetch_pages(ticket: platform_gate.PageTicket) -> int:
        return 2

    for options in ({}, {"fetch": fetch, "fetch_pages": fetch_pages}):
        with pytest.raises(TypeError):
            platform_gate.PlatformGate(gate, ACCESS, **options)
    platform_gate.PlatformGate(gate, ACCESS, fetch)
    platform_gate.PlatformGate(gate, ACCESS, fetch_pages=fetch_pages)


async def test_oa_s_without_a_confirmed_page_parameter_one_page_is_read(
    open_web_api, session
) -> None:
    """OA-4a-S13 (RV-W3 W2): the client takes the page parameter of the pin
    (none confirmed): with two pages it sends exactly one request and its
    diagnostics say more pages exist."""
    sim = open_web_api
    for index in range(2, 13):
        sim.add_gateway(SimGateway(f"1000000{index:02d}", "k40"))
    assert GATEWAY_LIST_PAGE_PARAMETER is None
    client = OpenWebApiClient(
        session,
        SecretValue(DEFAULT_KEY),
        allowed=allowed,
        user_agent=user_agent(VERSION),
        base_url=sim.base_url,
        sleep=sim.clock.sleep,
        wall_clock=sim.clock.time,
    )
    assert len(await client.list_gateways()) == 10
    assert lists(sim) == 1
    assert client.diagnostics()["gateway_list_more_pages"] is True


def test_oa_s_the_platform_endpoint_has_one_meaning() -> None:
    """OA-4a-S14 (RV-W3 K1): the endpoint of the platform is the same in the
    pin (_spec_catalog), the client, the policy and the platform gate."""
    pinned = {path for method, path in PLATFORM_ENDPOINTS if method == "GET"}
    assert pinned == {client_module.GATEWAYS_PATH} == set(client_module.PLATFORM_PATHS)
    assert platform_gate.GATEWAYS_PATH == client_module.GATEWAYS_PATH
    assert POLICY.platform_paths == client_module.PLATFORM_PATHS


@pytest.mark.parametrize("profile", [K40_WEB, K30_WEB])
def test_oa_s_the_fallback_quota_of_the_policy_is_the_pinned_one(profile: str) -> None:
    """OA-4a-S15 (RV-W3 K2): the quota and burst of the policy without a
    header are the rate limits of the pinned specification."""
    limits = load_web_catalog(profile).rate_limits
    assert limits == {
        "default": (policy.FALLBACK_QUOTA, policy.FALLBACK_WINDOW),
        "burst": (policy.BURST_QUOTA, policy.BURST_WINDOW),
    }
