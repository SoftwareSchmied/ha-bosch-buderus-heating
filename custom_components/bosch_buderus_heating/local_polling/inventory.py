"""Bounded resource observations and independent monotonic freshness."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from ..gateway_identity import IdentityContext
from ..local_api.catalog import ReadRequest, make_request, response_schema
from ..local_api.models import JsonValue, LocalObservation, ReferenceList
from ..local_probe import TransportFailure
from ..local_read import ReadProblem, ReadResult, ReadState
from ..radio_rotation import (
    EMPTY_PLAN,
    MINUTE,
    RoundPlan,
    device_order,
    next_turn,
    plan_round,
    round_turns,
)
from .policy import (
    FAST_PERIOD,
    MAX_RECORDS,
    MAX_RETAINED_BYTES,
    MAX_RETAINED_NODES,
    MAX_SIGNALS,
    PollClass,
    category,
    fast_eligible,
    period,
    validate_interval,
)

NOT_FOUND_STATUSES = frozenset({403, 404, 406})
NOT_FOUND_RETRY = 7 * 86400
# X153 (#166): a path that gave a value before and then answers 403, 404 or
# 406 may be missing only for now (a busy or restarting gateway): it is asked
# again after five and 15 minutes and then hourly until it answers again, never
# later. Only a path that never gave a value waits up to NOT_FOUND_RETRY.
SEEN_NOT_FOUND_RETRY = (300.0, 900.0, 3600.0)
# 409 means "not available now" (for example a tariff function switched off in
# the app), which the owner can change at any time: it is no error, but asked
# again sooner than a path the gateway does not have.
UNAVAILABLE_STATUSES = frozenset({409})
UNAVAILABLE_RETRY = (900, 3600, 21600)
# The reasons of a 403, 404 or 406 (NOT_FOUND_STATUSES) of a path.
NOT_FOUND_PROBLEMS = frozenset(
    {ReadProblem.FORBIDDEN, ReadProblem.NOT_FOUND, ReadProblem.NOT_ACCEPTABLE}
)
# An invalid answer or a server error (5xx) of a path that never gave a value
# (P80, #168: a gateway answering a path it does not support with 5xx) is
# asked again after 15 minutes, an hour and then daily: unlike 404 a server
# error says nothing certain about the path, and one request a day costs
# nothing. A firmware or access change asks again at once.
SERVER_ERROR_RETRY = (900, 3600, 86400)
# #131: a radio device reading read in turn is next due at the start of its
# next minute that is at least this far from the start of the last read.
TURN_MARGIN = 30.0
_DEVICE_TEMPLATE = "/devices/{deviceId}/"
# O13: a view is worked out again this long before its freshness changes.
RENEW_MARGIN = 0.001
# A reading becomes late only this long after its interval: at least 10 s,
# at least a tenth of the interval. The next read is due one interval after
# the previous one *started*, so a slightly later start or a slower answer
# never shows a punctually read value as late. Expiry stays at three
# intervals.
LATE_GRACE_SECONDS = 10.0
LATE_GRACE_SHARE = 0.1
# A known resource without a usable value in this process (after a restart,
# or after an invalid answer) is asked again after these delays, never later
# than its period; a working answer starts them again.
QUICK_RETRY = (30.0, 60.0, 120.0, 300.0)


class Freshness(StrEnum):
    UNCONFIRMED = "unconfirmed"
    FRESH = "fresh"
    LATE = "late"
    EXPIRED = "expired"


@dataclass(slots=True)
class ResourceRecord:
    request: ReadRequest = field(repr=False)
    due: float
    created: float
    confirmed: bool = False
    observation: LocalObservation | None = field(default=None, repr=False)
    invalid: bool = False
    active: bool = True
    failures: int = 0
    signal_misses: int = 0
    last_attempt: float | None = None
    previous_success: float | None = None
    actual_interval: float | None = None
    problem: str | None = None
    retained_bytes: int = 0
    retained_nodes: int = 0
    # When the gateway stopped listing this signal (P41); None while listed.
    inactive_since: float | None = None
    # Period scheduled at the last read: a later, shorter cap must not expire a
    # reading before its next read is even due.
    scheduled_period: int | None = None
    # T7: timeouts in a row of a known resource; only the first is repeated
    # early.
    timeouts: int = 0
    # Quick retries used since the last working answer (see QUICK_RETRY).
    retries: int = 0


def _withdrawn(record: ResourceRecord) -> bool:
    """P83: a path that gave a value and is missing for now (403/404/406)."""
    return record.confirmed and record.invalid and record.problem in NOT_FOUND_PROBLEMS


@dataclass(frozen=True, slots=True)
class ResourceView:
    request: ReadRequest = field(repr=False)
    freshness: Freshness
    available: bool
    age_seconds: float | None
    target_interval_seconds: int | None
    actual_interval_seconds: float | None
    problem: str | None
    observation: LocalObservation | None = field(repr=False)


def late_after(interval: float) -> float:
    """The age from which a reading with this interval is late."""
    return interval + max(LATE_GRACE_SECONDS, LATE_GRACE_SHARE * interval)


def represented_size(value: JsonValue) -> tuple[int, int]:
    """Account for represented UTF-8 JSON, not exact Python heap size."""
    if isinstance(value, Mapping):
        costs = [
            (len(json.dumps(k, ensure_ascii=False).encode()) + 1, 0) for k in value
        ]
        costs.extend(represented_size(v) for v in value.values())
        return 2 + max(0, len(value) - 1) + sum(c[0] for c in costs), 1 + sum(
            c[1] for c in costs
        )
    if isinstance(value, tuple):
        costs = [represented_size(v) for v in value]
        return 2 + max(0, len(value) - 1) + sum(c[0] for c in costs), 1 + sum(
            c[1] for c in costs
        )
    encoded = (
        str(value)
        if isinstance(value, Decimal)
        else json.dumps(value, ensure_ascii=False)
    )
    return len(encoded.encode()), 1


class ResourceInventory:
    def __init__(
        self,
        context: IdentityContext,
        interval: int = 60,
        cap: Callable[[ReadRequest], int | None] | None = None,
        floor: Callable[[ReadRequest], int | None] | None = None,
        fast: Callable[[], frozenset[str]] | None = None,
    ) -> None:
        self.context = context
        self.interval = validate_interval(interval)
        self._cap = cap
        self._floor = floor
        # LAT01 C: the paths chosen for fast reads (already limited to the
        # ones an enabled entity shows from its local value), and whether
        # they are read at the usual pace for now (brake, pause, load).
        self._fast = fast
        self.fast_suspended = False
        self.records: dict[str, ResourceRecord] = {}
        self.signal_ids: frozenset[str] = frozenset()
        self.signal_problem: str | None = None
        self.retained_bytes = 0
        self.retained_nodes = 0
        # X16: every change of a record (or of the record set) is counted and
        # the changed targets are noted, so the published views are only
        # worked out again for them. ``touched_all``: too many to name.
        self.revision = 0
        self.touched: set[str] = set()
        self.touched_all = False
        # #131: the radio devices whose live readings are read in turn: at
        # most five devices per minute, each round at most five minutes. The
        # minutes count from ``rotation_epoch`` (the start of the polling
        # plan, set by the service), so each turn starts with a section.
        self.rotation_epoch = 0.0
        self._members = 0
        self._device_key: tuple[object, ...] | None = None
        self._devices: tuple[str, ...] = ()
        self._plans: dict[int, RoundPlan] = {}

    def touch(self, record: ResourceRecord) -> None:
        """X16: the record changes now (call before the change)."""
        self.revision += 1
        self.touched.add(record.request.target)

    def add(self, request: ReadRequest, now: float) -> ResourceRecord:
        response_schema(request)
        if (
            category(request) in {PollClass.HISTORY, PollClass.ADMINISTRATION}
            or request.query
        ):
            raise ValueError("local_periodic_request_required")
        if (
            request.definition.template == "/signals/{signalId}"
            and request.path.removeprefix("/signals/") not in self.signal_ids
        ):
            raise ValueError("unconfirmed_local_signal")
        if (record := self.records.get(request.target)) is not None:
            return record
        if len(self.records) >= MAX_RECORDS:
            raise ValueError("local_resource_limit")
        record = ResourceRecord(request, now, now)
        self.records[request.target] = record
        self._members += 1
        self.touch(record)
        return record

    def rotating_device(self, request: ReadRequest) -> str | None:
        """#131: the radio device of a live device reading, read in turn."""
        template = request.definition.template
        if (
            not template.startswith(_DEVICE_TEMPLATE)
            or request.query
            or category(request) is not PollClass.LIVE
        ):
            return None
        return request.path.split("/")[2]

    def rotation_devices(self) -> tuple[str, ...]:
        """The radio devices with a confirmed live reading, in stable order."""
        key = (id(self.records), len(self.records), self._members)
        if key != self._device_key:
            found = {
                device
                for record in self.records.values()
                if record.confirmed
                and record.active
                and not _withdrawn(record)
                and (device := self.rotating_device(record.request)) is not None
            }
            self._devices = tuple(sorted(found, key=device_order))
            self._device_key = key
            self._plans = {
                turns: plan_round(self._devices, turns, plan)
                for turns, plan in self._plans.items()
            }
        return self._devices

    def rotation_plan(self, turns: int) -> RoundPlan:
        """The turns of the devices in a round of ``turns`` minutes."""
        devices = self.rotation_devices()
        if not devices:
            return EMPTY_PLAN
        plan = self._plans.get(turns)
        if plan is None:
            plan = self._plans[turns] = plan_round(devices, turns)
        return plan

    def rotation_seconds(self) -> int:
        """The shortest round of the devices (60 s up to five minutes)."""
        return int(round_turns(len(self.rotation_devices()), MINUTE) * MINUTE)

    def _turn_due(
        self, record: ResourceRecord, began: float, interval: int
    ) -> float | None:
        """#131: when a radio device reading read in turn is due next: the
        start of the next minute of its device's turn, at least
        ``TURN_MARGIN`` after the last read began; None for any other."""
        device = self.rotating_device(record.request)
        if device is None or interval == FAST_PERIOD:
            return None
        turns = max(1, math.ceil(interval / MINUTE - 1e-9))
        slot = self.rotation_plan(turns).slots.get(device)
        if slot is None:
            return None
        return next_turn(self.rotation_epoch, slot, turns, began + TURN_MARGIN)

    def rotation_state(self) -> dict[str, object]:
        """#131: the devices read in turn, without IDs (diagnostics)."""
        devices = self.rotation_devices()
        if not devices:
            return {"devices": 0, "devices_per_minute": 0, "round_seconds": None}
        periods = [
            value
            for record in self.records.values()
            if record.confirmed
            and record.active
            and self.rotating_device(record.request) is not None
            and (value := self.base_period(record.request)) is not None
        ]
        turns = max(
            1, math.ceil(min(periods, default=self.rotation_seconds()) / MINUTE - 1e-9)
        )
        plan = self.rotation_plan(turns)
        return {
            "devices": len(devices),
            "devices_per_minute": plan.per_turn,
            "round_seconds": turns * MINUTE,
        }

    def period(self, request: ReadRequest) -> int | None:
        """The period the next read is planned with.

        LAT01 C: ``FAST_PERIOD`` for a chosen fast reading (``is_fast``),
        otherwise the usual period (``base_period``).
        """
        value = self.base_period(request)
        if value is not None and self.is_fast(request):
            return FAST_PERIOD
        return value

    def fast_paths(self) -> frozenset[str]:
        """The chosen fast paths, whether they are read fast now or not."""
        return self._fast() if self._fast is not None else frozenset()

    def is_fast(self, request: ReadRequest) -> bool:
        """LAT01 C: whether this reading is read every ``FAST_PERIOD`` now.

        Only a chosen live data point that gave a value and still gives it (a
        missing or withdrawn one keeps its retry rules), and only while fast
        reads are not suspended. The configured interval, the cap of a paired
        cloud and the hourly rule do not apply to it.
        """
        return not self.fast_suspended and self.fast_ready(request)

    def fast_ready(self, request: ReadRequest) -> bool:
        """``is_fast`` without the suspension: chosen and readable fast."""
        if self._fast is None:
            return False
        record = self.records.get(request.target)
        return (
            record is not None
            and record.confirmed
            and record.active
            and not record.invalid
            and record.request.path in self._fast()
            and fast_eligible(record.request)
        )

    def base_period(self, request: ReadRequest) -> int | None:
        """Usual period, including the cap of a paired cloud reading.

        ``floor`` slows a reading nobody shows (G3): never below it, and it
        never makes a reading more frequent.
        """
        value = period(
            request, self.interval, self._cap(request) if self._cap else None
        )
        if value is not None and self.rotating_device(request) is not None:
            # #131: a radio device reading read in turn: whole minutes, at
            # least the round of its devices.
            value = max(
                math.ceil(value / MINUTE) * int(MINUTE), self.rotation_seconds()
            )
        if value is None or self._floor is None:
            return value
        slowest = self._floor(request)
        return value if slowest is None else max(value, slowest)

    def periods_changed(self, now: float) -> bool:
        """A shorter period applies at once, not only after the longer wait.

        A reading scheduled with a longer period (for example while its
        entities were disabled) is due when its new period has passed since
        the last attempt. Returns whether a due time moved.
        """
        moved = False
        for record in self.records.values():
            if (
                not record.confirmed
                or record.last_attempt is None
                or record.scheduled_period is None
            ):
                continue
            interval = self.period(record.request)
            if interval is None or interval >= record.scheduled_period:
                continue
            due = max(now, record.last_attempt + interval)
            if due < record.due:
                record.due, moved = due, True
        return moved

    def suspend_fast(self) -> None:
        """LAT01 C: the fast readings go at the usual pace: one planned with
        ``FAST_PERIOD`` is next due one usual period after its last read,
        not 10 seconds after it."""
        self.fast_suspended = True
        for record in self.records.values():
            if (
                record.last_attempt is None
                or record.scheduled_period != FAST_PERIOD
                or not self.fast_ready(record.request)
                or (usual := self.base_period(record.request)) is None
            ):
                continue
            record.due = max(record.due, record.last_attempt + usual)

    def resume_fast(self, now: float) -> None:
        """LAT01 C: the fast readings are read fast again, spread over one
        ``FAST_PERIOD`` after ``now`` (no burst of them at once); one
        due earlier keeps its time."""
        self.fast_suspended = False
        ready = sorted(
            (record.due, record.request.target, last, record)
            for record in self.records.values()
            if (last := record.last_attempt) is not None
            and self.fast_ready(record.request)
        )
        for index, (_due, _target, last, record) in enumerate(ready, 1):
            due = max(last + FAST_PERIOD, now + FAST_PERIOD * index / len(ready))
            if due < record.due:
                record.due = due

    def freshness_period(self, record: ResourceRecord) -> int | None:
        """Period for ageing: never shorter than the one scheduled at the read.

        LAT01 C: always from the usual period, also for a fast reading; a
        reading read every 10 s does not become late after 20 s.
        """
        current = self.base_period(record.request)
        if current is None or record.scheduled_period is None:
            return current
        return max(current, record.scheduled_period)

    def _drop_observation(self, record: ResourceRecord) -> None:
        self.retained_bytes -= record.retained_bytes
        self.retained_nodes -= record.retained_nodes
        record.retained_bytes = record.retained_nodes = 0
        record.observation = None
        self.touch(record)

    def accept(
        self, result: ReadResult, now: float, *, started: float | None = None
    ) -> bool:
        """Record a read that ended at ``now`` (see ``_accept``)."""
        record = self.records[result.request.target]
        withdrawn = _withdrawn(record)
        try:
            return self._accept(result, now, started=started)
        finally:
            if _withdrawn(record) != withdrawn:
                # #131: a withdrawn radio device leaves the turns, and joins
                # them again with its next value.
                self._members += 1

    def _accept(
        self, result: ReadResult, now: float, *, started: float | None = None
    ) -> bool:
        """Record a read that ended at ``now``.

        T3: the next read is due one period after the read *started*, so the
        time a read takes does not add to every interval. A deferred read
        changes nothing (it is due again at once); never earlier than ``now``,
        so one read is never repeated at once.
        """
        record = self.records[result.request.target]
        self.touch(record)
        interval = self.period(record.request)
        assert interval is not None
        if result.state is ReadState.DEFERRED:
            return False
        # P83: a path that gave a value and is missing for now (X153): other
        # failures in between (a server error, a timeout) say nothing new
        # about it; it stays withdrawn and is asked again within the hour.
        missing_for_now = _withdrawn(record)
        began = now if started is None else min(started, now)
        record.last_attempt = began
        turn = self._turn_due(record, began, interval)
        record.due = max(now, began + interval if turn is None else turn)
        record.scheduled_period = interval
        # T7: a single timeout must not let a value expire. A known resource
        # is read once more as soon as the start spacing allows (after a
        # pause of the access, if there is one); every further timeout in a
        # row waits for its period again.
        if result.problem == TransportFailure.TIMEOUT and record.confirmed:
            if not record.timeouts:
                record.due = now
            record.timeouts = min(record.timeouts + 1, 2)
        else:
            record.timeouts = 0
        if result.state is ReadState.ACCESS_ERROR:
            # Source health and the shared pause have their own owner.
            if (
                not record.confirmed
                and result.status is not None
                and result.status >= 500
                and record.problem == ReadProblem.SERVICE_UNAVAILABLE
            ):
                # P80: a path that never gave a value and answered a server
                # error before (for example before a restart) paused the
                # access this time (the second in a row): it keeps waiting
                # longer and longer. A path without such a history keeps its
                # usual interval: during a real outage of a new gateway its
                # first pause must not hold it back for 15 minutes.
                self._unconfirmed_failed(record, now, result)
                return False
            self._retry_soon(record, now, interval)
            if missing_for_now:
                record.due = min(record.due, now + SEEN_NOT_FOUND_RETRY[-1])
            return False
        if result.state is ReadState.SUCCESS:
            observation = result.observation
            if (
                observation is None
                or observation.context != self.context
                or observation.request != record.request
                or not math.isfinite(observation.observed_monotonic)
                or observation.observed_monotonic > now
            ):
                raise ValueError("invalid_local_poll_observation")
            if (
                record.observation is not None
                and observation.observed_monotonic
                < record.observation.observed_monotonic
            ):
                return False
            size, nodes = represented_size(observation.document)
            if (
                self.retained_bytes - record.retained_bytes + size > MAX_RETAINED_BYTES
                or self.retained_nodes - record.retained_nodes + nodes
                > MAX_RETAINED_NODES
            ):
                record.invalid, record.problem = True, "local_memory_limit"
                self._retry_soon(record, now, interval)
                return False
            if observation.request.path == "/signals" and not self._signals(
                observation, now
            ):
                record.invalid, record.problem = True, self.signal_problem
                self._retry_soon(record, now, interval)
                return False
            prior = record.previous_success
            record.actual_interval = (
                observation.observed_monotonic - prior if prior is not None else None
            )
            record.previous_success = observation.observed_monotonic
            self._drop_observation(record)
            self.retained_bytes += size
            self.retained_nodes += nodes
            record.retained_bytes, record.retained_nodes = size, nodes
            record.observation = observation
            if not record.confirmed:
                # #131: a new radio device joins the turns at once.
                self._members += 1
                record.confirmed = True
                if (turn := self._turn_due(record, began, interval)) is not None:
                    record.due = max(now, turn)
            record.invalid, record.failures = False, 0
            record.problem, record.retries = None, 0
            return True
        timed_out = result.problem == TransportFailure.TIMEOUT
        # RV5: while the value is withdrawn, only another 403, 404 or 406
        # replaces its reason; any other failure (a timeout, an unreadable
        # answer, a conflict) says nothing new, so it stays missing for now.
        if result.status in NOT_FOUND_STATUSES or not missing_for_now:
            record.problem = result.problem
        if record.confirmed:
            # A timeout never shows a withdrawn value again (P83).
            record.invalid = record.invalid or not timed_out
            self._retry_soon(record, now, interval)
            if result.status in NOT_FOUND_STATUSES or missing_for_now:
                # X153: a path that gave a value is missing only for now: never
                # longer than an hour without a new question, also when its
                # period is longer (for example daily values).
                record.due = min(record.due, now + SEEN_NOT_FOUND_RETRY[-1])
        else:
            self._unconfirmed_failed(record, now, result)
        return False

    @staticmethod
    def _unconfirmed_failed(
        record: ResourceRecord, now: float, result: ReadResult
    ) -> None:
        """The growing wait of a path that never gave a value."""
        schedule = (
            (300, 900, 3600, 86400)
            if result.problem == TransportFailure.TIMEOUT
            # O42: after the third "not found/denied" only weekly; a
            # firmware or access change and a new search ask at once.
            else (
                (3600, 21600, NOT_FOUND_RETRY)
                if result.status in NOT_FOUND_STATUSES
                else UNAVAILABLE_RETRY
                if result.status in UNAVAILABLE_STATUSES
                # Invalid answers and server errors (P80, #168).
                else SERVER_ERROR_RETRY
            )
        )
        record.due = now + schedule[min(record.failures, len(schedule) - 1)]
        record.failures = min(record.failures + 1, 4)

    @staticmethod
    def _retry_soon(record: ResourceRecord, now: float, interval: int) -> None:
        """A failed read of a known resource that has no usable value now.

        After a restart a known resource has no value in this process yet (a
        restored signal stays inactive until a valid signal list), and an
        invalid answer withdraws the value. One failure must not keep it
        missing for a whole period (up to a day): it is asked again after a
        short, growing delay (``QUICK_RETRY``), never later than its period.
        A value that is still usable (for example after a timeout) keeps its
        due time.
        """
        if not record.confirmed or (
            record.observation is not None and not record.invalid
        ):
            return
        if record.retries < len(QUICK_RETRY):
            delay = min(QUICK_RETRY[record.retries], interval)
            record.due = min(record.due, now + delay)
            record.retries += 1

    def _signals(self, observation: LocalObservation, now: float) -> bool:
        data = observation.data
        if not isinstance(data, ReferenceList) or len(data.references) != len(
            data.signal_ids
        ):
            self.signal_problem = "invalid_local_signal_list"
            return False
        ids = data.signal_ids
        self.touched_all = True  # the records of the listed signals change
        known = self.signal_ids or any(
            record.request.definition.template == "/signals/{signalId}"
            for record in self.records.values()
        )
        if not ids and known:
            # An empty list after known signals is no answer, not removal (P41).
            self.signal_problem = "empty_local_signal_list"
            return False
        if len(ids) > MAX_SIGNALS:
            self.signal_problem = "local_signal_limit"
            return False
        requests = [
            make_request(
                "/signals/{signalId}", parameters={"signalId": name}, signal_ids=ids
            )
            for name in sorted(ids)
        ]
        if (
            len(self.records) + sum(r.target not in self.records for r in requests)
            > MAX_RECORDS
        ):
            self.signal_problem = "local_resource_limit"
            return False
        self.signal_ids = ids
        self.signal_problem = None
        for record in self.records.values():
            if record.request.definition.template != "/signals/{signalId}":
                continue
            if record.request.path.removeprefix("/signals/") not in ids:
                record.signal_misses = min(2, record.signal_misses + 1)
                if record.signal_misses == 2:
                    record.active = False
                    if record.inactive_since is None:
                        record.inactive_since = now
            else:
                if not record.active:
                    record.due, record.invalid = now, True
                record.active, record.signal_misses = True, 0
                record.inactive_since = None
        for request in requests:
            self.add(request, now)
        return True

    def view(
        self, record: ResourceRecord, now: float, *, source_ready: bool
    ) -> ResourceView:
        return self.timed_view(
            record,
            now,
            source_ready=source_ready,
            interval=self.freshness_period(record),
        )[0]

    def timed_view(
        self,
        record: ResourceRecord,
        now: float,
        *,
        source_ready: bool,
        interval: int | None,
    ) -> tuple[ResourceView, float]:
        """The view with ``interval`` as its freshness period, and the time
        its freshness changes next while nothing else changes (O13)."""
        observation = record.observation
        age = max(0.0, now - observation.observed_monotonic) if observation else None
        freshness = Freshness.UNCONFIRMED
        renew = math.inf
        if (
            age is not None
            and observation is not None
            and interval is not None
            and category(record.request) is not PollClass.DISCOVERY
        ):
            # The freshness and the time it changes come from the same sums:
            # now - observed can round below a limit the clock has reached,
            # and the reading stayed late with its change behind the clock
            # (one more wake of the ageing loop per limit, FIX-LP).
            late_at = observation.observed_monotonic + late_after(interval)
            expired_at = observation.observed_monotonic + 3 * interval
            freshness = (
                Freshness.EXPIRED
                if now >= expired_at
                else Freshness.LATE
                if now >= late_at
                else Freshness.FRESH
            )
            # A little early: rounding never keeps an outdated freshness.
            if freshness is Freshness.FRESH:
                renew = late_at - RENEW_MARGIN
            elif freshness is Freshness.LATE:
                renew = expired_at - RENEW_MARGIN
        available = (
            source_ready
            and record.active
            and not record.invalid
            and freshness in {Freshness.FRESH, Freshness.LATE}
        )
        return ResourceView(
            record.request,
            freshness,
            available,
            age,
            interval,
            record.actual_interval,
            record.problem,
            observation,
        ), renew

    def next_expiry(self, now: float) -> float | None:
        """When the freshness of a reading changes next (late, expired)."""
        deadlines = []
        for record in self.records.values():
            # Records without a reading first: most never had one, and the
            # period asks the cap and the floor.
            if record.observation is None:
                continue
            interval = self.freshness_period(record)
            if interval is None or category(record.request) is PollClass.DISCOVERY:
                continue
            for limit in (late_after(interval), 3 * interval):
                deadline = record.observation.observed_monotonic + limit
                if deadline > now:
                    deadlines.append(deadline)
        return min(deadlines, default=None)

    def prune(self, now: float) -> None:
        for key, record in tuple(self.records.items()):
            if (
                record.request.definition.template == "/signals/{signalId}"
                and record.signal_misses == 2
                and not record.active
                # Confirmed signals the gateway stopped listing are removed a
                # day after that, so changing IDs cannot fill the record limit.
                and (
                    now - record.inactive_since >= 86400
                    if record.confirmed and record.inactive_since is not None
                    else not record.confirmed and now - record.created >= 86400
                )
            ):
                self._drop_observation(record)
                del self.records[key]  # its observation was dropped: touched
                self._members += 1
