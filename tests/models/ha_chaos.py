"""MOD-04 HA-Chaos (plan 8.4, AK-12, catalog MOD-04; package OA-MOD4).

A hypothesis state machine over the mode harness of OA-T1c
(tests/helpers/mode_harness.py): one config entry in the real Home
Assistant test set-up with its three servers (local interface, app cloud,
Open Web API simulator) on one test clock goes through random sequences of

- the steps of the transition table (``STEPS``: add, remove, switch off or
  on an access, the key entry with the join of the plant, the cloud change),
  each only where this version offers it in the current mode;
- a reload of the entry and a new start;
- an outage of one server of the mode and its return (app cloud, Open Web
  API, local interface): the server fails for ``OUTAGE_SECONDS``, then
  answers again.

After every step the checks P1-P11 of plan 8.5 run on the evidence of that
step (``transition_failures``): the register before and after it, the
requests per server while the new state settles and runs, the counters,
the log, the channels of P8 and a service call on a control of the start
and of the end (P9). A reload or a new start is the step that checks P10
and P10a (the register after it against the one before); an outage checks
P1-P4, P6-P8 and P11 while the server is down (a control may become
unavailable then: P5 waits for the return) and P1-P11 but P10 after the
return against the register before the outage. The mode after each step
must be the one the step table names (``mode``).

Known gaps are no silent pass: a check that fails today for a step from a
mode is named with the package that settles it, from the matrix of OA-T1c
(FOUND_TODAY of tests/test_mode_harness.py, for the rows of one step) or
from this model (``MODEL_FOUND``); each entry of MODEL_FOUND runs as a
strict xfail of its own in tests/models/test_ha_chaos.py. Any other failing
check fails the example with the model, the check, what it found and the
named steps of the example (``ModelMachine.check``); hypothesis then
shrinks the example and shows the shortest sequence that still fails.

The machine runs in a thread of its own (hypothesis is synchronous); every
step runs on Home Assistant's loop (``LoopRunner``). Three stages
(``stage``):

- "ci" (every suite, TL-20 per test, plan 8.1): 16 tests of one example of
  6 steps after the start, each with a fixed seed and a fixed start mode
  (CI_SEED, CI_STARTS);
- "deep" (marker multiday: with --multiday or BBH_MULTIDAY=1, at every gate
  and before every beta): the 8 examples of 12 steps of plan 8.4 as 8 tests
  of one example (DEEP_SEED, DEEP_STARTS); gaps reachable only in long
  sequences (``Gap.deep``) hold only here and in chaos, and their
  witnesses run here;
- "chaos" (BBH_HYPOTHESIS_PROFILE=chaos, marker chaos, G-E2E): one test
  with BBH_CHAOS_EXAMPLES random examples (framework.py).

The seed and the drawn choice pick the step among those the state allows
(``pick``), so the first example of each seed differs from the others.
After the last step of every example an hour of the end state is checked
with P1-P8 (``_final_hour``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import re
import sys
import threading
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Final, TypeVar

from homeassistant.const import (
    MAJOR_VERSION,
    MINOR_VERSION,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from hypothesis import note
from hypothesis import strategies as st
from hypothesis.errors import InvalidArgument
from hypothesis.stateful import initialize, rule

from custom_components.bosch_buderus_heating import (
    cloud_pauses,
    managed_open_web_api,
    open_web_api_key_entry,
    request_gate_store,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.local_transport import (
    LocalTransportError,
    TransportFailure,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.local_answers import ReadClient
from tests.helpers.mode_harness import (
    APP_KIND,
    CHECKS,
    IN_FLIGHT_GRACE,
    LOCAL_KIND,
    MODES,
    SETTLE_SECONDS,
    SLOW_LOCAL_ROWS,
    STEPS,
    WEB_KIND,
    LocalServer,
    ModeHarness,
    Named,
    Register,
    TransitionEvidence,
    _only_local,
    _paths,
    _placeholders,
    local_scan,
    lost_values,
    transition_failures,
    transition_table,
    transition_variants,
)
from tests.models.framework import InvariantBroken, ModelMachine, active_profile

T = TypeVar("T")

MODEL_ID: Final = "MOD-04"
# Time the state after a step is watched (after the settle of the harness):
# the steps follow each other, so the run as a whole watches far longer.
WINDOW_SECONDS: Final = 300.0
WINDOW_STEP: Final = 60.0
OUTAGE_SECONDS: Final = 900.0
# Real seconds a single step may take on the loop before the machine
# reports it as hanging (the Patience limits of the harness end earlier):
# in the profile ci within the time limit of the test, in chaos more.
STEP_LIMITS: Final = {"ci": 25.0, "chaos": 90.0}
# What Home Assistant keeps for one installation beyond its entry and files:
# the request gate of the Open Web API (on the clock of its harness), its
# store, the pauses of the clouds, the paths the Open Web API refused and the
# gate of a new key (on the clock of its harness too: left over, its spacing
# held the key check of a cloud change in the next example back,
# "open_web_api_rate_limited").
_INSTALLATION_DATA: Final = (
    managed_open_web_api.GATE,
    managed_open_web_api.GATE_BINDING,
    managed_open_web_api._GATE_LOCK,
    managed_open_web_api.REFUSED,
    request_gate_store._STORES,
    cloud_pauses._STORES,
    open_web_api_key_entry.NEW_KEY_GATE,
)
# A named gap of placeholders after a reload or new start (RECOVERING) is
# known only while they become real objects within this time after the step;
# a lasting loss fails.
RECOVER_SECONDS: Final = 1200.0
# After the last step of an example: an hour of the end state with P1-P8
# (the slow local reads, the hourly recordings, the main interval of P6).
FINAL_SECONDS: Final = 3600.0
FINAL_CHECKS: Final = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8")
FINAL_STEP: Final = "final hour"
# The checks of a reload or a new start, and those an outage checks while
# the server is down (a control may become unavailable until it returns).
RESTART_CHECKS: Final = ("P10", "P10a")
CHANGE_CHECKS: Final = tuple(name for name in CHECKS if name not in RESTART_CHECKS)
DOWN_CHECKS: Final = tuple(name for name in CHANGE_CHECKS if name not in ("P5", "P9"))
RESTARTS: Final = ("reload", "restart")
SERVERS: Final = ("app", "local", "open_web_api")
LETTER_OF: Final = {APP_KIND: "A", WEB_KIND: "O", LOCAL_KIND: "L"}
KIND_OF: Final = {"app": APP_KIND, "local": LOCAL_KIND, "open_web_api": WEB_KIND}
# Log lines of the model's own set-up, no finding of a step: asyncio (debug
# mode) notes that the wake-up pipe of the loop is full when another thread
# hands over work while the loop is busy (the loop is awake anyway).
MODEL_NOISE: Final = (r"Fail to write a null byte into the self-pipe socket",)
# The lines an outage itself logs while its server is down (once per outage,
# then at debug level): the outage is the step, so they are named for it.
OUTAGE_WARNINGS: Final = {
    "app": (
        r"PointT batch refresh failed \(service_unavailable\)",
        r"PointT gateway circuit breaker opened",
    ),
    "local": (),
    # The source of the Open Web API reads through the same batch refresh as
    # the app's (ManagedPointTCoordinator): the same two lines, once per
    # outage (ON-3, O and OL in the starts of the chaos model).
    "open_web_api": (
        r"PointT batch refresh failed \(service_unavailable\)",
        r"PointT gateway circuit breaker opened",
    ),
}
# #60/AK-63: an outage longer than outage_error_after logs one ERROR line,
# its further failures go to debug level. The outage log runs on the test
# clock of the harness (K-1 of OA-5a-N3), so an outage of OUTAGE_SECONDS
# reaches it: that one line per outage (down and return together) is the
# outage's, any further ERROR line stays a finding of P7.
OUTAGE_ERROR: Final = (
    r"^Error fetching \S+ data: .*; further failures of this outage are logged"
    r" at debug level$"
)
# The stages of the examples (module docstring).
CI_STAGE: Final = "ci"
DEEP_STAGE: Final = "deep"
CHAOS_STAGE: Final = "chaos"
# The seed of the examples of a stage (one test per example) and the start
# mode of each: until OA-ON (the source of the Open Web API was dark)
# weighted to AL, A and L; since OA-ON (ON-3) the modes of the Open Web API
# weigh as much (ci: 3 each of AL, A, L, O and 4 of OL; deep: 2 each of O,
# OL and L). ci: 16 examples of 6 steps in every suite (TL-20; the start
# modes of examples 4 and 14 kept so that no example has more than two
# reloads or new starts with the app cloud: each costs seconds); deep: the
# 8 examples of 12 steps of plan 8.4 (deep[4] starts in OL as before).
CI_SEED: Final = 4_060
CI_STARTS: Final = (
    "AL",
    "A",
    "L",
    "AL",
    "O",
    "OL",
    "L",
    "O",
    "OL",
    "A",
    "L",
    "O",
    "OL",
    "A",
    "OL",
    "AL",
)
DEEP_SEED: Final = 4_040
DEEP_STARTS: Final = ("AL", "O", "L", "A", "OL", "OL", "L", "O")


# ------------------------------------------------------------- the state
@dataclass(frozen=True, slots=True)
class Accesses:
    """What the stored entry holds per kind of access (letters A, O, L):
    serving a binding of the plant, present at all, switched off."""

    bound: frozenset[str]
    present: frozenset[str]
    off: frozenset[str]

    @property
    def mode(self) -> str:
        return "".join(letter for letter in "AOL" if letter in self.bound)


def accesses(harness: ModeHarness) -> Accesses:
    """The accesses of the harness's entry as the step table sees them."""
    snapshot = harness.management().current()
    switched = snapshot.to_options()["connections"]
    bound_ids = {item.connection_id for item in snapshot.bindings.values()}
    bound, present, off = set(), set(), set()
    for key, item in snapshot.connections.items():
        letter = LETTER_OF.get(item.kind)
        if letter is None:
            continue
        present.add(letter)
        if switched.get(key, {}).get("enabled", True) is False:  # type: ignore[union-attr]
            off.add(letter)
        elif key in bound_ids:
            bound.add(letter)
    return Accesses(frozenset(bound), frozenset(present), frozenset(off))


def step_end(state: Accesses, step: str) -> str | None:
    """The mode a step of STEPS leads to from this state (None: the step is
    not offered here). The ways of the transition table (plan 4.4) with one
    step each, plus the step back of a switched-off access and the removal
    of an access that serves no binding (it rests after a cloud change)."""
    if STEPS.get(step, "") is not None:
        return None
    mode, bound, present, off = state.mode, state.bound, state.present, state.off
    verb, _, name = step.partition("_")
    if step.startswith("cloud_change_to_"):
        to = "O" if step.endswith("open_web_api") else "A"
        other = "A" if to == "O" else "O"
        if other not in bound or to in off:
            return None
        return _mode((bound - {other}) | {to})
    letter = LETTER_OF[KIND_OF[name]]
    if verb == "add":
        if letter in present:
            return None
        if letter == "L":
            return _mode(bound | {"L"}) if bound & {"A", "O"} else None
        # A cloud access joins a local plant only (T01, T02); beside the
        # other cloud the join is refused (INV-03).
        return (
            _mode(bound | {letter})
            if mode == "L" and not present & {"A", "O"}
            else None
        )
    if verb == "remove":
        if letter not in present:
            return None
        if letter not in bound:
            return mode
        rest = bound - {letter}
        return _mode(rest) if rest else None
    if verb == "off":
        return _mode(bound - {letter}) if letter in bound and bound - {letter} else None
    if verb == "on":
        return _mode(bound | {letter}) if letter in off and not bound & {"A"} else None
    return None


def _mode(letters: frozenset[str] | set[str]) -> str:
    return "".join(letter for letter in "AOL" if letter in letters)


def server_of(state: Accesses) -> tuple[str, ...]:
    """The servers that serve an access of the mode (an outage is offered
    for each of them)."""
    return tuple(
        server
        for server, letter in (("app", "A"), ("local", "L"), ("open_web_api", "O"))
        if letter in state.bound
    )


def offered(state: Accesses) -> list[str]:
    """Every step the state offers, in a fixed order."""
    steps = [step for step in STEPS if step_end(state, step) is not None]
    steps += list(RESTARTS)
    steps += [f"outage_{server}" for server in server_of(state)]
    return steps


def pick(options: list[str], seed: int, index: int, choice: int) -> str:
    """The step of a drawn choice. The simplest choice (0, every choice of
    the first example of a seed) takes a step the seed draws per step index,
    so that example is a sequence of its own per seed; any other choice
    names its step without the index, so a step stays the same when the
    shrinking deletes a step before it."""
    if choice == 0:
        return options[random.Random(f"{seed}:{index}").randrange(len(options))]
    return options[(choice - 1) % len(options)]


# ------------------------------------------------------- known findings
def _matrix_found() -> dict[tuple[str, str], dict[str, str]]:
    """The checks the matrix of OA-T1c finds today for a way of one step
    (FOUND_TODAY by row), keyed by (start mode, step)."""
    from tests.test_mode_harness import FOUND_TODAY

    found: dict[tuple[str, str], dict[str, str]] = {}
    for row in transition_table() + transition_variants():
        if len(row.steps) == 1 and row.row in FOUND_TODAY:
            found[(row.start, row.steps[0])] = dict(FOUND_TODAY[row.row])
    return found


# What the matrix finds today per row of one step and check (RV-OA-MOD4 W-3):
# a known gap of the matrix covers only findings of these kinds; any other
# finding of the check in that step fails. Taken from the findings of the
# rows of one step today (P10 of a row is checked by the matrix itself; the
# model runs no reload after a change step).
# A reading that lost its unit or classes (a finding of P3).
_LOST_SCHEMA: Final = r": (unit \S+|state_class \S+|device_class \S+) -> None$"
# OA-ON (ON-3) settled the last rows of FOUND_TODAY (the source of the Open
# Web API was dark): no matrix gap is left, so no kind either.
MATRIX_PATTERNS: Final[dict[str, dict[str, str]]] = {}


def _matrix_patterns() -> dict[tuple[str, str], dict[str, str]]:
    """MATRIX_PATTERNS keyed by (start mode, step) like MATRIX_FOUND."""
    return {
        (row.start, row.steps[0]): MATRIX_PATTERNS[row.row]
        for row in transition_table() + transition_variants()
        if len(row.steps) == 1 and row.row in MATRIX_PATTERNS
    }


@dataclass(frozen=True, slots=True)
class Gap:
    """A check this model finds failing today beyond the matrix of OA-T1c:
    for a step from one of ``starts`` (None: any mode) among ``steps``
    (None: any step) ending in one of ``ends`` (None: any mode), every
    finding of ``check`` matching ``pattern``. ``witness`` is a start mode
    and a sequence whose step ``at`` (1-based; None: the last) fails the
    check by this gap today (findings it covers, ``HaChaos.replay``): it
    runs as a strict xfail naming ``owner`` (tests/models/test_ha_chaos.py).
    ``recovers``: the gap holds only while the placeholders of the step
    become real objects within RECOVER_SECONDS after it (a passing wait;
    a lasting loss fails). ``deep``: reachable only in long sequences
    (its witness has more steps than an example of the stage ci): known
    only in the stages deep and chaos, its witness runs in the stage deep;
    in ci the same finding fails."""

    check: str
    owner: str
    why: str
    witness: tuple[str, tuple[str, ...]]
    starts: frozenset[str] | None = None
    steps: frozenset[str] | None = None
    ends: frozenset[str] | None = None
    pattern: str = ""
    at: int | None = None
    recovers: bool = False
    deep: bool = False
    # Kinds of access (letters) that may not be present before the step
    # (switched off counts as present).
    absent: frozenset[str] = frozenset()
    # Only findings of entities back in the step (a placeholder before it,
    # a real object after it: judged against their last real object, R2-1).
    back: bool = False
    # The releases of Home Assistant (major.minor) on which the witness must
    # fail (None: every one): a finding of the pace of the old test bridge
    # that shows on one release in every run and on others now and then. The
    # gap covers its findings on every release; only on these its witness is
    # a strict xfail, elsewhere a non-strict one (it runs and is judged, a
    # finding is allowed).
    releases: frozenset[str] | None = None
    # False: a finding of the pace of the old test bridge that shows now and
    # then on every release (its witness runs as a non-strict xfail on all).
    strict: bool = True

    @property
    def strict_here(self) -> bool:
        """The witness must fail on the release of Home Assistant under test."""
        return self.strict and (self.releases is None or HA_RELEASE in self.releases)

    @property
    def witness_step(self) -> int:
        """The step of the witness that must fail by this gap (1-based)."""
        return len(self.witness[1]) if self.at is None else self.at

    def covers(
        self,
        start: str,
        step: str,
        end: str,
        check: str,
        found: list[str],
        present: frozenset[str] = frozenset(),
        back: frozenset[str] = frozenset(),
    ) -> bool:
        return (
            check == self.check
            and not self.absent & present
            and (not self.back or all(_entity_of(text) in back for text in found))
            and (self.starts is None or start in self.starts)
            and (self.steps is None or step.removesuffix(" (down)") in self.steps)
            and (self.ends is None or end in self.ends)
            and all(re.search(self.pattern, text) for text in found)
        )


def _entity_of(text: str) -> str:
    """The entity a finding of P2/P3 names ("sensor.x: unit °C -> None")."""
    return text.split(":", 1)[0]


# The release of Home Assistant under test (Gap.releases).
HA_RELEASE: Final = f"{MAJOR_VERSION}.{MINOR_VERSION}"
# The releases the gaps bound to releases were measured on (the three of the
# CI: minimum 2026.5, compatibility 2026.9, quality 2026.12): on another
# release OA-11c-S27 fails until deep[4] is measured there and Gap.releases
# is set, so a new release never makes a pin silent.
MEASURED_RELEASES: Final = frozenset({"2026.5", "2026.9", "2026.12"})
# A long run of the local plant view with reloads before the app joins (the
# first five steps of deep[4] of MOD-04).
_LONG_LOCAL_VIEW: Final = (
    "OL",
    ("reload", "off_open_web_api", "reload", "remove_open_web_api", "add_app"),
)
# The whole sequence of deep[4] of MOD-04 (DEEP_SEED + 4, start OL).
_DEEP_4: Final = (
    "OL",
    (
        *_LONG_LOCAL_VIEW[1],
        "restart",
        "remove_local",
        "restart",
        "reload",
        "add_local",
        "restart",
        "cloud_change_to_open_web_api",
    ),
)
# Checks this model finds today beyond the matrix, with the package that
# settles each. OA-ON (ON-3) settled the gaps of the dark source of the Open
# Web API (O without an entity, no write through it, the placeholders of O
# and OL also after a reload or new start, and the readings of the local
# plant view that lost their schema after a reload or new start of OL on a
# plant that never had the app): its source runs as offered. The documents
# of the test plant without type and unit and the pace of the old test
# bridge were OA-T1d; the clean-up of the sensors of a removed access and the
# hand-over of local single entities in a long sequence were OA-11b.
MODEL_FOUND: Final[tuple[Gap, ...]] = (
    # ON-3 (O and OL in the starts): findings with the source of the Open Web
    # API on, named strictly and reported (not settled in ON-3).
    # (1) After an outage of the Open Web API of 15 min (900 s down, then the
    # 7 min of the down step) its controls are unavailable while it is down
    # and stay so 7 min after its return: the protection pause after gateway
    # errors holds its reads (measured: back 1 min after a 10 min outage, 7
    # min after 15, 14 min after 22). The controls of the app keep their
    # value through the same outage.
    Gap(
        check="P5",
        owner="OA-ON (ON-3 finding B1)",
        why="the controls of the Open Web API stay unavailable during the"
        " protection pause after its outage",
        witness=("O", ("outage_open_web_api",)),
        starts=frozenset({"O", "OL"}),
        steps=frozenset({"outage_open_web_api"}),
        pattern=r": unavailable$",
    ),
    # The same pause: the service call on such a control after the return
    # is refused or finds no control with a value (P9).
    Gap(
        check="P9",
        owner="OA-ON (ON-3 finding B1)",
        why="no service call reaches the Open Web API during the protection"
        " pause after its outage",
        witness=("O", ("outage_open_web_api",)),
        starts=frozenset({"O", "OL"}),
        steps=frozenset({"outage_open_web_api"}),
        pattern=r"(reached None, expected open_web_api"
        r"|no service call checked for open_web_api)$",
    ),
    # (2) A row an outage of the cloud adds beside the local access (OL after
    # a new start, AL): the entity of the setpoint of circuit 3 (a path the
    # local access reads, 0f no. 26) is made only at the return of the cloud
    # (P1 "new").
    Gap(
        check="P1",
        owner="OA-ON (ON-3 finding B2)",
        why="the outage of the Open Web API adds the entity of a reading the"
        " local access gives after a new start of OL",
        witness=(
            "AL",
            (
                "cloud_change_to_open_web_api",
                "remove_local",
                "add_local",
                "restart",
                "outage_open_web_api",
            ),
        ),
        starts=frozenset({"OL", "AL"}),
        steps=frozenset({"outage_open_web_api", "outage_app"}),
        pattern=r"^new: \('sensor', '\d+:heatingCircuits:hc\d+:currentRoomSetpoint'\)$",
    ),
    # (B3) A cloud change from the app to the Open Web API after a plant had
    # the local access alone (L -> A, a reload): the check names the values
    # the Open Web API of the test plant lacks by their entity IDs under the
    # heat pump (LOST_REASONS), but after L -> A the device is the heat
    # generator and so are the IDs; the entities of the current modulation
    # and of the supply temperature t0 exist under those IDs, unavailable.
    # A finding of the check, not of the product: the app's value of such a
    # reading, carried over from the app's view, ends with the first refusal
    # of its own reading (managed_open_web_api, OpenWebApiCoordinator._refuse;
    # before, it stayed up to the end of its validity).
    Gap(
        check="P1",
        owner="OA-ON (ON-N1, the lost values of the check by entity ID)",
        why="the check looks for the lost values under the entity IDs of the"
        " heat pump, after L -> A they have those of the heat generator",
        witness=(
            "OL",
            (
                "remove_open_web_api",
                "add_app",
                "remove_local",
                "reload",
                "cloud_change_to_open_web_api",
            ),
        ),
        starts=frozenset({"A", "AL"}),
        steps=frozenset({"cloud_change_to_open_web_api"}),
        pattern=r"^still shown: sensor\.\w+ \(on the positive list of the Open Web"
        r" API, but the gateway of the test plant has no document of the path",
    ),
    # (B4) A plant that had the Open Web API, then the app beside the local
    # access and then the local access alone: after a reload (or within the
    # hour after it) the operating status of the circuits (an enum the cloud
    # description gave) has no device class and a state class, a new
    # statistic (P3).
    Gap(
        check="P3",
        owner="OA-ON (ON-3 finding B4)",
        why="the operating status of the local plant view loses its enum"
        " after a plant had both clouds",
        witness=(
            "OL",
            (
                "remove_open_web_api",
                "add_app",
                "outage_local",
                "reload",
                "reload",
                "remove_app",
                "reload",
            ),
        ),
        starts=frozenset({"L"}),
        pattern=r"^sensor\.\w+_operating_status: (new statistic \(measurement\)"
        r"|device_class enum -> None)$",
        deep=True,
    ),
    # The same description at a later cloud change to the Open Web API (the
    # gateway of the test plant does not offer the operating status): the
    # value it shows is no value of the enum (P7, deep[4]; in the hour after
    # OL: reload, off_open_web_api, reload, remove_open_web_api, add_app,
    # restart, cloud_change_to_open_web_api as well).
    Gap(
        check="P7",
        owner="OA-ON (ON-3 finding B4)",
        why="the operating status reports a value outside its enum after a"
        " plant had both clouds",
        witness=_DEEP_4,
        starts=frozenset({"AL", "OL"}),
        pattern=r"^warning: Reading /(heatingCircuits/\{hc\}|dhwCircuits/\{dhw\})"
        r"/overallStatus reported an undeclared enum value",
        deep=True,
    ),
    # The same fault: a later reload leaves these sensors without an object
    # (P10); with them the readings only the local access gives that the old
    # bridge reads late after a reload (the pace of gap (3a)).
    Gap(
        check="P10",
        owner="OA-ON (ON-3 finding B4)",
        why="the operating status of the local plant view has no object after a"
        " reload once it lost its enum",
        witness=(
            "OL",
            (
                "remove_open_web_api",
                "add_app",
                "outage_local",
                "reload",
                "reload",
                "remove_app",
                "reload",
                "reload",
            ),
        ),
        starts=frozenset({"L"}),
        pattern=r"^(reload|restart): no object \[('sensor\.\w+_(operating_status"
        r"|current_modulation|system_supply_temperature)'(, )?)+\]$",
        deep=True,
    ),
    # (3a) The same limit after an outage of the local access in OL: the
    # readings only it gives (0f no. 26) are read again one path per step,
    # so 7 min after its return they are still without a value (measured
    # ON-3: old bridge back after 13 min and gone again, ordered after 2 min
    # and shown throughout). The pace decides from run to run (ON-3: the
    # witness alone passed 4 of 4 times on 2026.12, in a run of several
    # examples it failed 3 of 3 times there and 1 of 3 times on 2026.5): not
    # strict.
    Gap(
        check="P1",
        owner="OA-T1d",
        why="limit of the old bridge: the readings only the local access gives"
        " come back late after its outage",
        witness=("OL", ("outage_local",)),
        starts=frozenset({"OL"}),
        steps=frozenset({"outage_local"}),
        pattern=r"^lost its value: sensor\.\w+_(current_modulation"
        r"|system_supply_temperature|pool_current_temperature)$",
        strict=False,
    ),
    # (3) The limit of the old bridge of ADDED_LOCAL_STALLS (owner OA-T1d,
    # tests/test_mode_harness.py, T19): a local access added to a plant of
    # the Open Web API (O -> OL) does not read the hot gas temperature before
    # the cloud changes to the app, so it has no value 7 min after the change.
    Gap(
        check="P1",
        owner="OA-T1d",
        why="limit of the old bridge: the local access added to O reads the"
        " hot gas temperature too late",
        witness=(
            "OL",
            (
                "restart",
                "remove_local",
                "outage_open_web_api",
                "add_local",
                "cloud_change_to_app",
            ),
        ),
        starts=frozenset({"OL"}),
        steps=frozenset({"cloud_change_to_app"}),
        pattern=r"^lost its value: sensor\.\w+_hot_gas_temperature_tr6$",
    ),
    # OA-11b settled the gaps of the clean-up of a removed local access (P1
    # and P10 after a reload or new start, P1 after a later cloud change,
    # INV-23): its statistics sensors and local single entities stay (BA-1),
    # a local single entity no source delivers any more is a stand-in at once.
    # P3 "new statistic" (AL: cloud_change_to_open_web_api, remove_app,
    # remove_open_web_api, add_app: a reading of the local plant view got a
    # state class once the app served it) holds since the documents of the
    # test plant carry type and unitOfMeasure (OA-T1d-S32).
    # ON-2 (P8: the local plant view keeps the schema of the app, plan 3.16,
    # 0f no. 22) settled the witness of the gap of P3 (AL:
    # cloud_change_to_open_web_api, XPASS since ON-2, RV-ON-2 round 1).
    # ON-2-T7 settled the gap of P3 at the same step (OA-T1d, "unit % -> None"
    # of the humidity of circuit 1 on 2026.12, taken for the pace of the old
    # test bridge): a product fault. The view of the app added the local
    # single entity before its reading was current, and Home Assistant asked
    # for its unit before the entity had its registry entry, so the unit
    # stored with the last reading was not found (local_only_sensor
    # _registry_row; OA-ON-2-S41/S42).
    # ON-2-T6 settled the gap of P1 at the same step (OA-T1d, pace of the old
    # test bridge: "lost its value" of the live average room temperature of
    # zone 1): its reading had expired and the trailing pass of local readings
    # (P71, at most LOCAL_PASS_SPACING) that withdraws it was due, but the old
    # bridge fires it only with its next step; the register of the step showed
    # the withdrawn value. ChaosHarness.observe runs a due pass before it takes
    # the register (due_local_pass, the clock stays), as on a running system.
    # OA-11b settled the gaps of the hand-over when the app joins after a long
    # run of the local plant view with reloads (OL, reload, off_open_web_api,
    # reload, remove_open_web_api, add_app): the local
    # single entities stay (8C-c, E16 rule 1/7, BA-3; the counts of the local
    # test plant come without a unit, as the plant sends them, and keep their
    # entity ID), and the sensors of the second circuits the app plant lacks
    # are stand-ins of the app's view at once (rule of existence).
    # OA-11b settled the gap of the same family through the cloud change back
    # to the app (deep[6] of MOD-04: L, add_app, reload, reload, remove_app,
    # add_open_web_api, reload, cloud_change_to_app; checked in the stage
    # deep): the local single entities stay.
    # OA-11a (rule of existence) settled the gaps of placeholders after a
    # reload or new start of the local plant view (P10 "no object", P1 "no
    # object: sensor." with recovers, RV-OA-MOD4 W-2) and the placeholders
    # of readings waiting for the app's reads when it joined (P1 at add_app): every
    # registered entity is an object at once (the witness of the first, the
    # sequence d8 of RV-OA-MOD4: L, then add_app, remove_app, reload, add_app,
    # cloud_change_to_open_web_api, remove_open_web_api, reload, restart,
    # remove_app, restart). How long its value takes after
    # a new start is checked by OA-11a-S06/S10 (the harness checks no values).
)


def known(
    start: str,
    step: str,
    end: str,
    check: str,
    found: list[str],
    *,
    deep: bool = False,
    present: frozenset[str] = frozenset(),
    back: frozenset[str] = frozenset(),
) -> str | None:
    """The packages that settle what a step fails today (None: a finding of
    no known gap): each finding is of a matrix row of one step (FOUND_TODAY,
    of the kinds of MATRIX_PATTERNS) or of a gap of MODEL_FOUND (one of
    long sequences, Gap.deep, only if ``deep``; ``present``: the kinds of
    access present before the step, Gap.absent; ``back``: the entities back
    in the step, Gap.back)."""
    covers = [
        known_cover(
            start, step, end, check, text, deep=deep, present=present, back=back
        )
        for text in found
    ]
    if not covers or any(cover is None for cover in covers):
        return None
    return "+".join(sorted({cover[0] for cover in covers if cover is not None}))


def known_cover(
    start: str,
    step: str,
    end: str,
    check: str,
    text: str,
    *,
    deep: bool = False,
    present: frozenset[str] = frozenset(),
    back: frozenset[str] = frozenset(),
) -> tuple[str, Gap | None] | None:
    """The owner of the known gap of one finding and the gap of MODEL_FOUND
    (None for a gap of the matrix); None: no known gap. A gap of long
    sequences (Gap.deep) counts only in the stages deep and chaos
    (``deep``)."""
    matrix = MATRIX_FOUND.get((start, step), {})
    pattern = MATRIX_PATTERN_OF.get((start, step), {}).get(check)
    if check in matrix and pattern is not None and re.search(pattern, text):
        return matrix[check], None
    for gap in MODEL_FOUND:
        if (deep or not gap.deep) and gap.covers(
            start, step, end, check, [text], present, back
        ):
            return gap.owner, gap
    return None


MATRIX_FOUND: Final = _matrix_found()
MATRIX_PATTERN_OF: Final = _matrix_patterns()


# ------------------------------------------------------------ servers
@dataclass(slots=True)
class OutageLocal(LocalServer):
    """The local interface of the harness that can fail: while ``down`` a
    probe raises a connection failure and every read answers as the real
    client does when the connection is refused."""

    down: bool = False

    async def probe(
        self, context: Any, token: Any, binding: Any, *, is_current: Any, budget: Any
    ) -> Any:
        if self.down:
            self.probes.append(context)
            raise LocalTransportError(TransportFailure.CONNECT)
        return await LocalServer.probe(
            self, context, token, binding, is_current=is_current, budget=budget
        )

    def client(self, clock: SteadyClock) -> type:
        server = self
        base = ReadClient.counting(self.reads, clock.monotonic)

        async def read(client: Any, request: Any, **options: Any) -> Any:
            if server.down:
                server.reads.append(request)
                return ReadResult(
                    request, ReadState.ACCESS_ERROR, problem=TransportFailure.CONNECT
                )
            return await base.read(client, request, **options)

        return type("OutageReadClient", (base,), {"read": read})


# The logger of the integration: the harness stamps its records with the
# test time (outage_line).
INTEGRATION_LOGGER: Final = "custom_components.bosch_buderus_heating"
# #60: the outage line comes once an outage lasted this long (the read plan of
# the app cloud, whose coordinator logs it).
OUTAGE_ERROR_AFTER: Final = APP_READ_PLAN.outage_error_after.total_seconds()


class RecordTimes(logging.Handler):
    """Stamps each record of the integration with the test time it was
    logged at (``test_time``): P7 tells an outage line before
    outage_error_after from one after it (outage_line)."""

    def __init__(self, clock: SteadyClock) -> None:
        super().__init__()
        self.clock = clock

    def emit(self, record: logging.LogRecord) -> None:
        record.test_time = self.clock.monotonic()


class ChaosHarness(ModeHarness):
    """The mode harness with outages of its servers and the evidence of one
    step of any kind (``observe``)."""

    # A new start settles on the old bridge as every other part of a step:
    # ordered, it read every path of the local plant within seconds while the
    # live entry before and the hour after read about one path per step, and
    # the sequences then judged the end of the slow reads against the start
    # of a fast one (OA-T1d-N6: derived rows added by a reload, the readings
    # the app plant lacks after add_app; ModeHarness.change keeps it ordered).
    ordered_settle: ClassVar[bool] = False

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.local = OutageLocal()
        # Monotonic test time when the action of the last step ended (a
        # reload or new start: settled, ModeHarness.settle).
        self.acted_at = 0.0
        # Monotonic test time when the last outage began.
        self.outage_began = 0.0
        self._stamps = RecordTimes(self.clock)
        # ON-2-T7: entities a due pass of local readings withdrew a current
        # reading from (due_local_pass), for the next check of P1.
        self.withdrawn: list[str] = []

    async def __aenter__(self) -> ChaosHarness:
        logging.getLogger(INTEGRATION_LOGGER).addHandler(self._stamps)
        await super().__aenter__()
        return self

    async def __aexit__(self, *exc: object) -> None:
        try:
            await super().__aexit__(*exc)
        finally:
            logging.getLogger(INTEGRATION_LOGGER).removeHandler(self._stamps)

    async def recovered(self, inherited: set[str], until: float) -> list[str]:
        """Let the entry run until no entity is a placeholder but those of
        ``inherited``, at most until the monotonic test time ``until``;
        returns the placeholders still left (empty: recovered)."""
        while True:
            left = sorted(set(_placeholders(self.register())) - inherited)
            if not left or self.clock.monotonic() >= until:
                return left
            await self.advance(WINDOW_STEP, step=WINDOW_STEP)

    def outage(self, server: str, down: bool) -> None:
        """Let a server fail (down) or answer again."""
        if server == "app":
            assert self.app is not None
            self.app.bulk_error = ServiceUnavailable(503) if down else None
        elif server == "local":
            assert isinstance(self.local, OutageLocal)
            self.local.down = down
        else:
            self.simulator.status_next = [503] * 100_000 if down else []

    async def due_local_pass(self) -> None:
        """P71: a trailing update pass of local readings runs at most
        LOCAL_PASS_SPACING after the publication it follows; the bridge fires
        its timer only with its next step. Before the register of a step is
        taken, a due pass runs now, as on a running system: else the register
        shows a state the integration already withdrew (ON-2-T6, deep[4] of
        MOD-04: a local single entity whose reading had gone still showed it,
        and the next step counted its stand-in as a lost value). The clock
        stays: the reads of the bridge keep their times.

        Such a pass runs between two steps, so no step judges what it writes
        (ON-2-T7, RV-ON-2 round 7 W-1): it may only write what the entities
        already report. An entity it makes unavailable that showed a value
        and whose object still reported a current reading (available) before
        it is noted in ``withdrawn``; the machine fails the next check of
        P1 with it (HaChaos.verify)."""
        views = [view for view in self._views() if _pass_due(view)]
        if not views:
            return
        current = self._current_objects()
        for view in views:
            _fire_due_pass(view._local_passes)
        await self.quiesce()
        self.withdrawn.extend(
            entity_id
            for entity_id in sorted(current)
            if self._state_of(entity_id) == STATE_UNAVAILABLE
        )

    def take_withdrawn(self) -> list[str]:
        """The entities a due pass withdrew a current reading from since the
        last call (due_local_pass)."""
        found, self.withdrawn = self.withdrawn, []
        return found

    def _current_objects(self) -> set[str]:
        """The entities of the entry that show a value and whose object
        reports a current reading (available)."""
        assert self.entry is not None
        found: set[str] = set()
        for platform in entity_platform.async_get_platforms(self.hass, DOMAIN):
            entry = platform.config_entry
            if entry is None or entry.entry_id != self.entry.entry_id:
                continue
            for entity_id, entity in platform.entities.items():
                state = self._state_of(entity_id)
                if state not in (None, STATE_UNAVAILABLE, STATE_UNKNOWN) and (
                    entity.available
                ):
                    found.add(entity_id)
        return found

    def _state_of(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return None if state is None else state.state

    def _views(self) -> list[Any]:
        """The coordinators the entry shows: of each binding and of each
        plant shown from its local readings alone."""
        assert self.entry is not None
        runtime = self.entry.runtime_data.connections
        views = [runtime.display_data(key) for key in runtime.snapshot.bindings]
        return [*views, *runtime.target_views().values()]

    async def observe(
        self,
        action: Callable[[], Awaitable[None]],
        *,
        caplog: Any,
        write: bool = True,
        window: float = WINDOW_SECONDS,
    ) -> TransitionEvidence:
        """Run one step (``action``) and gather its evidence as
        ModeHarness.change does for a change: the register before and after,
        the requests per server from the step on (less IN_FLIGHT_GRACE), the
        counters, the log since the step, the channels of P8 and, with
        ``write``, a service call on a control of the start and of the end
        (P9)."""
        start = self.current_mode()
        first = len(caplog.records)
        await self.due_local_pass()
        read = len(self.local.reads)
        before = self.register()
        start_control = self.control_write() if write else None
        samples, stop = self._sampling(before)
        refreshed = len(self.refreshes)
        try:
            await action()
            self.acted_at = self.clock.monotonic()
            await self.quiesce()
            await self.advance(IN_FLIGHT_GRACE, step=IN_FLIGHT_GRACE)
            mark = self.counts()
            await self.advance(SETTLE_SECONDS - IN_FLIGHT_GRACE, step=60)
            await self.advance(window, step=WINDOW_STEP)
            window = self.counts() - mark
            evidence = self._evidence(
                before, self.register(), window, samples, caplog, first
            )
            # As ModeHarness.change (ON-2, 0f no. 26): the paths the test
            # clouds of the end offer and those the local access first read
            # in the step; P1 takes the cloud entity of a reading only the
            # local access has, made once it read the path, as a row of the
            # slow local reads (local_gap), and its loss without the local
            # access as no lost value only for a path no cloud offers
            # (ON-2-T6; without them every value of the local access passed).
            evidence.cloud_paths = self.cloud_paths()
            evidence.gap_reads = _paths(self.local.reads[read:]) - _paths(
                self.local.reads[:read]
            )
        finally:
            stop()
        evidence.app_refreshes = len(self.refreshes) - refreshed
        evidence.app_has_other_bindings = self._app_serves_more()
        evidence.start = start
        evidence.unavailable = frozenset(self._unavailable)
        if write:
            controls = [start_control, self.control_write()]
            calls = {item[0]: item for item in controls if item is not None}
            evidence.write_targets = tuple(calls)
            writes: dict[str, str | None] = {}
            errors: dict[str, str] = {}
            for call in calls.values():
                server, error = await self.write(*call)
                writes[call[0]] = server
                if error is not None:
                    errors[call[0]] = error
            evidence.writes, evidence.write_errors = writes, errors
        return evidence


# ------------------------------------------------------- loop and thread
class LoopRunner:
    """Run coroutines of the machine (its thread) on Home Assistant's loop."""

    def __init__(
        self, loop: asyncio.AbstractEventLoop, limit: float | None = None
    ) -> None:
        self.loop = loop
        self.stop = threading.Event()
        self.limit = STEP_LIMITS[active_profile()] if limit is None else limit

    def run(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
        if self.stop.is_set():
            raise MachineStopped("the test ended: no further step")
        future = asyncio.run_coroutine_threadsafe(factory(), self.loop)
        try:
            return future.result(timeout=self.limit)
        except TimeoutError:
            future.cancel()
            raise AssertionError(
                f"{MODEL_ID}: a step did not end within {self.limit:g} s"
            ) from None


class MachineStopped(BaseException):
    """The test ended while the machine ran (time limit): stop at once."""


async def run_in_thread(runner: LoopRunner, run: Callable[[], None]) -> None:
    """Run the (synchronous) state machine in a thread of its own while the
    loop goes on; the outcome comes back to the test. When the test ends
    first (its time limit), the machine takes no further step and the
    thread ends before the test does."""
    loop = runner.loop
    finished: asyncio.Future[None] = loop.create_future()
    ended = asyncio.Event()

    def settle(outcome: Callable[..., None], *args: Any) -> None:
        if not finished.done():
            outcome(*args)

    def work() -> None:
        try:
            run()
        except BaseException as error:
            loop.call_soon_threadsafe(settle, finished.set_exception, error)
        else:
            loop.call_soon_threadsafe(settle, finished.set_result, None)
        finally:
            loop.call_soon_threadsafe(ended.set)

    thread = threading.Thread(target=work, name="mod-04-machine", daemon=True)
    thread.start()
    try:
        await finished
    finally:
        runner.stop.set()
        await ended.wait()
        thread.join()


# ------------------------------------------------------------ evidence
def _pass_due(view: Any) -> bool:
    """Whether the trailing update pass of local readings of a view is due
    (P71, ``LocalPassPacer.waiting``)."""
    pacer = getattr(view, "_local_passes", None)
    return getattr(pacer, "waiting", False) is True


def _fire_due_pass(pacer: Any) -> None:
    """The due trailing pass of a pacer (LocalPassPacer) now, not at its
    timer: the timer is cancelled and the pass runs with the gathered paths."""
    cancel = pacer._timer
    pacer._timer = None
    cancel()
    pacer._due()


def _strip(register: Register | None, entity_ids: set[str]) -> Register | None:
    if register is None:
        return None
    return Register(
        {
            key: row
            for key, row in register.entities.items()
            if row["entity_id"] not in entity_ids
        },
        {key: row for key, row in register.states.items() if key not in entity_ids},
        register.devices,
        {key: path for key, path in register.paths.items() if key not in entity_ids},
        {key: kind for key, kind in register.sources.items() if key not in entity_ids},
    )


def _late(register: Register | None, before: Register) -> set[str]:
    """The entities of SLOW_LOCAL_ROWS in a register that ``before`` lacks."""
    if register is None:
        return set()
    return {
        row["entity_id"]
        for key, row in register.entities.items()
        if key[1].endswith(SLOW_LOCAL_ROWS) and key not in before.entities
    }


def judged(
    evidence: TransitionEvidence, *, rejudge: bool = False
) -> TransitionEvidence:
    """The evidence of one step as the model judges it:

    - an entity without an object before the step (a gap of an earlier step,
      judged there, or of the start: ``begin``) is left out, so the gap is
      not found again at every later step (``rejudge``: judged again, the
      final hour with the app cloud);
    - with a local access at the end, the rows the slow local reads add one
      by one (``local_scan`` of the mode harness, SLOW_LOCAL_ROWS among
      them) are left out of the register after the step,
      as P10a leaves them out (the strict xfail OA-T1c-S25 keeps that gap
      open: OA-11), and those of SLOW_LOCAL_ROWS a reload or new start
      reads at once out of its register;
    - the model's own log noise (MODEL_NOISE) is no traceback of the step.
    """
    inherited = set() if rejudge else set(_placeholders(evidence.before))
    after = evidence.after
    late: set[str] = set()
    if "L" in evidence.mode:
        added = set(after.entities.keys() - evidence.before.entities.keys())
        scan = {
            after.entities[key]["entity_id"] for key in added if local_scan(key, added)
        }
        after = _strip(after, scan) or after
        # A reload or new start reads them at once (as P10a leaves out).
        late = _late(evidence.reloaded, evidence.after) | _late(
            evidence.restarted, evidence.after
        )
    stripped = _strip(after, inherited)
    assert stripped is not None
    return replace(
        evidence,
        before=_strip(evidence.before, inherited) or evidence.before,
        after=stripped,
        reloaded=_strip(evidence.reloaded, inherited | late),
        restarted=_strip(evidence.restarted, inherited | late),
        tracebacks=tuple(
            text
            for text in evidence.tracebacks
            if not any(re.search(pattern, text) for pattern in MODEL_NOISE)
        ),
    )


def outage_line(
    evidence: TransitionEvidence, allowed: int, earliest: float | None = None
) -> tuple[TransitionEvidence, int]:
    """The evidence of a phase of an outage less the outage line of #60
    (OUTAGE_ERROR) while the outage still has one (``allowed``), and how
    many are left for its other phase: a second line stays in the warnings
    (a finding of P7), and so does a line logged before ``earliest`` (test
    time: the start of the outage plus outage_error_after; a line before it
    is premature, RV-OA-5a-N3 round 2 item 3)."""
    kept: list[str] = []
    times = evidence.warning_times or (None,) * len(evidence.warnings)
    for text, logged in zip(evidence.warnings, times, strict=True):
        if allowed and re.search(OUTAGE_ERROR, text):
            if earliest is None or (logged is not None and logged >= earliest):
                allowed -= 1
                continue
            text = f"{text} (premature: at {logged}, not before {earliest:g})"
        kept.append(text)
    return replace(evidence, warnings=tuple(kept), warning_times=()), allowed


# ------------------------------------------------------------- the model
@dataclass(slots=True)
class Setup:
    """The test's Home Assistant for the examples of one run."""

    hass: Any
    hass_storage: dict[str, Any]
    tmp_path: Any
    caplog: Any
    stored: dict[str, Any] = field(default_factory=dict)


class HaChaos(ModelMachine):
    """MOD-04: random steps, reloads, new starts and outages in the mode
    harness; P1-P11 after every step (module docstring)."""

    model_id = MODEL_ID
    claims: ClassVar[dict[str, str]] = {
        **{name: f"check {name} of plan 8.5 after every step" for name in CHECKS},
        "register": "a step from a register with entities (nothing to check)",
        "mode": "the mode after a step is the one of the step table",
    }
    seed: ClassVar[int] = 0
    # The start mode of every example (None: drawn per seed and choice).
    start_mode: ClassVar[str | None] = None
    # The stage of the examples (module docstring; None: chaos in the
    # profile chaos, else ci).
    stage: ClassVar[str | None] = None
    examples: ClassVar[int] = 0
    setup: ClassVar[Setup | None] = None
    runner: ClassVar[LoopRunner | None] = None
    # Every (start mode, step, check) a known gap let pass, per class.
    known_hits: ClassVar[set[tuple[str, str, str]]] = set()

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        cls.known_hits = set()

    def __init__(self) -> None:
        super().__init__()
        self.harness: ChaosHarness | None = None
        self.index = 0
        self.number = 0
        # replay of a witness: the gap taken as known at no step, and
        # whether a step failed by it.
        self.open_gap: Gap | None = None
        self.gap_hit = False
        # The step (1-based) that failed by the open gap.
        self.gap_at = 0
        self.reported = False
        # A check of this example failed (no final hour then).
        self.failed = False
        # Monotonic test time at the start of the current step.
        self.step_started = 0.0
        # The last real object of every entity seen in a step (its state as
        # the register holds it): a reading back late in the final hour is
        # judged against it (``with_last_objects``).
        self.last_objects: dict[str, Any] = {}
        # The kinds of access present before the current step (Gap.absent).
        self.present: frozenset[str] = frozenset()

    # ---------------------------------------------------------- helpers
    def _run(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
        assert self.runner is not None
        return self.runner.run(factory)

    @property
    def _setup(self) -> Setup:
        assert self.setup is not None
        return self.setup

    @property
    def deep(self) -> bool:
        """The gaps of long sequences hold (Gap.deep): stages deep and chaos."""
        stage = self.stage or (CHAOS_STAGE if active_profile() == "chaos" else CI_STAGE)
        return stage != CI_STAGE

    @initialize(choice=st.integers(0, 2**16 - 1))
    def start(self, choice: int) -> None:
        """The entry starts in the mode of the example (``start_mode``) or
        in one of its own per seed and choice."""
        self.begin(self.start_mode or pick(list(MODES), self.seed, -1, choice))

    @rule(choice=st.integers(0, 2**16 - 1))
    def act(self, choice: int) -> None:
        """One step among those the state offers."""
        self.do(pick(self.offered_now(), self.seed, self.index, choice))

    def offered_now(self) -> list[str]:
        """The steps the entry's state offers now."""
        assert self.harness is not None
        return offered(accesses(self.harness))

    def begin(self, mode: str) -> None:
        """Set up the entry of an example in a mode (a ChaosHarness in the
        test's Home Assistant, the example's own directory) and let it run
        five minutes."""
        setup = self._setup
        type(self).examples += 1
        self.number = type(self).examples
        path = setup.tmp_path / f"example-{self.number}"
        path.mkdir()
        harness = ChaosHarness(
            setup.hass, mode, hass_storage=setup.hass_storage, tmp_path=path
        )

        async def enter() -> None:
            await harness.__aenter__()
            await harness.advance(300, step=60)

        self.harness = harness
        self._run(enter)
        self.step(f"start in {mode}")
        _note(f"start in {mode}")
        # The start itself: every switched-on entity a real object (P1).
        missing = _placeholders(harness.register())
        self.check("P1", not missing, f"start in {mode}: no object {missing[:5]}")

    def do(self, step: str) -> None:
        """One named step with its checks (``replay`` runs a sequence)."""
        harness = self.harness
        assert harness is not None
        state = accesses(harness)
        if step not in offered(state):
            raise ValueError(f"{step} is not offered in {state}")
        self.index += 1
        self.step_started = harness.clock.monotonic()
        self.present = state.present
        self.step(f"{state.mode}: {step}")
        _note(f"{state.mode}: {step}")
        if step in RESTARTS:
            self._restart(state, step)
        elif step.startswith("outage_"):
            self._outage(state, step, step.removeprefix("outage_"))
        else:
            self._change(state, step)

    def replay(
        self, start: str, steps: tuple[str, ...], *, open_gap: Gap | None = None
    ) -> None:
        """Run a named sequence (a counterexample, the witness of a known gap)
        with the checks of every step, then end the example; ``open_gap`` is
        taken as known at no step: a finding it covers fails the step and
        sets ``gap_hit`` and ``gap_at`` (a witness must fail by its gap at
        its step)."""
        self.open_gap, self.gap_hit, self.gap_at = open_gap, False, 0
        try:
            self.begin(start)
            for step in steps:
                self.do(step)
        finally:
            self.teardown()

    def teardown(self) -> None:
        harness = self.harness
        if harness is None or self.runner is None or self.runner.stop.is_set():
            self.harness = None
            return
        try:
            if not self.failed:
                self._final_hour(harness)
        finally:
            self.harness = None
            self._leave(harness)

    def _final_hour(self, harness: ChaosHarness) -> None:
        """RV-OA-MOD4 W-5: an hour of the end state after the last step with
        P1-P8 (what comes 7-60 minutes after a step: the slow local reads,
        the readings after a new start, the hourly recordings, the main
        interval of P6). With the app cloud at the end every entity is a
        real object but the named gaps (K-3: a placeholder let pass at an
        earlier step is judged here again)."""
        mode = harness.current_mode()
        self.present = accesses(harness).present
        self.step(f"{mode}: {FINAL_STEP}")
        _note(f"{mode}: {FINAL_STEP}")
        self.step_started = harness.clock.monotonic()

        async def nothing() -> None:
            return None

        evidence = self._run(
            lambda: harness.observe(
                nothing,
                caplog=self._setup.caplog,
                write=False,
                window=FINAL_SECONDS,
            )
        )
        self.verify(
            mode,
            FINAL_STEP,
            evidence,
            Named(),
            FINAL_CHECKS,
            rejudge="A" in mode,
        )

    def with_last_objects(self, before: Register, after: Register) -> Register:
        """The register before a step (or the final hour) with each entity
        that is a placeholder there but a real object after it (back, e.g.
        the app's entities after remove_app and add_app, or late after a new
        start of the local plant view) as its last real object before: so
        P2 and P3 judge it against what it was, not against the placeholder
        (left out as inherited, a loss of its unit or state class would go
        unseen; the witness of a gap at a last step would depend on when the
        reading comes back). RV-OA-MOD4 K-3, R2-1."""
        late = set(_placeholders(before)) - set(_placeholders(after))
        states = dict(before.states)
        for entity_id in late & self.last_objects.keys():
            states[entity_id] = self.last_objects[entity_id]
        return replace(before, states=states)

    def _remember(self, evidence: TransitionEvidence) -> None:
        """Note the real objects of the registers of a step."""
        for register in (
            evidence.before,
            evidence.reloaded,
            evidence.restarted,
            evidence.after,
        ):
            if register is None:
                continue
            for entity_id, state in register.states.items():
                if not state["restored"]:
                    self.last_objects[entity_id] = state

    def _leave(self, harness: ChaosHarness) -> None:
        setup = self._setup

        async def leave() -> None:
            try:
                await harness.__aexit__(None, None, None)
            finally:
                assert harness.entry is not None
                await setup.hass.config_entries.async_remove(harness.entry.entry_id)
                await setup.hass.async_block_till_done()
                # The next example starts as a new installation: the stored
                # files of the test, no rows of removed entities (restored,
                # they took the IDs of the removed rows, and the index of the
                # entity registry lost rows: KeyError on the next removal).
                er.async_get(setup.hass).deleted_entities.clear()
                setup.hass_storage.clear()
                setup.hass_storage.update(setup.stored)
                # Nor what Home Assistant keeps for the Open Web API (ON-3):
                # its request gate runs on the clock of the example that
                # built it (a later example's waits for the burst bucket
                # never ended: the Open Web API answered nothing, its
                # controls stayed unavailable, P9), its pauses and the paths
                # it refused belong to that installation.
                for key in _INSTALLATION_DATA:
                    setup.hass.data.pop(key, None)

        self._run(leave)

    # ------------------------------------------------------------ steps
    def _change(self, state: Accesses, step: str) -> None:
        harness = self.harness
        assert harness is not None
        end = step_end(state, step)
        evidence = self._run(
            lambda: harness.observe(
                lambda: harness.run_step(step), caplog=self._setup.caplog
            )
        )
        self.check(
            "mode",
            evidence.mode == end,
            f"{evidence.mode} after {step}, expected {end}",
        )
        self.verify(
            state.mode, step, evidence, named_of(state.mode, step), CHANGE_CHECKS
        )

    def _restart(self, state: Accesses, half: str) -> None:
        harness = self.harness
        assert harness is not None
        registers: dict[str, Any] = {}
        first: list[int] = []

        async def again() -> None:
            first.append(len(harness.local.reads))
            (
                registers["reloaded"],
                registers["restarted"],
            ) = await harness.reload_and_restart((half,))

        evidence = self._run(lambda: harness.observe(again, caplog=self._setup.caplog))
        self.check("mode", evidence.mode == state.mode, f"{evidence.mode} after {half}")
        # P1-P9 and P11 over the step (a new start may add the rows of the
        # slow local reads at once: P10a judges added rows), P10 and P10a of
        # the half against the register before it.
        self.verify(state.mode, half, evidence, Named(grows=True), CHANGE_CHECKS)
        # The paths first read after the new start (as ModeHarness.change):
        # P10a excuses the rows that follow them.
        reads = harness.local.reads
        kept = replace(
            evidence,
            after=evidence.before,
            reloaded=registers["reloaded"],
            restarted=registers["restarted"],
            read_later=_paths(reads[first[0] :]) - _paths(reads[: first[0]]),
        )
        self.verify(state.mode, half, kept, Named(), RESTART_CHECKS, half=half)

    def _outage(self, state: Accesses, step: str, server: str) -> None:
        harness = self.harness
        assert harness is not None
        caplog = self._setup.caplog

        async def fail() -> None:
            harness.outage_began = harness.clock.monotonic()
            harness.outage(server, True)
            await harness.advance(OUTAGE_SECONDS, step=WINDOW_STEP)

        named = Named(warnings=OUTAGE_WARNINGS[server])
        down = self._run(lambda: harness.observe(fail, caplog=caplog, write=False))
        down_named = named
        if server == "local":
            # While the local access is down a reading only it gives has no
            # source (a stand-in, plan 3.16; OL: the gap fill of 0f no. 26
            # ends with the validity of its last reading); it is back at the
            # return, which CHANGE_CHECKS judge (ON-3).
            down_named = replace(
                named,
                lost=tuple(
                    (entity_id, "no source while the local access is down")
                    for entity_id in lost_values(down)
                    if _only_local(down, entity_id)
                ),
            )
        earliest = harness.outage_began + OUTAGE_ERROR_AFTER
        down, left = outage_line(down, 1, earliest)
        self.verify(state.mode, f"{step} (down)", down, down_named, DOWN_CHECKS)

        async def back() -> None:
            harness.outage(server, False)

        returned = self._run(lambda: harness.observe(back, caplog=caplog))
        evidence = replace(returned, before=down.before, start=state.mode)
        evidence, _left = outage_line(evidence, left, earliest)
        self.check("mode", evidence.mode == state.mode, f"{evidence.mode} after {step}")
        self.verify(state.mode, step, evidence, named, CHANGE_CHECKS)

    # ----------------------------------------------------------- checks
    def check(self, invariant: str, condition: bool, detail: Any = "") -> None:
        """ModelMachine.check; the first failure of an example goes to stderr
        at once (with the seed and every step so far): the shrinking that
        follows may end at the test's time limit, the failure stays."""
        try:
            super().check(invariant, condition, detail)
        except InvariantBroken as error:
            self.failed = True
            if not self.reported:
                self.reported = True
                print(f"{MODEL_ID} seed {self.seed}: {error}", file=sys.stderr)
            raise

    def verify(
        self,
        start: str,
        step: str,
        evidence: TransitionEvidence,
        named: Named,
        checks: tuple[str, ...],
        *,
        half: str | None = None,
        rejudge: bool = False,
    ) -> None:
        """The checks of a step; a check the step fails today by a named gap
        (``known``) is noted, every other failing check fails here. A gap
        that ``recovers`` holds only while the placeholders of the step
        become real objects within RECOVER_SECONDS after it (the entry runs
        on until then); ``rejudge``: placeholders of earlier steps are
        judged again. An entity that is a placeholder before a step and a
        real object after it (back) is judged against its last real object
        (``with_last_objects``; not in a half of a reload or new start: P10
        judges what that half left, placeholders before it are inherited).
        A due pass of local readings the step began with may not have
        withdrawn a current reading (ChaosHarness.due_local_pass, P1)."""
        if self.harness is not None:
            withdrawn = self.harness.take_withdrawn()
            self.check(
                "P1",
                not withdrawn,
                f"before {start}: {step}: a due pass of local readings withdrew "
                f"a current reading: {withdrawn[:5]}",
            )
        back: frozenset[str] = frozenset()
        if half is None:
            back = frozenset(
                set(_placeholders(evidence.before)) - set(_placeholders(evidence.after))
            )
            # A copy: the caller's evidence stays as it was (the halves of a
            # reload or new start and the return of an outage judge the
            # register before the step again).
            evidence = replace(
                evidence,
                before=self.with_last_objects(evidence.before, evidence.after),
            )
        self._remember(evidence)
        failed = transition_failures(judged(evidence, rejudge=rejudge), named, checks)
        if half is not None:
            failed = {
                name: kept
                for name, texts in failed.items()
                if (kept := [text for text in texts if text.startswith(f"{half}:")])
            }
        gap = self.open_gap
        for name in (*checks, "register"):
            found = failed.get(name, [])
            left_open: list[str] = []
            owners: set[str] = set()
            recovering = opened = False
            for text in found:
                if gap is not None and gap.covers(
                    start, step, evidence.mode, name, [text], self.present, back
                ):
                    left_open.append(text)
                    opened, recovering = True, recovering or gap.recovers
                    continue
                cover = known_cover(
                    start,
                    step,
                    evidence.mode,
                    name,
                    text,
                    deep=self.deep,
                    present=self.present,
                    back=back,
                )
                if cover is None:
                    left_open.append(text)
                    continue
                owners.add(cover[0])
                recovering = recovering or bool(cover[1] and cover[1].recovers)
            if recovering:
                left = self._recovered(evidence)
                self.check(
                    name,
                    not left,
                    f"after {start}: {step}: {found[:5]}; still without an "
                    f"object {RECOVER_SECONDS:g} s after the step: {left[:5]}",
                )
            if opened:
                self.gap_hit, self.gap_at = True, self.index
            if found and not left_open:
                type(self).known_hits.add((start, step, name))
                _note(f"known ({'+'.join(sorted(owners))}): {start}: {step} {name}")
                continue
            self.check(name, not left_open, f"after {start}: {step}: {left_open[:5]}")

    def _recovered(self, evidence: TransitionEvidence) -> list[str]:
        """The placeholders the step left that are still placeholders
        RECOVER_SECONDS after it (after its action: a reload or new start
        once settled; the entry runs on until they are real objects or the
        time is over)."""
        harness = self.harness
        assert harness is not None
        inherited = set(_placeholders(evidence.before))
        until = harness.acted_at + RECOVER_SECONDS
        return self._run(lambda: harness.recovered(inherited, until))


def _rows() -> dict[tuple[str, str], Named]:
    return {
        (row.start, row.steps[0]): row.named
        for row in transition_table() + transition_variants()
        if len(row.steps) == 1
    }


ROWS: Final = _rows()


def named_of(start: str, step: str) -> Named:
    """The named exceptions of a step: those of the row of the transition
    table with this one step from this mode (plan 8.5), else a step that
    switches an access on may add entities like one that adds it."""
    return ROWS.get((start, step), Named(grows=step.startswith(("add_", "on_"))))


def _note(text: str) -> None:
    """A note for the report of a failing example (none outside a run of
    hypothesis, as in ``HaChaos.replay``)."""
    with contextlib.suppress(InvalidArgument):
        note(text)


def example_machine(number: int, stage: str = CI_STAGE) -> type[HaChaos]:
    """The machine of the example ``number`` of the stage ci or deep (its
    own seed, its start mode from CI_STARTS or DEEP_STARTS)."""
    seed, starts = (
        (DEEP_SEED, DEEP_STARTS) if stage == DEEP_STAGE else (CI_SEED, CI_STARTS)
    )
    return type(
        f"HaChaos{stage.capitalize()}Example{number}",
        (HaChaos,),
        {
            "seed": seed + number,
            "start_mode": starts[number % len(starts)],
            "stage": stage,
        },
    )
