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
step runs on Home Assistant's loop (``LoopRunner``). Profile "ci" (every
suite): the 8 examples of 12 steps run as 16 tests of one example of 6
steps, each with a fixed seed (TL-20); the seed and the drawn choice pick
the step among those the state allows (``pick``), so the first example of
each seed differs from the others.
Profile "chaos" (BBH_HYPOTHESIS_PROFILE=chaos, marker chaos, G-E2E): one
test with BBH_CHAOS_EXAMPLES random examples (framework.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import re
import sys
import threading
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Final, TypeVar
from unittest import mock

from homeassistant.helpers import entity_registry as er
from hypothesis import note
from hypothesis import strategies as st
from hypothesis.errors import InvalidArgument
from hypothesis.stateful import initialize, rule

from custom_components.bosch_buderus_heating import managed_local
from custom_components.bosch_buderus_heating.local_budget import (
    BUDGET_KEY,
    local_budget_manager,
)
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.local_transport import (
    LocalTransportError,
    TransportFailure,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.recordings import (
    manager as recordings_manager,
)
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.local_answers import ReadClient
from tests.helpers.mode_harness import (
    APP_KIND,
    CHECKS,
    IN_FLIGHT_GRACE,
    LOCAL_KIND,
    MODES,
    SETTLE_SECONDS,
    STEPS,
    WEB_KIND,
    LocalServer,
    ModeHarness,
    Named,
    Register,
    TransitionEvidence,
    _placeholders,
    local_scan,
    transition_failures,
    transition_table,
    transition_variants,
)
from tests.models.framework import InvariantBroken, ModelMachine

T = TypeVar("T")

MODEL_ID: Final = "MOD-04"
# Time the state after a step is watched (after the settle of the harness):
# the steps follow each other, so the run as a whole watches far longer.
WINDOW_SECONDS: Final = 300.0
WINDOW_STEP: Final = 60.0
OUTAGE_SECONDS: Final = 900.0
# Real seconds a single step may take on the loop before the machine
# reports it as hanging (the Patience limits of the harness end earlier).
STEP_LIMIT: Final = 90.0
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
    "open_web_api": (),
}
# The seed of the ci examples (one test per example, plan 8.4: 8 x 12).
CI_SEED: Final = 4_040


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


@dataclass(frozen=True, slots=True)
class Gap:
    """A check this model finds failing today beyond the matrix of OA-T1c:
    for a step from one of ``starts`` (None: any mode) among ``steps``
    (None: any step) ending in one of ``ends`` (None: any mode), every
    finding of ``check`` matching ``pattern``. ``witness`` is a start mode
    and a sequence one of whose steps fails the check by this gap today
    (findings it covers, ``HaChaos.replay``): it runs as a strict
    xfail naming ``owner`` (tests/models/test_ha_chaos.py)."""

    check: str
    owner: str
    why: str
    witness: tuple[str, tuple[str, ...]]
    starts: frozenset[str] | None = None
    steps: frozenset[str] | None = None
    ends: frozenset[str] | None = None
    pattern: str = ""

    def covers(
        self, start: str, step: str, end: str, check: str, found: list[str]
    ) -> bool:
        return (
            check == self.check
            and (self.starts is None or start in self.starts)
            and (self.steps is None or step.removesuffix(" (down)") in self.steps)
            and (self.ends is None or end in self.ends)
            and all(re.search(self.pattern, text) for text in found)
        )


_O_MODES: Final = frozenset({"O", "OL"})
# Checks this model finds today beyond the matrix, with the package that
# settles each (the source of the Open Web API stays dark until OA-ON; the
# identity freeze, the rule of existence and the unit rule are OA-11a; the
# clean-up of the sensors of a removed access is OA-11b).
MODEL_FOUND: Final[tuple[Gap, ...]] = (
    Gap(
        "register",
        "OA-ON",
        "O has no entity and OL only the slow local ones: nothing to compare",
        ("O", ("reload",)),
        starts=_O_MODES,
    ),
    Gap(
        "P9",
        "OA-ON",
        "no control writes through the dark source of the Open Web API",
        ("OL", ("restart",)),
        ends=_O_MODES,
        pattern=r"^no service call checked for open_web_api$",
    ),
    Gap(
        "P1",
        "OA-ON",
        "in O and OL the plant's entities stay placeholders: the dark source "
        "publishes nothing",
        ("L", ("add_open_web_api", "remove_local")),
        ends=_O_MODES,
        pattern=r"^no object: ",
    ),
    *(
        Gap(
            "P10",
            "OA-ON",
            "after a reload or new start in OL the plant's entities stay "
            "placeholders: the dark source publishes nothing",
            ("L", ("add_open_web_api", half)),
            starts=frozenset({"OL"}),
            steps=frozenset({half}),
            pattern=r"^(reload|restart): no object ",
        )
        for half in RESTARTS
    ),
    *(
        Gap(
            check,
            "OA-11b",
            "the statistics sensors and local single entities of a removed "
            "local access stay until a reload or new start removes them "
            "(INV-23)",
            ("AL", ("remove_local", half)),
            starts=frozenset({"A"}),
            steps=frozenset({half}),
            pattern=r"local_(data_points|signals)_|:local_only:",
        )
        for check in ("P1", "P10")
        for half in RESTARTS
    ),
    Gap(
        "P3",
        "OA-11a",
        "a reading of the local plant view gets a state class once the app "
        "serves it (frozen schema of a path, INV-01)",
        ("AL", ("remove_app", "restart", "add_app")),
        steps=frozenset({"add_app", "cloud_change_to_app"}),
        pattern=r"new statistic",
    ),
    Gap(
        "P1",
        "OA-11a",
        "local single entities go when the app access joins and readings the "
        "local view showed wait for the app's reads (rule of existence)",
        ("AL", ("remove_app", "restart", "add_app")),
        steps=frozenset({"add_app"}),
        pattern=r"^(gone: .*:local_only:|no object: )",
    ),
    Gap(
        "P3",
        "OA-11a",
        "a reading that got its unit, state class or device class from a "
        "cloud loses it in the local plant view once the view serves it "
        "alone (frozen schema of a path, INV-01)",
        (
            "AL",
            ("cloud_change_to_open_web_api", "reload", "off_open_web_api", "restart"),
        ),
        ends=frozenset({"L", "OL"}),
        pattern=r": (unit \S+|state_class measurement|device_class \S+) -> None$",
    ),
)


def known(start: str, step: str, end: str, check: str, found: list[str]) -> str | None:
    """The package that settles what a step fails today (None: no known gap):
    a matrix row of one step (FOUND_TODAY) or a gap of MODEL_FOUND."""
    matrix = MATRIX_FOUND.get((start, step), {})
    if check in matrix:
        return matrix[check]
    for gap in MODEL_FOUND:
        if gap.covers(start, step, end, check, found):
            return gap.owner
    return None


MATRIX_FOUND: Final = _matrix_found()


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


class ClockedAsyncio:
    """asyncio for a module of the integration whose waits pass on the test
    clock: the direct read of the recordings waits for its turn behind the
    regular local reads (managed_local.read_explicit) and the recordings ask
    a busy local access again after 15 s (recordings/manager.py), both with
    asyncio.sleep in real time. While the local interface is down or its
    reads pause they wait so, in the main thread: RealWaitError (TL-20), as
    the request gate before FIX-TH. Everything else is asyncio itself."""

    def __init__(self, clock: SteadyClock) -> None:
        self._clock = clock

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, delay: float, result: Any = None) -> Any:
        await self._clock.sleep(delay)
        return result


class ChaosHarness(ModeHarness):
    """The mode harness with outages of its servers and the evidence of one
    step of any kind (``observe``)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.local = OutageLocal()

    async def __aenter__(self) -> ChaosHarness:
        """The harness with the pauses of the local access (one manager for
        all of Home Assistant) in the example's directory and on the test
        clock: an outage of the local interface pauses its reads, and that
        pause ends in test time and stays in this example (in the shared
        configuration directory it would reach the next example and other
        tests)."""
        manager = local_budget_manager(self.hass)
        manager._path = self.tmp_path / BUDGET_KEY
        manager._clock = self.clock.monotonic
        await super().__aenter__()
        return self

    @contextlib.contextmanager
    def _patches(self) -> Iterator[None]:
        """The patches of the mode harness and the waits of the local reads
        of the recordings on the test clock (ClockedAsyncio)."""
        clocked = ClockedAsyncio(self.clock)
        with super()._patches(), contextlib.ExitStack() as stack:
            for module in (managed_local, recordings_manager):
                stack.enter_context(mock.patch.object(module, "asyncio", clocked))
            yield

    async def __aexit__(self, *exc: object) -> None:
        try:
            await super().__aexit__(*exc)
        finally:
            manager = self.hass.data.pop(BUDGET_KEY, None)
            if manager is not None:
                await manager.close()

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

    async def observe(
        self,
        action: Callable[[], Awaitable[None]],
        *,
        caplog: Any,
        write: bool = True,
    ) -> TransitionEvidence:
        """Run one step (``action``) and gather its evidence as
        ModeHarness.change does for a change: the register before and after,
        the requests per server from the step on (less IN_FLIGHT_GRACE), the
        counters, the log since the step, the channels of P8 and, with
        ``write``, a service call on a control of the start and of the end
        (P9)."""
        start = self.current_mode()
        first = len(caplog.records)
        before = self.register()
        start_control = self.control_write() if write else None
        samples, stop = self._sampling(before)
        refreshed = len(self.refreshes)
        try:
            await action()
            await self.quiesce()
            await self.advance(IN_FLIGHT_GRACE, step=IN_FLIGHT_GRACE)
            mark = self.counts()
            await self.advance(SETTLE_SECONDS - IN_FLIGHT_GRACE, step=60)
            await self.advance(WINDOW_SECONDS, step=WINDOW_STEP)
            window = self.counts() - mark
            evidence = self._evidence(
                before, self.register(), window, samples, caplog, first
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

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.stop = threading.Event()

    def run(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
        if self.stop.is_set():
            raise MachineStopped("the test ended: no further step")
        future = asyncio.run_coroutine_threadsafe(factory(), self.loop)
        try:
            return future.result(timeout=STEP_LIMIT)
        except TimeoutError:
            future.cancel()
            raise AssertionError(
                f"{MODEL_ID}: a step did not end within {STEP_LIMIT:g} s"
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
    )


# Rows the slow local reads add late (about an hour into the local plant
# view) that local_scan of the mode harness does not name: the model takes
# them as rows of the slow local reads too (report OA-MOD4).
SLOW_LOCAL_ROWS: Final = (":heatSources:actualHeatDemand:values",)


def slow_local(key: tuple[str, str], added: set[tuple[str, str]]) -> bool:
    """A row the slow local reads add (local_scan or SLOW_LOCAL_ROWS)."""
    return local_scan(key, added) or key[1].endswith(SLOW_LOCAL_ROWS)


def _late(register: Register | None, before: Register) -> set[str]:
    """The entities of SLOW_LOCAL_ROWS in a register that ``before`` lacks."""
    if register is None:
        return set()
    return {
        row["entity_id"]
        for key, row in register.entities.items()
        if key[1].endswith(SLOW_LOCAL_ROWS) and key not in before.entities
    }


def judged(evidence: TransitionEvidence) -> TransitionEvidence:
    """The evidence of one step as the model judges it:

    - an entity without an object before the step (a gap of an earlier step,
      judged there, or of the start: ``begin``) is left out, so the gap is
      not found again at every later step;
    - with a local access at the end, the rows the slow local reads add one
      by one (``slow_local``) are left out of the register after the step,
      as P10a leaves them out (the strict xfail OA-T1c-S25 keeps that gap
      open: OA-11), and those of SLOW_LOCAL_ROWS a reload or new start
      reads at once out of its register;
    - the model's own log noise (MODEL_NOISE) is no traceback of the step.
    """
    inherited = set(_placeholders(evidence.before))
    after = evidence.after
    late: set[str] = set()
    if "L" in evidence.mode:
        added = set(after.entities.keys() - evidence.before.entities.keys())
        scan = {
            after.entities[key]["entity_id"] for key in added if slow_local(key, added)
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
        self.reported = False

    # ---------------------------------------------------------- helpers
    def _run(self, factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
        assert self.runner is not None
        return self.runner.run(factory)

    @property
    def _setup(self) -> Setup:
        assert self.setup is not None
        return self.setup

    @initialize(choice=st.integers(0, 2**16 - 1))
    def start(self, choice: int) -> None:
        """The entry starts in a mode of its own per seed and choice."""
        self.begin(pick(list(MODES), self.seed, -1, choice))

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
        sets ``gap_hit`` (a witness must fail by its gap)."""
        self.open_gap, self.gap_hit = open_gap, False
        try:
            self.begin(start)
            for step in steps:
                self.do(step)
        finally:
            self.teardown()

    def teardown(self) -> None:
        harness, self.harness = self.harness, None
        if harness is None or self.runner is None or self.runner.stop.is_set():
            return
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

        async def again() -> None:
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
        kept = replace(
            evidence,
            after=evidence.before,
            reloaded=registers["reloaded"],
            restarted=registers["restarted"],
        )
        self.verify(state.mode, half, kept, Named(), RESTART_CHECKS, half=half)

    def _outage(self, state: Accesses, step: str, server: str) -> None:
        harness = self.harness
        assert harness is not None
        caplog = self._setup.caplog

        async def fail() -> None:
            harness.outage(server, True)
            await harness.advance(OUTAGE_SECONDS, step=WINDOW_STEP)

        named = Named(warnings=OUTAGE_WARNINGS[server])
        down = self._run(lambda: harness.observe(fail, caplog=caplog, write=False))
        self.verify(state.mode, f"{step} (down)", down, named, DOWN_CHECKS)

        async def back() -> None:
            harness.outage(server, False)

        returned = self._run(lambda: harness.observe(back, caplog=caplog))
        evidence = replace(returned, before=down.before, start=state.mode)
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
    ) -> None:
        """The checks of a step; a check the step fails today by a named gap
        (``known``) is noted, every other failing check fails here."""
        failed = transition_failures(judged(evidence), named, checks)
        if half is not None:
            failed = {
                name: kept
                for name, texts in failed.items()
                if (kept := [text for text in texts if text.startswith(f"{half}:")])
            }
        for name in (*checks, "register"):
            found = failed.get(name, [])
            owner = known(start, step, evidence.mode, name, found) if found else None
            gap = self.open_gap
            if (
                found
                and gap is not None
                and gap.covers(start, step, evidence.mode, name, found)
            ):
                owner, self.gap_hit = None, True
            if owner is not None:
                type(self).known_hits.add((start, step, name))
                _note(f"known ({owner}): {start}: {step} {name}")
                continue
            self.check(name, not found, f"after {start}: {step}: {found[:5]}")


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


def example_machine(number: int) -> type[HaChaos]:
    """The machine of the ci example ``number`` (its own seed)."""
    return type(f"HaChaosExample{number}", (HaChaos,), {"seed": CI_SEED + number})
