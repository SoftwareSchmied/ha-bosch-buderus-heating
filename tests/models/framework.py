"""The frame of the model checks (plan 8.1 layer 2, 8.4; package OA-T1b).

Each model of plan 8.4 is a hypothesis `RuleBasedStateMachine`:

- MOD-01 ConfigurationModel, MOD-02 BudgetModel, MOD-03 PhaseModel run
  without Home Assistant (R-15) and therefore quickly;
- MOD-04 runs random sequences in the real Home Assistant test set-up.

Two profiles, chosen as everywhere in the suite with the environment
variable BBH_HYPOTHESIS_PROFILE (tests/conftest.py, CONTRIBUTING.md):

- "ci" (the default): every suite; few examples in a fixed order, so a run
  stays within the test rule TL-20 (20 s per test) and gives the same
  result every time;
- "chaos": on request only (marker "chaos" as for the existing
  property-based tests, with BBH_HYPOTHESIS_PROFILE=chaos), many examples
  and long sequences.

`model_settings(model_id)` gives the settings of a model for the active
profile; `ModelMachine` is the base of every model: it keeps the trail of
the steps of the running example and fails an invariant with its ID, the
detail and the trail (`check`). `SlidingWindow` counts events in sliding
time windows (INV-31 and the other budget rules).
"""

from __future__ import annotations

import bisect
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, ClassVar, Final

from hypothesis import HealthCheck, settings
from hypothesis.stateful import RuleBasedStateMachine, run_state_machine_as_test

PROFILE_VARIABLE: Final = "BBH_HYPOTHESIS_PROFILE"
CI: Final = "ci"
CHAOS: Final = "chaos"
# The number of examples of the long Home Assistant runs (MOD-04, as for the
# existing chaos tests of the coordinator: one example takes seconds).
CHAOS_EXAMPLES_VARIABLE: Final = "BBH_CHAOS_EXAMPLES"


@dataclass(frozen=True, slots=True)
class Profile:
    """Examples and steps of one model in one profile."""

    max_examples: int
    stateful_step_count: int


@dataclass(frozen=True, slots=True)
class ModelProfiles:
    """The two profiles of one model of plan 8.4."""

    model_id: str
    name: str
    ci: Profile
    chaos: Profile
    # MOD-04: the examples of a chaos run come from BBH_CHAOS_EXAMPLES.
    chaos_examples_from_environment: bool = False


# Plan 8.4: MOD-01…03 "ci" 30 examples (test rule 8.1), "chaos" 2,000;
# MOD-04 "ci" 8 examples of 12 steps from G-W5 in every suite (B-051), "chaos"
# before the first beta and before the release candidate (G-E2E).
MODEL_PROFILES: Final[dict[str, ModelProfiles]] = {
    "MOD-01": ModelProfiles(
        "MOD-01", "ConfigurationModel", Profile(30, 30), Profile(2000, 100)
    ),
    "MOD-02": ModelProfiles(
        "MOD-02", "BudgetModel", Profile(30, 40), Profile(2000, 100)
    ),
    "MOD-03": ModelProfiles(
        "MOD-03", "PhaseModel", Profile(30, 30), Profile(2000, 100)
    ),
    "MOD-04": ModelProfiles(
        "MOD-04",
        "HA-Chaos",
        Profile(8, 12),
        Profile(60, 60),
        chaos_examples_from_environment=True,
    ),
}


def active_profile() -> str:
    """The profile of this run: "chaos" only on request, otherwise "ci"."""
    return CHAOS if os.environ.get(PROFILE_VARIABLE, CI) == CHAOS else CI


def model_profile(model_id: str, profile: str | None = None) -> Profile:
    """Examples and steps of a model in a profile (default: the active one)."""
    profiles = MODEL_PROFILES[model_id]
    if (profile or active_profile()) == CI:
        return profiles.ci
    chosen = profiles.chaos
    if profiles.chaos_examples_from_environment:
        examples = os.environ.get(CHAOS_EXAMPLES_VARIABLE)
        if examples:
            chosen = Profile(int(examples), chosen.stateful_step_count)
    return chosen


def model_settings(model_id: str, profile: str | None = None) -> settings:
    """The hypothesis settings of a model.

    They build on the profile loaded by tests/conftest.py ("ci": derandomized,
    no database; "chaos": random, with the database under ~/.cache) and set the
    examples and steps of the model.
    """
    chosen = model_profile(model_id, profile)
    return settings(
        settings.default,
        max_examples=chosen.max_examples,
        stateful_step_count=chosen.stateful_step_count,
        deadline=None,
        suppress_health_check=(HealthCheck.too_slow, HealthCheck.filter_too_much),
    )


class InvariantBroken(AssertionError):
    """An invariant of a model does not hold (an assertion: the mutation
    helper counts it as a kill, tests/helpers/mutation.py)."""


class ModelMachine(RuleBasedStateMachine):
    """Base of the models: a trail of the steps and named invariant checks.

    A model lists the invariants it checks in `claims` (ID -> short text);
    `check` refuses an ID the model does not claim, so the list stays true.
    """

    model_id: ClassVar[str] = ""
    claims: ClassVar[dict[str, str]] = {}
    trail_length: ClassVar[int] = 40

    def __init__(self) -> None:
        super().__init__()
        self.trail: list[str] = []
        self.checked: set[str] = set()

    def step(self, text: str) -> None:
        """Note a step of the running example (shown when a check fails)."""
        self.trail.append(text)

    def check(self, invariant: str, condition: bool, detail: Any = "") -> None:
        """Fail with the invariant, the detail and the last steps."""
        if invariant not in self.claims:
            raise KeyError(f"{type(self).__name__} does not claim {invariant}")
        self.checked.add(invariant)
        if condition:
            return
        steps = "\n  ".join(self.trail[-self.trail_length :]) or "(no step)"
        raise InvariantBroken(
            f"{self.model_id} {invariant} ({self.claims[invariant]}): {detail}"
            f"\nlast steps:\n  {steps}"
        )


def run_model(machine: type[ModelMachine], profile: str | None = None) -> None:
    """Run a model with the settings of its ID in the active profile."""
    run_state_machine_as_test(
        machine, settings=model_settings(machine.model_id, profile)
    )


def model_test(machine: type[ModelMachine]) -> Callable[[], None]:
    """A plain test function running the model (for a module-level test)."""

    def test() -> None:
        run_model(machine)

    return test


class SlidingWindow:
    """Times of events (with a weight) and their sum in sliding windows.

    `total(end, length)` sums the events in (end - length, end]; events are
    added in time order (the time of a model never goes back).
    """

    def __init__(self) -> None:
        self._times: list[float] = []
        self._weights: list[int] = []
        self._sums: list[int] = [0]

    def add(self, time: float, weight: int = 1) -> None:
        if self._times and time < self._times[-1]:
            raise ValueError("events come in time order")
        self._times.append(time)
        self._weights.append(weight)
        self._sums.append(self._sums[-1] + weight)

    def total(self, end: float, length: float) -> int:
        """The sum of the events in the half-open window (end - length, end]."""
        low = bisect.bisect_right(self._times, end - length)
        high = bisect.bisect_right(self._times, end)
        return self._sums[high] - self._sums[low]

    def worst(self, length: float) -> int:
        """The largest sum of any window of this length (ending at an event)."""
        return max((self.total(time, length) for time in self._times), default=0)

    def __len__(self) -> int:
        return len(self._times)

    def times(self) -> Iterable[float]:
        return tuple(self._times)
