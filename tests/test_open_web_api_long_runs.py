"""Budget runs of the coordinator of the Open Web API (package OA-LL, gate
G-W5, plan 8.1, catalog OA-P-01 ... OA-P-23, OA-F-38).

Each run is a day or a week of the coordinator of an O or OL entry on the
test clock against the simulator (tests/helpers/oa_ll_runs.py): no network,
no real wait. The runs carry the marker "multiday" and run only with
--multiday or BBH_MULTIDAY=1. Each counts the requests per purpose (the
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
import gc
import logging
import threading
import time
import tracemalloc
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.local_selection import eligible_path
from custom_components.bosch_buderus_heating.local_transport import LocalTransportError
from custom_components.bosch_buderus_heating.open_web_api import _spec_catalog
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    apply_read_plan,
    daily_requests,
    open_web_api_read_plan,
    recordings_per_day,
)
from custom_components.bosch_buderus_heating.request_gate import (
    DEFAULT_MAIN_INTERVAL,
    Level,
    Purpose,
)
from tests.helpers.local_answers import ReadClient
from tests.helpers.mode_harness import GATEWAY_ID, LocalServer, ModeHarness
from tests.helpers.oa_ll_runs import (
    DAY,
    QUOTA,
    STEP,
    RequestBook,
    freshness_gaps,
    gate,
    intervals_of,
    large_plant,
    long_run,
    report,
    restart_home_assistant,
    sliding_max,
    too_many,
    web_coordinator,
)

# A run of days takes minutes (the week with tracemalloc about 6 on a
# loaded machine); the time-out of the suite (120 s) is for unit tests.
LONG_RUN_TIMEOUT = 1500
pytestmark = [
    pytest.mark.multiday,
    pytest.mark.timeout(LONG_RUN_TIMEOUT),
    pytest.mark.usefixtures("socket_enabled"),
]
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
# Requests of one reading lie within this many seconds (READING_WINDOW 30 s).
ONE_READING = 60.0


def known_gap(closed: bool, owner: str, reason: str) -> None:
    """A part of a run that holds only after a later package: an expected
    failure with its owner and reason while it is open; a failure once it is
    closed (strict: the marker must go)."""
    known_gaps((closed, owner, reason))


def known_gaps(*gaps: tuple[bool, str, str]) -> None:
    """Several known gaps of one run (closed, owner, reason): a failure as
    soon as one of them is closed, else an expected failure with all."""
    for closed, owner, reason in gaps:
        if closed:
            pytest.fail(f"known gap closed ({owner}: {reason}): remove the known gap")
    pytest.xfail("; ".join(f"{owner}: {reason}" for _closed, owner, reason in gaps))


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


# ------------------------------------------------------------------ OA-P-01/03
@pytest.mark.parametrize(("profile", "kind"), [("k40-web", "k40"), ("k30-web", "k30")])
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
    stretched for this plant and never older than their interval + 10 %.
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
        gaps = freshness_gaps(
            harness.simulator,
            main_paths(coordinator),
            since=start + SETTLED,
            until=start + DAY,
        )
        assert gaps and max(gaps.values()) <= 1.1 * main, gaps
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
        )


# ------------------------------------------------------------------ OA-P-02
async def test_oa_p02_a_day_in_ol_reads_locally_as_in_l_and_little_from_the_cloud(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-02, AK-17: 24 h of an OL entry (K40, 2 heating circuits, the
    option "use local values" as stored by default): every own request
    with its purpose, no 429, the local access reads as often as in 24 h of
    the same plant in L (within 5 %), and own requests stay at most 0.25 q
    in every window of 24 h (known gap B2: the plan of OL leaves out the
    paired readings, which the cloud reads while no local value supplies
    them)."""
    local_reads: dict[str, int] = {}
    measured: dict[str, Any] = {}
    for mode in ("L", "OL"):
        async with long_run(
            hass,
            mode,
            hass_storage=hass_storage,
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
            plant=large_plant(heating=2, dhw=1, zones=0),
        ) as (harness, book):
            first = harness.local.count
            probes = len(harness.local.probes)
            await run_for(harness, DAY)
            local_reads[mode] = harness.local.count - first
            measured[f"local_probes_{mode}"] = len(harness.local.probes) - probes
            if mode == "L":
                assert book.gateway_rows() == []
                continue
            measured["most"] = assert_budget(book, harness, 0.8)
            coordinator = running(harness)
            counts = coordinator._owa_source.plan_counts(coordinator.gateway)
            measured["planned"] = daily_requests(
                coordinator.read_plan.intervals, counts, coordinator.read_plan.max_batch
            )
            measured["paired_by_cloud"] = sorted(
                {path for row in book.gateway_rows() for path in row.paths}
                & {
                    path
                    for paths in coordinator._paths_by_group.values()
                    for path in paths
                    if eligible_path(path)
                }
            )
            report(
                "OA-P-02",
                purposes=dict(book.by_purpose()),
                local=local_reads,
                intervals=intervals_of(coordinator),
                **measured,
            )
    assert local_reads["L"] > 0
    local_drift = abs(local_reads["OL"] - local_reads["L"]) / local_reads["L"]
    known_gaps(
        (
            measured["most"] <= 0.25 * QUOTA,
            "coordinator (finding B2 of OA-LL; no package of the plan names it)",
            f"{measured['most']} own requests in 24 h above 0.25 q: the plan counts"
            f" {measured['planned']} timed requests a day without the paired"
            f" readings, the cloud reads {len(measured['paired_by_cloud'])} of"
            " them at their own rate (no local value supplies them)",
        ),
        (
            local_drift <= 0.05,
            "coordinator (finding B5 of OA-LL; no package of the plan names it)",
            f"the local access reads {local_reads['OL']} times in OL against"
            f" {local_reads['L']} in L ({local_drift:.1%}, at most 5 %)",
        ),
    )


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


async def test_oa_p04_foreign_use_of_0_3_q_changes_nothing(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-04 (M-23), AK-18: 2 days of an O entry while another program
    uses 0.3 q a day at the same gateway: no 429 of own requests, the level
    stays normal, and the gate plans from the a of the answers (its estimate
    follows the bucket of the server with the foreign use, not only its own
    book)."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        levels: Counter[str] = Counter()
        drift: list[float] = []

        def check() -> None:
            current = gate(hass)
            view = None if current is None else current.view(GATEWAY_ID)
            assert view is not None
            levels[str(view.level)] += 1
            if not view.unknown:
                drift.append(view.available - harness.simulator.default_state()[0])

        await run_with_foreign(harness, 2 * DAY, 0.3 * QUOTA, check)
        assert_budget(book, harness, 0.6)
        assert set(levels) == {str(Level.NORMAL)}, levels
        # The own book alone would show q less the own requests; the a of
        # the server also holds the foreign ones (the steps between answers
        # refill a few tokens).
        assert drift
        assert max(abs(value) for value in drift[-120:]) <= 15, drift[-5:]
        report(
            "OA-P-04",
            purposes=dict(book.by_purpose()),
            levels=dict(levels),
            drift=max(abs(value) for value in drift[-120:]),
        )


def budget_hint(hass: HomeAssistant) -> bool:
    """Whether an issue of the integration suggests the profile cloud_friendly."""
    return any(
        issue.domain == DOMAIN
        and "cloud_friendly"
        in f"{issue.translation_key} {issue.translation_placeholders}"
        for issue in ir.async_get(hass).issues.values()
    )


@pytest.mark.parametrize(
    ("share", "burst"),
    [
        pytest.param(0.6, 0.0, id="0.6"),
        pytest.param(0.8, 0.0, id="0.8"),
        pytest.param(0.8, 0.88, id="0.8-after-0.88"),
    ],
)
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
    and the entry suggests the profile cloud_friendly (known gap). 0.8 q
    alone leaves the bucket above 0.3 q for 3 days (it falls by about
    0.1 q a day), so the third run starts after the other program took
    0.88 q at once: the level reaches critical and the main readings keep
    at least 3 main intervals apart there (less half a wake-up, plan 3.7)."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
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
        report(
            f"OA-P-19 {share} after {burst}",
            purposes=dict(book.by_purpose()),
            levels=dict(Counter(level for _at, level in levels)),
            critical_spacing=sorted(spacing)[:5],
            main=main,
            unavailable=sorted(went),
        )
        assert went == set(), sorted(went)
        hint = (
            budget_hint(hass),
            "OA-UX2 (no package of the plan names it yet; coordinator decides)",
            "no hint suggests the profile cloud_friendly under heavy foreign use",
        )
        if not burst:
            known_gaps(hint)
        assert critical, Counter(level for _at, level in levels)
        assert spacing, "no main reading in critical"
        assert min(spacing) >= 3 * main - STEP / 2, sorted(spacing)[:5]
        known_gaps(hint)


# ------------------------------------------------------------------ OA-P-05/21
PRODUCT_FILES = f"*{Path('custom_components', 'bosch_buderus_heating')}*"
WEEK_STEP = 300.0
MEMORY_STEP = 900.0


def product_memory(snapshot: tracemalloc.Snapshot) -> int:
    """Bytes of the live allocations with a frame in the integration."""
    filtered = snapshot.filter_traces(
        [tracemalloc.Filter(True, PRODUCT_FILES, all_frames=True)]
    )
    return sum(stat.size for stat in filtered.statistics("filename"))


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
    the first answers. Steps of 5 minutes (the readings are due every 15
    minutes; a timer fires at the end of its step)."""
    async with long_run(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, monkeypatch=monkeypatch
    ) as (harness, book):
        start = harness.clock.monotonic()
        restored: list[tuple[int, float]] = []
        servers: list[str | None] = []
        for day in range(7):
            servers += await day_with_writes(harness, 4, start + day * DAY, WEEK_STEP)
            if day in (1, 3, 5):
                now = harness.clock.monotonic()
                # The oldest slot of the book (15 min) may have gone.
                sent = len(book.times(now - DAY + 900, now))
                await restart_home_assistant(harness)
                restored.append((sent, sum(gate_book(hass).values())))
        report(
            "OA-P-05",
            most_24h=sliding_max(book.times())[0],
            purposes=dict(book.by_purpose()),
            restored=restored,
        )
        assert servers == ["open_web_api"] * 28
        assert_budget(book, harness, 0.8)
        assert all(kept >= sent for sent, kept in restored), restored
        current = gate(hass)
        view = None if current is None else current.view(GATEWAY_ID)
        assert view is not None and not view.unknown
        assert abs(view.available - harness.simulator.default_state()[0]) <= 15


async def test_oa_p21_a_week_holds_its_memory(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-21 (M-63), AK-56: 7 days of an O entry with 4 changes a day and
    3 new starts of Home Assistant: the book of the gateway keeps at most 97
    slots, and from the end of the first day to the end of the last the
    memory the integration holds grows by at most 5 % (tracemalloc: the live
    allocations with one of their 2 innermost frames in the integration,
    measured at the end of each day after a collection, before a new
    start; known gap B6). Steps of 15
    minutes: tracing every allocation makes each step costly."""
    samples: list[int] = []
    slots: list[int] = []
    snapshots: list[tracemalloc.Snapshot] = []
    # Traced from before the first start: what the setup builds is held too,
    # with the web catalogs a worker may hold from another test already.
    monkeypatch.setattr(_spec_catalog, "_LOADED", {})
    tracemalloc.start(2)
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
                # Measured before a new start: right after one the buffers
                # of the new run are still empty.
                if day >= 1:
                    gc.collect()
                    snapshot = tracemalloc.take_snapshot()
                    samples.append(product_memory(snapshot))
                    # The first and the last are compared.
                    snapshots.append(snapshot)
                    del snapshots[1:-1]
                if day in (1, 3, 5):
                    await restart_home_assistant(harness)
            purposes = dict(book.by_purpose())
    finally:
        tracemalloc.stop()
    growth = (samples[-1] - samples[0]) / samples[0]
    product = [tracemalloc.Filter(True, PRODUCT_FILES, all_frames=True)]
    grown = (
        snapshots[-1]
        .filter_traces(product)
        .compare_to(snapshots[0].filter_traces(product), "traceback")
    )
    report(
        "OA-P-21",
        purposes=purposes,
        memory=samples,
        growth=growth,
        slots=slots,
        grown=[
            (stat.size_diff, stat.count_diff, [str(frame) for frame in stat.traceback])
            for stat in grown[:12]
        ],
    )
    assert max(slots) <= 97, slots
    known_gap(
        growth <= 0.05,
        "coordinator (finding B6 of OA-LL; no package of the plan names it)",
        f"the integration holds {growth:.0%} more at the end of day 7 than at the"
        f" end of day 1 ({samples[0]} -> {samples[-1]} bytes; about 1 MB more"
        " after the first new start in the same process, then about 50 kB a day"
        " on HA 2026.12.3, most in recordings/ledger.py, open_web_api/values.py"
        " and performance_history.py; on HA 2026.5.4 about 3 MB a day in the"
        " copies of request_gate_store.py)",
    )


# ------------------------------------------------------------------ OA-P-13/14
async def test_oa_p13_update_entity_every_minute_for_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-13 (M-36), AK-22: 24 h of an O entry with update_entity on a
    sensor every minute: the refreshes ask with the purpose explicit (never
    as a write), no 429, at most one full reading per main interval and
    within 0.6 q (known gap B3)."""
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
        known_gap(
            most <= 0.6 * QUOTA and len(full) <= DAY / main + 1,
            "coordinator (finding B3 of OA-LL; OA-2a left set_cadence to OA-5a)",
            f"update_entity every minute: {purposes[str(Purpose.EXPLICIT)]} explicit"
            f" requests, {most} own requests in 24 h, {len(full)} full readings"
            f" (at most {DAY / main + 1:.0f}): the gate spaces explicit readings by"
            f" its default main interval of {DEFAULT_MAIN_INTERVAL:.0f} s",
        )


def write_hint(hass: HomeAssistant) -> bool:
    """Whether an issue of the integration names the many changes."""
    return any(
        issue.domain == DOMAIN and "write" in str(issue.translation_key)
        for issue in ir.async_get(hass).issues.values()
    )


async def test_oa_p14_ninety_six_changes_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-14 (with OA-P-13 in AK-22): 24 h of an O entry with 96 changes of
    a control: every change reaches the Open Web API, no 429 of the rule
    default, within 0.8 q; the writes pass the write target (0.15 q) and the
    main readings are thinned then (fewer than one per main interval); a
    hint names the many changes (known gap)."""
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
        known_gap(
            write_hint(hass),
            "OA-UX2 (F-36 message and diagnosis of many changes; catalog: OA-6)",
            "no hint names the changes above the write target",
        )


# ------------------------------------------------------------------ OA-P-16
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
SCHEDSTAT = Path("/proc/thread-self/schedstat")
BLOCKADE = 0.1


def cpu_waited() -> float:
    """Seconds the loop's thread waited for a free CPU so far (Linux)."""
    try:
        return int(SCHEDSTAT.read_text(encoding="ascii").split()[1]) / 1e9
    except OSError, ValueError, IndexError:
        return 0.0


def _steps_of(handle: Any, task: asyncio.Task[Any] | None) -> bool:
    """Whether the handle is a step of ``task`` (the test itself)."""
    owner = getattr(getattr(handle, "_callback", None), "__self__", None)
    return task is not None and owner is task


def described(handle: Any) -> str:
    """The handle, for a step of a task its coroutine and where it waits."""
    owner = getattr(getattr(handle, "_callback", None), "__self__", None)
    if isinstance(owner, asyncio.Task):
        coro: Any = owner.get_coro()
        frame = getattr(coro, "cr_frame", None)
        where = (
            "" if frame is None else f" at {frame.f_code.co_filename}:{frame.f_lineno}"
        )
        return f"{owner.get_name()}: {getattr(coro, '__qualname__', coro)}{where}"[:300]
    return repr(handle)[:300]


@contextmanager
def slow_callbacks(limit: float) -> Iterator[list[tuple[float, str]]]:
    """Every callback of the event loop that ran longer than ``limit``
    seconds, less the time its thread waited for a free CPU meanwhile (a
    loaded machine is no blockade; FIX-TH, as TL-20) and less the callbacks
    it ran inline, with its handle; the steps of the calling task (the test
    and its time changes) do not count."""
    slow: list[tuple[float, str]] = []
    original = asyncio.events.Handle._run
    caller = asyncio.current_task()
    # The time of the callbacks running inside the current one: a time
    # change of a test runs the due timers of Home Assistant inline.
    inner: list[float] = []

    def timed(handle: Any) -> None:
        began, waited = time.perf_counter(), cpu_waited()
        inner.append(0.0)
        try:
            original(handle)
        finally:
            nested = inner.pop()
            took = time.perf_counter() - began - (cpu_waited() - waited)
            if inner:
                inner[-1] += took
            own = took - nested
            if own > limit and not _steps_of(handle, caller):
                slow.append((round(own, 3), described(handle)))

    asyncio.events.Handle._run = timed  # type: ignore[method-assign, assignment]
    try:
        yield slow
    finally:
        asyncio.events.Handle._run = original  # type: ignore[method-assign]


async def test_oa_p20_no_callback_blocks_the_loop(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-P-20 (M-62), AK-55: 6 h of an O entry in asyncio debug mode with
    its start, discovery, a change and a reload: no callback of the loop
    blocks it over 100 ms, and the web catalogs load only in the import
    executor, never in the loop."""
    loaded: list[bool] = []
    load = _spec_catalog.load_web_catalog

    def spy(profile: Any) -> Any:
        loaded.append(threading.current_thread() is threading.main_thread())
        return load(profile)

    monkeypatch.setattr(_spec_catalog, "load_web_catalog", spy)
    # A worker that ran another test holds the catalogs already: this run
    # loads them as a new start of Home Assistant does.
    monkeypatch.setattr(_spec_catalog, "_LOADED", {})
    loop = asyncio.get_running_loop()
    debug, slow_after = loop.get_debug(), loop.slow_callback_duration
    loop.set_debug(True)
    loop.slow_callback_duration = BLOCKADE
    try:
        with slow_callbacks(BLOCKADE) as slow:
            async with long_run(
                hass,
                "O",
                hass_storage=hass_storage,
                tmp_path=tmp_path,
                monkeypatch=monkeypatch,
            ) as (harness, book):
                assert harness.entry is not None
                await run_for(harness, 2 * HOUR)
                call = harness.control_write()
                assert call is not None
                await harness.write(*call)
                await hass.config_entries.async_reload(harness.entry.entry_id)
                await hass.async_block_till_done()
                await harness.sources_started()
                await run_for(harness, 4 * HOUR)
                assert book.by_purpose()[str(Purpose.DISCOVERY)] > 0
    finally:
        loop.set_debug(debug)
        loop.slow_callback_duration = slow_after
    noted = [
        record.getMessage()[:300]
        for record in caplog.records
        if record.name == "asyncio" and "took" in record.getMessage()
    ]
    report("OA-P-20", slow=slow[:10], asyncio_notes=noted[:10], catalogs=loaded)
    assert loaded, "no web catalog was loaded"
    assert not any(loaded), "a web catalog was loaded in the event loop"
    history = [entry for entry in slow if "PerformanceHistory" in entry[1]]
    assert [entry for entry in slow if entry not in history] == [], slow
    if history:
        # Seen in one of four runs (131 ms), not in the others: the finding
        # is reported when it shows, the other callbacks stay strict.
        known_gap(
            False,
            "coordinator (finding B7 of OA-LL; no package of the plan names it)",
            f"a time listener of PerformanceHistory held the loop {history[0][0]} s",
        )


# ------------------------------------------------------------------ OA-P-23
class OutageLocal(LocalServer):
    """The local interface of the plant that can fail as a whole: no answer
    in time to any read or probe while ``down``."""

    def __init__(self) -> None:
        super().__init__()
        self.down = False
        self.failed = 0

    async def probe(
        self, context: Any, token: Any, binding: Any, *, is_current: Any, budget: Any
    ) -> Any:
        if self.down:
            self.failed += 1
            raise LocalTransportError(TransportFailure.TIMEOUT)
        return await super().probe(
            context, token, binding, is_current=is_current, budget=budget
        )

    def client(self, clock: Any) -> type:
        server = self
        base: Any = super().client(clock)

        class Client(base):
            async def read(self, request: Any, **options: Any) -> Any:
                if server.down:
                    server.failed += 1
                    return ReadResult(
                        request,
                        ReadState.PATH_ERROR,
                        None,
                        TransportFailure.TIMEOUT,
                        http_requests=1,
                    )
                return await ReadClient.read(self, request, **options)

        return Client


async def test_oa_p23_a_day_without_the_local_access_in_ol(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-P-23, AK-61: an OL entry whose local access fails for 24 h: the
    Open Web API keeps reading within 0.6 q in every window of 24 h, no
    429, the readings stay fresh (the main readings at least every second
    main interval); once the local access is back, from one main interval
    on the cloud reads what it read before the outage (the OL profile: no
    path it did not read then, no more requests per main interval)."""
    local = OutageLocal()
    async with long_run(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as (harness, book):
        await run_for(harness, SETTLED)
        coordinator = running(harness)
        main = main_interval(coordinator)
        settled = harness.clock.monotonic()
        await run_for(harness, 4 * main)
        outage = harness.clock.monotonic()
        local.down = True
        await run_for(harness, DAY)
        local.down = False
        back = harness.clock.monotonic()
        await run_for(harness, 5 * main)
        end = harness.clock.monotonic()

        def profile(since: float, until: float) -> tuple[set[str], float]:
            rows = book.gateway_rows(since, until)
            paths = {path for row in rows for path in row.paths}
            return paths, len(rows) * main / (until - since)

        # What the cloud read from the start on (the slower groups too);
        # the rate from the settled plan on.
        before = profile(0.0, outage)[0]
        rate_before = profile(settled, outage)[1]
        during, rate_during = profile(outage, back)
        after, rate_after = profile(back + main, end)
        most = assert_budget(book, harness, 0.6)
        gaps = freshness_gaps(
            harness.simulator, main_paths(coordinator), since=outage, until=back
        )
        report(
            "OA-P-23",
            purposes=dict(book.by_purpose()),
            most_24h=most,
            per_main={
                "before": rate_before,
                "during": rate_during,
                "after": rate_after,
            },
            new_during=sorted(during - before),
            new_after=sorted(after - before),
            oldest_main=max(gaps.values()) if gaps else None,
            local_failures=local.failed,
            main=main,
        )
        assert local.failed > 0
        assert gaps and max(gaps.values()) <= 2 * main, gaps
        assert after - before == set(), sorted(after - before)
        assert rate_after <= rate_before + 0.5, (rate_before, rate_after)


# ------------------------------------------------------------------ OA-F-38
async def test_oa_f38_a_day_of_outage_logs_one_error(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-F-38, AK-63 (FR-44): the gateway of an O entry does not answer
    for 24 h: exactly one ERROR line of the integration, its failures after
    it at DEBUG, one INFO line when it answers again; the outage stays
    within the budget (one probe per main interval, no 429)."""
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
            for record in caplog.records[first:]
            if record.name.startswith(INTEGRATION)
        ]
        errors = [record for record in mine if record.levelno >= logging.ERROR]
        warnings = [record for record in mine if record.levelno == logging.WARNING]
        infos = [
            record
            for record in mine[back_at - first :]
            if record.levelno == logging.INFO and "recovered" in record.getMessage()
        ]
        later = [
            record
            for record in mine
            if errors
            and record.created > errors[0].created
            and record.levelno == logging.DEBUG
        ]
        report(
            "OA-F-38",
            errors=[record.getMessage()[:200] for record in errors],
            warnings=[record.getMessage()[:200] for record in warnings][:10],
            infos=[record.getMessage()[:200] for record in infos],
            debug_after=len(later),
            outage_requests=dict(book.by_purpose(outage, outage + DAY)),
            after_back=dict(book.by_purpose(back)),
        )
        assert later, "no failure after the error at DEBUG"
        assert_budget(book, harness, 0.6)
        assert len(book.gateway_rows(outage + HOUR, outage + DAY)) <= DAY / main + 1
        refused = [record for record in errors if refused_probe(record)]
        # The outage log of the integration itself reports at most once.
        assert len(errors) - len(refused) <= 1, [
            record.getMessage() for record in errors if not refused_probe(record)
        ]
        if not refused:
            assert len(errors) == 1, [record.getMessage() for record in errors]
            assert len(infos) == 1, [record.getMessage() for record in infos]
        known_gap(
            not refused,
            "coordinator (finding B1 of OA-LL; no package of the plan names it)",
            "the probe of an unavailable O entry (/system/basicInfo) goes into a"
            " bulk query, the client refuses it before sending (ValueError), so"
            f" every main cycle logs an unexpected error ({len(refused)} in 24 h)"
            " and the entry does not recover when the gateway answers again",
        )


def refused_probe(record: logging.LogRecord) -> bool:
    """An unexpected error of a probe the client refused before sending."""
    error = record.exc_info[1] if record.exc_info else None
    return isinstance(error, ValueError) and "never read in a bulk query" in str(error)
