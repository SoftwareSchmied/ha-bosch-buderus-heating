"""ON-2-T6: the evidence of the HA chaos model (MOD-04) around deep[4].

OA-ON-2-S30: a register the model builds anew (``_strip``,
``with_last_objects``) keeps the path and the source of each entity
(Register.paths/sources since ON-2 P1); without them P1 could not tell a
reading only the local access had (``_local_gap_value``).

OA-ON-2-S31/S32: the last step of deep[4] (AL: cloud_change_to_open_web_api)
with the local single entity of the hot gas temperature. Its reading had gone
right before the step and a trailing update pass of local readings (P71, at
most five seconds) was due; the register of the step must not show the value
the integration already withdrew (S31). With a current reading the entity
keeps its value through the change: the local access wins while its reading
is valid (0f no. 26) and the change leaves no gap (no. 27, S32). Eleven
steps of the model take about 20 s: S31/S32 are part of the multi-day level
(marker multiday, run with --multiday as MOD-04 itself); S33 holds the cause
in every suite: the model runs a due pass before it takes the register (now,
the clock stays).
OA-ON-2-S38: the evidence of a step of the model names the paths the clouds
offer and those the local access first read in it, as the mode harness.
OA-ON-2-S39/S40 (ON-2-T7, RV-ON-2 round 7 W-1): a due pass runs between two
steps; one that withdraws a current reading fails P1 of the next step.

Everything runs against the simulator of the mode harness.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import entity_platform

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_pacing import LocalPassPacer
from tests.helpers.mode_harness import Named, Register, TransitionEvidence
from tests.models.framework import InvariantBroken
from tests.models.ha_chaos import (
    _DEEP_4,
    ChaosHarness,
    HaChaos,
    _pass_due,
    _strip,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

SINGLE = "sensor.heating_heat_generator_1_hot_gas_temperature_tr6"
# deep[4] of MOD-04: its start, the steps up to its last one and the last.
START, (*BEFORE_CHANGE, CHANGE) = _DEEP_4


def _row(entity_id: str) -> dict[str, Any]:
    return {"entity_id": entity_id, "disabled_by": None}


def _state(value: str, *, restored: bool = False) -> dict[str, Any]:
    return {"state": value, "restored": restored, "sourceless": False}


def test_oa_on_2_s30_a_register_built_anew_keeps_paths_and_sources() -> None:
    """OA-ON-2-S30: ``_strip`` and ``with_last_objects`` keep the paths and
    sources of the entities they keep."""
    register = Register(
        {("sensor", "a"): _row("sensor.a"), ("sensor", "b"): _row("sensor.b")},
        {"sensor.a": _state("1"), "sensor.b": _state("2")},
        {},
        {"sensor.a": "/p/a", "sensor.b": "/p/b"},
        {"sensor.a": "local", "sensor.b": "cloud"},
    )
    stripped = _strip(register, {"sensor.b"})
    assert stripped is not None
    assert stripped.paths == {"sensor.a": "/p/a"}
    assert stripped.sources == {"sensor.a": "local"}
    before = Register(
        register.entities,
        {"sensor.a": _state("1", restored=True), "sensor.b": _state("2")},
        {},
        register.paths,
        register.sources,
    )
    machine = object.__new__(HaChaos)
    machine.last_objects = {"sensor.a": _state("1")}
    kept = machine.with_last_objects(before, register)
    assert kept.states["sensor.a"] == _state("1")
    assert kept.paths == register.paths
    assert kept.sources == register.sources


async def _step(harness: ChaosHarness, step: str, caplog: Any) -> Any:
    async def act() -> None:
        if step in ("reload", "restart"):
            await harness.reload_and_restart((step,))
        else:
            await harness.run_step(step)

    return await harness.observe(act, caplog=caplog)


def _age(harness: ChaosHarness, entity: Any) -> float:
    """Seconds since the local reading the entity shows was received."""
    reading, source = entity._sourced_reading()
    received = reading.timing.received_monotonic if reading is not None else None
    if source != "local" or received is None:
        return float("inf")
    return harness.clock.monotonic() - received


def _single(hass: Any) -> Any:
    for platform in entity_platform.async_get_platforms(hass, DOMAIN):
        if (entity := platform.entities.get(SINGLE)) is not None:
            return entity
    return None


def _shows(state: dict[str, Any] | None) -> bool:
    return (
        state is not None
        and not state["restored"]
        and not state.get("sourceless")
        and state["state"] not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    )


@pytest.mark.multiday
async def test_oa_on_2_s31_no_withdrawn_value_before_the_last_step_of_deep_4(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-ON-2-S31: deep[4] as the model runs it: before its last step the
    reading of the local single entity has gone and the pass that shows it is
    due; the register of the step shows no value the integration withdrew,
    so its stand-in after the change is no lost value."""
    harness = ChaosHarness(hass, START, hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        await harness.advance(300, step=60)
        for step in BEFORE_CHANGE:
            await _step(harness, step, caplog)
        assert harness.current_mode() == "AL"
        evidence = await _step(harness, CHANGE, caplog)
        assert harness.current_mode() == "OL"
        before = evidence.before.states.get(SINGLE)
        after = evidence.after.states.get(SINGLE)
        assert before is not None and after is not None
        assert not (_shows(before) and after.get("sourceless")), (before, after)


@pytest.mark.multiday
async def test_oa_on_2_s32_a_current_local_reading_keeps_its_value_through_the_change(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-ON-2-S32: the same sequence, but the change comes while the local
    single entity has a current reading: right after it the entity is the
    same kind of object with the same value (no. 26, no. 27), and a minute
    later, its reading still current, the same object with that value."""
    harness = ChaosHarness(hass, START, hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        await harness.advance(300, step=60)
        for step in BEFORE_CHANGE:
            await _step(harness, step, caplog)
        for _ in range(120):
            entity = _single(hass)
            if entity is not None and entity.available and _age(harness, entity) <= 60:
                break
            await harness.advance(60, step=60)
        await harness.due_local_pass()
        entity = _single(hass)
        assert entity is not None and entity.available
        # A reading of the last minute: it stays current over the minute after
        # the change; an older one expires after three intervals (no. 26).
        assert _age(harness, entity) <= 60
        value = hass.states.get(SINGLE).state
        assert value not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        await harness.run_step(CHANGE)
        assert harness.current_mode() == "OL"
        entity = _single(hass)
        assert entity is not None
        assert not getattr(entity, "sourceless", False)
        assert entity.available
        assert hass.states.get(SINGLE).state == value
        local_single = type(entity)
        assert local_single.__name__ == "BoschBuderusLocalOnlySensor"
        await harness.advance(60, step=60)
        assert _single(hass) is entity
        assert not entity.sourceless and entity.available
        assert hass.states.get(SINGLE).state == value


class _Recorder(ChaosHarness):
    """ChaosHarness.observe without an entry: one view whose P71 pacer holds
    a trailing pass (due) or none; records the order of advance and
    register."""

    def __init__(self, *, due: bool) -> None:  # no entry, no simulator
        self.events: list[tuple[str, Any]] = []
        self.pacer = LocalPassPacer(
            None, lambda paths: self.events.append(("pass", paths)), spacing=0
        )
        if due:
            self.pacer._gathered = {"/gathered"}
            self.pacer._timer = lambda: self.events.append(("timer cancelled", None))
        self.refreshes: list[float] = []
        self._unavailable: set[str] = set()
        self.clock = SimpleNamespace(monotonic=lambda: 0.0)
        self.local = SimpleNamespace(reads=[])
        self.withdrawn: list[str] = []
        # The entities with a current reading before a pass, the states.
        self.current: set[str] = set()
        self.states: dict[str, str] = {}

    def _current_objects(self) -> set[str]:
        return set(self.current)

    def _state_of(self, entity_id: str) -> str | None:
        return self.states.get(entity_id)

    def _views(self) -> list[Any]:
        return [SimpleNamespace(_local_passes=self.pacer), SimpleNamespace()]

    def current_mode(self) -> str:
        return "AL"

    def cloud_paths(self) -> frozenset[str]:
        return frozenset({"/offered"})

    def register(self) -> Register:
        self.events.append(("register", self.pacer.waiting))
        return Register({}, {}, {})

    def _sampling(self, before: Register) -> tuple[dict[str, list[float]], Any]:
        return {}, lambda: None

    async def advance(self, seconds: float, step: float = 1.0) -> None:
        self.events.append(("advance", seconds))

    async def quiesce(self) -> None:
        return None

    def counts(self) -> Any:
        return 0

    def _evidence(self, *args: Any) -> Any:
        # The defaults of TransitionEvidence.
        return SimpleNamespace(cloud_paths=frozenset(), gap_reads=frozenset())

    def _app_serves_more(self) -> bool:
        return False


@pytest.mark.parametrize("due", [True, False])
async def test_oa_on_2_s33_a_due_local_pass_runs_before_the_register(
    due: bool,
) -> None:
    """OA-ON-2-S33: observe runs a due trailing pass of local readings (P71,
    LocalPassPacer.waiting) with its gathered paths before it takes the
    register of the step, without moving the clock (its timer cancelled),
    and takes the register at once when no pass is due."""
    pacer = LocalPassPacer(None, lambda paths: None)
    assert not _pass_due(SimpleNamespace(_local_passes=pacer))
    pacer._timer = lambda: None
    assert _pass_due(SimpleNamespace(_local_passes=pacer))
    assert not _pass_due(SimpleNamespace())
    harness = _Recorder(due=due)

    async def act() -> None:
        harness.events.append(("act", None))

    await harness.observe(act, caplog=SimpleNamespace(records=[]), write=False)
    first = next(
        index for index, event in enumerate(harness.events) if event[0] == "register"
    )
    assert harness.events[first] == ("register", False), harness.events
    assert ("register", True) not in harness.events
    expected = (
        [("timer cancelled", None), ("pass", frozenset({"/gathered"}))] if due else []
    )
    assert harness.events[:first] == expected
    assert harness.events[first + 1] == ("act", None)


async def test_oa_on_2_s38_observe_gathers_the_paths_of_the_step() -> None:
    """OA-ON-2-S38: observe gives the evidence of a step the paths the test
    clouds of the end offer and those the local access first read in the
    step, as ModeHarness.change does (P1: a cloud entity of a reading only
    the local access has, made once it read the path, is a row of the slow
    local reads; its loss counts as no lost value only for a path no cloud
    offers)."""
    harness = _Recorder(due=False)
    harness.local.reads.append("/read/before")

    async def act() -> None:
        harness.local.reads.extend(["/read/before", "/read/in/step"])

    evidence = await harness.observe(
        act, caplog=SimpleNamespace(records=[]), write=False
    )
    assert evidence.gap_reads == frozenset({"/read/in/step"})
    assert evidence.cloud_paths == frozenset({"/offered"})


@pytest.mark.parametrize("current", [True, False])
async def test_oa_on_2_s39_a_due_pass_may_not_withdraw_a_current_reading(
    current: bool,
) -> None:
    """OA-ON-2-S39: an entity a due pass makes unavailable is noted as
    withdrawn when it showed a value and its object still reported a
    current reading before the pass, not when its reading had already gone;
    the machine fails P1 with a noted one at its next check."""
    harness = _Recorder(due=True)
    harness.states["sensor.a"] = "21.5"
    if current:
        harness.current.add("sensor.a")
    harness.pacer._run = lambda paths: harness.states.update(
        {"sensor.a": "unavailable"}
    )
    await harness.due_local_pass()
    assert harness.states["sensor.a"] == "unavailable"
    expected = ["sensor.a"] if current else []
    assert harness.take_withdrawn() == expected
    assert harness.take_withdrawn() == []
    machine = type("Probe", (HaChaos,), {})()
    machine.step("start in AL")
    machine.harness = harness
    same = Register({("sensor", "a"): _row("sensor.a")}, {"sensor.a": _state("1")}, {})
    evidence = TransitionEvidence(mode="AL", before=same, after=same)
    machine.verify("AL", "reload", evidence, Named(), ("P1",))
    harness.withdrawn = ["sensor.a"]
    caught: InvariantBroken | None = None
    try:
        machine.verify("AL", "reload", evidence, Named(), ("P1",))
    except InvariantBroken as error:
        caught = error
    assert caught is not None and str(caught).startswith("MOD-04 P1 "), caught
    assert "withdrew a current reading: ['sensor.a']" in str(caught)
    assert harness.withdrawn == []


async def test_oa_on_2_s40_a_due_pass_of_the_integration_keeps_current_readings(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-2-S40: with the integration in AL a trailing pass of local
    readings (P71) for the path of a local single entity with a current
    reading, due and run by the model, leaves it its value: nothing is noted
    as withdrawn."""
    harness = ChaosHarness(hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        shown = [
            entity
            for platform in entity_platform.async_get_platforms(hass, DOMAIN)
            for entity in platform.entities.values()
            if type(entity).__name__ == "BoschBuderusLocalOnlySensor"
            and entity.available
            and hass.states.get(entity.entity_id).state
            not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        ]
        assert shown, "no local single entity with a current reading"
        entity = shown[0]
        value = hass.states.get(entity.entity_id).state
        pacer = entity.coordinator._local_passes
        paths = frozenset({entity._path})
        pacer.changed(paths)
        pacer.changed(paths)
        assert pacer.waiting
        await harness.due_local_pass()
        assert not pacer.waiting
        assert harness.take_withdrawn() == []
        assert hass.states.get(entity.entity_id).state == value
