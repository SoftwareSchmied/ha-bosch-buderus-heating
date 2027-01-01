"""MOD-02 BudgetModel: the reference model of the daily quota (plan 3.7).

Fixed examples pin the rules of the model (they are the specification the
model check uses for every system, so a changed rule shows here first); the
model check runs random sequences (tests/models/budget_machine.py); scripted
runs show that the model check catches a gate with the faults of the planned
mutants of OA-2a (M-59, M-61, M-69, M-56), a lasting lock without header and
a gate without hysteresis; a fixed tour runs stage critical in every suite.
"""

from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import Phase, settings
from hypothesis.stateful import run_state_machine_as_test

from tests.models.budget_machine import BudgetMachine, Server, rate_headers
from tests.models.budget_model import (
    ACCESS_PAUSE_FIRST,
    BOOK_SLOTS,
    CRITICAL_SETTINGS_SPACING,
    DAY,
    RECONCILED,
    SLOT_SECONDS,
    TOTAL_CAP,
    Admission,
    Answer,
    BudgetModel,
    BudgetPolicy,
    BudgetRequest,
    Purpose,
    Stage,
    StoreFate,
    Subset,
    admission_rule,
    is_due,
    parse_rate_headers,
    raw_stage,
    serve_order,
    slot_of,
    stage_after,
)
from tests.models.framework import InvariantBroken, model_settings, run_model

MEASURED = (
    ("ratelimit", '"default";a=999;w=87, "burst";a=9;w=1'),
    ("ratelimit-policy", '"default";q=1000;w=86400, "burst";q=10;w=1'),
)
T0 = 100_000
# pytest-timeout (120 s in pyproject.toml) would stop a run of the profile chaos
# (2,000 examples, about 2-6 min); in the profile ci a run takes seconds.
CHAOS_TIMEOUT = 900


def _model(quota: int = 20, **policy: object) -> tuple[BudgetModel, Server]:
    return BudgetModel(BudgetPolicy(quota=quota, **policy), T0), Server(quota, T0)  # type: ignore[arg-type]


def _cycle(
    model: BudgetModel,
    server: Server,
    now: float,
    purpose: Purpose = Purpose.POLL_SETTINGS,
    outcome: str = "ok",
    mode: str = "full",
    subset: Subset = Subset.ALL,
) -> Admission:
    decision = model.admit(now, BudgetRequest(purpose, subset))
    if decision.admitted:
        assert decision.ticket is not None
        answer, _ = server.answer(now, outcome, mode)
        model.settle(now, decision.ticket, answer)
    return decision


# ------------------------------------------------------------------ parser
@pytest.mark.parametrize(
    ("headers", "available", "quota"),
    [
        (MEASURED, 999, 1000),
        (rate_headers("full", 12, 87, 20), 12, 20),
        (rate_headers("unordered", 12, 87, 20), 12, 20),
        (rate_headers("split", 12, 87, 20), 12, 20),
        (rate_headers("upper", 12, 87, 20), 12, 20),
        (rate_headers("alias", 12, 87, 20), 12, 20),
        ((("ratelimit", '"default";r=3;a=7'),), 7, None),
        ((("ratelimit", '"default";a=7;w=2, "default";a=4;w=9'),), 4, None),
        ((("ratelimit", 'default;a=7;x="y;z", other;a=1'),), 7, None),
        ((("ratelimit", '"default";a=7'), ("ratelimit-policy", "q=;w")), 7, None),
        (
            (("ratelimit", '"default";a=7'), ("ratelimit-policy", '"default";q=0')),
            7,
            None,
        ),
    ],
)
def test_the_header_parser_reads_the_variants_of_plan_3_7(
    headers, available, quota
) -> None:
    """MOD-02, OA-T1b-S01: quotes or none, any order, several lines joined,
    names in any case, alias r, unknown parameters ignored, the smaller value
    of a rule named twice, a broken policy leaves the limit usable."""
    reading = parse_rate_headers(headers)
    assert reading is not None
    assert reading.available == available
    assert reading.quota == quota


@pytest.mark.parametrize(
    "headers",
    [
        (),
        rate_headers("missing", 1, 1, 20),
        rate_headers("broken", 1, 1, 20),
        rate_headers("negative", 1, 1, 20),
        (("ratelimit", '"default";a=1.5;w=1'),),
        (("ratelimit", '"default";a=7;w=-1'),),
        (("ratelimit", '"default";w=7'),),
        (("ratelimit", '"default;a=7'),),
        (("ratelimit-policy", '"default";q=1000;w=86400'),),
        object(),
        ((None, None),),
    ],
)
def test_the_header_parser_never_raises_and_unusable_means_no_header(headers) -> None:
    """MOD-02, OA-T1b-S02: a non-integer or negative value makes its entry
    unusable; without a usable entry in RateLimit there is no header; the
    parser never raises."""
    assert parse_rate_headers(headers) is None


def test_a_header_without_a_known_rule_is_a_header_without_default() -> None:
    """MOD-02, OA-T1b-S03: a well-formed header with an unknown rule is a
    header (429: gateway pause, no access pause) but not usable for the
    mirror."""
    reading = parse_rate_headers(rate_headers("unknown", 1, 1, 20))
    assert reading is not None
    assert reading.available is None
    assert reading.broken_rules() == frozenset()


# ------------------------------------------------------------------ stages
@pytest.mark.parametrize(
    ("previous", "share", "expected"),
    [
        (None, "0.30", Stage.NORMAL),
        (None, "0.2999", Stage.LOW),
        (None, "0.05", Stage.CRITICAL),
        (None, "0.0499", Stage.EXHAUSTED),
        (None, "-0.01", Stage.EXHAUSTED),
        (Stage.NORMAL, "0.30", Stage.NORMAL),
        (Stage.NORMAL, "0.29", Stage.LOW),
        (Stage.NORMAL, "0.04", Stage.EXHAUSTED),
        (Stage.LOW, "0.34", Stage.LOW),
        (Stage.LOW, "0.35", Stage.NORMAL),
        (Stage.LOW, "0.15", Stage.LOW),
        (Stage.LOW, "0.1499", Stage.CRITICAL),
        (Stage.CRITICAL, "0.19", Stage.CRITICAL),
        (Stage.CRITICAL, "0.20", Stage.LOW),
        (Stage.CRITICAL, "0.36", Stage.NORMAL),
        (Stage.EXHAUSTED, "0.09", Stage.EXHAUSTED),
        (Stage.EXHAUSTED, "0.10", Stage.CRITICAL),
        (Stage.EXHAUSTED, "0.35", Stage.NORMAL),
    ],
)
def test_the_stages_follow_a_est_with_hysteresis(previous, share, expected) -> None:
    """MOD-02, OA-T1b-S04: normal >= 0.30 q, low 0.15-0.30 q, critical
    0.05-0.15 q, exhausted below; back to a better stage only 0.05 q above
    its floor."""
    assert stage_after(previous, Fraction(share)) is expected
    if previous is None:
        assert raw_stage(Fraction(share)) is expected


# --------------------------------------------------------- admission table
N, L, C, E = Stage.NORMAL, Stage.LOW, Stage.CRITICAL, Stage.EXHAUSTED
MAIN = 900
# purpose, subset, OL?, write target over?, {stage: spacing or None}
TABLE = [
    (Purpose.WRITE, Subset.ALL, False, False, {N: 0, L: 0, C: 0, E: None}),
    (Purpose.EXPLICIT, Subset.ALL, False, False, {N: MAIN, L: None, C: None, E: None}),
    (Purpose.EXPLICIT, Subset.SETTINGS, False, False, {N: 0, L: 0, C: None, E: None}),
    (
        Purpose.POLL_CORE,
        Subset.ALL,
        False,
        False,
        {N: 0, L: 2 * MAIN, C: 3 * MAIN, E: None},
    ),
    (Purpose.POLL_CORE, Subset.ALL, True, False, {N: 0, L: 2 * MAIN, C: None, E: None}),
    (
        Purpose.POLL_CORE,
        Subset.ALL,
        False,
        True,
        {N: 2 * MAIN, L: 2 * MAIN, C: 3 * MAIN, E: None},
    ),
    (Purpose.POLL_SETTINGS, Subset.ALL, False, False, {N: 0, L: 0, C: 3600, E: None}),
    (Purpose.DISCOVERY, Subset.ALL, False, False, {N: 0, L: None, C: None, E: None}),
    (Purpose.DISCOVERY, Subset.CORE, False, False, {N: 0, L: 0, C: None, E: None}),
    (Purpose.RECORDING, Subset.ALL, False, False, {N: 0, L: None, C: None, E: None}),
    (Purpose.PROBE_USER, Subset.ALL, False, False, {N: 0, L: 0, C: 1800, E: None}),
    (Purpose.PROBE_RECOVERY, Subset.ALL, False, False, {N: 0, L: 0, C: 1800, E: None}),
    (Purpose.UNCLASSIFIED, Subset.ALL, False, False, {N: 0, L: None, C: None, E: None}),
]


@pytest.mark.parametrize(("purpose", "subset", "local", "write_over", "row"), TABLE)
def test_the_admission_table_of_plan_3_7(
    purpose, subset, local, write_over, row
) -> None:
    """MOD-02, OA-T1b-S05: the table "Zulassung je Zweck und Stufe" with its
    time-based spacing (O: critical poll_core every 3 main intervals, OL: no;
    the write target stretches poll_core as in stage low)."""
    policy = BudgetPolicy(main_interval=MAIN, local_values=local)
    for stage, spacing in row.items():
        got = admission_rule(BudgetRequest(purpose, subset), stage, policy, write_over)
        assert got == spacing, (purpose, subset, stage)


def test_a_spaced_read_is_due_half_a_wake_interval_early() -> None:
    """MOD-02, OA-T1b-S06 (with OA-U-36 of OA-2a): due from spacing - half
    the wake interval; the first read after the start is always due."""
    policy = BudgetPolicy(wake_interval=60)
    assert is_due(None, 1800, policy, 0)
    assert is_due(1000, 1800, policy, 1000 + 1770)
    assert not is_due(1000, 1800, policy, 1000 + 1769)
    assert is_due(1000, 0, policy, 1000)


def test_the_waiting_line_serves_writes_first_and_is_bounded() -> None:
    """MOD-02, OA-T1b-S07 (purpose priority): write first, FIFO within a
    rank, at most 16 waiting; the rest is deferred."""
    reads = [
        BudgetRequest(Purpose.POLL_CORE, Subset.CORE),
        BudgetRequest(Purpose.POLL_CORE),
    ]
    write = BudgetRequest(Purpose.WRITE)
    order, deferred = serve_order([reads[0], write, reads[1]])
    assert order == [write, reads[0], reads[1]] and deferred == []
    many = [BudgetRequest(Purpose.RECORDING)] * 16 + [write]
    order, deferred = serve_order(many)
    assert len(order) == 16 and deferred == [write]


# ---------------------------------------------------------------- ceilings
def test_read_purposes_end_at_three_quarters_and_leave_the_write_reserve() -> None:
    """MOD-02, OA-T1b-S08 (INV-31): with q = 20 reads end at 15, probe_recovery
    too; write and probe_user use the reserve up to 16 (0.8 q)."""
    model, server = _model(20)
    now = T0
    for _ in range(15):
        assert _cycle(model, server, now).admitted
        now += 1
    assert model.view(now).stage is Stage.LOW
    for purpose in (Purpose.POLL_SETTINGS, Purpose.PROBE_RECOVERY):
        decision = model.decide(now, BudgetRequest(purpose))
        assert (decision.outcome, decision.reason) == ("deferred", "read_cap")
    assert model.decide(now, BudgetRequest(Purpose.PROBE_USER)).admitted
    assert _cycle(model, server, now, Purpose.WRITE).admitted
    now += 1
    for purpose in (Purpose.WRITE, Purpose.PROBE_USER):
        decision = model.decide(now, BudgetRequest(purpose))
        assert (decision.outcome, decision.reason) == ("deferred", "total_cap")
    assert model.view(now).book_total == 16


def test_discovery_ends_at_a_fifth_of_the_quota() -> None:
    """MOD-02, OA-T1b-S09: discovery <= 0.2 q of its own per 24 h."""
    model, server = _model(20)
    for index in range(4):
        assert _cycle(model, server, T0 + index, Purpose.DISCOVERY).admitted
    decision = model.decide(T0 + 4, BudgetRequest(Purpose.DISCOVERY))
    assert (decision.outcome, decision.reason) == ("deferred", "discovery_cap")
    assert model.decide(T0 + 4, BudgetRequest(Purpose.POLL_CORE)).admitted


def test_the_write_target_stretches_poll_core() -> None:
    """MOD-02, OA-T1b-S10: over 0.15 q of writes (more than 15 of q = 100)
    poll_core keeps 2 main intervals in stage normal; 15 writes are not over."""
    model, server = _model(100)
    for index in range(15):
        assert _cycle(model, server, T0 + index, Purpose.WRITE).admitted
    assert model.view(T0 + 20).stage is Stage.NORMAL
    assert _cycle(model, server, T0 + 20, Purpose.POLL_CORE).admitted
    assert model.decide(T0 + 21, BudgetRequest(Purpose.POLL_CORE)).admitted
    assert _cycle(model, server, T0 + 22, Purpose.WRITE).admitted
    decision = model.decide(T0 + 23, BudgetRequest(Purpose.POLL_CORE))
    assert (decision.outcome, decision.reason) == ("deferred", "spacing")
    assert model.decide(T0 + 20 + 1800 - 30, BudgetRequest(Purpose.POLL_CORE)).admitted


def test_the_book_keeps_every_request_for_a_full_day() -> None:
    """MOD-02, OA-T1b-S11 (INV-31): a request at the end of a quarter-hour
    slot stays in the book until it is 24 h old (96 slots + the running one);
    the book never keeps more slots."""
    model, server = _model(1000)
    end_of_slot = (slot_of(T0) + 1) * SLOT_SECONDS - 1
    assert _cycle(model, server, end_of_slot).admitted
    assert model.view(end_of_slot + DAY - 1).book_total == 1
    assert model.view(end_of_slot + DAY + SLOT_SECONDS).book_total == 0
    now = end_of_slot + 2 * DAY
    for _ in range(2 * 96 + 5):
        _cycle(model, server, now)
        now += SLOT_SECONDS
        assert model.view(now).book_slots <= BOOK_SLOTS


# ------------------------------------------------------ mirror and unknown
def test_a_late_header_never_shows_more_budget() -> None:
    """MOD-02, OA-T1b-S12: a_est = min(a, mirror - 1) after the first header;
    a late, higher a does not raise it."""
    model, _ = _model(1000)
    first = model.admit(T0, BudgetRequest(Purpose.POLL_CORE))
    model.settle(
        T0, first.ticket or 0, Answer(200, rate_headers("full", 500, 87, 1000))
    )
    late = model.admit(T0 + 1, BudgetRequest(Purpose.POLL_SETTINGS))
    model.settle(
        T0 + 1, late.ticket or 0, Answer(200, rate_headers("full", 700, 87, 1000))
    )
    assert model.view(T0 + 1).a_est <= 500 + Fraction(1000, DAY) - 1


def test_state_unknown_ends_with_every_answer_and_time_out() -> None:
    """MOD-02, OA-T1b-S13 (INV-31, OA-F-37): after a start one request at a
    time; a time-out and a 504 end the wait and book one token; only a usable
    header ends state unknown; a request stopped before sending books
    nothing."""
    model, _ = _model(1000)
    model.restart(T0, "missing")
    now = T0
    for answer, booked in (
        (Answer.timeout(), 1),
        (Answer(504), 2),
        (Answer.not_sent(), 2),
    ):
        held = model.admit(now, BudgetRequest(Purpose.POLL_CORE))
        assert held.admitted
        waiting = model.decide(now, BudgetRequest(Purpose.WRITE))
        assert (waiting.outcome, waiting.reason) == ("wait", "busy")
        mirror = min(Fraction(1000), model.a_est(now) + 1)
        model.settle(now, held.ticket or 0, answer)
        view = model.view(now)
        assert view.in_flight == 0 and view.unknown
        assert view.book_total == booked
        assert view.a_est == (mirror if not answer.sent else mirror - 1)
        now += 1000
    held = model.admit(now, BudgetRequest(Purpose.POLL_CORE))
    model.settle(
        now, held.ticket or 0, Answer(404, rate_headers("full", 990, 87, 1000))
    )
    assert not model.view(now).unknown


def test_three_headerless_2xx_in_a_row_switch_to_the_own_book() -> None:
    """MOD-02, OA-T1b-S14 (OA-U-32): three 2xx without a usable header in a
    row: the own book with q from the pin; a 504 does not count; the next
    usable header brings the mirror back."""
    model, server = _model(20)
    server.change_quota(40, T0)
    now = T0
    assert _cycle(model, server, now, mode="full").admitted
    assert model.view(now).quota == 40
    for outcome, mode in (("ok", "missing"), ("ok", "broken"), ("offline", "full")):
        now += 1
        _cycle(model, server, now, outcome=outcome, mode=mode)
        assert not model.view(now).headers_unusable
    now += 1
    _cycle(model, server, now, mode="unknown")
    view = model.view(now)
    assert view.headers_unusable and view.quota == 20
    assert view.a_est == 20 - view.book_total
    now += 1
    _cycle(model, server, now, mode="alias")
    view = model.view(now)
    assert not view.headers_unusable and view.quota == 40


def test_the_first_header_reconciles_and_spreads_the_shortfall_over_the_day() -> None:
    """MOD-02, OA-T1b-S15 (OA-F-30, M-61 of OA-2a): shortfall = (q - a) -
    own book, spread evenly over the 96 slots of the day, so it ages slot by
    slot and is gone after 24 h."""
    model, _ = _model(1000)
    model.restart(T0, "missing")
    held = model.admit(T0, BudgetRequest(Purpose.POLL_CORE))
    model.settle(
        T0, held.ticket or 0, Answer(200, rate_headers("full", 1000 - 301, 87, 1000))
    )
    view = model.view(T0)
    assert view.book_total == 301 and view.book[RECONCILED] == 300
    per_slot = sorted(slot[RECONCILED] for slot in model.slots.values())
    assert len(per_slot) == 96 and set(per_slot) == {3, 4}
    later = model.view(T0 + 2 * SLOT_SECONDS).book[RECONCILED]
    assert 300 - 4 <= later < 300
    assert model.view(T0 + DAY + SLOT_SECONDS).book.get(RECONCILED, 0) == 0


# ----------------------------------------------------------- pauses, store
def test_pauses_after_429_follow_the_header() -> None:
    """MOD-02, OA-T1b-S16 (INV-12): 429 of "default" pauses the gateway for
    Retry-After; a burst-429 pauses nothing; a 429 without header pauses the
    access 300 s, doubled up to 1 h, back to 300 s after a good answer."""
    model, _ = _model(1000)
    held = model.admit(T0, BudgetRequest(Purpose.POLL_CORE))
    headers = (*rate_headers("full", 0, 500, 1000), ("retry-after", "500"))
    model.settle(T0, held.ticket or 0, Answer(429, headers))
    assert model.decide(T0 + 499, BudgetRequest(Purpose.WRITE)).reason == "paused"
    assert model.decide(T0 + 500, BudgetRequest(Purpose.WRITE)).reason != "paused"
    model, _ = _model(1000)
    burst = model.admit(T0, BudgetRequest(Purpose.WRITE))
    model.settle(
        T0,
        burst.ticket or 0,
        Answer(429, (("ratelimit", '"default";a=5, "burst";a=0'),)),
    )
    assert model.view(T0).paused_until is None
    model, _ = _model(1000)
    now = T0
    lengths = []
    for _ in range(6):
        now += 4000
        held = model.admit(now, BudgetRequest(Purpose.WRITE))
        model.settle(now, held.ticket or 0, Answer(429))
        lengths.append((model.view(now).paused_until or 0) - now)
    assert lengths == [300, 600, 1200, 2400, 3600, 3600]
    now += 4000
    good = model.admit(now, BudgetRequest(Purpose.WRITE))
    model.settle(
        now, good.ticket or 0, Answer(200, rate_headers("full", 900, 87, 1000))
    )
    held = model.admit(now + 1, BudgetRequest(Purpose.WRITE))
    model.settle(now + 1, held.ticket or 0, Answer(429))
    assert model.view(now + 1).paused_until == now + 1 + 300
    for later, length in ((now + 4000, 600), (now + 4000 + DAY, 300)):
        held = model.admit(later, BudgetRequest(Purpose.WRITE))
        model.settle(later, held.ticket or 0, Answer(429))
        assert model.view(later).paused_until == later + length


def test_the_store_keeps_pauses_at_once_and_the_book_a_minute_late() -> None:
    """MOD-02, OA-T1b-S17 (store missing/older): a crash loses at most the
    last minute of the book but no pause; a missing store starts empty; a
    backup brings an older book back; a stop writes everything."""
    model, server = _model(1000)
    for index in range(3):
        _cycle(model, server, T0 + index)
    held = model.admit(T0 + 100, BudgetRequest(Purpose.POLL_CORE))
    headers = (*rate_headers("full", 0, 900, 1000), ("retry-after", "900"))
    model.settle(T0 + 100, held.ticket or 0, Answer(429, headers))
    model.restart(T0 + 120, "crash")
    view = model.view(T0 + 120)
    assert view.book_total == 3 and view.paused_until == T0 + 1000 and view.unknown
    model.take_backup(T0 + 120)
    for moment in (T0 + 1000, T0 + 1001, T0 + 1070):
        assert _cycle(model, server, moment, Purpose.WRITE).admitted
    model.restart(T0 + 1080, "crash")
    assert model.view(T0 + 1080).book_total == 5
    assert _cycle(model, server, T0 + 1100, Purpose.WRITE).admitted
    model.restart(T0 + 1110, "stop")
    assert model.view(T0 + 1110).book_total == 6
    model.restart(T0 + 1120, "backup")
    assert model.view(T0 + 1120).book_total == 3
    model.restart(T0 + 1130, "missing")
    view = model.view(T0 + 1130)
    assert view.book_total == 0 and view.a_est == 1000 and view.paused_until is None


# ----------------------------------------------------------- model check
@pytest.mark.chaos
@pytest.mark.timeout(CHAOS_TIMEOUT)
def test_the_budget_model_holds_the_invariants_of_mod_02() -> None:
    """MOD-02: random sequences of purposes, header variants, gaps without
    header, 504 and time-outs in state unknown, foreign use, a changed q,
    restarts with the store kept, lost, missing or older; INV-31, INV-12,
    purpose priority, the ceilings, the stages, never a lock without header,
    state unknown ends, the book bounded (profile ci in every suite)."""
    run_model(BudgetMachine)


class _AgainstTheReference(BudgetMachine):
    compare_with_reference = True


@pytest.mark.chaos
@pytest.mark.timeout(CHAOS_TIMEOUT)
def test_the_model_check_compares_a_system_with_the_reference() -> None:
    """MOD-02, OA-T1b-S18: the comparison OA-2a uses for its gate (here the
    model against itself: every decision and view matches)."""
    run_state_machine_as_test(
        _AgainstTheReference,
        settings=settings(model_settings("MOD-02"), max_examples=10),
    )


# ------------------------------------------- the check catches broken gates
class _ReadsInTheReserve(BudgetModel):
    """M-59 of OA-2a: read purposes use the write reserve."""

    def decide(self, now: float, request: BudgetRequest) -> Admission:
        decision = super().decide(now, request)
        if decision.reason == "read_cap" and not self.in_flight:
            return Admission("admitted", decision.stage)
        return decision


class _ShortfallInOneSlot(BudgetModel):
    """M-61 of OA-2a: the shortfall goes into one slot (the oldest)."""

    def _reconcile(self, now: Fraction, available: int) -> None:
        shortfall = max(0, (self.quota - available) - self.book_total())
        if shortfall:
            self._book(now - (96 - 1) * SLOT_SECONDS, RECONCILED, shortfall)


class _WaitsAfterTimeOut(BudgetModel):
    """M-69 of OA-2a: state unknown does not end with a time-out."""

    def settle(self, now: float, ticket: int, answer: Answer) -> None:
        if answer.sent and answer.status is None:
            return
        super().settle(now, ticket, answer)


class _LocksWhileUnknown(BudgetModel):
    """A gate that waits for a header it never asks for ("Dauersperre")."""

    def decide(self, now: float, request: BudgetRequest) -> Admission:
        decision = super().decide(now, request)
        if self.unknown:
            return Admission("deferred", decision.stage, "total_cap")
        return decision


class _BooksFullWithoutStore(BudgetModel):
    """M-56 of OA-2a: a missing store books 0.8 q (and waits for a header)."""

    def restart(self, now: float, fate: StoreFate) -> None:
        super().restart(now, fate)
        if fate == "missing":
            self._book(Fraction(now), Purpose.UNCLASSIFIED, int(TOTAL_CAP * self.quota))


class _NoHysteresis(BudgetModel):
    def _stage(self, now: Fraction) -> Stage:
        self.stage = raw_stage(self.a_est(now) / self.quota)
        return self.stage


class _NoCriticalSpacing(BudgetModel):
    """A gate that forgets the spacing of probes in stage critical."""

    def decide(self, now: float, request: BudgetRequest) -> Admission:
        decision = super().decide(now, request)
        if decision.reason == "spacing" and request.purpose is Purpose.PROBE_USER:
            return Admission("admitted", decision.stage, None)
        return decision


def _scripted(
    system: type[BudgetModel], quota: int = 20, *, local: bool = False
) -> BudgetMachine:
    class Scripted(BudgetMachine):
        system_factory = staticmethod(lambda policy, now: system(policy, now))

    machine = Scripted()
    machine.set_up(quota=quota, local=local, main=900)
    return machine


def test_the_check_catches_reads_in_the_write_reserve() -> None:
    """MOD-02, OA-T1b-S19 (M-59 of OA-2a): the 16th read of q = 20 fails the
    read ceiling."""
    machine = _scripted(_ReadsInTheReserve)
    with pytest.raises(InvariantBroken, match="read-cap"):
        machine.requests_in_a_row(Purpose.POLL_SETTINGS, 16, "full")


def test_the_check_catches_a_shortfall_in_one_slot() -> None:
    """MOD-02, OA-T1b-S20 (M-61 of OA-2a): the reconciled shortfall must age
    slot by slot, not vanish two slots later."""
    machine = _scripted(_ShortfallInOneSlot, quota=100)
    machine.foreign_use("half")
    machine.restart("missing")
    machine.request(Purpose.POLL_CORE, Subset.ALL, "ok", "full")
    with pytest.raises(InvariantBroken, match="reconcile"):
        machine.advance(1800)


def test_the_check_catches_a_wait_that_outlives_a_time_out() -> None:
    """MOD-02, OA-T1b-S21 (M-69 of OA-2a): after a time-out in state unknown
    nothing may stay in flight."""
    machine = _scripted(_WaitsAfterTimeOut)
    machine.restart("missing")
    machine.hold(Purpose.POLL_CORE)
    with pytest.raises(InvariantBroken, match=r"unknown-ends.*still in flight"):
        machine.answer_held("timeout", "full")


def test_the_check_catches_a_lock_without_header() -> None:
    """MOD-02, OA-T1b-S22 ("nie Sperre ohne Header"): a gate that waits for a
    header it never asks for fails the quiet day (a lasting lock)."""
    machine = _scripted(_LocksWhileUnknown)
    machine.restart("stop")
    with pytest.raises(InvariantBroken, match="no-lock"):
        machine.quiet_day("full")


def test_the_check_catches_a_full_book_after_a_missing_store() -> None:
    """MOD-02, OA-T1b-S32 (M-56 of OA-2a): a start without store books
    nothing; a gate that books 0.8 q fails at once, before any header."""
    machine = _scripted(_BooksFullWithoutStore, quota=100)
    machine.request(Purpose.POLL_CORE, Subset.ALL, "ok", "full")
    with pytest.raises(InvariantBroken, match="fresh-start"):
        machine.restart("missing")
    machine = _scripted(BudgetModel, quota=100)
    machine.request(Purpose.POLL_CORE, Subset.ALL, "ok", "full")
    machine.restart("missing")
    assert "fresh-start" in machine.checked


def test_the_check_catches_stages_without_hysteresis() -> None:
    """MOD-02, OA-T1b-S23: rising to normal below 0.35 q fails the stages."""
    machine = _scripted(_NoHysteresis)
    machine.requests_in_a_row(Purpose.POLL_SETTINGS, 15, "full")
    machine.advance(3600)
    with pytest.raises(InvariantBroken, match="stages"):
        machine.advance(3600)


def test_the_model_check_runs_without_shrinking_into_a_fault_quickly() -> None:
    """MOD-02, OA-T1b-S24: hypothesis finds a broken gate in the profile ci
    (the read reserve fault) without a scripted sequence."""

    class Broken(BudgetMachine):
        system_factory = staticmethod(
            lambda policy, now: _ReadsInTheReserve(policy, now)
        )

    quick = settings(
        model_settings("MOD-02"), phases=(Phase.explicit, Phase.reuse, Phase.generate)
    )
    with pytest.raises(AssertionError):
        run_state_machine_as_test(Broken, settings=quick)


def _to_stage(model: BudgetModel, server: Server, left: int) -> float:
    """Bring a (q = 100) to `left` by foreign use; the gate learns it from the
    header of a write. Returns the next free time."""
    assert _cycle(model, server, T0, Purpose.WRITE).admitted
    server.foreign(T0 + 1, server.available(T0 + 1) - left)
    assert _cycle(model, server, T0 + 2, Purpose.WRITE).admitted
    return T0 + 3


def test_the_spacing_runs_per_purpose_whatever_the_subset() -> None:
    """MOD-02, OA-T1b-S33 (plan 3.7, review W1): in stage low poll_core with
    CORE shortly after poll_core with ALL waits for the spacing of the purpose."""
    model, server = _model(100)
    now = _to_stage(model, server, 25)
    assert model.view(now).stage is Stage.LOW
    assert _cycle(model, server, now, Purpose.POLL_CORE).admitted
    decision = model.decide(now + 60, BudgetRequest(Purpose.POLL_CORE, Subset.CORE))
    assert (decision.outcome, decision.reason) == ("deferred", "spacing")
    explicit = model.decide(now + 60, BudgetRequest(Purpose.EXPLICIT, Subset.SETTINGS))
    assert explicit.admitted


def test_a_skipped_explicit_refresh_counts_only_in_stage_critical() -> None:
    """MOD-02, OA-T1b-S34 (plan 3.7, review K4): explicit with ALL deferred in
    low counts no "explicit_refresh_skipped"; in critical it counts."""
    model, server = _model(100)
    now = _to_stage(model, server, 25)
    assert not model.admit(now, BudgetRequest(Purpose.EXPLICIT)).admitted
    assert "explicit_refresh_skipped" not in model.view(now).counters
    model, server = _model(100)
    now = _to_stage(model, server, 12)
    assert model.view(now).stage is Stage.CRITICAL
    assert not model.admit(now, BudgetRequest(Purpose.EXPLICIT)).admitted
    assert model.view(now).counters["explicit_refresh_skipped"] == 1


@pytest.mark.parametrize("local", [False, True], ids=["O", "OL"])
def test_the_fixed_tour_through_stage_critical(local: bool) -> None:
    """MOD-02, OA-T1b-S35 (review W3): independent of the examples of the
    profile ci, every suite runs the table in critical and exhausted for O and
    OL; the tour against the reference checks every claim of the machine."""
    machine = _AgainstTheReference()
    machine.set_up(quota=100, local=local, main=900)
    machine.critical_tour()
    assert machine.checked == set(machine.claims)
    broken = _scripted(_NoCriticalSpacing, quota=100, local=local)
    with pytest.raises(InvariantBroken, match=r"tour|spacing"):
        broken.critical_tour()


def _send(
    model: BudgetModel, now: float, request: BudgetRequest, available: int = 900
) -> Admission:
    decision = model.admit(now, request)
    if decision.admitted:
        answer = Answer(200, rate_headers("full", available, 87, 1000))
        model.settle(now, decision.ticket or 0, answer)
    return decision


@pytest.mark.parametrize(
    ("between", "after"),
    [
        ((("ratelimit", '"default";a=x;w=-1'), ("retry-after", "60")), DAY + 1),
        ((("ratelimit", '"default";a=900, "burst";a=0'),), DAY - 1),
    ],
    ids=["gateway", "burst"],
)
def test_only_a_429_that_pauses_counts_for_the_step(
    between: tuple[tuple[str, str], ...], after: int
) -> None:
    """MOD-02 (RV-Z4 F-1, F-1b, as the gate): the step of the access pause
    counts only a 429 that pauses; a burst-429 pauses nothing and does not
    keep the step for another day."""
    model, _ = _model(1000)
    held = model.admit(T0, BudgetRequest(Purpose.WRITE))
    model.settle(T0, held.ticket or 0, Answer(429))
    now = T0 + after
    held = model.admit(now, BudgetRequest(Purpose.WRITE))
    model.settle(now, held.ticket or 0, Answer(429, between))
    now = (model.view(now).paused_until or now) + 2
    held = model.admit(now, BudgetRequest(Purpose.WRITE))
    model.settle(now, held.ticket or 0, Answer(429))
    assert model.view(now).paused_until == now + ACCESS_PAUSE_FIRST


def test_pauses_follow_the_evidence_of_the_429() -> None:
    """MOD-02, OA-T1b-S36 (RV-OA-2a W3, W4): a 429 with a rate limit header
    that cannot be read pauses the gateway for Retry-After (plan 3.12); a 429
    without header pauses the access 300 s, never shorter than Retry-After,
    at most 1 h (OA-F-08)."""
    model, _ = _model(1000)
    held = model.admit(T0, BudgetRequest(Purpose.WRITE))
    broken = (("ratelimit", '"default";a=x;w=-1'), ("retry-after", "4319"))
    model.settle(T0, held.ticket or 0, Answer(429, broken))
    assert model.view(T0).paused_until == T0 + 4319
    model.restart(T0 + 1, "missing")
    assert model.view(T0 + 1).paused_until is None
    for asked, length in (("10", 300), ("1800", 1800), ("99999", 3600)):
        model, _ = _model(1000)
        held = model.admit(T0, BudgetRequest(Purpose.WRITE))
        model.settle(T0, held.ticket or 0, Answer(429, (("retry-after", asked),)))
        assert model.view(T0).paused_until == T0 + length


def test_a_reconciled_shortfall_never_holds_back_a_read_of_the_stage() -> None:
    """MOD-02, OA-T1b-S37 (RV-OA-2a K7): after a start with a = 100 of
    q = 1000 the shortfall is booked (estimate), but poll_core goes in stage
    critical (O) every 3 main intervals; a probe is one request (no window)."""
    model, _ = _model(1000, reading_window=30)
    assert _send(model, T0, BudgetRequest(Purpose.POLL_CORE), 100).admitted
    view = model.view(T0)
    assert view.book[RECONCILED] == 899
    assert view.stage is Stage.CRITICAL
    later = T0 + 3 * 900 - 30
    assert _send(model, later, BudgetRequest(Purpose.POLL_CORE), 120).admitted
    assert _send(model, later + 1, BudgetRequest(Purpose.PROBE_USER), 119).admitted
    probe = model.decide(later + 2, BudgetRequest(Purpose.PROBE_USER))
    assert probe.reason == "spacing"


def test_a_reading_is_one_cycle_of_requests() -> None:
    """MOD-02, OA-T1b-S38 (RV-OA-2a W2): requests with the mark of one
    reading share its spacing; unmarked ones only within the reading
    window; a second press of explicit later is spaced."""
    model, _ = _model(1000, reading_window=30)
    explicit = Purpose.EXPLICIT
    assert _send(model, T0, BudgetRequest(explicit, reading=1)).admitted
    assert _send(model, T0 + 100, BudgetRequest(explicit, reading=1)).admitted
    assert model.decide(T0 + 200, BudgetRequest(explicit, reading=2)).reason == (
        "spacing"
    )
    assert _send(model, T0 + 900, BudgetRequest(explicit)).admitted
    assert _send(model, T0 + 920, BudgetRequest(explicit)).admitted
    assert model.decide(T0 + 1000, BudgetRequest(explicit)).reason == "spacing"


def test_a_side_reading_takes_not_the_slot_of_the_cycle() -> None:
    """MOD-02, TOR-Z4 (W-1 of RV-Z3): in stage critical a side reading of the
    settings without a mark goes when the slot is due, and the cycle 10 s
    later as well (a marked reading is spaced from the last marked one); the
    next side reading waits for the spacing from the last reading of either
    kind, the next cycle for the spacing from cycle 2."""
    model, _ = _model(1000, reading_window=30)
    settings, spacing, critical = Purpose.POLL_SETTINGS, CRITICAL_SETTINGS_SPACING, 100
    assert _send(model, T0, BudgetRequest(settings, reading=1), critical).admitted
    assert model.view(T0).stage is Stage.CRITICAL
    side = T0 + spacing
    assert _send(model, side, BudgetRequest(settings), critical).admitted
    assert _send(
        model, side + 10, BudgetRequest(settings, reading=2), critical
    ).admitted
    later = side + 100
    assert model.decide(later, BudgetRequest(settings)).reason == "spacing"
    cycle = BudgetRequest(settings, reading=3)
    assert model.decide(side + 10 + spacing / 2, cycle).reason == "spacing"
