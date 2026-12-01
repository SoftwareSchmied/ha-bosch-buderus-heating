"""X115: a trace of every write transaction for the diagnostics.

Each change leaves one entry with its kind, its masked path and way, the
requests it sent with the answer of each, its read-backs and how it ended;
never a value, a gateway or another identifier.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.pointt import (
    PointTClient,
    ResourceNotFound,
    WriteRefused,
    WriteValidationError,
    transport,
)
from custom_components.bosch_buderus_heating.write_trace import (
    KIND_OPERATION,
    KIND_READ_LIVE,
    KIND_SETTING,
    RECENT_WRITE_TRACES,
    WriteTraces,
    trace_result,
)
from custom_components.bosch_buderus_heating.writes import (
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    WriteBusy,
    WriteDeadlineExceeded,
    WriteService,
)
from tests.test_heating_controls import TARGET, setup
from tests.test_pointt_transport_and_client import serve
from tests.test_write_guards import Cloud

pytestmark = pytest.mark.usefixtures("socket_enabled")

PATH = "/heatingCircuits/hc1/operationMode"
GATEWAY = "private-gateway-7"


def _mode(value: str) -> dict[str, object]:
    return {
        "id": PATH,
        "value": value,
        "type": "stringValue",
        "writeable": 1,
        "allowedValues": ["manual", "auto"],
    }


async def test_a_change_traces_its_requests_answers_and_read_backs(hass) -> None:
    _, coordinator, _ = setup(hass)
    mode = "manual"
    gets = 0

    async def handler(request: web.Request) -> web.Response:
        nonlocal mode, gets
        if request.method == "PUT":
            mode = (await request.json())["value"]
            return web.Response(status=204)
        gets += 1
        # The first read-back still shows the old value.
        return web.json_response(_mode("manual" if gets <= 2 else mode))

    routes = [
        (method, "/gateways/{id}/resource" + PATH, handler) for method in ("PUT", "GET")
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        async with coordinator._write_transaction(kind=KIND_SETTING, path=PATH):
            current = await client.get_resource(GATEWAY, PATH)
            await WriteService(client, sleep=AsyncMock()).async_write_enum(
                GATEWAY, current, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
            )
        # A request after the transaction belongs to no trace.
        await client.get_resource(GATEWAY, PATH)

    report = coordinator.write_traces.as_dict()
    assert report["total"] == 1
    (trace,) = report["recent"]
    steps = trace.pop("steps")
    assert isinstance(trace.pop("started"), str)
    assert isinstance(trace.pop("seconds"), float)
    assert trace == {
        "kind": "setting",
        "path": PATH,
        "route": "cloud",
        "sent": True,
        "requests": 4,
        "writes": 1,
        "read_backs": 2,
        "steps_dropped": 0,
        "result": "confirmed",
        "error": None,
    }
    assert [
        (step["phase"], step["type"], step["method"], step["status"], step["outcome"])
        for step in steps
    ] == [
        ("check", "read", "GET", 200, "success"),
        ("send", "write", "PUT", 204, "success"),
        ("read_back", "read", "GET", 200, "success"),
        ("read_back", "read", "GET", 200, "success"),
    ]
    assert {step["path"] for step in steps} == {PATH}
    assert all(isinstance(step["ms"], int) and step["attempt"] == 1 for step in steps)
    rendered = repr(report)
    for private in (GATEWAY, "manual", "auto", url):
        assert private not in rendered


async def test_a_refused_answer_names_its_status(hass) -> None:
    _, coordinator, _ = setup(hass)

    async def refuse(request: web.Request) -> web.Response:
        await request.read()
        return web.Response(status=403)

    async def missing(_request: web.Request) -> web.Response:
        return web.Response(status=404)

    path = "/zones/private-zone/manualTemperatureHeating"
    routes = [
        ("PUT", "/gateways/{id}/resource/{tail:.*}", refuse),
        ("GET", "/gateways/{id}/resource/{tail:.*}", missing),
    ]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        with pytest.raises(WriteRefused):
            async with coordinator._write_transaction(kind=KIND_OPERATION, path=path):
                with pytest.raises(ResourceNotFound):
                    await client.get_resource(GATEWAY, path)
                try:
                    await client.put_resource_value(GATEWAY, path, 21.5)
                except Exception as err:
                    raise WriteRefused(403) from err

    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert trace["path"] == "/zones/{zone}/manualTemperatureHeating"
    assert trace["result"] == "refused"
    assert trace["error"] == "WriteRefused"
    assert [
        (step["phase"], step["status"], step["outcome"], step["path"])
        for step in trace["steps"]
    ] == [
        ("check", 404, "resource_error", "/zones/{zone}/manualTemperatureHeating"),
        ("send", 403, "resource_error", "/zones/{zone}/manualTemperatureHeating"),
    ]
    assert "private-zone" not in repr(trace)
    assert "21.5" not in repr(trace)


async def test_a_change_refused_before_any_request(hass) -> None:
    _, coordinator, _ = setup(hass)
    with pytest.raises(WriteValidationError):
        async with coordinator._write_transaction(kind=KIND_SETTING, path=PATH):
            raise WriteValidationError("Control changed since it was shown")
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert trace["result"] == "not_sent"
    assert trace["error"] == "WriteValidationError"
    assert trace["sent"] is False
    assert trace["requests"] == 0
    assert trace["steps"] == []
    # The text of the error never appears.
    assert "shown" not in repr(trace)


async def test_a_change_that_cannot_start_is_traced_as_busy(hass) -> None:
    _, coordinator, _ = setup(hass)
    with (
        patch.object(
            coordinator._poll_yield, "acquire_for_write", side_effect=TimeoutError
        ),
        pytest.raises(WriteBusy),
    ):
        async with coordinator._write_transaction(kind=KIND_SETTING, path=PATH):
            raise AssertionError("never started")  # pragma: no cover
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert (trace["result"], trace["error"], trace["sent"]) == (
        "busy",
        "WriteBusy",
        False,
    )


async def test_a_change_stopped_at_its_deadline_is_traced(hass) -> None:
    _, coordinator, _ = setup(hass)
    with (
        patch.object(
            coordinator_module,
            "WRITE_TRANSACTION_DEADLINE",
            coordinator_module.timedelta(seconds=0.05),
        ),
        patch.object(coordinator_module, "WRITE_STEP_MARGIN_SECONDS", 0.0),
        patch.object(coordinator, "write_read_back_delays", return_value=(0.0,)),
        pytest.raises(WriteDeadlineExceeded),
    ):
        async with coordinator._write_transaction(
            kind=KIND_SETTING, path=PATH, route="local"
        ) as window:
            window.sent = True
            await asyncio.Event().wait()
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert (trace["result"], trace["route"], trace["sent"]) == (
        "deadline",
        "local",
        True,
    )
    assert not coordinator._update_lock.locked()


async def test_a_cancelled_change_is_traced(hass) -> None:
    _, coordinator, _ = setup(hass)
    started = asyncio.Event()

    async def hold() -> None:
        async with coordinator._write_transaction(kind=KIND_SETTING, path=PATH):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(hold())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert (trace["result"], trace["error"]) == ("cancelled", "CancelledError")


async def test_requests_of_other_tasks_and_outside_a_change_are_not_traced() -> None:
    loop = asyncio.get_running_loop()
    with transport.write_deadline(loop.time() + 10) as scope:
        step = {
            "method": "GET",
            "category": "resource",
            "resource_path": PATH,
            "status": 200,
            "outcome": "success",
            "duration_ms": 1.4,
            "attempt": 1,
            "bulk_size": 0,
        }

        async def elsewhere() -> None:
            # Planned inside the transaction, but not part of it.
            transport._trace_request(**step)

        await asyncio.create_task(elsewhere())
        transport._trace_request(**step)
        transport._trace_request(
            **{**step, "method": "POST", "category": "bulk", "bulk_size": 7}
        )
    transport._trace_request(**step)
    assert scope.steps == [
        {
            "type": "read",
            "method": "GET",
            "path": PATH,
            "status": 200,
            "outcome": "success",
            "ms": 1,
            "attempt": 1,
        },
        {
            "type": "bulk",
            "method": "POST",
            "path": None,
            "status": 200,
            "outcome": "success",
            "ms": 1,
            "attempt": 1,
            "bulk_size": 7,
        },
    ]


async def test_a_long_change_keeps_its_first_requests_and_counts_the_rest() -> None:
    loop = asyncio.get_running_loop()
    with transport.write_deadline(loop.time() + 10) as scope:
        for _ in range(transport.MAX_TRACE_STEPS + 3):
            transport._trace_request(
                method="PUT",
                category="resource",
                resource_path=PATH,
                status=None,
                outcome="timeout",
                duration_ms=-5.0,
                attempt=0,
                bulk_size=0,
            )
    assert len(scope.steps) == transport.MAX_TRACE_STEPS
    assert scope.steps_dropped == 3
    assert scope.steps[0]["ms"] == 0 and scope.steps[0]["attempt"] == 1
    traces = WriteTraces()
    traces.add(
        kind=KIND_SETTING,
        path=PATH,
        route="cloud",
        started=datetime(2026, 12, 1, 8, 0, 0, 123456, tzinfo=UTC),
        seconds=-1.0,
        scope=scope,
        sent=False,
        error=None,
    )
    (trace,) = traces.as_dict()["recent"]
    assert trace["started"] == "2026-12-01T08:00:00+00:00"
    assert trace["seconds"] == 0.0
    assert trace["steps_dropped"] == 3
    assert trace["writes"] == transport.MAX_TRACE_STEPS
    assert trace["read_backs"] == 0
    assert trace["sent"] is True


def test_only_the_last_changes_are_kept_and_the_report_is_a_copy() -> None:
    traces = WriteTraces()
    for _ in range(RECENT_WRITE_TRACES + 2):
        traces.add(
            kind=KIND_READ_LIVE,
            path=None,
            route="cloud",
            started=datetime.now(UTC),
            seconds=0.2,
            scope=None,
            sent=False,
            error=None,
        )
    report = traces.as_dict()
    assert report["total"] == RECENT_WRITE_TRACES + 2
    assert len(report["recent"]) == RECENT_WRITE_TRACES
    assert {item["result"] for item in report["recent"]} == {"read"}
    report["recent"][0]["result"] = "changed"
    assert traces.as_dict()["recent"][0]["result"] == "read"


@pytest.mark.parametrize(
    ("kind", "route", "sent", "error", "expected"),
    [
        (KIND_SETTING, "cloud", True, None, "confirmed"),
        (KIND_SETTING, "local", False, None, "confirmed"),
        (KIND_OPERATION, "cloud", False, None, "nothing_sent"),
        (KIND_READ_LIVE, "cloud", False, None, "read"),
        (KIND_SETTING, "cloud", True, WriteDeadlineExceeded("late"), "deadline"),
        (KIND_SETTING, "cloud", False, WriteBusy("busy"), "busy"),
        (KIND_SETTING, "cloud", True, RuntimeError("x"), "failed"),
    ],
)
def test_result_codes(kind, route, sent, error, expected) -> None:
    assert trace_result(kind, route, sent, error) == expected


async def test_a_climate_change_and_a_live_read_are_traced(hass) -> None:
    _, coordinator, entity = setup(hass)
    cloud = Cloud(coordinator)
    await entity.async_set_temperature(temperature=20.5)
    assert cloud.puts == [(TARGET, 20.5)]
    await coordinator.async_read_live((coordinator.data[TARGET].resource,))
    report = coordinator.write_traces.as_dict()
    assert report["total"] == 2
    setting, live = report["recent"]
    assert (setting["kind"], setting["path"], setting["route"]) == (
        "setting",
        TARGET,
        "cloud",
    )
    assert (setting["result"], setting["sent"], setting["error"]) == (
        "confirmed",
        True,
        None,
    )
    assert (live["kind"], live["path"], live["result"], live["sent"]) == (
        "read_live",
        None,
        "read",
        False,
    )
    assert "20.5" not in repr(report)
