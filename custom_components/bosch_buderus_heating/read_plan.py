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


def apply_read_plan(
    plan: ReadPlan, path_counts: Mapping[PollGroup, int], quota: int | None
) -> ReadPlan:
    """The plan a coordinator runs with, computed when it is built.

    Pure, without runtime values. A kind of access without a request quota
    (the app cloud: ``quota`` None) runs its plan as written. The intervals
    of a plan with a quota are computed from the quota and the number of
    paths per group (plan 3.9); that comes with the access that has one.
    """
    if quota is None:
        return plan
    raise NotImplementedError(
        "a read plan with a request quota is computed by its kind of access"
    )
