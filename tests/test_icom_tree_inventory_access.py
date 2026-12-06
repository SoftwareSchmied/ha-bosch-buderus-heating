"""X146: the survey of the tree through a running local iCom access.

Real HTTP, real encryption, the real runtime and scheduler against a
simulated gateway (as in test_icom_source); only the time scale is shorter.
The survey reads one request at a time with the access's client, lets the
access's own reads go first, ends at the first failed connection, a series of
unusable answers or a pause, and changes nothing of the readings.
"""

from __future__ import annotations

import asyncio

import pytest

from custom_components.bosch_buderus_heating import icom_inventory, icom_source
from custom_components.bosch_buderus_heating.icom_client import USER_AGENT
from custom_components.bosch_buderus_heating.icom_inventory import CANDIDATES
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.observations import pair_for_path
from tests.test_icom_source import (  # noqa: F401 - fixtures
    OUTDOOR,
    build,
    fast,
    gateway,
    source,
    state,
    until,
)

# P82: passes of local readings at once; the pacing has tests of its own.
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "local_passes_at_once"
)


@pytest.fixture
def soon(monkeypatch, fast):  # noqa: F811
    """The survey starts right after the gateway was recognised."""
    monkeypatch.setattr(icom_inventory, "START_DELAY", 0.0)
    monkeypatch.setattr(icom_source, "VIEW_QUIET", 0.0)


def survey(p) -> dict:
    driver = p.runtime.connection_driver("local")
    if driver is None or "local" not in driver.sources:
        return {"running": False, "running_paths_read": None, "last_run": None}
    return source(p).diagnostics()["tree_inventory"]


def ended(p) -> str | None:
    driver = p.runtime.connection_driver("local")
    if driver is None or "local" not in driver.sources:
        return None
    last = survey(p)["last_run"]
    return last["end_reason"] if last and not survey(p)["running"] else None


async def test_a_survey_reads_the_tree_without_disturbing_the_readings(
    hass,
    gateway,  # noqa: F811
    soon,
):
    gateway.delay = 0.01
    gateway.value(OUTDOOR, 12.345)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: ended(p) == "complete", seconds=30)
        report = survey(p)
        shown = {item["path"]: item for item in report["paths"]}
        assert shown["/heatingCircuits/hc1"]["result"] == "ok"
        assert shown["/heatSources/hs1/flameStatus"]["result"] == "http_403"
        pump = shown["/heatingCircuits/hc1/pumpModulation"]
        # P69: read before its circuit's directory, which names it: listed.
        assert pump["candidate"] and pump["listed"] is True
        assert pump["result"] == "http_403"
        assert shown["/heatSources/sensors/collectorInTemp"]["result"] == "http_404"
        assert shown[OUTDOOR]["unit"] == "C" and shown[OUTDOOR]["type"] == "floatValue"
        assert report["recordings_names"] is None  # the fixture has no recordings
        assert report["next_in_seconds"] > 86000
        # No value, no ID in the survey.
        assert "12.345" not in repr(report) and "000123" not in repr(report)
        # The same client: one request at a time, the same client name.
        assert gateway.max_concurrent == 1
        assert {h["User-Agent"] for h in gateway.headers_seen} == {USER_AGENT}
        assert not any(path.startswith("/recordings/") for path in gateway.requests)
        # The access's own reads went on during the survey, first.
        first = gateway.requests.index(CANDIDATES[0])
        last = max(
            index
            for index, path in enumerate(gateway.requests)
            if path == "/system/sensors/temperatures/outdoor_t1"
        )
        between = gateway.requests[first:last]
        assert any(pair_for_path(path) is not None for path in between)
        # Nothing of the readings changed: ready, no pause.
        assert state(p).condition is LocalCondition.READY
        assert source(p).diagnostics()["pauses"]["total"] == 0
    finally:
        await p.runtime.close()


async def test_the_survey_repeats_after_its_period(
    hass,
    gateway,  # noqa: F811
    soon,
    monkeypatch,
):
    monkeypatch.setattr(icom_inventory, "PERIOD", 1.0)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: gateway.count(CANDIDATES[0]) >= 2, seconds=40)
    finally:
        await p.runtime.close()


async def test_no_survey_before_its_date(hass, gateway, fast):  # noqa: F811
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        # Several periods of the own reads, with idle time between them.
        await asyncio.sleep(1.5)
        assert survey(p)["last_run"] is None
        assert survey(p)["next_in_seconds"] > 500
        assert CANDIDATES[0] not in gateway.requests
    finally:
        await p.runtime.close()


async def test_a_failed_connection_ends_the_survey_without_a_pause(
    hass,
    gateway,  # noqa: F811
    soon,
):
    # Not an iCom answer: like no answer of the gateway.
    gateway.path_raw[CANDIDATES[0]] = b"<html>not the gateway</html>"
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: ended(p) is not None)
        report = survey(p)
        assert report["last_run"]["end_reason"] == "connection"
        assert report["last_run"]["paths_read"] == 1
        assert report["last_run"]["by_result"] == {"invalid_response": 1}
        assert source(p)._failures_in_row == 0
        assert source(p).diagnostics()["pauses"]["total"] == 0
        assert gateway.count(CANDIDATES[1]) == 0
    finally:
        await p.runtime.close()


async def test_unusable_answers_in_a_row_end_the_survey_without_a_pause(
    hass,
    gateway,  # noqa: F811
    soon,
):
    for path in CANDIDATES[:3]:
        gateway.path_status[path] = 500
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: ended(p) is not None)
        report = survey(p)
        assert report["last_run"]["end_reason"] == "failure_series"
        assert report["last_run"]["by_result"] == {"http_500": 3}
        assert source(p).diagnostics()["pauses"]["total"] == 0
        assert state(p).condition is LocalCondition.READY
    finally:
        await p.runtime.close()


async def test_an_overload_answer_pauses_the_access_and_ends_the_survey(
    hass,
    gateway,  # noqa: F811
    soon,
):
    gateway.path_status[CANDIDATES[0]] = 503
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: ended(p) is not None)
        assert survey(p)["last_run"]["end_reason"] == "paused"
        await until(hass, lambda: source(p).diagnostics()["pauses"]["total"] >= 1)
        # Not tried again before its next date.
        gateway.path_status.clear()
        await until(hass, lambda: state(p).condition is LocalCondition.READY)
        assert gateway.count(CANDIDATES[0]) == 1
        assert survey(p)["next_in_seconds"] > 86000
    finally:
        await p.runtime.close()


async def test_a_pause_of_the_access_ends_a_running_survey(
    hass,
    gateway,  # noqa: F811
    soon,
):
    gateway.delay = 0.02
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: survey(p)["running"])
        await until(hass, lambda: survey(p)["running_paths_read"] >= 3)
        gateway.status = 503
        await until(hass, lambda: ended(p) is not None)
        assert survey(p)["last_run"]["end_reason"] == "paused"
    finally:
        gateway.status = None
        await p.runtime.close()


async def test_the_survey_waits_while_the_system_view_reads(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    monkeypatch,
):
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        access = source(p)
        now = icom_source.monotonic()
        access.inventory.due = now
        access._view_reads = 1
        assert await access._inventory_step(now) is None
        access._view_reads = 0
        monkeypatch.setattr(icom_source, "VIEW_QUIET", 60.0)
        access._view_read_at = now
        assert await access._inventory_step(now) is None
        assert not access.inventory.running
        # Quiet again: the survey reads.
        access._view_read_at = now - 61.0
        assert await access._inventory_step(now) is not None
        assert access.inventory.running
    finally:
        await p.runtime.close()


async def test_paths_the_cloud_refused_are_marked(
    hass,
    gateway,  # noqa: F811
    soon,
    monkeypatch,
):
    monkeypatch.setattr(
        icom_source.IcomSource,
        "_cloud_forbidden",
        lambda self: frozenset({"/heatSources/hs1/flameStatus"}),
    )
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: ended(p) == "complete", seconds=30)
        shown = {item["path"]: item for item in survey(p)["paths"]}
        assert shown["/heatSources/hs1/flameStatus"]["cloud_forbidden"] is True
        assert shown["/heatingCircuits/hc1"]["cloud_forbidden"] is False
    finally:
        await p.runtime.close()


async def test_a_system_without_a_cloud_is_surveyed_as_well(
    hass,
    gateway,  # noqa: F811
    soon,
):
    from tests.test_icom_local_plant import source_of, started

    entry, _view = await started(hass, gateway)
    access = source_of(entry)
    assert access.tree_mode()

    def done() -> bool:
        report = access.diagnostics()["tree_inventory"]
        return report["last_run"] is not None and not report["running"]

    await until(hass, done, seconds=30)
    report = access.diagnostics()["tree_inventory"]
    assert report["last_run"]["end_reason"] == "complete"
    shown = {item["path"]: item for item in report["paths"]}
    assert shown["/heatingCircuits/hc1"]["result"] == "ok"
    assert not any(item["cloud_forbidden"] for item in report["paths"])
    assert gateway.max_concurrent == 1
    await hass.config_entries.async_unload(entry.entry_id)
