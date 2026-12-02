"""X143 (#155): the controller signals the cloud lists, for the diagnostics.

(a) The reader (``cloud_signals``) with the list and the signals of the K40
local capture as cloud answers: first request ``START_DELAY`` after the first
ask, then one bulk request of at most 30 signals per cycle, then the next day;
names, types and units of every signal, values only of the short list; a
refusal, a failure and a rate limit.
(b) A K40 behind the cloud: the coordinator reads them outside its pauses and
the diagnostics of the entry show them; no entity comes from them.

Values are those of the capture; no identifiers.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import cloud_signals as signals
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
    ResourceError,
    TransportError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_x40_golden import k40_tree, managed_entry, source_of
from tests.test_x132_second_circuit import GATEWAY, WireCloud

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

CAPTURE = (
    Path(__file__).parent / "fixtures/local_capture/k40rf-heat-pump-2026-11-08.jsonl"
)


def _capture() -> dict[str, Resource]:
    found: dict[str, Resource] = {}
    for line in CAPTURE.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item["path"] == "/signals" or item["path"].startswith("/signals/"):
            found[item["path"]] = parse_resource(item["body"])
    return found


TREE = _capture()


class FakeClient:
    """Bulk answers from ``tree``; ``status`` per path for an item without
    a resource, ``error`` raised for the whole request."""

    def __init__(self, tree: dict[str, Resource]) -> None:
        self.tree = tree
        self.status: dict[str, int] = {}
        self.error: Exception | None = None
        self.calls: list[tuple[tuple[str, ...], Any]] = []

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        self.calls.append((tuple(paths), kwargs.get("request_type")))
        if self.error is not None:
            raise self.error
        results = []
        for path in paths:
            if path in self.status:
                status = self.status[path]
                error = (
                    RateLimited(retry_after=None)
                    if status == 429
                    else ResourceError(path, status)
                )
                results.append(BatchItemResult(gateway_id, path, status, error=error))
            elif path in self.tree:
                results.append(
                    BatchItemResult(gateway_id, path, 200, resource=self.tree[path])
                )
            else:
                results.append(
                    BatchItemResult(
                        gateway_id, path, 404, error=ResourceError(path, 404)
                    )
                )
        return tuple(results)


async def _run(reader, client, now, limits):
    await reader.async_refresh(client, "gateway-one", now, limits.append)


def _by_name(reader) -> dict[str, dict[str, object]]:
    return {entry["name"]: entry for entry in reader.diagnostics(0.0)["signals"]}


async def test_the_list_then_the_signals_then_the_next_day() -> None:
    client, reader, limits = FakeClient(TREE), signals.CloudSignals(), []
    await _run(reader, client, 0.0, limits)
    await _run(reader, client, signals.START_DELAY - 1, limits)
    assert client.calls == []
    now = signals.START_DELAY
    await _run(reader, client, now, limits)
    assert client.calls == [(("/signals",), "signals")]
    listed = len(TREE["/signals"].references)
    while reader.diagnostics(now)["running"]:
        now += 60
        await _run(reader, client, now, limits)
    requests = client.calls[1:]
    assert all(len(paths) <= 30 and kind == "signals" for paths, kind in requests)
    assert len(requests) == -(-listed // 30)
    report = reader.diagnostics(now)
    assert report["outcome"] == "ok" and report["listed"] == listed
    assert report["names_left_out"] == 0 and limits == []
    shown = _by_name(reader)
    assert len(shown) == listed
    assert shown["SC.HC1.FlowTempSetp"] == {
        "name": "SC.HC1.FlowTempSetp",
        "type": "integerValue",
        "unit": "C",
        "value": 23,
    }
    assert shown["SC.HC1.RTSD.CurrentRoomTempSetp"]["value"] == 18.5
    assert shown["SC.HC1.RTSD.PreventionEcoModeActive"]["value"] == "false"
    assert shown["SRC.HC1.FlowCtrl.ReqFlowTemp"]["value"] == 23
    # Every other signal: name, type and unit only.
    for name in (
        "SRC.CUHP.HP1.CompressorPower",
        "SC.InstallationDate.Year",
        "SC.HC1.MaxFlowTempSetp",
        "GWEEBUS.Status",
    ):
        assert "value" not in shown[name]
        assert shown[name]["type"] is not None
    # Signals the list names without an answer keep their name only.
    assert shown["GWEEBUS.CEM.ID"] == {"name": "GWEEBUS.CEM.ID", "status": 404}
    calls = len(client.calls)
    await _run(reader, client, now + signals.DAY_SECONDS - 1, limits)
    assert len(client.calls) == calls
    await _run(reader, client, now + signals.DAY_SECONDS, limits)
    assert client.calls[-1] == (("/signals",), "signals")


@pytest.mark.parametrize("status", [403, 404, 405])
async def test_a_refusal_waits_for_the_next_day(status: int) -> None:
    client, reader, limits = FakeClient(TREE), signals.CloudSignals(), []
    client.status["/signals"] = status
    await _run(reader, client, 0.0, limits)
    now = signals.START_DELAY
    await _run(reader, client, now, limits)
    report = reader.diagnostics(now)
    assert (report["outcome"], report["status"], report["listed"]) == (
        "refused",
        status,
        None,
    )
    assert report["signals"] == []
    await _run(reader, client, now + signals.DAY_SECONDS - 1, limits)
    assert len(client.calls) == 1
    await _run(reader, client, now + signals.DAY_SECONDS, limits)
    assert len(client.calls) == 2


async def test_failures_retry_hourly_then_daily() -> None:
    client, reader, limits = FakeClient(TREE), signals.CloudSignals(), []
    client.status["/signals"] = 500
    await _run(reader, client, 0.0, limits)
    now = signals.START_DELAY
    for _ in range(signals.MAX_FAILURES):
        await _run(reader, client, now, limits)
        await _run(reader, client, now + 1, limits)
        now += signals.RETRY_SECONDS
    assert len(client.calls) == signals.MAX_FAILURES
    assert reader.diagnostics(now)["outcome"] == "server_error"
    await _run(reader, client, now, limits)
    assert len(client.calls) == signals.MAX_FAILURES
    client.status.clear()
    client.error = TransportError("down")
    await _run(reader, client, now + signals.DAY_SECONDS, limits)
    assert reader.diagnostics(now)["outcome"] == "no_answer"


async def test_a_rate_limit_starts_the_pause_and_keeps_the_signals() -> None:
    client, reader, limits = FakeClient(TREE), signals.CloudSignals(), []
    await _run(reader, client, 0.0, limits)
    now = signals.START_DELAY
    client.error = RateLimited(retry_after=60)
    await _run(reader, client, now, limits)
    assert len(limits) == 1 and reader.diagnostics(now)["outcome"] is None
    client.error = None
    await _run(reader, client, now, limits)
    assert reader.diagnostics(now)["running"]
    first = next(
        path
        for path in sorted(ref.path for ref in TREE["/signals"].references)
        if path in TREE
    )
    client.status[first] = 429
    await _run(reader, client, now + 60, limits)
    assert len(limits) == 2
    del client.status[first]
    while reader.diagnostics(now)["running"]:
        now += 60
        await _run(reader, client, now, limits)
    assert sum(first in paths for paths, _ in client.calls) == 2
    assert first.removeprefix("/signals/") in _by_name(reader)
    assert "status" not in _by_name(reader)[first.removeprefix("/signals/")]


def test_names_and_values_are_bounded() -> None:
    listing = parse_resource(
        {
            "id": "/signals",
            "type": "refEnum",
            "references": [
                {"id": "/signals/SC.HC2.FlowTempSetp"},
                {"id": "/signals/with space"},
                {"id": "/system/other"},
                *({"id": f"/signals/X.{index:04d}"} for index in range(300)),
            ],
        }
    )
    names, skipped = signals.signal_names(listing)
    assert len(names) == signals.MAX_SIGNALS
    assert names[0] == "SC.HC2.FlowTempSetp"
    assert skipped == 2 + (301 - signals.MAX_SIGNALS)

    def reading(value: object, **extra: object) -> Resource:
        return parse_resource(
            {"id": "/signals/x", "type": "stringValue", "value": value, **extra}
        )

    allowed = "SC.HC1.HeatUpOptimisationActive"
    assert signals.shown_value(allowed, reading("on", allowedValues=["on", "off"])) == (
        True,
        "on",
    )
    assert signals.shown_value(allowed, reading("ABC123")) == (False, None)
    assert signals.shown_value("SC.InstallationDate.Year", reading("true")) == (
        False,
        None,
    )
    assert signals.VALUE_SIGNALS.fullmatch("SC.HC1.RTSD.PreheatActive")
    assert not signals.VALUE_SIGNALS.fullmatch("GWEEBUS.CEM.ID")


async def test_a_k40_behind_the_cloud_shows_the_signals_in_the_diagnostics(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud({**k40_tree(), **TREE})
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
        assert cloud.requested("/signals") == 0
        for _ in range(8):
            clock.now += signals.START_DELAY
            await source_of(entry).async_refresh()
            await hass.async_block_till_done()
        assert cloud.requested("/signals") == 1
        report = await async_get_config_entry_diagnostics(hass, entry)
        (gateway,) = report["gateways"]
        shown = gateway["cloud_signals"]
        assert shown["outcome"] == "ok"
        assert shown["listed"] == len(TREE["/signals"].references)
        values = {
            item["name"]: item["value"] for item in shown["signals"] if "value" in item
        }
        assert values == {
            "SC.HC1.FlowTempSetp": 23,
            "SC.HC1.RTSD.CurrentRoomTempSetp": 18.5,
            "SC.HC1.RTSD.PreventionEcoModeActive": "false",
            "SRC.HC1.FlowCtrl.ReqFlowTemp": 23,
        }
        after = {
            item.unique_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        assert after == before
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_only_a_k30_k40_gateway_outside_the_pauses_asks(
    hass: HomeAssistant,
) -> None:
    """Another gateway type never asks; a K40 waits for the cloud pauses."""
    other = Gateway("gateway-one", device_type=None)
    for gateway, asks in ((other, False), (GATEWAY, True)):
        cloud = WireCloud({**k40_tree(), **TREE})
        clock = Clock()
        entry = managed_entry(hass, gateway)
        with ExitStack() as stack:
            stack.enter_context(cloud_patches(cloud, clock, gateway))
            assert await hass.config_entries.async_setup(entry.entry_id)
            await wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            coordinator = source_of(entry)
            assert coordinator.cloud_signals_apply() is asks
            clock.now += signals.START_DELAY
            coordinator._cloud_backoff_until = clock.now + 60
            await coordinator._async_read_cloud_signals()
            assert cloud.requested("/signals") == 0
            coordinator._cloud_backoff_until = 0.0
            await coordinator._async_read_cloud_signals()
            assert cloud.requested("/signals") == (1 if asks else 0)
            report = await async_get_config_entry_diagnostics(hass, entry)
            (shown,) = report["gateways"]
            assert ("cloud_signals" in shown) is asks
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
