"""P16.2: writing through the local access of an iCom gateway (beta).

The real write transaction of the coordinator (fresh read, one request,
read-back) runs against the simulated gateway (real HTTP and encryption)
through the running local source. The cloud behind the same coordinator is a
contract gateway that counts every request: a local write never sends
anything to it.
"""

import asyncio
import json
from time import monotonic

import pytest

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import icom_client
from custom_components.bosch_buderus_heating.configuration import (
    load_configuration,
)
from custom_components.bosch_buderus_heating.held_readings import held_snapshot
from custom_components.bosch_buderus_heating.icom_client import (
    IcomClient,
    IcomError,
    IcomProblem,
)
from custom_components.bosch_buderus_heating.icom_crypto import derive_key
from custom_components.bosch_buderus_heating.icom_write import (
    IcomWriteClient,
    LocalWriteUnavailable,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    build,
    fast,
    gateway,
    source,
    state,
    until,
)
from tests.test_local_flow import supported as supported

__all__ = ("fast", "gateway")
# The former choice of the way (beta.7 only), now ignored (P16c).
LOCAL_WRITES_KEY = "p16_local_writes"
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
LEVEL = "/dhwCircuits/dhw1/temperatureLevels/high"
MODE = "/dhwCircuits/dhw1/operationMode"


def resource_of(gateway, path) -> Resource:
    return parse_resource(gateway.documents[path], path=path)


def set_local_values(hass, p, enabled):
    """Switch "local values for existing entities" as the options dialog does
    (P16c: the way of a change follows it)."""
    entry = p.entry
    options = json.loads(json.dumps(dict(entry.options)))
    options.setdefault("targets", {}).setdefault(p.target, {})["local_values"] = enabled
    hass.config_entries.async_update_entry(entry, options=options)


def local_values(p) -> bool:
    targets = p.runtime.snapshot.to_options().get("targets", {})
    return targets.get(p.target, {}).get("local_values") is True


@pytest.fixture
async def ready(hass, gateway, fast, monkeypatch):
    monkeypatch.setattr(coordinator_module, "ICOM_READ_BACK_DELAYS", (0.01,) * 4)
    p = build(hass, gateway)
    p.runtime.start()
    await until(
        hass,
        lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
    )
    yield p
    await p.runtime.close()


def plant(hass, p, gateway, mode="local_only"):
    """The real coordinator of the plant; its cloud counts every request."""
    cloud = ContractGateway(
        resource_of(gateway, LEVEL), resource_of(gateway, MODE), gateway_id="000123"
    )
    coordinator = contract_coordinator(hass, cloud, device_type="icom")
    coordinator.local_write_client = lambda: IcomWriteClient(source(p), mode)
    return coordinator, cloud


def policy(resource):
    found = assess_control(resource).policy
    assert found is not None
    return found


def posts(gateway):
    return [item for item in gateway.writes if item[1] != "/gateway/uuid"]


# ------------------------------------------------------------- the client


async def test_a_value_is_sent_once_encrypted(gateway, fast):
    import aiohttp

    async with aiohttp.ClientSession() as session:
        client = IcomClient(
            session,
            "127.0.0.1",
            derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
            port=gateway.port,
        )
        assert await client.write(LEVEL, 58.5) == 204
    assert gateway.writes == [("POST", LEVEL, 58.5)]
    assert gateway.documents[LEVEL]["value"] == 58.5


@pytest.mark.parametrize(
    ("status", "problem"),
    [
        (403, IcomProblem.FORBIDDEN),
        (404, IcomProblem.NOT_FOUND),
        (412, IcomProblem.HTTP_ERROR),
        (500, IcomProblem.HTTP_ERROR),
    ],
)
async def test_a_refused_write_names_only_its_status(gateway, fast, status, problem):
    import aiohttp

    gateway.write_status = status
    async with aiohttp.ClientSession() as session:
        client = IcomClient(
            session,
            "127.0.0.1",
            derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
            port=gateway.port,
        )
        with pytest.raises(IcomError) as raised:
            await client.write(LEVEL, 61)
    assert raised.value.problem is problem and raised.value.status == status
    assert "61" not in str(raised.value) and LEVEL not in str(raised.value)
    assert len(gateway.writes) == 1


async def test_a_write_goes_before_reads_that_wait(gateway, fast):
    import aiohttp

    gateway.delay = 0.2
    async with aiohttp.ClientSession() as session:
        client = IcomClient(
            session,
            "127.0.0.1",
            derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
            port=gateway.port,
        )
        first = asyncio.create_task(client.get(MODE))
        await asyncio.sleep(0.05)
        waiting = [asyncio.create_task(client.get(path)) for path in (LEVEL, MODE)]
        await asyncio.sleep(0.01)
        write = asyncio.create_task(client.write(LEVEL, 59))
        await asyncio.gather(first, write, *waiting)
    assert gateway.handled[:2] == [("GET", MODE), ("POST", LEVEL)]
    assert gateway.max_concurrent == 1


async def test_a_reading_of_a_change_goes_before_reads_that_wait(
    gateway, fast, monkeypatch
):
    import aiohttp

    # The order is checked, not the time-out: the 0.4 s of "fast" ended a
    # 0.2 s answer on a loaded machine (FIX-TH Laststabilität).
    monkeypatch.setattr(icom_client, "REQUEST_TIMEOUT", 30.0)
    circuit = "/heatingCircuits/hc1/operationMode"
    gateway.delay = 0.2
    async with aiohttp.ClientSession() as session:
        client = IcomClient(
            session,
            "127.0.0.1",
            derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
            port=gateway.port,
        )
        first = asyncio.create_task(client.get(MODE))
        await asyncio.sleep(0.05)
        waiting = [asyncio.create_task(client.get(path)) for path in (LEVEL, MODE)]
        await asyncio.sleep(0.01)
        checked = asyncio.create_task(client.get(circuit, first=True))
        await asyncio.gather(first, checked, *waiting)
    assert gateway.handled[:2] == [("GET", MODE), ("GET", circuit)]
    assert gateway.max_concurrent == 1


async def test_the_readings_of_a_change_go_first(gateway):
    from custom_components.bosch_buderus_heating.icom_client import IcomReply
    from custom_components.bosch_buderus_heating.icom_write import LocalWriteStats

    asked: list[bool] = []
    document = gateway.documents[LEVEL]

    class Client:
        async def get(self, path, *, first=False):
            asked.append(first)
            return IcomReply(json.dumps(document).encode(), document)

    class Source:
        write_stats = LocalWriteStats()

        def write_ready(self):
            return Client()

        def count_write_request(self, error, *, reading):
            asked.append(("counted", error, reading))

    resource = await IcomWriteClient(Source()).get_resource("000123", LEVEL)
    assert resource.path == LEVEL and asked == [True, ("counted", None, True)]


def test_a_local_change_counts_the_gateway_s_own_time_limit():
    # A read under way, the gap after it and the change, then the gap and one
    # read-back: never the cloud's longer write timeout.
    assert IcomWriteClient(None).request_seconds == (
        3 * icom_client.REQUEST_TIMEOUT + 2 * icom_client.REQUEST_GAP
    )


async def test_a_local_change_starts_within_the_gateway_s_time_limit(
    hass, gateway, ready, monkeypatch
):
    from custom_components.bosch_buderus_heating import write_window

    # A cloud request would no longer fit into the time of the change; one of
    # the gateway still does, so the change is sent.
    monkeypatch.setattr(write_window, "WRITE_TOTAL_TIMEOUT", 10_000.0)
    coordinator, _cloud = plant(hass, ready, gateway)
    await coordinator.async_write_control(
        LEVEL, 62, policy(resource_of(gateway, LEVEL))
    )
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert coordinator.last_write_route == "local"


async def test_a_slow_gateway_leaves_a_local_change_time_for_its_read_back(
    gateway, monkeypatch
):
    """A gateway that answers each request just under its time limit, with a
    read of the access under way before each request of the change: sent at
    the last moment its own budget allows, the change still has the time for
    its read-back waits and one read-back, and is confirmed (test clock)."""
    from custom_components.bosch_buderus_heating import write_window
    from custom_components.bosch_buderus_heating.icom_profile import (
        ICOM_READ_BACK_DELAYS,
    )
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        RequestTimeout,
    )
    from custom_components.bosch_buderus_heating.writes import WriteService

    # The longest answer the budget covers: 4 answers and 3 gaps (plus the
    # first read-back wait) within 3 T + 2 G and the read-back waits.
    answer = icom_client.REQUEST_TIMEOUT - icom_client.REQUEST_GAP / 4
    now = [1000.0]
    monkeypatch.setattr(write_window, "_now", lambda: now[0])
    shown = resource_of(gateway, LEVEL)

    class SlowGateway:
        request_seconds = IcomWriteClient(None).request_seconds

        def __init__(self) -> None:
            self.value = shown.value
            self.sent: list[float] = []

        def _request(self) -> None:
            # A read of the access under way, the gap, the request itself.
            now[0] += answer + icom_client.REQUEST_GAP + answer
            window = write_window.current_window()
            if window is not None and window.remaining() < 0:
                raise RequestTimeout("the time of the change ran out")

        async def get_resource(self, gateway_id, path):
            self._request()
            return parse_resource(
                {**gateway.documents[LEVEL], "value": self.value}, path=path
            )

        async def put_resource_value(self, gateway_id, path, value):
            self.sent.append(value)
            self._request()
            self.value = value

    async def sleep(seconds: float) -> None:
        now[0] += seconds

    slow = SlowGateway()
    service = WriteService(slow, sleep=sleep, read_back_schedule=ICOM_READ_BACK_DELAYS)
    budget = slow.request_seconds + sum(ICOM_READ_BACK_DELAYS)
    with write_window.send_window(60.0) as window:
        # The checks before took all the time the budget leaves.
        now[0] += window.remaining() - budget
        result = await service.async_write_number(
            "000123", shown, 62, policy(shown), current=shown
        )
    assert slow.sent == [62]
    assert result.resource.value == 62


# ------------------------------------------------------ the transaction


async def test_a_local_write_is_read_fresh_sent_once_and_confirmed(
    hass, gateway, ready
):
    coordinator, cloud = plant(hass, ready, gateway)
    start = len(gateway.requests)
    await coordinator.async_write_control(
        LEVEL, 62, policy(resource_of(gateway, LEVEL))
    )
    assert posts(gateway) == [("POST", LEVEL, 62)]
    # Read on the gateway before (the setting itself) and after (read-back).
    handled = gateway.handled[gateway.handled.index(("POST", LEVEL)) - 1 :]
    assert handled[0] == ("GET", LEVEL) and ("GET", LEVEL) in handled[2:]
    assert len(gateway.requests) > start
    assert cloud.sent == [] and cloud.reads == []
    assert coordinator.data[LEVEL].resource.value == 62
    assert coordinator.last_write_route == "local"
    stats = source(ready).diagnostics()["local_writes"]
    assert stats["mode"] == "local_only"
    assert (stats["sent"], stats["confirmed"], stats["refused"]) == (1, 1, 0)
    assert "62" not in json.dumps(stats)


async def test_a_setting_the_gateway_reports_as_not_writable_is_never_sent(
    hass, gateway, ready
):
    coordinator, cloud = plant(hass, ready, gateway)
    shown = resource_of(gateway, LEVEL)
    gateway.documents[LEVEL] = {**gateway.documents[LEVEL], "writeable": 0}
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(LEVEL, 62, policy(shown))
    assert posts(gateway) == [] and cloud.sent == []


async def test_a_value_outside_the_gateway_s_limits_is_never_sent(hass, gateway, ready):
    coordinator, cloud = plant(hass, ready, gateway)
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            LEVEL, 95, policy(resource_of(gateway, LEVEL))
        )
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            MODE, "eco", policy(resource_of(gateway, MODE))
        )
    assert posts(gateway) == [] and cloud.sent == []


async def test_a_value_the_gateway_does_not_show_is_not_confirmed(hass, gateway, ready):
    coordinator, cloud = plant(hass, ready, gateway)
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            MODE, "high", policy(resource_of(gateway, MODE))
        )
    assert posts(gateway) == [("POST", MODE, "high")]
    assert cloud.sent == []
    assert source(ready).diagnostics()["local_writes"]["not_confirmed"] == 1


async def test_no_answer_to_the_write_is_decided_by_reading_never_by_a_second_one(
    hass, gateway, ready
):
    coordinator, cloud = plant(hass, ready, gateway)
    gateway.hang_writes = True
    await coordinator.async_write_control(
        LEVEL, 64, policy(resource_of(gateway, LEVEL))
    )
    assert posts(gateway) == [("POST", LEVEL, 64)]
    assert coordinator.last_write_put_timed_out is True
    assert cloud.sent == []


@pytest.mark.parametrize("status", [403, 404, 412])
async def test_a_refusal_of_the_gateway_is_a_refusal_without_a_read_back(
    hass, gateway, ready, status
):
    coordinator, cloud = plant(hass, ready, gateway)
    gateway.write_status = status
    with pytest.raises(WriteRefused) as raised:
        await coordinator.async_write_control(
            LEVEL, 63, policy(resource_of(gateway, LEVEL))
        )
    assert raised.value.status == status
    assert posts(gateway) == [("POST", LEVEL, 63)]
    after = gateway.handled[gateway.handled.index(("POST", LEVEL)) + 1 :]
    assert ("GET", LEVEL) not in after
    assert cloud.sent == []
    assert source(ready).diagnostics()["local_writes"]["refused"] == 1


async def test_a_failed_local_write_never_falls_back_to_the_cloud(hass, gateway, ready):
    coordinator, cloud = plant(hass, ready, gateway)
    gateway.write_status = 500
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            LEVEL, 66, policy(resource_of(gateway, LEVEL))
        )
    assert len(posts(gateway)) == 1 and cloud.sent == []


async def test_a_paused_access_refuses_at_once_without_a_request(hass, gateway, ready):
    coordinator, cloud = plant(hass, ready, gateway)
    # Two reads without an answer pause the access (a real cycle).
    gateway.hang = True
    await until(
        hass,
        lambda: (
            state(ready).condition
            in (LocalCondition.PAUSED, LocalCondition.UNAVAILABLE)
        ),
    )
    before = len(gateway.handled)
    with pytest.raises(LocalWriteUnavailable):
        await coordinator.async_write_control(
            LEVEL, 62, policy(resource_of(gateway, LEVEL))
        )
    assert posts(gateway) == [] and cloud.sent == []
    assert len(gateway.handled) == before
    assert source(ready).diagnostics()["local_writes"]["unavailable"] >= 1


async def test_the_gateway_s_own_settings_are_never_written_locally(
    hass, gateway, ready
):
    client = IcomWriteClient(source(ready), "local_only")
    for path in ("/gateway/userpassword", "/gateway/DateTime", "/gateway"):
        with pytest.raises(LocalWriteUnavailable):
            await client.put_resource_value("000123", path, "x")
    assert posts(gateway) == []


async def test_the_cloud_s_pause_does_not_hold_back_the_local_way(hass, gateway, ready):
    coordinator, cloud = plant(hass, ready, gateway)
    # The cloud is paused (rate limit, circuit breaker): the local way writes.
    coordinator._cloud_backoff_until = monotonic() + 300
    coordinator._circuit_open_until = monotonic() + 300
    await coordinator.async_write_control(
        LEVEL, 57, policy(resource_of(gateway, LEVEL))
    )
    assert posts(gateway) == [("POST", LEVEL, 57)] and cloud.sent == []


async def test_the_control_layer_lets_the_local_way_write_during_a_cloud_hold():
    from types import SimpleNamespace

    from homeassistant.exceptions import HomeAssistantError

    from custom_components.bosch_buderus_heating.control import (
        async_set_control,
        refuse_in_hold,
    )

    held = SimpleNamespace(
        cloud_holding=lambda: True,
        writes_locally=lambda: True,
        control_status=lambda: (None, None),
    )
    refuse_in_hold(held)  # nothing raised: the local way does not wait

    async def unavailable(*_args, **_kwargs):
        raise LocalWriteUnavailable("paused")

    coordinator = SimpleNamespace(
        cloud_holding=lambda: False,
        writes_locally=lambda: True,
        control_status=lambda: ("cloud_unreachable", None),
        async_write_control=unavailable,
    )
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_control(coordinator, LEVEL, 60, None)
    assert raised.value.translation_key == "p16_local_write_failed"


# ------------------------------------------- the former choice (P16c)


@pytest.mark.parametrize(
    "stored", ["off", "cloud_outage", "local_only", "always", 3, None, ["x"]]
)
async def test_a_former_choice_of_the_way_is_tolerated(hass, gateway, ready, stored):
    # P16c: "p16_local_writes" (beta.7 only) is no longer a choice; a stored
    # value of any kind leaves the configuration valid and changes nothing.
    entry = ready.entry
    options = json.loads(json.dumps(dict(entry.options)))
    options["connections"]["local"][LOCAL_WRITES_KEY] = stored
    snapshot = load_configuration(
        entry.entry_id, dict(entry.data), options, minor_version=entry.minor_version
    )
    assert snapshot.connections["local"].kind == "k40_local"


async def test_the_options_dialog_offers_no_choice_of_the_way(hass, supported):
    from tests.test_icom_setup import commit_icom_setup, proof, registered

    entry, management, _cloud, target = registered(hass)
    commit_icom_setup(management, proof(target))
    keys = list(management.current().connections)
    icom = next(
        key
        for key in keys
        if "icom_access" in management.current().connections[key].to_data()
    )
    number = 1 + keys.index(icom)
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": f"connection_open_{number}"}
    )
    assert "p16_icom_write" not in result["menu_options"]
    assert "local_values" in result["menu_options"]
    manager.async_abort(result["flow_id"])
    stored = management.current().to_options()["connections"][icom]
    assert LOCAL_WRITES_KEY not in stored


def test_the_write_method_is_fixed():
    """The method of a local write; that it is sent once and never repeated
    is checked with the real write flow (test_icom_write_failover)."""
    assert icom_client.WRITE_METHOD == "POST"


# RV095B FX4: the comparison with a cloud added later meets a busy gateway
# (503 with Retry-After 60) and asks to wait a moment; the access keeps the
# pause the gateway asked for (m11). The next try within that pause asks to
# wait again, not to switch the access on or set it up again.
async def test_179_a_retry_within_the_pause_of_a_busy_gateway_asks_to_wait(
    hass, ready
) -> None:
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating import local_identity
    from custom_components.bosch_buderus_heating.configuration import (
        ConfigurationError,
    )
    from custom_components.bosch_buderus_heating.icom_identity import HARDWARE_PATH

    class Cloud:
        async def get_resource(self, gateway_id, path):
            return SimpleNamespace(value=None)

    src = source(ready)
    real_get = src.client.get
    # One busy answer: the access's own reads may meet it before the
    # comparison does; a second one would leave a pause asked for behind the
    # one begun (``pausing``), whichever read gets it first.
    busy = [IcomError(IcomProblem.BUSY, 503, 60.0)]

    async def get(path, *, first=False):
        if path == HARDWARE_PATH and busy:
            raise busy.pop()
        return await real_get(path, first=first)

    src.client.get = get
    with pytest.raises(ConfigurationError) as first:
        await local_identity._compare_icom_systems(src, Cloud(), "000123")
    assert str(first.value) == "cloud_local_first_local_busy"
    # The run loop begins the pause the busy answer asked for.
    await until(hass, lambda: src.pause_reason == "rate_limited")
    assert src.write_block() == "paused" and src.pause_remaining() > 50
    with pytest.raises(ConfigurationError) as second:
        await local_identity._compare_icom_systems(src, Cloud(), "000123")
    assert str(second.value) == "cloud_local_first_local_busy"
    assert second.value.reason == "local_access_paused"


# ------------------------------------------------- I194: trace and late reads


async def test_a_local_change_leaves_its_requests_in_the_trace(hass, gateway, ready):
    """I194-13: the local way traces the reads before the change, its request
    and the read-backs with the gateway's answer, like the cloud way; an
    unconfirmed change keeps its last reading shown, awaiting confirmation."""
    coordinator, cloud = plant(hass, ready, gateway)
    await coordinator.async_write_control(
        LEVEL, 63, policy(resource_of(gateway, LEVEL))
    )
    trace = coordinator.write_traces.as_dict()["recent"][-1]
    assert (trace["route"], trace["result"], trace["sent"]) == (
        "local",
        "confirmed",
        True,
    )
    assert trace["requests"] == len(trace["steps"]) >= 3
    assert trace["writes"] == 1 and trace["read_backs"] >= 1
    phases = [(step["method"], step["phase"]) for step in trace["steps"]]
    assert phases[0] == ("GET", "check")
    assert ("POST", "send") in phases and phases[-1] == ("GET", "read_back")
    sent = next(step for step in trace["steps"] if step["phase"] == "send")
    assert (sent["status"], sent["outcome"]) == (200, "success")
    assert set(sent) == {
        "type",
        "method",
        "path",
        "status",
        "outcome",
        "ms",
        "attempt",
        "phase",
    }

    # Not taken over: four read-backs, then the reading stays shown.
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            LEVEL, 62, policy(resource_of(gateway, LEVEL))
        )
    trace = coordinator.write_traces.as_dict()["recent"][-1]
    assert trace["result"] != "confirmed" and trace["read_backs"] == 4
    assert all(step["outcome"] == "success" for step in trace["steps"])
    assert coordinator.awaiting(LEVEL)
    shown = held_snapshot(coordinator, LEVEL, awaiting=True)
    assert shown is not None and shown.available and shown.resource.value == 63
    assert not coordinator.data[LEVEL].available

    # A server error of the request: its status and outcome are traced.
    gateway.ignore_writes = False
    gateway.write_status = 500
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            LEVEL, 61, policy(resource_of(gateway, LEVEL))
        )
    trace = coordinator.write_traces.as_dict()["recent"][-1]
    sent = next(step for step in trace["steps"] if step["phase"] == "send")
    assert (sent["status"], sent["outcome"]) == (500, "unexpected_http_status")
    assert cloud.sent == []
    await coordinator.async_shutdown()
