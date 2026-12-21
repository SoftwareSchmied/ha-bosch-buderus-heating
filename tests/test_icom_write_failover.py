"""P16c: the way of a change follows the readings, with a failover (beta).

Every test runs the real write transaction of the coordinator: the cloud is a
contract gateway that counts every request (``tests/helpers/write_contract``),
the local way the running local access of an iCom gateway against the
simulated gateway (real HTTP and encryption, ``tests/helpers/icom_gateway``).
The way is chosen as a managed source chooses it (``icom_write.write_route``).

The other way takes a change only when nothing can have arrived on the first
one, at most once; an open outcome is only decided by the read-back.
"""

import json
from contextlib import suppress
from time import monotonic

import aiohttp
import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import icom_source
from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.icom_client import (
    IcomClient,
    IcomError,
    IcomProblem,
)
from custom_components.bosch_buderus_heating.icom_crypto import derive_key
from custom_components.bosch_buderus_heating.icom_write import (
    FAILOVER_CONNECT,
    FAILOVER_LOCAL_UNAVAILABLE,
    FAILOVER_RATE_LIMITED,
    FAILOVER_REFUSED,
    FAILOVER_SIGN_IN,
    FIRST_CLOUD_DOWN,
    FIRST_CLOUD_PREFERRED,
    FIRST_LOCAL_NOT_READY,
    FIRST_LOCAL_PREFERRED,
    KEPT_OPEN_OUTCOME,
    KEPT_OTHER_WAY_DOWN,
    IcomWriteClient,
    write_route,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt import SignInUnavailable
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    AccessTokenRejected,
    RateLimited,
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteRefused,
)
from custom_components.bosch_buderus_heating.pointt.transport import (
    _single_http_attempt,
)
from custom_components.bosch_buderus_heating.writes import WriteNotSent
from tests.helpers.write_contract import (
    CONFIRMED,
    MISSING,
    TIMEOUT,
    applied_value,
    write_error,
)
from tests.test_icom_local_write import (
    LEVEL,
    local_values,
    plant,
    policy,
    posts,
    ready,
    resource_of,
    set_local_values,
)
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    gateway,
    source,
    state,
    until,
)

__all__ = ("fast", "gateway", "ready")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


_MADE: list = []


@pytest.fixture(autouse=True)
async def shut_down(socket_enabled, hass, ready):
    """Each coordinator ends with its test (also a local reading it started),
    before the local access and the gateway do."""
    yield
    while _MADE:
        made = _MADE.pop()
        await until(hass, lambda made=made: made._local_controls_task is None)
        await made.async_shutdown()


async def routed(hass, p, gateway, *, values=True):
    """The plant's coordinator; its ways chosen like a managed source's."""
    set_local_values(hass, p, values)
    await until(hass, lambda: local_values(p) is values)
    await until(hass, lambda: source(p).write_ready() is not None)
    coordinator, cloud = plant(hass, p, gateway)
    coordinator.write_route = lambda: write_route(
        p.runtime, p.target, cloud_down=coordinator.cloud_unavailable()
    )
    _MADE.append(coordinator)
    return coordinator, cloud


async def failed_cycle(hass, coordinator, cloud):
    """A real cycle the cloud does not answer; the controls' local reading
    it starts (P16c.3) ends before the test goes on."""
    cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    cloud.client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator._rebuild_poll_groups()
    coordinator._next_update = {}
    await coordinator.async_refresh()
    await until(hass, lambda: coordinator._local_controls_task is None)
    assert coordinator.cloud_down_reason() is not None


async def write_level(coordinator, gateway, value=62):
    return await coordinator.async_write_control(
        LEVEL, value, policy(resource_of(gateway, LEVEL))
    )


def stats(p):
    return source(p).write_stats.as_dict()


def gets_of_level(gateway, start=0):
    return [item for item in gateway.handled[start:] if item == ("GET", LEVEL)]


async def paused(hass, p, gateway):
    """Two reads without an answer pause the access (its own cycle)."""
    gateway.hang = True
    await until(
        hass,
        lambda: (
            state(p).condition in (LocalCondition.PAUSED, LocalCondition.UNAVAILABLE)
        ),
    )


def release(gateway):
    gateway.hang = False
    gateway._released.set()


@pytest.fixture
async def quiet(hass, ready, monkeypatch):
    """The access reads nothing of its own for an hour: only the requests of
    a change reach the gateway (its pauses come from them alone)."""
    monkeypatch.setattr(icom_source.IcomSource, "period", lambda self, request: 3600)
    records = source(ready)._records
    await until(
        hass,
        lambda: (
            bool(records)
            and all(record.due > monotonic() + 60 for record in records.values())
        ),
    )


# ------------------------------------------------------------ the first way


async def test_with_local_values_the_change_takes_the_local_way(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway, values=True)
    await write_level(coordinator, gateway)
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 0 and cloud.reads == []
    assert coordinator.last_write_route == "local"
    report = stats(ready)
    assert report["mode"] == "local_first"
    assert report["first"] == {"local": 1}
    assert report["first_reasons"] == {FIRST_LOCAL_PREFERRED: 1}
    assert report["failovers"] == {} and report["kept"] == {}
    assert report["recent"][-1] == {
        "first": "local",
        "reason": FIRST_LOCAL_PREFERRED,
        "failover": None,
        "kept": None,
        "result": "confirmed",
    }


async def test_without_local_values_the_change_takes_the_cloud(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    start = len(gateway.handled)
    await write_level(coordinator, gateway)
    assert cloud.write_count("PUT", LEVEL) == 1
    assert posts(gateway) == [] and gets_of_level(gateway, start) == []
    assert coordinator.last_write_route == "cloud"
    assert stats(ready)["first_reasons"] == {FIRST_CLOUD_PREFERRED: 1}


async def test_a_paused_local_access_leaves_the_change_to_the_cloud(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway, values=True)
    await paused(hass, ready, gateway)
    handled = len(gateway.handled)
    await write_level(coordinator, gateway)
    assert cloud.write_count("PUT", LEVEL) == 1
    assert posts(gateway) == [] and len(gateway.handled) == handled
    report = stats(ready)
    assert report["first_reasons"] == {FIRST_LOCAL_NOT_READY: 1}
    # The cloud was the first way, not a way after a failed local one.
    assert report["first"] == {"cloud": 1} and report["failovers"] == {}
    release(gateway)


async def test_a_cloud_known_down_is_not_tried(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    await failed_cycle(hass, coordinator, cloud)
    reads = cloud.client.get_resource.call_count
    bulk = cloud.client.get_resources_bulk.call_count
    await write_level(coordinator, gateway)
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 0
    assert cloud.client.get_resource.call_count == reads
    assert cloud.client.get_resources_bulk.call_count == bulk
    assert stats(ready)["first_reasons"] == {FIRST_CLOUD_DOWN: 1}


# ------------------------------------------------- local first, cloud takes over


@pytest.mark.parametrize("status", [403, 404, 405, 412])
async def test_a_clear_local_refusal_passes_the_change_to_the_cloud_once(
    hass, gateway, ready, status
):
    coordinator, cloud = await routed(hass, ready, gateway)
    gateway.write_status = status
    confirmed = await write_level(coordinator, gateway)
    assert confirmed.value == 62
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count("PUT", LEVEL) == 1 and cloud.write_count() == 1
    assert coordinator.last_write_route == "cloud"
    report = stats(ready)
    assert report["failovers"] == {f"local_to_cloud:{FAILOVER_REFUSED}": 1}
    assert report["refused"] == 1
    assert report["recent"][-1]["result"] == "confirmed"


async def test_a_local_connection_that_cannot_be_made_passes_the_change_on(
    hass, gateway, ready, monkeypatch
):
    coordinator, cloud = await routed(hass, ready, gateway)
    calls = []

    async def no_connection(self, path, body, method="POST"):
        calls.append(path)
        raise IcomError(IcomProblem.CONNECT, sent=False)

    monkeypatch.setattr(IcomClient, "_send", no_connection)
    await write_level(coordinator, gateway)
    assert calls == [LEVEL]
    assert cloud.write_count("PUT", LEVEL) == 1
    assert stats(ready)["failovers"] == {f"local_to_cloud:{FAILOVER_CONNECT}": 1}


async def test_a_local_access_that_paused_meanwhile_passes_the_change_on(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway)
    # Chosen while the access was ready; it paused before the change ran.
    chosen = coordinator.write_route()
    assert chosen.local_first
    coordinator.write_route = lambda: chosen
    await paused(hass, ready, gateway)
    handled = len(gateway.handled)
    await write_level(coordinator, gateway)
    assert len(gateway.handled) == handled and posts(gateway) == []
    assert cloud.write_count("PUT", LEVEL) == 1
    assert stats(ready)["failovers"] == {
        f"local_to_cloud:{FAILOVER_LOCAL_UNAVAILABLE}": 1
    }
    release(gateway)


@pytest.mark.parametrize(
    "behaviour",
    [
        {"hang_writes": True, "ignore_writes": True},
        {"write_status": 500},
        {"write_status": 503},
        {"write_status": 429},
        {"write_status": 408},
        {"ignore_writes": True},
    ],
)
async def test_an_open_local_outcome_is_never_sent_through_the_cloud(
    hass, gateway, ready, behaviour
):
    coordinator, cloud = await routed(hass, ready, gateway)
    for name, value in behaviour.items():
        setattr(gateway, name, value)
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    assert posts(gateway) == [("POST", LEVEL, 62)]
    # Not a single request on the second way: the read-back decided.
    assert cloud.write_count() == 0 and cloud.reads == []
    report = stats(ready)
    assert report["failovers"] == {} and report["kept"] == {KEPT_OPEN_OUTCOME: 1}
    gateway._released.set()


@pytest.mark.parametrize("failure", [404, 403, 429, 401, "paused"])
async def test_an_accepted_local_change_whose_read_back_fails_stays_open(
    hass, gateway, ready, quiet, failure
):
    # X64 (B-S1): the gateway took the request; its read-back then fails
    # (or the access pauses in between). The outcome is open: never sent
    # again, never passed to the cloud.
    coordinator, cloud = await routed(hass, ready, gateway)
    if failure == "paused":
        gateway.hang_after_write = True
    else:
        gateway.status_after_write = failure
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 0 and cloud.reads == []
    report = stats(ready)
    assert report["failovers"] == {} and report["kept"] == {KEPT_OPEN_OUTCOME: 1}
    assert report["recent"][-1]["result"] != "confirmed"
    release(gateway)


async def test_read_backs_without_an_answer_pause_the_local_access(
    hass, gateway, ready, quiet
):
    # X76: the read-backs of a change count for the pauses of the access:
    # two without an answer pause it, and no further read-back is sent to
    # the gateway that does not answer.
    coordinator, cloud = await routed(hass, ready, gateway)
    gateway.hang_after_write = True
    start = len(gateway.handled)
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    # The fresh reading, the request and two read-backs; nothing more.
    assert gets_of_level(gateway, start) == [("GET", LEVEL)] * 3
    assert posts(gateway) == [("POST", LEVEL, 62)]
    await until(hass, lambda: source(ready).pause_reason == "connection")
    # The next change does not wake the paused gateway: the cloud comes first.
    route = coordinator.write_route()
    assert not route.local_first and route.reason == FIRST_LOCAL_NOT_READY
    assert cloud.write_count() == 0
    release(gateway)


async def test_a_write_without_an_answer_counts_for_the_pause_of_the_access(
    hass, gateway, ready, quiet
):
    # X76: a request of a change that the gateway never answers counts like
    # one of the access's reads: with one read-back without an answer the
    # access pauses, and the further read-backs stay unsent.
    coordinator, cloud = await routed(hass, ready, gateway)
    gateway.hang_writes = True
    gateway.hang_after_write = True
    start = len(gateway.handled)
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    assert gets_of_level(gateway, start) == [("GET", LEVEL)] * 2
    assert cloud.write_count() == 0 and cloud.reads == []
    await until(hass, lambda: source(ready).pause_reason == "connection")
    release(gateway)


async def test_a_pause_asked_for_holds_a_change_before_it_begins(
    hass, gateway, ready, quiet
):
    # X76: two failed requests of changes ask for a pause; from that moment
    # on no change is sent, even before the run loop begins the pause.
    src = source(ready)
    timeout = IcomError(IcomProblem.TIMEOUT)
    # A refused value or an overload answer to a write says nothing about
    # the connection, a missing path is no failure: never a pause.
    for _ in range(icom_source.PATH_FAILURES_BEFORE_PAUSE):
        src.count_write_request(IcomError(IcomProblem.HTTP_ERROR, 412), reading=False)
    src.count_write_request(IcomError(IcomProblem.BUSY, 429), reading=False)
    for _ in range(3):
        src.count_write_request(IcomError(IcomProblem.NOT_FOUND, 404), reading=True)
    assert src.write_ready() is not None and src.write_block() is None
    src.count_write_request(timeout, reading=True)
    src.count_write_request(None, reading=True)
    src.count_write_request(timeout, reading=True)
    assert src.write_ready() is not None
    src.count_write_request(timeout, reading=False)
    # At once, without giving the run loop a turn.
    assert src.write_ready() is None
    # #179: and why, for the diagnostics of a refused cloud comparison.
    assert src.write_block() == "pausing"
    assert not IcomWriteClient(src).ready()
    await until(hass, lambda: src.pause_reason == "connection")


async def test_a_lost_local_answer_with_the_value_applied_is_confirmed_locally(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway)
    gateway.hang_writes = True
    await write_level(coordinator, gateway, 64)
    assert posts(gateway) == [("POST", LEVEL, 64)]
    assert coordinator.last_write_put_timed_out is True
    assert cloud.write_count() == 0 and cloud.reads == []
    gateway._released.set()


async def test_a_refusal_on_both_ways_ends_after_the_second(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway)
    gateway.write_status = 403
    cloud.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await write_level(coordinator, gateway)
    # No ping-pong: one request on each way.
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 1


async def test_a_cloud_known_down_never_takes_over_from_the_local_way(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    await failed_cycle(hass, coordinator, cloud)
    gateway.write_status = 403
    with pytest.raises(WriteRefused):
        await write_level(coordinator, gateway)
    assert cloud.write_count() == 0
    assert stats(ready)["kept"] == {KEPT_OTHER_WAY_DOWN: 1}


async def test_the_other_way_finds_the_value_already_there_and_sends_nothing(
    hass, gateway, ready
):
    # The local way refused; meanwhile the setting shows the wanted value on
    # the cloud's way: its fresh reading ends the change without a request.
    coordinator, cloud = await routed(hass, ready, gateway)
    cloud.state[LEVEL] = applied_value(cloud.state[LEVEL], 62)
    gateway.write_status = 403
    confirmed = await write_level(coordinator, gateway)
    assert confirmed.value == 62
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 0
    assert LEVEL in cloud.reads


# ------------------------------------------------- cloud first, local takes over


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, FAILOVER_REFUSED),
        (403, FAILOVER_REFUSED),
        (404, FAILOVER_REFUSED),
        (405, FAILOVER_REFUSED),
        (409, FAILOVER_REFUSED),
        (412, FAILOVER_REFUSED),
        (423, FAILOVER_REFUSED),
        (428, FAILOVER_REFUSED),
        (429, FAILOVER_RATE_LIMITED),
        (401, FAILOVER_SIGN_IN),
    ],
)
async def test_a_clear_cloud_refusal_passes_the_change_to_the_local_access(
    hass, gateway, ready, status, reason
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    coordinator._request_reauthentication = lambda: None
    cloud.fail_next_write(status)
    confirmed = await write_level(coordinator, gateway)
    assert confirmed.value == 62
    assert cloud.write_count() == 1
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert coordinator.last_write_route == "local"
    assert stats(ready)["failovers"] == {f"cloud_to_local:{reason}": 1}


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ServiceUnavailable(request_sent=False), FAILOVER_CONNECT),
        (SignInUnavailable("unavailable"), FAILOVER_SIGN_IN),
        (AccessTokenRejected("rejected"), FAILOVER_SIGN_IN),
        (RateLimited(30.0), FAILOVER_RATE_LIMITED),
    ],
)
async def test_a_cloud_request_that_never_left_passes_the_change_on(
    hass, gateway, ready, error, reason
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    coordinator._request_reauthentication = lambda: None
    cloud.client.put_resource_value.side_effect = error
    await write_level(coordinator, gateway)
    assert cloud.client.put_resource_value.call_count == 1
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert stats(ready)["failovers"] == {f"cloud_to_local:{reason}": 1}


@pytest.mark.parametrize("failure", [404, 403, 429, 401])
async def test_an_accepted_cloud_change_whose_read_back_fails_stays_open(
    hass, gateway, ready, failure
):
    # X64 (B-S1): the cloud took the request; every read-back then fails.
    # Never passed to the local access.
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    coordinator._request_reauthentication = lambda: None
    start = len(gateway.handled)
    cloud.read_back(MISSING, error=write_error(failure, LEVEL))
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    assert cloud.write_count() == 1
    assert posts(gateway) == [] and gets_of_level(gateway, start) == []
    report = stats(ready)
    assert report["failovers"] == {} and report["kept"] == {KEPT_OPEN_OUTCOME: 1}


@pytest.mark.parametrize(
    ("status", "refused"), [(408, 0), (499, 0), (403, 1), (412, 1)]
)
async def test_only_a_clear_local_refusal_counts_as_refused(
    hass, gateway, ready, status, refused
):
    # X64 (B-H3): a request timeout or a closed request leaves the outcome
    # to the read-back; the diagnostics do not count it as a refusal.
    coordinator, _cloud = await routed(hass, ready, gateway)
    gateway.write_status = status
    # Either way the change ends (a refusal passes it to the cloud).
    with suppress(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    report = stats(ready)
    assert report["refused"] == refused
    assert report["failed"] == ({} if refused else {"http_error": 1})


@pytest.mark.parametrize("failure", [TIMEOUT, 408, 499, 500, 502, 503, 504])
async def test_an_open_cloud_outcome_is_never_sent_locally(
    hass, gateway, ready, failure
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    start = len(gateway.handled)
    cloud.fail_next_write(failure)
    with pytest.raises(WriteNotConfirmed):
        await write_level(coordinator, gateway)
    assert cloud.write_count() == 1 and cloud.read_back_count(LEVEL) >= 1
    # Not a single request of this change on the local way.
    assert posts(gateway) == [] and gets_of_level(gateway, start) == []
    assert stats(ready)["kept"] == {KEPT_OPEN_OUTCOME: 1}


async def test_an_open_cloud_outcome_that_was_applied_is_confirmed_there(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    cloud.fail_next_write(TIMEOUT, applied=True)
    cloud.read_back(CONFIRMED)
    await write_level(coordinator, gateway)
    assert cloud.write_count() == 1 and posts(gateway) == []


async def test_a_cloud_refusal_with_a_paused_local_access_stays_a_refusal(
    hass, gateway, ready
):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    await paused(hass, ready, gateway)
    handled = len(gateway.handled)
    cloud.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await write_level(coordinator, gateway)
    assert len(gateway.handled) == handled
    assert stats(ready)["kept"] == {KEPT_OTHER_WAY_DOWN: 1}
    release(gateway)


async def test_a_cloud_refusal_then_a_local_refusal_ends_there(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway, values=False)
    cloud.fail_next_write(403)
    gateway.write_status = 405
    with pytest.raises(WriteRefused):
        await write_level(coordinator, gateway)
    assert cloud.write_count() == 1 and posts(gateway) == [("POST", LEVEL, 62)]


async def test_a_validation_refusal_never_takes_the_other_way(hass, gateway, ready):
    coordinator, cloud = await routed(hass, ready, gateway)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_control(
            coordinator, LEVEL, 95, policy(resource_of(gateway, LEVEL))
        )
    assert raised.value.translation_key == "write_validation_failed"
    assert posts(gateway) == [] and cloud.write_count() == 0
    # The other way is not even asked.
    assert cloud.reads == []
    assert stats(ready)["failovers"] == {}


@pytest.mark.parametrize(
    ("way", "key"),
    [("local", "write_validation_failed"), ("cloud", "command_cloud_unreachable")],
)
async def test_a_refusal_names_the_way_that_refused(way, key):
    # P16c: with the cloud down, a refusal on the local way is no cloud
    # problem; one on the cloud way names the cloud.
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        WriteValidationError,
    )

    async def refused(*_args, **_kwargs):
        raise WriteValidationError("outside the limits")

    coordinator = SimpleNamespace(
        cloud_holding=lambda: False,
        writes_locally=lambda: way == "local",
        control_status=lambda: ("cloud_unreachable", None),
        async_write_control=refused,
        last_write_route=way,
    )
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_control(coordinator, LEVEL, 95, None)
    assert raised.value.translation_key == key


# ------------------------------------------------------------ the parts


async def test_a_connection_that_cannot_be_made_is_known_as_not_sent(fast):
    async with aiohttp.ClientSession() as session:
        # A port nothing listens on: the connection is refused at once.
        client = IcomClient(
            session,
            "127.0.0.1",
            derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
            port=1,
        )
        with pytest.raises(IcomError) as raised:
            await client.write(LEVEL, 61)
    assert raised.value.problem is IcomProblem.CONNECT
    assert raised.value.sent is False


async def test_the_cloud_transport_tells_a_connection_that_was_never_made():
    class Key:
        host, port, ssl = "example.invalid", 443, True

    async def refused(_request):
        raise aiohttp.ClientConnectorError(Key(), OSError(111, "refused"))

    async def lost(_request):
        raise aiohttp.ServerDisconnectedError()

    with pytest.raises(ServiceUnavailable) as raised:
        await _single_http_attempt(None, refused)
    assert raised.value.request_sent is False
    with pytest.raises(ServiceUnavailable) as raised:
        await _single_http_attempt(None, lost)
    assert raised.value.request_sent is None


async def test_without_a_second_way_a_request_that_never_left_is_not_sent(hass):
    # X72: every plant without an iCom access as well: a request that never
    # left is reported as not sent; nothing is read back, and the reading
    # stays current.
    from tests.helpers.write_contract import ContractGateway, contract_coordinator

    cloud = ContractGateway(resource_of_level())
    coordinator = contract_coordinator(hass, cloud, device_type="K40")
    cloud.client.put_resource_value.side_effect = ServiceUnavailable(request_sent=False)
    reads = cloud.client.get_resource.call_count
    with pytest.raises(WriteNotSent):
        await coordinator.async_write_control(LEVEL, 62, policy(resource_of_level()))
    assert cloud.client.get_resource.call_count == reads
    assert coordinator.data[LEVEL].available
    assert coordinator.data[LEVEL].freshness is Freshness.FRESH


def resource_of_level():
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
    from tests.helpers.icom_gateway import load_documents

    documents, _protected = load_documents()
    return parse_resource(documents[LEVEL], path=LEVEL)


async def test_the_diagnostics_name_ways_and_reasons_only(hass, gateway, ready):
    coordinator, _cloud = await routed(hass, ready, gateway)
    gateway.write_status = 403
    await write_level(coordinator, gateway)
    text = json.dumps(stats(ready))
    for secret in ("62", LEVEL, "000123", "127.0.0.1", str(gateway.port)):
        assert secret not in text
