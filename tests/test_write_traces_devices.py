"""P51b (X115): the write traces of wallboxes, air conditioners and the
devices of the additional cloud (Bacon).

Each change leaves one entry like a change of a gateway: its kind, its
masked path, the requests (or messages) it sent with the answer of each, the
read-backs and how it ended; never a value, a serial, an account, a program
or another identifier. Synthetic data only.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from time import monotonic

import aiohttp
import aiomqtt
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.aircon_policies import (
    SETPOINT_POLICY,
    TEMPERATURE_SETPOINT,
)
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.bacon.session import _trace_fields
from custom_components.bosch_buderus_heating.pointt import (
    PointTClient,
    WriteValidationError,
    transport,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    UnexpectedHttpStatus,
    WriteRejected,
)
from custom_components.bosch_buderus_heating.wallbox_control import (
    WallboxCloudDown,
    WallboxModeIncomplete,
    _trace_result,
    async_pause,
    async_set_setting,
    async_start,
)
from custom_components.bosch_buderus_heating.write_trace import WriteTraces
from custom_components.bosch_buderus_heating.writes import WriteBusy
from tests.aircon_helpers import (
    GATEWAY as AC_GATEWAY,
)
from tests.aircon_helpers import (
    make_coordinator,
)
from tests.test_aircon_programs import P1, points, program_coordinator
from tests.test_bacon_session import ShadowService, emit, environment
from tests.test_pointt_transport_and_client import serve
from tests.test_wallbox_controls import GW, settle, sleeper, wallbox

pytestmark = pytest.mark.usefixtures("socket_enabled")

ENTRY_KEYS = {
    "kind",
    "path",
    "route",
    "started",
    "seconds",
    "sent",
    "requests",
    "writes",
    "read_backs",
    "steps",
    "steps_dropped",
    "result",
    "error",
}


def _steps(trace):
    return [
        (step["phase"], step["type"], step["method"], step["path"], step["outcome"])
        for step in trace["steps"]
    ]


# Wallboxes -------------------------------------------------------------------


async def test_a_wallbox_command_traces_its_requests_answers_and_read_back(hass):
    """End to end over HTTP: the reads before, the command and its read-back."""
    coordinator, fake = await wallbox(hass)
    fake.telemetry(wbState="Charging")
    settle(fake)

    async def read(request: web.Request) -> web.Response:
        tail = request.match_info["tail"]
        if tail in ("telemetry", "conf", "info"):
            return web.json_response(await fake.get_wallbox_section(GW, tail))
        return web.json_response(await fake.get_wallbox_leaf(GW, tail))

    async def command(request: web.Request) -> web.Response:
        await fake.post_wallbox_command(
            GW, request.match_info["tail"], await request.json()
        )
        return web.Response(status=204)

    routes = [
        ("GET", "/gateways/{id}/resource/rest/v1/cp0/{tail:.*}", read),
        ("POST", "/gateways/{id}/resource/rest/v1/cp0/cmd/{tail:.*}", command),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        coordinator.client = PointTClient(session, "token", base_url=url)
        await async_pause(coordinator, sleep=sleeper())

    report = coordinator.diagnostics()["write_traces"]
    assert report["total"] == 1
    (trace,) = report["recent"]
    assert set(trace) == ENTRY_KEYS
    assert trace["kind"] == "command"
    assert trace["path"] == "/rest/v1/cp0/cmd/pause"
    assert (trace["result"], trace["error"], trace["sent"]) == ("confirmed", None, True)
    assert (trace["requests"], trace["writes"], trace["read_backs"]) == (4, 1, 1)
    assert _steps(trace) == [
        ("check", "read", "GET", "/rest/v1/cp0/telemetry", "success"),
        ("check", "read", "GET", "/rest/v1/cp0/conf", "success"),
        ("send", "write", "POST", "/rest/v1/cp0/cmd/pause", "success"),
        ("read_back", "read", "GET", "/rest/v1/cp0/telemetry", "success"),
    ]
    assert [step["status"] for step in trace["steps"]] == [200, 200, 204, 200]
    rendered = repr(report)
    for private in (GW, url, "Charging", "SuspendedEVSE"):
        assert private not in rendered


async def test_wallbox_traces_name_the_outcome(hass):
    coordinator, fake = await wallbox(hass)
    # Already set: nothing is sent.
    await async_set_setting(
        coordinator,
        "locked",
        coordinator.leaves["conf/locked"].value == "on",
        sleep=sleeper(),
    )
    # The wallbox refuses the command (HTTP 409).
    fake.errors["POST start"] = UnexpectedHttpStatus(409)
    with pytest.raises(WriteRejected):
        await async_start(coordinator, sleep=sleeper())
    # The cloud cannot take a command: refused before any request.
    fake.backoff.remaining = 300
    with pytest.raises(WallboxCloudDown):
        await async_start(coordinator, sleep=sleeper())
    traces = coordinator.write_traces.as_dict()["recent"]
    assert [(t["kind"], t["path"], t["result"], t["error"]) for t in traces] == [
        ("setting", "/rest/v1/cp0/conf/locked", "nothing_sent", None),
        ("command", "/rest/v1/cp0/cmd/start", "refused", "WriteRejected"),
        ("command", "/rest/v1/cp0/cmd/start", "not_sent", "WallboxCloudDown"),
    ]
    assert [t["sent"] for t in traces] == [False, True, False]


@pytest.mark.parametrize(
    ("error", "sent", "expected"),
    [
        (None, True, "confirmed"),
        (None, False, "nothing_sent"),
        (WallboxModeIncomplete("x"), True, "incomplete"),
        (UnexpectedHttpStatus(409), True, "failed"),
        (WriteBusy("x"), False, "busy"),
        (asyncio.CancelledError(), True, "cancelled"),
    ],
)
def test_wallbox_result_codes(error, sent, expected) -> None:
    assert _trace_result(sent, error) == expected


# Air conditioners of the PointT cloud -----------------------------------------


def _traced(unit) -> None:
    """Let the fake unit's requests reach the trace like the transport's."""

    def wrap(name: str, method: str, category: str, status: int) -> None:
        inner = getattr(unit, name)

        async def call(gateway_id, path_or_paths, *args, **kwargs):
            started = monotonic()
            bulk = category == "bulk"
            try:
                return await inner(gateway_id, path_or_paths, *args, **kwargs)
            finally:
                transport._trace_request(
                    method=method,
                    category=category,
                    resource_path=None if bulk else path_or_paths,
                    status=status,
                    outcome="success",
                    duration_ms=(monotonic() - started) * 1000,
                    attempt=1,
                    bulk_size=len(path_or_paths) if bulk else 0,
                )

        setattr(unit, name, call)

    wrap("get_resources_bulk", "POST", "bulk", 200)
    wrap("get_resource", "GET", "single", 200)
    wrap("put_resource_value", "PUT", "single", 204)
    if hasattr(unit, "put_resource_object"):
        wrap("put_resource_object", "PUT", "single", 204)


async def test_an_air_conditioner_setpoint_is_traced(hass):
    coordinator, unit, _ = await make_coordinator(hass)
    _traced(unit)
    await coordinator.async_write(TEMPERATURE_SETPOINT, 24, SETPOINT_POLICY)
    with pytest.raises(WriteValidationError):
        await coordinator.async_write(TEMPERATURE_SETPOINT, 41, SETPOINT_POLICY)
    report = coordinator.diagnostics()["write_traces"]
    first, refused = report["recent"]
    assert set(first) == ENTRY_KEYS
    assert (first["kind"], first["path"], first["result"]) == (
        "setting",
        TEMPERATURE_SETPOINT,
        "confirmed",
    )
    assert [step[:3] for step in _steps(first)] == [
        ("check", "bulk", "POST"),
        ("send", "write", "PUT"),
        ("read_back", "read", "GET"),
    ]
    assert (refused["result"], refused["error"], refused["writes"]) == (
        "not_sent",
        "WriteValidationError",
        0,
    )
    for private in (AC_GATEWAY, "24.0"):
        assert private not in repr(report)


async def test_an_air_conditioner_program_is_traced_without_its_number(hass):
    coordinator, unit, _ = await program_coordinator(hass)
    _traced(unit)
    await coordinator.async_write_switch_program(
        coordinator.resource(P1), points(("Mo", 420, "cool 23.5 high"))
    )
    report = coordinator.diagnostics()
    (trace,) = report["write_traces"]["recent"]
    assert trace["kind"] == "switch_program"
    assert trace["path"] == "/airConditioning/switchPrograms/{program}"
    assert trace["result"] == "confirmed"
    assert {step["path"] for step in trace["steps"]} == {
        None,
        "/airConditioning/switchPrograms/{program}",
    }
    assert "program1" not in json.dumps(report)


# Devices of the additional cloud (Bacon) ---------------------------------------


async def test_a_bacon_command_traces_its_messages_and_the_units_report():
    account = environment()
    account.devices["serial-A"].model = "cl_7000i"
    ShadowService(account, {"mode": "cool"}, bool)
    await account.write_state("serial-A", {"mode": "heat"}, lambda d, v: True)
    report = account.diagnostics()["write_traces"]
    (trace,) = report["recent"]
    assert set(trace) == ENTRY_KEYS | {"device", "fields", "reason"}
    assert (trace["device"], trace["fields"], trace["reason"]) == (
        "air_conditioner",
        ["mode"],
        None,
    )
    assert (trace["kind"], trace["path"], trace["route"]) == ("setting", None, "cloud")
    assert (trace["result"], trace["sent"]) == ("confirmed", True)
    assert _steps(trace) == [
        ("check", "read", "PUBLISH", "shadows/state/get", "success"),
        ("send", "write", "PUBLISH", "shadows/state/update", "success"),
        ("read_back", "read", "REPORT", "shadows/state", "success"),
    ]
    assert all(step["status"] is None for step in trace["steps"])
    rendered = json.dumps(report)
    for private in ("serial-A", "account-A", "heat", "cool", "cl_7000i"):
        assert private not in rendered


async def test_an_unconfirmed_bacon_command_traces_its_withdrawal_and_read():
    account = environment()
    ShadowService(account, {"mode": "off"}, lambda key: False)
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    (trace,) = account.write_traces.as_dict()["recent"]
    assert (trace["result"], trace["reason"], trace["error"], trace["device"]) == (
        "not_confirmed",
        "command_unconfirmed",
        "BaconError",
        "other",
    )
    assert _steps(trace) == [
        ("check", "read", "PUBLISH", "shadows/state/get", "success"),
        ("send", "write", "PUBLISH", "shadows/state/update", "success"),
        ("read_back", "read", "REPORT", "shadows/state", "timeout"),
        ("withdraw", "withdraw", "PUBLISH", "shadows/state/update", "success"),
        ("read_back", "read", "PUBLISH", "shadows/state/get", "sent"),
    ]
    assert (trace["writes"], trace["read_backs"]) == (1, 2)


@pytest.mark.parametrize(
    ("case", "result", "report_outcome"),
    [
        ("rejected", "not_confirmed", "rejected"),
        ("offline", "not_confirmed", "unavailable"),
        ("lost_puback", "confirmed", "success"),
    ],
)
async def test_bacon_report_outcomes(case, result, report_outcome):
    account = environment()
    shadow = ShadowService(account, {"mode": "off"}, bool)
    serve_shadow = shadow.publish

    async def publish(name, payload, **kwargs):
        if not name.endswith("/update"):
            await serve_shadow(name, payload, **kwargs)
        elif case == "rejected":
            emit(account, "shadows/state/update/rejected", {"code": 400})
        elif case == "offline":
            emit(account, "topics/info", {"online": False, "timestamp": 2})
        else:
            await serve_shadow(name, payload, **kwargs)
            raise aiomqtt.MqttError("PUBACK lost")

    account._mqtt.publish.side_effect = publish
    if result == "confirmed":
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    else:
        with pytest.raises(BaconError):
            await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    (trace,) = account.write_traces.as_dict()["recent"]
    assert trace["result"] == result
    send, report = trace["steps"][1:3]
    assert send["outcome"] == ("no_ack" if case == "lost_puback" else "success")
    assert (report["method"], report["outcome"]) == ("REPORT", report_outcome)


async def test_a_bacon_command_stopped_before_sending_is_not_sent():
    """P61 K3: a check before the message reaches the connection ends the
    command (its source stopped): the trace says ``not_sent``, not
    ``not_confirmed``."""
    account = environment()
    shadow = ShadowService(account, {"mode": "off"}, bool)
    publish = account._publish

    async def stopped(serial, suffix, payload):
        if suffix == "shadows/state/update":
            raise BaconError("source_stopped")
        await publish(serial, suffix, payload)

    account._publish = stopped
    with pytest.raises(BaconError, match="command_unconfirmed"):
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: True)
    (trace,) = account.write_traces.as_dict()["recent"]
    assert (trace["sent"], trace["result"]) == (False, "not_sent")
    assert shadow.updates == []


async def test_bacon_commands_that_send_nothing_are_traced():
    account = environment()
    shadow = ShadowService(account, {"mode": "off", "fanSpeed": "low"}, bool)
    # The unit shows the value already.
    await account.write_state("serial-A", {"mode": "off"}, lambda d, v: True)
    # An open request of another source of the same field: busy.
    shadow.desired = {"fanSpeed": "high"}
    with pytest.raises(BaconError, match="busy"):
        await account.write_state("serial-A", {"fanSpeed": "auto"}, lambda d, v: True)
    # Not supported by the device.
    with pytest.raises(BaconError, match="unsupported_command"):
        await account.write_state("serial-A", {"mode": "on"}, lambda d, v: False)
    traces = account.write_traces.as_dict()["recent"]
    assert [(t["result"], t["reason"], t["sent"]) for t in traces] == [
        ("nothing_sent", None, False),
        ("busy", "busy", False),
        ("not_sent", "unsupported_command", False),
    ]
    assert all(_steps(t) == [_steps(traces[0])[0]] for t in traces)
    assert shadow.updates == []


async def test_a_cancelled_bacon_command_and_a_trigger_are_traced():
    account = environment()
    shadow = ShadowService(account, {"filterReset": False}, lambda key: False)
    sent = asyncio.Event()
    serve_shadow = shadow.publish

    async def publish(name, payload, **kwargs):
        await serve_shadow(name, payload, **kwargs)
        if name.endswith("/update"):
            sent.set()

    account._mqtt.publish.side_effect = publish
    command = asyncio.create_task(
        account.write_state(
            "serial-A", {"filterReset": True}, lambda d, v: True, trigger=True
        )
    )
    await sent.wait()
    command.cancel()
    with pytest.raises(asyncio.CancelledError):
        await command
    (trace,) = account.write_traces.as_dict()["recent"]
    assert (trace["kind"], trace["result"], trace["error"]) == (
        "command",
        "cancelled",
        "CancelledError",
    )
    assert _steps(trace)[-1] == (
        "read_back",
        "read",
        "REPORT",
        "shadows/state",
        "cancelled",
    )


async def test_a_stop_withdrawal_and_plain_reads_stay_out_of_the_trace():
    """Messages of other tasks (a stop, a periodic read) belong to no trace."""
    account = environment()
    shadow = ShadowService(account, {"mode": "cool"}, lambda key: False)
    sent = asyncio.Event()
    serve_shadow = shadow.publish

    async def publish(name, payload, **kwargs):
        await serve_shadow(name, payload, **kwargs)
        if name.endswith("/update"):
            sent.set()

    account._mqtt.publish.side_effect = publish
    command = asyncio.create_task(
        account.write_state("serial-A", {"mode": "heat"}, lambda d, v: True)
    )
    await sent.wait()
    # A read of the same device by another task while the command waits.
    await account.read_state("serial-A")
    await account.withdraw_open()
    assert shadow.updates == [{"mode": "heat"}, {"mode": None}]
    with pytest.raises(BaconError):
        await command
    (trace,) = account.write_traces.as_dict()["recent"]
    # Neither the stop's withdrawal nor the other read is part of the
    # command; its own clarifying read is.
    assert _steps(trace) == [
        ("check", "read", "PUBLISH", "shadows/state/get", "success"),
        ("send", "write", "PUBLISH", "shadows/state/update", "success"),
        ("read_back", "read", "REPORT", "shadows/state", "timeout"),
        ("read_back", "read", "PUBLISH", "shadows/state/get", "sent"),
    ]


def test_bacon_field_names_only_in_their_form() -> None:
    assert _trace_fields({"mode": 1, "ecoEnabled": True}) == ["ecoEnabled", "mode"]
    assert _trace_fields({"privat name@x": 1, "a/b": 2}) == ["other"]
    assert _trace_fields([]) == []
    assert len(_trace_fields({f"f{i}": i for i in range(30)})) == 10


def test_extra_codes_and_lists_are_copied() -> None:
    traces = WriteTraces()
    traces.add(
        kind="setting",
        path=None,
        route="cloud",
        started=datetime(2026, 1, 1, tzinfo=UTC),
        seconds=-1,
        scope=None,
        sent=False,
        error=None,
        steps=[{"type": "withdraw", "phase": "withdraw"}],
        steps_dropped=-3,
        extra={"fields": ["mode"]},
    )
    report = traces.as_dict()
    (trace,) = report["recent"]
    trace["fields"].append("x")
    trace["steps"][0]["phase"] = "x"
    (again,) = traces.as_dict()["recent"]
    assert again["fields"] == ["mode"]
    assert again["steps"] == [{"type": "withdraw", "phase": "withdraw"}]
    assert (again["steps_dropped"], again["seconds"], again["writes"]) == (0, 0.0, 0)
