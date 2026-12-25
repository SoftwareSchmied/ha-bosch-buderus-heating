"""The frame of the model checks (plan 8.1 layer 2, 8.4; package OA-T1b).

Profiles "ci" (every suite) and "chaos" (on request) per model, MOD-04 in
"ci" with 8 examples of 12 steps, the base class with named invariants and
the sliding window used by the budget rules.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
from hypothesis import settings
from hypothesis.stateful import invariant, rule

from tests.helpers import runtime_rule
from tests.models import framework
from tests.models.framework import (
    MODEL_PROFILES,
    InvariantBroken,
    ModelMachine,
    Profile,
    SlidingWindow,
    active_profile,
    model_profile,
    model_settings,
    run_model,
)


def test_every_model_of_plan_8_4_has_its_profiles() -> None:
    """MOD-04, OA-T1b-S25: MOD-01…03 run 30 examples in "ci" and 2,000 in
    "chaos"; MOD-04 runs 8 examples of 12 steps in "ci" (from G-W5 in every
    suite) and its chaos examples come from BBH_CHAOS_EXAMPLES."""
    assert sorted(MODEL_PROFILES) == ["MOD-01", "MOD-02", "MOD-03", "MOD-04"]
    for model_id in ("MOD-01", "MOD-02", "MOD-03"):
        assert model_profile(model_id, "ci").max_examples == 30
        assert model_profile(model_id, "chaos").max_examples == 2000
    assert model_profile("MOD-04", "ci") == Profile(8, 12)
    assert MODEL_PROFILES["MOD-04"].chaos_examples_from_environment


def test_the_profile_comes_from_the_environment(monkeypatch) -> None:
    """MOD-04, OA-T1b-S26: "ci" unless BBH_HYPOTHESIS_PROFILE=chaos; the long
    Home Assistant run takes BBH_CHAOS_EXAMPLES as the other chaos tests."""
    monkeypatch.delenv(framework.PROFILE_VARIABLE, raising=False)
    assert active_profile() == "ci"
    assert model_settings("MOD-04").max_examples == 8
    assert model_settings("MOD-04").stateful_step_count == 12
    monkeypatch.setenv(framework.PROFILE_VARIABLE, "chaos")
    monkeypatch.delenv(framework.CHAOS_EXAMPLES_VARIABLE, raising=False)
    assert active_profile() == "chaos"
    assert model_settings("MOD-02").max_examples == 2000
    assert model_settings("MOD-04").max_examples == 60
    monkeypatch.setenv(framework.CHAOS_EXAMPLES_VARIABLE, "5")
    assert model_settings("MOD-04").max_examples == 5
    assert model_settings("MOD-02").max_examples == 2000
    monkeypatch.setenv(framework.PROFILE_VARIABLE, "other")
    assert active_profile() == "ci"


def test_the_model_settings_build_on_the_loaded_profile() -> None:
    """OA-T1b-S27: the settings keep what tests/conftest.py loaded (in "ci":
    derandomized, no database) and set examples, steps and no deadline."""
    chosen = model_settings("MOD-02", "ci")
    assert chosen.derandomize == settings.default.derandomize
    assert chosen.database == settings.default.database
    assert chosen.deadline is None
    assert (chosen.max_examples, chosen.stateful_step_count) == (30, 40)


class _Counter(ModelMachine):
    model_id = "MOD-02"
    claims: ClassVar[dict[str, str]] = {"positive": "the counter never goes below zero"}
    steps = 0

    def __init__(self) -> None:
        super().__init__()
        self.value = 0

    @rule()
    def up(self) -> None:
        type(self).steps += 1
        self.step("up")
        self.value += 1

    @invariant()
    def positive(self) -> None:
        self.check("positive", self.value >= 0, self.value)


def test_a_model_runs_with_the_settings_of_its_id() -> None:
    """OA-T1b-S28: run_model runs the examples and steps of the model ID."""
    _Counter.steps = 0
    run_model(_Counter, "ci")
    assert 0 < _Counter.steps <= 30 * 40


def test_a_broken_invariant_names_itself_and_the_last_steps() -> None:
    """OA-T1b-S29: check() fails as an assertion with model, invariant, detail
    and trail; an invariant the model does not claim is refused."""
    machine = _Counter()
    machine.up()
    machine.value = -1
    with pytest.raises(InvariantBroken, match="MOD-02 positive") as caught:
        machine.positive()
    assert isinstance(caught.value, AssertionError)
    assert "last steps:\n  up" in str(caught.value)
    with pytest.raises(KeyError):
        machine.check("INV-99", True)
    assert machine.checked == {"positive"}


def test_only_the_chaos_profile_lifts_the_wall_limit_of_a_model_run(
    monkeypatch,
) -> None:
    """AR-12, OA-T1b-S31: a model test (marker chaos) over 20 s fails in the
    profile "ci"; in the profile "chaos" (2,000 examples) it is exempt like
    the multi-day level; a test without the marker keeps the limit."""

    def report_of(marked: bool) -> object:
        def test() -> None:
            """MOD-02."""

        item = type(
            "Item",
            (),
            {
                "function": test,
                "get_closest_marker": lambda self, name: (
                    object() if marked and name == "chaos" else None
                ),
            },
        )()
        report = type(
            "Report",
            (),
            {"when": "call", "passed": True, "duration": 25.0, "outcome": "passed"},
        )()
        runtime_rule.makereport(item, report)  # type: ignore[arg-type]
        return report.outcome

    monkeypatch.delenv(framework.PROFILE_VARIABLE, raising=False)
    assert report_of(marked=True) == "failed"
    monkeypatch.setenv(framework.PROFILE_VARIABLE, "chaos")
    assert report_of(marked=True) == "passed"
    assert report_of(marked=False) == "failed"


def test_the_sliding_window_counts_half_open_windows() -> None:
    """OA-T1b-S30: events in (end - length, end]; the worst window; events in
    time order only."""
    window = SlidingWindow()
    for time in (0, 10, 10, 50, 100):
        window.add(time)
    window.add(110, weight=3)
    assert window.total(100, 100) == 4
    assert window.total(110, 100) == 5
    assert window.total(9, 10) == 1
    assert window.worst(60) == 4
    assert len(window) == 6
    with pytest.raises(ValueError):
        window.add(5)
