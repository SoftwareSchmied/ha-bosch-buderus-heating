"""MOD-04 HA-Chaos in the stages ci, deep and chaos (plan 8.4, AK-12;
package OA-MOD4) and the self-tests of the model (OA-MOD4-S01 to S21,
OA-5a-N3-S08 and S09).

The model is tests/models/ha_chaos.py. Every test of an example runs the
start and its steps (hypothesis counts the start as a step), P1-P11 after
each step and an hour of the end state with P1-P8 at the end; each has a
fixed seed and a fixed start mode.

- MOD-04 ci (every suite, TL-20 per test, plan 8.1): 16 tests of one
  example of 6 steps (stateful_step_count 7), 96 steps in all;
- MOD-04 deep (marker multiday: --multiday or BBH_MULTIDAY=1; at every gate
  and before every beta, exempt from TL-20): the 8 examples of 12 steps of
  plan 8.4 (framework.py, MOD-04; stateful_step_count 13) as 8 tests, and
  the witnesses of the gaps of long sequences (Gap.deep);
- MOD-04 chaos (BBH_HYPOTHESIS_PROFILE=chaos, marker chaos; G-E2E): one
  test with BBH_CHAOS_EXAMPLES random examples of the chaos steps.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from dataclasses import replace
from typing import Any, Final

import pytest
from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
from homeassistant.helpers import entity_registry as er
from hypothesis import Phase, seed, settings
from hypothesis.stateful import run_state_machine_as_test

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import (
    managed_local,
    open_web_api_key_entry,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
)
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.local_budget import BUDGET_KEY
from custom_components.bosch_buderus_heating.recordings import (
    manager as recordings_manager,
)
from tests.helpers.mode_harness import (
    CHECKS,
    RESTARTS,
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

# Plan 8.4: MOD-04 8 examples of 12 steps, one test per example, in the
# stage deep (multiday); every suite runs twice as many of half the steps
# (TL-20, plan 8.1). The start (@initialize) counts as a step of
# hypothesis, so n steps after it take a stateful_step_count of n + 1
# (RV-OA-MOD4 W-1).
DEEP: Final = model_profile("MOD-04", "ci")
DEEP_TESTS: Final = DEEP.max_examples
DEEP_STEPS: Final = DEEP.stateful_step_count + 1
CI_TESTS: Final = 2 * DEEP.max_examples
CI_STEPS: Final = DEEP.stateful_step_count // 2 + 1
# The seed of hypothesis in the self-test of the shrinking (OA-MOD4-S10).
SHRINK_SEED: Final = 4_040
# A failing ci example shrinks in this test: up to this long.
SHRINK_LIMIT: Final = 300
IS_CHAOS: Final = active_profile() == CHAOS


class GapStillOpen(AssertionError):
    """The witness of a known gap still fails its check at its step."""


def _setup(hass, hass_storage, tmp_path, caplog) -> LoopRunner:
    HaChaos.setup = Setup(hass, hass_storage, tmp_path, caplog, dict(hass_storage))
    HaChaos.runner = LoopRunner(hass.loop)
    return HaChaos.runner


def _clear() -> None:
    HaChaos.setup = HaChaos.runner = None


def example_settings(steps: int) -> settings:
    """One example of the start and ``steps - 1`` steps on the ci settings
    of MOD-04."""
    return settings(
        model_settings("MOD-04", "ci"),
        max_examples=1,
        stateful_step_count=steps,
        # Neither shrink nor explain phase (OA-5a-N3-N1, RV-OA-5a-N3 I-1): each
        # runs a failing example again and again (each some 20 s) beyond the
        # time limit of the test, which then ends the run in the middle of a
        # step (a task of the step left on the loop). A finding ends the
        # example at once: hypothesis runs it once more to report it, with the
        # seed and every step (also printed at once). The profile chaos keeps
        # shrinking (test_mod_04_long_run, OA-MOD4-S10).
        phases=(Phase.generate,),
    )


# ------------------------------------------------------------ the profiles
@pytest.mark.skipif(IS_CHAOS, reason="the profile chaos runs the long model run")
@pytest.mark.timeout(SHRINK_LIMIT)
@pytest.mark.parametrize("number", range(CI_TESTS))
async def test_mod_04_keeps_p1_to_p11_through_random_steps(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, number
) -> None:
    """MOD-04 ci (every suite, AK-12): one example of the HA chaos with a seed
    and a start mode of its own: 6 random steps of the transition table, reloads,
    new starts and outages with return of the servers of the mode in the mode
    harness; after every step P1-P11, the mode of the step table and no check
    failing but the named gaps (FOUND_TODAY of the matrix with the kinds of
    MATRIX_PATTERNS, MODEL_FOUND but the gaps of long sequences); at the end
    an hour of the end state with P1-P8. A failure shows the seed, the
    check, the findings and the named steps and ends the example at once
    (no shrinking: example_settings)."""
    await _run_example(hass, hass_storage, tmp_path, caplog, number, CI_STEPS)


@pytest.mark.multiday
@pytest.mark.skipif(IS_CHAOS, reason="the profile chaos runs the long model run")
@pytest.mark.timeout(SHRINK_LIMIT)
@pytest.mark.parametrize("number", range(DEEP_TESTS))
async def test_mod_04_deep_keeps_p1_to_p11_through_long_sequences(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, number
) -> None:
    """MOD-04 deep (marker multiday, at every gate and before every beta;
    plan 8.4: 8 examples of 12 steps): one example of the HA chaos as in
    MOD-04 ci with 12 steps, its own seed and start mode (DEEP_SEED,
    DEEP_STARTS), and the gaps of long sequences (Gap.deep) known; at the
    end an hour of the end state with P1-P8."""
    await _run_example(
        hass, hass_storage, tmp_path, caplog, number, DEEP_STEPS, ha_chaos.DEEP_STAGE
    )


async def _run_example(
    hass,
    hass_storage,
    tmp_path,
    caplog,
    number: int,
    steps: int,
    stage: str = ha_chaos.CI_STAGE,
) -> None:
    machine = ha_chaos.example_machine(number, stage)
    machine = seed(machine.seed)(machine)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner,
            lambda: run_state_machine_as_test(
                machine, settings=example_settings(steps)
            ),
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


# The gaps OA-11b settled, as probes of the rules of a gap (owner OA-PROBE):
# the clean-up of a removed local access with a reload, the late clean-up by
# a later cloud change and the hand-over when the app joins after a long run
# of the local plant view with reloads.
_LONG_LOCAL_VIEW: Final = (
    "OL",
    ("reload", "off_open_web_api", "reload", "remove_open_web_api", "add_app"),
)
PROBE_CLEAN_UP: Final = ha_chaos.Gap(
    "P1",
    "OA-PROBE",
    "probe: the sensors of a removed local access go with a reload",
    ("AL", ("remove_local", "reload")),
    starts=frozenset({"A"}),
    steps=frozenset({"reload"}),
    pattern=r"local_(data_points|signals)_|:local_only:",
)
PROBE_LATE_CLEAN_UP: Final = ha_chaos.Gap(
    "P1",
    "OA-PROBE",
    "probe: the sensors of a removed local access go with a later cloud change",
    ("AL", ("remove_local", "cloud_change_to_open_web_api", "cloud_change_to_app")),
    starts=frozenset({"A", "O"}),
    absent=frozenset({"L"}),
    steps=frozenset({"cloud_change_to_app", "cloud_change_to_open_web_api"}),
    pattern=r"^gone: .*(local_(data_points|signals)_|:local_only:)",
)
PROBE_HAND_OVER: Final = ha_chaos.Gap(
    "P1",
    "OA-PROBE",
    "probe: local single entities go when the app joins",
    _LONG_LOCAL_VIEW,
    starts=frozenset({"L", "OL"}),
    steps=frozenset({"add_app"}),
    ends=frozenset({"AL"}),
    pattern=r"^gone: .*:local_only:",
)
PROBE_CHANGE_BACK: Final = ha_chaos.Gap(
    "P1",
    "OA-PROBE",
    "probe: local single entities go by the cloud change back to the app",
    (
        "L",
        (
            "add_app",
            "reload",
            "reload",
            "remove_app",
            "add_open_web_api",
            "reload",
            "cloud_change_to_app",
        ),
    ),
    starts=frozenset({"L", "OL"}),
    steps=frozenset({"add_app", "cloud_change_to_app"}),
    ends=frozenset({"AL"}),
    pattern=r"^gone: .*:local_only:",
    deep=True,
)
PROBE_SECOND_CIRCUITS: Final = ha_chaos.Gap(
    "P1",
    "OA-PROBE",
    "probe: the sensors of the second circuits stay placeholders when the app joins",
    _LONG_LOCAL_VIEW,
    starts=frozenset({"L", "OL"}),
    steps=frozenset({"add_app"}),
    ends=frozenset({"AL"}),
    pattern=r"^no object: sensor\.heating_(heating_circuit_[2-4]|hot_water_2)_",
)


def test_a_failing_check_names_the_model_the_check_and_the_steps(
    monkeypatch,
) -> None:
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
    # A known gap of the matrix covers the kind of finding it names for its
    # step only (a probe gap: OA-ON settled the last ones, T13 among them).
    change = "cloud_change_to_open_web_api"
    assert MATRIX_FOUND == {}
    monkeypatch.setattr(ha_chaos, "MATRIX_FOUND", {("A", change): {"P1": "OA-PROBE"}})
    monkeypatch.setattr(
        ha_chaos, "MATRIX_PATTERN_OF", {("A", change): {"P1": r"^no object: "}}
    )
    restored = _register(
        {"000123:a": "sensor.a", "000123:b": "sensor.b"}, placeholders=("sensor.b",)
    )
    machine.verify("A", change, _evidence(before, restored, "O", "A"), Named(), ("P1",))
    assert ("A", change, "P1") in type(machine).known_hits
    with pytest.raises(InvariantBroken, match="gone"):
        machine.verify(
            "A", change, _evidence(before, after, "O", "A"), Named(), ("P1",)
        )
    # A gap of the model covers its findings only (a probe gap: OA-11b settled
    # the clean-up of a removed local access with a reload).
    monkeypatch.setattr(ha_chaos, "MODEL_FOUND", (*MODEL_FOUND, PROBE_CLEAN_UP))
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
    machine.open_gap = PROBE_CLEAN_UP
    machine.index = 3
    with pytest.raises(InvariantBroken):
        machine.verify(
            "A", "reload", _evidence(local, empty, "A", "A"), Named(), ("P1",)
        )
    assert machine.gap_hit and machine.gap_at == 3


def test_the_judged_evidence_leaves_out_inherited_and_slow_local_rows() -> None:
    """OA-MOD4-S05: an entity without an object before a step (a gap judged
    at an earlier step) and, with a local access at the end, the rows of the
    slow local reads (as P10a, and the late heat demand also in a reload or
    new start) are not judged again (the placeholder is when judged again:
    rejudge); the model's own log noise is no traceback; every other row
    and traceback stays."""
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
    # Judged again (the final hour with the app cloud): the placeholder too.
    again = judged(evidence, rejudge=True)
    assert ("sensor", "000123:ghost") in again.after.entities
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
    (the key check fails while it is down) and answers again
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
        assert (tmp_path / BUDGET_KEY).exists()
    assert BUDGET_KEY not in hass.data


async def test_the_waits_of_the_recordings_pass_on_the_test_clock(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-MOD4-S11: in the model's harness the waits of the local reads of the
    recordings (the turn of a direct read, the retry of a busy access) and of
    the coordinator (only the new read of a missing manual setpoint,
    coordinator._recovery_wait of _async_recover_manual_setpoint; the mode
    harness puts them there since OA-T1d) wait in test time, without a real
    wait (TL-20) and without moving the clock themselves: they end once the
    harness moves the clock past them; outside the harness the modules use
    asyncio again."""
    harness = ChaosHarness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    recover = coordinator_module._recovery_wait
    async with harness:
        # Of the coordinator only that wait: the module keeps asyncio.
        assert coordinator_module.asyncio is asyncio
        assert coordinator_module._recovery_wait is not recover
        waits = (
            coordinator_module._recovery_wait,
            managed_local.asyncio.sleep,
            recordings_manager.asyncio.sleep,
        )
        for sleep in waits:
            start = harness.clock.monotonic()
            waiting = asyncio.ensure_future(sleep(15.0, "slept"))
            await asyncio.sleep(0)
            # The wait moves no clock and ends once the test time passes it.
            assert harness.clock.monotonic() == start and not waiting.done()
            await harness.advance(10, step=10)
            assert not waiting.done()
            await harness.advance(10, step=10)
            assert await waiting == "slept"
            assert await sleep(0, "yield") == "yield"
    assert coordinator_module._recovery_wait is recover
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


async def test_oa_on_3_s11_an_example_leaves_nothing_of_its_installation(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """OA-ON-3-S11: what Home Assistant keeps for the Open Web API of one
    installation (its request gate, the store, the pauses, the refused paths
    and the gate of a new key, each on the clock of the harness that built
    it) is gone at the end of an example. The gate of a new key, left over,
    held the key check of a cloud change in a later example back with its
    spacing ("open_web_api_rate_limited", MOD-04 deep on ON-3)."""
    seen: list[set[Any]] = []
    original = HaChaos._leave

    def leave(self: HaChaos, harness: ChaosHarness) -> None:
        seen.append(set(ha_chaos._INSTALLATION_DATA) & hass.data.keys())
        original(self, harness)

    monkeypatch.setattr(HaChaos, "_leave", leave)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner, lambda: HaChaos().replay("A", ("cloud_change_to_open_web_api",))
        )
    finally:
        _clear()
    assert seen and open_web_api_key_entry.NEW_KEY_GATE in seen[0], seen
    assert not set(ha_chaos._INSTALLATION_DATA) & hass.data.keys()


@pytest.mark.parametrize("new_start", ["restart", "reload"])
async def test_on_n4_s05_an_outage_after_a_new_start_keeps_the_local_single_entities(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, new_start
) -> None:
    """ON-N4-S05 (P3, P4; K-4): after a new start or reload in OL the source
    of the Open Web API starts anew for its read plan as the cloud fails;
    the local single entities whose reading is not current just then (room
    device 5, the solar yield) stay objects of their source while the local
    access runs. They were stand-ins without a source (P1: lost its
    value)."""
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner,
            lambda: HaChaos().replay("OL", (new_start, "outage_open_web_api")),
        )
    finally:
        _clear()


async def test_oa_on_n1_s02_an_outage_counts_the_local_reads_while_down(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-ON-N1-S02 (B2 of ON-3): the return from an outage of a cloud is
    judged against the register before the outage, so the paths the local
    access first read while the cloud was down are rows of its slow reads as
    well: the entities of readings only the local access gives (0f no. 26)
    its slow scan makes during an outage right after the start in OL (the
    setpoint of circuit 2, the temperature of hot water 2, the bus) are no
    new rows. Against the reads of the return alone they were findings of
    P1. ON-N4: since the chaos model settles in order, the former replay
    (AL, to OL, local access off and on, restart, outage) read them all
    before the outage."""
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner,
            lambda: HaChaos().replay("OL", ("outage_open_web_api",)),
        )
    finally:
        _clear()


async def test_oa_on_n1_s03_a_change_to_the_open_web_api_ends_the_app_values(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-ON-N1-S03 (B3 of ON-3): a plant that had the local access alone
    gets the app and changes to the Open Web API after a reload; the values
    the gateway of the test plant does not offer (H-1, 0f no. 31) are
    unavailable in the end mode (P1 checks the list by unique ID: after
    L -> A the entities are named after the heat generator), none keeps the
    app's value (N18: the first refusal ends it). Before N18 the current
    modulation and the operating status of the hot water showed it (P1
    "still shown"); by entity ID the check looked for IDs this plant lacks
    and counted them as shown."""
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner,
            lambda: HaChaos().replay(
                "OL",
                (
                    "remove_open_web_api",
                    "add_app",
                    "remove_local",
                    "reload",
                    "cloud_change_to_open_web_api",
                ),
            ),
        )
    finally:
        _clear()


def _gap_id(gap: Gap) -> str:
    start, steps = gap.witness
    return f"{gap.check}-{start}-{'-'.join(steps)}"


def _gap_params(deep: bool) -> list[Any]:
    ids = [_gap_id(gap) for gap in MODEL_FOUND]
    return [
        pytest.param(
            gap,
            # Two gaps of one witness: the second by its number.
            id=ids[index] + (f"-{index}" if ids.index(ids[index]) != index else ""),
            # On a release of Home Assistant outside Gap.releases the witness
            # runs as a non-strict xfail: judged, a finding allowed.
            marks=pytest.mark.xfail(
                strict=gap.strict_here,
                raises=GapStillOpen,
                reason=f"{gap.owner}: {gap.why}"
                + (
                    ""
                    if gap.strict_here
                    else " (not strict: pace of the old bridge)"
                    if not gap.strict
                    else f" (not strict on {ha_chaos.HA_RELEASE})"
                ),
            ),
        )
        for index, gap in enumerate(MODEL_FOUND)
        if gap.deep is deep
    ]


@pytest.mark.parametrize("gap", _gap_params(deep=False))
async def test_the_gaps_the_model_found_still_fail(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, gap
) -> None:
    """OA-MOD4-S08: each gap of MODEL_FOUND (but those of long sequences) in
    a strict xfail of its own naming the package that settles it: its
    witness (a start mode and a sequence) runs with every check and the gap
    taken as known at no step, and the step of the witness
    (``Gap.witness_step``, RV-OA-MOD4 K-5) fails the gap's check with
    findings the gap covers; it turns red here once that package makes the
    check hold, or if the gap shows at another step."""
    await _witness(hass, hass_storage, tmp_path, caplog, gap, HaChaos)


@pytest.mark.multiday
@pytest.mark.parametrize("gap", _gap_params(deep=True))
async def test_the_gaps_of_long_sequences_still_fail(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, gap
) -> None:
    """OA-MOD4-S08 (stage deep, marker multiday): each gap of long sequences
    (Gap.deep: known only in the stages deep and chaos) in a strict xfail of
    its own as in OA-MOD4-S08, its witness in the stage deep (a gap of
    passing placeholders only while they come back in time)."""
    machine = type("HaChaosDeepWitness", (HaChaos,), {"stage": ha_chaos.DEEP_STAGE})
    await _witness(hass, hass_storage, tmp_path, caplog, gap, machine)


# ON-N4: the witness of the former gap (3b) (a new start of L after a long
# sequence; deep[5] of MOD-04 reloads after it): with the chaos model settling
# a reload or new start at the pace of the plant, the readings only the local
# plant view gives have their objects again.
SETTLED_3B: Final = (
    "OL",
    (
        "remove_open_web_api",
        "add_app",
        "remove_app",
        "add_app",
        "outage_local",
        "reload",
        "outage_local",
        "reload",
        "restart",
        "remove_app",
        "restart",
    ),
)


@pytest.mark.multiday
@pytest.mark.timeout(SHRINK_LIMIT)
async def test_on_n4_a_new_start_of_l_in_long_sequences_keeps_every_object(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """ON-N4 (stage deep, marker multiday): the former gap (3b) holds. Its
    witness (SETTLED_3B) runs with every check of the stage deep and no gap
    of its own: after the new start of L every switched-on entity is a real
    object again (P10) and no value is lost (P1)."""
    machine = type("HaChaosDeepWitness", (HaChaos,), {"stage": ha_chaos.DEEP_STAGE})()
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(runner, lambda: machine.replay(*SETTLED_3B))
    finally:
        _clear()
    assert machine.examples >= 1


async def _witness(
    hass, hass_storage, tmp_path, caplog, gap: Gap, kind: type[HaChaos]
) -> None:
    start, steps = gap.witness
    machine = kind()
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(runner, lambda: machine.replay(start, steps, open_gap=gap))
    except InvariantBroken as error:
        text = str(error)
        if (
            machine.gap_hit
            and machine.gap_at == gap.witness_step
            and text.startswith(f"MOD-04 {gap.check} ")
        ):
            raise GapStillOpen(text) from error
        raise
    finally:
        _clear()


def test_every_gap_names_a_package_a_check_and_a_way() -> None:
    """OA-MOD4-S09: the known gaps are no silent pass: every gap of the
    matrix taken over is a row of one step of the transition table, every
    gap of the model names a check of P1-P11 (or "register"), a package and
    a witness of steps of STEPS, a reload, a new start or an outage; every
    gap of the matrix names the kind of each of its findings
    (MATRIX_PATTERNS)."""
    rows = {
        (row.start, row.steps[0])
        for row in transition_table() + transition_variants()
        if len(row.steps) == 1
    }
    assert set(MATRIX_FOUND) <= rows
    # Every gap of the matrix taken over names the kind of its findings.
    for key, checks in MATRIX_FOUND.items():
        assert set(checks) <= set(ha_chaos.MATRIX_PATTERN_OF.get(key, {})), key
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
        assert 1 <= gap.witness_step <= len(steps), gap
        # A gap whose witness needs more steps than a ci example has is one
        # of long sequences (stage deep), and only such a gap.
        assert gap.deep is (len(steps) > CI_STEPS - 1), gap
        # A gap bound to releases of Home Assistant names them as major.minor.
        assert gap.releases is None or (
            gap.releases
            and all(re.fullmatch(r"\d{4}\.\d{1,2}", item) for item in gap.releases)
        ), gap


def test_a_gap_bound_to_releases_is_strict_only_on_them(monkeypatch) -> None:
    """OA-11c-S27: a gap with ``releases`` (a finding of the pace of the old
    test bridge, in every run on one release of Home Assistant, now and then
    on others) covers its findings on every release; its witness is a strict
    xfail only on those releases, a non-strict one elsewhere (it runs and is
    judged). The release under test is major.minor and one the gaps were
    measured on: a new release fails here until it is measured. Since
    ON-2-T7 no gap of MODEL_FOUND is bound to releases: a gap of this test.
    A gap with ``strict=False`` (ON-3) is non-strict on every release."""
    assert f"{MAJOR_VERSION}.{MINOR_VERSION}" == ha_chaos.HA_RELEASE
    assert ha_chaos.HA_RELEASE in ha_chaos.MEASURED_RELEASES, (
        f"Home Assistant {ha_chaos.HA_RELEASE} is no measured release: run the "
        "stage deep there and set Gap.releases and MEASURED_RELEASES "
        "(tests/models/ha_chaos.py)"
    )
    assert all(
        item.releases is None or item.releases <= ha_chaos.MEASURED_RELEASES
        for item in MODEL_FOUND
    )
    text = "sensor.heating_heating_circuit_1_current_humidity: unit % -> None"
    gap = Gap(
        "P3",
        "OA-11c",
        "self-test of a gap bound to releases",
        ("L", ("add_app",)),
        starts=frozenset({"L"}),
        steps=frozenset({"add_app"}),
        ends=frozenset({"AL"}),
        pattern=r"^sensor\.heating_heating_circuit_1_current_humidity: unit % -> None$",
        releases=frozenset({"2026.12"}),
    )
    here = replace(gap, releases=frozenset({ha_chaos.HA_RELEASE}))
    elsewhere = replace(gap, releases=frozenset({"1999.1"}))
    assert here.strict_here and here.covers("L", "add_app", "AL", "P3", [text])
    assert not elsewhere.strict_here
    assert elsewhere.covers("L", "add_app", "AL", "P3", [text])
    assert replace(gap, releases=None).strict_here
    # ON-3: a gap of the pace that shows now and then on every release.
    shaky = replace(gap, releases=None, strict=False)
    assert not shaky.strict_here
    assert shaky.covers("L", "add_app", "AL", "P3", [text])
    monkeypatch.setitem(globals(), "MODEL_FOUND", (*MODEL_FOUND, gap))
    (marks,) = [
        param.marks for param in _gap_params(deep=gap.deep) if param.values[0] is gap
    ]
    (mark,) = marks
    assert mark.kwargs["strict"] is (ha_chaos.HA_RELEASE in gap.releases), mark
    assert mark.kwargs["raises"] is GapStillOpen, mark


async def test_a_new_start_that_loses_an_entity_fails_p10(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """OA-MOD4-S12: the checks of a reload or new start are not blind: a new
    start whose register lacks an entity of the register before it fails P10
    with the half and the lost row (RV-OA-MOD4 K-4)."""
    original = ChaosHarness.reload_and_restart

    async def losing(self, halves=ha_chaos.RESTARTS):
        reloaded, restarted = await original(self, halves)
        assert restarted is not None
        key = next(iter(restarted.entities))
        rows = {name: row for name, row in restarted.entities.items() if name != key}
        return reloaded, Register(rows, restarted.states, restarted.devices)

    monkeypatch.setattr(ChaosHarness, "reload_and_restart", losing)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        with pytest.raises(InvariantBroken) as caught:
            await run_in_thread(runner, lambda: HaChaos().replay("AL", ("restart",)))
    finally:
        _clear()
    text = str(caught.value)
    assert text.startswith("MOD-04 P10 "), text
    assert "restart: rows" in text and "gone" in text and "AL: restart" in text


@pytest.mark.parametrize("phase", ["down", "back"])
async def test_an_outage_that_loses_an_entity_fails_p1(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch, phase
) -> None:
    """OA-MOD4-S13: the checks of an outage are not blind: an entity that goes
    while the app cloud is down fails P1 of the down phase, one that goes
    with its return fails P1 after the return against the register before
    the outage (RV-OA-MOD4 K-4)."""
    original = ChaosHarness.outage

    def losing(self, server, down):
        original(self, server, down)
        if down == (phase == "down"):
            entity_id = next(
                name
                for name in self.register().entity_ids().values()
                if name.startswith("sensor.")
            )
            er.async_get(self.hass).async_remove(entity_id)

    monkeypatch.setattr(ChaosHarness, "outage", losing)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        with pytest.raises(InvariantBroken) as caught:
            await run_in_thread(runner, lambda: HaChaos().replay("AL", ("outage_app",)))
    finally:
        _clear()
    text = str(caught.value)
    assert text.startswith("MOD-04 P1 ") and "gone: " in text, text
    assert ("outage_app (down):" in text) == (phase == "down"), text


# The line of #60 that an outage past outage_error_after logs (OUTAGE_ERROR).
OUTAGE_LINE: Final = (
    "Error fetching bosch_buderus_heating-0123 data: copy. No usable cloud data"
    " for 5 minutes (6 failed refreshes in a row); further failures of this"
    " outage are logged at debug level"
)
COORDINATOR_LOGGER: Final = "custom_components.bosch_buderus_heating.coordinator"


@pytest.mark.parametrize("phase", ["none", "down", "back"])
async def test_oa_5a_n3_s09_an_outage_may_log_its_error_line_once(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch, phase
) -> None:
    """OA-5a-N3-S09 (RV-OA-5a-N3 I-1, #60/AK-63): an outage of the app cloud
    past outage_error_after logs its one ERROR line on the test clock, and
    P7 lets exactly that line pass (none); a second such line while the
    server is down or with its return is a finding of P7 in that phase."""
    original = ChaosHarness.outage

    def doubled(self, server, down):
        original(self, server, down)
        if phase != "none" and down == (phase == "down"):
            logging.getLogger(COORDINATOR_LOGGER).error(OUTAGE_LINE)

    monkeypatch.setattr(ChaosHarness, "outage", doubled)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    first = len(caplog.records)
    try:
        if phase == "none":
            await run_in_thread(runner, lambda: HaChaos().replay("A", ("outage_app",)))
        else:
            with pytest.raises(InvariantBroken) as caught:
                await run_in_thread(
                    runner, lambda: HaChaos().replay("A", ("outage_app",))
                )
    finally:
        _clear()
    lines = [
        record
        for record in caplog.records[first:]
        if re.search(ha_chaos.OUTAGE_ERROR, record.getMessage())
    ]
    assert [record.levelno for record in lines] == [logging.ERROR] * (
        1 if phase == "none" else 2
    )
    if phase != "none":
        text = str(caught.value)
        assert text.startswith("MOD-04 P7 ") and "Error fetching" in text, text
        assert ("outage_app (down):" in text) == (phase == "down"), text


_EMPTY: Final = Register({}, {}, {})


def test_oa_t1d_s13_an_outage_line_before_its_time_is_a_finding() -> None:
    """OA-T1d-S13 (RV-OA-5a-N3 round 2 item 3, #60/AK-63): P7 lets the one
    outage line of an outage pass only once the outage lasted
    outage_error_after (test time of the line, stamped by the harness); a
    line logged earlier stays a finding, as does a line without a time."""
    line = OUTAGE_LINE
    evidence = TransitionEvidence(
        mode="A",
        before=_EMPTY,
        after=_EMPTY,
        warnings=(line,),
        warning_times=(1300.0,),
    )
    kept, left = ha_chaos.outage_line(evidence, 1, 1300.0)
    assert (kept.warnings, left) == ((), 0)
    early, left = ha_chaos.outage_line(evidence, 1, 1300.5)
    assert left == 1 and len(early.warnings) == 1
    assert "premature" in early.warnings[0] and early.warnings[0].startswith(line)
    unknown = replace(evidence, warning_times=(None,))
    assert ha_chaos.outage_line(unknown, 1, 1300.0)[1] == 1
    # Without a start of the outage (earliest None) only the count holds.
    assert ha_chaos.outage_line(unknown, 1)[1] == 0
    assert ha_chaos.OUTAGE_ERROR_AFTER == 300.0


async def test_oa_5a_n3_s08_a_finding_ends_the_example_at_once(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """OA-5a-N3-S08 (RV-OA-5a-N3 I-1): a finding of a step (here an ERROR line
    the step logs: P7) ends an example of the stage ci at once: hypothesis
    runs the failing example once more to report it and shrinks nothing, so
    the test does not run into its time limit with a step still on the loop
    (no lingering task: the cleanup of the test fixture)."""
    original = ChaosHarness.observe

    async def noisy(self, action, **kwargs):
        async def loud() -> None:
            await action()
            logging.getLogger(COORDINATOR_LOGGER).error("OA-5a-N3-S08 finding")

        return await original(self, loud, **kwargs)

    monkeypatch.setattr(ChaosHarness, "observe", noisy)
    machine = type(
        "FindingChaos",
        (HaChaos,),
        {
            "seed": ha_chaos.CI_SEED,
            "start_mode": "A",
            "stage": ha_chaos.CI_STAGE,
            "examples": 0,
        },
    )
    machine = seed(ha_chaos.CI_SEED)(machine)
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        with pytest.raises(InvariantBroken) as caught:
            await run_in_thread(
                runner,
                lambda: run_state_machine_as_test(
                    machine, settings=example_settings(CI_STEPS)
                ),
            )
    finally:
        _clear()
    text = str(caught.value)
    assert text.startswith("MOD-04 P7 ") and "OA-5a-N3-S08 finding" in text, text
    assert machine.examples == 2, machine.examples  # the example and its report


def test_a_gap_of_placeholders_holds_only_while_they_come_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-MOD4-S14: a gap of placeholders after a new start of the local
    plant view (``recovers``, a gap of long sequences; RV-OA-MOD4 W-2, settled
    by OA-11a and kept here as a probe gap) is known only while its
    placeholders become real objects within RECOVER_SECONDS: left over, the
    step fails with the check and what is still without an object."""
    gap = ha_chaos.Gap(
        "P10",
        "OA-PROBE",
        "a probe gap of placeholders that come back",
        ("L", ("restart",) * CI_STEPS),
        starts=frozenset({"L", "AL"}),
        steps=frozenset(RESTARTS),
        pattern=r"^(reload|restart): no object \[",
        recovers=True,
        deep=True,
    )
    # With the probe of the clean-up with a reload, a gap without recovery.
    monkeypatch.setattr(ha_chaos, "MODEL_FOUND", (*MODEL_FOUND, gap, PROBE_CLEAN_UP))
    machine = type("Probe", (HaChaos,), {"stage": ha_chaos.DEEP_STAGE})()
    machine.step("start in L")
    machine.step("L: restart")
    before = _register({"000123:a": "sensor.a"})
    lost = _register({"000123:a": "sensor.a"}, placeholders=("sensor.a",))
    evidence = _evidence(before, before, "L", "L")
    evidence.restarted = lost
    left: list[str] = []
    machine._recovered = lambda evidence: left  # type: ignore[method-assign]
    # In the stage ci the gap of long sequences is no known gap.
    short = type("ShortProbe", (HaChaos,), {"stage": ha_chaos.CI_STAGE})()
    short._recovered = machine._recovered  # type: ignore[method-assign]
    with pytest.raises(InvariantBroken, match="MOD-04 P10 "):
        short.verify("L", "restart", evidence, Named(), ("P10",), half="restart")
    machine.verify("L", "restart", evidence, Named(), ("P10",), half="restart")
    assert ("L", "restart", "P10") in type(machine).known_hits
    left.append("sensor.a")
    with pytest.raises(InvariantBroken, match="still without an object"):
        machine.verify("L", "restart", evidence, Named(), ("P10",), half="restart")
    # A gap that needs no recovery does not wait.
    machine._recovered = None  # type: ignore[assignment]
    local = _register({"000123:local_data_points_load": "sensor.load"})
    machine.verify(
        "A", "reload", _evidence(local, _register({}), "A", "A"), Named(), ("P1",)
    )


async def test_a_new_start_builds_the_manager_of_the_local_pauses_anew(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-MOD4-S15: a new start in the model's harness builds the manager of
    the local pauses of Home Assistant anew (the old one closed, its pauses
    restored from the store), again in the test's directory and on the test
    clock; a reload keeps it (RV-OA-MOD4 K-2)."""
    harness = ChaosHarness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        await harness.advance(300, step=60)
        first = hass.data[BUDGET_KEY]
        await harness.reload_and_restart(("reload",))
        assert hass.data[BUDGET_KEY] is first
        await harness.reload_and_restart(("restart",))
        fresh = hass.data[BUDGET_KEY]
        assert fresh is not first and first._closed
        assert fresh._path == tmp_path / BUDGET_KEY
        assert fresh._clock() == harness.clock.monotonic()


@pytest.mark.parametrize("fault", ["gone", "late"])
async def test_the_final_hour_judges_the_end_state(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch, fault
) -> None:
    """OA-MOD4-S16: after the last step an hour of the end state is checked
    with P1-P8 (RV-OA-MOD4 W-5): an entity lost in that hour fails P1 at the
    final hour (gone); a reading that is a placeholder at the start of the
    hour and comes back without its state class fails P3 there, judged
    against its last real object (late, OA-MOD4-S18); without the fault the
    example passes."""
    original = ChaosHarness.observe

    async def losing(self, action, *, caplog, write=True, window=300.0):
        evidence = await original(
            self, action, caplog=caplog, write=write, window=window
        )
        if window != ha_chaos.FINAL_SECONDS:
            return evidence
        after = evidence.after
        if fault == "gone":
            key = next(iter(after.entities))
            rows = {k: v for k, v in after.entities.items() if k != key}
            evidence.after = Register(rows, after.states, after.devices)
            return evidence
        entity_id = next(
            entity_id
            for entity_id, state in after.states.items()
            if state["state_class"] and not state["restored"]
        )
        restored = {**after.states[entity_id], "state_class": None, "restored": True}
        lost = {**after.states[entity_id], "state_class": None}
        before = evidence.before
        evidence.before = Register(
            before.entities, {**before.states, entity_id: restored}, before.devices
        )
        evidence.after = Register(
            after.entities, {**after.states, entity_id: lost}, after.devices
        )
        return evidence

    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(runner, lambda: HaChaos().replay("A", ("reload",)))
        monkeypatch.setattr(ChaosHarness, "observe", losing)
        HaChaos.runner = runner = LoopRunner(hass.loop)
        with pytest.raises(InvariantBroken) as caught:
            await run_in_thread(runner, lambda: HaChaos().replay("A", ("reload",)))
    finally:
        _clear()
    text = str(caught.value)
    check = "P1" if fault == "gone" else "P3"
    assert text.startswith(f"MOD-04 {check} ") and ha_chaos.FINAL_STEP in text, text


def test_the_ci_examples_start_in_fixed_modes_and_end_steps_in_time() -> None:
    """OA-MOD4-S17: the examples of the stages ci and deep start in the
    fixed modes of CI_STARTS and DEEP_STARTS, since OA-ON the modes of the
    Open Web API as much as the others, with seeds of their own (no ci example is
    the start of a deep one), and a step that hangs ends the example within
    the time limit of a ci test (RV-OA-MOD4 W-4, K-6)."""
    ci = [ha_chaos.example_machine(n) for n in range(CI_TESTS)]
    deep = [ha_chaos.example_machine(n, ha_chaos.DEEP_STAGE) for n in range(DEEP_TESTS)]
    assert [m.start_mode for m in ci] == list(ha_chaos.CI_STARTS)
    assert [m.start_mode for m in deep] == list(ha_chaos.DEEP_STARTS)
    assert {m.start_mode for m in ci} == set(ha_chaos.MODES)
    assert sum(m.start_mode in ("O", "OL") for m in ci) >= 7
    assert sum(m.start_mode in ("O", "OL") for m in deep) >= 4
    assert not {m.seed for m in ci} & {m.seed for m in deep}
    assert {m.stage for m in ci} == {"ci"} and {m.stage for m in deep} == {"deep"}
    assert not ci[0]().deep and deep[0]().deep
    for mode in ha_chaos.MODES:
        machine = type("Fixed", (_Toy,), {"start_mode": mode, "seed": 3})()
        machine.start(choice=5)
        assert machine.trail[0] == f"start in {mode}"
    loop = asyncio.new_event_loop()
    try:
        assert LoopRunner(loop).limit <= 25.0
    finally:
        loop.close()


@pytest.mark.parametrize("step", ["outage_local", ha_chaos.FINAL_STEP])
def test_a_reading_back_late_is_judged_against_its_last_object(step) -> None:
    """OA-MOD4-S18: an entity that is a placeholder before a step (an outage
    and its return, the final hour) and a real object after it (back, e.g.
    late after a new start) is judged against its last real object: a lost
    state class fails P3 at that step; back unchanged it passes (without it
    the placeholder is left out as inherited and the loss goes unseen;
    RV-OA-MOD4 K-3, round 2 item 1)."""
    machine = type("Probe", (HaChaos,), {})()
    machine.step("start in AL")
    machine.step(f"AL: {step}")
    real = _register({"000123:a": "sensor.a"})
    placeholder = _register({"000123:a": "sensor.a"}, placeholders=("sensor.a",))
    placeholder.states["sensor.a"]["state_class"] = None  # type: ignore[index]
    machine.verify("AL", "reload", _evidence(real, real, "AL", "AL"), Named(), ("P3",))
    assert machine.last_objects.get("sensor.a", {}).get("state_class") == "measurement"
    machine.verify(
        "AL", step, _evidence(placeholder, real, "AL", "AL"), Named(), ("P3",)
    )
    lost = _register({"000123:a": "sensor.a"})
    lost.states["sensor.a"]["state_class"] = None  # type: ignore[index]
    before = machine.with_last_objects(placeholder, lost)
    assert before.states["sensor.a"]["restored"] is False
    with pytest.raises(InvariantBroken, match=r"MOD-04 P3 .*state_class"):
        machine.verify(
            "AL", step, _evidence(placeholder, lost, "AL", "AL"), Named(), ("P3",)
        )


def test_oa_t1d_s19_the_gaps_of_the_hand_over_cover_only_their_findings(
    monkeypatch,
) -> None:
    """OA-T1d-S19 (RV-OA-T1d K-1, W-1): the gaps of the hand-over when the
    app joins cover local single entities gone at add_app from L or OL to AL
    (also by the cloud change back to the app, only in the stages deep and
    chaos) and placeholders of the local sensors of the second circuits,
    nothing else: no other placeholder, no other step or mode (the gaps at
    add_app as probes since OA-11b settled them)."""
    monkeypatch.setattr(
        ha_chaos,
        "MODEL_FOUND",
        (*MODEL_FOUND, PROBE_HAND_OVER, PROBE_SECOND_CIRCUITS, PROBE_CHANGE_BACK),
    )
    gone = "gone: ('sensor', '000123:local_only:notifications')"
    second = "no object: sensor.heating_heating_circuit_2_target_temperature"
    cover = ha_chaos.known_cover
    assert cover("L", "add_app", "AL", "P1", gone) is not None
    assert cover("OL", "add_app", "AL", "P1", second) is not None
    for text in (
        "no object: sensor.heating_outdoor_temperature",
        "gone: ('sensor', 'x')",
    ):
        assert cover("L", "add_app", "AL", "P1", text) is None, text
    assert cover("A", "add_app", "AL", "P1", gone) is None
    assert cover("L", "add_app", "A", "P1", gone) is None
    assert cover("L", "reload", "L", "P1", second) is None
    change = ("OL", "cloud_change_to_app", "AL", "P1", gone)
    assert cover(*change) is None
    assert cover(*change, deep=True) is not None


def test_a_late_clean_up_is_known_only_without_a_local_access(monkeypatch) -> None:
    """OA-MOD4-S20: the gap of the late clean-up after remove_local (P1,
    the cloud change removes the local rows; a probe since OA-11b settled
    it) holds only while no local access is present before the step
    (RV-OA-MOD4 round 2 item 3): with a local access present, switched off
    too, the same loss is no known gap."""
    monkeypatch.setattr(ha_chaos, "MODEL_FOUND", (*MODEL_FOUND, PROBE_LATE_CLEAN_UP))
    text = "gone: ('sensor', '000123:local_data_points_load')"
    for step in ("cloud_change_to_app", "cloud_change_to_open_web_api"):
        start = "O" if step == "cloud_change_to_app" else "A"
        end = "A" if start == "O" else "O"
        cover = ha_chaos.known_cover(
            start, step, end, "P1", text, present=frozenset({start})
        )
        assert cover is not None and cover[0] == "OA-PROBE", step
        assert (
            ha_chaos.known_cover(
                start, step, end, "P1", text, present=frozenset({start, "L"})
            )
            is None
        ), step


def test_a_reading_back_without_its_schema_is_known_only_when_back(
    monkeypatch,
) -> None:
    """OA-MOD4-S21: a gap with ``back`` (a reading that comes back in the
    local plant view alone without its schema) holds for the entities back
    in the step only: the same loss of an entity that was a real object
    before the step is not covered. Since OA-11a-N1 no gap of MODEL_FOUND
    uses it: a probe gap; a gap without ``back`` covers the loss whether
    back or not (a probe as well since OA-ON settled the gap of the local
    plant view serving alone)."""
    text = "sensor.heating_supply: unit °C -> None"
    back = frozenset({"sensor.heating_supply"})
    gap = ha_chaos.Gap(
        "P3",
        "OA-PROBE",
        "a probe gap of readings back without their schema",
        ("AL", ("remove_app", "add_open_web_api")),
        ends=frozenset({"L", "OL"}),
        pattern=r": (unit \S+|state_class measurement|device_class \S+) -> None$",
        back=True,
    )
    assert gap.covers("L", "add_open_web_api", "OL", "P3", [text], back=back)
    assert not gap.covers("L", "add_open_web_api", "OL", "P3", [text])
    assert ha_chaos.known_cover("L", "add_open_web_api", "OL", "P3", text) is None
    plain = replace(gap, owner="OA-PROBE-2", back=False, pattern=ha_chaos._LOST_SCHEMA)
    monkeypatch.setattr(ha_chaos, "MODEL_FOUND", (*ha_chaos.MODEL_FOUND, plain))
    cover = ha_chaos.known_cover("L", "add_open_web_api", "OL", "P3", text)
    assert cover == ("OA-PROBE-2", plain), cover


def test_the_wait_of_the_recovery_is_the_one_the_harness_replaces() -> None:
    """OA-MOD4-S19 (the review of the HA chaos model, round 2; the copy of
    the method is gone with OA-T1d):
    coordinator._async_recover_manual_setpoint waits only
    through coordinator._recovery_wait, which looks asyncio.sleep up when it
    runs; the mode harness replaces that function with a wait in test time.
    A wait of the method that goes around it (asyncio.sleep directly) would
    wait in real time in the harness again: this test turns red then."""
    method = BoschBuderusDataUpdateCoordinator._async_recover_manual_setpoint
    names = set(method.__code__.co_names)
    assert "_recovery_wait" in names, names
    assert "sleep" not in names, names
    assert "sleep" in coordinator_module._recovery_wait.__code__.co_names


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
    # A seed of its own (fixed: the shrinking of hypothesis depends on it).
    machine = seed(SHRINK_SEED)(type("ToyChaos", (_Toy,), {"seed": number}))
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
