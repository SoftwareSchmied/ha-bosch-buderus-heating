"""Own scheduled reads and an independent expiry timer, without HA activation."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from time import monotonic
from typing import Protocol

from ..gateway_identity import GatewayNamespace, IdentityContext
from ..local_api.catalog import ReadRequest
from ..local_api.models import LocalObservation
from ..local_budget import TRACKS, LocalBudgetError, LocalReadBudget, ReadTrack
from ..local_probe import ProbeContext, TransportFailure
from ..local_read import BUDGET_CLOSED, ReadProblem, ReadResult, ReadState
from ..local_state import LocalCondition
from ..local_transport import StaleLocalRequest
from .capacity import (
    FAST_LIMIT_PERCENT,
    FastEstimate,
    ReadLoad,
    TrackLoad,
    borrowable_seconds,
    fast_estimate,
    fast_extra,
    needed_starts,
    read_load,
)
from .inventory import RENEW_MARGIN, ResourceInventory, ResourceRecord, ResourceView
from .planner import ExplicitOperation, PollPlanner, Work
from .policy import start_offset
from .storage import (
    LocalScheduleStore,
    ScheduleCorrupt,
    ScheduleStorageError,
    checkpoint,
    restore,
    schedule_state,
)

_LOGGER = logging.getLogger(__name__)

# A recoverable problem (an unexpected error, a failed store or listener)
# pauses the reads for a bounded, growing time; they then start again.
FAULT_BACKOFF = (60.0, 120.0, 240.0, 480.0, 900.0)
# The same problem is reported as a warning at most this often; repeated
# pauses in between are logged at debug level.
FAULT_WARNING_GAP = 3600.0
# A failed access (connection, timeout before an answer, 429, a 5xx of a path
# that gave a value or a second 5xx in a row, P80) pauses all reads of the
# gateway for these times, growing with every failure in a row.
# A longer Retry-After of the gateway is kept; a shorter one never ends the
# growth.
ACCESS_BACKOFF = (60.0, 120.0, 300.0, 600.0)
# #186: a gateway that does not answer or refuses the connection waits at most
# five minutes: a probe after the pause is a single connection attempt, while
# a longer pause only keeps the values unavailable longer (a weak Wi-Fi link
# recovers within minutes). Rate limits and server errors keep the growth to
# 600 s, as the gateway asks for less load there.
CONNECTION_BACKOFF = (60.0, 120.0, 300.0)
# #186: after the probe read that ends a pause, the reads still run one at a
# time until this many more reads in a row got an answer; then both tracks
# read again. On a weak link the probe's kept connection serves them, instead
# of two new connections at once.
RAMP_UP_READS = 3
# #186: the pause steps start again from the first only after this many
# successful reads in a row, the last of them at least STEADY_SECONDS after
# the probe read: a link that answers for a few seconds between two failures
# keeps the longer pause.
STEADY_READS = 10
STEADY_SECONDS = 60.0
# Search records of signals the gateway stopped listing are removed at most
# this often (they are kept a day).
PRUNE_GAP = 60.0
# The local values stay current while the access only pauses: a pause slows
# the requests and says nothing about values already read. Their own expiry
# (three intervals) still applies.
_SUPPLYING = frozenset({LocalCondition.READY, LocalCondition.PAUSED})
# A changed schedule (search progress, confirmed or failed records) is saved
# at most this often; only its timing changed: at most every 30 minutes.
SAVE_GAP = 60.0
SAVE_INTERVAL = 1800.0
# A failed save is tried again after these delays; the reads go on meanwhile.
SAVE_RETRY = (60.0, 120.0, 300.0, 600.0, 1800.0)
# While the budget is busy (two reads or a setup operation), look again at
# most this often; a finished read wakes the loop at once.
BUSY_WAIT = 0.25
# LAT01 C: fast reads go back to the usual pace while the latency brake is
# active, while the access pauses and for FAST_HOLD seconds after a pause or
# after a deferred read, a rate limit (429) or a server error (5xx); also
# while the data point track would need more than FAST_LIMIT_PERCENT with
# them, worked out at most every FAST_LOAD_CHECK seconds; they fall back for
# the load only after FAST_OVERLOAD_CHECKS such checks in a row, so a single
# peak of the estimate does not stop them. Once fallen back for the load, they
# return only below FAST_RESUME_PERCENT and after at least FAST_LOAD_HOLD
# seconds: an estimate close to 100 % does not switch them on and off every
# check.
FAST_HOLD = 60.0
FAST_LOAD_CHECK = 10.0
FAST_OVERLOAD_CHECKS = 3
FAST_RESUME_PERCENT = 90
FAST_LOAD_HOLD = 300.0


def _firmware_string(observation: object) -> str | None:
    document = getattr(observation, "document", None)
    value = document.get("value") if isinstance(document, Mapping) else None
    return value if isinstance(value, str) and 0 < len(value) <= 64 else None


def _below_minimum_firmware(observation: object) -> bool:
    """A known version below the minimum; an unknown format keeps running."""
    from ..local_probe import MINIMUM_FIRMWARE, LocalProbeError, parse_firmware_version

    document = getattr(observation, "document", None)
    value = document.get("value") if isinstance(document, Mapping) else None
    try:
        return parse_firmware_version(value) < MINIMUM_FIRMWARE
    except LocalProbeError:
        return False


class ReadClient(Protocol):
    async def read(
        self, request: ReadRequest, *, unconfirmed: bool = False, borrow: bool = False
    ) -> ReadResult: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class PollSnapshot:
    condition: LocalCondition
    identity_confirmed: bool
    resources: tuple[ResourceView, ...]
    discovery_cursor: int
    discovery_exhausted: bool
    discovery_pause_seconds: float
    gateway_pause_seconds: float
    pending_explicit: int
    problem: str | None


@dataclass(slots=True, eq=False)
class _Shown:
    """O13: one resource as last published, and what its view came from."""

    record: ResourceRecord
    observation: LocalObservation | None
    invalid: bool
    active: bool
    problem: str | None
    actual: float | None
    scheduled: int | None
    interval: int | None
    # When the freshness changes next while nothing else changes.
    renew: float
    view: ResourceView
    part: tuple[object, ...]

    def current(self, record: ResourceRecord, interval: int | None) -> bool:
        return (
            self.record is record
            and self.observation is record.observation
            and self.invalid == record.invalid
            and self.active == record.active
            and self.problem == record.problem
            and self.actual == record.actual_interval
            and self.scheduled == record.scheduled_period
            and self.interval == interval
        )


def _answered(result: ReadResult) -> bool:
    """#186: whether a read that did not succeed still had an answer of the
    gateway that shows it reachable again after a pause.

    Any status from the gateway came over a connection whose certificate
    matched the pinned SHA-256, so the link works (a 404 of a path being
    searched, a 400, a redirect, an answer the decoder could not read or of
    another form, such as another content type or charset). Not counted:
    no answer in time (also 408), an answer that broke off, a server error
    (5xx, and 429 and 503 pause with their own backoff), and 401 and 403,
    which stay with the handling of a refused access.
    """
    status = result.status
    return (
        result.state is ReadState.PATH_ERROR
        and status is not None
        and status < 500
        and status not in {401, 403, 408, 429}
        and result.problem != TransportFailure.TIMEOUT
        and not result.broke_off
    )


def _unanswered(result: ReadResult) -> bool:
    """#186: a sent request without an answer in time (also 408) or with an
    answer that broke off: no pause, but no sign of a working link either.
    An answer of another form came complete and is not counted here."""
    return result.state is ReadState.PATH_ERROR and (
        result.status == 408
        or result.problem == TransportFailure.TIMEOUT
        or result.broke_off
    )


def _same(first: tuple[object, ...] | None, second: tuple[object, ...]) -> bool:
    return (
        first is not None
        and len(first) == len(second)
        and all(a is b for a, b in zip(first, second, strict=True))
    )


class LocalPollingService:
    """Requires an explicit current identity confirmation before sending reads."""

    def __init__(
        self,
        context: ProbeContext,
        client: ReadClient,
        budget: LocalReadBudget,
        store: LocalScheduleStore,
        *,
        is_current: Callable[[], bool],
        publish: Callable[[PollSnapshot], None],
        interval: int = 60,
        cap: Callable[[ReadRequest], int | None] | None = None,
        clock: Callable[[], float] = monotonic,
        access_key: str | None = None,
        floor: Callable[[ReadRequest], int | None] | None = None,
        period_token: Callable[[], tuple[object, ...]] | None = None,
        firmware_minimum: bool = True,
        fast: Callable[[], frozenset[str]] | None = None,
        preferred: Callable[[], frozenset[str]] | None = None,
    ) -> None:
        """``floor`` slows readings nobody shows (G3). ``period_token``
        returns objects that are replaced whenever ``cap`` or ``floor`` may
        answer differently; without it every publication asks them again.
        ``firmware_minimum`` is set for a K30/K40-class gateway, whose
        firmware must reach the minimum (other gateways have none).
        ``fast`` returns the paths chosen for fast reads (LAT01 C); a reading
        it adds or removes needs ``periods_changed``. ``preferred`` returns
        the paths registered entities read: they go first among the reads due
        at the same time (AENDERUNGEN 0f no. 4, OA-11c)."""
        budget.check_scope(context)
        if context.identity.namespace is not GatewayNamespace.K40_LOCAL:
            raise ValueError("local_source_required")
        self.context, self.client, self.budget, self.store = (
            context,
            client,
            budget,
            store,
        )
        self._current, self._publish_callback, self._clock = is_current, publish, clock
        self.inventory = ResourceInventory(context.identity, interval, cap, floor, fast)
        self.planner = PollPlanner(
            self.inventory,
            clock(),
            offset=start_offset(
                context.identity.owner_id + context.identity.connection_id
            ),
        )
        self.planner.access_key = access_key
        self.planner.preferred = preferred
        # #131: the turns of the radio devices start with the sections.
        self.inventory.rotation_epoch = self.planner.epoch
        self._identity_confirmed = False
        self._firmware_minimum = firmware_minimum
        # Stops the reads until the source is replaced (sign-in, certificate,
        # configuration, identity, firmware).
        self._blocked: str | None = None
        # Pauses the reads until ``_fault_until``; then they start again.
        self._fault: str | None = None
        self._fault_until = 0.0
        self._faults = 0
        # When each problem was last reported as a warning.
        self._warned: dict[str, float] = {}
        self._closed = False
        # T8: Home Assistant stops; reads end without a warning.
        self._stopping = False
        self._started = False
        self._loaded = False
        self._failures = 0
        # When this service last paused the access after a failed read: a
        # read that started before it belongs to the same failure.
        self._paused_at: float | None = None
        # #186: after a pause of the access only one read runs (a probe) until
        # a read succeeds; then both tracks read again. Two reads starting
        # together on a weak link made a new pause likely although the
        # gateway answered one of them.
        self._probing = False
        self._probe_reason: str | None = None
        # The probe after the last pause has not started yet: without due
        # work it brings the next reading forward (see ``PollPlanner.probe``).
        self._probe_pending = False
        # #186: reads still to be answered one at a time after the probe
        # (ramp-up), successful reads in a row, when the last probe read
        # succeeded, and the ramp-ups started and cut short by a failure.
        self._ramp_left = 0
        self._in_row = 0
        self._recovered_at: float | None = None
        self._ramp_ups = 0
        self._ramp_ups_interrupted = 0
        self._next_prune = 0.0
        # What the schedule file holds, without the time that passes.
        self._saved_state: tuple[object, object] | None = None
        self._last_save = clock()
        self._next_save_check = self._last_save + SAVE_GAP
        self._save_failures = 0
        self._save_warned = False
        self._wake, self._age_wake = asyncio.Event(), asyncio.Event()
        self._main: asyncio.Task[None] | None = None
        self._age: asyncio.Task[None] | None = None
        self._workers: dict[str, asyncio.Task[None]] = {}
        self._close_task: asyncio.Task[None] | None = None
        # O13: the published state, carried forward per resource.
        self._period_token = period_token
        self._head: tuple[object, ...] | None = None
        self._shown: dict[str, _Shown] = {}
        self._shown_records: dict[str, ResourceRecord] | None = None
        self._shown_ready: bool | None = None
        self._shown_token: tuple[object, ...] | None = None
        # X16: the inventory and its revision the published views come from.
        self._shown_stamp: tuple[ResourceInventory, int] | None = None
        # When a published freshness changes next, and when the expiry timer
        # wakes up next (it is woken earlier only for an earlier change).
        self._next_change = math.inf
        self._expiry_at = math.inf
        # LAT01 C: why fast reads go at the usual pace now (None: they do
        # not), until when they wait after a pause or a refused read, and the
        # last load check; the load checks above the limit in a row.
        self.fast_reason: str | None = None
        self._fast_hold_until = 0.0
        self._fast_load_at = -math.inf
        self._fast_overload = False
        self._fast_over = 0
        self._fast_load_until = 0.0

    @property
    def condition(self) -> LocalCondition:
        """The condition published to the entities and the diagnostics.

        #186: after a pause the access is available again only once a read
        succeeded or the gateway answered one (see ``_answered``): until
        then it still counts as paused, also for the log line of the
        recovery and for *Gateway reachable*.
        """
        condition = self._read_condition
        if condition is LocalCondition.READY and self._probing:
            return LocalCondition.PAUSED
        return condition

    @property
    def recovering_reason(self) -> str | None:
        """The reason of the pause that ended, while the probe read after it
        has not succeeded yet (a fixed code); otherwise None."""
        if self._probing and self._read_condition is LocalCondition.READY:
            return self._probe_reason
        return None

    @property
    def probing(self) -> bool:
        """#186: a pause ended and the gateway has not answered a read since:
        only the probe read of this service may go to the gateway."""
        return self._probing and self._read_condition is LocalCondition.READY

    @property
    def ramping(self) -> bool:
        """#186: the probe after a pause succeeded, the reads still run one
        at a time (ramp-up) and one of them runs now: a direct read waits for
        it as for the probe. Between them (with a long interval nothing may
        fall due for a while) a direct read may go."""
        return (
            not self._probing
            and self._ramp_left > 0
            and bool(self._workers)
            and self._read_condition is LocalCondition.READY
        )

    @property
    def _one_at_a_time(self) -> bool:
        """#186: only one read of this service at a time (probe, ramp-up)."""
        return self._probing or self._ramp_left > 0

    def recovery_diagnostics(self) -> dict[str, object]:
        """#186: the state of the recovery after a pause, fixed codes and
        counts only: the stage (probe, ramp-up or normal), the reads of the
        ramp-up still to come, successful reads in a row, the pause step the
        next failure would use and the ramp-ups so far."""
        stage = "normal"
        if self._probing:
            stage = "probe"
        elif self._ramp_left > 0:
            stage = "ramp_up"
        return {
            "stage": stage,
            "ramp_up_reads_left": self._ramp_left,
            "successes_in_row": self._in_row,
            "pause_step": self._failures,
            "ramp_ups": self._ramp_ups,
            "ramp_ups_interrupted": self._ramp_ups_interrupted,
        }

    def _start_ramp(self) -> None:
        """#186: the probe after a pause got its answer."""
        self._probing = False
        self._ramp_left = RAMP_UP_READS
        self._recovered_at = self._clock()
        self._ramp_ups += 1

    def _note_failure(self) -> None:
        """#186: a read without an answer: no run of successes, and a
        ramp-up starts again (one at a time, from its first read)."""
        self._in_row = 0
        if self._ramp_left:
            self._ramp_left = RAMP_UP_READS

    @property
    def _read_condition(self) -> LocalCondition:
        """Whether reads may start: a pause that ended allows the probe."""
        if self._blocked == ReadProblem.AUTH_REQUIRED:
            return LocalCondition.AUTH_REQUIRED
        if self._blocked == TransportFailure.TLS_CHANGED:
            return LocalCondition.CERTIFICATE_CHANGED
        if self._closed or self._blocked or self._fault or not self._current():
            return LocalCondition.UNAVAILABLE
        if not self._identity_confirmed:
            return LocalCondition.INITIALIZING
        if self.budget.pause_seconds:
            return LocalCondition.PAUSED
        return LocalCondition.READY

    def read_load(self) -> ReadLoad:
        """LAT01: the load of each read track, from the starts per minute its
        plan needs, its current spacing (brake included) and the times of its
        recent reads; no request."""
        now = self._clock()
        budget = self.budget
        loads = {
            track: TrackLoad(
                needed=needed_starts(self.inventory, track),
                start_gap=budget.start_gap(now, track=track),
                average_response=budget.average_response(track),
                average_read=budget.average_read(track),
            )
            for track in TRACKS
        }
        return read_load(
            loads[ReadTrack.SIGNALS],
            loads[ReadTrack.DATA_POINTS],
            budget.brake_active,
        )

    def fast_estimate(self, paths: frozenset[str]) -> FastEstimate:
        """LAT01 C: the load of the data point track with ``paths`` read
        fast, without the brake (fast reads stop while it is active); no
        request."""
        now = self._clock()
        track, budget = ReadTrack.DATA_POINTS, self.budget
        # The time the signal track leaves free, also without the brake.
        signals = TrackLoad(
            needed=needed_starts(self.inventory, ReadTrack.SIGNALS),
            start_gap=budget.start_gap(now, track=ReadTrack.SIGNALS, braked=False),
            average_response=budget.average_response(ReadTrack.SIGNALS),
            average_read=budget.average_read(ReadTrack.SIGNALS),
        )
        return fast_estimate(
            self.inventory,
            paths,
            budget.start_gap(now, track=track, braked=False),
            budget.average_read(track),
            borrowable_seconds(signals),
        )

    def _fast_suspension(self, now: float) -> str | None:
        """Why the chosen fast readings go at the usual pace now, if they do."""
        budget = self.budget
        if pause := budget.pause_seconds:
            # Also for a while after the pause: no burst of fast reads at once.
            self._fast_hold_until = max(self._fast_hold_until, now + pause + FAST_HOLD)
            return "pause"
        if budget.brake_active:
            return "brake"
        if now < self._fast_hold_until:
            return "hold"
        if now >= self._fast_load_at:
            self._fast_load_at = now + FAST_LOAD_CHECK
            percent = self.fast_estimate(self.inventory.fast_paths()).percent
            if not self._fast_overload:
                over = self._fast_over + 1 if percent > FAST_LIMIT_PERCENT else 0
                self._fast_over = over
                if over >= FAST_OVERLOAD_CHECKS:
                    self._fast_overload = True
                    self._fast_over = 0
                    self._fast_load_until = now + FAST_LOAD_HOLD
            elif percent < FAST_RESUME_PERCENT and now >= self._fast_load_until:
                self._fast_overload = False
        return "load" if self._fast_overload else None

    def _update_fast(self, now: float) -> None:
        """LAT01 C: suspend or resume the fast reads. Suspended, the next read
        of a fast reading moves to its usual interval; resumed, the fast
        readings start again spread over one fast period (one that is due by
        now stays due)."""
        inventory = self.inventory
        reason = self._fast_suspension(now) if inventory.fast_paths() else None
        self.fast_reason = reason
        suspended = reason is not None
        if suspended is inventory.fast_suspended:
            return
        if suspended:
            inventory.suspend_fast()
        else:
            inventory.resume_fast(now)

    def _fast_refused(self, result: ReadResult) -> None:
        """A deferred read, a rate limit or a server error: the fast readings
        go at the usual pace for ``FAST_HOLD`` seconds."""
        status = result.status
        if (
            result.state is ReadState.DEFERRED
            or status == 429
            or (status is not None and status >= 500)
        ):
            self._fast_hold_until = max(
                self._fast_hold_until, self._clock() + FAST_HOLD
            )

    def fast_state(self) -> dict[str, object]:
        """LAT01 C: the fast reads for the diagnostics, without values."""
        inventory = self.inventory
        chosen = inventory.fast_paths()
        ready = sorted(
            record.request.path
            for record in inventory.records.values()
            if record.request.path in chosen and inventory.fast_ready(record.request)
        )
        suspended = bool(chosen) and self.fast_reason is not None
        return {
            "chosen": len(chosen),
            "active": ready,
            "suspended": suspended,
            "suspend_reason": self.fast_reason if suspended else None,
            "extra_reads_per_minute": 0.0
            if suspended
            else round(fast_extra(inventory, frozenset(ready)), 1),
        }

    def rotation_state(self) -> dict[str, object]:
        """#131: the radio devices read in turn (diagnostics, no IDs)."""
        return self.inventory.rotation_state()

    def snapshot(self) -> PollSnapshot:
        now = self._clock()
        condition = self.condition
        return PollSnapshot(
            condition,
            self._identity_confirmed,
            tuple(
                self.inventory.view(r, now, source_ready=condition in _SUPPLYING)
                for r in self.inventory.records.values()
            ),
            self.planner.cursor,
            self.planner.exhausted,
            max(0.0, self.planner.discovery_pause_until - now),
            self.budget.pause_seconds,
            len(self.planner.operations),
            self._blocked
            or self._fault
            or self.planner.discovery_problem
            or self.inventory.signal_problem,
        )

    def _carry_forward(self, now: float, ready: bool) -> bool:
        """O13: work out again only the views that can have changed.

        A view is kept while its record, its freshness period and the
        readiness of the source are the same and its freshness cannot have
        changed with time. Returns whether a published part (resource,
        freshness, availability, problem, observation) or the order changed.
        """
        inventory = self.inventory
        records = inventory.records
        token = self._period_token() if self._period_token is not None else None
        same_periods = token is not None and _same(self._shown_token, token)
        self._shown_token = token
        stamp = self._shown_stamp
        if (
            stamp is not None
            and stamp[0] is inventory
            and same_periods
            and records is self._shown_records
            and ready is self._shown_ready
            and now < self._next_change
            and len(self._shown) == len(records)
            and not inventory.touched_all
        ):
            # X16: no freshness is due. Without a changed record every view
            # stays as published; with a few, only theirs are worked out.
            if stamp[1] == inventory.revision:
                return False
            if (changed := self._carry_touched(now, ready)) is not None:
                return changed
        everything = (
            records is not self._shown_records or ready is not self._shown_ready
        )
        previous = self._shown
        shown: dict[str, _Shown] = {}
        changed = len(previous) != len(records)
        replaced = False
        soonest = math.inf
        for target, record in records.items():
            item = previous.get(target)
            if item is None or item.record is not record:
                replaced = True
            interval = (
                item.interval
                if same_periods
                and item is not None
                and item.record is record
                and item.scheduled == record.scheduled_period
                else inventory.freshness_period(record)
            )
            if (
                not everything
                and item is not None
                and now < item.renew
                and item.current(record, interval)
            ):
                shown[target] = item
                soonest = min(soonest, item.renew)
                continue
            view, renew = inventory.timed_view(
                record, now, source_ready=ready, interval=interval
            )
            part = (
                target,
                view.freshness,
                view.available,
                view.problem,
                view.observation,
            )
            if item is None or item.part != part:
                changed = True
            soonest = min(soonest, renew)
            shown[target] = _Shown(
                record,
                record.observation,
                record.invalid,
                record.active,
                record.problem,
                record.actual_interval,
                record.scheduled_period,
                interval,
                renew,
                view,
                part,
            )
        if not changed and replaced and list(previous) != list(shown):
            changed = True
        self._shown, self._shown_records, self._shown_ready = shown, records, ready
        self._shown_stamp = (inventory, inventory.revision)
        inventory.touched.clear()
        inventory.touched_all = False
        self._next_change = soonest
        return changed

    def _carry_touched(self, now: float, ready: bool) -> bool | None:
        """X16: work out again only the views of the changed records.

        Same result as ``_carry_forward`` for the case it is called in (same
        records, readiness and periods, no freshness due). None when a changed
        record is not one of the published views: then all are checked.
        """
        inventory = self.inventory
        records, previous = inventory.records, self._shown
        targets = []
        for target in inventory.touched:
            record, item = records.get(target), previous.get(target)
            if record is None or item is None or item.record is not record:
                return None
            targets.append((target, record, item))
        shown = dict(previous)
        changed = False
        soonest = self._next_change
        for target, record, item in targets:
            interval = (
                item.interval
                if item.scheduled == record.scheduled_period
                else inventory.freshness_period(record)
            )
            view, renew = inventory.timed_view(
                record, now, source_ready=ready, interval=interval
            )
            part = (
                target,
                view.freshness,
                view.available,
                view.problem,
                view.observation,
            )
            if item.part != part:
                changed = True
            soonest = min(soonest, renew)
            shown[target] = _Shown(
                record,
                record.observation,
                record.invalid,
                record.active,
                record.problem,
                record.actual_interval,
                record.scheduled_period,
                interval,
                renew,
                view,
                part,
            )
        self._shown, self._next_change = shown, soonest
        self._shown_stamp = (inventory, inventory.revision)
        inventory.touched.clear()
        return changed

    def _publish(self) -> None:
        now = self._clock()
        condition = self.condition
        changed = self._carry_forward(now, condition in _SUPPLYING)
        if self._next_change + RENEW_MARGIN < self._expiry_at:
            # A new reading ages earlier than the expiry timer looks next (it
            # looks a margin after a change; without it each one woke it).
            self._age_wake.set()
        pause = max(0.0, self.planner.discovery_pause_until - now)
        problem = (
            self._blocked
            or self._fault
            or self.planner.discovery_problem
            or self.inventory.signal_problem
        )
        head = (
            condition,
            self._identity_confirmed,
            problem,
            self.planner.cursor,
            self.planner.exhausted,
            len(self.planner.operations),
            bool(pause),
        )
        if not changed and head == self._head:
            return
        self._head = head
        snapshot = PollSnapshot(
            condition,
            self._identity_confirmed,
            tuple(item.view for item in self._shown.values()),
            self.planner.cursor,
            self.planner.exhausted,
            pause,
            self.budget.pause_seconds,
            len(self.planner.operations),
            problem,
        )
        try:
            self._publish_callback(snapshot)
        except Exception:
            _LOGGER.debug("A local reading listener failed", exc_info=True)
            self._recover("local_listener_failed")

    def _recover(self, problem: str) -> None:
        """Pause the reads after a recoverable problem, for a bounded time.

        The pause grows with repeated problems (``FAULT_BACKOFF``) and starts
        again from its first step after a successful read.
        """
        if self._closed or self._blocked or self._fault is not None:
            return
        delay = FAULT_BACKOFF[min(self._faults, len(FAULT_BACKOFF) - 1)]
        now = self._clock()
        last = self._warned.get(problem)
        if not self._faults and (last is None or now - last >= FAULT_WARNING_GAP):
            self._warned[problem] = now
            _LOGGER.warning(
                "Local readings paused after an unexpected problem (%s); "
                "trying again in %d s",
                problem,
                delay,
            )
        else:
            _LOGGER.debug("Local readings paused again (%s) for %d s", problem, delay)
        self._faults += 1
        self._fault, self._fault_until = problem, now + delay
        self.wake()

    def wake(self) -> None:
        self._wake.set()
        self._age_wake.set()

    def periods_changed(self) -> None:
        """G3: the floor or cap may answer differently now (for example an
        entity was enabled): a shorter period applies from now on."""
        self.inventory.periods_changed(self._clock())
        self._shown_token = None
        # LAT01 C: another choice of fast readings: its load is checked anew,
        # not held back by a fall back for the load of the choice before.
        self._fast_load_at = -math.inf
        self._fast_overload = False
        self._fast_over = 0
        self._fast_load_until = 0.0
        self.wake()

    def confirm_identity(self, context: IdentityContext) -> None:
        if (
            context != self.context.identity
            or not self._current()
            or self._closed
            or self._blocked
        ):
            raise StaleLocalRequest()
        self._identity_confirmed, self._failures = True, 0
        self.wake()

    def rescan_state(self) -> str:
        """A6: whether a requested search can start now.

        ``ready``, ``paused`` (the read budget pauses), ``running`` (the
        search of the local resources has not finished) or ``unavailable``.
        """
        condition = self.condition
        if condition is LocalCondition.PAUSED:
            return "paused"
        if condition is not LocalCondition.READY:
            return "unavailable"
        if not self.planner.exhausted:
            return "running"
        return "ready"

    def rescan(self) -> str:
        """A6: search the local resources again, in the usual search slots.

        Also asks again for resources not confirmed so far; every read stays
        within the read budget and the search pauses. ``planned`` or the
        reason it is refused (``rescan_state``).
        """
        state = self.rescan_state()
        if state != "ready":
            return state
        # At once: a second request sees the search as running.
        self.planner.restart_search(self._clock())
        self.wake()
        return "planned"

    def request(self, requests: tuple[ReadRequest, ...]) -> ExplicitOperation:
        if self._closed or not self._current() or self._blocked or self._fault:
            raise StaleLocalRequest()
        operation = self.planner.explicit(requests, self._clock())
        self.wake()
        return operation

    async def start(self) -> None:
        if self._started or self._closed:
            raise ValueError("local_poll_service_already_started")
        self._started = True
        await self._load()
        self._main = asyncio.create_task(self._run(), name="local polling")
        self._age = asyncio.create_task(self._expiry(), name="local value expiry")
        self._publish()

    async def _load(self) -> None:
        """Restore the saved schedule.

        The schedule only caches the polling progress: an unusable one is kept
        as a backup and the reads start with a new schedule. A read error is
        tried again later; until then nothing is read and nothing overwritten.
        """
        try:
            saved = await self.store.load()
            if saved is not None:
                try:
                    restore(self.planner, saved, self._clock())
                except ScheduleStorageError:
                    raise ScheduleCorrupt() from None
        except ScheduleCorrupt:
            try:
                await self.store.set_aside()
            except ScheduleStorageError:
                self._recover("local_schedule_storage_failed")
                return
            _LOGGER.warning(
                "The saved local reading schedule could not be used; it was kept "
                "as a backup and the local readings start with a new schedule"
            )
            saved = None
        except ScheduleStorageError:
            self._recover("local_schedule_storage_failed")
            return
        self._loaded = True
        self._last_save = self._clock()
        self._next_save_check = self._last_save + SAVE_GAP
        if saved is not None:
            self._saved_state = schedule_state(self.planner)

    async def _wait(self, event: asyncio.Event, delay: float) -> None:
        try:
            async with asyncio.timeout(max(0.01, delay)):
                await event.wait()
        except TimeoutError:
            pass

    async def _access_error(
        self, result: ReadResult, started: float | None = None
    ) -> None:
        if result.problem in {
            ReadProblem.AUTH_REQUIRED,
            TransportFailure.TLS_CHANGED,
            "local_identity_conflict",
        }:
            self._blocked = result.problem
            self._identity_confirmed = False
            return
        if result.problem == BUDGET_CLOSED:
            self._stop_quietly()
            return
        if result.problem == "local_budget_storage_failed":
            self._recover(result.problem)
            return
        if (
            started is not None
            and self._paused_at is not None
            and started <= self._paused_at
        ):
            # Both reads of an unreachable gateway fail together: one that
            # started before the running pause (LAT01: or in the same pass,
            # one per track) is the same failure and does not let the pause
            # grow a second time.
            return
        if result.problem == ReadProblem.RATE_LIMITED:
            reason = "rate_limited"
        elif result.problem == ReadProblem.SERVICE_UNAVAILABLE:
            reason = "service_unavailable"
        else:
            reason = "connection"
        steps = CONNECTION_BACKOFF if reason == "connection" else ACCESS_BACKOFF
        delay = steps[min(self._failures, len(steps) - 1)]
        self._failures = min(len(ACCESS_BACKOFF), self._failures + 1)
        if reason == "rate_limited":
            # A longer Retry-After is kept in full; a short or zero one does
            # not stop the growing pause.
            delay = max(delay, result.retry_after_seconds or 0.0)
        self._paused_at = self._clock()
        self._probing, self._probe_reason = True, reason
        self._in_row = 0
        if self._ramp_left:
            # #186: the link failed again during the ramp-up.
            self._ramp_left = 0
            self._ramp_ups_interrupted += 1
        _LOGGER.debug(
            "Local reads pause for %d s (%s, failure %d in a row)",
            delay,
            reason,
            self._failures,
        )
        await self.budget.pause(delay, reason)

    async def _read(self, work: Work) -> None:
        # LAT01: whether the read reached the gateway; then its time from the
        # start until its result was handled counts for the load figure.
        sent = False
        try:
            # P80: a server error of a path that never gave a value pauses
            # only this path (see local_read), unless two come in a row.
            record = self.inventory.records.get(work.request.target)
            result = await self.client.read(
                work.request,
                unconfirmed=record is not None and not record.confirmed,
                borrow=work.borrow,
            )
            sent = result.http_requests > 0
            if self._closed or not self._current() or self._blocked or self._fault:
                return
            self._fast_refused(result)
            if result.state is ReadState.ACCESS_ERROR:
                await self._access_error(result, work.started)
            previous = self.inventory.records.get(work.request.target)
            firmware_changed = (
                work.request.path == "/gateway/versionFirmware"
                and result.observation is not None
                and previous is not None
                and previous.observation is not None
                and previous.observation.data != result.observation.data
            )
            if (
                work.request.path == "/gateway/versionFirmware"
                and result.observation is not None
                and (version := _firmware_string(result.observation)) is not None
            ):
                # P41: also a change while Home Assistant was stopped counts.
                if (
                    not firmware_changed
                    and (previous is None or previous.observation is None)
                    and self.planner.restored_firmware is not None
                    and version != self.planner.restored_firmware
                ):
                    firmware_changed = True
                self.planner.restored_firmware = None
                self.planner.firmware = version
            # #186: a read that started before the last pause of this service
            # says nothing about the link after it.
            earlier = (
                work.started is not None
                and self._paused_at is not None
                and work.started <= self._paused_at
            )
            if result.state is ReadState.SUCCESS and not earlier:
                self._in_row += 1
                if self._probing:
                    # #186: the probe after a pause succeeded: the reads go on
                    # one at a time for a few reads (ramp-up).
                    self._start_ramp()
                    _LOGGER.debug("Local access answers again after a pause")
                elif self._ramp_left:
                    self._ramp_left -= 1
                if self._failures and (
                    self._in_row >= STEADY_READS
                    and (
                        self._recovered_at is None
                        or self._clock() - self._recovered_at >= STEADY_SECONDS
                    )
                ):
                    # #186: the pause steps start again from the first only
                    # after a run of working reads, not after a single one.
                    self._failures = 0
            elif earlier:
                pass
            elif _answered(result):
                if self._probing:
                    # #186: the gateway answered the probe (for example a 404
                    # of a searched path): it is reachable again; the ramp-up
                    # follows. The pause steps are not reset; only a run of
                    # working reads does.
                    self._start_ramp()
                    _LOGGER.debug(
                        "Local access answers again after a pause (HTTP %s)",
                        result.status,
                    )
                elif self._ramp_left:
                    self._ramp_left -= 1
            elif _unanswered(result):
                self._note_failure()
            self.planner.finish(work, result, self._clock())
            if firmware_changed:
                self.planner.reconsider(self._clock())
                if self._firmware_minimum and _below_minimum_firmware(
                    result.observation
                ):
                    # Below the reviewed minimum the local API is not trusted
                    # (P22): pause with the setup's cause instead of reading on.
                    self._blocked = "firmware_update_required"

            self._publish()
            if result.state is ReadState.SUCCESS and self._fault is None:
                self._faults = 0  # the next problem pauses briefly again
        except StaleLocalRequest:
            self._identity_confirmed = False
            self._blocked = "local_configuration_changed"
        except LocalBudgetError as error:
            if str(error) == BUDGET_CLOSED:
                self._stop_quietly()
            else:
                self._recover("local_budget_storage_failed")
        except asyncio.CancelledError:
            raise
        except Exception:
            _LOGGER.debug("A local read failed unexpectedly", exc_info=True)
            self._recover("local_poll_failed")
        finally:
            if sent and work.started is not None:
                self.budget.observe_read(self._clock() - work.started, track=work.track)
            self._read_done(work)
            # The scheduler only; the expiry timer is woken by the
            # publication when a reading ages earlier than it looks next.
            self._wake.set()

    def _read_done(self, work: Work, task: asyncio.Task[None] | None = None) -> None:
        """A read ended: its place in the planner and its task are free.

        Also the done callback of the task: a task cancelled before it ran
        (a fault in the pass that started it) never enters its ``finally``,
        and its read would otherwise hold its track for good.
        """
        self.planner.abandon(work)
        target = work.request.target
        if task is None or self._workers.get(target) is task:
            self._workers.pop(target, None)

    def _drop_stranded(self) -> None:
        """Reads the planner still counts without a running task no longer
        hold a place."""
        for target, work in tuple(self.planner.inflight.items()):
            task = self._workers.get(target)
            if task is None or task.done():
                self.planner.abandon(work)
                self._workers.pop(target, None)

    def _save_due(self, now: float) -> tuple[object, object] | None:
        """The schedule to save now, or None when the file is still current.

        A changed search or record result is saved within ``SAVE_GAP``; due
        times and pauses alone at most every ``SAVE_INTERVAL``. Nothing is
        written while the schedule did not change.
        """
        if not self._loaded or now < self._next_save_check:
            return None
        state = schedule_state(self.planner)
        saved = self._saved_state
        if (
            saved is None
            or state[0] != saved[0]
            or (state[1] != saved[1] and now - self._last_save >= SAVE_INTERVAL)
        ):
            return state
        self._next_save_check = now + SAVE_GAP
        return None

    async def _save(self, state: tuple[object, object] | None = None) -> None:
        """Save the schedule; a failure keeps the reads going and retries."""
        if state is None:
            state = schedule_state(self.planner)
        try:
            await self.store.save(checkpoint(self.planner, self._clock()))
        except ScheduleStorageError:
            delay = SAVE_RETRY[min(self._save_failures, len(SAVE_RETRY) - 1)]
            self._save_failures += 1
            self._next_save_check = self._clock() + delay
            if not self._save_warned:
                self._save_warned = True
                _LOGGER.warning(
                    "The local reading schedule could not be saved; the reads "
                    "go on and saving is tried again later"
                )
            return
        self._saved_state, self._last_save = state, self._clock()
        self._next_save_check = self._last_save + SAVE_GAP
        self._save_failures, self._save_warned = 0, False

    async def _step(self) -> float:
        """One pass of the scheduler; returns how long to wait at most."""
        now = self._clock()
        if self._fault is not None and now >= self._fault_until:
            # Start again with a clean state: nothing in flight, publish anew.
            self._fault, self._head = None, None
            self._drop_stranded()
        if not self._loaded and self._fault is None:
            await self._load()
            now = self._clock()
        if (state := self._save_due(now)) is not None:
            await self._save(state)
        if now >= self._next_prune:
            self.inventory.prune(now)
            self._next_prune = now + PRUNE_GAP
        self._update_fast(now)
        if self.budget.pause_seconds:
            # #186: also a pause another reader of the gateway started (the
            # start check, a stored pause): one probe read when it ends.
            self._probing = True
            if self._ramp_left:
                self._ramp_left = 0
                self._ramp_ups_interrupted += 1
            self._probe_reason = self.budget.pause_reason
            self._probe_pending = True
        condition = self._read_condition
        if condition is LocalCondition.READY:
            if self._probing and self._probe_pending and not self._workers:
                # The probe starts when the pause ends, not only with the next
                # due read: with a long interval the access stood as paused
                # long after the pause of another reader. One read, under the
                # usual spacing of the budget.
                self.planner.probe(now)
            # LAT01: up to one read per track starts in a pass, each under
            # the spacing of its own track. #186: after a pause only one read
            # in all until a read succeeds, and during the ramp-up after it.
            for track in TRACKS:
                if self._one_at_a_time and self._workers:
                    break
                # LAT01: the data point track may borrow the slot of the idle
                # signal track.
                borrow = track is ReadTrack.DATA_POINTS and self.planner.may_borrow(now)
                if (
                    self.budget.busy_for(track, borrow=borrow)
                    or self.budget.start_wait(now, track=track) > 0
                ):
                    continue
                self.planner.start_gaps[track] = self.budget.start_gap(now, track=track)
                work = self.planner.pick(now, track)
                if work is not None:
                    task = asyncio.create_task(
                        self._read(work), name="local scheduled read"
                    )
                    self._workers[work.request.target] = task
                    task.add_done_callback(partial(self._read_done, work))
                    self._probe_pending = False
        if self._blocked or self._fault:
            for task in tuple(self._workers.values()):
                task.cancel()
        self._publish()
        delay = 60.0
        if self._loaded:
            delay = min(delay, max(0.01, self._next_save_check - self._clock()))
        if self._fault is not None:
            delay = min(delay, max(0.01, self._fault_until - self._clock()))
        if self.fast_reason is not None:
            # LAT01 C: look again when fast reads may resume.
            delay = min(
                delay,
                max(0.01, self._fast_hold_until - self._clock())
                if self.fast_reason == "hold"
                else FAST_LOAD_CHECK,
            )
        condition = self._read_condition
        if condition is LocalCondition.READY and not (
            self._one_at_a_time and self._workers
        ):
            # #186: while the probe read (or a read of the ramp-up) runs, its
            # end wakes the scheduler.
            # T1: one clock reading for both gates. The next start of a track
            # needs the planner (due work, its own spacing) and the shared
            # budget (the spacing from the previous start of the track, a
            # pause); wait exactly for the later of the two, and for the
            # track that can start first. A track busy with its own read
            # waits for it: a finished read wakes at once. Busy otherwise (a
            # setup operation, another reader): look again shortly.
            current = self._clock()
            waits = []
            for track in TRACKS:
                borrow = track is ReadTrack.DATA_POINTS and self.planner.may_borrow(
                    current
                )
                if self.budget.busy_for(track, borrow=borrow):
                    if not self.planner.room(track, current):
                        continue
                    waits.append(BUSY_WAIT)
                    continue
                waits.append(
                    max(
                        self.planner.next_wake(current, track) - current,
                        self.budget.start_wait(current, track=track),
                    )
                )
            delay = min(delay, max(0.01, min(waits, default=delay)))
        elif condition is LocalCondition.PAUSED:
            delay = min(delay, self.budget.pause_seconds)
        return delay

    def _stop_quietly(self) -> None:
        """T8: the shared budget closed because Home Assistant stops.

        No further reads start and nothing above DEBUG is logged; the values
        keep their state until the integration is unloaded.
        """
        if not self._stopping:
            _LOGGER.debug("Local readings stop with Home Assistant")
        self._stopping = True
        self.wake()

    async def _run(self) -> None:
        try:
            while not self._closed and not self._stopping and self._current():
                self._wake.clear()
                try:
                    delay = await self._step()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    _LOGGER.debug("Local polling failed unexpectedly", exc_info=True)
                    self._recover("local_poll_failed")
                    delay = (
                        max(0.01, self._fault_until - self._clock())
                        if self._fault is not None
                        else 60.0
                    )
                await self._wait(self._wake, delay)
        finally:
            if not self._current():
                self._identity_confirmed = False
            for task in tuple(self._workers.values()):
                task.cancel()
            self._publish()
            self._age_wake.set()

    async def _expiry(self) -> None:
        """Publish the ageing of the readings, and end expired operations.

        Wakes the scheduler only when an explicit operation expired: the
        scheduler does not depend on the freshness of the readings.
        """
        while not self._closed and self._current():
            now = self._clock()
            expired = False
            try:
                pending = len(self.planner.operations)
                self.planner.expire_operations(now)
                expired = len(self.planner.operations) != pending
                self._publish()
                deadlines = [op.deadline for op in self.planner.operations]
                if math.isfinite(self._next_change):
                    # The exact time; the view is worked out a little early.
                    deadlines.append(self._next_change + RENEW_MARGIN)
                wake = min(deadlines, default=now + 60.0)
            except Exception:
                _LOGGER.debug("Local value expiry failed unexpectedly", exc_info=True)
                self._recover("local_poll_failed")
                wake = now + 60.0
            if expired:
                self._wake.set()
            # Nothing awaited since the readings were looked at: a later
            # publication wakes the timer if a reading ages earlier.
            self._age_wake.clear()
            self._expiry_at = max(now + 0.01, wake)
            await self._wait(self._age_wake, wake - now)
            self._expiry_at = math.inf

    async def _close(self) -> None:
        self._closed = True
        self.wake()
        tasks = tuple(
            t for t in (self._main, self._age, *self._workers.values()) if t is not None
        )
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for operation in tuple(self.planner.operations):
            self.planner.cancel(operation)
        await self.client.close()
        if self._loaded:
            await self._save()  # also unchanged: the remaining times are current
        self._publish()

    async def close(self) -> None:
        if self._close_task is None:
            self._close_task = asyncio.create_task(
                self._close(), name="close local polling"
            )
        await asyncio.shield(self._close_task)
