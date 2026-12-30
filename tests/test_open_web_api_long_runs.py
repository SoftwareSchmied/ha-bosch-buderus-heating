"""Budget runs of the coordinator of the Open Web API (package OA-LL, gate
G-W5, plan 8.1, catalog OA-P-01 ... OA-P-23, OA-F-38).

Each run is a day or a week of the coordinator of an O or OL entry on the
test clock against the simulator (tests/helpers/oa_ll_runs.py): no network,
no real wait. The runs carry the marker "multiday" and run only with
--multiday or BBH_MULTIDAY=1 (multiday_run); the start phase of OA-P-01
takes seconds and runs in every suite. Each counts the requests per purpose (the
purpose of the ticket of the request gate), the 429 answers of the
simulator and the most requests in a sliding window of 24 h.

The Open Web API stays dark (the registry row does not offer it until
OA-ON): the runs switch the source on for the test only. What cannot hold
before a later package is a known gap (``known_gap``): the test checks
everything else first and then is an expected failure with the owner and
the reason; once the gap is closed it fails ("remove the known gap"), so a
gap is never left behind silently (strict).
"""

from __future__ import annotations

import asyncio
import bisect
import copy
import dataclasses
import gc
import logging
import os
import sys
import threading
import time
import tracemalloc
import types
import weakref
from collections import Counter, deque
from collections.abc import Callable, Coroutine, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import NonCallableMock

import pytest
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import event as ha_event
from homeassistant.helpers import storage
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    connection_runtime,
    connection_status,
    diagnostics,
    energy_contracts,
    managed_open_web_api,
    performance_history,
    read_plan,
)
from custom_components.bosch_buderus_heating.open_web_api import _spec_catalog
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    OPEN_WEB_API_RECORDINGS,
    apply_read_plan,
    daily_requests,
    open_web_api_read_plan,
    polling_target,
    recordings_per_day,
)
from custom_components.bosch_buderus_heating.recordings import ledger
from custom_components.bosch_buderus_heating.recordings.manager import (
    RecordingsManager,
    manager_of_gateway,
)
from custom_components.bosch_buderus_heating.request_gate import (
    Level,
    Purpose,
)
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    WEB_KIND,
    ModeHarness,
    recordings_read,
)
from tests.helpers.oa_ll_runs import (
    DAY,
    LOCAL_STEP,
    QUOTA,
    STEP,
    PairedLocal,
    RequestBook,
    ServedLog,
    SlowCallback,
    blockades,
    fresh_home_assistant,
    freshness_gaps,
    frozen_heap,
    gate,
    intervals_of,
    known_gap,
    large_plant,
    long_run,
    paired_paths,
    report,
    restart_home_assistant,
    sliding_max,
    slow_callbacks,
    too_many,
    track_served_exits,
    web_coordinator,
)
from tests.helpers.oa_on4_matrix import couple_ha_time
from tests.helpers.open_web_api_server import default_gateway

# A run of days takes minutes (the week with tracemalloc about 6 on a
# loaded machine); the time-out of the suite (120 s) is for unit tests.
LONG_RUN_TIMEOUT = 1500
# The week with tracemalloc (OA-P-21) fires every timer at its own test time
# on the ordered bridge: about 30 min under load (-n 3), longer than a long
# run may take.
WEEK_TIMEOUT = 2700
pytestmark = pytest.mark.usefixtures("socket_enabled")
HOUR = 3600.0
INTEGRATION = "custom_components.bosch_buderus_heating"
# The main readings of a run are measured once the source runs with the plan
# of its first complete discovery (a new start of the source, RV-OA-5a W5).
SETTLED = 2 * HOUR
# The purposes of reading (every purpose but write and probe_user, plan 3.7).
READ_PURPOSES = frozenset(
    str(purpose)
    for purpose in Purpose
    if purpose not in (Purpose.WRITE, Purpose.PROBE_USER)
)
# OA-P-23: the main intervals measured before the outage and after the
# return (from one main interval after it on).
AFTER_RETURN = 4
# Requests of one reading lie within this many seconds (READING_WINDOW 30 s).
ONE_READING = 60.0
# The owners of the known gaps (decisions of the coordinator of 2026-12-28).
HINTS = "OA-UX2"
HISTORY_BACKLOG = "Backlog PerformanceHistory (outside OA)"


def multiday_run[F: Callable[..., Any]](test: F) -> F:
    """The marks of a run of hours or days: only with --multiday, with the
    time-out of a long run."""
    marked: F = pytest.mark.multiday(pytest.mark.timeout(LONG_RUN_TIMEOUT)(test))
    return marked


def recordings_by_day(harness: ModeHarness) -> dict[str, int]:
    """The reads of recordings the simulator answered on each day of the
    test date so far (recordings_read), and none of them above the limit of
    a day of the plan (OPEN_WEB_API_RECORDINGS.reads_per_day): 14 series at
    the start of a run, then 7 in the daily run at 01:20 (the series the
    simulator offers)."""
    journal = harness.simulator.journal
    days = sorted(
        {
            dt_util.as_local(dt_util.utc_from_timestamp(entry.wall)).date()
            for entry in journal
        }
    )
    found = {str(day): len(recordings_read(journal, day)) for day in days}
    limit = OPEN_WEB_API_RECORDINGS.reads_per_day
    assert limit is not None
    assert all(reads <= limit for reads in found.values()), (limit, found)
    return found


def week_run[F: Callable[..., Any]](test: F) -> F:
    """The marks of the week with tracemalloc: as multiday_run, with the
    time-out of a week (WEEK_TIMEOUT)."""
    marked: F = pytest.mark.multiday(pytest.mark.timeout(WEEK_TIMEOUT)(test))
    return marked


async def own_task[T](work: Coroutine[Any, Any, T]) -> T:
    """Run ``work`` in a task of its own: the measure of a blockade sees
    its steps (the steps of the test itself do not count)."""
    return await asyncio.create_task(work)


async def run_for(harness: ModeHarness, seconds: float, step: float = STEP) -> None:
    """Let the clock run ``seconds`` on in steps (no real wait)."""
    end = harness.clock.monotonic() + seconds
    while (left := end - harness.clock.monotonic()) > 1e-6:
        await harness.advance(min(step, left), step=step)


async def day_with_writes(
    harness: ModeHarness, writes: int, start: float, step: float = STEP
) -> list[str | None]:
    """Run until one day after ``start`` with ``writes`` changes of a control
    spread evenly over it (as an automation makes them), in steps of
    ``step``; returns the server each change reached."""
    servers = []
    for index in range(writes):
        due = start + DAY * (index + 1) / (writes + 1)
        await run_for(harness, due - harness.clock.monotonic(), step)
        call = harness.control_write()
        assert call is not None, "no control to change"
        servers.append((await harness.write(*call))[0])
    await run_for(harness, start + DAY - harness.clock.monotonic(), step)
    return servers


def gate_book(hass: HomeAssistant) -> dict[str, float]:
    """The book of the gateway in the request gate: requests of 24 h per
    purpose (without empty rows)."""
    current = gate(hass)
    view = None if current is None else current.view(GATEWAY_ID)
    assert view is not None, "the gate does not know the gateway"
    return {key: value for key, value in view.book.items() if value}


def assert_budget(
    book: RequestBook, harness: ModeHarness, share: float, *, since: float | None = None
) -> int:
    """Every own request carries a purpose, no 429, and no window of 24 h
    holds more than share * q; returns the most requests in 24 h."""
    rows = book.gateway_rows(since)
    assert rows, "no request reached the simulator"
    purposes = book.by_purpose(since)
    assert purposes["none"] == 0, "a request without a ticket of the gate"
    assert purposes[str(Purpose.UNCLASSIFIED)] == 0, purposes
    assert too_many(harness.simulator, since) == 0
    most, _start = sliding_max(row.at for row in rows)
    assert most <= share * QUOTA, (most, purposes)
    return most


def readings(moments: list[float]) -> list[float]:
    """The start of each reading: requests close together are one reading."""
    found: list[float] = []
    for moment in sorted(moments):
        if not found or moment - found[-1] > ONE_READING:
            found.append(moment)
    return found


@contextmanager
def unavailable_entities(hass: HomeAssistant, entry_id: str) -> Iterator[set[str]]:
    """The entities of the entry that went from a value to unavailable."""
    went: set[str] = set()
    registry = er.async_get(hass)

    def changed(event: Event[Any]) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        item = registry.async_get(event.data["entity_id"])
        if (
            item is not None
            and item.config_entry_id == entry_id
            and old is not None
            and old.state != STATE_UNAVAILABLE
            and new is not None
            and new.state == STATE_UNAVAILABLE
        ):
            went.add(event.data["entity_id"])

    stop = hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    try:
        yield went
    finally:
        stop()


def running(harness: ModeHarness) -> Any:
    coordinator = web_coordinator(harness)
    assert coordinator is not None, "no coordinator of the Open Web API runs"
    return coordinator


def main_interval(coordinator: Any) -> float:
    return float(coordinator.read_plan.intervals[PollGroup.FAST].total_seconds())


def main_paths(coordinator: Any) -> list[str]:
    return list(coordinator._paths_by_group.get(PollGroup.FAST, ()))


def first_answer(harness: ModeHarness, paths: list[str]) -> float:
    """The time the simulator first answered all of ``paths`` (each at
    least once): from then on each must stay fresh."""
    seen: set[str] = set()
    for entry in harness.simulator.journal:
        if entry.status != 200:
            continue
        seen.update(entry.paths or ((entry.resource,) if entry.resource else ()))
        if seen >= set(paths):
            return float(entry.monotonic)
    raise AssertionError(f"never answered: {sorted(set(paths) - seen)}")


# ------------------------------------------------------------------ OA-P-01/03
@pytest.mark.parametrize(("profile", "kind"), [("k40-web", "k40"), ("k30-web", "k30")])
@multiday_run
async def test_oa_p01_p03_a_day_of_a_large_plant_in_o_stays_within_its_share(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
    kind: str,
) -> None:
    """OA-P-01 (K40, M-04), OA-P-03 (K30), AK-16, AK-20, RV-OA-5a-2 K3: 24 h
    of an O entry with 4 heating circuits, 2 hot water circuits and zones,
    its first discovery on the same day and 4 changes of a control: own
    requests at most 0.6 q in every window of 24 h, no 429, each request
    with its purpose; 23 h in, the gate has booked per purpose exactly what
    the simulator got (a bulk query is one request); the plan comes from q
    and the paths per group (apply_read_plan), the main readings are
    stretched for this plant and never older than their interval + 10 %
    from their first answer on (the discovery included, review K-a). The
    ordered bridge fires each timer at its own test time: on steps of a
    minute the old bridge fired the 30 s limit of a waiting read together
    with the end of the burst wait before it (queue_timeout), and the
    oldest came to 1450 s instead of 1265 s depending on the real time of
    the start (RV-OA-LL round 4 W-1, OA-T1d). The start phase in steps of
    START_STEP is test_oa_p01_the_main_readings_stay_fresh_from_the_discovery_on.
    The day with the discovery is measured for the reserve (report)."""
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=large_plant(gateway_type=kind),
        profile=profile,
    ) as (harness, book):
        start = harness.clock.monotonic()
        servers = await day_with_writes(harness, 3, start)
        await run_for(harness, start + 23 * HOUR - harness.clock.monotonic())
        counted = {key: float(value) for key, value in book.by_purpose().items()}
        assert gate_book(hass) == counted
        assert any(len(row.paths) > 1 for row in book.rows)
        call = harness.control_write()
        assert call is not None
        servers.append((await harness.write(*call))[0])
        await run_for(harness, start + DAY - harness.clock.monotonic())
        assert servers == ["open_web_api"] * 4
        most = assert_budget(book, harness, 0.6)
        assert harness.simulator.schema_problems == []
        coordinator = running(harness)
        base = open_web_api_read_plan("standard", local=False)
        counts = coordinator._owa_source.plan_counts(coordinator.gateway)
        assert coordinator.read_plan == apply_read_plan(base, counts, QUOTA)
        main = main_interval(coordinator)
        assert main > base.intervals[PollGroup.FAST].total_seconds()
        wanted = main_paths(coordinator)
        first = first_answer(harness, wanted)
        gaps = freshness_gaps(harness.simulator, wanted, since=first, until=start + DAY)
        steady = freshness_gaps(
            harness.simulator, wanted, since=start + 2 * main, until=start + DAY
        )
        oldest = max(gaps, key=gaps.__getitem__)
        assert gaps[oldest] <= 1.1 * main, (oldest, gaps[oldest], first - start)
        assert steady and max(steady.values()) <= 1.1 * main, steady
        day = book.by_purpose(start, start + DAY)
        planned = daily_requests(
            coordinator.read_plan.intervals, counts, base.max_batch
        ) + recordings_per_day(base)
        report(
            f"OA-P-01/03 {kind}",
            own=sum(day.values()),
            most_24h=most,
            purposes=dict(day),
            planned_polls_and_recordings=planned,
            reserve_in_plan=round(base.quota_reserve * QUOTA),
            discovery=day[str(Purpose.DISCOVERY)],
            start_and_day=dict(book.by_purpose()),
            intervals=intervals_of(coordinator),
            counts={str(key): value for key, value in counts.items()},
            oldest_main=max(gaps.values()),
            oldest_steady=max(steady.values()),
        )


# OA-P-01, start phase: the clock step of the start (fine enough that the
# bulk queries of the first cycle, a second apart, run within a step) and
# the end of the measured start (after the second cycle).
START_STEP = 10.0
START_PHASE = 1600.0


async def test_oa_p01_the_main_readings_stay_fresh_from_the_discovery_on(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-01, AK-16 (the start phase, review M-2): the large plant of
    OA-P-01 (K40) in O with its first discovery through the simulator, as in
    every run, then the first two cycles in steps of START_STEP: from the
    first answer of every main reading on (the discovery included) none is
    older than the main interval + 10 %. The day of OA-P-01 checks the same
    in steps of a minute (the ordered bridge makes the step size change
    nothing); this run sees the start in every suite."""
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=large_plant(gateway_type="k40"),
    ) as (harness, book):
        start = harness.clock.monotonic()
        await run_for(harness, START_PHASE, START_STEP)
        coordinator = running(harness)
        main = main_interval(coordinator)
        wanted = main_paths(coordinator)
        first = first_answer(harness, wanted)
        gaps = freshness_gaps(
            harness.simulator, wanted, since=first, until=start + START_PHASE
        )
        polls = [
            (round(row.at - start, 1), row.purpose, len(row.paths))
            for row in book.gateway_rows(start)
            if row.purpose in (str(Purpose.POLL_CORE), str(Purpose.POLL_SETTINGS))
        ]
        oldest = max(gaps, key=gaps.__getitem__)
        report(
            "OA-P-01 start",
            main=main,
            first_answer=round(first - start, 1),
            polls=polls,
            oldest={oldest: round(gaps[oldest], 1)},
        )
        # The discovery answered every main reading before the first cycle.
        assert book.by_purpose(until=start)[str(Purpose.DISCOVERY)] > 0
        assert first <= start, first - start
        assert gaps[oldest] <= 1.1 * main, (oldest, gaps[oldest], polls)


# ------------------------------------------------------------------ K3
# The border plant of RV-OA-5a-2 K3: its plan lies exactly at the target of
# O after stretching (3 heating circuits, 1 hot water circuit, 3 heat
# sources: 565 timed requests a day at a target of 565 with the reserve of
# the product).
BORDER_PLANT = (3, 1, 0, 3)
# The plan of the border plant lies at most this many requests below the
# target (review: "≤ 5 unter das Ziel").
BORDER_SLACK = 5
# The reserve of O in the product (as imported, before any patch of a test),
# the reserve of the product before the proposal and the proposal itself.
OLD_RESERVE = 0.005
PROPOSED_RESERVE = 0.045


def border_plant() -> Any:
    heating, dhw, zones, sources = BORDER_PLANT
    return large_plant(heating=heating, dhw=dhw, zones=zones, sources=sources)


@pytest.mark.parametrize(
    "reserve", [OLD_RESERVE, PROPOSED_RESERVE], ids=["0.005", "0.045"]
)
@multiday_run
async def test_oa_p01_the_reserve_at_the_border_plant(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reserve: float,
) -> None:
    """OA-P-01, AK-16, RV-OA-5a-2 K3 (the reserve of O): 24 h of an O entry
    whose plan lies at the target of O after stretching, with its first
    discovery and 4 changes on the same day, once with the old reserve
    (0.005 q) and once with the proposal of this package (0.045 q; the
    constant and the plan built from it patched for the test only): no 429,
    every request with its purpose, within the limits of the gate (reads
    0.75 q, all 0.8 q); the timed reads of the day go to the report beside
    the plan (poll_settings differ between the two by the plan itself: the
    slow and hourly groups are read half as often with 0.045 q). With
    0.045 q (the reserve of the product, read_plan.O_RESERVE) this day stays
    within 0.6 q, whatever time the new start of the source after the first
    discovery takes (OA-5a-N4-S21); the run with 0.005 q is a comparison
    for the report. The recordings run on the test clock and its
    date (OA-T1d): the simulator offers 14 series, read at the start, then
    7 in the daily run at 01:20; no day reads more than the limit of the
    plan (reads_per_day, 30; recordings_by_day)."""
    plans = dict(read_plan.OPEN_WEB_API_READ_PLANS)
    plans[("standard", False)] = dataclasses.replace(
        plans[("standard", False)], quota_reserve=reserve
    )
    monkeypatch.setattr(read_plan, "O_RESERVE", reserve)
    monkeypatch.setattr(read_plan, "OPEN_WEB_API_READ_PLANS", MappingProxyType(plans))
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=border_plant(),
    ) as (harness, book):
        start = harness.clock.monotonic()
        servers = await day_with_writes(harness, 4, start)
        assert servers == ["open_web_api"] * 4
        most = assert_budget(book, harness, 0.8)
        reads = [row.at for row in book.gateway_rows() if row.purpose in READ_PURPOSES]
        assert sliding_max(reads)[0] <= 0.75 * QUOTA
        coordinator = running(harness)
        base = open_web_api_read_plan("standard", local=False)
        assert base.quota_reserve == reserve
        counts = coordinator._owa_source.plan_counts(coordinator.gateway)
        planned = daily_requests(
            coordinator.read_plan.intervals, counts, base.max_batch
        )
        target = polling_target(base, QUOTA)
        day = book.by_purpose(start, start + DAY)
        # The timed reads of the day against the plan (report): poll_settings
        # differ between the two reserves by the plan itself (slow 3600 s
        # against 7200 s, hourly 8100 s against 14400 s).
        polls = day[str(Purpose.POLL_CORE)] + day[str(Purpose.POLL_SETTINGS)]
        recorded = recordings_by_day(harness)
        report(
            f"OA-P-01 K3 {reserve}",
            recordings_by_day=recorded,
            own=sum(day.values()),
            most_24h=most,
            purposes=dict(day),
            first_hours=dict(book.by_purpose(start, start + SETTLED)),
            later=dict(book.by_purpose(start + SETTLED, start + DAY)),
            planned_polls=planned,
            polls=polls,
            target=target,
            recordings_in_plan=recordings_per_day(base),
            intervals=intervals_of(coordinator),
            counts={str(key): value for key, value in counts.items()},
        )
        assert planned <= target, (planned, target)
        assert planned >= target - BORDER_SLACK, (planned, target)
        if reserve == PROPOSED_RESERVE:
            assert read_plan.O_RESERVE == PROPOSED_RESERVE
            assert most <= 0.6 * QUOTA, (most, dict(day))


# The requests of the day of the border plant with the first discovery and 4
# changes (OA-5a-N4-S21); a change of the plan or the plant changes it.
BORDER_DAY = 532


@pytest.mark.parametrize("delay", [0.0, 10.0, 20.0], ids=["0s", "10s", "20s"])
@multiday_run
async def test_oa_5a_n4_s21_the_day_does_not_depend_on_the_new_start(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    delay: float,
) -> None:
    """OA-5a-N4-S21 (RV-OA-LL round 6 W-1): the day of OA-P-01 K3 (border
    plant, first discovery, 4 changes, reserve 0.045 q) once with the new
    start of the source after the first discovery taking 0, 10 or 20 s
    longer: every run takes the same requests in its day, within 0.6 q.
    Before, the day took 641 or 642 instead of 569 requests when the new
    start took 9 to 17 s longer: a change read back outside the wake-ups
    moved the wake-ups against the deadlines of the groups, and a slot read
    went alone a wake-up before the main readings."""
    restart = connection_runtime.ConnectionRuntime.restart_source

    def slower(runtime: Any, context: Any, **options: Any) -> Any:
        if not delay:
            return restart(runtime, context, **options)
        runtime.hass.loop.call_later(
            delay, lambda: restart(runtime, context, **options)
        )
        return None

    monkeypatch.setattr(connection_runtime.ConnectionRuntime, "restart_source", slower)
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=border_plant(),
    ) as (harness, book):
        start = harness.clock.monotonic()
        servers = await day_with_writes(harness, 4, start)
        assert servers == ["open_web_api"] * 4
        most = assert_budget(book, harness, 0.8)
        day = book.by_purpose(start, start + DAY)
        report(f"OA-5a-N4-S21 {delay}", own=sum(day.values()), most_24h=most)
        assert sum(day.values()) == BORDER_DAY, dict(day)
        assert most <= 0.6 * QUOTA, (most, dict(day))


@multiday_run
async def test_oa_5a_n4_s24_the_hour_after_the_look_stays_within_the_reserve(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S24 (B2, K-1 of RV-OA-5a-N4): an OL entry whose local
    interface answers the paired readings in time (PairedLocal) starts the
    source anew with a plan that leaves them to the local access (after the
    first discovery, or at its one look at the local inventory when that
    came later). From that new start to one hour after it the
    entry sends no more than an hour of the new plan and the reserve of OL
    (start reads of the new source, no main reading twice), every request
    with its purpose and no 429; the new source does not look again and the
    paired readings stay shown from the local access."""
    plant = large_plant(heating=2, dhw=1, zones=0)
    local = PairedLocal(plant)
    looks: list[float] = []
    asked = managed_open_web_api.OpenWebApiSource.rebuild_read_plan
    async with long_run(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=plant,
        local=local,
    ) as (harness, book):
        reasons: list[tuple[float, str]] = []

        def note(source: Any, reason: str) -> bool:
            reasons.append((harness.clock.monotonic(), reason))
            if reason == managed_open_web_api.REBUILD_LOCAL_READINGS:
                looks.append(harness.clock.monotonic())
            return asked(source, reason)

        monkeypatch.setattr(
            managed_open_web_api.OpenWebApiSource, "rebuild_read_plan", note
        )
        start = harness.clock.monotonic()
        await run_for(harness, SETTLED, LOCAL_STEP)
        # The plan that leaves the paired readings out: built after the first
        # discovery when the local inventory came before it, else after the
        # look (the order of the two starts varies).
        assert reasons, "no new plan"
        look, reason = reasons[-1]
        assert reason in (
            managed_open_web_api.REBUILD_DISCOVERY,
            managed_open_web_api.REBUILD_LOCAL_READINGS,
        ), reasons
        assert len(looks) <= 1, reasons
        left = look + HOUR + STEP - harness.clock.monotonic()
        if left > 0:
            await run_for(harness, left, LOCAL_STEP)
        coordinator = running(harness)
        assert coordinator._built_skipped, "B2 left no paired reading out"
        counts = coordinator._owa_source.plan_counts(coordinator.gateway)
        plan = coordinator.read_plan
        per_hour = (
            daily_requests(plan.intervals, counts, plan.max_batch)
            + recordings_per_day(plan)
        ) / 24
        window = book.by_purpose(look, look + HOUR)
        report(
            "OA-5a-N4-S24",
            new_plan=reason,
            hour_after_look=dict(window),
            plan_per_hour=round(per_hour, 1),
            reserve=read_plan.OL_RESERVE * QUOTA,
        )
        assert window["none"] == 0, window
        assert too_many(harness.simulator, start) == 0
        assert sum(window.values()) <= per_hour + read_plan.OL_RESERVE * QUOTA, (
            dict(window),
            per_hour,
        )
        assert reasons[-1] == (look, reason), reasons
        assert coordinator._built_skipped <= shown_locally(coordinator, local)


# ------------------------------------------------------------------ OA-P-02
def answered_reads(local: PairedLocal, since: float = 0.0) -> int:
    """The reads of the local access of the paths its interface answers
    (from a time of the clock on); the probes of other paths (not found,
    asked again hours later) are no part of the plan of a day."""
    return sum(
        1
        for request, at in zip(local.reads, local.read_times, strict=True)
        if at >= since and request.path in local.answers
    )


def slowed(coordinator: Any) -> set[str]:
    """The readings the cloud reads at the slower rate of the plan because
    the entry shows them from the local access (a paired reading whose group
    is read more often than that rate; the others keep the rate of their
    group, coordinator._served_period)."""
    return set(coordinator._local_served)


def read_sooner_than_slowed(
    book: RequestBook, coordinator: Any, paths: Iterable[str], since: float
) -> dict[str, float]:
    """The readings of ``paths`` the cloud read again from ``since`` on
    sooner than the slower rate allows (one step of slack), with the
    shortest such gap in seconds."""
    found: dict[str, float] = {}
    for path in paths:
        period = coordinator._served_period(path)
        times = [
            row.at for row in book.gateway_rows() if path in (row.paths or (row.path,))
        ]
        gaps = [later - earlier for earlier, later in pairwise(times) if later >= since]
        if period is not None and gaps and min(gaps) < period.total_seconds() - STEP:
            found[path] = min(gaps)
    return found


def unexplained_cloud_reads(
    book: RequestBook,
    coordinator: Any,
    log: ServedLog,
    paths: Iterable[str],
    since: float,
) -> dict[str, list[float]]:
    """The cloud reads of ``paths`` from ``since`` on (times of the test
    clock) that came sooner than the slower rate allows (one step of slack)
    after a read while the reading was at that rate, without a reason: no
    exit of the reading from the slower rate in between whose local access
    failed or was not ready (ServedExit.explained). A late local value of a
    healthy access is no reason (RV-OA-LL round 4 K-1)."""
    found: dict[str, list[float]] = {}
    for path in paths:
        period = coordinator._served_period(path)
        if period is None:
            continue
        times = [
            row.at for row in book.gateway_rows() if path in (row.paths or (row.path,))
        ]
        for earlier, later in pairwise(times):
            if (
                later < since
                or later - earlier >= period.total_seconds() - STEP
                or not log.served_at(path, earlier)
            ):
                continue
            reasons = [
                gone
                for gone in log.exits
                if gone.path == path and earlier <= gone.at <= later
            ]
            if not any(gone.explained for gone in reasons):
                found.setdefault(path, []).append(later)
    return found


def shown_locally(coordinator: Any, local: PairedLocal) -> set[str]:
    """The paired readings the entry shows from the local access now."""
    return {
        path
        for path in local.answers
        if (shown := coordinator.display_snapshot(path)) is not None
        and str(shown.source) == "local"
    }


@multiday_run
async def test_oa_p02_a_day_in_ol_stays_within_a_quarter_of_q(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-02, AK-17: 24 h of an OL entry (K40, 2 heating circuits, the
    option "use local values" as stored by default) whose local interface
    answers the paired readings of the plant (PairedLocal, review W-1):
    every own request carries its purpose, no 429, within the limits of the
    gate, the readings the cloud reads at the slower rate of the plan
    (slowed, sampled every hour) are shown from the local access, none of
    them leaves that rate while the local access is healthy and ready (the
    day has no local outage: an exit then, also one with a late local value,
    is a fault, of the product or of the run; every exit is recorded in the
    pass that drops it, track_served_exits; RV-OA-LL round 4 K-1), the cloud
    reads none of them sooner than that rate without such a reason, and own
    requests stay at most 0.25 q in every window of 24 h (B2: the plan of OL
    leaves out only the paired paths the local access reads in time and the
    cloud skips)."""
    plant = large_plant(heating=2, dhw=1, zones=0)
    local = PairedLocal(plant)
    async with long_run(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=plant,
        local=local,
    ) as (harness, book):
        start = harness.clock.monotonic()
        await run_for(harness, SETTLED, LOCAL_STEP)
        # The source runs with the plan of its first complete discovery.
        coordinator = running(harness)
        log = track_served_exits(harness, coordinator, local, monkeypatch)
        # The readings read at the slower rate, once an hour: a reading the
        # local access shows only later, or not for a while, may be read by
        # the cloud at its own rate meanwhile.
        samples = [slowed(coordinator)]
        while (left := start + DAY - harness.clock.monotonic()) > 1e-6:
            await run_for(harness, min(HOUR, left), LOCAL_STEP)
            samples.append(slowed(coordinator))
        assert running(harness) is coordinator, "the source started again"
        served = set.intersection(*samples)
        too_soon = read_sooner_than_slowed(book, coordinator, served, start + SETTLED)
        ever = set.union(*samples) | {gone.path for gone in log.exits}
        unexplained = unexplained_cloud_reads(
            book, coordinator, log, ever, start + SETTLED
        )
        late = {
            path for row in book.gateway_rows(start + SETTLED) for path in row.paths
        }
        most = assert_budget(book, harness, 0.8)
        counts = coordinator._owa_source.plan_counts(coordinator.gateway)
        planned = daily_requests(
            coordinator.read_plan.intervals, counts, coordinator.read_plan.max_batch
        ) + recordings_per_day(coordinator.read_plan)
        cloud_paired = sorted(late & paired_paths(plant))
        report(
            "OA-P-02",
            purposes=dict(book.by_purpose()),
            most_24h=most,
            day_after_discovery=sliding_max(book.times(start + SETTLED))[0],
            planned_cloud=planned,
            intervals=intervals_of(coordinator),
            served=sorted(served),
            served_for_a_while=sorted(set.union(*samples) - served),
            cloud_paired=cloud_paired,
            local_reads=answered_reads(local, start + SETTLED),
            exits=[
                dict(dataclasses.asdict(gone), at=round(gone.at - start, 1))
                for gone in log.exits
            ],
            entries=[(round(at - start, 1), path) for at, path in log.entries],
            too_soon={path: round(gap, 1) for path, gap in too_soon.items()},
            unexplained={
                path: [round(at - start, 1) for at in times]
                for path, times in unexplained.items()
            },
        )
        assert served, "no paired reading is read at the slower rate"
        assert served <= shown_locally(coordinator, local), served
        healthy_exits = [
            (round(gone.at - start, 1), gone.path, gone.local_age)
            for gone in log.exits
            if not gone.explained
        ]
        assert healthy_exits == [], (
            "left the slower rate while the local access was healthy and ready"
            f" (time, path, age of the local value): {healthy_exits}"
        )
        assert unexplained == {}, unexplained
        assert most <= 0.25 * QUOTA, (most, planned, cloud_paired)


# OA-P-02 local: the hours of a run of L and of OL; counted are the hours in
# which the local access only reads its readings (no search in its catalog:
# every read is answered), from STEADY_FROM on, at least STEADY_HOURS of them.
LOCAL_HOURS = 8
STEADY_FROM = 3
STEADY_HOURS = 2
# OL reads locally at most this much more often than L (review B5; a refresh
# asked by every cycle, M-OA-LL-13 with about 2 % more, already fails).
LOCAL_ABOVE = 0.01
# OL reads locally at most this much less often than L.
LOCAL_BELOW = 0.01


def steady_rate(local: PairedLocal, start: float) -> tuple[float, list[int]]:
    """The answered local reads per hour in the hours without a search of the
    catalog (every read answered) from STEADY_FROM on, and the answered reads
    of every hour (the report)."""
    hourly: list[list[str]] = [[] for _ in range(LOCAL_HOURS)]
    for request, at in zip(local.reads, local.read_times, strict=True):
        index = int((at - start) // HOUR)
        if 0 <= index < LOCAL_HOURS:
            hourly[index].append(request.path)
    answered = [sum(path in local.answers for path in hour) for hour in hourly]
    steady = [
        count
        for index, (count, hour) in enumerate(zip(answered, hourly, strict=True))
        if index >= STEADY_FROM and hour and count == len(hour)
    ]
    assert len(steady) >= STEADY_HOURS, (answered, [len(hour) for hour in hourly])
    return sum(steady) / len(steady), answered


@multiday_run
async def test_oa_p02_ol_reads_locally_as_in_l(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-02, AK-17 (finding B5, review W-6): the local access of an OL
    entry reads its readings at least as often as the one of the same plant
    in L, less 1 %. Each mode runs LOCAL_HOURS in a Home Assistant and a
    folder of its own, twice, in both orders (L then OL, OL then L); compared
    are the answered local reads per hour in the hours without a search of
    the local catalog (L searches its whole catalog in the first hours and
    again now and then, OL only the paired readings: in those hours the two
    differ by design). OL may read locally more often than L (decision of
    the coordinator of 2026-12-28; the catalog row is adjusted at the gate
    G-W5), at most LOCAL_ABOVE more: a fault that lets OL read its readings
    locally many times as often still fails."""
    plant = default_gateway(GATEWAY_ID)
    rates: dict[str, list[float]] = {"L": [], "OL": []}
    hours: dict[str, list[list[int]]] = {"L": [], "OL": []}
    for run, order in enumerate((("L", "OL"), ("OL", "L")), start=1):
        for mode in order:
            hass_storage.clear()
            local = PairedLocal(plant)
            async with (
                fresh_home_assistant() as own,
                long_run(
                    own,
                    mode,
                    hass_storage=hass_storage,
                    tmp_path=tmp_path / f"{mode}-{run}",
                    monkeypatch=monkeypatch,
                    plant=copy.deepcopy(plant),
                    local=local,
                ) as (harness, book),
            ):
                start = harness.clock.monotonic()
                await run_for(harness, LOCAL_HOURS * HOUR, LOCAL_STEP)
                rate, answered = steady_rate(local, start)
                rates[mode].append(rate)
                hours[mode].append(answered)
                if mode == "L":
                    assert book.gateway_rows() == []
    drift = [(ol - lo) / lo for lo, ol in zip(rates["L"], rates["OL"], strict=True)]
    report("OA-P-02 local", rates=rates, hours=hours, drift=drift)
    assert min(rates["L"]) > 0, rates
    assert min(drift) >= -LOCAL_BELOW, (rates, drift)
    assert max(drift) <= LOCAL_ABOVE, (rates, drift)


def local_views(harness: ModeHarness) -> dict[str, tuple[float | None, bool]]:
    """Each reading of the local access of the entry: its interval (s) and
    whether it is current now."""
    assert harness.entry is not None
    runtime = harness.entry.runtime_data.connections
    views: dict[str, tuple[float | None, bool]] = {}
    for key in runtime.snapshot.bindings:
        state = runtime.local_state(key)
        if state is None:
            continue
        for view in state.resources:
            views[view.request.path] = (view.target_interval_seconds, view.available)
    return views


# ------------------------------------------------------------------ OA-P-04/19
def foreign_use(harness: ModeHarness, per_day: float) -> Callable[[], None]:
    """Another program with its own key at the gateway: ``per_day`` requests
    a day, spread evenly over the steps (called once per step)."""
    owed = [0.0]

    def step() -> None:
        owed[0] += per_day * STEP / DAY
        whole = int(owed[0])
        if whole:
            harness.simulator.consume_foreign(whole)
            owed[0] -= whole

    return step


async def run_with_foreign(
    harness: ModeHarness, seconds: float, per_day: float, check: Callable[[], None]
) -> None:
    """Run with the foreign use, ``check`` after each step."""
    use = foreign_use(harness, per_day)
    end = harness.clock.monotonic() + seconds
    while harness.clock.monotonic() < end - 1e-6:
        use()
        await harness.advance(STEP, step=STEP)
        check()


# OA-P-04: the foreign use at once (share of q).
FOREIGN_AT_ONCE = 0.3


@multiday_run
async def test_oa_p04_foreign_use_of_0_3_q_changes_nothing(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-04 (M-23), AK-18: 2 days of an O entry while another program
    uses 0.3 q a day at the same gateway, and once 0.3 q at once (after
    SETTLED): no 429 of own requests, the level stays normal, and the gate
    plans from the a of the answers (its estimate follows the bucket of the
    server with the foreign use, not only its own book): from one hour after
    the use at once to the end of the run at most 15 tokens apart. Without
    the use at once the bucket of the server stays full (0.3 q and the own
    requests take less than it refills), and an estimate from the own book
    alone would look right as well."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        levels: Counter[str] = Counter()
        drift: list[tuple[float, float]] = []
        burst = harness.clock.monotonic() + SETTLED
        taken = [False]

        def check() -> None:
            now = harness.clock.monotonic()
            if not taken[0] and now >= burst:
                harness.simulator.consume_foreign(round(FOREIGN_AT_ONCE * QUOTA))
                taken[0] = True
            current = gate(hass)
            view = None if current is None else current.view(GATEWAY_ID)
            assert view is not None
            levels[str(view.level)] += 1
            if not view.unknown:
                drift.append(
                    (now, view.available - harness.simulator.default_state()[0])
                )

        await run_with_foreign(harness, 2 * DAY, 0.3 * QUOTA, check)
        assert_budget(book, harness, 0.6)
        assert set(levels) == {str(Level.NORMAL)}, levels
        # The own book alone would show q less the own requests; the a of
        # the server also holds the foreign ones (the steps between answers
        # refill a few tokens, and the use at once shows at the next answer).
        assert taken[0] and drift
        after = [abs(value) for at, value in drift if at >= burst + HOUR]
        report(
            "OA-P-04",
            purposes=dict(book.by_purpose()),
            levels=dict(levels),
            drift=max(after),
            drift_last=max(abs(value) for _at, value in drift[-120:]),
        )
        assert max(after) <= 15, sorted(after)[-5:]


def web_access(harness: ModeHarness) -> str:
    """The key of the access of the Open Web API of the entry."""
    assert harness.entry is not None
    snapshot = harness.entry.runtime_data.connections.snapshot
    return str(
        next(key for key, item in snapshot.connections.items() if item.kind == WEB_KIND)
    )


def budget_hint(harness: ModeHarness) -> str | None:
    """The status line of the Open Web API access when it names the profile
    cloud_friendly while the entry runs the standard profile (plan 3.7,
    decision 0f no. 20: once foreign use lowers the bucket); None without."""
    assert harness.entry is not None
    key = web_access(harness)
    stored = harness.entry.options.get("connections", {}).get(key, {})
    assert stored.get("polling_profile", "standard") == "standard", stored
    line = connection_status.connection_description(harness.hass, harness.entry, key)
    named = connection_status._texts(harness.hass)["cloud_friendly"]
    return line if named in line else None


# OA-P-19: from this share of q foreign use a day the bucket falls (below
# it the server refills faster than the own and the foreign requests take).
HINT_SHARE = 0.7


def couple_clocks(harness: ModeHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    """couple_ha_time, and the timers of Home Assistant follow the test clock
    too: they compute their moment with time.time, so with the time of Home
    Assistant alone a timer would fire late (OA-P-19)."""
    couple_ha_time(harness, monkeypatch)
    bridge = harness.bridge

    def utcnow() -> datetime:
        return bridge.start + timedelta(seconds=bridge.elapsed)

    def stamp() -> float:
        return utcnow().timestamp()

    monkeypatch.setattr(ha_event, "time", types.SimpleNamespace(time=stamp))
    monkeypatch.setattr(ha_event, "time_tracker_timestamp", stamp)
    monkeypatch.setattr(ha_event, "time_tracker_utcnow", utcnow)


@pytest.mark.parametrize(
    ("share", "burst"),
    [
        pytest.param(0.6, 0.0, id="0.6"),
        pytest.param(0.8, 0.0, id="0.8"),
        pytest.param(0.8, 0.88, id="0.8-after-0.88"),
    ],
)
@multiday_run
async def test_oa_p19_heavy_foreign_use_for_three_days(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    share: float,
    burst: float,
) -> None:
    """OA-P-19, AK-18: 3 days of an O entry while another program uses 0.6 q
    or 0.8 q a day: no 429 of own requests, no entity becomes unavailable,
    and the status line of the access shows a state other than starting.
    It names the profile cloud_friendly where the foreign use lowers the
    bucket (plan 3.7, decision 0f no. 20): under 0.8 q a day and after a
    burst. 0.6 q a day stays below the refill rate: the bucket stays full,
    the foreign use is invisible in the headers and costs nothing, so the
    level stays normal and no hint shows. 0.8 q alone leaves the bucket
    above 0.3 q for 3 days (it falls by about 0.1 q a day), so the third
    run starts after the other program took 0.88 q at once: the level
    reaches critical and the main readings keep at least 3 main intervals
    apart there (less half a wake-up, plan 3.7) and at most 3 main intervals
    and a wake-up, shorter than their validity: the settings, spaced by an
    hour in critical and read first, do not hold them back (RV-OA-LL round
    9). The time of Home Assistant and its timers follow the test clock
    (couple_clocks), so a value whose validity ends does become unavailable
    and no timer fires late."""
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        prepare=lambda harness: couple_clocks(harness, monkeypatch),
    ) as (harness, book):
        assert harness.entry is not None
        levels: list[tuple[float, str]] = []

        def check() -> None:
            current = gate(hass)
            view = None if current is None else current.view(GATEWAY_ID)
            assert view is not None
            levels.append((harness.clock.monotonic(), str(view.level)))

        await run_for(harness, SETTLED)
        if burst:
            harness.simulator.consume_foreign(round(burst * QUOTA))
        with unavailable_entities(hass, harness.entry.entry_id) as went:
            await run_with_foreign(harness, 3 * DAY, share * QUOTA, check)
        assert_budget(book, harness, 0.8)
        main = main_interval(running(harness))
        critical = [at for at, level in levels if level == str(Level.CRITICAL)]
        moments = [at for at, _level in levels]

        def level_at(moment: float) -> str | None:
            """The level the gate showed last before ``moment``."""
            index = bisect.bisect_right(moments, moment) - 1
            return levels[index][1] if index >= 0 else None

        core = readings(
            [row.at for row in book.rows if row.purpose == str(Purpose.POLL_CORE)]
        )
        # A reading admitted in critical keeps its spacing to the reading
        # before it, whatever the level then.
        spacing = [
            later - earlier
            for earlier, later in pairwise(core)
            if level_at(later) == str(Level.CRITICAL)
        ]
        assert went == set(), sorted(went)
        key = web_access(harness)
        line = connection_status.connection_description(hass, harness.entry, key)
        state = connection_status.access_status(harness.entry, key).state
        hint = budget_hint(harness)
        report(
            f"OA-P-19 {share} after {burst}",
            purposes=dict(book.by_purpose()),
            levels=dict(Counter(level for _at, level in levels)),
            critical_spacing=sorted(spacing)[:5],
            critical_spacing_most=sorted(spacing)[-3:],
            main=main,
            unavailable=sorted(went),
            status_line=line,
        )
        assert state != "starting", line
        if share < HINT_SHARE and not burst:
            # Below the refill rate the bucket stays full: the foreign use
            # is invisible in the headers and costs nothing, no hint.
            assert {level for _at, level in levels} == {str(Level.NORMAL)}, Counter(
                level for _at, level in levels
            )
            assert hint is None, line
            return
        assert hint is not None, (
            "the status line of the access does not name the profile"
            f" cloud_friendly under {share} q foreign use a day: {line!r}"
        )
        if burst:
            assert critical, Counter(level for _at, level in levels)
            assert spacing, "no main reading in critical"
            assert min(spacing) >= 3 * main - STEP / 2, sorted(spacing)[:5]
            wake = running(harness).read_plan.wake_interval.total_seconds()
            assert max(spacing) <= 3 * main + wake, sorted(spacing)[-5:]


# ------------------------------------------------------------------ OA-P-05/21
PRODUCT_FILES = f"*{Path('custom_components', 'bosch_buderus_heating')}*"
WEEK_STEP = 300.0
# OA-P-21: steps of 5 minutes and 4 frames (review W-4; tracing every
# allocation makes the week take about 24 min, so the slots of M-63 are
# checked by OA-P-05 as well), the warm-up to the end of day 3 (a whole day
# after the first new start).
MEMORY_STEP = 300.0
MEMORY_FRAMES = 4
WARM_UP_DAYS = 3
# The energy assessments kept (energy_contracts._MAX_ASSESSED, 256 in the
# product): each keeps its resource with the parsed answer, and the cache
# fills by about 24 a day, so with 256 it would still grow after the
# warm-up; 16 are full within the first day.
ASSESSED_KEEP = 16
# The hours of one series in the ledger: its window (HOUR_KEEP) and the day
# until the next pruning.
LEDGER_HOURS_BOUND = round(ledger.HOUR_KEEP / HOUR) + 24
# The days of one series in the ledger: its window (DAY_KEEP) and the day
# until the next pruning.
LEDGER_DAYS_BOUND = ledger.DAY_KEEP.days + 1


# OA-P-21 (RV-OA-LL round 7 W-2): all traced memory without the
# allocations of the tests and of their tools (the mocks, the log records,
# the tracebacks they keep) drifts at most this many bytes from the end of
# the warm-up to the end of day 7. An absolute bound: the share depends on
# what a worker loaded before (about 30 MB traced alone, 7 MB in a worker
# of pytest-xdist).
TOTAL_DRIFT_BYTES = 1_000_000
TEST_FRAMES = tuple(
    tracemalloc.Filter(False, pattern, all_frames=True)
    for pattern in (
        f"*{os.sep}tests{os.sep}*",
        f"*{os.sep}unittest{os.sep}mock.py",
        f"*{os.sep}traceback.py",
        f"*{os.sep}logging{os.sep}*",
    )
)
# Snapshots at each measure; the smallest counts (objects that live only
# briefly are gone in one of them).
MEMORY_SNAPSHOTS = 2
# OA-P-21 (RV-OA-LL round 8 KL-1): the integration grows by at most this
# many bytes from the end of the warm-up to the end of day 7 (measured: 32
# to 95 KB, two new starts with 14 series each; 5 % of the memory of the
# integration traced in a run alone).
GROWTH_BYTES = 256 * 1024


# The mocks of the store the test plugin of 2026.5 keeps a record in.
STORE_MOCKS = ("_async_write_data", "_async_load", "async_remove")
# At most this many objects are walked for the path of a manager held too long.
PATH_LIMIT = 4_000_000


def forget_store_writes() -> None:
    """Empty the record of the store writes of the test plugin, if it keeps
    one: the plugin of Home Assistant 2026.5 patches Store._async_write_data
    with a mock (autospec) whose list of calls holds every payload written,
    a copy of each state of the stores the integration builds, so the
    traced memory of the integration would grow by each write of the week
    (RV-OA-LL round 8 W-2; the plugin of 2026.12 writes without a mock).
    Only the long run of the memory empties it, once a day, with the
    records of the other mocks of the store the plugin keeps (the loads and
    removals, RV-OA-LL round 9 B)."""
    for name in STORE_MOCKS:
        patched: Any = getattr(storage.Store, name, None)
        if isinstance(patched, NonCallableMock) or isinstance(
            getattr(patched, "mock", None), NonCallableMock
        ):
            patched.reset_mock()


def held_managers(
    hass: HomeAssistant,
) -> tuple[int, list[str], list[tuple[bool, bool]]]:
    """The recordings managers alive after a collection and, if one of them
    no longer serves the gateway, the path to it from the loaded modules and
    for each such one whether it is stopped and belongs to the Home
    Assistant of this test (RV-OA-LL round 9 B: a run holds one;
    another holds a run before). Only weak references outlive this call, so
    the test holds none of them."""
    gc.collect()
    alive = [
        weakref.ref(held)
        for held in gc.get_objects()
        if issubclass(type(held), RecordingsManager)
    ]
    serving = manager_of_gateway(hass, GATEWAY_ID)
    older = [ref() for ref in alive]
    held_on = [held for held in older if held is not None and held is not serving]
    del older, serving
    path = path_from_modules(held_on[0]) if held_on else []
    return len(alive), path, [(held.stopped, held.hass is hass) for held in held_on]


def path_from_modules(target: object) -> list[str]:
    """The shortest chain of references from a loaded module to target, each
    step as its type (a module by its name, a key of a dict by the key); empty
    if none within PATH_LIMIT objects (RV-OA-LL round 9 B)."""
    found = id(target)
    # The frames of this call and its callers hold target themselves.
    own: set[int] = set()
    frame: types.FrameType | None = sys._getframe()
    while frame is not None:
        own.add(id(frame))
        frame = frame.f_back
    parents: dict[int, tuple[int, object]] = {}
    queue: deque[object] = deque()
    for module in list(sys.modules.values()):
        if module is not None and id(module) not in parents:
            parents[id(module)] = (0, module)
            queue.append(module)
    while queue and found not in parents and len(parents) < PATH_LIMIT:
        held = queue.popleft()
        if id(held) in own:
            continue
        for referent in gc.get_referents(held):
            if id(referent) not in parents:
                parents[id(referent)] = (id(held), referent)
                queue.append(referent)
    queue.clear()
    chain: list[object] = []
    step = found if found in parents else 0
    while step:
        parent, held = parents[step]
        chain.append(held)
        step = parent
    parents.clear()
    chain.reverse()
    return [step_name(held, after) for held, after in pairwise([*chain, None])]


def step_name(held: object, after: object) -> str:
    """One step of path_from_modules."""
    if isinstance(held, types.ModuleType):
        return f"module {held.__name__}"
    if isinstance(held, dict) and after is not None:
        keys = [key for key, value in held.items() if value is after]
        return f"dict[{keys[0]!r}]" if keys else "dict"
    name = getattr(type(held), "__qualname__", type(held).__name__)
    qualified = getattr(held, "__qualname__", None)
    return f"{name} {qualified}" if isinstance(qualified, str) else name


def held_memory(snapshot: tracemalloc.Snapshot) -> int:
    """Bytes of the live allocations without a frame in the tests or their
    tools (TEST_FRAMES)."""
    filtered = snapshot.filter_traces(list(TEST_FRAMES))
    return sum(stat.size for stat in filtered.statistics("filename"))


def product_memory(snapshot: tracemalloc.Snapshot) -> int:
    """Bytes of the live allocations with a frame in the integration."""
    filtered = snapshot.filter_traces(
        [tracemalloc.Filter(True, PRODUCT_FILES, all_frames=True)]
    )
    return sum(stat.size for stat in filtered.statistics("filename"))


@multiday_run
async def test_oa_p05_a_week_with_restarts_and_writes(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-05 (M-03), AK-19: 7 days of an O entry with 4 changes a day and
    3 new starts of Home Assistant: no window of 24 h over 0.8 q, no 429;
    after each start the book of the gateway comes back from the store (it
    holds the requests of the last 24 h) and the estimate follows the a of
    the first answers; the book keeps at most 97 slots; no day reads more
    recordings than the plan allows (recordings_by_day). Steps of 5 minutes
    (the ordered bridge fires each timer at its own test time)."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        start = harness.clock.monotonic()
        restored: list[tuple[int, float]] = []
        servers: list[str | None] = []
        slots: list[int] = []
        for day in range(7):
            servers += await day_with_writes(harness, 4, start + day * DAY, WEEK_STEP)
            current = gate(hass)
            day_view = None if current is None else current.view(GATEWAY_ID)
            assert day_view is not None
            slots.append(day_view.book_slots)
            if day in (1, 3, 5):
                now = harness.clock.monotonic()
                # The oldest slot of the book (15 min) may have gone.
                sent = len(book.times(now - DAY + 900, now))
                await restart_home_assistant(harness)
                restored.append((sent, sum(gate_book(hass).values())))
        recorded = recordings_by_day(harness)
        report(
            "OA-P-05",
            recordings_by_day=recorded,
            most_24h=sliding_max(book.times())[0],
            purposes=dict(book.by_purpose()),
            restored=restored,
            slots=slots,
        )
        # The book of the gateway keeps at most 97 slots (as OA-P-21, M-63).
        assert max(slots) <= 97, slots
        assert servers == ["open_web_api"] * 28
        assert_budget(book, harness, 0.8)
        assert all(kept >= sent for sent, kept in restored), restored
        current = gate(hass)
        view = None if current is None else current.view(GATEWAY_ID)
        assert view is not None and not view.unknown
        assert abs(view.available - harness.simulator.default_state()[0]) <= 15


@week_run
async def test_oa_p21_a_week_holds_its_memory(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-P-21 (M-63), AK-56: 7 days of an O entry with 4 changes a day and
    3 new starts of Home Assistant: the book of the gateway keeps at most 97
    slots, and after the warm-up (the end of day 3, a whole day after the
    first new start) to the end of day 7 the part of the traced memory with
    one of its 4 innermost frames in the integration grows by at most
    256 KB (review W-4; RV-OA-LL round 8 KL-1: a share would depend on the
    worker as well), and all traced memory without a frame in the tests, in
    unittest.mock, traceback or logging by at most 1 MB (RV-OA-LL round 7
    W-2: a share would depend on what the worker loaded before); measured
    after a collection before a new start, the smaller of two snapshots.

    What is kept on purpose is no drift: the recordings run on the test
    clock and its date (OA-T1d; 14 series at each start, 7 in the daily run
    at 01:20, no day above reads_per_day), so the hours of the ledger stay
    within their window (HOUR_KEEP), and its days and the recorded days of
    the performance history grow by a day each day, each within its window
    (DAY_KEEP; from 1 January of the year before), and the cache of the
    energy assessments keeps 16 instead of 256 (ASSESSED_KEEP), so it is
    full before the warm-up ends and never holds more; the requests the
    simulator and the book of the run keep are dropped before each measurement; the
    log keeps no record below WARNING (the test plugin logs every written
    store at DEBUG, and its records would hold each copy, review B6).
    Steps of 5 minutes (MEMORY_STEP)."""
    for name in (None, INTEGRATION, "pytest_homeassistant", "homeassistant"):
        caplog.set_level(logging.WARNING, logger=name)
    monkeypatch.setattr(energy_contracts, "_MAX_ASSESSED", ASSESSED_KEEP)
    totals: list[int] = []
    traced: list[int] = []
    samples: list[int] = []
    slots: list[int] = []
    sizes: list[dict[str, int]] = []
    managers: list[int] = []
    manager_paths: list[list[str]] = []
    managers_stopped: list[list[tuple[bool, bool]]] = []
    snapshots: list[tracemalloc.Snapshot] = []
    purposes: Counter[str] = Counter()
    recorded: dict[str, int] = {}
    # Traced from before the first start: what the setup builds is held too,
    # with the web catalogs a worker may hold from another test already.
    monkeypatch.setattr(_spec_catalog, "_LOADED", {})
    tracemalloc.start(MEMORY_FRAMES)
    try:
        async with long_run(
            hass,
            "O",
            hass_storage=hass_storage,
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
        ) as (harness, book):
            start = harness.clock.monotonic()
            for day in range(7):
                await day_with_writes(harness, 4, start + day * DAY, MEMORY_STEP)
                current = gate(hass)
                view = None if current is None else current.view(GATEWAY_ID)
                assert view is not None
                slots.append(view.book_slots)
                purposes.update(book.by_purpose())
                for day_of, reads in recordings_by_day(harness).items():
                    recorded[day_of] = recorded.get(day_of, 0) + reads
                book.rows.clear()
                harness.simulator.journal.clear()
                caplog.clear()
                forget_store_writes()
                if day >= WARM_UP_DAYS - 1:
                    # Measured before a new start: right after one the
                    # buffers of the new run are still empty.
                    taken: list[tuple[int, tracemalloc.Snapshot]] = []
                    for _ in range(MEMORY_SNAPSHOTS):
                        for _turn in range(3):
                            await asyncio.sleep(0)
                        gc.collect()
                        snapshot = tracemalloc.take_snapshot()
                        taken.append((held_memory(snapshot), snapshot))
                    held, snapshot = min(taken, key=lambda item: item[0])
                    del taken
                    traced.append(tracemalloc.get_traced_memory()[0])
                    totals.append(held)
                    samples.append(product_memory(snapshot))
                    sizes.append(held_sizes(harness))
                    count, path, stopped = held_managers(hass)
                    managers.append(count)
                    managers_stopped.append(stopped)
                    if path:
                        manager_paths.append(path)
                    # The first and the last are compared.
                    snapshots.append(snapshot)
                    del snapshots[1:-1]
                if day in (1, 3, 5):
                    await restart_home_assistant(harness)
    finally:
        tracemalloc.stop()
    total_drift = totals[-1] - totals[0]
    growth = samples[-1] - samples[0]
    product = [tracemalloc.Filter(True, PRODUCT_FILES, all_frames=True)]
    grown = (
        snapshots[-1]
        .filter_traces(product)
        .compare_to(snapshots[0].filter_traces(product), "traceback")
    )
    report(
        "OA-P-21",
        purposes=dict(purposes),
        recordings_by_day=recorded,
        traced=traced,
        total=totals,
        total_drift=total_drift,
        memory=samples,
        growth=growth,
        growth_share=round(growth / samples[0], 4),
        slots=slots,
        sizes=sizes,
        managers=managers,
        manager_paths=manager_paths,
        managers_stopped=managers_stopped,
        grown=[
            (stat.size_diff, stat.count_diff, [str(frame) for frame in stat.traceback])
            for stat in grown[:12]
        ],
    )
    assert max(slots) <= 97, slots
    limit = OPEN_WEB_API_RECORDINGS.reads_per_day
    assert limit is not None and max(recorded.values(), default=0) <= limit, recorded
    # The bounded structures stay within their bound, and hold something.
    hours = [size["ledger_hours"] for size in sizes]
    assert min(hours) > 0 and max(hours) <= LEDGER_HOURS_BOUND, sizes
    assert max(size["assessed"] for size in sizes) <= ASSESSED_KEEP, sizes
    # Kept on purpose: the days of the ledger and of the performance history
    # stay within their windows, the data of the entry as large as at the
    # end of the warm-up.
    for key in ("recorded_days", "ledger_days"):
        assert all(0 < size[key] <= size[f"{key}_bound"] for size in sizes), (
            key,
            sizes,
        )
    assert {size["data"] for size in sizes} == {sizes[0]["data"]}, sizes
    assert total_drift <= TOTAL_DRIFT_BYTES, (
        f"all traced memory without the tests drifts {total_drift} bytes from"
        f" the end of day {WARM_UP_DAYS} to the end of day 7"
        f" ({totals[0]} -> {totals[-1]} bytes)"
    )
    assert growth <= GROWTH_BYTES, (
        f"the integration holds {growth} bytes more at the end of day 7 than at"
        f" the end of day {WARM_UP_DAYS} ({samples[0]} -> {samples[-1]} bytes)"
    )


def held_sizes(harness: ModeHarness) -> dict[str, int]:
    """The size of the structures of the entry that keep a window of data:
    the most hours of one series of the recordings ledger (kept HOUR_KEEP),
    the series and the recorded days of the performance history, the data
    of the entry and the energy assessments kept."""
    assert harness.entry is not None
    coordinator = running(harness)
    engine = performance_history.existing_engine(
        harness.hass, harness.entry.entry_id, GATEWAY_ID
    )
    recorded = 0 if engine is None else sum(map(len, engine._recorded.values()))
    today = dt_util.as_local(harness.clock.now()).date()
    # Each series of the performance history holds the days from 1 January
    # of the year before to yesterday.
    window = (today - performance_history.history_start(today)).days
    series = 0 if engine is None else len(engine._recorded)
    manager = manager_of_gateway(harness.hass, GATEWAY_ID)
    ledgers = [] if manager is None else list(manager.ledgers.values())
    return {
        "ledger_hours": max((len(item.hours) for item in ledgers), default=0),
        "ledger_days": sum(len(item.days) for item in ledgers),
        "ledger_days_bound": len(ledgers) * LEDGER_DAYS_BOUND,
        "ledgers": len(ledgers),
        "recorded_days": recorded,
        "recorded_days_bound": series * window,
        "data": len(coordinator.data or {}),
        "assessed": len(energy_contracts._ASSESSED),
    }


# ------------------------------------------------------------------ OA-P-13/14
@multiday_run
async def test_oa_p13_update_entity_every_minute_for_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-13 (M-36), AK-22: 24 h of an O entry with update_entity on a
    sensor every minute: the refreshes ask with the purpose explicit (never
    as a write), no 429, at most one full reading per main interval, and
    within 0.6 q (the explicit readings leave out what the cycle read within
    the spacing of the gate)."""
    assert await async_setup_component(hass, "homeassistant", {})
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        assert harness.entry is not None
        await run_for(harness, SETTLED)
        sensor = next(
            item.entity_id
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == harness.entry.entry_id
            and item.domain == "sensor"
            and hass.states.get(item.entity_id) is not None
        )
        start = harness.clock.monotonic()
        while harness.clock.monotonic() < start + DAY:
            await hass.services.async_call(
                "homeassistant", "update_entity", {"entity_id": sensor}, blocking=True
            )
            await harness.advance(STEP, step=STEP)
        coordinator = running(harness)
        main = main_interval(coordinator)
        purposes = book.by_purpose(start)
        assert purposes[str(Purpose.EXPLICIT)] > 0, purposes
        assert purposes[str(Purpose.WRITE)] == 0, purposes
        most = assert_budget(book, harness, 0.8)
        wanted = set(main_paths(coordinator))
        full = readings(
            [
                row.at
                for row in book.gateway_rows(start)
                if row.purpose in (str(Purpose.POLL_CORE), str(Purpose.EXPLICIT))
                and set(row.paths) & wanted
            ]
        )
        report(
            "OA-P-13",
            purposes=dict(purposes),
            most_24h=most,
            readings=len(full),
            main=main,
        )
        assert len(full) <= DAY / main + 1, (len(full), main)
        assert most <= 0.6 * QUOTA, (most, dict(purposes))


async def write_flags(harness: ModeHarness) -> list[dict[str, Any]]:
    """F-36 (AENDERUNGEN 0f no. 24): the entries "writes" of the accesses
    with a key in the diagnostics of the entry, per binding the writes of
    24 h and whether they passed the write target."""
    assert harness.entry is not None
    data = await diagnostics.async_get_config_entry_diagnostics(
        harness.hass, harness.entry
    )
    return [row for access in data["connections"] for row in access.get("writes", ())]


@multiday_run
async def test_oa_p14_ninety_six_changes_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-P-14 (with OA-P-13 in AK-22): 24 h of an O entry with 96 changes of
    a control: every change reaches the Open Web API, no 429 of the rule
    default, within 0.8 q; the writes pass the write target (0.15 q) and the
    main readings are thinned then (fewer than one per main interval); the
    diagnostics name the writes of 24 h of the binding and that they passed
    the write target (F-36, AENDERUNGEN 0f no. 24)."""
    caplog.set_level(logging.INFO, logger=INTEGRATION)
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        start = harness.clock.monotonic()
        servers = await day_with_writes(harness, 96, start)
        current = gate(hass)
        assert current is not None
        above = current.write_target_exceeded(GATEWAY_ID)
        purposes = book.by_purpose(start)
        main = main_interval(running(harness))
        core = readings(
            [row.at for row in book.gateway_rows(start) if row.purpose == "poll_core"]
        )
        report(
            "OA-P-14",
            purposes=dict(purposes),
            above_target=above,
            core_readings=len(core),
            main=main,
            servers=dict(Counter(servers)),
        )
        assert set(servers) == {"open_web_api"}, Counter(servers)
        assert_budget(book, harness, 0.8)
        assert purposes[str(Purpose.WRITE)] >= 96
        assert above
        assert len(core) < DAY / main, (len(core), main)
        flags = await write_flags(harness)
        assert len(flags) == 1 and set(flags[0]) == {
            "binding",
            "writes_24h",
            "above_write_target",
        }, flags
        assert flags[0]["binding"] == 1 and flags[0]["above_write_target"] is True
        assert 0.15 * QUOTA <= flags[0]["writes_24h"] <= purposes[str(Purpose.WRITE)]


# ------------------------------------------------------------------ OA-P-16
@multiday_run
async def test_oa_p16_five_reloads_in_ten_minutes(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-16, AK-23: 5 reloads of an O entry within 10 minutes, then a
    day: every start reading asks the gate (a ticket with its purpose) and
    is booked there as sent, read purposes at most 0.75 q in
    24 h, no 429; after the last reload every group has a value within one
    main interval."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        assert harness.entry is not None
        await run_for(harness, SETTLED)
        storm = harness.clock.monotonic()
        for _ in range(5):
            await hass.config_entries.async_reload(harness.entry.entry_id)
            await hass.async_block_till_done()
            await harness.sources_started()
            await run_for(harness, 120)
        main = main_interval(running(harness))
        await run_for(harness, main)
        coordinator = running(harness)
        empty = {
            str(group): [path for path in paths if path not in coordinator.data]
            for group, paths in coordinator._paths_by_group.items()
        }
        assert {group: paths for group, paths in empty.items() if paths} == {}
        counted = {
            key: float(value) for key, value in book.by_purpose(storm - DAY).items()
        }
        booked = gate_book(hass)
        assert booked == counted
        await run_for(harness, storm + DAY - harness.clock.monotonic())
        most = assert_budget(book, harness, 0.8)
        reads = [row.at for row in book.gateway_rows() if row.purpose in READ_PURPOSES]
        report(
            "OA-P-16",
            purposes=dict(book.by_purpose()),
            most_24h=most,
            most_reads=sliding_max(reads)[0],
            storm=dict(book.by_purpose(storm, storm + 600 + main)),
        )
        assert sliding_max(reads)[0] <= 0.75 * QUOTA


# ------------------------------------------------------------------ OA-P-20
BLOCKADE = 0.1
# A note of asyncio's debug mode measures wall time (a loaded machine
# stretches it): a note above this many seconds is a blockade whatever the
# load.
WALL_BLOCKADE = 1.0
# The one callback of the performance history that may hold the loop
# (finding B7, outside OA): its refresh loads the recorded days in the loop.
HISTORY_CALLBACKS = (
    "PerformanceHistory.async_refresh",
    "PerformanceHistory._recordings_updated",
)
HISTORY_LIMIT = 0.3


def history_callback(entry: SlowCallback) -> bool:
    """A slow callback of the performance history within its limit."""
    return entry.normalized <= HISTORY_LIMIT and any(
        name in entry.handle for name in HISTORY_CALLBACKS
    )


@multiday_run
async def test_oa_p20_no_callback_blocks_the_loop(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-P-20 (M-62), AK-55: 6 h of an O entry in asyncio debug mode with
    its start, discovery, a change and a reload, the setup, the reload and
    the start of the sources each in a task of its own (review W-3): no
    callback of the loop blocks it over 100 ms of its own time, normalized
    by a reference work measured right after it (a loaded machine computes
    slower; a sleep or a wait for I/O counts in full), and none does so
    over 50 ms twice (RV-OA-LL round 5 W-1, round 6 KL-3); the collections
    of the garbage collector count as part of the callback they ran in and
    are reported apart (round 8 W-1), the objects of earlier tests of the
    worker are frozen out of them (round 7 W-1); no note of asyncio reports one over
    1 s of wall time, and the web catalogs load only in the import
    executor, never in the loop. The one exception is
    the refresh of the performance history (finding B7, outside OA): up to
    0.3 s, a known gap when it shows."""
    loaded: list[bool] = []
    load = _spec_catalog.load_web_catalog

    def spy(profile: Any) -> Any:
        loaded.append(threading.current_thread() is threading.main_thread())
        return load(profile)

    monkeypatch.setattr(_spec_catalog, "load_web_catalog", spy)
    # A worker that ran another test holds the catalogs already: this run
    # loads them as a new start of Home Assistant does.
    monkeypatch.setattr(_spec_catalog, "_LOADED", {})
    caplog.set_level(logging.WARNING, logger="asyncio")
    loop = asyncio.get_running_loop()
    debug, slow_after = loop.get_debug(), loop.slow_callback_duration
    loop.set_debug(True)
    loop.slow_callback_duration = BLOCKADE
    try:
        # What earlier tests of the worker left is kept out of the
        # collections of this run (RV-OA-LL round 7 W-1).
        with frozen_heap(), slow_callbacks(BLOCKADE) as slow:
            async with long_run(
                hass,
                "O",
                hass_storage=hass_storage,
                tmp_path=tmp_path,
                monkeypatch=monkeypatch,
                own_task=True,
            ) as (harness, book):
                assert harness.entry is not None
                await run_for(harness, 2 * HOUR)
                call = harness.control_write()
                assert call is not None
                await harness.write(*call)
                await own_task(hass.config_entries.async_reload(harness.entry.entry_id))
                await hass.async_block_till_done()
                await own_task(harness.sources_started())
                await run_for(harness, 4 * HOUR)
                assert book.by_purpose()[str(Purpose.DISCOVERY)] > 0
    finally:
        loop.set_debug(debug)
        loop.slow_callback_duration = slow_after
    noted = [
        record.getMessage()[:300]
        for record in caplog.records
        if record.name == "asyncio" and " took " in record.getMessage()
    ]
    report(
        "OA-P-20",
        slow=slow[:10],
        asyncio_notes=noted[:10],
        catalogs=loaded,
        collections=slow.collections,
        collected=round(slow.collected, 3),
        longest_collection=round(slow.longest_collection, 4),
    )
    assert loaded, "no web catalog was loaded"
    assert not any(loaded), "a web catalog was loaded in the event loop"
    blocking = blockades(
        (entry for entry in slow if not history_callback(entry)), BLOCKADE
    )
    assert blocking == [], blocking
    walled = [note for note in noted if wall_seconds(note) > WALL_BLOCKADE]
    assert walled == [], walled
    history = [entry for entry in slow if history_callback(entry)]
    if history:
        # Seen in one of four runs (131 ms): the finding is reported when it
        # shows, every other callback stays strict.
        known_gap(
            False,
            f"{HISTORY_BACKLOG} (finding B7 of OA-LL)",
            f"the refresh of the performance history held the loop"
            f" {history[0].normalized} s ({history[0].handle[:120]})",
        )


def wall_seconds(note: str) -> float:
    """The seconds of a note of asyncio's debug mode ("... took 0.123
    seconds")."""
    words = note.split(" took ", 1)[-1].split()
    try:
        return float(words[0])
    except IndexError, ValueError:
        return 0.0


@multiday_run
async def test_oa_p20_the_performance_history_loads_its_days_quickly(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-20, AK-55 (finding B7, review): the performance history of an
    O entry loads its recorded days in the event loop (_load_recordings,
    run by its hourly refresh and by each update of the recordings): with
    the recorded days of the simulator (far more than a week) it takes at
    most 100 ms of CPU time, the limit of a blockade (the least of 5 loads;
    CPU time of the thread: a loaded machine does not count). The callback
    of P-20 that held the loop 131 ms once is no load this long; a longer
    one belongs to the backlog of the performance history (outside OA:
    every access with performance statistics loads the same way)."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, _book):
        assert harness.entry is not None
        await run_for(harness, SETTLED)
        engine = performance_history.existing_engine(
            hass, harness.entry.entry_id, GATEWAY_ID
        )
        assert engine is not None and engine._view is not None
        today = engine.today()
        took = []
        for _ in range(5):
            began = time.thread_time()
            engine._load_recordings(today)
            took.append(time.thread_time() - began)
        days = max(map(len, engine._recorded.values()), default=0)
        report("OA-P-20 history", cpu=took, recorded_days=days)
        assert days >= 7, "less than a week of recorded days loaded"
        assert min(took) <= BLOCKADE, (
            f"{HISTORY_BACKLOG} (finding B7 of OA-LL): the performance history"
            f" loads {days} recorded days in the event loop with"
            f" {min(took) * 1000:.0f} ms of CPU time"
        )


# ------------------------------------------------------------------ OA-P-23
@multiday_run
async def test_oa_p23_a_day_without_the_local_access_in_ol(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-23, AK-61: an OL entry whose local interface answers the paired
    readings of the plant (PairedLocal) and then fails for 24 h: the Open
    Web API keeps reading within 0.6 q in every window of 24 h, no 429, the
    main readings at least every second main interval, and it reads the
    readings it read at the slower rate before (slowed, review W-1); once
    the local access is back, from one main interval on the cloud reads none
    of them again and sends no more requests than before the outage in the
    same number of main intervals (the OL profile)."""
    plant = default_gateway(GATEWAY_ID)
    local = PairedLocal(plant)
    async with long_run(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        plant=plant,
        local=local,
    ) as (harness, book):
        await run_for(harness, SETTLED, LOCAL_STEP)
        coordinator = running(harness)
        main = main_interval(coordinator)
        served = slowed(coordinator)
        settled = harness.clock.monotonic()
        await run_for(harness, AFTER_RETURN * main, LOCAL_STEP)
        outage = harness.clock.monotonic()
        local.down = True
        await run_for(harness, DAY, LOCAL_STEP)
        local.down = False
        back = harness.clock.monotonic()
        await run_for(harness, (AFTER_RETURN + 1) * main, LOCAL_STEP)
        end = harness.clock.monotonic()

        def read(since: float, until: float) -> set[str]:
            return {
                path for row in book.gateway_rows(since, until) for path in row.paths
            }

        before = book.gateway_rows(settled, outage)
        after = book.gateway_rows(back + main, end)
        paired_before = read(settled, outage) & served
        paired_during = read(outage, back) & served
        paired_after = read(back + main, end) & served
        most = assert_budget(book, harness, 0.6)
        gaps = freshness_gaps(
            harness.simulator, main_paths(coordinator), since=outage, until=back
        )
        report(
            "OA-P-23",
            purposes=dict(book.by_purpose()),
            most_24h=most,
            requests={"before": len(before), "after": len(after)},
            served=sorted(served),
            paired={
                "before": sorted(paired_before),
                "during": sorted(paired_during),
                "after": sorted(paired_after),
            },
            oldest_main=max(gaps.values()) if gaps else None,
            local_failures=local.failed,
            main=main,
        )
        assert served, "no paired reading is read at the slower rate"
        assert served <= shown_locally(coordinator, local), served
        assert paired_before == set(), sorted(paired_before)
        assert local.failed > 0
        assert gaps and max(gaps.values()) <= 2 * main, gaps
        assert paired_during == served, sorted(served - paired_during)
        assert paired_after == set(), sorted(paired_after)
        assert slowed(coordinator) == served
        assert len(after) <= len(before), (len(before), len(after))


# ------------------------------------------------------------------ OA-F-38
OUTAGE_ERROR = "No usable cloud data"
# The WARNING lines an outage of the gateway of an O entry may log, each
# once per outage: the failed batch refresh (with its fallback) and the
# circuit breaker that opens after 3 failures in a row.
OUTAGE_WARNINGS = 2


@multiday_run
async def test_oa_f38_a_day_of_outage_logs_one_error(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-F-38, AK-63 (FR-44): the gateway of an O entry does not answer
    for 24 h: exactly one ERROR line of the integration (the outage log,
    once the outage lasts), its failures after it at DEBUG, at most
    OUTAGE_WARNINGS WARNING lines, and once it answers again exactly one
    INFO line of the integration for the return; the outage stays within
    the budget (one probe per main interval, no 429). The lines after the
    return are counted from its record on (review K-1); a probe the client
    refuses before sending (finding B1) fails the test."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        await run_for(harness, SETTLED)
        main = main_interval(running(harness))
        first = len(caplog.records)
        outage = harness.clock.monotonic()
        harness.simulator.gateway.online = False
        await run_for(harness, DAY)
        back_at = len(caplog.records)
        back = harness.clock.monotonic()
        harness.simulator.gateway.online = True
        await run_for(harness, 2 * main)
        mine = [
            record
            for record in caplog.records[first:back_at]
            if record.name.startswith(INTEGRATION)
        ]
        returned = [
            record
            for record in caplog.records[back_at:]
            if record.name.startswith(INTEGRATION) and record.levelno >= logging.INFO
        ]
        errors = [record for record in mine if record.levelno >= logging.ERROR]
        refused = [record for record in errors if refused_probe(record)]
        logged = [record for record in errors if OUTAGE_ERROR in record.getMessage()]
        warnings = [record for record in mine if record.levelno == logging.WARNING]
        infos = [record for record in returned if record.levelno == logging.INFO]
        later = [
            record
            for record in mine
            if logged
            and record.created > logged[0].created
            and record.levelno == logging.DEBUG
        ]
        report(
            "OA-F-38",
            errors=[record.getMessage()[:200] for record in errors[:5]],
            refused=len(refused),
            warnings=[record.getMessage()[:200] for record in warnings][:10],
            returned=[
                (record.levelname, record.getMessage()[:200]) for record in returned
            ],
            debug_after=len(later),
            outage_requests=dict(book.by_purpose(outage, outage + DAY)),
            after_back=dict(book.by_purpose(back)),
        )
        assert_budget(book, harness, 0.6)
        assert len(book.gateway_rows(outage + HOUR, outage + DAY)) <= DAY / main + 1
        # Beside the refused probes the integration reports an outage at
        # most once, and warns at most OUTAGE_WARNINGS times.
        assert len(errors) - len(refused) <= 1, [
            record.getMessage() for record in errors if not refused_probe(record)
        ]
        assert len(warnings) <= OUTAGE_WARNINGS, [r.getMessage() for r in warnings]
        assert refused == [], [record.getMessage() for record in refused[:3]]
        assert logged, [record.getMessage() for record in errors]
        assert len(errors) == 1, [record.getMessage() for record in errors]
        assert later, "no failure after the error at DEBUG"
        assert [r for r in returned if r.levelno > logging.INFO] == [], returned
        assert len(infos) == 1, [record.getMessage() for record in infos]


def refused_probe(record: logging.LogRecord) -> bool:
    """An unexpected error of a probe the client refused before sending."""
    error = record.exc_info[1] if record.exc_info else None
    return isinstance(error, ValueError) and "never read in a bulk query" in str(error)
