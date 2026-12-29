"""ON-4: the substitute matrix of the local access and a cloud (AENDERUNGEN
0f Nr. 26 and 27; plan 3.9 paired_reads, F-12).

Each test runs an AL entry (the local access and the app cloud) or an OL
entry (the local access and the Open Web API) of the mode harness with the
matrix plant of tests/helpers/oa_on4_matrix.py: real cycles of the
coordinators and of the local scheduler against the app loopback, the
simulator of the Open Web API and a local interface that can fail, every
timer on one test clock, Home Assistant's time with it. The source of the
Open Web API stays dark until the switch of package ON-3; these tests switch
it on for the test only.

- (a) a reading of both sources: the local value comes first while it is
  valid; when the local access fails, the cloud value follows within one
  main interval (the Open Web API reads it at most once per main interval);
  when the local access is back, the local value is shown again, and a
  counter neither goes back nor counts twice.
- (b) a reading only the local access has: the local plant view shows it
  under AL and OL; once the local access fails it is unavailable after its
  validity. Built by package ON-2 (0f Nr. 26): until then a known gap.
- (c) a reading only the cloud has: after its validity in an outage of the
  cloud it is unavailable; the local access is no way back for it.
- (d) the cloud fails: the readings of both sources go on locally without a
  gap.
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, Final

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.helpers.local_answers import HOT_GAS
from tests.helpers.mode_harness import GATEWAY_ID, ModeHarness
from tests.helpers.oa_ll_runs import known_gap, local_targets
from tests.helpers.oa_on4_matrix import (
    HEAT_DEMAND,
    PAIRED,
    PAIRED_ENTITY,
    PRESSURE,
    PRESSURE_ENTITY,
    SHOWN_LOCAL,
    STEP,
    WORKING_TIME,
    WORKING_TIME_ENTITY,
    MatrixLocal,
    Run,
    cloud_down,
    cloud_value,
    count_on,
    counter_parts,
    main_interval,
    matrix_harness,
    plant_coordinator,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

MODES: Final = ("AL", "OL")
# The source of the entry runs with the plan of its first complete
# discovery and shows the paired reading locally within this time.
SETTLE_LIMIT: Final = 2400.0
# A window in which the local value of the paired reading stays valid.
WINDOW: Final = 900.0
# The owner of the readings only the local access has (0f Nr. 26).
ON_2: Final = "ON-2"
# The heat pump's hot gas temperature: the app does not have it; the heat
# demand: the Open Web API does not have it.
ONLY_LOCAL: Final = {
    "AL": (HOT_GAS, f"{GATEWAY_ID}:local_only:heatSources:hs1:refrigerant:hotGasTemp"),
    "OL": (HEAT_DEMAND, f"{GATEWAY_ID}:heatSources:actualHeatDemand:values"),
}
# The local access reads the working time of a heat pump once an hour
# (local scheduler of the matrix plant, measured).
COUNTER_LOCAL: Final = 3600.0
# The value of the heat demand the local interface answers (a list).
HEAT_DEMAND_SHOWN: Final = "ch"
# A larger request quota of the account for the outage of the Open Web API
# (the validity of its main readings, 45 min, keeps the run within TL-20).
LARGE_QUOTA: Final = 4000


def local_expiry(harness: ModeHarness, path: str) -> float:
    """The age from which the local value of a path is expired (three
    target intervals of the local access, local_polling/inventory.py)."""
    targets, _condition = local_targets(harness)
    assert path in targets, sorted(targets)
    return 3.0 * targets[path]


def unit_of(hass: HomeAssistant, run: Run, unique_id: str) -> Any:
    state = hass.states.get(run.entities[unique_id])
    assert state is not None, unique_id
    return state.attributes.get("unit_of_measurement")


def assert_local_while_valid(run: Run, down: float, expiry: float) -> None:
    """The local value read last when the local access failed (at ``down``)
    stays valid below ``down + expiry``: up to ``down + expiry - STEP`` every
    sample of the paired reading shows it (source local), no cloud value."""
    valid = [
        item
        for item in run.since(PAIRED_ENTITY, down)
        if item.at <= down + expiry - STEP
    ]
    assert valid, run.samples[PAIRED_ENTITY]
    assert [(item.state, item.source) for item in valid] == [
        (SHOWN_LOCAL[PAIRED], "local")
    ] * len(valid), (down, expiry, valid)


def paired_shown_locally(run: Run) -> bool:
    try:
        coordinator = plant_coordinator(run.harness)
    except AssertionError:  # a new source starts
        return False
    sample = run.last(PAIRED_ENTITY)
    return PAIRED in coordinator._local_served and sample.source == "local"


async def settled(run: Run) -> Any:
    """Run until the paired reading is shown from the local access by one
    and the same coordinator for three steps in a row (the first complete
    discovery restarts the source of an O entry with its plan once; the
    Open Web API then skips the paired reading while the local value is
    valid); returns that coordinator."""
    seen: list[int] = []

    def steady() -> bool:
        if not paired_shown_locally(run):
            seen.clear()
            return False
        coordinator = plant_coordinator(run.harness)
        if run.harness.mode.startswith("O") and (
            coordinator.read_plan.paired_reads.value != "skip_while_local"
        ):
            seen.clear()
            return False
        seen.append(id(coordinator))
        return len(seen) >= 3 and len(set(seen[-3:])) == 1

    await run.run_until(steady, SETTLE_LIMIT, "never shown locally by one coordinator")
    return plant_coordinator(run.harness)


def assert_cloud_budget(
    harness: ModeHarness, reads: list[float], coordinator: Any
) -> None:
    """While the local value is valid, the Open Web API does not read the
    paired reading (skip_while_local); the app reads it no more often than
    its slower rate."""
    if harness.mode.startswith("O"):
        assert reads == [], reads
        return
    slower = coordinator.read_plan.paired_interval.total_seconds()
    gaps = [later - earlier for earlier, later in itertools.pairwise(reads)]
    assert all(gap >= slower - STEP for gap in gaps), (slower, reads)


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s01_both_sources_local_first_the_cloud_within_a_main_interval(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S01 (0f Nr. 27 (a), F-12, OA-F-21; AL and OL): the return
    temperature, a paired reading of both clouds, is shown with the local
    value (source local) as long as it is valid; meanwhile the Open Web API
    does not read it at all, the app at its slower rate. Then the local
    access fails: the entity never turns unavailable, keeps the local value
    while it is valid and shows the cloud value (source cloud) once the local
    value expired, within one main
    interval of the cloud after that, and the cloud reads the reading for the
    switch, within one main interval of the expiry (the Open Web API exactly
    once: at most one substitute read per main interval)."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await settled(run)
        main = main_interval(coordinator)
        start = harness.clock.monotonic()
        # At least a main interval: the cloud copy is then older than its
        # rate when the local value expires (it is read for the switch).
        await run.run_for(max(WINDOW, main))
        assert [
            (item.state, item.source) for item in run.since(PAIRED_ENTITY, start)
        ] == [(SHOWN_LOCAL[PAIRED], "local")] * len(run.since(PAIRED_ENTITY, start))
        assert_cloud_budget(harness, run.read_times(PAIRED, start + STEP), coordinator)
        expiry = local_expiry(harness, PAIRED)
        copy = coordinator.data[PAIRED]
        rate = coordinator._scheduled_period(copy.resource)
        assert rate is not None
        copy_age = (dt_util.utcnow() - copy.last_success).total_seconds()
        local.down = True
        down = harness.clock.monotonic()
        switched = await run.run_until(
            lambda: run.last(PAIRED_ENTITY).source == "cloud",
            expiry + main + STEP,
            "the cloud value never followed",
        )
        assert switched - down <= expiry + main, (switched - down, expiry, main)
        # A valid local value comes first: no cloud value before it expired.
        assert_local_while_valid(run, down, expiry)
        await run.run_until(
            lambda: bool(run.read_times(PAIRED, down + expiry - STEP)),
            main + 2 * STEP,
            "the cloud never read the paired reading",
        )
        (first, *_more) = run.read_times(PAIRED, down + expiry - STEP)
        assert first - (down + expiry) <= main + STEP, (first - down, expiry, main)
        # Older than its rate at the switch: read for the switch at once, not
        # at the cloud's rate (coordinator stand-in read, F-12).
        assert copy_age + switched - down >= rate.total_seconds(), (copy_age, rate)
        assert first - switched <= STEP, (first - down, switched - down)
        await run.run_for(2 * STEP)
        shown = run.since(PAIRED_ENTITY, down)
        assert not [item for item in shown if item.unavailable], shown
        assert (run.last(PAIRED_ENTITY).state, run.last(PAIRED_ENTITY).source) == (
            cloud_value(harness, PAIRED),
            "cloud",
        )
        if mode == "OL":
            reads = run.read_times(PAIRED, down)
            assert len(reads) == 1, reads


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s02_back_to_local_within_two_wake_ups(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S02 (0f Nr. 27 (a), F-12; AL and OL): the local access fails
    until the return temperature shows the cloud value, then answers again.
    No cloud value before the local value expired, the cloud value within a
    main interval after. The local value is shown again within two wake-ups
    (source local), never
    unavailable on the way, and stays for a main interval of the cloud,
    during which the Open Web API does not read the reading."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await settled(run)
        main = main_interval(coordinator)
        expiry = local_expiry(harness, PAIRED)
        local.down = True
        down = harness.clock.monotonic()
        switched = await run.run_until(
            lambda: run.last(PAIRED_ENTITY).source == "cloud",
            expiry + main + STEP,
            "the cloud value never followed",
        )
        assert switched - down <= expiry + main, (switched - down, expiry, main)
        assert_local_while_valid(run, down, expiry)
        local.down = False
        back = harness.clock.monotonic()
        returned = await run.run_until(
            lambda: run.last(PAIRED_ENTITY).source == "local",
            2 * STEP,
            "the local value did not come back within two wake-ups",
        )
        await run.run_for(main)
        assert not [item for item in run.since(PAIRED_ENTITY, down) if item.unavailable]
        shown = run.since(PAIRED_ENTITY, returned)
        assert [(item.state, item.source) for item in shown] == [
            (SHOWN_LOCAL[PAIRED], "local")
        ] * len(shown)
        if mode == "OL":
            assert run.read_times(PAIRED, back + STEP) == [], run.reads


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s06_back_to_local_without_a_counter_jump(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S06 (0f Nr. 27 (a), F-12 "Rückkehr ohne Zählersprung",
    NFR-ZU-04; AL and OL): the local access answers the working time of the
    heat pump (a counter of both sources) with the cloud's seconds. It fails;
    while it is down the heat pump runs an hour of heating. Back again, the
    counter shows the hour once within one local counter interval and stays
    there: it never goes back and stands exactly 1 h above its start (no
    doubled amount, no jump), in the same unit throughout. The return
    temperature keeps its local value while that is valid."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        local.documents[WORKING_TIME] = {
            "type": "emonValue",
            "writeable": 0,
            "unit": "s",
            "values": counter_parts(harness, WORKING_TIME),
        }
        run = Run.watch(
            hass, harness, [PAIRED_ENTITY, WORKING_TIME_ENTITY], [PAIRED, WORKING_TIME]
        )
        coordinator = await settled(run)
        main = main_interval(coordinator)
        counter = run.last(WORKING_TIME_ENTITY)
        assert counter.state is not None and not counter.unavailable, counter
        unit = unit_of(hass, run, WORKING_TIME_ENTITY)
        begin = float(counter.state)
        local.down = True
        down = harness.clock.monotonic()
        # An hour of heating while the local access is down.
        count_on(harness, local, WORKING_TIME, "ch", 3600)
        expiry = local_expiry(harness, PAIRED)
        switched = await run.run_until(
            lambda: run.last(PAIRED_ENTITY).source == "cloud",
            expiry + main + STEP,
            "the cloud value never followed",
        )
        assert switched - down <= expiry + main, (switched - down, expiry, main)
        assert_local_while_valid(run, down, expiry)
        local.down = False
        await run.run_until(
            lambda: (
                run.last(WORKING_TIME_ENTITY).state
                not in (None, counter.state, "unavailable")
            ),
            COUNTER_LOCAL + 2 * STEP,
            "the counter never showed the hour",
        )
        await run.run_for(5 * STEP)
        values = [
            float(item.state)
            for item in run.since(WORKING_TIME_ENTITY, down)
            if not item.unavailable and item.state is not None
        ]
        assert all(later >= earlier for earlier, later in itertools.pairwise(values)), (
            values
        )
        # The hour once: neither twice nor a jump, and it stays there.
        assert [value for value in values if value != pytest.approx(begin)] == [
            pytest.approx(begin + 1.0)
        ] * len([value for value in values if value != pytest.approx(begin)]), (
            begin,
            values,
        )
        assert values[-6:] == [pytest.approx(begin + 1.0)] * 6, (begin, values)
        assert unit_of(hass, run, WORKING_TIME_ENTITY) == unit


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s03_a_reading_only_the_local_access_has(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S03 (0f Nr. 26 and 27 (b); AL and OL): the local access
    answers a reading the cloud of the entry does not have (AL: the hot gas
    temperature the app lacks; OL: the heat demand the Open Web API lacks).
    The local plant view shows it with the local value (source local); once
    the local access fails it turns unavailable after its validity and the
    cloud never reads it. Package ON-2 builds the reading under AL and OL
    (OA-ON P1): until then a known gap, everything else is checked first."""
    path, unique_id = ONLY_LOCAL[mode]
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY, unique_id], [path])
        await settled(run)
        expected = HEAT_DEMAND_SHOWN if path == HEAT_DEMAND else SHOWN_LOCAL[path]
        # The local access reads the reading, the cloud has no such path.
        assert [item for _at, item in local.read_at if item == path]
        assert run.read_times(path, 0.0) == [], run.reads
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        state = None if entity_id is None else hass.states.get(entity_id)
        value_shown = state is not None and state.state == expected
        if mode == "AL":
            # Under AL the local plant view shows it today (with its value,
            # unavailable after its validity); the source is not named.
            assert value_shown, state
        source_named = (
            value_shown
            and state is not None
            and (state.attributes.get("source") == "local")
        )
        if value_shown:
            run = Run.watch(hass, harness, [unique_id], [path])
            local.down = True
            down = harness.clock.monotonic()
            expiry = local_expiry(harness, path)
            await run.run_for(expiry + 2 * STEP)
            assert run.last(unique_id).unavailable, run.samples[unique_id]
            assert not [
                item
                for item in run.since(unique_id, down)
                if item.at < down + expiry - STEP and item.unavailable
            ], run.samples[unique_id]
            assert run.read_times(path, 0.0) == [], run.reads
        known_gap(
            source_named,
            ON_2,
            f"{mode}: the local plant view does not show the {path} the cloud"
            " lacks with source local (0f Nr. 26, OA-ON P1)",
        )


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s04_a_reading_only_the_cloud_has_ends_with_its_validity(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S04 (0f Nr. 27 (c); AL and OL): the local plant has no system
    pressure; the entity shows the cloud value (source cloud). The cloud
    fails: the value stays at least until its validity limit (coordinator
    validity_limit from its last answer) and is unavailable once that and
    the hold over failed refreshes (cloud_hold, hold_max) ran out,
    although the local access keeps answering its other readings: it is no
    way back for this reading. OL runs with an account of a larger quota
    (main interval 15 min)."""
    local = MatrixLocal(leave_out=[PRESSURE])
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
        quota=LARGE_QUOTA if mode == "OL" else None,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY, PRESSURE_ENTITY], [PRESSURE])
        coordinator = await settled(run)
        main = main_interval(coordinator)
        await run.run_until(
            lambda: run.last(PRESSURE_ENTITY).state == cloud_value(harness, PRESSURE),
            main + STEP,
            "the cloud value of the pressure is not shown",
        )
        assert run.last(PRESSURE_ENTITY).source == "cloud"
        cloud_down(harness, True)
        down = harness.clock.monotonic()
        snapshot = coordinator.data[PRESSURE]
        limit = coordinator.validity_limit(snapshot)
        assert limit is not None
        ends = (
            down
            + (snapshot.last_success + limit - harness.bridge.start).total_seconds()
            - harness.bridge.elapsed
        )
        # Over a failed refresh the entities show their last values for the
        # hold of the plan (cloud_hold) at most, from the first failed cycle.
        hold = coordinator.read_plan.hold_max.total_seconds()
        gone = await run.run_until(
            lambda: run.last(PRESSURE_ENTITY).unavailable,
            max(0.0, ends - harness.clock.monotonic()) + hold + main + STEP,
            "the cloud value outlived its validity and the hold",
        )
        assert gone >= ends, (gone - down, ends - down)
        before = [
            item for item in run.since(PRESSURE_ENTITY, down) if item.at < ends - STEP
        ]
        assert before and not [item for item in before if item.unavailable], before
        await run.run_for(2 * STEP)
        assert run.last(PRESSURE_ENTITY).unavailable, run.last(PRESSURE_ENTITY)
        assert not [
            item for item in run.since(PRESSURE_ENTITY, down) if item.source == "local"
        ]
        # The local access went on answering its readings all the while.
        assert run.last(PAIRED_ENTITY).source == "local"


@pytest.mark.parametrize("mode", MODES)
async def test_oa_on_4_s05_the_cloud_fails_both_sources_go_on_locally(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-4-S05 (0f Nr. 27 (d), OA-F-20; AL and OL): the cloud of the
    entry fails for half an hour (past the validity of the app's readings,
    within that of the Open Web API). The return temperature, a reading of
    both sources, goes on with the local value (source local) in every
    step, never unavailable, and the local access keeps reading it; a gap of
    the local access shorter than the validity of its value changes nothing
    either (a valid local value comes first)."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        await settled(run)
        cloud_down(harness, True)
        down = harness.clock.monotonic()
        await run.run_for(1800.0)
        reads = [at for at, item in local.read_at if item == PAIRED and at > down]
        assert reads and max(reads) > down + 1800.0 - 3 * STEP, reads
        # Within the outage a gap of the local access shorter than the
        # validity of its value changes nothing either.
        expiry = local_expiry(harness, PAIRED)
        local.down = True
        gap = harness.clock.monotonic()
        await run.run_for(expiry - STEP)
        assert_local_while_valid(run, gap, expiry)
        local.down = False
        await run.run_for(2 * STEP)
        shown = run.since(PAIRED_ENTITY, down)
        assert [(item.state, item.source) for item in shown] == [
            (SHOWN_LOCAL[PAIRED], "local")
        ] * len(shown)
