"""OA-5a: the read cycle beside the due groups (read_cycle.py): marks and
purposes of the requests, probes after a failed main cycle, the longer
validity of a deferred reading, the stand-in reads in OL and the settings
after a change of the active faults. Pure parts; the coordinator runs them
in tests/test_open_web_api_read_cycle.py."""

from __future__ import annotations

import ast
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import aiohttp
import pytest

from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RequestDeferred,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    BatchItemResult,
    Resource,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_cycle import (
    SETTLED_STATUSES,
    ReadCycle,
    ReadingMark,
    cycle_purpose,
    reading,
)
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    open_web_api_read_plan,
)
from custom_components.bosch_buderus_heating.request_gate import (
    HELD_BY_LEVEL,
    HeldBack,
    Level,
    Purpose,
    Subset,
    current_purpose,
    current_reading,
    request_purpose,
)
from tests.helpers.open_web_api_server import SimulatedOpenWebApi
from tests.test_open_web_api_architecture import PACKAGE, run_alone
from tests.test_open_web_api_provider import build
from tests.test_request_gate import OUTDOOR, SETPOINT, known

pytestmark = pytest.mark.usefixtures("socket_enabled")


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


O_PLAN = open_web_api_read_plan("standard", local=False)
OL_PLAN = open_web_api_read_plan("standard", local=True)
START = datetime(2026, 12, 25, 1, 0, tzinfo=UTC)


def test_oa_5a_s02_each_request_carries_its_purpose_and_the_mark_of_its_cycle() -> None:
    """OA-5a-S02: a new cycle has a new mark; a request of main readings is
    poll_core, any other poll_settings, during an explicit refresh explicit;
    a request of probe paths alone is a probe without a mark (window 0);
    purpose and mark end with the request."""
    cycle = ReadCycle(O_PLAN)
    first = cycle.begin()
    assert isinstance(first, ReadingMark) and cycle.begin() != first
    mark = cycle.mark
    assert cycle_purpose([PollGroup.CONTROL, PollGroup.FAST]) is Purpose.POLL_CORE
    assert cycle_purpose([PollGroup.SLOW, None]) is Purpose.POLL_SETTINGS
    seen: list[tuple[Purpose, object]] = []
    with cycle.request([PollGroup.FAST], ["/a"]):
        seen.append((current_purpose(), current_reading()))
    with cycle.request([PollGroup.NOTIFICATIONS], ["/n"]):
        seen.append((current_purpose(), current_reading()))
    cycle.explicit = True
    with cycle.request([PollGroup.FAST], ["/a"]):
        seen.append((current_purpose(), current_reading()))
    cycle.explicit = False
    assert cycle.failed(["/a", "/b"], 0.0)
    probing = cycle.begin()
    assert cycle.take_probe(120.0) == ("/a", "/b")
    with cycle.request([PollGroup.FAST], ["/a"]):
        seen.append((current_purpose(), current_reading()))
    with cycle.request([PollGroup.FAST], ["/a", "/c"]):
        seen.append((current_purpose(), current_reading()))
    assert seen == [
        (Purpose.POLL_CORE, mark),
        (Purpose.POLL_SETTINGS, mark),
        (Purpose.EXPLICIT, mark),
        (Purpose.PROBE_RECOVERY, None),
        (Purpose.POLL_CORE, probing),
    ]
    assert current_purpose() is Purpose.UNCLASSIFIED and current_reading() is None


def test_oa_5a_s03_probes_read_the_failed_paths_after_two_and_five_minutes() -> None:
    """OA-5a-S03 (OA-F-26): a failed main cycle plans two probes with the
    failed paths (one request, at most max_batch); a failed probe keeps the
    one left; overdue probes are not caught up; an answer ends them; the app
    plan has none (its follow-up reads stay)."""
    cycle = ReadCycle(O_PLAN)
    cycle.begin()
    paths = [f"/p{index}" for index in range(14)]
    assert cycle.failed(paths, 1000.0)
    assert cycle.take_probe(1119.0) == ()
    assert cycle.take_probe(1120.0) == tuple(paths[:10])
    assert cycle.failed(["/other"], 1121.0)  # the probe failed
    cycle.begin()
    assert cycle.take_probe(1299.0, tolerance=1.0) == tuple(paths[:10])
    cycle.begin()
    assert cycle.take_probe(5000.0) == ()
    assert cycle.failed(["/x"], 6000.0)
    cycle.begin()
    assert cycle.take_probe(7000.0) == ("/x",)  # both overdue: one probe
    assert cycle.take_probe(7001.0) == ()
    assert cycle.failed(["/y"], 8000.0)
    cycle.recovered()
    assert cycle.take_probe(9000.0) == ()
    assert cycle.diagnostics()["probes_sent"] == 3
    app = ReadCycle(APP_READ_PLAN)
    assert not app.failed(["/a"], 0.0) and app.take_probe(1e6) == ()
    assert not app.probes and not app.replaces_next_cycle
    assert cycle.probes and cycle.replaces_next_cycle


def test_oa_5a_s04_a_deferred_reading_stays_valid_one_interval_longer() -> None:
    """OA-5a-S04 (plan 3.12 RequestDeferred): a reading the gate deferred
    since its last answer is valid one interval of its group longer; once
    read again, no longer."""
    cycle = ReadCycle(O_PLAN)
    interval = timedelta(minutes=15)
    assert cycle.extension("/a", START, interval) == timedelta(0)
    cycle.deferred(["/a"], START + timedelta(minutes=16))
    cycle.deferred(["/a"], START + timedelta(minutes=17))  # the first counts
    assert cycle.extension("/a", START, interval) == interval
    later = START + timedelta(minutes=20)
    assert cycle.extension("/a", later, interval) == timedelta(0)
    assert cycle.extension("/a", START, interval) == timedelta(0)


async def test_oa_ll_s15_a_purpose_held_back_is_not_asked_again_in_its_cycle() -> None:
    """OA-LL-S15 (OA-P-19, pure part): a request of the cycle the gate holds
    back for its purpose (spacing, level) leaves the cycle going on, and a
    later request of the same purpose is not sent to the gate again in this
    cycle (it is deferred at once), while a request of another purpose is;
    a pause or a cap holds back the whole cycle; the next cycle asks every
    purpose again; an explicit refresh always goes on (RV-OA-5a W5)."""
    asked: list[Purpose] = []
    holding: list[str] = []

    async def bulk(_gateway: str, paths: Any) -> list[BatchItemResult]:
        asked.append(current_purpose())
        if current_purpose() in (Purpose.POLL_SETTINGS, Purpose.EXPLICIT):
            raise HeldBack(holding[-1])
        return [BatchItemResult("gw", path, 200, Resource(path)) for path in paths]

    client = SimpleNamespace(get_resources_bulk=bulk)
    settings, core = (PollGroup.CONTROL,), (PollGroup.FAST,)
    cycle = ReadCycle(O_PLAN)
    for reason, goes_on in (
        ("spacing", True),
        (HELD_BY_LEVEL, True),
        ("paused_access", False),
        ("total_cap", False),
    ):
        holding.append(reason)
        cycle.begin()
        asked.clear()
        with pytest.raises(RequestDeferred):
            await cycle.read(client, "gw", ["/s1"], settings)  # type: ignore[arg-type]
        assert cycle.goes_on() is goes_on
        if not goes_on:
            continue
        with pytest.raises(RequestDeferred):
            await cycle.read(client, "gw", ["/s2"], settings)  # type: ignore[arg-type]
        await cycle.read(client, "gw", ["/c1"], core)  # type: ignore[arg-type]
        assert asked == [Purpose.POLL_SETTINGS, Purpose.POLL_CORE]
    # A deferral without a reason (another gate) holds back the cycle.
    cycle.begin()

    async def plain(_gateway: str, _paths: Any) -> list[BatchItemResult]:
        raise RequestDeferred("held")

    with pytest.raises(RequestDeferred):
        await cycle.read(
            SimpleNamespace(get_resources_bulk=plain), "gw", ["/s1"], settings
        )  # type: ignore[arg-type]
    assert not cycle.goes_on()
    cycle.begin()
    assert cycle.goes_on()
    cycle.explicit = True
    holding.append("paused_access")
    with pytest.raises(RequestDeferred):
        await cycle.read(client, "gw", ["/s1"], settings)  # type: ignore[arg-type]
    assert cycle.goes_on()


def test_oa_p17_a_paired_reading_is_stood_in_for_once_per_main_interval() -> None:
    """OA-P-17 (pure part): in OL a paired reading whose local value ended
    is read from the cloud at most once per main interval and path; ten
    switches in 15 minutes give one stand-in read; the app plan keeps
    today's reads."""
    cycle = ReadCycle(OL_PLAN)
    reads = [cycle.stand_in("/a", 1000.0 + 90 * step) for step in range(10)]
    assert reads.count(True) == 1
    assert cycle.stand_in("/b", 1000.0)
    assert cycle.stand_in("/a", 1000.0 + 900.0)
    app = ReadCycle(APP_READ_PLAN)
    assert all(app.stand_in("/a", 1000.0 + step) for step in range(3))


def test_oa_5a_s05_the_settings_follow_a_change_of_the_active_faults() -> None:
    """OA-5a-S05 (plan 3.9, settings in OL): a change of the set of active
    codes reads the settings, at most once per 10 minutes; a change within
    that time waits for its end; the app plan never does."""
    cycle = ReadCycle(OL_PLAN)
    assert not cycle.codes_changed([], 0.0)  # the start reads anyway
    assert cycle.codes_changed(["A"], 60.0)
    assert not cycle.codes_changed(["A"], 120.0)
    assert not cycle.codes_changed(["A", "B"], 300.0)
    assert cycle.codes_changed(["A", "B"], 660.0)
    assert not cycle.codes_changed(["B", "A"], 1300.0)
    assert cycle.diagnostics()["event_reads"] == 2
    app = ReadCycle(APP_READ_PLAN)
    assert not app.codes_changed([], 0.0) and not app.codes_changed(["A"], 1e6)


async def test_oa_5a_s06_the_provider_hands_the_mark_of_the_cycle_to_the_gate(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-5a-S06 (decision 26.12.2026, reading window): the provider takes
    the mark of the cycle for each ticket; the two queries of one cycle are
    one reading of the gate; a probe has no mark."""
    sim = open_web_api
    provider = build(sim, session)
    gateway = sim.gateway.gateway_id
    gate = provider._gate
    marks: list[Any] = []
    admit = gate.admit

    def spy(*args: Any, **kwargs: Any) -> Any:
        marks.append((args[3] if len(args) > 3 else None, kwargs.get("reading")))
        return admit(*args, **kwargs)

    gate.admit = spy  # type: ignore[method-assign]
    cycle = ReadCycle(O_PLAN)
    mark = cycle.begin()
    with cycle.request([PollGroup.FAST], [OUTDOOR]):
        await provider.query(gateway, [OUTDOOR])
    with cycle.request([PollGroup.CONTROL], [SETPOINT]):
        await provider.query(gateway, [SETPOINT])
    with reading(mark):
        await provider.probe(gateway)
    assert marks == [
        (Purpose.POLL_CORE, mark),
        (Purpose.POLL_SETTINGS, mark),
        (Purpose.PROBE_RECOVERY, None),
    ]


def test_oa_5a_s21_an_explicit_refresh_becomes_a_cycle_only_when_it_begins() -> None:
    """OA-5a-S21 (RV-OA-5a K3): an explicit refresh asked for is pending
    until a cycle begins under the lock; then every group is due at once and the refresh
    asks with the purpose explicit (here both groups were read longer ago
    than the spacing of the gate, OA-5a-N4-S07). When the cycle ends, groups
    it did not read get their deadlines back; read ones keep their new
    deadline."""
    cycle = ReadCycle(O_PLAN)
    deadlines = {PollGroup.FAST: 900.0, PollGroup.CONTROL: 950.0}
    cycle.explicit_pending = True
    assert not cycle.explicit
    cycle.begin()  # a cycle without its deadlines takes nothing up
    assert cycle.explicit_pending and not cycle.explicit
    cycle.begin(deadlines, deadlines, 1000.0)
    assert cycle.explicit and not cycle.explicit_pending
    assert deadlines == {PollGroup.FAST: 1000.0, PollGroup.CONTROL: 1000.0}
    with cycle.request([PollGroup.FAST], ["/a"]):
        assert current_purpose() is Purpose.EXPLICIT
    deadlines[PollGroup.CONTROL] = 1900.0  # read by the cycle
    cycle.end(deadlines)
    assert deadlines == {PollGroup.FAST: 900.0, PollGroup.CONTROL: 1900.0}
    assert not cycle.explicit
    cycle.end(deadlines)
    assert deadlines == {PollGroup.FAST: 900.0, PollGroup.CONTROL: 1900.0}


def _item(path: str, status: int = 200) -> BatchItemResult:
    """One item of a bulk answer: a value (200) or an item error."""
    if status == 200:
        resource = Resource(path, has_value=True, value=1)
        return BatchItemResult("gateway-1", path, 200, resource=resource)
    return BatchItemResult("gateway-1", path, status, gateway_status=status)


def test_oa_5a_n4_s07_an_explicit_refresh_leaves_out_a_group_the_plan_just_read() -> (
    None
):
    """OA-5a-N4-S07 (OA-P-13, AK-22; RV-OA-5a-N4 W-2): an explicit refresh
    becomes the cycle of the groups a bulk query read with success at least
    the spacing of the gate ago (main interval less half a wake-up), also of
    a slow group, of a group asked without an answer and of a group never
    read; a group read later keeps its deadline and gets none back at the
    end, so the refresh never reads it a second time beside the plan."""
    cycle = ReadCycle(O_PLAN)
    main = O_PLAN.intervals[PollGroup.FAST].total_seconds()
    spacing = main - O_PLAN.wake_interval.total_seconds() / 2
    now = 10_000.0
    cycle.begin(now=now - spacing)
    cycle._answered(("/a", "/x"), (PollGroup.FAST, None), (_item("/a"), _item("/x")))
    cycle.begin(now=now - spacing + 1.0)  # one second later
    cycle._answered(("/b",), (PollGroup.CONTROL,), (_item("/b"),))
    cycle._answered(("/c",), (PollGroup.SLOW,), (_item("/c", 503),))  # no reading
    assert not cycle.read_lately(PollGroup.FAST, now)
    assert cycle.read_lately(PollGroup.CONTROL, now)
    assert not cycle.read_lately(PollGroup.SLOW, now)
    assert not cycle.read_lately(PollGroup.ENERGY, now)
    deadlines = {
        PollGroup.FAST: now + 100.0,
        PollGroup.CONTROL: now + 200.0,
        PollGroup.SLOW: now + 300.0,
    }
    before = dict(deadlines)
    cycle.explicit_pending = True
    groups = (PollGroup.FAST, PollGroup.CONTROL, PollGroup.SLOW, PollGroup.ENERGY)
    cycle.begin(deadlines, groups, now)
    assert cycle.explicit
    assert deadlines == {
        PollGroup.FAST: now,
        PollGroup.CONTROL: before[PollGroup.CONTROL],
        PollGroup.SLOW: now,
        PollGroup.ENERGY: now,
    }
    cycle.end(deadlines)  # nothing read: the deadlines it moved come back
    assert deadlines == {**before, PollGroup.ENERGY: now}


async def test_oa_5a_n4_s12_a_failed_bulk_query_is_no_reading() -> None:
    """OA-5a-N4-S12 (RV-OA-5a-N4 W-2): a bulk query that fails or answers
    only with errors is no reading of its groups; one that answers counts as
    a reading at the time of its cycle."""
    cycle = ReadCycle(O_PLAN)
    cycle.begin(now=1000.0)
    failing = SimpleNamespace(
        get_resources_bulk=AsyncMock(side_effect=ServiceUnavailable(503))
    )
    with pytest.raises(ServiceUnavailable):
        await cycle.read(failing, "gateway-1", ["/a"], (PollGroup.FAST,))
    errors = SimpleNamespace(
        get_resources_bulk=AsyncMock(return_value=(_item("/b", 404),))
    )
    await cycle.read(errors, "gateway-1", ["/b"], (PollGroup.CONTROL,))
    assert not cycle.read_lately(PollGroup.FAST, 1001.0)
    assert not cycle.read_lately(PollGroup.CONTROL, 1001.0)
    answering = SimpleNamespace(
        get_resources_bulk=AsyncMock(return_value=(_item("/a"), _item("/x")))
    )
    await cycle.read(answering, "gateway-1", ["/a", "/x"], (PollGroup.FAST, None))
    assert cycle.read_lately(PollGroup.FAST, 1001.0)
    assert not cycle.read_lately(PollGroup.CONTROL, 1001.0)


def test_oa_5a_n4_s15_a_partial_answer_reads_only_complete_groups() -> None:
    """OA-5a-N4-S15 (RV-OA-5a-N4 K-2): in a bulk query that answered in
    part a group counts as read when each of its paths came with a value or
    with an answer the plant gives for good (404, 403). A path without an
    answer (an item error such as 500 or 504, or no item at all) leaves its
    group unread for the whole cycle, also when another bulk query of the
    cycle answers its other paths, and takes back a reading of it from an
    earlier cycle: an explicit refresh then reads the group again. Only the
    first error of a run of errors of a path does so (W-3, round 3): one
    read again at once per fault, then the path counts as done until it
    answers; an answer for good (404) ends the run as a value does, so the
    next error takes the group back again (K-7, round 4)."""
    assert {403, 404} == SETTLED_STATUSES
    cycle = ReadCycle(O_PLAN)
    fast, control, slow = PollGroup.FAST, PollGroup.CONTROL, PollGroup.SLOW
    cycle.begin(now=1000.0)
    chunk = ("/f1", "/f2", "/c1", "/c2")
    cycle._answered(
        chunk,
        (fast, fast, control, control),
        (_item("/f1"), _item("/f2", 500), _item("/c1"), _item("/c2", 404)),
    )
    assert not cycle.read_lately(fast, 1001.0), "a main reading without an answer"
    assert cycle.read_lately(control, 1001.0), "a path the plant does not have"
    # A second bulk query of the same cycle answers the rest of the group:
    # the group stays unread in this cycle; a missing item counts as no answer.
    cycle._answered(("/f3",), (fast,), (_item("/f3"),))
    assert not cycle.read_lately(fast, 1001.0)
    cycle._answered(("/s1", "/s2"), (slow, slow), (_item("/s1"),))
    assert not cycle.read_lately(slow, 1001.0)
    # The next cycle reads the group whole; a later item error takes it back.
    cycle.begin(now=1100.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2")))
    assert cycle.read_lately(fast, 1101.0)
    cycle.begin(now=1200.0)
    cycle._answered(
        ("/f2", "/c1", "/s1"),
        (fast, control, slow),
        (_item("/f2", 504), _item("/c1", 403), _item("/s1")),
    )
    assert not cycle.read_lately(fast, 1201.0)
    assert cycle.read_lately(control, 1201.0)
    # W-3: the path keeps failing: it took its group back once in this run
    # of errors (the refresh read it again), now it counts as done until
    # it answers; a new run of errors takes the group back once more.
    cycle.begin(now=1260.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2", 504)))
    assert cycle.read_lately(fast, 1261.0)
    cycle.begin(now=1300.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2", 500)))
    assert cycle.read_lately(fast, 1301.0)
    cycle.begin(now=1400.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2")))
    cycle.begin(now=1500.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2", 500)))
    assert not cycle.read_lately(fast, 1501.0)
    # K-7: 500, then 404, then 500: the answer for good ends the run of errors.
    cycle.begin(now=1600.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2", 404)))
    assert cycle.read_lately(fast, 1601.0)
    cycle.begin(now=1700.0)
    cycle._answered(("/f1", "/f2"), (fast, fast), (_item("/f1"), _item("/f2", 500)))
    assert not cycle.read_lately(fast, 1701.0)


def test_oa_5a_s22_only_settings_ask_again_when_the_level_holds_them_back() -> None:
    """OA-5a-S22 (RV-OA-5a W5): an explicit request of settings alone that
    the level of the gate does not admit asks again with the subset settings; main
    readings, other reasons and cycles that are no explicit refresh do not."""
    cycle = ReadCycle(O_PLAN)
    stage, spaced = HeldBack(HELD_BY_LEVEL), HeldBack("spacing")
    assert cycle.settings_subset([PollGroup.CONTROL], stage) is None
    cycle.explicit_pending = True
    cycle.begin({}, (), 0.0)
    assert cycle.settings_subset([PollGroup.CONTROL], stage) is Subset.SETTINGS
    assert cycle.settings_subset([PollGroup.CONTROL, PollGroup.FAST], stage) is None
    assert cycle.settings_subset([PollGroup.CONTROL, None], stage) is None
    assert cycle.settings_subset([PollGroup.CONTROL], spaced) is None
    assert cycle.settings_subset([], stage) is None


class _Bulk:
    """A client that records each bulk query with the purpose, mark and
    subset it was asked under; it holds back the first ones it is told to."""

    def __init__(self, *held: Exception) -> None:
        self.held = list(held)
        self.calls: list[tuple[str, tuple[str, ...], Purpose, object, object]] = []

    async def get_resources_bulk(
        self, gateway_id: str, paths: Any, subset: Subset | None = None
    ) -> tuple[()]:
        self.calls.append(
            (gateway_id, tuple(paths), current_purpose(), current_reading(), subset)
        )
        if self.held:
            raise self.held.pop(0)
        return ()


async def test_oa_cs_s01_an_explicit_refresh_no_cycle_takes_up_lapses() -> None:
    """OA-CS-S01 (M-OA-CS-6, M-OA-CS-7): the explicit refresh in place of the
    next cycle is asked for while its refresh runs; when no cycle takes it
    up (a pause, a discovery cycle) or the refresh fails, it lapses, so the
    next regular cycle is no explicit refresh."""
    cycle = ReadCycle(O_PLAN)
    seen: list[bool] = []

    async def no_cycle() -> None:
        seen.append(cycle.explicit_pending)

    async def failing() -> None:
        seen.append(cycle.explicit_pending)
        raise RuntimeError("the refresh failed")

    await cycle.explicit_cycle(no_cycle)
    assert not cycle.explicit_pending
    with pytest.raises(RuntimeError):
        await cycle.explicit_cycle(failing)
    assert seen == [True, True]
    assert not cycle.explicit_pending
    cycle.begin({PollGroup.FAST: 900.0}, (PollGroup.FAST,), 0.0)
    assert not cycle.explicit


async def test_oa_cs_s02_a_bulk_query_carries_its_purpose_and_mark() -> None:
    """OA-CS-S02 (M-OA-CS-4, M-OA-CS-5): a bulk query of the cycle asks the
    client with the purpose of its groups and the mark of the cycle; an
    explicit request of settings alone that the level holds back asks again
    under the same purpose and mark with the subset settings; any other
    held-back query is not asked again."""
    cycle = ReadCycle(O_PLAN)
    mark = cycle.begin()
    client = _Bulk()
    assert await cycle.read(client, "gw", ["/a"], (PollGroup.FAST,)) == ()
    assert client.calls == [("gw", ("/a",), Purpose.POLL_CORE, mark, None)]
    held = _Bulk(HeldBack(HELD_BY_LEVEL))
    with pytest.raises(RequestDeferred):
        await cycle.read(held, "gw", ["/s"], (PollGroup.CONTROL,))
    assert len(held.calls) == 1
    cycle.explicit_pending = True
    mark = cycle.begin({}, (), 0.0)
    held = _Bulk(HeldBack(HELD_BY_LEVEL))
    try:
        assert await cycle.read(held, "gw", ["/s"], (PollGroup.CONTROL,)) == ()
    except RequestDeferred:
        pytest.fail("the settings were not asked again with the subset settings")
    assert held.calls == [
        ("gw", ("/s",), Purpose.EXPLICIT, mark, None),
        ("gw", ("/s",), Purpose.EXPLICIT, mark, Subset.SETTINGS),
    ]
    spaced = _Bulk(HeldBack("spacing"))
    with pytest.raises(RequestDeferred):
        await cycle.read(spaced, "gw", ["/s"], (PollGroup.CONTROL,))
    assert len(spaced.calls) == 1
    assert current_purpose() is Purpose.UNCLASSIFIED and current_reading() is None


async def test_oa_5a_s12_discovery_in_level_low_reads_only_its_core_parts(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-5a-S12 (RV-OA-5b W2): the provider and its resource client hand
    the subset of a request to the gate; in level low discovery reads the
    core parts (subset core) and defers the rest without sending it."""
    sim = open_web_api
    provider = build(sim, session)
    gateway = sim.gateway.gateway_id
    gate = provider._gate
    client = provider.resource_client(gateway)
    with request_purpose(Purpose.DISCOVERY):
        await provider.query(gateway, [OUTDOOR])  # the gate learns the gateway
        known(gate, 220, gateway)
        assert gate.level(gateway) is Level.LOW
        sent = len(sim.requests(gateway))
        with pytest.raises(RequestDeferred):
            await client.get_resource(gateway, SETPOINT)
        with pytest.raises(RequestDeferred):
            await client.get_resources_bulk(gateway, [SETPOINT])
        assert len(sim.requests(gateway)) == sent  # nothing left
        try:
            known(gate, 220, gateway)
            await client.get_resources_bulk(gateway, [OUTDOOR], subset=Subset.CORE)
            known(gate, 220, gateway)
            await client.get_resource(gateway, OUTDOOR, subset=Subset.CORE)
        except RequestDeferred:
            pytest.fail("a core part was deferred in level low")
        assert len(sim.requests(gateway)) == sent + 2


def test_ar15_the_read_plan_and_the_read_cycle_need_no_home_assistant() -> None:
    """AR-15 (RV-OA-5a K5): read_plan.py and read_cycle.py import no Home
    Assistant, also not through the modules they import (loaded with Home
    Assistant refused)."""
    for name in ("read_plan", "read_cycle"):
        tree = ast.parse((PACKAGE / f"{name}.py").read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or ""]
                names.extend(alias.name for alias in node.names)
                assert not any(item.startswith("homeassistant") for item in names), name
    result = run_alone(
        "import custom_components.bosch_buderus_heating.read_plan\n"
        "import custom_components.bosch_buderus_heating.read_cycle\n"
    )
    assert result.returncode == 0, result.stderr[-2000:]
