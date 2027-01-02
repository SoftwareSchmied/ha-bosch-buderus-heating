"""The read plan of a kind of cloud access (plan 3.9): every cadence value.

A data table per kind of access and polling profile, without Home Assistant
imports: the intervals of the poll groups, the shorter one of the fault list
while a fault is active, the wake-up, the validity of a reading, the slower
cloud rate of a reading shown from the local access, the size of one request,
the throttle of the recordings, the recovery after failures and the limits of
the outage log, the protection pause, the rate limit repair and the display
hold. The coordinator, the hold, the outage log, the recordings and the local
selection read these values from the plan of their binding instead of
constants of their own; the values of the app cloud (``APP_READ_PLAN``,
``APP_READ_PLAN_CLOUD_FRIENDLY``) are the constants they used before.

The air conditioner, the wallbox and the separately connected cloud devices
keep their own constants (``cloud_hold.GRACE_CYCLES`` and
``GRACE_MAX_SECONDS``); they have no read plan.

A new switch in this table needs an architecture decision record.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from .pointt.const import MAX_BULK_PATHS
from .poll_group import PollGroup

# Every poll group with an interval; STATIC readings are read once.
TIMED_GROUPS: Final = frozenset(PollGroup) - {PollGroup.STATIC}


class PauseOwner(StrEnum):
    """Who holds the pause after a rate limit (plan 3.12, INV-33)."""

    # The coordinator pauses its own polling (``_cloud_backoff_until``).
    COORDINATOR = "coordinator"
    # The request gate holds every pause; the coordinator only counts the
    # event for the rate limit repair.
    GATE = "gate"


class ExplicitMode(StrEnum):
    """What an explicit refresh (button, ``update_entity``) does."""

    # A refresh of its own, as today.
    REFRESH = "refresh"
    # It takes the place of the next cycle.
    REPLACE_NEXT_CYCLE = "replace_next_cycle"


class PairedReads(StrEnum):
    """The cloud copy of a reading that the local access also gives."""

    # Read at the slower rate (``ReadPlan.paired_interval``) while the local
    # reading is shown.
    SLOWER = "slower"
    # Not read while the local reading is valid.
    SKIP_WHILE_LOCAL = "skip_while_local"


class ValueClass(StrEnum):
    """The class of a reading for its validity (hook for OA-RES)."""

    MEASUREMENT = "measurement"
    SETTING = "setting"


class RecordingForm(StrEnum):
    """How the recordings of a binding are read."""

    # One request per interval (day, month, year) of a series, as today.
    INTERVAL = "interval"
    # One request per series and day: the hours (PT1H) of a span of days, from
    # the first day not final up to yesterday (at most ``hour_days``), and once
    # the days (P1D) of the whole history without a date (plan 3.11).
    SPAN = "span"


class RecordingResolution(StrEnum):
    """A sample rate an access answers a recording in."""

    HOUR = "PT1H"
    DAY = "P1D"
    MONTH = "P1M"


def value_class(writable: bool) -> ValueClass:
    """A reading that can be changed is a setting; any other a measurement."""
    return ValueClass.SETTING if writable else ValueClass.MEASUREMENT


def _positive(name: str, value: timedelta) -> None:
    if value <= timedelta(0):
        raise ValueError(f"{name} must be longer than zero")


def _at_least_one(name: str, value: int) -> None:
    if value < 1:
        raise ValueError(f"{name} must be at least 1")


@dataclass(frozen=True, slots=True)
class RecoveryPolicy:
    """How a binding recovers after failed reads (plan 3.9, 3.12)."""

    pause_owner: PauseOwner
    # Probes after a failed main cycle; none for the app cloud, which reads
    # the failed blocks again by follow-up reads instead.
    probe_delays: tuple[timedelta, ...] = ()
    # Past the hold limit (state unavailable) one read of this path replaces
    # each main cycle until it answers; None: the cycles go on as planned.
    unavailable_probe: str | None = None

    def __post_init__(self) -> None:
        for delay in self.probe_delays:
            _positive("a probe delay", delay)
        if list(self.probe_delays) != sorted(self.probe_delays):
            raise ValueError("probe delays must grow")


@dataclass(frozen=True, slots=True)
class RecordingAccess:
    """The form and the throttle of the cloud recordings of a binding
    (plan 3.11); the recordings manager takes them from here only."""

    form: RecordingForm
    # Reads per run, and older intervals (back-fill) among them.
    reads_per_run: int
    backfill_per_run: int
    # Failed series in one run that end it, and how long a series that fails
    # while others answer is left out.
    failures_per_run: int
    fail_pause: timedelta
    # How often a final interval that something needs is read again.
    reread: timedelta
    # Days of hourly series read back.
    hour_days: int
    # The sample rates the access answers in.
    resolutions: frozenset[RecordingResolution] = frozenset(RecordingResolution)
    # Recording requests per day at most (None: only the limit per run).
    reads_per_day: int | None = None
    # The runs: at this minute of every hour, or of this hour of the local day
    # only (``run_hour``), so the hour before has ended for some minutes.
    run_minute: int = 20
    run_hour: int | None = None

    def __post_init__(self) -> None:
        _at_least_one("reads_per_run", self.reads_per_run)
        if not 0 <= self.backfill_per_run <= self.reads_per_run:
            raise ValueError("backfill_per_run must lie within reads_per_run")
        _at_least_one("failures_per_run", self.failures_per_run)
        _positive("fail_pause", self.fail_pause)
        _positive("reread", self.reread)
        _at_least_one("hour_days", self.hour_days)
        object.__setattr__(self, "resolutions", frozenset(self.resolutions))
        if not self.resolutions:
            raise ValueError("a recording access answers in at least one rate")
        if self.reads_per_day is not None:
            _at_least_one("reads_per_day", self.reads_per_day)
        if not 0 <= self.run_minute <= 59:
            raise ValueError("run_minute must lie within an hour")
        if self.run_hour is not None and not 0 <= self.run_hour <= 23:
            raise ValueError("run_hour must lie within a day")
        if self.form is RecordingForm.SPAN and (
            RecordingResolution.HOUR not in self.resolutions
            or self.reads_per_day is None
            or self.run_hour is None
            or self.hour_days > OPEN_WEB_API_HOUR_DAYS
        ):
            raise ValueError(
                "a span of hours is read once a day, counted per day and at most"
                " a week back"
            )


# The hours of at most this many days come in one request (measured).
OPEN_WEB_API_HOUR_DAYS: Final = 7
# The recordings of the Open Web API (plan 3.11): once a day after 01:20 local
# time, one request per needed series (the hours from the first day not final
# up to yesterday, at most a week back; the days of the whole history once);
# a series that fails waits for the next day.
OPEN_WEB_API_RECORDINGS: Final = RecordingAccess(
    form=RecordingForm.SPAN,
    reads_per_run=30,
    backfill_per_run=0,
    failures_per_run=3,
    fail_pause=timedelta(hours=24),
    reread=timedelta(hours=24),
    hour_days=OPEN_WEB_API_HOUR_DAYS,
    resolutions=frozenset({RecordingResolution.HOUR, RecordingResolution.DAY}),
    reads_per_day=30,
    run_minute=20,
    run_hour=1,
)


@dataclass(frozen=True, slots=True)
class ReadPlan:
    """Every cadence value of one kind of access and polling profile."""

    intervals: Mapping[PollGroup, timedelta]
    # The fault list while a real fault is active (never longer than its
    # group's interval, see the coordinator).
    active_fault_interval: timedelta
    # The coordinator wakes this often; a wake-up with nothing due sends
    # nothing.
    wake_interval: timedelta
    # A reading stays valid for this many intervals of its group (plus the
    # cycle duration), per value class.
    validity_intervals: Mapping[ValueClass, int]
    paired_reads: PairedReads
    # The slower cloud rate of a reading shown from the local access.
    paired_interval: timedelta
    # Readings per request.
    max_batch: int
    recordings: RecordingAccess
    recovery: RecoveryPolicy
    # A lasting outage is logged as an error after this long and this many
    # failed refreshes in a row (#60).
    outage_error_after: timedelta
    outage_min_failures: int
    # The protection pause: failed cycles in a row that open it, and its length.
    circuit_failures: int
    circuit_open: timedelta
    # Rate limits within the window that raise the repair.
    rate_limit_repair: int
    rate_limit_window: timedelta
    # The pause of a reading without an answer in time (504, 408, 499).
    gateway_timeout_pause: timedelta
    # The display hold over a short outage: failed refreshes in a row and the
    # longest time.
    hold_cycles: int
    hold_max: timedelta
    # Follow-up reads after partial failures: the single reads of a failed
    # request and of the readings a request left without an answer.
    follow_up_reads: bool
    # The start reads from the inventory and does not wait for the cloud.
    start_from_inventory: bool
    explicit_mode: ExplicitMode
    # The share of the request quota the own reads aim at (``apply_read_plan``
    # stretches the intervals to it); None for a kind of access without one.
    quota_share: float | None = None
    # The part of q within that share kept for start reads, probes and fault
    # candidates; the recordings of a day are kept apart (ADR 0007).
    quota_reserve: float = 0.0
    # The settings are also read after a change of the active fault codes,
    # at most once per this time (bundled per wake-up); None: never.
    event_spacing: timedelta | None = None

    def __post_init__(self) -> None:
        # Both tables are kept read-only.
        intervals = MappingProxyType(dict(self.intervals))
        validity = MappingProxyType(dict(self.validity_intervals))
        object.__setattr__(self, "intervals", intervals)
        object.__setattr__(self, "validity_intervals", validity)
        if set(intervals) != TIMED_GROUPS:
            raise ValueError("a read plan names an interval for every timed group")
        for group, interval in intervals.items():
            _positive(f"the interval of {group}", interval)
        _positive("active_fault_interval", self.active_fault_interval)
        _positive("wake_interval", self.wake_interval)
        if self.wake_interval > min(
            min(intervals.values()), self.active_fault_interval
        ):
            raise ValueError("the wake-up must come at least as often as any read")
        if set(validity) != set(ValueClass):
            raise ValueError("a read plan names a validity for every value class")
        for count in validity.values():
            _at_least_one("a validity", count)
        _positive("paired_interval", self.paired_interval)
        _at_least_one("max_batch", self.max_batch)
        if self.max_batch > MAX_BULK_PATHS:
            # A bulk request carries at most this many paths (pointt.bulk).
            raise ValueError(f"max_batch must be at most {MAX_BULK_PATHS}")
        _positive("outage_error_after", self.outage_error_after)
        _at_least_one("outage_min_failures", self.outage_min_failures)
        _at_least_one("circuit_failures", self.circuit_failures)
        _positive("circuit_open", self.circuit_open)
        _at_least_one("rate_limit_repair", self.rate_limit_repair)
        _positive("rate_limit_window", self.rate_limit_window)
        _positive("gateway_timeout_pause", self.gateway_timeout_pause)
        _at_least_one("hold_cycles", self.hold_cycles)
        _positive("hold_max", self.hold_max)
        if self.recovery.probe_delays and self.follow_up_reads:
            # The probes replace the follow-up reads, they never add to them.
            raise ValueError("probes after a failed cycle replace follow-up reads")
        if self.quota_share is not None and not 0 < self.quota_share <= 1:
            raise ValueError("quota_share must lie within the quota")
        if not 0 <= self.quota_reserve < (self.quota_share or 1):
            raise ValueError("quota_reserve must lie within the quota share")
        if self.event_spacing is not None:
            _positive("event_spacing", self.event_spacing)

    def validity(self, writable: bool) -> int:
        """The validity of a reading in intervals of its group."""
        return self.validity_intervals[value_class(writable)]


APP_READ_PLAN: Final = ReadPlan(
    intervals={
        PollGroup.FAST: timedelta(seconds=60),
        PollGroup.NOTIFICATIONS: timedelta(minutes=5),
        PollGroup.CONTROL: timedelta(minutes=5),
        PollGroup.ENERGY: timedelta(minutes=5),
        PollGroup.SLOW: timedelta(minutes=15),
        PollGroup.HOURLY: timedelta(hours=1),
    },
    active_fault_interval=timedelta(seconds=60),
    # Every minute, so an active fault keeps its promised cadence even when
    # all ordinary groups use the cloud-friendly profile.
    wake_interval=timedelta(seconds=60),
    validity_intervals={ValueClass.MEASUREMENT: 3, ValueClass.SETTING: 3},
    paired_reads=PairedReads.SLOWER,
    paired_interval=timedelta(minutes=15),
    max_batch=30,
    recordings=RecordingAccess(
        form=RecordingForm.INTERVAL,
        reads_per_run=24,
        backfill_per_run=4,
        failures_per_run=3,
        fail_pause=timedelta(hours=3),
        reread=timedelta(hours=12),
        hour_days=7,
    ),
    recovery=RecoveryPolicy(pause_owner=PauseOwner.COORDINATOR),
    # With the one-minute cycle that is the sixth failed refresh: three failed
    # cycles open the protection pause (one warning), its five minutes follow.
    outage_error_after=timedelta(minutes=5),
    outage_min_failures=3,
    circuit_failures=3,
    circuit_open=timedelta(minutes=5),
    rate_limit_repair=3,
    # COORD-5/CHAOS-5: only rate limits the cloud itself answered within the
    # window count, not requests the shared pause held back.
    rate_limit_window=timedelta(hours=24),
    gateway_timeout_pause=timedelta(minutes=15),
    # About three minutes with the one-minute refresh; the protection pause
    # opens after the same three failures. Never longer than five minutes.
    hold_cycles=3,
    hold_max=timedelta(minutes=5),
    follow_up_reads=True,
    start_from_inventory=False,
    explicit_mode=ExplicitMode.REFRESH,
)
# X78: the cloud-friendly profile reads less often; an active fault is
# checked every two minutes.
APP_READ_PLAN_CLOUD_FRIENDLY: Final = replace(
    APP_READ_PLAN,
    intervals={
        PollGroup.FAST: timedelta(minutes=2),
        PollGroup.NOTIFICATIONS: timedelta(minutes=5),
        PollGroup.CONTROL: timedelta(minutes=10),
        PollGroup.ENERGY: timedelta(minutes=10),
        PollGroup.SLOW: timedelta(minutes=30),
        PollGroup.HOURLY: timedelta(hours=1),
    },
    active_fault_interval=timedelta(minutes=2),
)
# The polling profiles of the app cloud by their stored value
# (``const.PollingProfile``).
APP_READ_PLANS: Final[Mapping[str, ReadPlan]] = MappingProxyType(
    {"standard": APP_READ_PLAN, "cloud_friendly": APP_READ_PLAN_CLOUD_FRIENDLY}
)


def app_read_plan(profile: object) -> ReadPlan:
    """The read plan of the app cloud for a stored polling profile; the
    standard one for any other value, as before."""
    if isinstance(profile, str):
        return APP_READ_PLANS.get(profile, APP_READ_PLAN)
    return APP_READ_PLAN


# The groups of a read plan by how they are stretched (plan 3.9): the main
# readings (with the fault list and the settings), the slow ones and the
# containers read for entities that may come (hourly).
MAIN_GROUPS: Final = (PollGroup.FAST, PollGroup.NOTIFICATIONS, PollGroup.CONTROL)
SLOW_GROUPS: Final = (PollGroup.ENERGY, PollGroup.SLOW)
EXTRA_GROUPS: Final = (PollGroup.HOURLY,)
# Stretched in this order, each class in steps of five minutes up to this
# many times its interval of the table.
STRETCH_ORDER: Final = ((EXTRA_GROUPS, 4), (SLOW_GROUPS, 4), (MAIN_GROUPS, 4))
STRETCH_STEP: Final = timedelta(minutes=5)
_DAY: Final = timedelta(days=1)


def _hold(main: timedelta, wake: timedelta, validity: int) -> timedelta:
    """The display hold of a plan with a quota: the validity of the main
    readings minus one wake-up (plan 3.9)."""
    return main * validity - wake


def _with_main(plan: ReadPlan, intervals: Mapping[PollGroup, timedelta]) -> ReadPlan:
    """The plan with these intervals and every value that follows the main
    interval (fault list, protection pause, timeout pause, hold, outage log)."""
    main = intervals[PollGroup.FAST]
    hold = _hold(
        main, plan.wake_interval, plan.validity_intervals[ValueClass.MEASUREMENT]
    )
    return replace(
        plan,
        intervals=intervals,
        active_fault_interval=intervals[PollGroup.NOTIFICATIONS],
        circuit_open=main,
        gateway_timeout_pause=main,
        hold_max=hold,
        outage_error_after=hold,
    )


def _open_web_api_plan(
    main: timedelta,
    slow: timedelta,
    settings: timedelta,
    share: float,
    reserve: float,
    *,
    local: bool,
) -> ReadPlan:
    wake = timedelta(seconds=60)
    plan = ReadPlan(
        intervals={
            PollGroup.FAST: main,
            PollGroup.NOTIFICATIONS: main,
            PollGroup.CONTROL: settings,
            PollGroup.ENERGY: slow,
            PollGroup.SLOW: slow,
            PollGroup.HOURLY: slow,
        },
        # An active fault is read with the main readings, never every minute.
        active_fault_interval=main,
        wake_interval=wake,
        validity_intervals={ValueClass.MEASUREMENT: 3, ValueClass.SETTING: 3},
        # A reading the local access gives is not read while it is valid there.
        paired_reads=PairedReads.SKIP_WHILE_LOCAL,
        paired_interval=_DAY,
        max_batch=10,
        # Spans up to yesterday, once a day (plan 3.11).
        recordings=OPEN_WEB_API_RECORDINGS,
        # The gate holds every pause; probes after 2 and 5 minutes read the
        # failed paths instead of follow-up reads.
        recovery=RecoveryPolicy(
            pause_owner=PauseOwner.GATE,
            probe_delays=(timedelta(minutes=2), timedelta(minutes=5)),
            unavailable_probe=UNAVAILABLE_PROBE,
        ),
        outage_error_after=_hold(main, wake, 3),
        outage_min_failures=2,
        circuit_failures=3,
        circuit_open=main,
        rate_limit_repair=3,
        rate_limit_window=timedelta(hours=24),
        gateway_timeout_pause=main,
        # The hold ends by its time: each failed main read and its two probes
        # count, three times.
        hold_cycles=9,
        hold_max=_hold(main, wake, 3),
        follow_up_reads=False,
        start_from_inventory=True,
        explicit_mode=ExplicitMode.REPLACE_NEXT_CYCLE,
        quota_share=share,
        quota_reserve=reserve,
        # Only with local readings the settings follow a change of the active
        # faults; without them they come with the main readings (plan 3.9).
        event_spacing=timedelta(minutes=10) if local else None,
    )
    return _with_main(plan, plan.intervals)


_MINUTES_15: Final = timedelta(minutes=15)
# The one read of the unavailable state (plan 3.9).
UNAVAILABLE_PROBE: Final = "/system/basicInfo"
_MINUTES_30: Final = timedelta(minutes=30)
_HOUR: Final = timedelta(hours=1)
# The fixed reserve within the share (start reads, probes, fault candidates,
# the read-backs of writes): with the recordings of a day (30) apart, the
# timed groups plan q = 1000: O 525, OL 175 requests a day (ADR 0007). O as
# measured by the budget runs (OA-LL, plant at the limit): 0.005 left the
# day at up to 654 > 0.6 q, 0.045 at 562 (OA-5a-N4).
O_RESERVE: Final = 0.045
OL_RESERVE: Final = 0.045

# The Open Web API (plan 3.9): without local readings (O) the main readings
# every 15 minutes, the slow ones every hour, at most 0.6 q; with them (OL)
# the settings every 30 minutes and at most 0.25 q. The cloud-friendly
# profile reads half as often.
OPEN_WEB_API_READ_PLANS: Final[Mapping[tuple[str, bool], ReadPlan]] = MappingProxyType(
    {
        ("standard", False): _open_web_api_plan(
            _MINUTES_15, _HOUR, _MINUTES_15, 0.6, O_RESERVE, local=False
        ),
        ("cloud_friendly", False): _open_web_api_plan(
            _MINUTES_30, 2 * _HOUR, _MINUTES_30, 0.6, O_RESERVE, local=False
        ),
        ("standard", True): _open_web_api_plan(
            _MINUTES_15, _HOUR, _MINUTES_30, 0.25, OL_RESERVE, local=True
        ),
        ("cloud_friendly", True): _open_web_api_plan(
            _MINUTES_30, 2 * _HOUR, _HOUR, 0.25, OL_RESERVE, local=True
        ),
    }
)


def open_web_api_read_plan(profile: object, *, local: bool) -> ReadPlan:
    """The read plan of the Open Web API for a stored polling profile, with
    (OL) or without (O) local readings of the plant."""
    name = profile if profile == "cloud_friendly" else "standard"
    return OPEN_WEB_API_READ_PLANS[(name, local)]


def daily_requests(
    intervals: Mapping[PollGroup, timedelta],
    path_counts: Mapping[PollGroup, int],
    max_batch: int,
) -> int:
    """The requests of one day for these intervals and paths per group.

    Groups read at the same interval share their requests; the fault list
    is a request of its own (FAULT-1); static readings once a day.
    """
    per_interval: dict[timedelta, int] = {}
    total = 0
    for group, count in path_counts.items():
        if count <= 0:
            continue
        if group is PollGroup.STATIC:
            total += -(-count // max_batch)
        elif group is PollGroup.NOTIFICATIONS:
            total += -(-count // max_batch) * math.ceil(_DAY / intervals[group])
        else:
            interval = intervals[group]
            per_interval[interval] = per_interval.get(interval, 0) + count
    for interval, count in per_interval.items():
        total += -(-count // max_batch) * math.ceil(_DAY / interval)
    return total


def recordings_per_day(plan: ReadPlan) -> int:
    """The cloud recordings of a day at most (OA-5b: one per series, the
    limit of a day; without one, a run every hour)."""
    access = plan.recordings
    if access.reads_per_day is not None:
        return access.reads_per_day
    return access.reads_per_run * 24


def polling_target(plan: ReadPlan, quota: int) -> float:
    """The requests of a day the timed groups may take: the share of q less
    the fixed reserve and the recordings of a day (plan 3.9, ADR 0007)."""
    share = plan.quota_share or 0.0
    return (share - plan.quota_reserve) * quota - recordings_per_day(plan)


def apply_read_plan(
    plan: ReadPlan, path_counts: Mapping[PollGroup, int], quota: int | None
) -> ReadPlan:
    """The plan a coordinator runs with, computed when it is built.

    Pure, without runtime values. A kind of access without a request quota
    (the app cloud: ``quota`` None) runs its plan as written. With a quota
    the intervals follow from q and the number of paths per group (never
    from a size of the plant, plan 3.9). The target is the share of the plan
    less its reserve and the recordings of a day (``polling_target``). Above
    it the classes are stretched in steps of five minutes, the hourly
    containers first, then the slow readings, then the main ones; once a
    later class was stretched the earlier ones are shortened again in the
    reverse order while the target holds. The values that follow the main
    interval follow with it. A plan that stays above its target at the
    longest intervals runs with them; the gate holds the budget (ADR 0007).
    """
    if quota is None:
        return plan
    if plan.quota_share is None:
        raise NotImplementedError(
            "a read plan with a request quota is computed by its kind of access"
        )
    if quota <= 0:
        raise ValueError("a request quota is positive")
    target = polling_target(plan, quota)

    def load(candidate: Mapping[PollGroup, timedelta]) -> int:
        return daily_requests(candidate, path_counts, plan.max_batch)

    intervals = dict(plan.intervals)
    for groups, factor in STRETCH_ORDER:
        if not any(path_counts.get(group) for group in groups):
            continue
        while load(intervals) > target and all(
            intervals[group] + STRETCH_STEP <= plan.intervals[group] * factor
            for group in groups
        ):
            for group in groups:
                intervals[group] += STRETCH_STEP
    classes = [groups for groups, _factor in STRETCH_ORDER]
    for index in range(len(classes) - 2, -1, -1):
        later = [group for groups in classes[index + 1 :] for group in groups]
        if all(intervals[group] == plan.intervals[group] for group in later):
            continue
        while all(
            intervals[group] - STRETCH_STEP >= plan.intervals[group]
            for group in classes[index]
        ):
            shorter = {
                **intervals,
                **{group: intervals[group] - STRETCH_STEP for group in classes[index]},
            }
            if load(shorter) > target:
                break
            intervals = shorter
    if intervals == dict(plan.intervals):
        return plan
    return _with_main(plan, intervals)
