"""OA-5a-N3: product corrections from the budget runs (OA-LL, RV-OA-LL).

An O or OL entry of the mode harness (tests/helpers/mode_harness.py) with
the real client of the Open Web API against the simulator of OA-T0, every
timer on one test clock: no network, no real wait. The source of the Open
Web API stays dark until OA-ON; these tests switch it on for the test only.

- B1: past the hold limit the probe of an unavailable gateway is one single
  GET of /system/basicInfo (never a bulk query, which the client refuses
  before sending); the entry recovers within one main interval after the
  gateway answers again.
- K-1: the outage log runs on the clock of the cycles: one error line per
  outage, the failures after it at debug level.
- B3: the request gate spaces the readings by the plan of the running
  coordinator (main interval, wake-up, local readings in OL).
- The wait before a read-back of a change is looked up when it runs, so a
  sleep put in place of asyncio.sleep is the one that waits.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from custom_components.bosch_buderus_heating.open_web_api.client import QUERY_PATH
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.request_gate import Level, Purpose
from custom_components.bosch_buderus_heating.write_service import (
    ClientWay,
    WayWriteService,
    write_ways,
)
from tests.helpers.mode_harness import GATEWAY_ID, ModeHarness, mode_harness
from tests.helpers.open_web_api_server import SimulatedOpenWebApi
from tests.test_open_web_api_writes import SYNTHETIC, TEN, access, change

pytestmark = pytest.mark.usefixtures("socket_enabled")

INTEGRATION = "custom_components.bosch_buderus_heating"
PROBE = "/system/basicInfo"
# The clock step of a run: the wake-up of every read plan.
STEP = 60.0
# The first complete discovery and the new start of the source with its
# plan lie within this time of the start.
SETTLE = 3600.0


async def run_for(harness: ModeHarness, seconds: float) -> None:
    """Let the clock run ``seconds`` on in steps of a wake-up."""
    end = harness.clock.monotonic() + seconds
    while (left := end - harness.clock.monotonic()) > 1e-6:
        await harness.advance(min(STEP, left), step=STEP)


def measured(harness: ModeHarness) -> ModeHarness:
    """The harness with the ordered bridge, set before ``async with``
    (OA-T1d-S21): a test that counts requests or measures times sees every
    timer fire at its own test time (RV-OA-T1d round 2, 3b)."""
    harness.bridge.ordered = True
    return harness


def running(harness: ModeHarness) -> OpenWebApiCoordinator:
    """The coordinator of the running source of the Open Web API."""
    assert harness.entry is not None
    connections = harness.entry.runtime_data.connections
    for key in connections.snapshot.bindings:
        driver = connections.source_driver(key)
        if isinstance(driver, OpenWebApiSource) and isinstance(
            driver.coordinator, OpenWebApiCoordinator
        ):
            return driver.coordinator
    raise AssertionError("no coordinator of the Open Web API runs")


def main_interval(coordinator: OpenWebApiCoordinator) -> float:
    return coordinator.read_plan.intervals[PollGroup.FAST].total_seconds()


def gate_book(hass: HomeAssistant) -> dict[str, float]:
    gate = hass.data[managed_open_web_api.GATE]
    view = gate.view(GATEWAY_ID)
    assert view is not None
    return {str(purpose): amount for purpose, amount in view.book.items()}


async def test_oa_5a_n3_s01_an_o_entry_recovers_after_an_outage_past_the_hold(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-5a-N3-S01 (B1, K-1; AK-63, AK-24, OA-F-38 in short): the gateway of
    an O entry does not answer for longer than the hold limit plus two main
    intervals. The real client asks the simulator: past the hold limit one
    single GET of /system/basicInfo (purpose probe_recovery) per main
    interval, never a bulk query with it; once the gateway answers the entry
    recovers within one main interval. Every line of the integration from
    info up is counted (AK-63: "Keine Log-Flut: 24 h Ausfall ergibt genau
    eine ERROR-Zeile, danach DEBUG, eine INFO bei Rückkehr"): the outage
    logs exactly one error line (no traceback) and before it the two
    warnings of the plant coordinator, once per outage (the failed batch
    refresh O81, the opened breaker O80), after it only debug lines; its end
    is one info line ("Fetching ... data recovered"), and the search for
    parts known before starts again (X148). The gate books exactly the
    probes of the window as probe_recovery (K-c)."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with measured(
        mode_harness(hass, "O", hass_storage=hass_storage, tmp_path=tmp_path)
    ) as harness:
        await run_for(harness, SETTLE)
        coordinator = running(harness)
        assert coordinator.last_update_success
        main = main_interval(coordinator)
        hold = coordinator.read_plan.hold_max.total_seconds()
        simulator = harness.simulator
        first = len(caplog.records)
        simulator.gateway.online = False
        await run_for(harness, hold + main)
        coordinator = running(harness)
        assert not coordinator.last_update_success
        assert coordinator.read_cycle.unavailable(harness.clock.monotonic())
        probing = len(simulator.journal)
        booked = gate_book(hass).get(str(Purpose.PROBE_RECOVERY), 0)
        await run_for(harness, 2 * main)
        probes = simulator.journal[probing:]
        spent = gate_book(hass).get(str(Purpose.PROBE_RECOVERY), 0) - booked
        assert spent == len(probes)
        assert probes, "no probe while unavailable"
        assert [(entry.method, entry.resource) for entry in probes] == [
            ("GET", PROBE)
        ] * len(probes), [(entry.method, entry.path) for entry in probes]
        assert len(probes) <= 3
        back_at = len(caplog.records)
        back = harness.clock.monotonic()
        searches: list[float] = []
        search_again = coordinator.discovery_recovery.restart

        def restart(now: float) -> bool:
            searches.append(now)
            return search_again(now)

        monkeypatch.setattr(coordinator.discovery_recovery, "restart", restart)
        simulator.gateway.online = True
        while not coordinator.last_update_success:
            assert harness.clock.monotonic() - back <= main, "no recovery"
            await harness.advance(STEP, step=STEP)
        # X148: the search for parts known before starts again once.
        assert len(searches) == 1, searches
        assert running(harness) is coordinator
        assert not coordinator.read_cycle.unavailable(harness.clock.monotonic())
        asked = [
            path
            for entry in simulator.journal[probing:]
            if entry.path.endswith(QUERY_PATH)
            for path in entry.paths
        ]
        assert asked, "the main readings were not read after the recovery"
        assert PROBE not in asked
        assert coordinator.diagnostics_summary()["probe_error"] is None
        mine = [
            record
            for record in caplog.records[first:]
            if record.name.startswith(INTEGRATION)
        ]
        assert not [record for record in mine if record.exc_info]
        shown = [
            (record.levelname, record.getMessage())
            for record in mine
            if record.levelno >= logging.INFO
        ]
        levels = [level for level, _text in shown]
        assert levels == ["WARNING", "WARNING", "ERROR", "INFO"], shown
        assert sorted(text[:36] for _level, text in shown[:2]) == [
            "PointT batch refresh failed (service",
            "PointT gateway circuit breaker opene",
        ], shown
        assert shown[2][1].startswith("Error fetching"), shown
        assert "data recovered" in shown[3][1], shown
        # The warnings and the error fall in the outage, the info line after
        # the gateway answers again.
        returned = sum(
            record.name.startswith(INTEGRATION)
            for record in caplog.records[first:back_at]
        )
        info = next(record for record in mine if record.levelno == logging.INFO)
        error = next(record for record in mine if record.levelno == logging.ERROR)
        assert mine.index(error) < returned <= mine.index(info), shown
        assert any(
            record.levelno == logging.DEBUG for record in mine[mine.index(error) + 1 :]
        )


async def test_oa_5a_n3_s10_an_unexpected_error_of_the_probe_is_shown_once(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-5a-N3-S10 (RV-OA-5a-N3 W-1): a fault of the program in the probe of
    an unavailable O entry (a TypeError of the client call) is visible: one
    warning with its traceback in the outage, the probes after it at debug
    level, and its type in the diagnostics of the gateway; the entry still
    recovers once the probe answers."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with measured(
        mode_harness(hass, "O", hass_storage=hass_storage, tmp_path=tmp_path)
    ) as harness:
        await run_for(harness, SETTLE)
        coordinator = running(harness)
        main = main_interval(coordinator)
        hold = coordinator.read_plan.hold_max.total_seconds()
        harness.simulator.gateway.online = False
        await run_for(harness, hold + main)
        assert coordinator.read_cycle.unavailable(harness.clock.monotonic())
        client = coordinator.client
        answer = client.get_resource

        async def faulty(gateway: str, path: str, **options: Any) -> Any:
            if path == PROBE:
                raise TypeError("a fault of the program")
            return await answer(gateway, path, **options)

        monkeypatch.setattr(client, "get_resource", faulty)
        first = len(caplog.records)
        await run_for(harness, 3 * main)
        failed = [
            record
            for record in caplog.records[first:]
            if record.name.startswith(INTEGRATION)
            and "probe of an unavailable gateway failed" in record.getMessage()
        ]
        assert len(failed) >= 2
        assert [record.levelno for record in failed] == [logging.WARNING] + [
            logging.DEBUG
        ] * (len(failed) - 1)
        assert failed[0].exc_info is not None
        assert failed[0].exc_info[0] is TypeError
        assert coordinator.diagnostics_summary()["probe_error"] == "TypeError"
        monkeypatch.setattr(client, "get_resource", answer)
        harness.simulator.gateway.online = True
        back = harness.clock.monotonic()
        while not coordinator.last_update_success:
            assert harness.clock.monotonic() - back <= main, "no recovery"
            await harness.advance(STEP, step=STEP)


@pytest.mark.parametrize("mode", ["A", "AL"])
async def test_oa_5a_n4_s06_the_app_cloud_keeps_both_info_lines_at_its_return(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    mode: str,
) -> None:
    """OA-5a-N4-S06 (RV-OA-5a-N3 round 2; decided: stays): the app cloud
    (A, AL) is not changed by the one info line of the Open Web API. After an
    outage of an hour it logs, as before, the two warnings and the one error
    line while it is down and two info lines at its return: the closed
    breaker and Home Assistant's "Fetching ... data recovered"."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        assert harness.app is not None
        await run_for(harness, 1800)
        first = len(caplog.records)
        harness.app.bulk_error = ServiceUnavailable(503)
        await run_for(harness, 3600)
        back_at = len(caplog.records)
        harness.app.bulk_error = None
        await run_for(harness, 1800)

    def shown(records: list[logging.LogRecord]) -> list[tuple[str, str]]:
        return [
            (record.levelname, record.getMessage()[:36])
            for record in records
            if record.name.startswith(INTEGRATION) and record.levelno >= logging.INFO
        ]

    down = shown(caplog.records[first:back_at])
    assert sorted(down) == [
        ("ERROR", "Error fetching bosch_buderus_heating"),
        ("WARNING", "PointT batch refresh failed (service"),
        ("WARNING", "PointT gateway circuit breaker opene"),
    ], down
    returned = shown(caplog.records[back_at:])
    assert returned == [
        ("INFO", "PointT gateway answers again; the ci"),
        ("INFO", "Fetching bosch_buderus_heating-0123 "),
    ], returned


def gate_state(hass: HomeAssistant) -> Any:
    """The state of the gateway in the request gate (its cadence)."""
    return hass.data[managed_open_web_api.GATE]._scopes[GATEWAY_ID]


def readings(moments: list[float]) -> list[float]:
    """The start of each reading: requests within a wake-up are one."""
    found: list[float] = []
    for moment in sorted(moments):
        if not found or moment - found[-1] > STEP:
            found.append(moment)
    return found


async def test_oa_5a_n3_s02_explicit_refreshes_follow_the_main_interval_of_the_plan(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N3-S02 (B3; AK-22, OA-P-13 in short): the gate knows the cadence
    of the running coordinator (main interval of its plan, wake-up 60 s, no
    local readings in O). With update_entity on a sensor every minute for
    four main intervals the main readings are read at most once per main
    interval (explicit refreshes and cycles together), never as a write."""
    assert await async_setup_component(hass, "homeassistant", {})
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with measured(
        mode_harness(hass, "O", hass_storage=hass_storage, tmp_path=tmp_path)
    ) as harness:
        assert harness.entry is not None
        await run_for(harness, SETTLE)
        coordinator = running(harness)
        main = main_interval(coordinator)
        state = gate_state(hass)
        assert (state.main_interval, state.wake_interval, state.local_readings) == (
            main,
            coordinator.read_plan.wake_interval.total_seconds(),
            False,
        )
        sensor = next(
            item.entity_id
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == harness.entry.entry_id
            and item.domain == "sensor"
            and hass.states.get(item.entity_id) is not None
        )
        wanted = set(coordinator._paths_by_group.get(PollGroup.FAST, ()))
        assert wanted
        before = gate_book(hass)
        start = harness.clock.monotonic()
        journal = len(harness.simulator.journal)
        while harness.clock.monotonic() < start + 4 * main:
            await hass.services.async_call(
                "homeassistant", "update_entity", {"entity_id": sensor}, blocking=True
            )
            await harness.advance(STEP, step=STEP)
        after = gate_book(hass)
        explicit = str(Purpose.EXPLICIT)
        assert after.get(explicit, 0) > before.get(explicit, 0), after
        assert after.get(str(Purpose.WRITE), 0) == before.get(str(Purpose.WRITE), 0)
        full = readings(
            [
                entry.monotonic
                for entry in harness.simulator.journal[journal:]
                if wanted & set(entry.paths)
            ]
        )
        assert 1 <= len(full) <= 5, (len(full), main, full)


async def test_oa_5a_n3_s03_in_ol_critical_reads_no_main_readings_from_the_cloud(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N3-S03 (B3; AK-18, plan 3.7): in OL the gate knows that the plant
    has local readings. Once the budget of the gateway is critical (another
    program took most of it) the cloud reads no main readings for four main
    intervals (poll_core only without local readings); the gate still lets
    the settings through within their spacing."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with mode_harness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await run_for(harness, SETTLE)
        coordinator = running(harness)
        main = main_interval(coordinator)
        state = gate_state(hass)
        assert (state.main_interval, state.wake_interval, state.local_readings) == (
            main,
            coordinator.read_plan.wake_interval.total_seconds(),
            True,
        )
        gate = hass.data[managed_open_web_api.GATE]
        available, _wait = harness.simulator.default_state()
        harness.simulator.consume_foreign(available - 100)
        while gate.level(GATEWAY_ID) is not Level.CRITICAL:
            await harness.advance(STEP, step=STEP)
            assert harness.clock.monotonic() < 2 * SETTLE, "never critical"
        before = gate_book(hass)
        await run_for(harness, 4 * main)
        assert gate.level(GATEWAY_ID) is Level.CRITICAL
        after = gate_book(hass)
        core = str(Purpose.POLL_CORE)
        assert after.get(core, 0) == before.get(core, 0), (before, after)


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


async def test_oa_5a_n3_s04_the_wait_before_a_read_back_is_looked_up_when_it_runs(
    open_web_api: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N3-S04 (write_service.py, RV-OA-LL question 5): a write service
    built without a sleep (as the coordinator builds it) waits before its
    read-back with the asyncio.sleep of the moment it waits, not with the
    one of the import: a sleep put in its place after the service was built
    (a test clock, the wait guard of AR-12) is the one that waits. The
    change itself is as before: one PUT, read back after 3 s."""
    sim = open_web_api
    for document in SYNTHETIC.values():
        sim.gateway.add(document)
    _provider, client, _gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    svc = WayWriteService(write_ways(ClientWay(client, gateway_id)))
    waits: list[float] = []
    turn = asyncio.sleep

    async def sleep(seconds: float, result: Any = None) -> Any:
        waits.append(seconds)
        sim.clock.advance(max(0.0, seconds))
        return await turn(0, result)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    path = TEN[0]
    before = len(sim.journal)
    result = await change(svc, client, gateway_id, path)
    assert result.resource.path == path
    assert [entry.method for entry in sim.journal[before:]] == ["GET", "PUT", "GET"]
    assert waits == [3.0]


async def test_oa_5a_n3_s07_a_write_through_the_harness_waits_in_test_time(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N3-S07 (mode harness, RV-OA-LL question 5): a change of a
    control of an O entry through the harness reaches the Open Web API with
    one PUT and its read-back after 3 s (and 10 s while unconfirmed, plan
    3.10) in test time: the clock of the harness moves at least 3 s during
    the service call, the real time hardly at all, and the wait guard of
    AR-12 stays quiet (no RealWaitError)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await run_for(harness, SETTLE)
        call = harness.control_write()
        assert call is not None, "no control to change"
        entity_id, service, data = call
        domain, _, name = service.partition(".")
        journal = harness.simulator.journal
        before = len(journal)
        steady, real = harness.clock.monotonic(), time.perf_counter()
        await hass.services.async_call(
            domain, name, {"entity_id": entity_id, **data}, blocking=True
        )
        passed, waited = harness.clock.monotonic() - steady, time.perf_counter() - real
        sent = journal[before:]
        (put,) = [entry for entry in sent if entry.method == "PUT"]
        backs = [
            round(entry.monotonic - put.monotonic, 1)
            for entry in sent
            if entry.method == "GET" and entry.monotonic > put.monotonic
        ]
        assert backs and backs[0] == pytest.approx(3.0, abs=0.5), backs
        assert all(back in (3.0, 10.0) for back in backs), backs
        assert passed >= 3.0, passed
        assert waited < 2.0, waited
        # The way of the harness (a service call as an automation makes it).
        again = harness.control_write()
        assert again is not None
        assert await harness.write(*again) == ("open_web_api", None)
