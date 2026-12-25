"""X143 option A (#155): the direct reads of a few known signals when the
cloud refuses the signal list, for the diagnostics.

(a) The reader (``cloud_signals``) with simulated cloud answers: one bulk
request of at most eight known signals in the cycle after a refused list, then
only with the next list; refused signals not asked again before that; a rate
limit, a server error and a timeout as for the list; values only of the short
list.
(b) A K40 behind the cloud: two heating circuits, a local access of the gateway
and an iCom gateway, the pauses of the cloud access and a restart.

Values are those of the K40 capture; no identifiers.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import replace
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import cloud_signals as signals
from custom_components.bosch_buderus_heating.capabilities import ViewSource
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RateLimited,
    RequestTimeout,
    ServiceUnavailable,
    SourceStopped,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_x40_golden import k40_tree, managed_entry, source_of
from tests.test_x132_second_circuit import GATEWAY, WireCloud, two_circuits
from tests.test_x143_cloud_signals import TREE, FakeClient

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

HC1 = tuple(
    signals.SIGNALS_PATH + "/" + name.format(n=1) for name in signals.PROBE_NAMES
)
HC1_VALUES = {
    "/signals/SC.HC1.FlowTempSetp": 23,
    "/signals/SRC.HC1.FlowCtrl.ReqFlowTemp": 23,
    "/signals/SC.HC1.RTSD.CurrentRoomTempSetp": 18.5,
    "/signals/SC.HC1.RTSD.PreventionEcoModeActive": "false",
}
# The capture without its list: the cloud refuses it.
SIGNALS = {path: item for path, item in TREE.items() if path != "/signals"}


async def _run(reader, client, now, limits, circuits=(1,)) -> None:
    await reader.async_refresh(
        client,
        "gateway-one",
        now,
        limits.append,
        probe_circuits=None if circuits is None else lambda: circuits,
    )


def _probe(reader, now: float = 0.0) -> dict[str, object]:
    return reader.diagnostics(now)["direct_probe"]


def _values(probe) -> dict[str, object]:
    return {item["path"]: item["value"] for item in probe["signals"] if "value" in item}


async def _refused(status: int = 403, circuits=(1,)):
    """A reader whose list was just refused, at ``START_DELAY``."""
    client, reader, limits = FakeClient(TREE), signals.CloudSignals(), []
    client.status["/signals"] = status
    await _run(reader, client, 0.0, limits, circuits)
    await _run(reader, client, signals.START_DELAY, limits, circuits)
    assert client.calls == [(("/signals",), "signals")]
    return client, reader, limits, signals.START_DELAY


def test_the_names_of_a_probe_by_priority_and_at_most_eight() -> None:
    assert signals.probe_names([1]) == (
        "SC.HC1.FlowTempSetp",
        "SRC.HC1.FlowCtrl.ReqFlowTemp",
        "SC.HC1.RTSD.CurrentRoomTempSetp",
        "SC.HC1.RTSD.PreventionEcoModeActive",
    )
    assert signals.probe_names([2, 1, 2]) == (
        "SC.HC1.FlowTempSetp",
        "SC.HC2.FlowTempSetp",
        "SRC.HC1.FlowCtrl.ReqFlowTemp",
        "SRC.HC2.FlowCtrl.ReqFlowTemp",
        "SC.HC1.RTSD.CurrentRoomTempSetp",
        "SC.HC2.RTSD.CurrentRoomTempSetp",
        "SC.HC1.RTSD.PreventionEcoModeActive",
        "SC.HC2.RTSD.PreventionEcoModeActive",
    )
    three = signals.probe_names([3, 1, 2])
    assert len(three) == signals.MAX_PROBE_PATHS == 8
    assert three[:3] == (
        "SC.HC1.FlowTempSetp",
        "SC.HC2.FlowTempSetp",
        "SC.HC3.FlowTempSetp",
    )
    assert three[6:] == (
        "SC.HC1.RTSD.CurrentRoomTempSetp",
        "SC.HC2.RTSD.CurrentRoomTempSetp",
    )
    assert signals.probe_names([]) == signals.probe_names([0, 100, -1]) == ()
    # Every probed signal is one of the short list whose values are shown.
    for number in (1, 9, 10, 99):
        for name in signals.PROBE_NAMES:
            assert signals.VALUE_SIGNALS.fullmatch(name.format(n=number))


@pytest.mark.parametrize("status", [403, 404, 405])
async def test_a_refused_list_brings_one_probe_in_the_next_cycle(status: int) -> None:
    client, reader, limits, now = await _refused(status)
    assert reader.diagnostics(now)["outcome"] == "refused"
    assert _probe(reader, now)["pending"] is True
    now += 60
    await _run(reader, client, now, limits)
    assert client.calls[1:] == [(HC1, "signals")]
    probe = _probe(reader, now)
    assert probe["outcome"] == "ok" and probe["status"] is None
    assert (probe["attempts"], probe["read_age_seconds"], probe["pending"]) == (
        1,
        0,
        False,
    )
    assert probe["signals"][0] == {
        "path": "/signals/SC.HC1.FlowTempSetp",
        "status": 200,
        "type": "integerValue",
        "unit": "C",
        "value": 23,
    }
    assert [item["path"] for item in probe["signals"]] == list(HC1)
    assert _values(probe) == HC1_VALUES
    assert limits == []
    # Nothing more until the next list, a day after the refused one.
    listed_at = signals.START_DELAY
    while now < listed_at + signals.DAY_SECONDS - 600:
        now += 600
        await _run(reader, client, now, limits)
    assert len(client.calls) == 2
    await _run(reader, client, listed_at + signals.DAY_SECONDS, limits)
    assert client.calls[-1] == (("/signals",), "signals")
    await _run(reader, client, listed_at + signals.DAY_SECONDS + 60, limits)
    assert client.calls[-1] == (HC1, "signals") and len(client.calls) == 4
    assert _probe(reader)["attempts"] == 2


@pytest.mark.parametrize("circuits", [None, ()])
async def test_no_probe_without_heating_circuits(circuits) -> None:
    client, reader, limits, now = await _refused(403, circuits)
    for _ in range(30):
        now += 600
        await _run(reader, client, now, limits, circuits)
    assert len(client.calls) == 1
    assert _probe(reader, now) == {
        "outcome": None,
        "status": None,
        "attempts": 0,
        "read_age_seconds": None,
        "pending": False,
        "signals": [],
    }


async def test_two_circuits_answered_and_refused_signals() -> None:
    """HC2 is not in the capture: its signals answer 404, HC1 its values."""
    client, reader, limits, now = await _refused(403, (1, 2))
    await _run(reader, client, now + 60, limits, (1, 2))
    (paths, _kind) = client.calls[1]
    assert len(paths) == 8 and paths[:2] == (
        "/signals/SC.HC1.FlowTempSetp",
        "/signals/SC.HC2.FlowTempSetp",
    )
    probe = _probe(reader, now + 60)
    assert probe["outcome"] == "ok"
    assert _values(probe) == HC1_VALUES
    for item in probe["signals"]:
        if ".HC2." in item["path"]:
            assert item == {"path": item["path"], "status": 404}


async def test_all_signals_refused_are_not_asked_before_the_next_day() -> None:
    client, reader, limits, now = await _refused(404)
    for path in HC1:
        client.status[path] = 403
    now += 60
    await _run(reader, client, now, limits)
    probe = _probe(reader, now)
    assert (probe["outcome"], probe["status"], probe["pending"]) == (
        "refused",
        None,
        False,
    )
    assert probe["signals"] == [{"path": path, "status": 403} for path in HC1]
    for _ in range(23):
        now += 3600
        await _run(reader, client, now, limits)
    assert sum(HC1[0] in paths for paths, _ in client.calls) == 1
    await _run(reader, client, signals.START_DELAY + signals.DAY_SECONDS, limits)
    await _run(reader, client, signals.START_DELAY + signals.DAY_SECONDS + 1, limits)
    assert sum(HC1[0] in paths for paths, _ in client.calls) == 2
    assert limits == []


def _all_items(status: int):
    def apply(client: FakeClient) -> None:
        for path in HC1:
            client.status[path] = status

    return apply


def _mixed(client: FakeClient) -> None:
    # A refused signal and failed ones: no answer, so like a failed request.
    client.status.update(dict.fromkeys(HC1, 500))
    client.status[HC1[0]] = 403


def _error(error: Exception):
    def apply(client: FakeClient) -> None:
        client.error = error

    return apply


@pytest.mark.parametrize(
    ("failure", "outcome", "status"),
    [
        (_error(ServiceUnavailable(503)), "server_error", 503),
        (_error(RequestTimeout("slow")), "no_answer", None),
        (_all_items(500), "server_error", 500),
        (_mixed, "server_error", 500),
    ],
)
async def test_a_failed_probe_retries_hourly_then_waits_for_the_list(
    failure, outcome: str, status: int | None
) -> None:
    client, reader, limits, now = await _refused()
    failure(client)
    now += 60
    for attempt in range(1, signals.MAX_FAILURES + 1):
        await _run(reader, client, now, limits)
        probe = _probe(reader, now)
        assert (probe["outcome"], probe["status"], probe["attempts"]) == (
            outcome,
            status,
            attempt,
        )
        assert probe["signals"] == [] and probe["read_age_seconds"] is None
        assert probe["pending"] is (attempt < signals.MAX_FAILURES)
        await _run(reader, client, now + signals.RETRY_SECONDS - 1, limits)
        assert len(client.calls) == 1 + attempt
        now += signals.RETRY_SECONDS
    # After three failures: nothing until the next list.
    await _run(reader, client, now + 3600, limits)
    assert len(client.calls) == 1 + signals.MAX_FAILURES
    assert reader.diagnostics(now)["outcome"] == "refused" and limits == []
    client.error = None
    client.status = {"/signals": 403}
    day = signals.START_DELAY + signals.DAY_SECONDS
    await _run(reader, client, day, limits)
    await _run(reader, client, day + 60, limits)
    assert client.calls[-1] == (HC1, "signals")
    assert _probe(reader, day + 60)["outcome"] == "ok"


async def test_a_rate_limit_pauses_and_the_probe_follows_after_it() -> None:
    client, reader, limits, now = await _refused()
    client.error = RateLimited(retry_after=120)
    await _run(reader, client, now + 60, limits)
    assert limits == [client.error]
    assert _probe(reader)["pending"] is True and _probe(reader)["outcome"] is None
    client.error = None
    client.status[HC1[2]] = 429
    await _run(reader, client, now + 300, limits)
    assert len(limits) == 2 and isinstance(limits[1], RateLimited)
    assert _probe(reader)["signals"] == [] and _probe(reader)["pending"] is True
    client.error = SourceStopped()
    await _run(reader, client, now + 600, limits)
    assert len(limits) == 2 and _probe(reader)["pending"] is True
    client.error = None
    del client.status[HC1[2]]
    await _run(reader, client, now + 900, limits)
    probe = _probe(reader, now + 900)
    assert probe["outcome"] == "ok" and probe["attempts"] == 4
    assert _values(probe) == HC1_VALUES
    assert [paths for paths, _ in client.calls[1:]] == [HC1] * 4


async def test_a_list_answered_later_brings_no_probe() -> None:
    client, reader, limits, now = await _refused()
    await _run(reader, client, now + 60, limits)
    assert len(client.calls) == 2
    del client.status["/signals"]
    day = now + signals.DAY_SECONDS
    await _run(reader, client, day, limits)
    while reader.diagnostics(day)["running"]:
        day += 60
        await _run(reader, client, day, limits)
    assert reader.diagnostics(day)["outcome"] == "ok"
    assert sum(paths == HC1 for paths, _ in client.calls) == 1
    assert _probe(reader, day)["pending"] is False
    # A probe still due when the list answers is dropped with it.
    reader = signals.CloudSignals()
    reader._listed(BatchItemResult("gateway-one", "/signals", 403), 0.0, lambda: (1,))
    assert _probe(reader)["pending"] is True
    reader._listed(
        BatchItemResult("gateway-one", "/signals", 200, resource=TREE["/signals"]),
        1.0,
        lambda: (1,),
    )
    assert _probe(reader)["pending"] is False


def _reading(path: str, value: object, **extra: object) -> Resource:
    return parse_resource({"id": path, "type": "stringValue", "value": value, **extra})


async def test_values_only_as_the_short_list_allows() -> None:
    tree = dict(TREE)
    tree[HC1[0]] = _reading(HC1[0], "ABC-123-serial", unitOfMeasure="u" * 20)
    tree[HC1[1]] = _reading(HC1[1], "on", allowedValues=["on", "off"])
    tree[HC1[2]] = _reading(HC1[2], "x" * 40, allowedValues=["x" * 40])
    tree[HC1[3]] = _reading(HC1[3], "true")
    client, reader, limits = FakeClient(tree), signals.CloudSignals(), []
    client.status["/signals"] = 403
    await _run(reader, client, 0.0, limits)
    await _run(reader, client, signals.START_DELAY, limits)
    await _run(reader, client, signals.START_DELAY + 1, limits)
    probe = _probe(reader, signals.START_DELAY + 1)
    shown = {item["path"]: item for item in probe["signals"]}
    assert shown[HC1[0]] == {
        "path": HC1[0],
        "status": 200,
        "type": "stringValue",
        "unit": None,
    }
    assert shown[HC1[1]]["value"] == "on"
    assert "value" not in shown[HC1[2]]
    assert shown[HC1[3]]["value"] == "true"
    assert set(probe) == {
        "outcome",
        "status",
        "attempts",
        "read_age_seconds",
        "pending",
        "signals",
    }
    for item in probe["signals"]:
        assert set(item) <= {"path", "status", "type", "unit", "value"}
    text = json.dumps(probe)
    assert "gateway-one" not in text and "ABC-123" not in text


# ------------------------------------------------------------ coordinator


def _probe_requests(cloud: WireCloud) -> list[tuple[str, ...]]:
    return [
        paths
        for paths in cloud.requests
        if any(path.startswith("/signals/") for path in paths)
    ]


async def _cycles(hass: HomeAssistant, entry, clock: Clock, count: int) -> None:
    for _ in range(count):
        clock.now += signals.START_DELAY
        await source_of(entry).async_refresh()
        await hass.async_block_till_done()


async def test_a_k40_with_two_circuits_probes_once_and_creates_no_entity(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud({**two_circuits(16.0, 22.0), **SIGNALS})
    cloud.down["/signals"] = 403
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        before = {
            item.unique_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        assert source_of(entry)._signal_probe_circuits() == (1, 2)
        await _cycles(hass, entry, clock, 8)
        assert cloud.requested("/signals") == 1
        # One request of the eight signals, alone, in order.
        expected = tuple("/signals/" + name for name in signals.probe_names((1, 2)))
        assert _probe_requests(cloud) == [expected]
        for paths in cloud.requests:
            signal_paths = [path for path in paths if path.startswith("/signals")]
            assert not signal_paths or len(signal_paths) == len(paths)
        report = await async_get_config_entry_diagnostics(hass, entry)
        (gateway,) = report["gateways"]
        shown = gateway["cloud_signals"]
        assert (shown["outcome"], shown["status"]) == ("refused", 403)
        probe = shown["direct_probe"]
        assert probe["outcome"] == "ok" and probe["attempts"] == 1
        assert _values(probe) == HC1_VALUES
        assert [item["status"] for item in probe["signals"]] == [200, 404] * 4
        after = {
            item.unique_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        assert after == before
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_a_local_access_or_an_icom_gateway_sends_no_probe(
    hass: HomeAssistant,
) -> None:
    icom = Gateway("gateway-one", device_type="icom")
    for gateway, local in ((GATEWAY, True), (icom, False)):
        cloud = WireCloud({**k40_tree(), **SIGNALS})
        cloud.down["/signals"] = 403
        clock = Clock()
        entry = managed_entry(hass, gateway)
        with ExitStack() as stack:
            stack.enter_context(cloud_patches(cloud, clock, gateway))
            assert await hass.config_entries.async_setup(entry.entry_id)
            await wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            coordinator = source_of(entry)
            selection = coordinator.local_selection
            if local:
                coordinator.local_selection = SimpleNamespace(has_local_access=True)
                assert coordinator._signal_probe_circuits() == ()
            for _ in range(6):
                clock.now += signals.START_DELAY
                await coordinator._async_read_cloud_signals()
            coordinator.local_selection = selection
            assert cloud.requested("/signals") == (1 if local else 0)
            assert _probe_requests(cloud) == []
            report = await async_get_config_entry_diagnostics(hass, entry)
            (shown,) = report["gateways"]
            if local:
                assert shown["cloud_signals"]["direct_probe"]["attempts"] == 0
            else:
                assert "cloud_signals" not in shown
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


async def test_the_probe_waits_for_the_pauses_and_starts_one_itself(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud({**k40_tree(), **SIGNALS})
    cloud.down["/signals"] = 403
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        await coordinator._async_read_cloud_signals()
        clock.now += signals.START_DELAY
        await coordinator._async_read_cloud_signals()
        assert cloud.requested("/signals") == 1
        assert coordinator.cloud_signals.probe_diagnostics(clock.now)["pending"]
        clock.now += 60
        for pause in ("_cloud_backoff_until", "_circuit_open_until"):
            setattr(coordinator, pause, clock.now + 60)
            await coordinator._async_read_cloud_signals()
            setattr(coordinator, pause, 0.0)
        coordinator.view_capabilities = replace(
            coordinator.view_capabilities, source=ViewSource.LOCAL_READINGS
        )
        await coordinator._async_read_cloud_signals()
        coordinator.view_capabilities = replace(
            coordinator.view_capabilities, source=ViewSource.CLOUD
        )
        assert _probe_requests(cloud) == []
        # A rate limit of one probed signal pauses the cloud access.
        cloud.rate_limit[HC1[0]] = None
        await coordinator._async_read_cloud_signals()
        assert len(_probe_requests(cloud)) == 1
        assert coordinator._cloud_backoff_until > clock.now
        await coordinator._async_read_cloud_signals()
        assert len(_probe_requests(cloud)) == 1
        del cloud.rate_limit[HC1[0]]
        clock.now = coordinator._cloud_backoff_until + 1
        await coordinator._async_read_cloud_signals()
        assert _probe_requests(cloud) == [HC1, HC1]
        probe = coordinator.cloud_signals.probe_diagnostics(clock.now)
        assert probe["outcome"] == "ok" and _values(probe) == HC1_VALUES
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_after_a_restart_the_list_comes_first_then_one_probe(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud({**k40_tree(), **SIGNALS})
    cloud.down["/signals"] = 403
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        await _cycles(hass, entry, clock, 4)
        assert (cloud.requested("/signals"), len(_probe_requests(cloud))) == (1, 1)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        # The restart: nothing kept, the first list again after the delay.
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        assert coordinator.cloud_signals.probe_diagnostics(clock.now)["attempts"] == 0
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert (cloud.requested("/signals"), len(_probe_requests(cloud))) == (1, 1)
        await _cycles(hass, entry, clock, 4)
        assert (cloud.requested("/signals"), len(_probe_requests(cloud))) == (2, 2)
        report = await async_get_config_entry_diagnostics(hass, entry)
        (gateway,) = report["gateways"]
        assert gateway["cloud_signals"]["direct_probe"]["attempts"] == 1
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
