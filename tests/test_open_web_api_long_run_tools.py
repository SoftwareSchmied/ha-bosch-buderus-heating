"""Self-tests of the tools of the budget runs (package OA-LL): the sliding
window, the book of requests per purpose, the 429 count, the age of the
readings, the larger plant, the known gaps and the measure of a blockade
and the local interface with the paired readings (tests/helpers/oa_ll_runs.py).
They run in every suite; the runs themselves only with --multiday."""

from __future__ import annotations

import asyncio
import dataclasses
import gc
import time
import weakref
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bosch_buderus_heating import request_gate
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_probe import TransportFailure
from custom_components.bosch_buderus_heating.local_read import ReadState
from custom_components.bosch_buderus_heating.request_gate import GateTicket, Purpose
from tests.helpers import runtime_rule
from tests.helpers.fake_clock import LoopBridge, SteadyClock
from tests.helpers.mode_harness import GATEWAY_ID
from tests.helpers.oa_ll_runs import (
    DAY,
    IDENTITY_PATHS,
    REFERENCE_START,
    SAME_TIME_ANSWERS,
    PairedLocal,
    RequestBook,
    ServedExit,
    ServedLog,
    blockades,
    freshness_gaps,
    frozen_heap,
    gate,
    known_gap,
    large_plant,
    long_run,
    long_run_harness,
    paired_paths,
    restart_home_assistant,
    sliding_max,
    slow_callbacks,
    too_many,
    uris,
)
from tests.helpers.open_web_api_server import (
    QUERY,
    JournalEntry,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.test_local_probe import CONTEXT


def test_oa_ll_s01_the_window_of_24_h_slides_over_every_request() -> None:
    """OA-LL-S01: the most requests in any window [t, t + 24 h): a request
    exactly 24 h after another is in the next window; an empty run has 0."""
    assert sliding_max([]) == (0, 0.0)
    assert sliding_max([0.0, 10.0, DAY - 1, DAY]) == (3, 0.0)
    assert sliding_max([0.0, DAY, DAY + 1, DAY + 2]) == (3, DAY)
    assert sliding_max([5.0, 1.0, 3.0], width=3.0) == (2, 1.0)


def _entry(
    at: float, status: int | None, *paths: str, resource: str = QUERY
) -> JournalEntry:
    entry = JournalEntry("GET", resource, (), "", {}, b"", at, at)
    entry.status, entry.paths, entry.resource = status, paths, resource
    return entry


def test_oa_ll_s02_429_and_the_age_of_each_reading() -> None:
    """OA-LL-S02: only 429 answers count (from a time on); the age of a path
    runs from the start to its first answer, between answers and from the
    last one to the end; a failed answer does not refresh it; a path read
    alone counts as well."""
    simulator = SimulatedOpenWebApi(clock=SteadyClock())
    simulator.journal += [
        _entry(100.0, 200, "/a", "/b"),
        _entry(200.0, 429, "/a"),
        _entry(250.0, 504, "/a"),
        _entry(400.0, 200, "/a"),
        _entry(450.0, None, resource="/c"),
        _entry(500.0, 200, resource="/c"),
    ]
    assert too_many(simulator) == 1
    assert too_many(simulator, since=300.0) == 0
    assert freshness_gaps(
        simulator, ["/a", "/b", "/c", "/d"], since=0.0, until=1000.0
    ) == {"/a": 600.0, "/b": 900.0, "/c": 500.0, "/d": 1000.0}


def test_oa_ll_s03_the_book_keeps_the_purpose_of_each_ticket() -> None:
    """OA-LL-S03: each request is booked with the purpose of the ticket it
    is sent under ("none" without a ticket), a bulk query with its paths in
    the order of their numbers; the list of gateways is no request to the
    gateway."""
    clock = SteadyClock()
    book = RequestBook(clock)
    base = "http://127.0.0.1:1/gateways"
    token = request_gate._TICKET.set(
        GateTicket(scope="1", purpose=Purpose.POLL_CORE, method="GET", path=QUERY)
    )
    try:
        book.note(
            "GET",
            f"{base}/1{QUERY}",
            {"uri10": "/j", "uri2": "/b", "uri1": "/a"},
        )
        clock.advance(60)
        book.note("GET", f"{base}/1{QUERY}?uri1=%2Fx&uri2=%2Fy", None)
    finally:
        request_gate._TICKET.reset(token)
    book.note("GET", f"{base}/1/system/basicInfo", None)
    book.note("GET", base, None)
    assert [(row.purpose, row.path, row.paths) for row in book.rows] == [
        ("poll_core", QUERY, ("/a", "/b", "/j")),
        ("poll_core", QUERY, ("/x", "/y")),
        (None, "/system/basicInfo", ()),
        (None, "/gateways", ()),
    ]
    assert book.by_purpose() == {"poll_core": 2, "none": 1}
    assert book.times(since=1030.0) == [1060.0, 1060.0]
    assert uris([("uri3", "/c"), ("other", "x"), ("uri1", "/a")]) == ("/a", "/c")


@pytest.mark.parametrize(("kind", "profile"), [("k40", "k40-web"), ("k30", "k30-web")])
def test_oa_ll_s04_the_large_plant_is_valid_for_its_contract(
    kind: str, profile: str
) -> None:
    """OA-LL-S04: the larger plant has 4 heating circuits, 2 hot water
    circuits, 2 zones and (here) 3 heat sources, the folders list each
    circuit, and every document answers the schema of the pinned contract of
    its type."""
    plant = large_plant(gateway_type=kind, sources=3)
    simulator = SimulatedOpenWebApi(
        profile=profile, clock=SteadyClock(), gateways=[plant]
    )
    folders = {
        path: [item["id"] for item in plant.documents[path]["references"]]
        for path in ("/heatingCircuits", "/dhwCircuits")
    }
    assert folders == {
        "/heatingCircuits": [f"/heatingCircuits/hc{n}" for n in range(1, 5)],
        "/dhwCircuits": ["/dhwCircuits/dhw1", "/dhwCircuits/dhw2"],
    }
    assert simulator._children(plant, "/zones") == ["/zones/zn1", "/zones/zn2"]
    assert "/heatingCircuits/hc2/operationMode" not in plant.missing
    problems = [
        problem
        for path, document in plant.documents.items()
        if simulator.contract.match(path) is not None
        for problem in simulator.contract.answer_problems(path, document)
    ]
    assert problems == []
    assert sum(path.startswith("/heatingCircuits/hc4/") for path in plant.documents) > 3
    sources = {
        path.split("/")[2]
        for path in plant.documents
        if path.startswith("/heatSources/hs")
    }
    assert sources == {"hs1", "hs2", "hs3"}


def test_oa_ll_s05_a_known_gap_is_strict() -> None:
    """OA-LL-S05: an open known gap is an expected failure with its owner and
    reason; a closed one fails the test (the marker must go)."""
    with pytest.raises(pytest.xfail.Exception, match="OA-X: reason"):
        known_gap(False, "OA-X", "reason")
    with pytest.raises(pytest.fail.Exception, match="remove the known gap"):
        known_gap(True, "OA-X", "reason")


async def test_oa_ll_s06_a_callback_that_holds_the_loop_is_found() -> None:
    """OA-LL-S06: a callback of the loop that computes for 150 ms of CPU time
    is found (with its time), one that yields at once is not; a callback
    that runs the slow one inline (as a time change runs due timers) is not
    counted twice, and the steps of the calling task (the test) do not
    count; the measure ends with the block. CPU time: a loaded machine
    stretches the wall time, never the computation (review W-5)."""
    loop = asyncio.get_running_loop()

    def busy() -> None:
        end = time.thread_time() + 0.15
        while time.thread_time() < end:
            pass

    def inline() -> None:
        asyncio.events.Handle(busy, (), loop)._run()

    with slow_callbacks(0.1) as slow:
        loop.call_soon(busy)
        loop.call_soon(lambda: None)
        loop.call_soon(inline)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        busy()
        await asyncio.sleep(0)
    assert len(slow) == 2 and all(entry.own >= 0.1 for entry in slow), slow
    assert all(entry.name.endswith("busy") for entry in slow), slow
    assert all(entry.computed >= 0.1 > entry.blocked for entry in slow), slow
    assert asyncio.events.Handle._run.__name__ == "_run"


async def test_oa_ll_s08_the_local_interface_answers_its_paired_readings() -> None:
    """OA-LL-S08: the local interface of a run answers the paired readings of
    the plant with the value and unit of their cloud documents (numbers as
    decimals, as the gateway sends them, through the real decoder) and the
    identity paths as the test plant of the harness answers them (ON-N5: a
    text, the system information; before, the number 21, which no local
    access delivers for them); every other path is not found; while it is
    down nothing answers in time; a reading answered more than
    SAME_TIME_ANSWERS times at one time of the clock is noted once
    (checked_steps fails the step on it)."""
    plant = default_gateway()
    local = PairedLocal(plant)
    paired = paired_paths(plant)
    assert "/heatSources/returnTemperature" in paired
    assert "/heatingCircuits/hc1/operationMode" not in paired
    assert set(local.answers) == paired
    # The identity paths count as answered as well (the hours of OA-P-02).
    assert all(map(local.answers_path, IDENTITY_PATHS | paired))
    assert not local.answers_path("/heatingCircuits/hc1/operationMode")
    client = local.client(SteadyClock())(CONTEXT, None, None)
    found = await client.read(request_for_path("/heatSources/returnTemperature"))
    document = plant.documents["/heatSources/returnTemperature"]
    assert found.state is ReadState.SUCCESS
    data = found.observation.data
    assert (float(data.value), data.unit) == (
        document["value"],
        document["unitOfMeasure"],
    )
    assert data.measurement is not None
    missing = await client.read(request_for_path("/heatSources/actualModulation"))
    assert (missing.state, missing.status) == (ReadState.PATH_ERROR, 404)
    for identity in sorted(IDENTITY_PATHS):
        answered = await client.read(request_for_path(identity))
        assert answered.state is ReadState.SUCCESS, (identity, answered)
        assert answered.observation.type != "floatValue", answered.observation
    path = "/heatSources/returnTemperature"
    for _ in range(SAME_TIME_ANSWERS - 1):
        await client.read(request_for_path(path))
    assert local.repeated == []
    for _ in range(2):
        await client.read(request_for_path(path))
    assert local.repeated == [(local.answered_at[path], path)]
    local.down = True
    timed_out = await client.read(request_for_path("/heatSources/returnTemperature"))
    assert (timed_out.state, timed_out.problem) == (
        ReadState.PATH_ERROR,
        TransportFailure.TIMEOUT,
    )
    assert local.failed == 1
    assert len(local.reads) == 3 + len(IDENTITY_PATHS) + SAME_TIME_ANSWERS + 1


def test_oa_ll_s07_the_ids_of_the_package_count_for_the_rule() -> None:
    """OA-LL-S07: the self-test IDs of this package and the catalog IDs of
    its runs are found by the test rule (TL-20, plan 8.1)."""

    def run() -> None:
        """OA-LL-S01, OA-P-01, OA-P-23 and OA-F-38."""

    item: Any = SimpleNamespace(function=run)
    assert runtime_rule.catalog_ids(item) == (
        "OA-LL-S01",
        "OA-P-01",
        "OA-P-23",
        "OA-F-38",
    )


def test_oa_ll_s09_a_reading_leaves_the_slower_rate_only_for_a_reason() -> None:
    """OA-LL-S09: an exit from the slower cloud rate is explained only when
    the local access failed or was not ready; a value of a healthy, ready
    access explains nothing, fresh or late (older than late_after of its
    interval, or never answered: stale). Whether a reading was at the slower
    rate at a time follows from the readings at the start of the log and its
    exits and entries up to that time."""

    def gone(
        at: float, age: float | None, *, condition: str = "ready", failing: bool = False
    ) -> ServedExit:
        return ServedExit(at, "/a", "cloud", age, 330.0, condition, failing)

    assert not gone(0.0, 330.0).explained and not gone(0.0, 330.0).stale
    assert gone(0.0, 330.5).stale and not gone(0.0, 330.5).explained
    assert gone(0.0, None).stale and not gone(0.0, None).explained
    assert gone(0.0, 10.0, failing=True).explained
    assert gone(0.0, 10.0, condition="unavailable").explained
    log = ServedLog(frozenset({"/a"}), [gone(100.0, 400.0)], [(200.0, "/a")])
    assert [log.served_at("/a", at) for at in (50.0, 100.0, 150.0, 200.0)] == [
        True,
        False,
        False,
        True,
    ]
    assert not log.served_at("/b", 300.0)


async def test_oa_ll_s10_a_long_run_moves_the_clock_in_order(
    hass: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-LL-S10: the harness of a long run, with its own simulator or not,
    moves the clock with the ordered bridge (every timer at its own test
    time), and that bridge waits for the requests to the simulator, a run of
    the recordings and the local scheduler, as the one of the harness
    (RV-OA-T1d W-3); with the local interface of a plant each step checks
    the answers at one time (checked_steps)."""
    for plant in (None, large_plant()):
        harness = long_run_harness(
            hass,
            "O",
            hass_storage={},
            tmp_path=tmp_path,
            monkeypatch=monkeypatch,
            plant=plant,
        )
        assert harness.bridge.ordered
        assert harness.bridge.busy == [
            harness.simulator.busy,
            harness.recordings_busy,
            harness.local_busy,
        ]
    local = PairedLocal(default_gateway())
    harness = long_run_harness(
        hass,
        "OL",
        hass_storage={},
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    )
    assert harness.bridge.ordered and harness.local is local
    assert harness.advance.__name__ == "checked"


async def test_oa_ll_s11_a_slow_callback_is_measured_against_the_load() -> None:
    """OA-LL-S11 (RV-OA-LL round 5 W-1): the computed part of a slow
    callback is divided by the slowdown of a reference work measured right
    after it, the blocked part (a sleep) is not; a blockade is a callback
    above the limit normalized, or one that held the loop over half the
    limit twice (round 6 KL-3). 150 ms of computation on a machine twice as
    slow as at the start is no blockade once (75 ms), but twice; 90 ms
    there (45 ms) is none twice either; 150 ms of sleep is one whatever the
    slowdown (the wall criterion)."""
    loop = asyncio.get_running_loop()
    runs = iter([0.001] * REFERENCE_START + [0.002] * 100)

    def reference() -> float:
        return next(runs)

    def computes() -> None:
        end = time.thread_time() + 0.15
        while time.thread_time() < end:
            pass

    def sleeps() -> None:
        # Three waits of 50 ms (TL-20 fails a single real wait over 0.1 s).
        for _ in range(3):
            time.sleep(0.05)

    with slow_callbacks(0.1, reference) as slow:
        loop.call_soon(computes)
        loop.call_soon(sleeps)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    computed, slept = slow
    assert computed.slowdown == slept.slowdown == 2.0, slow
    assert computed.computed >= 0.15 and computed.normalized < 0.1, computed
    assert slept.blocked >= 0.15 and slept.normalized > 0.1, slept
    assert blockades([computed], 0.1) == []
    assert blockades([computed, computed], 0.1) == [computed, computed]
    assert blockades([computed, slept], 0.1) == [slept]
    other = dataclasses.replace(computed, name="other")
    assert blockades([computed, other], 0.1) == []
    short = dataclasses.replace(computed, computed=0.09)
    assert short.normalized < 0.05
    assert blockades([short, short], 0.1) == []


async def test_oa_ll_s12_the_ordered_bridge_lets_ready_work_end_before_a_step(
    hass: Any,
) -> None:
    """OA-LL-S12 (RV-OA-LL round 5 K-1): a background task that moves one
    await on per turn of the loop (as the new start of a source after a new
    read plan) ends at the test time its timer fired, not with the turns
    the next steps of the bridge give it."""
    bridge = LoopBridge(hass, SteadyClock(), ordered=True)
    ended: list[float] = []

    async def hops() -> None:
        for _ in range(50):
            await asyncio.sleep(0)
        ended.append(bridge.elapsed)

    def start() -> None:
        hass.async_create_background_task(hops(), "hops")

    hass.loop.call_later(10, start)
    hass.loop.call_later(20, lambda: None)
    await bridge.advance(30)
    assert ended == [pytest.approx(10.0, abs=0.01)]


# OA-LL-S13: the limit of the test, the CPU time an unfrozen collection over
# the heap of the test takes at least (three times the limit; the heap is
# sized from a measure of the machine, at most HEAP_MOST lists of one item,
# about 64 bytes each).
COLLECTION_LIMIT = 0.02
UNFROZEN_COLLECTION = 3 * COLLECTION_LIMIT
HEAP_MOST = 1_500_000


def collection_time() -> float:
    """The CPU time of a full collection of the garbage collector now."""
    began = time.thread_time()
    gc.collect()
    return time.thread_time() - began


def calibrated_heap() -> list[list[None]]:
    """Objects tracked by the garbage collector, as many as an unfrozen
    collection needs to take UNFROZEN_COLLECTION of CPU time on this
    machine (doubled until it does, at most HEAP_MOST)."""
    heap: list[list[None]] = []
    step = 100_000
    while len(heap) < HEAP_MOST and collection_time() < UNFROZEN_COLLECTION:
        heap.extend([None] for _ in range(min(step, HEAP_MOST - len(heap))))
        step *= 2
    return heap


async def test_oa_ll_s13_collections_count_and_a_frozen_heap_is_not_scanned() -> None:
    """OA-LL-S13 (RV-OA-LL round 7 W-1, round 8 W-1): the collections of the
    garbage collector in the thread of the loop are counted (their number,
    CPU time and the longest) and stay part of the callback they run in.
    With the heap frozen (frozen_heap) a collection does not scan it: a
    callback that collects over a heap an unfrozen collection takes three
    times the limit for is no blockade. A callback that allocates objects
    (reference cycles, freed only by the garbage collector) for 0.2 s of CPU
    time is one, its collections included in its own time."""
    loop = asyncio.get_running_loop()
    heap = calibrated_heap()

    def collects() -> None:
        gc.collect()

    def allocates() -> None:
        end = time.thread_time() + 0.2
        while time.thread_time() < end:
            cycle: list[Any] = []
            cycle.append(cycle)

    try:
        assert collection_time() >= UNFROZEN_COLLECTION, len(heap)
        with frozen_heap(), slow_callbacks(COLLECTION_LIMIT) as slow:
            loop.call_soon(collects)
            await asyncio.sleep(0)
            loop.call_soon(allocates)
            await asyncio.sleep(0)
    finally:
        del heap
    assert slow.collections >= 2, slow.collections
    assert [entry.name.rsplit(".", 1)[-1] for entry in slow] == ["allocates"], slow
    (allocated,) = slow
    assert allocated.collected > 0, allocated
    assert allocated.own >= 0.2 and allocated.computed >= 0.2, allocated
    assert blockades(slow, COLLECTION_LIMIT) == [allocated]


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
async def test_oa_ll_s46_a_new_start_keeps_no_old_request_gate(
    hass: Any,
    hass_storage: dict[str, Any],
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S46 (RV-OA-LL round 20 W-2, OA-P-21, INV-36): a new start of
    Home Assistant in a run (restart_home_assistant) builds the request gate
    of the Open Web API anew. The harness keeps only the new one: the old
    gate, with its book and the copies of its store, is free (the harness
    kept every old gate, which OA-P-21 measured as growth of the
    integration over the week). A request without a purpose the old gate
    admitted stays counted (ModeHarness.unclassified)."""
    async with long_run(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    ) as (harness, _book):
        await harness.advance(300, step=60)
        old = gate(hass)
        assert old is not None and harness.gates == [old]
        async with old.admit(GATEWAY_ID, "/system/basicInfo"):
            pass
        assert harness.unclassified() == 1
        kept = weakref.ref(old)
        del old
        await restart_home_assistant(harness)
        await harness.advance(60, step=60)
        assert harness.gates == [gate(hass)]
        assert harness.unclassified() == 1
        gc.collect()
        assert kept() is None
