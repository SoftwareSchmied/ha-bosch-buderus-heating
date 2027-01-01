"""MOD-02: the model check of the daily quota (plan 8.4, 3.7, INV-12, INV-31).

`BudgetMachine` drives a budget system (tests/models/budget_model.py,
protocol BudgetSystem) through random sequences: requests of every purpose
and subset, answers with full, missing, broken, unordered, split, upper-case
and alias headers and headers without a known rule, 404 with header, 5xx,
504, time-outs, requests stopped before sending, 429 with and without
header, burst-429, foreign use of the bucket, a changed q, held requests,
restarts with the store kept, lost by a crash, missing or brought back from
a backup, and quiet days (liveness).

The server side is the GCRA bucket of the simulator
(tests/helpers/open_web_api_server.py, class Bucket); the machine keeps its
own ledger of every request sent. The invariants are checked on what the
system answers, not on its inside, so the gate of OA-2a passes the same
run through an adapter:

    class GateBudget(BudgetMachine):
        system_factory = staticmethod(lambda policy, now: GateAdapter(...))
        compare_with_reference = True   # same decisions as the model

    def test_gate_budget():  # docstring: MOD-02
        run_model(GateBudget)

Checked (IDs in `claims`): INV-31 (own requests per sliding 24 h within
0.8 q, also over restarts; at most one request in flight), INV-12 (no
request during a pause after 429; no 429 of our own making while the gate
knew the bucket), read purposes within 0.75 q and probe_recovery never in
the write reserve, discovery within 0.2 q, purpose priority, the admission
table and the time-based spacing (per purpose, whatever the subset), the
stages with hysteresis, a_est never above the smallest reported value,
never a lock without header (liveness), a start without store books nothing
(poll_core at once), state "unknown" ends with every answer and time-out,
the reconciliation spreads the shortfall over the day, the book stays
bounded.

`critical_tour()` is a fixed run (no randomness) through the stages
critical and exhausted; with the comparison to the reference it checks
every claim (tests OA-T1b-S35 for O and OL).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Callable
from fractions import Fraction
from typing import ClassVar, Final

from hypothesis import strategies as st
from hypothesis.stateful import initialize, invariant, precondition, rule

from tests.helpers.open_web_api_server import Bucket
from tests.models.budget_model import (
    ACCESS_PAUSE_MAX,
    BOOK_SLOTS,
    DAY,
    DISCOVERY_CAP,
    HEADERLESS_2XX_LIMIT,
    HYSTERESIS,
    NOT_IN_STAGE,
    PAUSED,
    READ_CAP,
    READ_PURPOSES,
    SLOT_SECONDS,
    SLOTS_PER_DAY,
    SPACING,
    STAGE_FLOOR,
    STAGES,
    STORE_DELAY,
    STORE_FATES,
    TOTAL_CAP,
    WRITE_TARGET,
    Admission,
    Answer,
    BudgetModel,
    BudgetPolicy,
    BudgetRequest,
    BudgetSystem,
    BudgetView,
    Purpose,
    RateHeaders,
    Stage,
    StoreFate,
    Subset,
    admission_rule,
    is_due,
    parse_rate_headers,
    slot_of,
    stage_after,
)
from tests.models.framework import ModelMachine

START: Final = 100_000.0
QUOTAS: Final = (20, 40, 100, 1000)
# Header variants the server can send (plan 8.1 "Header voll, fehlend,
# kaputt, ungeordnet, ohne erkennbare Regel"; alias r; negative values).
USABLE_MODES: Final = ("full", "unordered", "split", "upper", "alias")
UNUSABLE_MODES: Final = ("missing", "broken", "negative", "unknown")
HEADER_MODES: Final = USABLE_MODES + UNUSABLE_MODES
OUTCOMES: Final = (
    "ok",
    "ok",
    "ok",
    "not_found",
    "server_error",
    "offline",
    "timeout",
    "not_sent",
    "edge_429",
    "burst_429",
)
ADVANCES: Final = (1, 30, 61, 300, 900, 1800, 3600, 4 * 3600, 13 * 3600, 25 * 3600)
LIVENESS_LIMIT: Final = 27 * 3600  # caps drain in 24 h + a slot; pauses <= 1 h
A_EST_TOLERANCE: Final = Fraction(1)

SystemFactory = Callable[[BudgetPolicy, float], BudgetSystem]


def rate_headers(
    mode: str, available: int, wait: int, quota: int
) -> tuple[tuple[str, str], ...]:
    """RateLimit and RateLimit-Policy of a gateway answer in a variant."""
    if mode == "missing":
        return ()
    if mode == "broken":
        return (
            ("ratelimit", '"default";a=x;w=-1, burst;;'),
            ("ratelimit-policy", "q=;w"),
        )
    if mode == "negative":
        return (("ratelimit", f'"default";a=-{available + 1};w={wait}'),)
    if mode == "unknown":
        return (
            ("ratelimit", '"other";a=5;w=1'),
            ("ratelimit-policy", '"other";q=5;w=1'),
        )
    if mode == "unordered":
        return (
            ("ratelimit-policy", f'burst;w=1;q=10, "default";w={DAY};q={quota}'),
            ("ratelimit", f'burst;w=1;a=9, "default";w={wait};a={available}'),
        )
    if mode == "split":
        return (
            ("ratelimit", f'"default";a={available};w={wait}'),
            ("ratelimit", '"burst";a=9;w=1'),
            ("ratelimit-policy", f'"default";q={quota};w={DAY}'),
            ("ratelimit-policy", '"burst";q=10;w=1'),
        )
    if mode == "upper":
        return (
            ("RateLimit", f'"DEFAULT";a={available};w={wait}, "Burst";a=9;w=1'),
            ("RateLimit-Policy", f'"Default";q={quota};w={DAY}'),
        )
    if mode == "alias":
        return (
            ("ratelimit", f'"default";r={available};w={wait};t={wait}'),
            ("ratelimit-policy", f'"default";q={quota};w={DAY}'),
        )
    return (
        ("ratelimit", f'"default";a={available};w={wait}, "burst";a=9;w=1'),
        ("ratelimit-policy", f'"default";q={quota};w={DAY}, "burst";q=10;w=1'),
    )


class Server:
    """The bucket "default" of one gateway (the simulator's GCRA bucket)."""

    def __init__(self, quota: int, now: float) -> None:
        self.bucket = Bucket("default", quota, DAY, now)

    @property
    def quota(self) -> int:
        return self.bucket.quota

    def available(self, now: float) -> int:
        return self.bucket.state(now)[0]

    def foreign(self, now: float, count: int) -> int:
        taken = max(0, min(count, self.available(now)))
        if taken:
            self.bucket.consume_foreign(now, taken)
        return taken

    def change_quota(self, quota: int, now: float) -> None:
        used = self.quota - self.available(now)
        self.bucket = Bucket("default", quota, DAY, now)
        if quota > used > 0:
            self.bucket.take(now, used)
        elif used >= quota:
            self.bucket.take(now, quota)

    def answer(self, now: float, outcome: str, mode: str) -> tuple[Answer, bool]:
        """(the answer, True if it is a 429 of the bucket "default")."""
        if outcome == "not_sent":
            return Answer.not_sent(), False
        if outcome == "edge_429":
            return Answer(429, (("retry-after", "120"),)), False
        if outcome == "burst_429" and self.bucket.can_take(now):
            # Only the burst rule is broken; with "default" empty the gateway
            # answers with the 429 of "default" (below), never a=1 it lacks.
            left, wait = self.bucket.state(now)
            headers = (
                ("ratelimit", f'"default";a={left};w={wait}, "burst";a=0;w=1'),
                (
                    "ratelimit-policy",
                    f'"default";q={self.quota};w={DAY}, "burst";q=10;w=1',
                ),
                ("retry-after", "1"),
            )
            return Answer(429, headers), False
        if not self.bucket.can_take(now):
            retry = self.bucket.retry_after(now)
            headers = rate_headers(mode, 0, retry, self.quota)
            return Answer(429, (*headers, ("retry-after", str(retry)))), True
        self.bucket.take(now)
        if outcome in ("ok", "not_found"):
            left, wait = self.bucket.state(now)
            status = 200 if outcome == "ok" else 404
            return Answer(status, rate_headers(mode, left, wait, self.quota)), False
        if outcome == "timeout":
            return Answer.timeout(), False
        return Answer(504 if outcome == "offline" else 503), False


class Ledger:
    """Every request the system sent, with the ones its store may have lost.

    Prefix sums of the requests the store cannot have lost (all and per
    purpose) keep the window queries quick; losing rebuilds them.
    """

    def __init__(self) -> None:
        self.times: list[float] = []
        self.purposes: list[Purpose] = []
        self.lost: list[bool] = []
        self._rebuild()

    def _rebuild(self) -> None:
        self._known = [0]
        self._by = {purpose: [0] for purpose in Purpose}
        for purpose, lost in zip(self.purposes, self.lost, strict=True):
            self._count(purpose, lost)

    def _count(self, purpose: Purpose, lost: bool) -> None:
        self._known.append(self._known[-1] + (not lost))
        for kind, sums in self._by.items():
            sums.append(sums[-1] + (kind is purpose and not lost))

    def add(self, now: float, purpose: Purpose) -> None:
        self.times.append(now)
        self.purposes.append(purpose)
        self.lost.append(False)
        self._count(purpose, False)

    def lose_since(self, since: float) -> None:
        """Requests from `since` on may be missing in the store."""
        for index in range(bisect.bisect_left(self.times, since), len(self.times)):
            self.lost[index] = True
        self._rebuild()

    def known(self, end: float, purpose: Purpose | None = None) -> int:
        """Sent requests in (end - 24 h, end] the store cannot have lost."""
        low = bisect.bisect_right(self.times, end - DAY)
        high = bisect.bisect_right(self.times, end)
        sums = self._known if purpose is None else self._by[purpose]
        return sums[high] - sums[low]

    def sent_after(self, start: float, end: float) -> int:
        """Requests in (max(start, end - DAY), end]."""
        low = bisect.bisect_right(self.times, max(start, end - DAY))
        return bisect.bisect_right(self.times, end) - low


def stage_band_holds(stage: Stage, share: Fraction) -> bool:
    """A stage fits a share whatever came before: not below its floor and not
    so high that it should have risen (floor of the better stage + 0.05 q)."""
    if share < STAGE_FLOOR[stage] and stage is not Stage.EXHAUSTED:
        return False
    index = STAGES.index(stage)
    return index == 0 or share < STAGE_FLOOR[STAGES[index - 1]] + HYSTERESIS


class BudgetMachine(ModelMachine):
    """MOD-02 over any BudgetSystem (default: the reference model)."""

    model_id: ClassVar[str] = "MOD-02"
    claims: ClassVar[dict[str, str]] = {
        "INV-31": "own requests per sliding 24 h <= 0.8 q, also over restarts",
        "INV-31-single": "at most one request at a time, also in state unknown",
        "INV-12": "no request during a pause after 429",
        "INV-12-own": "no 429 of our own making while the gate knew the bucket",
        "read-cap": "read purposes end at 0.75 q; probe_recovery never in the reserve",
        "discovery-cap": "discovery <= 0.2 q",
        "priority": "a write is admitted whenever a read is",
        "table": "admission per purpose and stage (plan 3.7)",
        "spacing": "time-based minimum spacing since the start",
        "stages": "stages from a_est with hysteresis",
        "a-est": "a_est never above the smallest reported value",
        "no-lock": "never a lock without header: poll_core comes back",
        "unknown-ends": "state unknown and the wait end with every answer and time-out",
        "unknown": "unknown after every start until a usable header",
        "unusable": "three 2xx without usable header: own book, q from the pin",
        "quota": "q from the policy header, the pin without headers",
        "reconcile": "the shortfall is booked and spread over the day",
        "book-bounded": "the book keeps at most 96 + 1 quarter-hour slots",
        "reference": "the system decides as the reference model",
        "fresh-start": "a start without store books nothing: poll_core goes at once",
        "tour": "the fixed run through critical gives the answers of the table",
    }
    system_factory: ClassVar[SystemFactory] = staticmethod(
        lambda policy, now: BudgetModel(policy, now)
    )
    # Compare every decision and view with the reference model (for OA-2a).
    compare_with_reference: ClassVar[bool] = False
    # The reading window of the policy (0: each request is a reading).
    reading_window: ClassVar[int] = 0
    # Check the stage after each call exactly (stage_after of the last seen
    # stage); off, only the path-free band of the hysteresis is checked.
    exact_stage_path: ClassVar[bool] = True

    def __init__(self) -> None:
        super().__init__()
        self.now = START
        self.policy = BudgetPolicy()
        self.server = Server(self.policy.quota, self.now)
        self.system: BudgetSystem = BudgetModel(self.policy, self.now)
        self.reference: BudgetModel | None = None
        self.ledger = Ledger()
        self.held: tuple[int, BudgetRequest, int | None] | None = None
        self._fresh_lineage()
        self.quota_history: list[tuple[float, frozenset[int]]] = [
            (self.now, frozenset({self.policy.quota}))
        ]
        self.quotas_allowed: set[int] = {self.policy.quota}
        self.gateway_pause = -math.inf
        self.access_pause = -math.inf
        self.last_edge_429 = -math.inf
        self.excused = False
        self.backup_at: float | None = None
        self.readings = 0

    def _fresh_lineage(self) -> None:
        """What a start forgets (expectations of the harness)."""
        self.expect_unknown = True
        self.headerless_2xx = 0
        # The tightest a the bucket can hold after the reports since the start:
        # (value, time) of a mirror run from every report, each request sent
        # since then taking a token (min over the reports, kept as one value
        # because each step is monotone), or None before the first report.
        self.bound: tuple[Fraction, float] | None = None
        self.quota_seen: int = 0
        self.last_admitted: dict[Purpose, float] = {}
        # TOR-Z4: the start and the mark of the last marked reading.
        self.last_marked_at: dict[Purpose, float] = {}
        self.last_marks: dict[Purpose, int] = {}
        self.last_stage: Stage | None = None
        self.reconciled: tuple[float, int] | None = None
        self.started = self.now

    # ------------------------------------------------------------- set-up
    @initialize(
        quota=st.sampled_from(QUOTAS),
        local=st.booleans(),
        main=st.sampled_from((900, 1800)),
    )
    def set_up(self, quota: int, local: bool, main: int) -> None:
        self.policy = BudgetPolicy(
            quota=quota,
            main_interval=main,
            local_values=local,
            reading_window=type(self).reading_window,
        )
        self.server = Server(quota, self.now)
        self.system = type(self).system_factory(self.policy, self.now)
        if self.compare_with_reference:
            self.reference = BudgetModel(self.policy, self.now)
        self.quota_history = [(self.now, frozenset({quota}))]
        self.quotas_allowed = {quota}
        self.step(f"set_up(q={quota}, local={local}, main={main})")
        self._observe("set_up")

    # ------------------------------------------------------------ helpers
    def _view(self) -> BudgetView:
        view = self.system.view(self.now)
        if self.reference is not None:
            expected = self.reference.view(self.now)
            for name in ("stage", "unknown", "headers_unusable", "in_flight", "quota"):
                self.check(
                    "reference",
                    getattr(view, name) == getattr(expected, name),
                    f"{name}: {getattr(view, name)} != {getattr(expected, name)}",
                )
            self.check(
                "reference",
                abs(view.book_total - expected.book_total) <= 1
                and abs(view.a_est - expected.a_est) <= A_EST_TOLERANCE,
                f"book {view.book_total}/{expected.book_total}, "
                f"a_est {view.a_est}/{expected.a_est}",
            )
        return view

    def _decide(self, request: BudgetRequest) -> Admission:
        decision = self.system.decide(self.now, request)
        if self.reference is not None:
            expected = self.reference.decide(self.now, request)
            self._same(decision, expected, request)
        return decision

    def _same(
        self, got: Admission, expected: Admission, request: BudgetRequest
    ) -> None:
        self.check(
            "reference",
            (got.outcome, got.stage) == (expected.outcome, expected.stage),
            f"{request}: {got.outcome}/{got.stage} "
            f"!= {expected.outcome}/{expected.stage}",
        )

    def _observe(self, label: str) -> BudgetView:
        """Look at the system after each call (checks that need every step)."""
        view = self._view()
        share = view.a_est / view.quota
        self.check(
            "stages",
            stage_band_holds(view.stage, share),
            f"{label}: stage {view.stage} at a_est/q = {float(share):.4f}",
        )
        if self.exact_stage_path:
            expected = stage_after(self.last_stage, share)
            self.check(
                "stages",
                view.stage is expected,
                f"{label}: stage {view.stage}, expected {expected} after "
                f"{self.last_stage} at a_est/q = {float(share):.4f}",
            )
        self.last_stage = view.stage
        self.check("INV-31-single", view.in_flight <= 1, f"{view.in_flight} in flight")
        self.check(
            "book-bounded",
            view.book_slots <= BOOK_SLOTS,
            f"{view.book_slots} slots kept",
        )
        self.check(
            "unknown", view.unknown is self.expect_unknown, f"{label}: {view.unknown}"
        )
        unusable = self.headerless_2xx >= HEADERLESS_2XX_LIMIT
        self.check(
            "unusable",
            view.headers_unusable is unusable,
            f"{label}: {view.headers_unusable} after {self.headerless_2xx} 2xx",
        )
        self.check(
            "quota",
            view.quota in self.quotas_allowed,
            f"q {view.quota} not in {sorted(self.quotas_allowed)}",
        )
        if not view.headers_unusable and self.bound is not None:
            bound = self._bound_now()
            self.check(
                "a-est",
                view.a_est <= bound + A_EST_TOLERANCE,
                f"a_est {float(view.a_est):.3f} above {float(bound):.3f}",
            )
        if self.reconciled is not None:
            at, shortfall = self.reconciled
            crossed = slot_of(self.now) - slot_of(at)
            per_slot = -(-shortfall // SLOTS_PER_DAY)
            kept = shortfall - max(0, crossed - 1) * per_slot
            own = self.ledger.sent_after(at, self.now)
            self.check(
                "reconcile",
                view.book_total >= own + kept,
                f"book {view.book_total} < own {own} + shortfall left {kept} "
                f"of {shortfall} ({crossed} slots later)",
            )
        return view

    def _bucket_quota(self) -> int:
        """The largest q the system may refill with (lenient after a change)."""
        return max(self.quota_seen, *self.quotas_allowed)

    def _bound_now(self) -> Fraction:
        quota = self._bucket_quota()
        if self.bound is None:
            return Fraction(quota)
        value, at = self.bound
        refill = (Fraction(self.now) - Fraction(at)) * quota / DAY
        return min(Fraction(quota), value + refill)

    def _write_over(self, quota: int) -> bool:
        """The write target as the system must see it at least (its book
        holds every request the store cannot have lost)."""
        writes = self.ledger.known(self.now, Purpose.WRITE)
        return writes > WRITE_TARGET * quota

    @staticmethod
    def _spacing_key(request: BudgetRequest) -> Purpose | None:
        """Plan 3.7: the spacing runs per purpose, whatever the subset; of
        explicit only the full query has one (kept apart from the model's
        spacing_key on purpose, so the check does not share a fault)."""
        if request.purpose is Purpose.EXPLICIT:
            return Purpose.EXPLICIT if request.subset is Subset.ALL else None
        return request.purpose

    def _same_reading(self, request: BudgetRequest, key: Purpose) -> bool:
        """Part of the reading before (plan 3.7 "Lesung"; kept apart from the
        model's same_reading): the same mark, or unmarked within the reading
        window; a probe never."""
        last = self.last_admitted.get(key)
        if last is None or key in (Purpose.PROBE_USER, Purpose.PROBE_RECOVERY):
            return False
        if request.reading is not None:
            return self.last_marks.get(key) == request.reading
        return self.now - last < self.policy.reading_window

    def _cap(self, share: Fraction, quota: int, count: int) -> bool:
        return count + 1 <= share * quota

    def _check_admitted(
        self, request: BudgetRequest, decision: Admission, before: BudgetView
    ) -> None:
        """Every rule a request admitted now must satisfy."""
        now = self.now
        self.check(
            "INV-12",
            now >= self.gateway_pause and now >= self.access_pause,
            f"{request.purpose} admitted at {now} during a pause until "
            f"{max(self.gateway_pause, self.access_pause)}",
        )
        self.check(
            "stages",
            decision.stage is before.stage,
            f"admitted with stage {decision.stage}, shown {before.stage}",
        )
        spacing = admission_rule(
            request, decision.stage, self.policy, self._write_over(before.quota)
        )
        self.check("table", spacing is not None, f"{request} in stage {decision.stage}")
        assert spacing is not None
        key = self._spacing_key(request)
        last = None if key is None else self.last_admitted.get(key)
        # TOR-Z4: a marked reading is spaced from the last marked one.
        if key is not None and request.reading is not None:
            last = self.last_marked_at.get(key)
        same = key is not None and self._same_reading(request, key)
        self.check(
            "spacing",
            same or is_due(last, spacing, self.policy, now),
            f"{request} {now - (last or 0):.0f} s after the last, spacing {spacing}",
        )
        quota = before.quota
        known = self.ledger.known(now)
        self.check(
            "INV-31",
            self._cap(TOTAL_CAP, quota, known),
            f"{known} known own requests in 24 h before one more, q {quota}",
        )
        if request.purpose in READ_PURPOSES:
            self.check(
                "read-cap",
                self._cap(READ_CAP, quota, known),
                f"{request.purpose}: {known} own requests in 24 h, q {quota}",
            )
        if request.purpose is Purpose.DISCOVERY:
            found = self.ledger.known(now, Purpose.DISCOVERY)
            self.check(
                "discovery-cap",
                self._cap(DISCOVERY_CAP, quota, found),
                f"{found} discovery requests in 24 h, q {quota}",
            )
        if key is not None and not same:
            self.last_admitted[key] = now
            if request.reading is not None:
                self.last_marked_at[key] = now
                self.last_marks[key] = request.reading

    def _admit(self, request: BudgetRequest) -> Admission:
        before = self._observe(f"before {request.purpose}")
        decision = self.system.admit(self.now, request)
        # RV-Z4 F-2: the time a system waited before it sent passes for the
        # machine and the reference alike.
        self.now = self.now if decision.at is None else decision.at
        if self.reference is not None:
            expected = self.reference.admit(self.now, request)
            self._same(decision, expected, request)
            ticket = expected.ticket
        else:
            ticket = None
        if decision.admitted:
            self._check_admitted(request, decision, before)
            self.held = (decision.ticket or 0, request, ticket)
        self._observe(f"admit {request.purpose}: {decision.outcome}")
        return decision

    def _settle(self, answer: Answer, own_429: bool) -> None:
        assert self.held is not None
        ticket, request, reference_ticket = self.held
        self.held = None
        before = self._view()
        self.system.settle(self.now, ticket, answer)
        if self.reference is not None and reference_ticket is not None:
            self.reference.settle(self.now, reference_ticket, answer)
        if answer.sent:
            self.ledger.add(self.now, request.purpose)
            if self.bound is not None:
                # Every request sent costs a token at most; none below empty.
                self.bound = (max(Fraction(0), self._bound_now() - 1), self.now)
        reading = parse_rate_headers(answer.headers) if answer.sent else None
        usable = reading is not None and reading.available is not None
        self._expect_after_answer(answer, reading, usable, own_429)
        after = self._observe(f"settle {answer.status}")
        if usable and self.reconciled is None and before.unknown:
            assert reading is not None and reading.available is not None
            wanted = max(before.book_total + 1, after.quota - reading.available)
            self.check(
                "reconcile",
                after.book_total == wanted,
                f"book {after.book_total} after the first header, expected {wanted} "
                f"(book {before.book_total} + 1, q {after.quota} "
                f"- a {reading.available})",
            )
            self.reconciled = (self.now, after.book_total - (before.book_total + 1))
        self.check("unknown-ends", after.in_flight == 0, "a request still in flight")
        probe = self._decide(BudgetRequest(Purpose.WRITE))
        self.check("unknown-ends", probe.outcome != "wait", "the next request waits")

    def _expect_after_answer(
        self, answer: Answer, reading: RateHeaders | None, usable: bool, own_429: bool
    ) -> None:
        if not answer.sent:
            return
        if own_429:
            self.check(
                "INV-12-own",
                self.excused,
                "a 429 of the bucket though the gate knew it (no foreign use, "
                "no lost store, headers usable)",
            )
        if usable:
            assert reading is not None and reading.available is not None
            self.expect_unknown = False
            self.headerless_2xx = 0
            if reading.quota is not None:
                self._quota(reading.quota)
            self.quota_seen = max(self.quota_seen, *self.quotas_allowed)
            reported = Fraction(reading.available)
            if self.bound is not None:
                reported = min(self._bound_now(), reported)
            self.bound = (reported, self.now)
            self.excused = False
        elif answer.status is not None and 200 <= answer.status < 300:
            self.headerless_2xx += 1
            if self.headerless_2xx >= HEADERLESS_2XX_LIMIT:
                self._quota(self.policy.quota)
                self.excused = True
        if answer.status == 429:
            retry = next(
                (int(value) for name, value in answer.headers if name == "retry-after"),
                None,
            )
            lines = {name.lower() for name, _ in answer.headers}
            if reading is None and not lines & {"ratelimit", "ratelimit-policy"}:
                # The edge: at least 300 s, never shorter than Retry-After
                # (at most 1 h).
                length = min(ACCESS_PAUSE_MAX, max(300, retry or 0))
                self.access_pause = max(self.access_pause, self.now + length)
                self.last_edge_429 = self.now
            elif reading is None or reading.broken_rules() != {"burst"}:
                # A header from the API server, readable or not: the gateway.
                assert retry is not None
                self.gateway_pause = max(self.gateway_pause, self.now + retry)

    def _quota(self, quota: int) -> None:
        self._allow({quota})

    def _allow(self, quotas: set[int]) -> None:
        self.quotas_allowed = set(quotas)
        self.quota_history.append((self.now, frozenset(quotas)))

    def _quotas_since(self, since: float) -> set[int]:
        """Every q the store can hold if it lost what came after `since`."""
        values: set[int] = set()
        earlier: frozenset[int] = frozenset()
        for at, quotas in self.quota_history:
            if at >= since:
                values |= quotas
            else:
                earlier = quotas
        return values | earlier

    def _request_cycle(
        self, request: BudgetRequest, outcome: str, mode: str
    ) -> Admission:
        decision = self._admit(request)
        if decision.admitted:
            answer, own_429 = self.server.answer(self.now, outcome, mode)
            self._settle(answer, own_429)
        self.now += 1
        return decision

    # --------------------------------------------------------------- rules
    @precondition(lambda self: self.held is None)
    @rule(
        purpose=st.sampled_from(list(Purpose)),
        subset=st.sampled_from(list(Subset)),
        outcome=st.sampled_from(OUTCOMES),
        mode=st.sampled_from(HEADER_MODES + USABLE_MODES),
    )
    def request(
        self, purpose: Purpose, subset: Subset, outcome: str, mode: str
    ) -> None:
        self.step(f"request({purpose}, {subset}, {outcome}, {mode}) at {self.now}")
        self._request_cycle(BudgetRequest(purpose, subset), outcome, mode)

    @precondition(lambda self: self.held is None)
    @rule(
        purpose=st.sampled_from(list(Purpose)),
        count=st.integers(min_value=2, max_value=40),
        mode=st.sampled_from((*USABLE_MODES, "missing")),
        marked=st.booleans(),
    )
    def requests_in_a_row(
        self, purpose: Purpose, count: int, mode: str, marked: bool = False
    ) -> None:
        """A cycle of requests; marked: all with one mark of the reading."""
        self.step(
            f"requests_in_a_row({purpose}, {count}, {mode}, {marked}) at {self.now}"
        )
        self.readings += 1
        reading = self.readings if marked else None
        for _ in range(count):
            self._request_cycle(BudgetRequest(purpose, reading=reading), "ok", mode)

    @precondition(lambda self: self.held is None)
    @rule(purpose=st.sampled_from(list(Purpose)))
    def hold(self, purpose: Purpose) -> None:
        self.step(f"hold({purpose}) at {self.now}")
        self._admit(BudgetRequest(purpose))

    @precondition(lambda self: self.held is not None)
    @rule(purpose=st.sampled_from(list(Purpose)))
    def request_while_held(self, purpose: Purpose) -> None:
        self.step(f"request_while_held({purpose}) at {self.now}")
        before = self._observe("while held")
        decision = self.system.admit(self.now, BudgetRequest(purpose))
        if self.reference is not None:
            self._same(
                decision,
                self.reference.admit(self.now, BudgetRequest(purpose)),
                BudgetRequest(purpose),
            )
        self.check(
            "INV-31-single",
            not decision.admitted,
            f"a second request admitted while one is in flight ({before.in_flight})",
        )

    @precondition(lambda self: self.held is not None)
    @rule(outcome=st.sampled_from(OUTCOMES), mode=st.sampled_from(HEADER_MODES))
    def answer_held(self, outcome: str, mode: str) -> None:
        self.step(f"answer_held({outcome}, {mode}) at {self.now}")
        self.now += 1
        answer, own_429 = self.server.answer(self.now, outcome, mode)
        self._settle(answer, own_429)

    def _time_out_held(self) -> None:
        if self.held is not None:
            self.now += 60
            answer, own_429 = self.server.answer(self.now, "timeout", "full")
            self._settle(answer, own_429)

    @rule(seconds=st.sampled_from(ADVANCES))
    def advance(self, seconds: int) -> None:
        self.step(f"advance({seconds}) at {self.now}")
        if seconds >= 60:
            self._time_out_held()
        self.now += seconds
        self._observe(f"advance {seconds}")

    @rule(count=st.sampled_from(("one", "five", "half", "all")))
    def foreign_use(self, count: str) -> None:
        quota = self.server.quota
        amount = {"one": 1, "five": 5, "half": quota // 2, "all": quota}[count]
        self._foreign(amount)

    @rule(quota=st.sampled_from(QUOTAS))
    def change_quota(self, quota: int) -> None:
        self.step(f"change_quota({quota}) at {self.now}")
        if quota != self.server.quota:
            self.server.change_quota(quota, self.now)
            self.excused = True

    @rule()
    def take_backup(self) -> None:
        self.step(f"take_backup() at {self.now}")
        self.system.take_backup(self.now)
        if self.reference is not None:
            self.reference.take_backup(self.now)
        self.backup_at = self.now

    @rule(fate=st.sampled_from(STORE_FATES))
    def restart(self, fate: StoreFate) -> None:
        self.step(f"restart({fate}) at {self.now}")
        if self.held is not None:
            # The request may have gone out; the store never saw its answer.
            self.ledger.add(self.now, self.held[1].purpose)
            self.ledger.lose_since(self.now)
            self.held = None
        if fate == "crash":
            self.ledger.lose_since(self.now - STORE_DELAY)
            self._allow(self._quotas_since(self.now - STORE_DELAY))
        elif fate == "missing" or (fate == "backup" and self.backup_at is None):
            self.ledger.lose_since(-math.inf)
            self._allow({self.policy.quota})
        elif fate == "backup":
            assert self.backup_at is not None
            self.ledger.lose_since(self.backup_at - STORE_DELAY)
            self._allow(
                self._quotas_since(self.backup_at - STORE_DELAY) | {self.policy.quota}
            )
        if fate != "stop":
            self.excused = True
        if fate in ("missing", "backup"):
            self.gateway_pause = -math.inf
        self.system.restart(self.now, fate)
        if self.reference is not None:
            self.reference.restart(self.now, fate)
        self._fresh_lineage()
        self._observe(f"restart {fate}")
        if fate == "missing" or (fate == "backup" and self.backup_at is None):
            self._check_fresh_start()

    def _check_fresh_start(self) -> None:
        """M-56: a start without store books nothing and locks nothing:
        poll_core goes at once (book empty, state unknown, single flight),
        unless an access pause (at most 1 h, in cloud_pauses) still runs."""
        decision = self._decide(BudgetRequest(Purpose.POLL_CORE))
        in_access_pause = self.now < self.last_edge_429 + ACCESS_PAUSE_MAX
        self.check(
            "fresh-start",
            decision.admitted or (decision.reason == PAUSED and in_access_pause),
            f"poll_core {decision.outcome} ({decision.reason}) right after a start "
            "without store",
        )

    @rule(mode=st.sampled_from(("full", "missing")))
    def quiet_day(self, mode: str) -> None:
        """No lock without header: with time alone poll_core comes back."""
        self.step(f"quiet_day({mode}) at {self.now}")
        self._time_out_held()
        request = BudgetRequest(Purpose.POLL_CORE)
        start = self.now
        admitted = False
        while not admitted and self.now - start <= LIVENESS_LIMIT:
            admitted = self._decide(request).admitted
            self._observe("quiet day")
            if not admitted:
                self.now += SLOT_SECONDS
        self.check(
            "no-lock",
            admitted,
            f"poll_core not admitted for {LIVENESS_LIMIT} s ({mode} headers)",
        )
        self._request_cycle(request, "ok", mode)

    def _foreign(self, amount: int) -> int:
        taken = self.server.foreign(self.now, amount)
        self.step(f"foreign use of {amount} took {taken} at {self.now}")
        if taken:
            self.excused = True
        return taken

    def critical_tour(self) -> None:
        """A fixed run through the stages critical and exhausted (plan 3.7).

        Independent of the examples of the profile ci, every suite runs the
        table in critical for O and OL (as set up: q = 100) and the steps
        after it: a 429 of our own after foreign use, a start without store,
        a quiet day. Every answer is checked against the table, so a system of
        any system_factory passes the same steps (scripted(...).critical_tour()).
        """
        assert self.server.quota == 100, "the tour is set for q = 100"
        local = self.policy.local_values
        core_o = ("admitted", None) if not local else ("deferred", NOT_IN_STAGE)
        core_again = ("deferred", SPACING) if not local else ("deferred", NOT_IN_STAGE)
        self._expect(Purpose.DISCOVERY, ("admitted", None))
        self._expect(Purpose.WRITE, ("admitted", None))
        self._foreign(self.server.available(self.now) - 14)
        self._expect(Purpose.WRITE, ("admitted", None))
        self._expect_stage(Stage.CRITICAL)
        self._expect(Purpose.POLL_CORE, core_o)
        self._expect(Purpose.POLL_CORE, core_again)
        self._expect(Purpose.POLL_CORE, core_again, Subset.CORE)
        for purpose in (
            Purpose.POLL_SETTINGS,
            Purpose.PROBE_USER,
            Purpose.PROBE_RECOVERY,
        ):
            self._expect(purpose, ("admitted", None))
            self._expect(purpose, ("deferred", SPACING))
        for purpose, subset in (
            (Purpose.RECORDING, Subset.ALL),
            (Purpose.EXPLICIT, Subset.ALL),
            (Purpose.EXPLICIT, Subset.SETTINGS),
            (Purpose.DISCOVERY, Subset.CORE),
            (Purpose.UNCLASSIFIED, Subset.ALL),
        ):
            self._expect(purpose, ("deferred", NOT_IN_STAGE), subset)
        self._expect(Purpose.WRITE, ("admitted", None))
        self._expect_stage(Stage.CRITICAL)
        self.advance(3 * self.policy.main_interval)
        self._expect(Purpose.POLL_CORE, core_o)
        self._expect(Purpose.PROBE_USER, ("admitted", None))
        self._foreign(self.server.available(self.now))
        self._expect(Purpose.WRITE, ("admitted", None))
        self._expect_stage(Stage.EXHAUSTED)
        self._expect(Purpose.WRITE, ("deferred", PAUSED))
        self.restart("missing")
        self.quiet_day("full")

    def _expect(
        self,
        purpose: Purpose,
        wanted: tuple[str, str | None],
        subset: Subset = Subset.ALL,
    ) -> None:
        decision = self._request_cycle(BudgetRequest(purpose, subset), "ok", "full")
        self.a_write_goes_where_a_read_goes()
        outcome, reason = wanted
        self.check(
            "tour",
            decision.outcome == outcome
            and (reason is None or decision.reason == reason),
            f"{purpose}/{subset} in stage {decision.stage}: {decision.outcome} "
            f"({decision.reason}), expected {outcome} ({reason})",
        )

    def _expect_stage(self, stage: Stage) -> None:
        shown = self._observe(f"tour stage {stage}").stage
        self.check("tour", shown is stage, f"stage {shown}, expected {stage}")

    # ---------------------------------------------------------- invariants
    @invariant()
    def a_write_goes_where_a_read_goes(self) -> None:
        write = self._decide(BudgetRequest(Purpose.WRITE))
        known = self.ledger.known(self.now)
        quota = self.system.view(self.now).quota
        for purpose in sorted(READ_PURPOSES | {Purpose.PROBE_USER}):
            for subset in Subset:
                decision = self._decide(BudgetRequest(purpose, subset))
                if not decision.admitted:
                    continue
                self.check(
                    "priority",
                    write.admitted,
                    f"{purpose}/{subset} admitted, "
                    f"write {write.outcome} ({write.reason})",
                )
                if purpose is Purpose.PROBE_RECOVERY:
                    self.check(
                        "read-cap",
                        self._cap(READ_CAP, quota, known),
                        "probe_recovery would use the write reserve "
                        f"({known} of q {quota})",
                    )
