"""Reference model of the daily quota of the Open Web API (plan 3.7, MOD-02).

The BudgetModel is written from the plan alone and imports nothing of the
integration: it is the reference the request gate of package OA-2a
(gcra.py, request_gate.py) is checked against. It models one gateway (the
scope of the gate) in steps; time is the steady time of the test in seconds.

What it keeps (plan 3.7 "Budgetmodell"):

- the GCRA mirror of the server bucket "default": a_est(t) = min(q,
  a_base + (t - t_base) * q / w) - requests in flight; a usable header sets
  a_base = min(a, mirror - 1), so a late header never shows more budget; an
  answer without a usable header books one token; the mirror never falls
  below 0 (a bucket holds no debt, so a later header is not held down);
- the own request book: quarter-hour slots per purpose over a sliding day;
  the running slot is kept as well (BOOK_SLOTS = 96 + 1), so the book never
  forgets a request younger than 24 h (an exact sliding window, INV-31);
- the ceilings (own requests only, a reconciled shortfall never holds a
  read back): all own requests <= 0.8 q, read purposes (all but write and
  probe_user) end at 0.75 q (the write reserve 0.05 q, never for
  probe_recovery), discovery <= 0.2 q, a write target exceeded (over
  0.15 q) stretches poll_core as in stage low;
- the stages from a_est with hysteresis (normal >= 0.30 q, low 0.15-0.30 q,
  critical 0.05-0.15 q, exhausted < 0.05 q; back 0.05 q above the bound);
- admission per purpose and stage (the table of plan 3.7) with time-based
  minimum spacing per purpose (any subset) since the last admitted reading
  since the start; due from "spacing - half the wake interval"; a reading
  is the requests with the same mark of the producer, or unmarked ones
  within the reading window of the policy; a probe is always one request;
  a marked reading is spaced from the last marked one, an unmarked one from
  the last reading of either kind (TOR-Z4: a side reading never takes the
  slot of the cycle); a request is checked and stamped at the time it goes
  out, after any wait before sending (TOR-Z5 F-3; the model check asks
  the model at that time, see Admission.at);
- at most one request at a time (single flight, also in state "unknown");
- state "unknown" after every start until the first usable header; that
  header reconciles: shortfall = max(0, (q - a) - own book), spread evenly
  over the 96 slots of the last day so it ages like real entries (it counts
  in the own book of headers_unusable, not in the ceilings);
- three 2xx answers in a row without a usable header: only the own book
  counts, with q from the pin (headers_unusable);
- pauses: the gateway pause after a 429 of "default" or a 429 with a
  rate limit header but no recognisable broken rule, readable or not (for
  Retry-After); the access pause after a 429 without header (300 s, doubled
  up to 1 h, never shorter than Retry-After; the step falls to 0 after a
  good answer or 24 h without a 429 that pauses); a burst-429 pauses
  nothing and does not count for the step (RV-Z4 F-1b);
- the store: pauses at once, the book and the header state at most 60 s
  late; a restart reloads it ("stop": written first; "crash": the last 60 s
  may be lost; "missing": nothing; "backup": an older copy).

The interface for the gate of OA-2a is the protocol BudgetSystem: the
model check tests/models/budget_machine.py drives any system with it and
checks the invariants of MOD-02 on what the system answers; an adapter of
the gate passes the same run (and, with compare_with_reference, the same
decisions as this model).
"""

from __future__ import annotations

import copy
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from fractions import Fraction
from typing import Final, Literal, Protocol


class Purpose(StrEnum):
    """The purposes of plan 3.7 (parameter purpose of admit())."""

    WRITE = "write"
    EXPLICIT = "explicit"
    POLL_CORE = "poll_core"
    POLL_SETTINGS = "poll_settings"
    DISCOVERY = "discovery"
    RECORDING = "recording"
    PROBE_USER = "probe_user"
    PROBE_RECOVERY = "probe_recovery"
    UNCLASSIFIED = "unclassified"


class Subset(StrEnum):
    """What a request reads: everything, only the core set or only settings
    (explicit in stage low reads only settings, discovery only the core set)."""

    ALL = "all"
    CORE = "core"
    SETTINGS = "settings"


class Stage(StrEnum):
    NORMAL = "normal"
    LOW = "low"
    CRITICAL = "critical"
    EXHAUSTED = "exhausted"


STAGES: Final = (Stage.NORMAL, Stage.LOW, Stage.CRITICAL, Stage.EXHAUSTED)
# Lower bound of each stage as a share of q, and the hysteresis.
STAGE_FLOOR: Final = {
    Stage.NORMAL: Fraction(30, 100),
    Stage.LOW: Fraction(15, 100),
    Stage.CRITICAL: Fraction(5, 100),
    Stage.EXHAUSTED: Fraction(0),
}
HYSTERESIS: Final = Fraction(5, 100)

# Ceilings as shares of q per sliding 24 h (plan 3.7 "Obergrenzen").
TOTAL_CAP: Final = Fraction(80, 100)
READ_CAP: Final = Fraction(75, 100)
WRITE_TARGET: Final = Fraction(15, 100)
DISCOVERY_CAP: Final = Fraction(20, 100)
RESERVE_PURPOSES: Final = frozenset({Purpose.WRITE, Purpose.PROBE_USER})
READ_PURPOSES: Final = frozenset(Purpose) - RESERVE_PURPOSES
# Order in the waiting line: write first (plan 3.7 step 4); the order of the
# other purposes is the model's choice (the plan names only write first).
RANK: Final = {
    Purpose.WRITE: 0,
    Purpose.PROBE_USER: 1,
    Purpose.EXPLICIT: 2,
    Purpose.POLL_CORE: 3,
    Purpose.POLL_SETTINGS: 4,
    Purpose.PROBE_RECOVERY: 5,
    Purpose.DISCOVERY: 6,
    Purpose.RECORDING: 7,
    Purpose.UNCLASSIFIED: 8,
}
QUEUE_LIMIT: Final = 16

DAY: Final = 86_400
SLOT_SECONDS: Final = 900
SLOTS_PER_DAY: Final = DAY // SLOT_SECONDS  # 96
# The running slot is kept besides the 96 of the day: a request at the end of
# a slot stays in the book until it is 24 h old.
BOOK_SLOTS: Final = SLOTS_PER_DAY + 1
RECONCILED: Final = "reconciled"  # book key of a reconciled shortfall
HEADERLESS_2XX_LIMIT: Final = 3
ACCESS_PAUSE_FIRST: Final = 300
ACCESS_PAUSE_MAX: Final = 3600
FALLBACK_RETRY_AFTER: Final = 60
STORE_DELAY: Final = 60  # the book is written at most this late
CRITICAL_SETTINGS_SPACING: Final = 3600
CRITICAL_PROBE_SPACING: Final = 1800

# Reasons of a decision.
PAUSED: Final = "paused"
NOT_IN_STAGE: Final = "stage"
SPACING: Final = "spacing"
TOTAL: Final = "total_cap"
READ: Final = "read_cap"
DISCOVERY: Final = "discovery_cap"
BUSY: Final = "busy"

StoreFate = Literal["stop", "crash", "missing", "backup"]
STORE_FATES: Final[tuple[StoreFate, ...]] = ("stop", "crash", "missing", "backup")


@dataclass(frozen=True, slots=True)
class BudgetPolicy:
    """What the registry row and the read plan give the gate (plan 3.7/3.9).

    quota and window are the pin (fallback q = 1000, w = 86400 s of the
    specification); main_interval is the main interval of the read plan
    (O: 15 min, OL: 30 min); local_values is true in OL (main values come
    locally, so stage critical reads no poll_core).
    """

    quota: int = 1000
    window: int = DAY
    main_interval: int = 900
    wake_interval: int = 60
    local_values: bool = False
    # Seconds an unmarked request still belongs to the reading begun before
    # it (the gate: 30 s, at most half the wake interval); 0: each request is
    # a reading of its own.
    reading_window: int = 0


@dataclass(frozen=True, slots=True)
class BudgetRequest:
    purpose: Purpose
    subset: Subset = Subset.ALL
    # The mark of the reading (one cycle of several requests) from the producer.
    reading: int | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """What came back for a request: sent=False if it was stopped before it
    was sent; status None is a time-out after sending."""

    status: int | None = 200
    headers: tuple[tuple[str, str], ...] = ()
    sent: bool = True

    @classmethod
    def timeout(cls) -> Answer:
        return cls(status=None)

    @classmethod
    def not_sent(cls) -> Answer:
        return cls(status=None, sent=False)


@dataclass(frozen=True, slots=True)
class Admission:
    outcome: Literal["admitted", "deferred", "wait"]
    stage: Stage
    reason: str | None = None
    ticket: int | None = None
    # The time of the decision if the system waited before it (the burst
    # wait of the gate, RV-Z4 F-2, TOR-Z5 F-3): when an admitted request
    # went out or a waited one was held back; None: at the time it was asked.
    at: float | None = None

    @property
    def admitted(self) -> bool:
        return self.outcome == "admitted"


@dataclass(frozen=True, slots=True)
class BudgetView:
    """What a budget system shows of itself (diagnosis of the gate)."""

    stage: Stage
    a_est: Fraction
    quota: int
    unknown: bool
    headers_unusable: bool
    in_flight: int
    book_total: int
    book: Mapping[str, int]
    book_slots: int
    paused_until: float | None
    counters: Mapping[str, int] = field(default_factory=dict)


class BudgetSystem(Protocol):
    """A budget system under test: the reference model or the gate of OA-2a.

    The model check calls only these methods. Time is the steady time of the
    test in seconds; it never goes back. A system keeps its store itself:
    restart() says what happened to it, take_backup() takes the copy that a
    later restart(now, "backup") brings back.
    """

    def decide(self, now: float, request: BudgetRequest) -> Admission:
        """The decision admit() would give now, without taking anything."""

    def admit(self, now: float, request: BudgetRequest) -> Admission:
        """Admit (a ticket, one request in flight), defer, or wait (busy)."""

    def settle(self, now: float, ticket: int, answer: Answer) -> None:
        """The answer of an admitted request (also a time-out or not sent)."""

    def restart(self, now: float, fate: StoreFate) -> None:
        """Home Assistant starts again; requests in flight are gone."""

    def take_backup(self, now: float) -> None:
        """Keep a copy of the store as a backup would."""

    def view(self, now: float) -> BudgetView: ...


# --------------------------------------------------------------- headers
@dataclass(frozen=True, slots=True)
class RateHeaders:
    """The usable entries of RateLimit and RateLimit-Policy.

    limits: rule -> (available a, seconds until the next token w or None);
    policies: rule -> (quota q, window w or None). Names are lower case.
    """

    limits: Mapping[str, tuple[int, int | None]]
    policies: Mapping[str, tuple[int, int | None]]

    @property
    def available(self) -> int | None:
        entry = self.limits.get("default")
        return None if entry is None else entry[0]

    @property
    def quota(self) -> int | None:
        entry = self.policies.get("default")
        return None if entry is None or entry[0] <= 0 else entry[0]

    @property
    def window(self) -> int | None:
        entry = self.policies.get("default")
        return None if entry is None or not entry[1] else entry[1]

    def broken_rules(self) -> frozenset[str]:
        """The rules with nothing left (a = 0)."""
        return frozenset(name for name, (left, _) in self.limits.items() if left == 0)


_TOKEN = re.compile(r"[a-z*][a-z0-9_\-.*:/%!#$&'+^`|~]*")
_INTEGER = re.compile(r"\d{1,15}")
_NUMERIC = ("a", "r", "w", "q", "t")


def _split(text: str, separator: str) -> list[str]:
    """Split outside quoted strings."""
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    for char in text:
        if char == '"':
            quoted = not quoted
        if char == separator and not quoted:
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _entry(member: str, first: tuple[str, ...]) -> tuple[str, int, int | None] | None:
    """(name, first value, w) of one list member, None if it is unusable."""
    parts = _split(member, ";")
    name = parts[0].strip()
    if len(name) >= 2 and name[0] == name[-1] == '"':
        name = name[1:-1]
    name = name.lower()
    if not _TOKEN.fullmatch(name):
        return None
    params: dict[str, str] = {}
    for part in parts[1:]:
        key, separator, value = part.strip().partition("=")
        key = key.strip().lower()
        if not key:
            continue
        if key in _NUMERIC:
            value = value.strip()
            if not separator or not _INTEGER.fullmatch(value):
                return None  # a non-integer or negative value: unusable
        params.setdefault(key, value.strip())
    head = next((params[key] for key in first if key in params), None)
    if head is None:
        return None
    seconds = params.get("w")
    return name, int(head), None if seconds is None else int(seconds)


def _entries(text: str, first: tuple[str, ...]) -> dict[str, tuple[int, int | None]]:
    found: dict[str, tuple[int, int | None]] = {}
    for member in _split(text, ","):
        if not member.strip():
            continue
        entry = _entry(member, first)
        if entry is None:
            continue
        name, value, seconds = entry
        # A rule named twice: the smaller value counts (never more budget).
        if name not in found or value < found[name][0]:
            found[name] = (value, seconds)
    return found


def parse_rate_headers(headers: Iterable[tuple[str, str]]) -> RateHeaders | None:
    """Read RateLimit and RateLimit-Policy as plan 3.7 says; never raises.

    A list of structured fields (RFC 9651): entries with or without quotes,
    in any order, several lines joined, unknown parameters ignored; a
    non-integer or negative value makes its entry unusable; in RateLimit "a"
    is available (alias "r"), "w" seconds until the next token, "t" only for
    the diagnosis; in RateLimit-Policy "q" is the quota and "w" the window;
    names in any case. None means "no header": no RateLimit line or no
    usable entry in it.
    """
    try:
        limits: list[str] = []
        policies: list[str] = []
        for name, value in headers:
            key = str(name).strip().lower()
            if key == "ratelimit":
                limits.append(str(value))
            elif key == "ratelimit-policy":
                policies.append(str(value))
        rules = _entries(", ".join(limits), ("a", "r"))
        if not rules:
            return None
        return RateHeaders(rules, _entries(", ".join(policies), ("q",)))
    except Exception:  # the parser never raises: an error is "no header"
        return None


# ------------------------------------------------------------ pure rules
def raw_stage(share: Fraction) -> Stage:
    """The stage of a share of q without history."""
    for stage in STAGES:
        if share >= STAGE_FLOOR[stage]:
            return stage
    return Stage.EXHAUSTED


def stage_after(previous: Stage | None, share: Fraction) -> Stage:
    """The stage after the share a_est / q, with hysteresis.

    Below the floor of the stage it falls at once (to the stage of the share);
    a better stage only from its floor + 0.05 q on.
    """
    if previous is None or share < STAGE_FLOOR[previous]:
        return raw_stage(share)
    for stage in STAGES[: STAGES.index(previous)]:
        if share >= STAGE_FLOOR[stage] + HYSTERESIS:
            return stage
    return previous


def admission_rule(
    request: BudgetRequest,
    stage: Stage,
    policy: BudgetPolicy,
    write_target_exceeded: bool = False,
) -> int | None:
    """The table "Zulassung je Zweck und Stufe" of plan 3.7.

    None: not admitted in this stage; otherwise the minimum spacing in
    seconds since the last admitted request of this purpose (0: none).
    """
    purpose, subset = request.purpose, request.subset
    main = policy.main_interval
    if stage is Stage.EXHAUSTED:
        return None
    if purpose is Purpose.WRITE:
        return 0
    if purpose is Purpose.EXPLICIT:
        if stage is Stage.NORMAL:
            return main if subset is Subset.ALL else 0
        return 0 if stage is Stage.LOW and subset is Subset.SETTINGS else None
    if purpose is Purpose.POLL_CORE:
        if stage is Stage.NORMAL:
            return 2 * main if write_target_exceeded else 0
        if stage is Stage.LOW:
            return 2 * main
        return None if policy.local_values else 3 * main
    if purpose is Purpose.POLL_SETTINGS:
        return CRITICAL_SETTINGS_SPACING if stage is Stage.CRITICAL else 0
    if purpose is Purpose.DISCOVERY:
        if stage is Stage.NORMAL:
            return 0
        return 0 if stage is Stage.LOW and subset is Subset.CORE else None
    if purpose in (Purpose.PROBE_USER, Purpose.PROBE_RECOVERY):
        return CRITICAL_PROBE_SPACING if stage is Stage.CRITICAL else 0
    # recording, unclassified: only in stage normal.
    return 0 if stage is Stage.NORMAL else None


def is_due(last: float | None, spacing: int, policy: BudgetPolicy, now: float) -> bool:
    """Due from "spacing - half the wake interval" on (wake jitter)."""
    if not spacing or last is None:
        return True
    return Fraction(now) - Fraction(last) >= spacing - Fraction(policy.wake_interval, 2)


def spacing_key(request: BudgetRequest) -> Purpose | None:
    """The key of the minimum spacing: the purpose (plan 3.7: "je Zweck und
    Stufe ... seit der letzten zugelassenen Lesung"), whatever the subset;
    for explicit only the full query has a spacing, so only it counts."""
    if request.purpose is Purpose.EXPLICIT and request.subset is not Subset.ALL:
        return None
    return request.purpose


PROBES: Final = frozenset({Purpose.PROBE_USER, Purpose.PROBE_RECOVERY})


def same_reading(
    request: BudgetRequest,
    last: Fraction | None,
    last_mark: int | None,
    policy: BudgetPolicy,
    now: Fraction,
) -> bool:
    """Whether a request belongs to the last admitted reading of its key (no
    spacing of its own): the same mark of the producer, or unmarked within
    the reading window; a probe is exactly one request (never)."""
    if last is None or request.purpose in PROBES:
        return False
    if request.reading is not None:
        return request.reading == last_mark
    return now - last < policy.reading_window


def serve_order(
    waiting: Sequence[BudgetRequest], limit: int = QUEUE_LIMIT
) -> tuple[list[BudgetRequest], list[BudgetRequest]]:
    """(order of service, deferred): the first `limit` waiting requests by
    rank of purpose (write first), FIFO within a rank; the rest is deferred."""
    kept = list(waiting[:limit])
    return sorted(kept, key=lambda item: RANK[item.purpose]), list(waiting[limit:])


def slot_of(now: float) -> int:
    return math.floor(Fraction(now) / SLOT_SECONDS)


# ------------------------------------------------------------------ model
@dataclass(slots=True)
class _Store:
    slots: dict[int, Counter[str]]
    a_base: Fraction
    t_base: Fraction
    quota: int
    window: int
    gateway_pause_until: Fraction | None


@dataclass(slots=True)
class _CloudPauses:
    """The access pause lives in cloud_pauses: it outlives every store fate."""

    until: Fraction | None = None
    step: int = 0
    last_429: Fraction | None = None


class BudgetModel:
    """The reference model; implements BudgetSystem."""

    def __init__(self, policy: BudgetPolicy | None = None, now: float = 0) -> None:
        self.policy = policy or BudgetPolicy()
        self._cloud = _CloudPauses()
        self._persisted: _Store | None = None
        self._backup: _Store | None = None
        self._dirty_since: Fraction | None = None
        self._next_ticket = 1
        self.counters: Counter[str] = Counter()
        self._load(Fraction(now), None)

    # -- start and store
    def _load(self, now: Fraction, stored: _Store | None) -> None:
        if stored is None:
            self.slots: dict[int, Counter[str]] = {}
            self.quota = self.policy.quota
            self.window = self.policy.window
            self.a_base = Fraction(self.quota)
            self.t_base = now
            self.gateway_pause_until: Fraction | None = None
        else:
            stored = copy.deepcopy(stored)
            self.slots = stored.slots
            self.quota, self.window = stored.quota, stored.window
            self.a_base, self.t_base = stored.a_base, stored.t_base
            self.gateway_pause_until = stored.gateway_pause_until
        self.in_flight: dict[int, BudgetRequest] = {}
        self.last_admitted: dict[Purpose, Fraction] = {}
        # TOR-Z4: the start and the mark of the last marked reading.
        self.last_marked: dict[Purpose, tuple[Fraction, int]] = {}
        self.unknown = True
        self.headerless_2xx = 0
        self.headers_unusable = False
        self.stage: Stage | None = None
        self._dirty_since = None

    def _snapshot(self) -> _Store:
        return _Store(
            copy.deepcopy(self.slots),
            self.a_base,
            self.t_base,
            self.quota,
            self.window,
            self.gateway_pause_until,
        )

    def _flush(self) -> None:
        self._persisted = self._snapshot()
        self._dirty_since = None

    def _flush_when_due(self, now: Fraction) -> None:
        """The delayed write (at most STORE_DELAY late) fires before now."""
        if self._dirty_since is not None and now >= self._dirty_since + STORE_DELAY:
            self._flush()

    def _changed(self, now: Fraction) -> None:
        if self._dirty_since is None:
            self._dirty_since = now

    def _save_pause(self) -> None:
        """Pauses are written at once (plan 3.17); the first write of the
        store takes everything (earlier than needed is allowed)."""
        if self._persisted is None:
            self._persisted = self._snapshot()
        self._persisted.gateway_pause_until = self.gateway_pause_until

    def restart(self, now: float, fate: StoreFate) -> None:
        moment = Fraction(now)
        self._flush_when_due(moment)
        if fate == "stop":
            self._flush()
        elif fate == "missing":
            self._persisted = None
        elif fate == "backup":
            self._persisted = copy.deepcopy(self._backup)
        self.counters = Counter()
        self._load(moment, self._persisted)

    def take_backup(self, now: float) -> None:
        self._flush_when_due(Fraction(now))
        self._backup = copy.deepcopy(self._persisted)

    # -- time
    def _age(self, now: Fraction) -> None:
        oldest = slot_of(now) - BOOK_SLOTS + 1
        for slot in [slot for slot in self.slots if slot < oldest]:
            del self.slots[slot]
        if self.gateway_pause_until is not None and now >= self.gateway_pause_until:
            self.gateway_pause_until = None
        cloud = self._cloud
        if cloud.until is not None and now >= cloud.until:
            cloud.until = None
        if cloud.last_429 is not None and now - cloud.last_429 >= DAY:
            cloud.step = 0

    def book_total(self) -> int:
        return sum(sum(slot.values()) for slot in self.slots.values())

    def book_of(self, key: str) -> int:
        return sum(slot[key] for slot in self.slots.values())

    def _mirror(self, now: Fraction) -> Fraction:
        refill = (now - self.t_base) * self.quota / self.window
        return min(Fraction(self.quota), self.a_base + refill)

    def a_est(self, now: float) -> Fraction:
        moment = Fraction(now)
        if self.headers_unusable:
            return Fraction(self.quota - self.book_total() - len(self.in_flight))
        return self._mirror(moment) - len(self.in_flight)

    def _stage(self, now: Fraction) -> Stage:
        self.stage = stage_after(self.stage, self.a_est(now) / self.quota)
        return self.stage

    def _paused_until(self) -> Fraction | None:
        pauses = [
            p for p in (self.gateway_pause_until, self._cloud.until) if p is not None
        ]
        return max(pauses) if pauses else None

    # -- decisions
    def decide(self, now: float, request: BudgetRequest) -> Admission:
        moment = Fraction(now)
        self._flush_when_due(moment)
        self._age(moment)
        stage = self._stage(moment)
        if self._paused_until() is not None:
            return Admission("deferred", stage, PAUSED)
        write_over = self.book_of(Purpose.WRITE) > WRITE_TARGET * self.quota
        spacing = admission_rule(request, stage, self.policy, write_over)
        if spacing is None:
            return Admission("deferred", stage, NOT_IN_STAGE)
        # Own requests only: a reconciled shortfall is an estimate and never
        # holds back a read the stage lets through.
        own = self.book_total() - self.book_of(RECONCILED)
        after = own + len(self.in_flight) + 1
        if after > TOTAL_CAP * self.quota:
            return Admission("deferred", stage, TOTAL)
        if request.purpose in READ_PURPOSES and after > READ_CAP * self.quota:
            return Admission("deferred", stage, READ)
        if (
            request.purpose is Purpose.DISCOVERY
            and self.book_of(Purpose.DISCOVERY) + 1 > DISCOVERY_CAP * self.quota
        ):
            return Admission("deferred", stage, DISCOVERY)
        key = spacing_key(request)
        last = None if key is None else self.last_admitted.get(key)
        marked = None if key is None else self.last_marked.get(key)
        mark = None if marked is None else marked[1]
        # TOR-Z4: a marked reading is spaced from the last marked one.
        since = last if request.reading is None else marked and marked[0]
        if not same_reading(request, last, mark, self.policy, moment) and not is_due(
            since, spacing, self.policy, moment
        ):
            return Admission("deferred", stage, SPACING)
        if self.in_flight:
            return Admission("wait", stage, BUSY)
        return Admission("admitted", stage)

    def admit(self, now: float, request: BudgetRequest) -> Admission:
        decision = self.decide(now, request)
        if decision.outcome == "deferred":
            self.counters[f"deferred:{request.purpose}:{decision.reason}"] += 1
            # Plan 3.7: in stage critical an explicit refresh is answered
            # without a request and counted.
            if request.purpose is Purpose.EXPLICIT and decision.stage is Stage.CRITICAL:
                self.counters["explicit_refresh_skipped"] += 1
        if not decision.admitted:
            return decision
        ticket = self._next_ticket
        self._next_ticket += 1
        self.in_flight[ticket] = request
        key = spacing_key(request)
        marked = None if key is None else self.last_marked.get(key)
        if key is not None and not same_reading(
            request,
            self.last_admitted.get(key),
            None if marked is None else marked[1],
            self.policy,
            Fraction(now),
        ):
            self.last_admitted[key] = Fraction(now)
            if request.reading is not None:
                self.last_marked[key] = (Fraction(now), request.reading)
        if request.purpose is Purpose.UNCLASSIFIED:
            self.counters["unclassified"] += 1
        return Admission("admitted", decision.stage, ticket=ticket)

    def settle(self, now: float, ticket: int, answer: Answer) -> None:
        moment = Fraction(now)
        self._flush_when_due(moment)
        request = self.in_flight.pop(ticket)
        if not answer.sent:
            return  # stopped before sending: the ticket goes, nothing booked
        self._age(moment)
        self._book(moment, request.purpose, 1)
        reading = parse_rate_headers(answer.headers)
        status = answer.status
        mirror = self._mirror(moment)
        # This request took a token; the bucket never holds less than none.
        booked = max(Fraction(0), mirror - 1)
        if reading is not None and reading.available is not None:
            if reading.quota is not None:
                self.quota = reading.quota
                self.window = reading.window or self.window
            observed = Fraction(reading.available)
            first = self.unknown
            self.a_base = observed if first else min(observed, booked)
            self.t_base = moment
            self.unknown = False
            self.headerless_2xx = 0
            self.headers_unusable = False
            if first:
                self._reconcile(moment, reading.available)
        else:
            # A sent request without a usable header costs one token.
            self.a_base, self.t_base = booked, moment
            if status is not None and 200 <= status < 300:
                self.headerless_2xx += 1
                if self.headerless_2xx >= HEADERLESS_2XX_LIMIT:
                    self.headers_unusable = True
                    self.quota = self.policy.quota
        self._pauses(moment, status, reading, answer.headers)
        self._stage(moment)

    def _book(self, now: Fraction, key: str, count: int) -> None:
        self.slots.setdefault(slot_of(now), Counter())[key] += count
        self._changed(now)

    def _reconcile(self, now: Fraction, available: int) -> None:
        """Shortfall = max(0, (q - a) - own book), spread over the 96 slots of
        the last day (the newest slots take the remainder)."""
        shortfall = max(0, (self.quota - available) - self.book_total())
        if not shortfall:
            return
        base, rest = divmod(shortfall, SLOTS_PER_DAY)
        current = slot_of(now)
        for age in range(SLOTS_PER_DAY):
            count = base + (1 if age < rest else 0)
            if count:
                slot = self.slots.setdefault(current - age, Counter())
                slot[RECONCILED] += count
        self._changed(now)

    def _pauses(
        self,
        now: Fraction,
        status: int | None,
        reading: RateHeaders | None,
        headers: tuple[tuple[str, str], ...],
    ) -> None:
        cloud = self._cloud
        if status == 429:
            if reading is not None and reading.broken_rules() == {"burst"}:
                return  # burst-429: the client repeats once, no pause
            self._rate_limited(now)
            if reading is None and not _has_rate_lines(headers):
                # No header (network edge): pause of the access, 300 s doubled
                # per step, never shorter than Retry-After, at most 1 h.
                asked = _retry_after_header(headers) or 0
                first = ACCESS_PAUSE_FIRST * 2**cloud.step
                length = min(max(first, asked), ACCESS_PAUSE_MAX)
                cloud.step += 1
                cloud.until = now + length
                return
            if reading is None:
                # A rate limit header without a readable rule comes from the
                # API server: this gateway pauses (plan 3.12).
                wait = _retry_after_header(headers) or FALLBACK_RETRY_AFTER
                self.gateway_pause_until = now + wait
                self._save_pause()
                return
            broken = reading.broken_rules()
            self.gateway_pause_until = now + _retry_after(headers, reading, broken)
            self._save_pause()
        elif status is not None and 200 <= status < 300:
            cloud.step = 0

    def _rate_limited(self, now: Fraction) -> None:
        """A 429 that pauses (the access or the gateway) is the last 429 for
        the step of the access pause (RV-Z4 F-1b, as the gate): a burst-429
        pauses nothing and does not count; _age lets the step fall to 0 24 h
        after the last one."""
        self._cloud.last_429 = now

    def view(self, now: float) -> BudgetView:
        moment = Fraction(now)
        self._flush_when_due(moment)
        self._age(moment)
        stage = self._stage(moment)
        book: Counter[str] = Counter()
        for slot in self.slots.values():
            book.update(slot)
        paused = self._paused_until()
        return BudgetView(
            stage=stage,
            a_est=self.a_est(moment),
            quota=self.quota,
            unknown=self.unknown,
            headers_unusable=self.headers_unusable,
            in_flight=len(self.in_flight),
            book_total=self.book_total(),
            book=dict(book),
            book_slots=len(self.slots),
            paused_until=None if paused is None else float(paused),
            counters=dict(self.counters),
        )


def _retry_after(
    headers: tuple[tuple[str, str], ...], reading: RateHeaders, broken: frozenset[str]
) -> int:
    """Retry-After gives the length; else the longest w of the broken rules."""
    asked = _retry_after_header(headers)
    if asked is not None:
        return asked
    waits = [reading.limits[name][1] or 0 for name in broken]
    return max(waits, default=0) or FALLBACK_RETRY_AFTER


def _retry_after_header(headers: tuple[tuple[str, str], ...]) -> int | None:
    for name, value in headers:
        if name.strip().lower() == "retry-after" and _INTEGER.fullmatch(value.strip()):
            return int(value.strip())
    return None


def _has_rate_lines(headers: tuple[tuple[str, str], ...]) -> bool:
    """A RateLimit or RateLimit-Policy line, readable or not."""
    return any(
        name.strip().lower() in ("ratelimit", "ratelimit-policy") for name, _ in headers
    )
