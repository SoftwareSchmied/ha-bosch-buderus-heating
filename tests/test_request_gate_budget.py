"""GateBudget: the request gate of OA-2a in the model check MOD-02 (OA-T1b).

The adapter drives the gate (request_gate.py) through the protocol
BudgetSystem of tests/models/budget_model.py, so the model check
tests/models/budget_machine.py runs the same random sequences against it as
against the reference model and, with ``compare_with_reference``, asks for
the same decisions, stages, books and estimates. The store of the
integration (package OA-2b) is played by the adapter: the book at most 60 s
late, a gateway pause at once, the access pause outliving every store fate,
as in the reference model.

GateBudget runs every request as a reading of its own (window 0);
GateBudgetWindow runs the window of the production (30 s) against a model
with the same window; marked readings of the machine reach the gate as the
mark of the producer.
"""

from __future__ import annotations

import contextvars
import copy
import dataclasses
import gc
import itertools
from collections.abc import Coroutine
from fractions import Fraction
from typing import Any

import pytest
from multidict import CIMultiDict

from custom_components.bosch_buderus_heating.open_web_api.policy import (
    open_web_api_policy,
)
from custom_components.bosch_buderus_heating.request_gate import (
    READING_WINDOW_SECONDS,
    SNAPSHOT_VERSION,
    HeldBack,
    Purpose,
    RequestGate,
    Subset,
)
from tests.models import budget_model
from tests.models.budget_machine import BudgetMachine
from tests.models.framework import run_model

SCOPE = "gateway"
PATH = "/heatSources/actualSupplyTemperature"
WALL = 1_800_000_000.0
STORE_DELAY = budget_model.STORE_DELAY
# The reasons of the gate in the words of the model (both pauses: "paused").
REASONS = {"paused_access": budget_model.PAUSED, "paused_gateway": budget_model.PAUSED}


class _ModelClock:
    """The steady time of the machine, one time for the gate and the
    reference (RV-Z4 F-2): a burst wait of the gate passes for the machine
    too (the admission says when the request went out)."""

    def __init__(self, now: float) -> None:
        self.now = now

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return WALL + self.monotonic()

    async def sleep(self, seconds: float) -> None:
        self.now += seconds

    def call_later(self, delay: float, callback: Any) -> Any:
        raise AssertionError("a request waited in line in the model check")


class _NotSent(Exception):
    """A request stopped before it was sent."""

    request_sent = False


def _drive(step: Coroutine[Any, Any, Any]) -> Any:
    """Run a coroutine of the gate that never waits on the event loop."""
    try:
        step.send(None)
    except StopIteration as done:
        return done.value
    step.close()
    raise AssertionError("the gate waited in the model check")


class GateAdapter:
    """The request gate as a BudgetSystem (one gateway, its store)."""

    def __init__(self, policy: Any, now: float) -> None:
        self._budget_policy = policy
        self._policy = dataclasses.replace(
            open_web_api_policy(lambda method, path: True, ()),
            quota=policy.quota,
            window=float(policy.window),
        )
        self._clock = _ModelClock(now)
        self._persisted: dict[str, Any] | None = None
        self._backup: dict[str, Any] | None = None
        self._dirty_since: float | None = None
        # Each held admission with the context its ticket lives in.
        self._held: dict[int, tuple[Any, contextvars.Context]] = {}
        self._tickets = itertools.count(1)
        self._gate = self._start(None)

    # -- the store of OA-2b, as the model keeps it
    def _start(self, restored: dict[str, Any] | None) -> RequestGate:
        gate = RequestGate(
            self._policy, clock=self._clock, restored=restored, on_change=self._changed
        )
        policy = self._budget_policy
        if policy.reading_window:
            # The production default must be the window of the model.
            assert policy.reading_window == min(
                READING_WINDOW_SECONDS, policy.wake_interval / 2
            )
        gate.set_cadence(
            SCOPE,
            policy.main_interval,
            local_readings=policy.local_values,
            wake_interval=policy.wake_interval,
            reading_seconds=None if policy.reading_window else 0,
        )
        return gate

    def _changed(self, urgent: bool) -> None:
        if not urgent:
            if self._dirty_since is None:
                self._dirty_since = self._clock.now
            return
        current = self._gate.snapshot()
        entry = current["scopes"].get(SCOPE)
        if entry is None or entry["pause_until"] is None:
            return  # the access pause lives outside the store
        if self._persisted is None:
            self._persisted = current
            return
        kept = self._persisted["scopes"].setdefault(
            SCOPE,
            {
                **entry,
                "tat": None,
                "quota": self._budget_policy.quota,
                "window": self._budget_policy.window,
                "book": [],
                "cooldowns": {},
            },
        )
        kept["pause_until"] = entry["pause_until"]

    def _at(self, now: float) -> None:
        assert now >= self._clock.now, "the machine went behind the time of the gate"
        self._clock.now = now
        if self._dirty_since is not None and now >= self._dirty_since + STORE_DELAY:
            self._flush()

    def _flush(self) -> None:
        self._persisted = self._gate.snapshot()
        self._dirty_since = None

    def restart(self, now: float, fate: str) -> None:
        self._at(now)
        if fate == "stop":
            self._flush()
        elif fate == "missing":
            self._persisted = None
        elif fate == "backup":
            self._persisted = copy.deepcopy(self._backup)
        restored = copy.deepcopy(self._persisted) or {
            "version": SNAPSHOT_VERSION,
            "scopes": {},
        }
        restored["access"] = self._gate.snapshot()["access"]
        self.close()
        self._dirty_since = None
        self._gate = self._start(restored)

    def take_backup(self, now: float) -> None:
        self._at(now)
        self._backup = copy.deepcopy(self._persisted)

    # -- decisions
    def _stage(self) -> Any:
        return budget_model.Stage(self._gate.level(SCOPE).value)

    def decide(self, now: float, request: Any) -> Any:
        self._at(now)
        found = self._gate.decide(
            SCOPE,
            PATH,
            "GET",
            Purpose(request.purpose.value),
            subset=Subset(request.subset.value),
            reading=request.reading,
        )
        if found is None:
            outcome = "admitted"
        else:
            outcome = "wait" if found == "busy" else "deferred"
        return budget_model.Admission(
            outcome, self._stage(), REASONS.get(found, found) if found else None
        )

    def admit(self, now: float, request: Any) -> Any:
        decision = self.decide(now, request)
        if decision.outcome == "wait":
            return decision
        admission = self._gate.admit(
            SCOPE,
            PATH,
            "GET",
            Purpose(request.purpose.value),
            subset=Subset(request.subset.value),
            reading=request.reading,
        )
        # The ticket lives in a context of its own, as in the task of a request
        # of the production: an admission left open elsewhere in this thread
        # (finalized whenever the collector runs) never resets it.
        context = contextvars.copy_context()
        try:
            context.run(_drive, admission.__aenter__())
        except HeldBack as held:
            # TOR-Z5 F-3: after a burst wait the gate checks again, at the
            # time the request would go out, and may hold it back then.
            waited = self._clock.now > now
            assert waited or decision.outcome == "deferred", (
                f"decide let {request} through"
            )
            reason = REASONS.get(held.reason, held.reason)
            return budget_model.Admission(
                "deferred", decision.stage, reason, at=self._clock.now
            )
        assert decision.admitted, f"decide held {request} back ({decision.reason})"
        number = next(self._tickets)
        self._held[number] = (admission, context)
        # RV-Z4 F-2: after a burst wait the request went out later.
        return budget_model.Admission(
            "admitted", decision.stage, ticket=number, at=self._clock.now
        )

    def settle(self, now: float, ticket: int, answer: Any) -> None:
        self._at(now)
        held = self._held.pop(ticket, None)
        if held is None:
            return  # admitted before a restart
        admission, context = held
        context.run(self._answer, admission, answer)
        self._gate.level(SCOPE)

    def _answer(self, admission: Any, answer: Any) -> None:
        """The answer and the end of a held admission (in its context)."""
        error: BaseException | None = None
        if not answer.sent:
            error = _NotSent()
        elif answer.status is None:
            error = TimeoutError()
        else:
            self._gate.observe(SCOPE, CIMultiDict(answer.headers), answer.status)
        _drive(
            admission.__aexit__(type(error) if error else None, error, None),
        )

    def close(self) -> None:
        """End every held admission in its context (a restart, the end of an
        example), never later by the collector."""
        while self._held:
            _, (admission, context) = self._held.popitem()
            error = _NotSent()
            context.run(_drive, admission.__aexit__(_NotSent, error, None))

    def view(self, now: float) -> Any:
        self._at(now)
        stage = self._stage()
        shown = self._gate.view(SCOPE)
        assert shown is not None
        return budget_model.BudgetView(
            stage=stage,
            a_est=Fraction(shown.available),
            quota=shown.quota,
            unknown=shown.unknown,
            headers_unusable=shown.own_book,
            in_flight=shown.in_flight,
            book_total=round(sum(shown.book.values())),
            book={name: round(amount) for name, amount in shown.book.items()},
            book_slots=shown.book_slots,
            paused_until=shown.paused_until,
        )


class GateBudget(BudgetMachine):
    """MOD-02 over the request gate, with the decisions of the reference."""

    system_factory = staticmethod(GateAdapter)
    compare_with_reference = True

    def teardown(self) -> None:
        if isinstance(self.system, GateAdapter):
            self.system.close()


class GateBudgetWindow(GateBudget):
    """MOD-02 over the gate with the reading window of the production."""

    reading_window = int(READING_WINDOW_SECONDS)


# pytest-timeout (120 s) would stop a run of the profile chaos (2,000
# examples, minutes); in the profile ci a run takes seconds (as OA-T1b).
CHAOS_TIMEOUT = 900


@pytest.mark.chaos
@pytest.mark.timeout(CHAOS_TIMEOUT)
@pytest.mark.parametrize("machine", [GateBudget, GateBudgetWindow], ids=["0", "30s"])
def test_gate_budget(machine: type[GateBudget]) -> None:
    """GateBudget (MOD-02, M-59): the gate passes the model check of the
    daily quota and decides as the reference model, with every request a
    reading and with the reading window of the production."""
    run_model(machine)


@pytest.mark.parametrize("local", [False, True], ids=["O", "OL"])
def test_gate_budget_critical_tour(local: bool) -> None:
    """GateBudget (MOD-02, OA-T1b-S35): the fixed run through the stages
    critical and exhausted for O and OL, every claim checked against the
    reference."""
    machine = GateBudget()
    machine.set_up(quota=100, local=local, main=900)
    machine.critical_tour()
    assert machine.checked == set(machine.claims)


def test_gate_budget_one_time_after_a_burst_wait() -> None:
    """GateBudget (MOD-02, RV-Z4 F-2): a burst wait of the gate passes for the
    machine and the reference too, so a reading at the edge of the reading
    window is the same reading for both (stage critical, poll_core spaced)."""
    machine = GateBudgetWindow()
    machine.set_up(quota=100, local=False, main=900)
    core, write = budget_model.Purpose.POLL_CORE, budget_model.Purpose.WRITE
    everything = budget_model.Subset.ALL
    machine.request(core, everything, "ok", "full")
    # Other programs take the bucket down to stage critical; a write shows it.
    floor = budget_model.STAGE_FLOOR[budget_model.Stage.LOW] * machine.server.quota
    while machine.server.available(machine.now) >= floor:
        machine.foreign_use("one")
    machine.request(write, everything, "ok", "full")
    assert machine.system.view(machine.now).stage is budget_model.Stage.CRITICAL
    machine.advance(3600)
    start = machine.now
    machine.request(core, everything, "ok", "full")
    machine.hold(write)
    machine.answer_held("burst_429", "full")
    asked = machine.now
    machine.request(write, everything, "ok", "full")
    # The write waited for the burst bucket: later than the step of a request.
    assert machine.now > asked + 1
    while machine.now + 1 - start < READING_WINDOW_SECONDS:
        machine.advance(1)
    machine.request(core, everything, "ok", "full")
    machine.request(core, everything, "ok", "full")
    machine.teardown()


def test_gate_budget_checks_a_request_after_its_burst_wait() -> None:
    """GateBudget (MOD-02, TOR-Z5 F-3): poll_core without a mark, asked
    one second before the end of its reading window right after a burst-429,
    goes out after the window; gate and reference both decide it then: a new
    reading, held back for its spacing in stage critical."""
    machine = GateBudgetWindow()
    machine.set_up(quota=100, local=False, main=900)
    core, write = budget_model.Purpose.POLL_CORE, budget_model.Purpose.WRITE
    everything = budget_model.Subset.ALL
    machine.request(core, everything, "ok", "full")
    floor = budget_model.STAGE_FLOOR[budget_model.Stage.LOW] * machine.server.quota
    while machine.server.available(machine.now) >= floor:
        machine.foreign_use("one")
    machine.request(write, everything, "ok", "full")
    machine.advance(3600)
    start = machine.now
    machine.request(core, everything, "ok", "full")
    # answer_held takes one second (hold none): the last core request is
    # asked one second before the end of the window.
    while machine.now + 2 - start < READING_WINDOW_SECONDS:
        machine.advance(1)
    machine.hold(write)
    machine.answer_held("burst_429", "full")
    decision = machine._admit(budget_model.BudgetRequest(core))
    assert machine.now - start >= READING_WINDOW_SECONDS
    assert (decision.outcome, decision.reason) == ("deferred", budget_model.SPACING)
    machine.teardown()


def _leave_a_ticket_to_the_collector() -> None:
    """An admission of another gate, entered in the context of this thread and
    dropped open in a reference cycle (as a test or model run before this one
    may leave it): only the cyclic collector finalizes it, and its finally
    resets the ticket variable of whatever context is current then."""
    gate = RequestGate(
        open_web_api_policy(lambda method, path: True, ()), clock=_ModelClock(0.0)
    )
    admission = gate.admit(SCOPE, PATH, "GET", Purpose.WRITE)
    _drive(admission.__aenter__())
    cycle: list[Any] = [admission]
    cycle.append(cycle)


def test_gate_budget_ticket_of_its_own() -> None:
    """GateBudget (MOD-02, FIX-GB): the run of the flaky failure of
    test_gate_budget[0] (write after the read cap, reserve 0.05 q, q = 40,
    take_backup) with a foreign open ticket finalized by the collector while
    a write of the adapter is open: the adapter keeps each ticket in a context
    of its own, the write is booked and the third write is deferred as in the
    reference (admitted/low != deferred/low before the fix)."""
    machine = GateBudget()
    machine.set_up(quota=40, local=True, main=1800)
    machine.requests_in_a_row(budget_model.Purpose.POLL_SETTINGS, 38, "alias", False)
    machine.take_backup()
    answer = machine.server.answer

    def collect_then_answer(now: float, outcome: str, mode: str) -> Any:
        gc.collect()  # a ticket of the adapter is open now
        return answer(now, outcome, mode)

    machine.server.answer = collect_then_answer  # type: ignore[method-assign]
    gc.disable()
    try:
        _leave_a_ticket_to_the_collector()
        machine.requests_in_a_row(budget_model.Purpose.WRITE, 26, "alias", True)
    finally:
        gc.enable()
        machine.teardown()
    assert machine.ledger.known(machine.now, budget_model.Purpose.WRITE) == 2
