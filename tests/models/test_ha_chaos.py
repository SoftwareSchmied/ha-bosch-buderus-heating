"""MOD-04 HA-Chaos in the profiles ci and chaos (plan 8.4, AK-12; package
OA-MOD4) and the self-tests of the model (OA-MOD4-S01 to S11).

The model is tests/models/ha_chaos.py. In the profile "ci" of every suite
the 8 examples of 12 steps of plan 8.4 (framework.py, MOD-04) run as 16
tests of one example of 6 steps each, every one with a fixed seed: the
same 96 steps with P1-P11 after each, every test within TL-20 (an example
of 12 steps took up to 20 s under load). The profile "chaos"
(BBH_HYPOTHESIS_PROFILE=chaos, marker chaos; G-E2E) runs one test with
BBH_CHAOS_EXAMPLES random examples of the chaos steps of MOD-04.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Final

import pytest
from homeassistant.helpers import entity_registry as er
from hypothesis import Phase, seed, settings
from hypothesis.stateful import run_state_machine_as_test

from custom_components.bosch_buderus_heating import managed_local
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
)
from custom_components.bosch_buderus_heating.recordings import (
    manager as recordings_manager,
)
from tests.helpers.mode_harness import (
    CHECKS,
    STEPS,
    Named,
    Register,
    TransitionEvidence,
    transition_table,
    transition_variants,
)
from tests.models import ha_chaos
from tests.models.framework import (
    CHAOS,
    CHAOS_EXAMPLES_VARIABLE,
    InvariantBroken,
    active_profile,
    model_profile,
    model_settings,
)
from tests.models.ha_chaos import (
    MATRIX_FOUND,
    MODEL_FOUND,
    Accesses,
    ChaosHarness,
    Gap,
    HaChaos,
    LoopRunner,
    Setup,
    judged,
    offered,
    pick,
    run_in_thread,
    step_end,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

# Plan 8.4: MOD-04 "ci" 8 examples of 12 steps, here as PARTS tests per
# example with a part of the steps each (TL-20).
PARTS: Final = 2
CI: Final = model_profile("MOD-04", "ci")
CI_TESTS: Final = CI.max_examples * PARTS
CI_STEPS: Final = CI.stateful_step_count // PARTS
# A failing ci example shrinks in this test: up to this long.
SHRINK_LIMIT: Final = 300
IS_CHAOS: Final = active_profile() == CHAOS


class GapStillOpen(AssertionError):
    """The witness of a known gap still fails its check at its last step."""


def _setup(hass, hass_storage, tmp_path, caplog) -> LoopRunner:
    HaChaos.setup = Setup(hass, hass_storage, tmp_path, caplog, dict(hass_storage))
    HaChaos.runner = LoopRunner(hass.loop)
    return HaChaos.runner


def _clear() -> None:
    HaChaos.setup = HaChaos.runner = None


def ci_settings() -> settings:
    """One example of CI_STEPS steps on the ci settings of MOD-04."""
    return settings(
        model_settings("MOD-04", "ci"),
        max_examples=1,
        stateful_step_count=CI_STEPS,
    )


# ------------------------------------------------------------ the profiles
@pytest.mark.skipif(IS_CHAOS, reason="the profile chaos runs the long model run")
@pytest.mark.timeout(SHRINK_LIMIT)
@pytest.mark.parametrize("number", range(CI_TESTS))
async def test_mod_04_keeps_p1_to_p11_through_random_steps(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, number
) -> None:
    """MOD-04 (profile ci, AK-12): one example of the HA chaos with a seed of
    its own: random steps of the transition table, reloads, new starts and
    outages with return of the servers of the mode in the mode harness; after
    every step P1-P11, the mode of the step table and no check failing but
    the named gaps (FOUND_TODAY of the matrix, MODEL_FOUND). A failure shows
    the seed, the check, the findings and the named steps; hypothesis then
    shrinks the example to the shortest sequence that still fails."""
    machine = seed(ha_chaos.CI_SEED + number)(ha_chaos.example_machine(number))
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner, lambda: run_state_machine_as_test(machine, settings=ci_settings())
        )
    finally:
        _clear()
    assert machine.examples >= 1


@pytest.mark.chaos
@pytest.mark.skipif(not IS_CHAOS, reason="BBH_HYPOTHESIS_PROFILE=chaos only")
@pytest.mark.timeout(int(os.environ.get(CHAOS_EXAMPLES_VARIABLE) or "60") * 120 + 600)
async def test_mod_04_long_run(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """MOD-04 (profile chaos, G-E2E): BBH_CHAOS_EXAMPLES random examples of
    the chaos steps of MOD-04 in one Home Assistant, the examples that fail
    kept in the database of the profile."""
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    machine = type("HaChaosLongRun", (HaChaos,), {})
    try:
        await run_in_thread(
            runner,
            lambda: run_state_machine_as_test(
                machine, settings=model_settings("MOD-04", CHAOS)
            ),
        )
    finally:
        _clear()


# ------------------------------------------------------------- self-tests
def _state(mode: str, *, present: str = "", off: str = "") -> Accesses:
    return Accesses(
        frozenset(mode), frozenset(mode) | frozenset(present), frozenset(off)
    )


def test_the_steps_lead_where_the_transition_table_goes() -> None:
    """OA-MOD4-S01: every way of one step of the transition table (plan 4.4,
    with T09b) leads from its start mode to its end mode; a step this
    version refuses or that would leave no access is not offered (the join
    beside the other cloud, INV-03; removing the last access); the step back
    of a switched-off access and the removal of a resting access keep the
    table's modes."""
    for row in transition_table() + transition_variants():
        if len(row.steps) == 1:
            assert step_end(_state(row.start), row.steps[0]) == row.end, row.row
    assert step_end(_state("A"), "add_open_web_api") is None
    assert step_end(_state("L", present="A"), "add_open_web_api") is None
    assert step_end(_state("L"), "remove_local") is None
    assert step_end(_state("O"), "off_open_web_api") is None
    assert step_end(_state("L", present="O", off="O"), "on_open_web_api") == "OL"
    assert step_end(_state("L", present="O", off="O"), "add_app") is None
    assert step_end(_state("OL", present="A"), "remove_app") == "OL"
    assert (
        step_end(_state("AL", present="O", off="O"), "cloud_change_to_open_web_api")
        is None
    )


def test_only_the_steps_of_this_version_and_the_servers_of_the_mode(
    monkeypatch,
) -> None:
    """OA-MOD4-S02: the model offers the steps of STEPS that run with this
    version (a step of a later package is never drawn), a reload and a new
    start in every state, and an outage for each server of the mode only."""
    state = _state("AL")
    assert offered(state) == [
        "remove_app",
        "remove_local",
        "cloud_change_to_open_web_api",
        "reload",
        "restart",
        "outage_app",
        "outage_local",
    ]
    assert [step for step in offered(_state("O")) if step.startswith("outage")] == [
        "outage_open_web_api"
    ]
    monkeypatch.setitem(STEPS, "remove_local", "OA-99")  # type: ignore[arg-type]
    assert "remove_local" not in offered(state)


def test_each_seed_gives_its_own_steps_and_the_same_again() -> None:
    """OA-MOD4-S03: reproducible ci examples: the step of a choice depends
    only on the seed, the index of the step and the choice; the simplest
    choice (the first example of hypothesis) gives each of the 16 seeds of
    the profile ci a sequence of its own; any other choice names the same
    step at every index, and every offered step has a choice."""
    options = offered(_state("AL"))
    walks = {
        tuple(pick(options, ha_chaos.CI_SEED + number, index, 0) for index in range(6))
        for number in range(CI_TESTS)
    }
    assert len(walks) >= CI_TESTS - 2, walks
    again = [pick(options, 7, index, 0) for index in range(6)]
    assert again == [pick(options, 7, index, 0) for index in range(6)]
    # Any other choice names its step without the index (shrinking).
    assert {pick(options, 7, index, 3) for index in range(6)} == {options[2]}
    reach = [pick(options, 7, 0, choice) for choice in range(1, len(options) + 1)]
    assert reach == options


def _register(entities: dict[str, str], placeholders: tuple[str, ...] = ()) -> Register:
    rows = {
        ("sensor", unique_id): {
            "entity_id": entity_id,
            "name": None,
            "area_id": None,
            "labels": (),
            "disabled_by": None,
            "hidden_by": None,
            "icon": None,
            "device": None,
        }
        for unique_id, entity_id in entities.items()
    }
    states = {
        entity_id: {
            "state": "1",
            "unit": "°C",
            "state_class": "measurement",
            "device_class": None,
            "restored": entity_id in placeholders,
        }
        for entity_id in entities.values()
    }
    return Register(rows, states, {})


def _evidence(
    before: Register, after: Register, mode: str, start: str
) -> TransitionEvidence:
    evidence = TransitionEvidence(mode=mode, before=before, after=after)
    evidence.start = start
    return evidence


def test_a_failing_check_names_the_model_the_check_and_the_steps() -> None:
    """OA-MOD4-S04: a check a step fails fails the example with MOD-04, the
    check, the findings and the named steps; a check the matrix or the model
    names as a known gap for that step passes and is noted (known_hits),
    but only for its step, its modes and its findings."""
    machine = type("Probe", (HaChaos,), {})()
    machine.step("start in AL")
    machine.step("AL: remove_local")
    before = _register({"000123:a": "sensor.a", "000123:b": "sensor.b"})
    after = _register({"000123:a": "sensor.a"})
    gone = _evidence(before, after, "A", "AL")
    with pytest.raises(InvariantBroken) as caught:
        machine.verify("AL", "remove_local", gone, Named(), ("P1",))
    text = str(caught.value)
    assert text.startswith("MOD-04 P1 ") and "gone: ('sensor', '000123:b')" in text
    assert "AL: remove_local" in text
    # A known gap of the matrix: T05 (AL -> L by remove_app) P1 is OA-11a.
    assert MATRIX_FOUND[("AL", "remove_app")]["P1"] == "OA-11a"
    machine.verify(
        "AL", "remove_app", _evidence(before, after, "L", "AL"), Named(), ("P1",)
    )
    assert ("AL", "remove_app", "P1") in type(machine).known_hits
    # A gap of the model covers its findings only.
    local = _register({"000123:local_data_points_load": "sensor.load"})
    empty = _register({})
    machine.verify("A", "reload", _evidence(local, empty, "A", "A"), Named(), ("P1",))
    with pytest.raises(InvariantBroken):
        machine.verify("A", "reload", gone, Named(), ("P1",))
    with pytest.raises(InvariantBroken):
        machine.verify(
            "AL", "reload", _evidence(local, empty, "AL", "AL"), Named(), ("P1",)
        )
    # The replay of a witness takes its gap as known at no step.
    gap = next(g for g in MODEL_FOUND if (g.check, g.owner) == ("P1", "OA-11b"))
    machine.open_gap = gap
    with pytest.raises(InvariantBroken):
        machine.verify(
            "A", "reload", _evidence(local, empty, "A", "A"), Named(), ("P1",)
        )
    assert machine.gap_hit


def test_the_judged_evidence_leaves_out_inherited_and_slow_local_rows() -> None:
    """OA-MOD4-S05: an entity without an object before a step (a gap judged
    at an earlier step) and, with a local access at the end, the rows of the
    slow local reads (as P10a, and the late heat demand also in a reload or
    new start) are not judged again; the model's own log noise is no
    traceback; every other row and traceback stays."""
    before = _register(
        {"000123:a": "sensor.a", "000123:ghost": "sensor.ghost"},
        placeholders=("sensor.ghost",),
    )
    after = _register(
        {
            "000123:a": "sensor.a",
            "000123:ghost": "sensor.ghost",
            "000123:local_only:x": "sensor.x",
            "000123:new": "sensor.new",
        },
        placeholders=("sensor.ghost",),
    )
    evidence = _evidence(before, after, "AL", "AL")
    evidence.tracebacks = (
        "Fail to write a null byte into the self-pipe socket",
        "Error adding entity",
    )
    seen = judged(evidence)
    assert set(seen.before.entities) == {("sensor", "000123:a")}
    assert set(seen.after.entities) == {
        ("sensor", "000123:a"),
        ("sensor", "000123:new"),
    }
    assert seen.tracebacks == ("Error adding entity",)
    without_local = judged(_evidence(before, after, "A", "AL"))
    assert ("sensor", "000123:local_only:x") in without_local.after.entities
    # The heat demand comes late with the slow local reads (SLOW_LOCAL_ROWS):
    # new after a step, or read at once by a new start, it is not judged.
    demand = "000123:heatSources:actualHeatDemand:values"
    late = _register({"000123:a": "sensor.a", demand: "sensor.demand"})
    plain = _register({"000123:a": "sensor.a"})
    grown = judged(_evidence(plain, late, "L", "L"))
    assert set(grown.after.entities) == {("sensor", "000123:a")}
    restarted = _evidence(plain, plain, "L", "L")
    restarted.restarted = late
    assert set(judged(restarted).restarted.entities) == {("sensor", "000123:a")}
    other = _register({"000123:a": "sensor.a", "000123:other": "sensor.other"})
    restarted.restarted = other
    assert ("sensor", "000123:other") in judged(restarted).restarted.entities
    cloud = _evidence(plain, late, "A", "AL")
    assert ("sensor", demand) in judged(cloud).after.entities


def _works(connections: Any, key: str, server: str) -> bool:
    """The source of an access delivers: the app cloud's coordinator read
    successfully, the local source is ready."""
    if server == "app":
        return connections.source_data(key).last_update_success is True
    return connections.source_phase(key) is ConnectionPhase.READY


@pytest.mark.parametrize("server", ["app", "local", "open_web_api"])
async def test_an_outage_reaches_the_entry_and_ends_with_the_return(
    hass, enable_custom_integrations, hass_storage, tmp_path, server
) -> None:
    """OA-MOD4-S06: the outages of the model are real for the entry: while
    the app cloud or the local interface is down the source of its access
    does not deliver (the app cloud's reads fail, the local source is not
    ready), and after the return it delivers and its values come back (no entity of
    it without an object); the Open Web API answers 503 while it is down
    (its source is dark until OA-ON: the key check fails) and answers again
    after the return. The pauses of the local access stay in the test's
    directory."""
    mode = {"app": "AL", "local": "AL", "open_web_api": "OL"}[server]
    harness = ChaosHarness(hass, mode, hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        await harness.advance(300, step=60)
        connections = harness.entry.runtime_data.connections
        kind = ha_chaos.KIND_OF[server]
        bindings = [
            key
            for key, binding in connections.snapshot.bindings.items()
            if connections.snapshot.connections[binding.connection_id].kind == kind
        ]
        harness.outage(server, True)
        if server == "open_web_api":
            with pytest.raises(AssertionError, match="key check"):
                await harness._web_check()
        else:
            await harness.advance(ha_chaos.OUTAGE_SECONDS, step=60)
            assert bindings
            assert not any(_works(connections, key, server) for key in bindings)
        harness.outage(server, False)
        if server == "open_web_api":
            await harness._web_check()
        else:
            mark = harness.counts()
            await harness.advance(ha_chaos.SETTLE_SECONDS + 300, step=60)
            assert (harness.counts() - mark).of(server) > 0
            assert all(_works(connections, key, server) for key in bindings)
            assert not ha_chaos._placeholders(harness.register())
    if server == "local":
        assert (tmp_path / ha_chaos.BUDGET_KEY).exists()
    assert ha_chaos.BUDGET_KEY not in hass.data


async def test_the_waits_of_the_recordings_pass_on_the_test_clock(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-MOD4-S11: in the model's harness the waits of the local reads of the
    recordings (the turn of a direct read, the retry of a busy access) pass
    on the test clock, without a real wait (TL-20); outside the harness the
    modules use asyncio again."""
    harness = ChaosHarness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        for module in (managed_local, recordings_manager):
            start = harness.clock.monotonic()
            assert await module.asyncio.sleep(15.0, "slept") == "slept"
            assert harness.clock.monotonic() - start == pytest.approx(15.0)
    assert managed_local.asyncio is asyncio
    assert recordings_manager.asyncio is asyncio


async def test_the_model_finds_a_broken_register(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """OA-MOD4-S07: the model is not blind in the real set-up: a step that
    renames an entity (P2) fails the example with the check, the finding and
    the named steps; the same step without the fault passes, and its end
    leaves no rows of removed entities for the next example."""
    original = ChaosHarness.run_step

    async def renaming(self, step):
        await original(self, step)
        registry = er.async_get(self.hass)
        entity_id = next(iter(self.register().entity_ids().values()))
        registry.async_update_entity(entity_id, new_entity_id=entity_id + "_renamed")

    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(runner, lambda: HaChaos().replay("AL", ("remove_local",)))
        # The next example starts as a new installation: the end of an
        # example leaves no rows of removed entities (restored, they broke
        # the index of the entity registry in later examples).
        assert not er.async_get(hass).deleted_entities
        monkeypatch.setattr(ChaosHarness, "run_step", renaming)
        HaChaos.runner = runner = LoopRunner(hass.loop)
        with pytest.raises(InvariantBroken) as caught:
            await run_in_thread(
                runner, lambda: HaChaos().replay("AL", ("remove_local",))
            )
    finally:
        _clear()
    text = str(caught.value)
    assert text.startswith("MOD-04 P2 "), text
    assert "entity_id" in text and "AL: remove_local" in text


def _gap_id(gap: Gap) -> str:
    start, steps = gap.witness
    return f"{gap.check}-{start}-{'-'.join(steps)}"


@pytest.mark.parametrize(
    "gap",
    [
        pytest.param(
            gap,
            id=_gap_id(gap),
            marks=pytest.mark.xfail(
                strict=True, raises=GapStillOpen, reason=f"{gap.owner}: {gap.why}"
            ),
        )
        for gap in MODEL_FOUND
    ],
)
async def test_the_gaps_the_model_found_still_fail(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, gap
) -> None:
    """OA-MOD4-S08: each gap of MODEL_FOUND in a strict xfail of its own
    naming the package that settles it: its witness (a start mode and a
    sequence) runs with every check and the gap taken as known at no step,
    and a step fails the gap's check with findings the gap covers; it turns
    red here once that package makes the check hold."""
    start, steps = gap.witness
    machine = HaChaos()
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(runner, lambda: machine.replay(start, steps, open_gap=gap))
    except InvariantBroken as error:
        text = str(error)
        if machine.gap_hit and text.startswith(f"MOD-04 {gap.check} "):
            raise GapStillOpen(text) from error
        raise
    finally:
        _clear()


def test_every_gap_names_a_package_a_check_and_a_way() -> None:
    """OA-MOD4-S09: the known gaps are no silent pass: every gap of the
    matrix taken over is a row of one step of the transition table, every
    gap of the model names a check of P1-P11 (or "register"), a package and
    a witness of steps of STEPS, a reload, a new start or an outage."""
    rows = {
        (row.start, row.steps[0])
        for row in transition_table() + transition_variants()
        if len(row.steps) == 1
    }
    assert set(MATRIX_FOUND) <= rows
    names = {*CHECKS, "register"}
    for gap in MODEL_FOUND:
        assert gap.check in names and gap.owner.startswith("OA-"), gap
        start, steps = gap.witness
        assert start in ("L", "A", "AL", "O", "OL") and steps, gap
        assert all(
            step in STEPS or step in ha_chaos.RESTARTS or step.startswith("outage_")
            for step in steps
        ), gap
        assert gap.why, gap


class _Toy(HaChaos):
    """The model without Home Assistant: a fault in a reload right after a
    restart (for the self-test of the shrinking)."""

    def begin(self, mode: str) -> None:
        self.step(f"start in {mode}")
        self.done: list[str] = []

    def offered_now(self) -> list[str]:
        return ["add_app", "remove_app", "reload", "restart", "outage_app"]

    def do(self, step: str) -> None:
        self.index += 1
        self.step(f"AL: {step}")
        self.done.append(step)
        broken = self.done[-2:] == ["restart", "reload"]
        self.check("P7", not broken, "traceback: a reload after a new start")

    def teardown(self) -> None:
        return None


def test_a_failure_shrinks_to_the_shortest_sequence(capsys) -> None:
    """OA-MOD4-S10: on red hypothesis shrinks a failing example to the
    shortest sequence: a fault that needs a new start and right after it a
    reload is reported with exactly these two steps (and the start), and
    the first failure is printed at once with the seed and its steps. (The
    first example of a seed, all choices 0, passes here, so the failure is
    one of the random examples; shrinking deletes and lowers its steps.)"""
    options = _Toy.offered_now(_Toy())
    number = next(
        number
        for number in range(1, 100)
        if "restart,reload"
        not in ",".join(pick(options, number, index, 0) for index in range(12))
    )
    machine = seed(ha_chaos.CI_SEED)(type("ToyChaos", (_Toy,), {"seed": number}))
    with pytest.raises(InvariantBroken) as caught:
        run_state_machine_as_test(
            machine,
            settings=settings(
                model_settings("MOD-04", "ci"),
                max_examples=200,
                stateful_step_count=12,
                phases=(Phase.generate, Phase.shrink),
            ),
        )
    text = str(caught.value)
    trail = [line.strip() for line in text.split("last steps:")[1].splitlines()]
    trail = [line for line in trail if line]
    assert len(trail) == 3 and trail[0].startswith("start in "), text
    assert trail[1:] == ["AL: restart", "AL: reload"], text
    assert f"MOD-04 seed {number}: MOD-04 P7" in capsys.readouterr().err
