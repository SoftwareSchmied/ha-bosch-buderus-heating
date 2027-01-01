"""The request gate (Plan 3.7, 3.3; package OA-2a): the one owner of budget,
pauses and cooldowns of a cloud with a quota.

Every request of such a cloud needs a ticket::

    async with gate.admit(scope, path, "GET", Purpose.POLL_CORE) as ticket:
        ...  # send exactly this request

``scope`` is a gateway, or an access for the endpoints of the platform
without a gateway. ``admit`` raises ``RequestDeferred`` (as ``HeldBack``
with its reason) when the request is not let through: nothing is sent, the
caller keeps its old values. The transport hears every answer through
``observe(scope, headers, status)`` (the header listener of the client) and
refuses a request without an open ticket (``require_ticket`` as its request
guard, R-3, INV-29). An answer belongs to the open ticket of the request
(also ``GET /gateways``, which the client reports for the platform).

Order of an admission:

1. Path and method stand in the positive list, the PUT list or the list of
   the platform, else the refusal of the policy (``PathNotOffered``).
2. The pause of the access (429 without a header: all accesses of this
   gate, 300 s doubled per step but never shorter than ``Retry-After``, at
   most 1 h), the pause of the gateway (429 of the
   daily rule or with a header without a recognisable broken rule, for
   ``Retry-After``) or the cooldown of a written path (only on the
   server's evidence).
3. Purpose and level after the table of the policy, then the own book
   (own requests only; a reconciled shortfall never holds a read back)
   against the limits: all own requests at most 0.8 q in 24 h, the reading
   purposes end at 0.75 q (the write reserve is only for ``write`` and
   ``probe_user``), discovery at most 0.2 q; then the minimum spacing since
   the last admitted reading of the purpose, due from "spacing
   - half the wake interval" against jitter (an explicit refresh of the
   settings is no reading). A reading is one cycle of several bulk
   queries: the producer marks its requests (``admit(reading=...)``);
   unmarked requests within 30 s (at most half the wake interval) of the
   first belong to it (``set_cadence(reading_seconds=0)``: every request
   is a reading); a probe is always a reading of its own. A marked reading
   is spaced from the last marked one, an unmarked one from the last
   reading of either kind (TOR-Z4): a side reading without a mark counts
   in the book and starts a reading of its own, but never takes the slot
   of the marked readings (the cycle).
4. Single flight: at most one request per scope at a time; waiting ones are
   served by the rank of their purpose (``write`` first), first come first
   served within a rank, at most 16 waiting, a read waits at most 30 s.
5. Burst: a bulk query of n paths needs n tokens of the burst bucket (from
   the header, else 10 per second); the gate waits for them.

Budget: a GCRA mirror of the daily rule per gateway (gcra.py). Every sent
request takes one token (never below none); a usable header then aligns it
(``a_est = min(a, mirror)``, so a late header never shows more budget).
After every start a scope is in the state "unknown" (the stored TAT is only
an estimate of the level): the first usable header is taken as it is, and
the deficit ``max(0, (q - a) - own book of 24 h)`` is spread evenly over the
96 slots of the book (for the estimate in the own book and the diagnostics,
not for the limits). Three 2xx answers in a row without a usable header
(other answers neither count nor reset) switch to the own book with q of the
pin (``a_est = q - book``); the next usable header brings the mirror back.
What a later header shows below the own projection goes to a second book of
24 hours (other programs, ``ScopeView.foreign``), saved in the snapshot like
the own book; no share of the deficit after a start counts as foreign. The
deficit stays whole in the own book; the part of it that the saved book
explains is shown as ``ScopeView.explained`` and left out of the shown own
requests, so it is not counted twice (TOR-KL).
Levels from the estimate: normal >= 0.30 q, low 0.15-0.30 q, critical
0.05-0.15 q, exhausted below; a better level only 0.05 q above its
threshold. Every decision uses the steady clock; the wall
clock only anchors the snapshot (a restart) and reads ``Retry-After`` dates.

Not here: what is read (the caller), persistence (the store adapter takes
``snapshot()`` and gives it back as ``restored``), the retry of a request that
was never sent. Without a policy (``None``) the gate is a single flight only.
Imports nothing from Home Assistant (R-15) and no HTTP library.
"""

from __future__ import annotations

import asyncio
import itertools
import math
import time
from collections import Counter, deque
from collections.abc import (
    AsyncIterator,
    Callable,
    Hashable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal, Protocol

from .gcra import DAY_SECONDS, GcraBucket, RequestBook
from .pointt.exceptions import GatewayRateLimited, PointTError, RequestDeferred


class Purpose(StrEnum):
    """Why a request is sent (Plan 3.7, table "Erzeuger -> Zweck")."""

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
    (``explicit`` in low reads only settings, ``discovery`` only the core)."""

    ALL = "all"
    CORE = "core"
    SETTINGS = "settings"


class Level(StrEnum):
    """The level of the budget of a gateway."""

    NORMAL = "normal"
    LOW = "low"
    CRITICAL = "critical"
    EXHAUSTED = "exhausted"


LEVELS: Final = (Level.NORMAL, Level.LOW, Level.CRITICAL, Level.EXHAUSTED)
# The book entries of the deficit found after a start (no purpose of its own).
RECONCILED: Final = "reconciled"
# The entries of the book of other programs (RV-OA-UX2 W-6).
FOREIGN: Final = "foreign"
# Single flight: waiting requests per scope, and how long a read waits.
QUEUE_LIMIT: Final = 16
# The reason for a request the level of the gate does not admit (its rule
# for the purpose leaves the subset out); read_cycle asks again with less.
HELD_BY_LEVEL: Final = "stage"
READ_WAIT_SECONDS: Final = 30.0
# The pause of all accesses after a 429 without a header: 300 s, doubled per
# step up to one hour; the step falls back to 0 after a good answer or after
# 24 h without a 429 that pauses (a burst 429 pauses nothing, RV-Z4 F-1b).
ACCESS_PAUSE_SECONDS: Final = 300.0
ACCESS_PAUSE_MAX_SECONDS: Final = 3600.0
# The pause of a gateway when a 429 names no wait at all.
GATEWAY_PAUSE_SECONDS: Final = 60.0
# A server pause is honoured up to one day (OA-F-11).
MAX_PAUSE_SECONDS: Final = 86400.0
# 2xx answers in a row without a usable header before the own book counts.
HEADERLESS_ANSWERS: Final = 3
# Without a mark of the producer, requests of a purpose within this many
# seconds of the first (and within half the wake interval) are one reading.
READING_WINDOW_SECONDS: Final = 30.0
# A probe is exactly one request: never part of a reading of others.
_PROBES: Final = frozenset({Purpose.PROBE_USER, Purpose.PROBE_RECOVERY})
# The endpoints of the platform: at most one request per this many seconds.
PLATFORM_SPACING_SECONDS: Final = 10.0
# The main interval of a scope until the read plan names its own.
DEFAULT_MAIN_INTERVAL: Final = 300.0
# The last decisions kept for the diagnostics.
DECISIONS_KEPT: Final = 20
SNAPSHOT_VERSION: Final = 1
# A burst wait is computed in floats; this much more avoids a 429 by rounding.
_BURST_SLACK: Final = 1e-6

_PURPOSE: ContextVar[Purpose | None] = ContextVar("request_purpose", default=None)
# The ticket of the running request (the transport checks it, R-3).
_TICKET: ContextVar[GateTicket | None] = ContextVar("request_ticket", default=None)


@contextmanager
def request_purpose(purpose: Purpose) -> Iterator[None]:
    """Set the purpose of the requests made inside (each producer sets its
    own, INV-36); the client takes it when it asks for a ticket."""
    token = _PURPOSE.set(Purpose(purpose))
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def current_purpose() -> Purpose:
    """The purpose a producer set, ``unclassified`` when none did."""
    return _PURPOSE.get() or Purpose.UNCLASSIFIED


# The mark of the reading the running request belongs to (OA-5a: the read
# cycle of a coordinator marks its requests; the provider hands the mark to
# the gate with each ticket). Here beside the purpose, so a provider needs no
# read cycle (RV-OA-5a K4).
_READING: ContextVar[Hashable | None] = ContextVar("request_reading", default=None)


def current_reading() -> Hashable | None:
    """The mark of the reading the running request belongs to, if any."""
    return _READING.get()


@contextmanager
def reading(mark: Hashable | None) -> Iterator[None]:
    """Mark the requests made inside as one reading (the provider passes the
    mark to the gate with each ticket)."""
    token = _READING.set(mark)
    try:
        yield
    finally:
        _READING.reset(token)


@dataclass(frozen=True, slots=True)
class Rule:
    """One cell of the admission table (purpose x level).

    ``every_main`` (times the main interval) and ``every_seconds`` give the
    minimum spacing since the last admitted reading of the purpose (only for
    the subsets in ``spaced``, None: all; a request of another subset is no
    reading that starts a spacing either);
    ``only_without_local``: only while the plant has no local readings (O);
    ``subsets``: only these subsets (None: all).
    """

    allowed: bool = True
    every_main: float = 0.0
    every_seconds: float = 0.0
    only_without_local: bool = False
    subsets: frozenset[Subset] | None = None
    spaced: frozenset[Subset] | None = None

    def admits(self, subset: Subset, local_readings: bool) -> bool:
        """Whether a request of this subset is let through at all."""
        return (
            self.allowed
            and not (self.only_without_local and local_readings)
            and (self.subsets is None or subset in self.subsets)
        )

    def spacing(self, main_interval: float, subset: Subset) -> float:
        """The minimum spacing in seconds (0: none)."""
        if self.spaced is not None and subset not in self.spaced:
            return 0.0
        return self.every_main * main_interval + self.every_seconds


ALLOW: Final = Rule()
DENY: Final = Rule(allowed=False)
type Row = tuple[Rule, Rule, Rule, Rule]


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Every limit as a share of q (Plan 3.7)."""

    total: float = 0.80
    reads: float = 0.75
    writes: float = 0.15
    discovery: float = 0.20
    # The lowest share of each level but the last: normal, low, critical.
    levels: tuple[float, float, float] = (0.30, 0.15, 0.05)
    hysteresis: float = 0.05

    def __post_init__(self) -> None:
        if not 0 < self.reads < self.total <= 1:
            raise ValueError("reads must end below all own requests")
        if not 0 < self.writes <= self.total or not 0 < self.discovery <= self.reads:
            raise ValueError("write and discovery limits must lie within the total")
        if (
            list(self.levels) != sorted(self.levels, reverse=True)
            or self.levels[-1] <= 0
        ):
            raise ValueError("the levels must fall")


@dataclass(frozen=True, slots=True)
class Budget:
    """One rule of an answer header: requests left, and its policy if given."""

    available: int
    quota: int | None = None
    window: int | None = None


type PauseKind = Literal["gateway", "access", "path", "burst"]


@dataclass(frozen=True, slots=True)
class AnswerFacts:
    """What the policy reads from one answer: the daily rule (a usable
    header), the burst rule and the pause the answer asks for."""

    budget: Budget | None = None
    burst: Budget | None = None
    pause: PauseKind | None = None
    wait: float | None = None


# (method, path) -> whether the positive list holds it.
type PathCheck = Callable[[str, str], bool]
# (method, path, status, headers, wall time) -> the facts of an answer.
type AnswerReader = Callable[[str, str, int, Mapping[str, str], float], AnswerFacts]


@dataclass(frozen=True, slots=True)
class QuotaPolicy:
    """The policy of a cloud with a quota (the Open Web API:
    open_web_api/policy.py). ``purposes`` is the admission table, in the
    order of the rank of the purposes (the first is served first)."""

    allowed_paths: PathCheck
    put_paths: frozenset[str]
    platform_paths: frozenset[str]
    thresholds: Thresholds
    purposes: Mapping[Purpose, Row]
    read_answer: AnswerReader
    # The refusal of a path outside the lists (nothing is sent).
    refusal: Callable[[str], PointTError]
    # The purposes that may use the write reserve.
    reserve_purposes: frozenset[Purpose] = frozenset(
        {Purpose.WRITE, Purpose.PROBE_USER}
    )
    # The policy of the pin when no header names one.
    quota: int = 1000
    window: int = 86400
    burst_quota: int = 10
    burst_window: int = 1

    def __post_init__(self) -> None:
        if set(self.purposes) != set(Purpose):
            raise ValueError("the admission table needs a row for every purpose")


class GateClock(Protocol):
    """The injected clock: steady time, wall time, sleeping and timers."""

    def monotonic(self) -> float: ...

    def time(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...

    def call_later(self, delay: float, callback: Callable[[], object]) -> _Timer: ...


class _Timer(Protocol):
    def cancel(self) -> object: ...


class SystemClock:
    """The clock of the running system (tests inject their own)."""

    def monotonic(self) -> float:
        return time.monotonic()

    def time(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    def call_later(self, delay: float, callback: Callable[[], object]) -> _Timer:
        return asyncio.get_running_loop().call_later(delay, callback)


class HeldBack(RequestDeferred):
    """The gate held a request back (not sent); ``reason`` is a fixed
    category, ``until`` the wall time a pause ends (None without one)."""

    def __init__(self, reason: str, until: float | None = None) -> None:
        super().__init__(f"Request held back by the request gate ({reason})")
        self.reason = reason
        self.until = until


class TicketMissing(PointTError):
    """A request of a cloud with a request gate came without a ticket
    (R-3); nothing was sent."""


@dataclass(frozen=True, slots=True)
class ScopeView:
    """What the gate knows of one scope now (for the store adapter and the
    diagnostics; the level without fixing its hysteresis)."""

    level: Level
    available: float
    quota: int
    unknown: bool
    own_book: bool
    in_flight: int
    book: Mapping[str, float]
    book_slots: int
    paused_until: float | None
    # RV-OA-UX2 W-6: the requests of other programs in the last 24 hours as
    # far as the headers show them (falls of a beyond the own requests and
    # the refill); saved in the snapshot like the own book (OA-UX2 Teil B).
    foreign: float = 0.0
    # TOR-KL KL-B4: the part of the reconciled shortfall (in book) that the
    # restored use of other programs explains; the shown own requests leave
    # it out, so it is not counted in both.
    explained: float = 0.0


@dataclass(slots=True, eq=False)
class GateTicket:
    """The permission for one request: purpose, method, path, key epoch."""

    scope: str = field(repr=False)
    purpose: Purpose
    method: str
    path: str
    epoch: int | None = None
    platform: bool = False
    # The paths of a bulk query (its burst tokens) and what it reads.
    size: int = 1
    subset: Subset = Subset.ALL
    # The mark of the reading (cycle) this request belongs to, from the producer.
    reading: Hashable | None = None
    is_open: bool = True
    answered: bool = False
    paused: bool = False
    # A ticket covers exactly one request (RV-W3 W1): the requests sent under
    # it, the request now on its way (the client's mark of the attempt) and
    # whether the one repeat after a burst 429 of this ticket is due.
    sends: int = 0
    attempt: object | None = field(default=None, repr=False)
    repeat: bool = False
    # A further page of one list of the platform: no spacing of its own.
    follow_up: bool = False


@dataclass(slots=True)
class _Waiter:
    rank: int
    order: int
    future: asyncio.Future[bool]


@dataclass(slots=True)
class _Scope:
    """The state of one scope (a gateway or an access)."""

    mirror: GcraBucket
    burst: GcraBucket
    book: RequestBook = field(default_factory=RequestBook)
    unknown: bool = True
    headerless: int = 0
    own_book_since: float | None = None
    level: Level = Level.NORMAL
    pause_until: float | None = None
    cooldowns: dict[str, float] = field(default_factory=dict)
    last_reading: dict[Purpose, float] = field(default_factory=dict)
    # TOR-Z4: the start and the mark of the last marked reading of a purpose.
    marked_reading: dict[Purpose, float] = field(default_factory=dict)
    reading_marks: dict[Purpose, Hashable] = field(default_factory=dict)
    main_interval: float = DEFAULT_MAIN_INTERVAL
    wake_interval: float = DEFAULT_MAIN_INTERVAL
    reading_seconds: float | None = None
    local_readings: bool = False
    busy: bool = False
    waiters: list[_Waiter] = field(default_factory=list)
    ticket: GateTicket | None = None
    last_platform: float | None = None
    others: float | None = None
    foreign: RequestBook = field(default_factory=RequestBook)
    # TOR-KL KL-B4: the restored use of other programs that the reconciled
    # shortfall of the first header already holds (it ages like the saved rows).
    explained: RequestBook = field(default_factory=RequestBook)


def _foreign_rows(
    rows: object, steady: Callable[[object], float | None]
) -> list[tuple[float, str, float]]:
    """The saved book of other programs (OA-UX2 Teil B): rows [wall time of
    the slot, amount]; a row that is no such pair or holds no amount a quota
    can have is left out. A row ahead of the start counts now, one older
    than the book keeps or not positive is left out, with the rule of the
    own book (``RequestBook.restore``, TOR-KL KL-T1); a store without the
    book, an earlier version, gives none."""
    found: list[tuple[float, str, float]] = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, list) or len(row) != 2:
            continue
        start, amount = steady(row[0]), row[1]
        if (
            start is None
            or isinstance(amount, bool)
            or not isinstance(amount, int | float)
            or not amount < 2**31
        ):
            continue
        found.append((start, FOREIGN, float(amount)))
    return found


def _bounded(seconds: float | None, default: float) -> float:
    if seconds is None or math.isnan(seconds) or seconds <= 0:
        seconds = default
    return min(MAX_PAUSE_SECONDS, float(seconds))


# Float slack of the comparisons against shares of q.
_EPSILON: Final = 1e-9


def _spaced(policy: QuotaPolicy, purpose: Purpose, subset: Subset) -> bool:
    """Whether a request of this subset is a reading of its purpose for the
    minimum spacings (explicit: only the full query)."""
    return all(
        rule.spaced is None or subset in rule.spaced
        for rule in policy.purposes[purpose]
    )


def _reading_window(state: _Scope) -> float:
    """How long after its first request an unmarked request still belongs to
    the same reading (default: 30 s, at most half the wake interval)."""
    if state.reading_seconds is None:
        return min(READING_WINDOW_SECONDS, state.wake_interval / 2)
    return state.reading_seconds


def _same_reading(state: _Scope, ticket: GateTicket, now: float) -> bool:
    """Whether a request belongs to the last admitted reading of its purpose:
    the same mark of the producer, or without a mark within the window; a
    probe never does."""
    last = state.last_reading.get(ticket.purpose)
    if last is None or ticket.purpose in _PROBES:
        return False
    if ticket.reading is not None:
        return state.reading_marks.get(ticket.purpose) == ticket.reading
    return now - last < _reading_window(state)


def _spaced_from(state: _Scope, ticket: GateTicket) -> float | None:
    """The start of the reading the minimum spacing of a request runs from
    (TOR-Z4, W-1 of RV-Z3): a marked reading from the last marked one, so a
    side reading without a mark never takes the slot of the cycle; an
    unmarked one from the last reading of either kind."""
    if ticket.reading is None:
        return state.last_reading.get(ticket.purpose)
    return state.marked_reading.get(ticket.purpose)


def _sent(error: BaseException | None) -> bool:
    """Whether a request that ended with this error may have reached the
    server (a timeout or a dropped connection after sending: yes). Any other
    error counts as sent unless it says ``request_sent = False`` (also a
    cancellation: careful, one token too many at most; the transport marks
    what it never sent)."""
    if error is None or isinstance(error, RequestDeferred | ValueError | TypeError):
        return False
    if getattr(error, "request_sent", None) is False:
        return False
    # A refusal before sending (a path outside the positive list) has status 0.
    return getattr(error, "status", None) != 0


class RequestGate:
    """The request gate of one cloud with a quota (see the module docstring)."""

    def __init__(
        self,
        policy: QuotaPolicy | None,
        *,
        clock: GateClock | None = None,
        restored: Mapping[str, object] | None = None,
        on_change: Callable[[bool], None] | None = None,
    ) -> None:
        self._policy = policy
        self._clock: GateClock = clock or SystemClock()
        self._on_change = on_change
        self._scopes: dict[str, _Scope] = {}
        self._numbers: dict[str, int] = {}
        self._rank = {
            purpose: index
            for index, purpose in enumerate(policy.purposes if policy else Purpose)
        }
        self._order = itertools.count()
        self._access_until: float | None = None
        self._backoff_step = 0
        self._last_rate_limit: float | None = None
        self._deferred: Counter[tuple[str, str]] = Counter()
        self._decisions: deque[dict[str, object]] = deque(maxlen=DECISIONS_KEPT)
        self._unclassified = 0
        if restored is not None:
            self._restore(restored)

    # ------------------------------------------------------------ admission
    @asynccontextmanager
    async def admit(
        self,
        scope: str,
        path: str,
        method: str = "GET",
        purpose: Purpose | None = None,
        *,
        paths: Sequence[str] = (),
        subset: Subset = Subset.ALL,
        epoch: int | None = None,
        reading: Hashable | None = None,
        follow_up: bool = False,
    ) -> AsyncIterator[GateTicket]:
        """A ticket for one request (see the module docstring); ``paths`` are
        the paths of a bulk query (each costs one burst token), ``subset``
        what it reads, ``purpose`` defaults to the one the producer set,
        ``reading`` marks the reading (cycle) the request belongs to,
        ``follow_up`` a further page of one list of the platform (it keeps
        the spacing of the first page)."""
        ticket = await self._enter(
            GateTicket(
                scope,
                Purpose(purpose or current_purpose()),
                method.upper(),
                path,
                epoch,
                size=max(1, len(paths)),
                subset=Subset(subset),
                reading=reading,
                follow_up=follow_up,
            ),
            paths,
        )
        token = _TICKET.set(ticket)
        error: BaseException | None = None
        try:
            yield ticket
        except BaseException as err:
            error = err
            raise
        finally:
            _TICKET.reset(token)
            self._finish(ticket, error)

    def require_ticket(self, attempt: object | None = None) -> None:
        """The request guard of the transport: raise without an open ticket.

        ``attempt`` is the client's mark of the request on its way (the
        transport checks several times per request): a ticket covers exactly
        one request (Plan 3.7, RV-W3 W1); a second one under it raises, but
        for the one repeat after a burst 429 of this ticket. A guard without
        a mark checks only that the ticket is open."""
        ticket = _TICKET.get()
        if ticket is None or not ticket.is_open:
            raise TicketMissing("A request without a ticket of the request gate")
        if attempt is None or ticket.attempt is attempt:
            return
        if ticket.attempt is not None and not ticket.repeat:
            raise TicketMissing("A second request under one ticket of the gate")
        ticket.attempt, ticket.repeat = attempt, False
        ticket.sends += 1

    async def _enter(self, ticket: GateTicket, paths: Sequence[str]) -> GateTicket:
        policy = self._policy
        state = self._scope(ticket.scope)
        purpose = ticket.purpose
        if policy is not None:
            ticket.platform = ticket.path in policy.platform_paths
            self._check_path(policy, ticket.method, ticket.path, paths, ticket.platform)
            self._check(state, ticket)
        await self._acquire(state, ticket)
        try:
            if policy is not None:
                tokens = 0
                if not ticket.platform:
                    tokens = await self._wait_for_burst(state, ticket.size)
                # Something may have changed while the request waited in line
                # or for the burst bucket: the check, the burst tokens and the
                # stamp of the reading have the time it goes out (TOR-Z5
                # F-3: a request checked before a burst wait went out after
                # its reading window as a new reading without its spacing).
                self._check(state, ticket)
                if tokens:
                    state.burst.take(self._clock.monotonic(), tokens)
            now = self._clock.monotonic()
            if ticket.platform:
                state.last_platform = now
            elif (
                policy is not None
                and _spaced(policy, purpose, ticket.subset)
                and not _same_reading(state, ticket, now)
            ):
                state.last_reading[purpose] = now
                if ticket.reading is not None:
                    state.marked_reading[purpose] = now
                    state.reading_marks[purpose] = ticket.reading
            state.ticket = ticket
        except BaseException:
            self._release(state)
            raise
        if purpose is Purpose.UNCLASSIFIED:
            self._unclassified += 1
        self._decide(state, purpose, "admitted")
        return ticket

    def _check_path(
        self,
        policy: QuotaPolicy,
        method: str,
        path: str,
        paths: Sequence[str],
        platform: bool,
    ) -> None:
        if platform:
            offered = method == "GET"
        elif method == "PUT":
            offered = path in policy.put_paths and policy.allowed_paths(method, path)
        else:
            offered = policy.allowed_paths(method, path) and all(
                policy.allowed_paths("GET", item) for item in paths
            )
        if not offered:
            raise policy.refusal(path)

    def _check(self, state: _Scope, ticket: GateTicket) -> None:
        """Steps 2 and 3 of an admission; raise ``HeldBack`` when not let through."""
        found = self._reason(state, ticket, commit=True)
        if found is not None:
            self._defer(state, ticket.purpose, *found)

    def _reason(
        self, state: _Scope, ticket: GateTicket, *, commit: bool
    ) -> tuple[str, float | None] | None:
        """Why steps 2 and 3 hold the request back (reason and the steady end
        of a pause), None when they let it through; ``commit`` keeps the
        level it computes (hysteresis)."""
        policy = self._policy
        assert policy is not None
        now = self._clock.monotonic()
        purpose = ticket.purpose
        if self._access_until is not None and now < self._access_until:
            return "paused_access", self._access_until
        if ticket.platform:
            if (
                not ticket.follow_up
                and state.last_platform is not None
                and now - state.last_platform < PLATFORM_SPACING_SECONDS
            ):
                return "spacing", None
            return None
        if state.pause_until is not None and now < state.pause_until:
            return "paused_gateway", state.pause_until
        cooldown = state.cooldowns.get(ticket.path)
        if ticket.method == "PUT" and cooldown is not None and now < cooldown:
            return "cooldown", cooldown
        level = self._level(state, now, commit=commit)
        if (
            purpose is Purpose.POLL_CORE
            and level is Level.NORMAL
            and self._write_target_exceeded(state, now)
        ):
            # Writes above their target stretch the core reads like low.
            level = Level.LOW
        rule = policy.purposes[purpose][LEVELS.index(level)]
        if not rule.admits(ticket.subset, state.local_readings):
            return HELD_BY_LEVEL, None
        limit = self._book_limit(state, purpose, now)
        if limit is not None:
            return limit, None
        spacing = rule.spacing(state.main_interval, ticket.subset)
        reading = _spaced_from(state, ticket)
        if (
            spacing
            and reading is not None
            and not _same_reading(state, ticket, now)
            # The next reading is due from "spacing - half the wake interval".
            and now - reading < spacing - state.wake_interval / 2
        ):
            return "spacing", None
        return None

    def _book_limit(self, state: _Scope, purpose: Purpose, now: float) -> str | None:
        policy = self._policy
        assert policy is not None
        limits = policy.thresholds
        quota = self._quota(state)
        # Only own requests count: a reconciled shortfall is an estimate and
        # never holds back a read the level lets through.
        own = state.book.total(now) - state.book.total(now, (RECONCILED,))
        after = own + self._running(state) + 1
        if after > limits.total * quota + _EPSILON:
            return "total_cap"
        if (
            purpose not in policy.reserve_purposes
            and after > limits.reads * quota + _EPSILON
        ):
            return "read_cap"
        if (
            purpose is Purpose.DISCOVERY
            and state.book.total(now, (Purpose.DISCOVERY,)) + 1
            > limits.discovery * quota + _EPSILON
        ):
            return "discovery_cap"
        return None

    def decide(
        self,
        scope: str,
        path: str,
        method: str = "GET",
        purpose: Purpose | None = None,
        *,
        paths: Sequence[str] = (),
        subset: Subset = Subset.ALL,
        reading: Hashable | None = None,
    ) -> str | None:
        """The decision ``admit`` would give now, without any effect: None
        (let through), "busy" (it would wait for the single flight) or the
        reason it would be held back; a path outside the lists raises the
        refusal of the policy."""
        policy = self._policy
        state = self._scopes.get(scope) or self._new_scope()
        ticket = GateTicket(
            scope,
            Purpose(purpose or current_purpose()),
            method.upper(),
            path,
            size=max(1, len(paths)),
            subset=Subset(subset),
            reading=reading,
        )
        if policy is not None:
            ticket.platform = path in policy.platform_paths
            self._check_path(policy, ticket.method, path, paths, ticket.platform)
            found = self._reason(state, ticket, commit=False)
            if found is not None:
                return found[0]
        return "busy" if state.busy or state.waiters else None

    async def _acquire(self, state: _Scope, ticket: GateTicket) -> None:
        """Step 4: the single flight of the scope."""
        if not state.busy and not state.waiters:
            state.busy = True
            return
        if len(state.waiters) >= QUEUE_LIMIT:
            self._defer(state, ticket.purpose, "queue_full")
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        waiter = _Waiter(self._rank.get(ticket.purpose, 0), next(self._order), future)
        state.waiters.append(waiter)
        state.waiters.sort(key=lambda item: (item.rank, item.order))
        timer = None
        if ticket.purpose is not Purpose.WRITE:

            def give_up() -> None:
                if not future.done():
                    state.waiters.remove(waiter)
                    future.set_result(False)

            timer = self._clock.call_later(READ_WAIT_SECONDS, give_up)
        try:
            handed = await future
        except BaseException:
            if waiter in state.waiters:
                state.waiters.remove(waiter)
            elif future.done() and not future.cancelled() and future.result():
                self._release(state)
            raise
        finally:
            if timer is not None:
                timer.cancel()
        if not handed:
            self._defer(state, ticket.purpose, "queue_timeout")

    def _release(self, state: _Scope) -> None:
        """Hand the flight to the first waiting request, or free it."""
        while state.waiters:
            waiter = state.waiters.pop(0)
            if not waiter.future.done():
                waiter.future.set_result(True)
                return
        state.busy = False

    async def _wait_for_burst(self, state: _Scope, count: int) -> int:
        """Step 5: wait until the burst bucket has the tokens; the tokens the
        request takes when it goes out."""
        count = min(count, state.burst.quota)
        while (wait := state.burst.wait_for(self._clock.monotonic(), count)) > 0:
            await self._clock.sleep(wait + _BURST_SLACK)
        return count

    def _finish(self, ticket: GateTicket, error: BaseException | None) -> None:
        """End a ticket: book a request sent without an answer, take a pause
        the client found, free the flight."""
        state = self._scope(ticket.scope)
        ticket.is_open = False
        if state.ticket is ticket:
            state.ticket = None
        if self._policy is not None:
            now = self._clock.monotonic()
            if not ticket.platform and not ticket.answered and _sent(error):
                # Sent without an answer (a timeout after sending): one token.
                state.book.add(now, ticket.purpose)
                state.mirror.take(now)
                self._changed(False)
            if isinstance(error, GatewayRateLimited) and not ticket.paused:
                # The client made a gateway pause of a second burst 429.
                self._pause_gateway(state, error.retry_after, now)
        self._release(state)

    # ------------------------------------------------------------ answers
    def observe(self, scope: str, headers: Mapping[str, str], status: int) -> None:
        """The header listener: every answer of a request of this gate."""
        policy = self._policy
        if policy is None:
            return
        ticket = _TICKET.get()
        if (
            ticket is not None
            and ticket.is_open
            and (ticket.scope == scope or ticket.platform)
        ):
            # The scope of the ticket: the client names the platform otherwise.
            state = self._scope(ticket.scope)
        elif scope in self._scopes:
            ticket, state = None, self._scopes[scope]
        else:
            return  # no ticket, no known scope: nothing to align
        method, path = (ticket.method, ticket.path) if ticket else ("GET", "/")
        now = self._clock.monotonic()
        facts = policy.read_answer(method, path, status, headers, self._clock.time())
        good = 200 <= status < 300
        if good:
            self._backoff_step = 0
        if facts.pause is not None and ticket is not None:
            ticket.paused = facts.pause != "burst"
        if ticket is not None and ticket.platform:
            # GET /gateways: no gateway book, no mirror; only the access pause.
            ticket.answered = True
            if facts.pause == "access":
                self._pause_access(facts.wait, now)
            elif facts.pause == "burst" and ticket.sends == 1:
                ticket.repeat = True  # the client asks the platform once more
            return
        if ticket is not None and not ticket.answered:
            # The request reached the server: one own request, one token.
            ticket.answered = True
            state.book.add(now, ticket.purpose)
            state.mirror.take(now)
        self._observe_budget(state, facts, now, good)
        if facts.pause == "gateway":
            self._pause_gateway(state, facts.wait, now)
        elif facts.pause == "access":
            self._pause_access(facts.wait, now)
        elif facts.pause == "path" and facts.wait is not None:
            until = now + min(MAX_PAUSE_SECONDS, facts.wait)
            state.cooldowns[path] = max(state.cooldowns.get(path, until), until)
            self._changed(True)
        elif facts.pause == "burst":
            if ticket is not None and ticket.sends == 1:
                ticket.repeat = True  # the client sends it once more
            state.burst.observe(now, 0)
            if facts.wait:
                state.burst.tat = max(
                    state.burst.tat or now, now + state.burst.window + facts.wait
                )
        self._changed(False)

    def _observe_budget(
        self, state: _Scope, facts: AnswerFacts, now: float, good: bool
    ) -> None:
        burst = facts.burst
        if burst is not None:
            if burst.quota and burst.window:
                state.burst.resize(now, burst.quota, burst.window)
            state.burst.observe(now, burst.available)
        budget = facts.budget
        if budget is None:
            # No usable header: the token the request took stays booked.
            if good:
                state.headerless += 1
                if (
                    state.headerless >= HEADERLESS_ANSWERS
                    and state.own_book_since is None
                ):
                    state.own_book_since = now
                    policy = self._policy
                    assert policy is not None
                    # q from the pin; the mirror holds no more than that.
                    state.mirror.resize(now, policy.quota, policy.window)
            return
        if budget.quota and budget.window:
            state.mirror.resize(now, budget.quota, budget.window)
        quota = state.mirror.quota
        own = state.book.total(now)
        # RV-OA-UX2 W-6: what the header of a known scope shows below the own
        # projection (own requests and refill already in the mirror) went to
        # other programs; whole tokens only, the server rounds a down.
        fallen = (
            0
            if state.unknown
            else math.floor(state.mirror.available(now) + _EPSILON) - budget.available
        )
        if state.unknown:
            deficit = max(0, int((quota - budget.available) - own))
            # TOR-KL KL-B4: the shortfall stays whole in the own book (plan
            # 3.7, MOD-02: the cautious direction); before the first header
            # the book of other programs holds only what the store brought
            # back, and that part of the shortfall is marked as explained so
            # the shown own requests do not count it a second time.
            state.explained = RequestBook()
            state.explained.restore(now, state.foreign.entries(now))
            if deficit:
                state.book.spread(now, RECONCILED, deficit)
            state.mirror.observe(now, budget.available, replace=True)
            state.unknown = False
        else:
            state.mirror.observe(now, budget.available)
        if fallen > 0:
            state.foreign.add(now, FOREIGN, fallen)
        state.headerless = 0
        state.own_book_since = None
        state.others = max(0.0, (quota - budget.available) - state.book.total(now))

    def _pause_gateway(self, state: _Scope, wait: float | None, now: float) -> None:
        until = now + _bounded(wait, GATEWAY_PAUSE_SECONDS)
        state.pause_until = max(state.pause_until or until, until)
        self._rate_limited(now)
        self._changed(True)

    def _pause_access(self, wait: float | None, now: float) -> None:
        """300 s, doubled per step, never shorter than Retry-After (OA-F-08),
        at most 1 h (Plan 3.7)."""
        self._rate_limited(now)
        step = ACCESS_PAUSE_SECONDS * 2**self._backoff_step
        until = now + min(ACCESS_PAUSE_MAX_SECONDS, max(step, _bounded(wait, step)))
        self._access_until = max(self._access_until or until, until)
        self._backoff_step += 1
        self._changed(True)

    def _rate_limited(self, now: float) -> None:
        """A 429 that pauses (the access or a gateway) is the last 429 for the
        step of the access pause (RV-Z4 F-1): the step first falls back to 0
        if the one before is 24 h ago, so a later 429 never revives an old
        step. A burst 429 pauses nothing and does not count (F-1b)."""
        self._backoff_step = self._current_backoff(now)
        self._last_rate_limit = now

    def _current_backoff(self, now: float) -> int:
        """The step of the access pause; back to 0 after 24 h without a 429
        that pauses (_rate_limited)."""
        if (
            self._last_rate_limit is not None
            and now - self._last_rate_limit >= DAY_SECONDS
        ):
            return 0
        return self._backoff_step

    # ------------------------------------------------------------ state
    def _scope(self, scope: str) -> _Scope:
        state = self._scopes.get(scope)
        if state is None:
            state = self._new_scope()
            self._scopes[scope] = state
        return state

    def _new_scope(self) -> _Scope:
        """The state of a scope the gate knows nothing of: full, unknown."""
        policy = self._policy
        return _Scope(
            GcraBucket(policy.quota if policy else 1, policy.window if policy else 1),
            GcraBucket(
                policy.burst_quota if policy else 1,
                policy.burst_window if policy else 1,
            ),
        )

    def _quota(self, state: _Scope) -> int:
        policy = self._policy
        if state.own_book_since is not None and policy is not None:
            return policy.quota
        return state.mirror.quota

    def _estimate(self, state: _Scope, now: float) -> float:
        """The tokens left (a_est) minus the own request still running."""
        if state.own_book_since is not None:
            return self._quota(state) - state.book.total(now) - self._running(state)
        return state.mirror.available(now) - self._running(state)

    @staticmethod
    def _running(state: _Scope) -> int:
        """1 while a request of the scope is out and not answered yet."""
        return 1 if state.ticket is not None and not state.ticket.answered else 0

    def _level(self, state: _Scope, now: float, *, commit: bool = True) -> Level:
        policy = self._policy
        assert policy is not None
        limits = policy.thresholds
        # A hair above, so a = 0.30 q of a header is 0.30 q despite the floats.
        share = self._estimate(state, now) / self._quota(state) + _EPSILON
        floors = (*limits.levels, float("-inf"))
        raw = next(
            level for level, floor in zip(LEVELS, floors, strict=True) if share >= floor
        )
        level = current = state.level
        if LEVELS.index(raw) > LEVELS.index(current):
            level = raw
        else:
            # A better level only 0.05 q above its threshold (hysteresis).
            for index in range(LEVELS.index(raw), LEVELS.index(current)):
                if share >= floors[index] + limits.hysteresis:
                    level = LEVELS[index]
                    break
        if commit:
            state.level = level
        return level

    def _write_target_exceeded(self, state: _Scope, now: float) -> bool:
        policy = self._policy
        assert policy is not None
        writes = state.book.total(now, (Purpose.WRITE,))
        return writes > policy.thresholds.writes * self._quota(state) + _EPSILON

    def _defer(
        self,
        state: _Scope,
        purpose: Purpose,
        reason: str,
        until: float | None = None,
    ) -> None:
        self._deferred[(purpose.value, reason)] += 1
        self._decide(state, purpose, reason)
        wall = None
        if until is not None:
            wall = self._clock.time() + (until - self._clock.monotonic())
        raise HeldBack(reason, wall)

    def _decide(self, state: _Scope, purpose: Purpose, result: str) -> None:
        self._decisions.append(
            {
                "time": round(self._clock.time(), 3),
                "purpose": purpose.value,
                "level": state.level.value,
                "result": result,
            }
        )

    def _changed(self, urgent: bool) -> None:
        if self._on_change is not None:
            self._on_change(urgent)

    # ------------------------------------------------------------ queries
    def set_cadence(
        self,
        scope: str,
        main_interval: float,
        *,
        local_readings: bool,
        wake_interval: float | None = None,
        reading_seconds: float | None = None,
    ) -> None:
        """The main interval of a scope (from its read plan), the interval its
        cycle wakes in (default: the main interval), how long the requests of
        one reading may follow its first (default: half the wake interval; 0:
        every request is a reading of its own) and whether the plant has local
        readings (OL), for the minimum spacings."""
        wake = main_interval if wake_interval is None else wake_interval
        if main_interval <= 0 or wake <= 0:
            raise ValueError("The intervals must be positive")
        if reading_seconds is not None and reading_seconds < 0:
            raise ValueError("The reading window must not be negative")
        state = self._scope(scope)
        state.main_interval = float(main_interval)
        state.wake_interval = float(wake)
        state.reading_seconds = (
            None if reading_seconds is None else float(reading_seconds)
        )
        state.local_readings = local_readings

    def level(self, scope: str) -> Level:
        """The level of the budget of a scope."""
        if self._policy is None:
            return Level.NORMAL
        return self._level(self._scope(scope), self._clock.monotonic())

    def paused_until(self, scope: str) -> float | None:
        """The wall time the pause of a scope ends (gateway or access), None
        without a pause; for "paused until HH:MM"."""
        now = self._clock.monotonic()
        state = self._scopes.get(scope)
        ends = [
            until
            for until in (
                self._access_until,
                state.pause_until if state else None,
            )
            if until is not None and until > now
        ]
        if not ends:
            return None
        return self._clock.time() + (max(ends) - now)

    def cooldown_until(self, scope: str, path: str) -> float | None:
        """The wall time the cooldown of a written path ends, None without
        one; for "next change from HH:MM" (Plan 3.12)."""
        state = self._scopes.get(scope)
        until = None if state is None else state.cooldowns.get(path)
        now = self._clock.monotonic()
        if until is None or until <= now:
            return None
        return self._clock.time() + (until - now)

    def view(self, scope: str) -> ScopeView | None:
        """The state of a known scope, None for one the gate never saw."""
        state = self._scopes.get(scope)
        if state is None or self._policy is None:
            return None
        now = self._clock.monotonic()
        return ScopeView(
            level=self._level(state, now, commit=False),
            available=self._estimate(state, now),
            quota=self._quota(state),
            unknown=state.unknown,
            own_book=state.own_book_since is not None,
            in_flight=0 if state.ticket is None else 1,
            book=state.book.by_purpose(now),
            book_slots=len(state.book),
            paused_until=self.paused_until(scope),
            foreign=state.foreign.total(now),
            explained=min(
                state.explained.total(now), state.book.total(now, (RECONCILED,))
            ),
        )

    def steady_time(self) -> float:
        """The steady clock of the gate (the clock of its spacings), for a
        caller that counts on the same clock (RV-OA-UX2 W-3)."""
        return self._clock.monotonic()

    def write_target_exceeded(self, scope: str) -> bool:
        """Whether the writes of 24 h passed their target (0.15 q): then only
        one read back per change (the write path)."""
        if self._policy is None:
            return False
        return self._write_target_exceeded(self._scope(scope), self._clock.monotonic())

    @property
    def unclassified(self) -> int:
        """Requests asked for without a purpose (AR-13: 0 in every suite)."""
        return self._unclassified

    def diagnostics(self) -> dict[str, object]:
        """Levels, books, pauses, the held-back counters and the last 20
        decisions; scopes as running numbers, never an ID."""
        now = self._clock.monotonic()
        scopes = []
        for scope, state in self._scopes.items():
            if self._policy is None or state.last_platform is not None:
                continue
            number = self._numbers.setdefault(scope, len(self._numbers) + 1)
            if state.own_book_since is not None:
                mode = "own_book"
            else:
                mode = "unknown" if state.unknown else "mirror"
            scopes.append(
                {
                    "scope": number,
                    "mode": mode,
                    "level": self._level(state, now, commit=False).value,
                    "available": round(self._estimate(state, now), 1),
                    "quota": self._quota(state),
                    "own_24h": {
                        name: round(amount, 1)
                        for name, amount in sorted(state.book.by_purpose(now).items())
                    },
                    "others_24h": None if state.others is None else round(state.others),
                    "paused": state.pause_until is not None and now < state.pause_until,
                    "rate_headers_unusable": state.own_book_since is not None,
                    "rate_headers_unusable_seconds": (
                        None
                        if state.own_book_since is None
                        else round(now - state.own_book_since)
                    ),
                }
            )
        deferred: dict[str, dict[str, int]] = {}
        for (purpose, reason), count in sorted(self._deferred.items()):
            deferred.setdefault(purpose, {})[reason] = count
        return {
            "scopes": sorted(scopes, key=lambda item: int(str(item["scope"]))),
            "access_paused": self._access_until is not None
            and now < self._access_until,
            "backoff_step": self._current_backoff(now),
            "deferred": deferred,
            "decisions": list(self._decisions),
            "unclassified": self._unclassified,
        }

    # ------------------------------------------------------------ snapshot
    def snapshot(self) -> dict[str, object]:
        """The state to keep over a restart, in wall times (JSON values): the
        TAT, the book and the pauses per gateway, the pause of the access."""
        now, wall = self._clock.monotonic(), self._clock.time()

        def at(steady: float | None) -> float | None:
            return None if steady is None else round(wall + (steady - now), 3)

        scopes: dict[str, object] = {}
        for scope, state in self._scopes.items():
            book = [
                [at(start), purpose, round(amount, 4)]
                for start, purpose, amount in state.book.entries(now)
            ]
            # OA-UX2 Teil B: the book of other programs, kept like the own one.
            foreign = [
                [at(start), round(amount, 4)]
                for start, _purpose, amount in state.foreign.entries(now)
            ]
            cooldowns = {
                path: at(until)
                for path, until in state.cooldowns.items()
                if until > now
            }
            pause = state.pause_until if (state.pause_until or 0) > now else None
            if (
                state.mirror.tat is None
                and not book
                and not foreign
                and not cooldowns
                and not pause
            ):
                continue
            scopes[scope] = {
                "tat": at(state.mirror.tat),
                "quota": state.mirror.quota,
                "window": state.mirror.window,
                "book": book,
                "pause_until": at(pause),
                "cooldowns": cooldowns,
                # Only with entries: a record without it is the format of
                # the versions before (INV-26).
                **({"foreign": foreign} if foreign else {}),
            }
        access = self._access_until if (self._access_until or 0) > now else None
        return {
            "version": SNAPSHOT_VERSION,
            "scopes": scopes,
            "access": {
                "pause_until": at(access),
                "backoff_step": self._backoff_step,
                "last_rate_limit": at(self._last_rate_limit),
            },
        }

    def _restore(self, data: Mapping[str, object]) -> None:
        """Take a snapshot of an earlier run; whatever is unreadable is left
        out (as if it were missing: the state stays "unknown")."""
        if data.get("version") != SNAPSHOT_VERSION:
            return
        now, wall = self._clock.monotonic(), self._clock.time()

        def steady(value: object) -> float | None:
            if isinstance(value, bool) or not isinstance(value, int | float):
                return None
            if math.isnan(value) or abs(value) > 1e12:
                return None
            return now + (float(value) - wall)

        scopes = data.get("scopes")
        for scope, item in scopes.items() if isinstance(scopes, dict) else ():
            if not isinstance(scope, str) or not isinstance(item, dict):
                continue
            state = self._scope(scope)
            quota, window = item.get("quota"), item.get("window")
            if (
                type(quota) is int
                and isinstance(window, int | float)
                and quota > 0
                and window > 0
            ):
                state.mirror = GcraBucket(quota, float(window))
            state.mirror.tat = steady(item.get("tat"))
            rows = item.get("book")
            entries = []
            for row in rows if isinstance(rows, list) else ():
                if (
                    isinstance(row, list)
                    and len(row) == 3
                    and (start := steady(row[0])) is not None
                    and isinstance(row[1], str)
                    and isinstance(row[2], int | float)
                    and not isinstance(row[2], bool)
                ):
                    entries.append((start, row[1], float(row[2])))
            state.book.restore(now, entries)
            state.foreign.restore(now, _foreign_rows(item.get("foreign"), steady))
            state.pause_until = steady(item.get("pause_until"))
            cooldowns = item.get("cooldowns")
            for path, until in cooldowns.items() if isinstance(cooldowns, dict) else ():
                if isinstance(path, str) and (end := steady(until)) is not None:
                    state.cooldowns[path] = end
        access = data.get("access")
        if isinstance(access, dict):
            self._access_until = steady(access.get("pause_until"))
            step = access.get("backoff_step")
            if type(step) is int and 0 <= step <= 32:
                self._backoff_step = step
            self._last_rate_limit = steady(access.get("last_rate_limit"))
