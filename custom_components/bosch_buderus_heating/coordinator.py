"""PointT polling coordinator for one heating gateway."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections import Counter, deque
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from enum import StrEnum
from itertools import islice
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, cast, overload

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import rrc_contract_readings
from .access_precondition import (
    ICOM_LEAF_PROBE_PATHS,
    PASSWORD_CHANGED_STATUS,
    PERSONAL_PASSWORD_TRANSLATION_KEY,
    PRECONDITION_STATUS,
    ROOT_CHECK_PATHS,
    app_name,
    gateway_access,
    refusal_status,
    refusal_translation_key,
)
from .capabilities import APP_VIEW, ViewFlags
from .circuit_controls import (
    GENERIC_ONLY_POLICIES,
    coupled_paths,
    evidence_answers,
    room_controller_check_complete,
)
from .circuit_temporary_lookup import (
    LOOKUP_DELAYS,
    LOOKUP_RETRIES_WITHOUT_ANSWER,
    NOT_FOUND_CATEGORY,
    circuit_temporary_path,
    is_circuit_temporary,
    lookup_budget,
    target_mode,
)
from .circuit_watch import CircuitWatch, circuit_entries
from .cloud_hold import CloudHold, LastFailedRefresh
from .cloud_results import (
    NO_ANSWER_PREFIX,
    _answered,
    _connection_problem,
    _cycle_failure_category,
    _error_category,
    _explicit_client_error,
    _gateway_unanswered,
    _no_answer,
    _no_usable_item,
    _pointt_result,
    _precondition_refused,
    _rate_limited_paths,
    _refusal_category,
    _result_category,
    _server_error_item,
    _slow_item,
    _transient_failure,
    _unanswered_candidates,
    _unanswered_request,
)

# X51: moved to cloud_results; still importable from here.
from .cloud_results import SIGN_IN_UNAVAILABLE as SIGN_IN_UNAVAILABLE
from .cloud_signals import CloudSignals
from .confirmation_reads import ConfirmationReads
from .const import (
    DOMAIN,
    PRECONDITION_ISSUE_PREFIX,
    RATE_LIMIT_ISSUE_PREFIX,
    SYSTEM_NOTICE_ISSUE_PREFIX,
    PollingProfile,
)
from .control_gaps import gaps_from, is_side_mode, setpoint_gap_explanations
from .cooling_gateway_update import ISSUE_KEY as COOLING_UPDATE_ISSUE_KEY
from .cooling_gateway_update import (
    circuits_needing_update as circuits_needing_cooling_update,
)
from .coordinator_figures import (
    _energy_decreases,
    _percentage,
    _percentile,
    _rounded_duration,
)
from .counter_reads import collection_needs
from .device_family import BUS_PATH, bus_of, context_family
from .dhw_notices import after_confirmed_write as dhw_notice_after_write
from .discovery import (
    MAX_DISCOVERY_RESOURCES,
    MAX_EXTRA_PROBES,
    ROOT_RESOURCE_PATHS,
    DiscoveryDiagnostics,
    DiscoveryPathSource,
    async_discover_resources,
)
from .discovery_inventory import (
    RECOVERY_SCHEDULE,
    DiscoveryInventory,
    DiscoveryRecovery,
    is_transient_result,
)
from .discovery_partial import partial_time_passed, profile_settled
from .energy_contracts import is_energy_collection
from .faults import (
    FaultTracker,
    discovery_fully_answered,
    fault_family,
    fault_resource_candidates,
    is_fault_resource_path,
)
from .firmware_watch import FirmwareWatch, firmware_values
from .holiday_timezones import async_resolve_holiday_timezones
from .holiday_writes import (
    HolidayAlreadyExists,
    HolidayCircuitsNotConfirmed,
    HolidayWriteNotConfirmed,
    HolidayWriteService,
    holiday_resources_from_snapshots,
)
from .holidays import (
    HOLIDAY_CONFIGURATION_PATH,
    HOLIDAY_CREATE_PATH,
    HOLIDAY_LIST_PATH,
    HOLIDAY_TIMEZONE_PATH,
    HolidayWriteValues,
    gateway_today,
    holiday_timezone,
    is_holiday_resource_path,
    parse_holiday_write_configuration,
)
from .hybrid_controls import CONTROL_PATHS as HYBRID_CONTROL_PATHS
from .hybrid_controls import STRATEGY_PATH as HYBRID_STRATEGY_PATH
from .hybrid_controls import (
    HybridGatewayUpdateRequired,
    counts_as_price,
    price_gaps_from,
)
from .hybrid_controls import prices_explained as hybrid_prices_explained
from .hybrid_gateway_update import (
    ISSUE_KEY as HYBRID_UPDATE_ISSUE_KEY,
)
from .hybrid_gateway_update import (
    MINIMUM_FIRMWARE as HYBRID_UPDATE_MINIMUM,
)
from .hybrid_gateway_update import coordinator_update_required
from .icom_holiday_marker import (
    async_load_icom_holiday_marker,
    icom_holiday_marker_store,
)
from .icom_profile import (
    ICOM_READ_BACK_DELAYS,
    AdaptiveBulkSize,
    GrowingCircuitPause,
    is_icom_gateway,
)
from .legacy_bus_controls import BUS_CAN
from .legacy_holiday_writes import IcomHolidayWriteService
from .legacy_holidays import (
    SYSTEM_INFO_PATH,
    icom_components,
    icom_empty,
    icom_slots,
    is_icom_slot,
)
from .live_target import with_live_target
from .log_helpers import log_failure
from .missing_controls import (
    MissingControlsNotice,
    missing_controls,
    unoffered_settings,
)
from .null_reading import carries_no_value, holds_value, is_null_reading
from .null_reading import without_answer as null_without_answer
from .plant_model import PlantModel
from .pointt import (
    AuthenticationError,
    Gateway,
    PointTClient,
    PointTError,
    RateLimited,
    Resource,
    ResourceError,
    ResourceOmitted,
    SignInUnavailable,
    WriteError,
    WriteNotConfirmed,
    WriteRefused,
    WriteRejected,
    WriteValidationError,
)
from .pointt.bulk import chunk_resource_paths
from .pointt.exceptions import (
    ProtocolError,
    RefreshRefused,
    RequestDeferred,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
    SignInRateLimited,
    SourceStopped,
    TransportError,
    UnexpectedHttpStatus,
)
from .pointt.models import BatchItemResult, no_answer_in_time
from .pointt.redaction import resource_path_template
from .pointt.retry_after import MAX_CLOUD_PAUSE_SECONDS
from .poll_slots import plan_poll_slots
from .poll_yield import CycleWrites, PollYield, changed_paths
from .program_names import (
    ProgramNameService,
    is_writable_name_path,
    k30_k40_gateway,
    name_shows,
)
from .radio_rotation import CloudRotation, device_of
from .read_cycle import ReadCycle
from .read_plan import (
    PairedReads,
    PauseOwner,
    ReadPlan,
    app_read_plan,
    apply_read_plan,
)
from .refresh_outage import RefreshOutageLog
from .refusal_wave import MIN_WAVE_ITEMS, NOT_FOUND, without_waves
from .repair_scope import repair_data, repair_id
from .resource_catalog import PollGroup, poll_group, slows_when_unused
from .resource_client import BrakedResourceClient, SubsetResourceClient
from .room_controller_support import (
    ISSUE_PREFIX as ROOM_CONTROLLER_ISSUE_PREFIX,
)
from .room_controller_support import (
    ISSUE_TRANSLATION_KEY as ROOM_CONTROLLER_ISSUE_KEY,
)
from .room_controller_support import (
    discovery_answer,
    not_supported,
    product_type_answer,
)
from .rrc import (
    DEVICE_LIST,
    PROGRAM_LIST,
    in_device_scope,
    listed_ids,
    profile_evidence,
    program_list_expected,
)
from .rrc_contract_zone import FOLLOW_UP_DELAY, follow_up_paths
from .rrc_contracts import contract_for
from .rrc_dhw_program import RrcDhwProgramService, reset_shows, week_shows
from .rrc_events import LIST_PATHS as EVENT_LIST_PATHS
from .rrc_program_admin import ProgramName, RrcProgramAdminService
from .rrc_programs import (
    WEEK,
    RrcProgramService,
    day_body,
    day_shows,
    edit_shows,
    parse_schedule,
    projection,
    selection_shows,
    week_body,
)
from .rrc_programs import SwitchPoint as RrcSwitchPoint
from .rrc_programs import program_names as rrc_program_names
from .rrc_programs import week_shows as rrc_week_shows
from .rrc_write import (
    CORE_CONTRACT,
    RrcStructWrite,
    RrcWritePending,
    RrcWriteStats,
)
from .season_paths import is_season_dependent
from .setpoint_transition import SetpointTransitions, circuit_root, runs_in_auto
from .start_counters import is_start_counter_path
from .startup_data import (
    CIRCUIT_COUNT_PATH,
    LICENSE_PATH,
    STARTUP_BUDGET_SECONDS,
    StartupSession,
    is_startup_path,
)
from .startup_reader import StartupReader
from .switch_program_edit import ProgramReadings, program_mode_path
from .switch_program_edit import contract_of as switch_program_contract
from .switch_program_service import (
    SwitchProgramPlan,
    SwitchProgramService,
    program_shows,
)
from .switch_programs import SwitchPoint, is_switch_program_path
from .system_notice import NOTICES, WATCHED_PATHS, SystemState, system_state
from .tbso_hours import OptimisedHours
from .tbso_hours import status_known as tariff_status_known
from .tbso_policy import switches_off_first
from .update_gate import PassMemo, per_pass
from .update_load import update_load
from .variable_tariff import (
    TARIFF_ENABLE_PATH,
    TariffOptimisationActive,
    tariff_enabled,
    tariff_locks_write,
)
from .variable_tariff_day import PriceDay, async_read_price_day
from .write_attempts import (
    _cloud_only_write,
    _guard_changed,
    _WayAttempt,
    _write_result,
)
from .write_follow_up import (
    SECOND_PASS_DELAY,
    TARIFF_ID_PATH,
    SecondPass,
    after_write_paths,
    is_program_switch,
    program_after_switch,
    second_pass_candidate,
    second_pass_due,
    second_pass_status_path,
)
from .write_policies import (
    APP_WRITE_PLAN,
    CONNECTKEY_READ_BACK_DELAYS,
    RRC_HEAT_PUMP_CONTEXT,
    UNCHECKED_CONTEXT,
    WritePlan,
    rrc_kwargs,
)
from .write_trace import (
    KIND_HOLIDAY,
    KIND_OPERATION,
    KIND_OTHER,
    KIND_READ_LIVE,
    KIND_SETTING,
    KIND_SWITCH_PROGRAM,
    WriteTraces,
)
from .write_window import SendWindow, send_window
from .writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    ContractRejected,
    ControlContext,
    ControlLocked,
    ControlUnused,
    EnumWritePolicy,
    NumberWritePolicy,
    RrcWriteNotConfirmed,
    WriteBusy,
    WriteDeadlineExceeded,
    WriteService,
    confirms_value,
    profile_lock,
)
from .zone_setpoint_recovery import (
    RecoveryBudget,
    is_zone_target,
    required_mode,
    targets_for_mode,
    zone_mode_path,
)

if TYPE_CHECKING:
    from .counter_selection import CounterGuard
    from .local_selection import LocalSelection

_LOGGER = logging.getLogger(__name__)

# The intervals of the poll groups, the validity of a cloud reading (three
# intervals of its group, the same rule as for local readings) and every other
# cadence value come from the read plan (``read_plan``). Static resources are
# read once and do not expire while the connection exists.
# Cloud cycle durations kept for the 95th percentile in diagnostics.
RECENT_POLL_DURATIONS = 200
# Cycle durations kept for the validity limits: longer than the longest limit
# (twice three hourly intervals), and a bound on the number of entries.
CYCLE_HISTORY_SPAN = timedelta(hours=12)
CYCLE_HISTORY_ENTRIES = 256
# A wall clock set back by more than this no longer confirms stored readings.
CLOCK_SKEW_TOLERANCE = timedelta(seconds=60)
VALIDITY_TIMER_MARGIN = timedelta(seconds=1)
EXPIRED_CATEGORY = "expired"
SOURCE_STOPPED_CATEGORY = "source_stopped"
# A counter whose only valid source would count backwards is not shown.
COUNTER_HELD_CATEGORY = "counter_held"
# Counters switch to the local access with the option off only for a durable
# outage: an unreachable cloud counts after this many seconds of failed cycles.
COUNTER_OUTAGE_SECONDS = 15 * 60
# P16c.3: an unreachable cloud starts the local reading of the controls only
# after this long (two to three failed cycles): a single failed cycle sends
# no pass of requests to a slow gateway. A sign-in, a stopped cloud, a pause
# and a view kept for local readings count at once.
LOCAL_CONTROLS_OUTAGE_SECONDS = 120


class SourceOwnedCoordinator[DataT](DataUpdateCoordinator[DataT]):
    """B04: a coordinator that its managed source shuts down.

    Home Assistant keeps the shutdown of every coordinator built with a config
    entry until that entry unloads, so each discarded source attempt or view
    would stay in memory. Managed sources stop their coordinators themselves
    (``async_stop_source``); the entry is still available as ``config_entry``.
    """

    def __init__(
        self, *args: Any, config_entry: ConfigEntry[Any] | None = None, **kwargs: Any
    ) -> None:
        super().__init__(*args, config_entry=None, **kwargs)
        self.config_entry = config_entry


class IdleAfterFailure(UpdateFailed):
    """B03: a cycle after a failed one that requested nothing.

    No answer confirmed the cloud, so the failure goes on: Home Assistant keeps
    the coordinator unsuccessful, and neither the failure counters nor the
    outage log count this cycle.
    """


DEFAULT_RATE_LIMIT_BACKOFF = timedelta(minutes=5)
MAX_RATE_LIMIT_BACKOFF = timedelta(seconds=MAX_CLOUD_PAUSE_SECONDS)
NOT_FOUND_PAUSE = timedelta(hours=24)


FORBIDDEN_PAUSE = timedelta(hours=24)
# P78 (#166): a reading the plant gave before (in this run, or read within the
# age limit of the stored inventory) is refused (403) or missing (404) only
# for now: it waits at most this long instead of a day, and is then asked
# again, at most hourly, until it answers. A reading never given keeps the
# pauses above, so it adds no requests.
KNOWN_READING_PAUSE = timedelta(hours=1)
# X55: fault sources of a discovery that got no answer (a server error, a
# timeout, left out of the answer) are read again after the gateway timeout
# pause of the read plan (15 minutes), one hour and six hours, and then every
# six hours until they answer or the next discovery. From the third read
# without an answer on they no longer count as waiting for one, so the local
# error list of an iCom gateway decides alone. A rate limit reads them right
# after its pause, as before.
FAULT_CANDIDATE_LATER_DELAYS = (timedelta(hours=1), timedelta(hours=6))
FORBIDDEN_PAUSE_THRESHOLD = 2
# P21.6: a reading that keeps answering HTTP 500 in the bulk answer while the
# gateway answers other readings is paused like a gateway timeout, from the
# third such answer in a row.
SERVER_ERROR_PAUSE_THRESHOLD = 3
# X78: a reading whose bulk item and single read keep giving data that cannot
# be read (or that the bulk answer keeps leaving out) is paused like a gateway
# timeout from the third such cycle in a row, instead of a single read in
# every cycle.
MALFORMED_PAUSE_THRESHOLD = 3
MAX_FALLBACK_PATHS = 5
# Short, bounded recovery of controls temporarily absent in automatic mode.
# Delays are incremental: at most three targeted reads per unavailability episode.
MANUAL_SETPOINT_RETRY_DELAYS = (3.0, 10.0, 20.0)
# C58: how long a write waits for a running poll or write of its gateway.
# U-07: a polling cycle gives way to a waiting write between two requests,
# so a write waits for at most the one read that is running (60 s) or a
# write transaction (60 s), with some margin; still far shorter than a slow
# discovery or rescan. A write that cannot start sends nothing.
WRITE_LOCK_TIMEOUT = timedelta(seconds=75)
# D25: how long a write transaction may hold the polling/write lock once it
# has it: the fresh reads, the one request and its read-back. A healthy
# write needs a fraction of it (RRC read-back: 15 s of waits); a slow cloud
# with request retries no longer blocks polling and the caller for minutes.
WRITE_TRANSACTION_DEADLINE = timedelta(seconds=60)
# P06.6: the program type of a heating circuit (written by its own step).
_PROGRAM_MODE_PATH = re.compile(r"^/heatingCircuits/hc[1-9][0-9]?/switchProgramMode$")
# A holiday change on a legacy slot sends up to five values one after the
# other, each read back over several paths.
HOLIDAY_WRITE_DEADLINE = timedelta(seconds=180)
HOLIDAY_WRITE_STEPS = 5
# X65: a new holiday in an iCom slot reads the slot and may send up to six
# requests, each read back: three modes, the circuits, the dates and, on a
# gateway that keeps circuits only with dates (a KM200), the circuits again.
ICOM_HOLIDAY_WRITE_STEPS = 7
# D25: what each step needs beyond the waits of its read-back schedule
# (fresh reads, the request, the read-backs themselves). A slower read-back
# schedule (an iCom gateway: 1, 2, 3 and 4 s) lengthens the deadline rather
# than cutting a healthy transaction.
WRITE_STEP_MARGIN_SECONDS = 30.0
# HA rounds scheduled callbacks to whole seconds plus a fixed offset. A callback
# just before our exact deadline must not postpone a group by another minute.
# This tolerance applies to group cadence only, never to error/backoff deadlines.
POLL_DUE_TOLERANCE_SECONDS = 1.0
# P41: one polling cycle stops starting new requests after this time; the
# remaining readings keep their values (validity rules) and come first next.
CYCLE_BUDGET_SECONDS = 50.0
# O45: while a paired reading is shown from the local access, its cloud copy
# is read at the slower rate of the read plan at most (a whole number of its
# group's intervals), and at once again at its normal rate when the cloud
# value is shown instead.
# Paired readings whose cloud copy also feeds a control or a calculated entity
# keep their normal cloud rate: the hot-water target and the summer/winter
# check before a heating change read the cloud copy, and so does the
# calculated pressure status.
_CLOUD_COPY_IN_USE = re.compile(
    r"^(?:/dhwCircuits/[^/]+/currentSetpoint"
    r"|/heatingCircuits/[^/]+/currentSuWiMode"
    r"|/heatSources/systemPressure)$"
)

_FALLBACK_PRIORITY_PATHS = (
    "/heatSources/actualSupplyTemperature",
    "/heatSources/returnTemperature",
    "/heatSources/actualModulation",
    "/heatSources/systemPressure",
    "/system/sensors/temperatures/outdoor_t1",
)


def _follow_up_unanswered(err: PointTError) -> bool:
    """A failed request of follow-up reads alone that got no answer: no
    connection, a timeout or a server error (also HTTP 408 or 499 of the
    cloud), as ``_no_usable_item`` for the items of an answered request. A
    refusal, a missing path, a stopped source or a sign-in that cannot be
    renewed keeps its rules."""
    if isinstance(err, SignInUnavailable | RefreshRefused):
        return False
    if isinstance(err, RequestTimeout):
        return True
    if isinstance(err, ServiceUnavailable | UnexpectedHttpStatus):
        return err.status is None or err.status >= 500 or no_answer_in_time(err.status)
    return type(err) is TransportError


class SnapshotSource(StrEnum):
    """Origin of a resource's last confirmed value."""

    DISCOVERY = "discovery"
    BATCH = "batch"
    FALLBACK = "fallback"
    WRITE = "write"
    STARTUP = "startup"
    LOCAL = "local"


class Freshness(StrEnum):
    """Whether the most recent attempt confirmed the stored value."""

    FRESH = "fresh"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    """Last good resource value and the state of its most recent request."""

    resource: Resource
    available: bool
    last_success: datetime
    last_attempt: datetime | None = None
    source: SnapshotSource = SnapshotSource.DISCOVERY
    freshness: Freshness = Freshness.FRESH
    last_error_category: str | None = None
    consecutive_failures: int = 0
    # Set by an explicit answer for this reading (or an unconfirmed write) and
    # kept until the next successful read: later whole-request failures must
    # not bring the old value back.
    ended: bool = False

    @property
    def updated_at(self) -> datetime:
        """Return the last-success timestamp for compatibility."""
        return self.last_success


# P47: stored resources read successfully are confirmed at most daily.
INVENTORY_CONFIRM_SECONDS = 86400


def holiday_today(
    snapshots: Mapping[str, ResourceSnapshot],
    holiday_timezones: Mapping[str, tzinfo | None],
    *,
    now: datetime | None = None,
) -> date:
    """P08.1: today's date on the gateway, in the holiday time zone.

    The time of Home Assistant plus the last deviation of the gateway clock
    (``/gateway/DateTime``); without a valid one, the date of Home Assistant.
    No request of its own.
    """
    zone = holiday_timezone(
        holiday_resources_from_snapshots(snapshots),
        dt_util.get_default_time_zone(),
        timezones=holiday_timezones,
    )
    return gateway_today(now or dt_util.utcnow(), _clock_deviation(snapshots), zone)


def holiday_now(
    snapshots: Mapping[str, ResourceSnapshot], *, now: datetime | None = None
) -> datetime:
    """X95: the time on the gateway: the time of Home Assistant plus the last
    deviation of the gateway clock, without a valid one the time of Home
    Assistant. No request of its own."""
    return (now or dt_util.utcnow()) + timedelta(
        seconds=_clock_deviation(snapshots) or 0
    )


def _clock_deviation(snapshots: Mapping[str, ResourceSnapshot]) -> int | None:
    """The last deviation of the gateway clock from the clock of Home
    Assistant in seconds (``/gateway/DateTime``), or None."""
    from .gateway_clock import clock_path, deviation_seconds

    if (path := clock_path(snapshots)) is None:
        return None
    snapshot = snapshots[path]
    if snapshot.resource.path != path:
        return None
    return deviation_seconds(
        snapshot.resource.value,
        snapshot.last_success,
        dt_util.get_default_time_zone(),
    )


# P16c.3: the controls' readings through the local access while the cloud
# cannot be used: read every two minutes at most, shown for six.
LOCAL_CONTROL_READ_INTERVAL: Final = 120.0
LOCAL_CONTROL_READ_VALIDITY: Final = 360.0
_CIRCUIT_READING: Final = re.compile(r"^/(?:heatingCircuits/hc|dhwCircuits/dhw)\d+/")
# X143 option A (#155): a heating circuit of the gateway, by its readings.
_PROBE_CIRCUIT: Final = re.compile(r"^/heatingCircuits/hc([1-9][0-9]?)(?:/|$)")


# The system readings that guard a change of a heating circuit, also where
# the gateway reports them as read only: the central season switching and
# the tariff optimisation (P10.1, P11.1). Read locally with the controls, so
# a long cloud outage does not lock the climate.
_CONTROL_GUARDS: Final = frozenset(
    {
        "/system/seasonOptimizer/mode",
        "/system/globalSeasonOptimizer/currentMode",
        TARIFF_ENABLE_PATH,
    }
)


# #182: a failed read of an operating mode that means it is no longer offered.
_MODE_GONE: Final = frozenset({NOT_FOUND_CATEGORY, "not_found"})


def _snapshot_is_fresh(snapshot: ResourceSnapshot | None) -> bool:
    return (
        snapshot is not None
        and snapshot.available
        and snapshot.freshness is Freshness.FRESH
    )


def _pause_end(seconds: float) -> datetime:
    """End of a pause on a full minute, stable between state writes."""
    end = datetime.now(UTC) + timedelta(seconds=seconds)
    if end.second or end.microsecond:
        end = end.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return end


def _slower_rate(interval: timedelta, served: timedelta) -> timedelta:
    """O45: the cloud rate of a locally shown reading of this group: the most
    whole intervals within the slower rate ``served``, so reads stay in step
    with the group's own wake-ups."""
    return interval * max(1, served // interval)


def _slower_rate_applies(interval: timedelta, served: timedelta) -> bool:
    """O45: only groups read more often than the slower rate ``served`` (in
    whole intervals) get it; slower groups keep their own."""
    return interval * 2 <= served


def _manual_setpoint_mode_path(path: str) -> str | None:
    """Match only direct leaves of an actual heating circuit, not cooling paths.

    A zone side's mode and setpoints belong to it as well (see
    ``zone_setpoint_recovery``).
    """
    if (zone := zone_mode_path(path)) is not None:
        return zone
    parts = path.split("/")
    if (
        len(parts) == 4
        and parts[1] == "heatingCircuits"
        and parts[2]
        and parts[3] in ("operationMode", "manualRoomSetpoint")
    ):
        return path.rsplit("/", 1)[0] + "/operationMode"
    return None


_MODE_WITH_TARGETS = re.compile(
    r"^(/heatingCircuits/hc[0-9]+|/zones/zone[0-9]+/(?:heating|cooling))/operationMode$"
)


def _mode_target_paths(path: str) -> tuple[str, ...]:
    """The targets of a heating circuit's or a zone side's mode, whose flags
    may follow the mode (the manual setpoint not used in the mode auto)."""
    match = _MODE_WITH_TARGETS.fullmatch(path)
    if match is None:
        return ()
    root = match.group(1)
    return (f"{root}/manualRoomSetpoint", f"{root}/temporaryRoomSetpoint")


def _manual_mode_active(
    mode_path: str,
    snapshots: dict[str, ResourceSnapshot],
    wanted: str = "manual",
) -> bool:
    """The mode is current and is the one whose setpoint is looked for."""
    mode = snapshots.get(mode_path)
    return (
        mode is not None and _snapshot_is_fresh(mode) and mode.resource.value == wanted
    )


@dataclass(slots=True)
class CapabilityMetrics:
    """Count attempts for one resource without retaining values."""

    attempts: int = 0
    successful: int = 0
    failed: int = 0
    # Created with the first attempt (O24): most paths share one result and
    # one source, and an unread path never needs counters at all.
    results: Counter[str] | None = None
    sources: Counter[str] | None = None
    last_result: str | None = None

    def record(self, *, result: str, source: SnapshotSource) -> None:
        """Record one resource-level attempt."""
        self.attempts += 1
        if self.sources is None:
            self.sources = Counter()
        if self.results is None:
            self.results = Counter()
        self.sources[source.value] += 1
        self.results[result] += 1
        self.last_result = result
        if result == "success":
            self.successful += 1
        else:
            self.failed += 1

    def snapshot(self) -> dict[str, object]:
        """Return bounded counters for diagnostics."""
        return {
            "attempts_total": self.attempts,
            "successful": self.successful,
            "failed": self.failed,
            "success_rate_percent": _percentage(self.successful, self.attempts),
            "results": dict(sorted((self.results or {}).items())),
            "attempts_by_source": dict(sorted((self.sources or {}).items())),
            "last_result": self.last_result,
        }


def write_read_back_schedule(
    gateway: Gateway, *, icom: bool, plan: WritePlan = APP_WRITE_PLAN
) -> tuple[float, ...] | None:
    """The fixed read-back schedule of a gateway's writes: the one of the
    access's write plan (plan 3.10), else the slower one of an iCom gateway
    (I1), S-08 the longer one of a K30/K40 gateway by its reported type; None
    keeps the default one (0.5, 1 and 2 seconds)."""
    if plan.read_back_delays is not None:
        return plan.read_back_delays
    if icom:
        return ICOM_READ_BACK_DELAYS
    if k30_k40_gateway(gateway.device_type):
        return CONNECTKEY_READ_BACK_DELAYS
    return None


class BoschBuderusDataUpdateCoordinator(
    ViewFlags, DataUpdateCoordinator[dict[str, ResourceSnapshot]]
):
    """Discover and refresh safe PointT resources for one gateway."""

    # P40: a stopped cloud source whose entities local readings keep showing.
    local_retained: bool = False
    # P49: age of the inventory a start used, for its announcement.
    startup_age_seconds: int | None = None
    # P16.2: the way of the last write ("cloud" or "local", diagnostics).
    last_write_route: str = "cloud"
    # P16c.3: see ``controls_local`` (set per instance in __init__).
    _local_controls_live: bool = False
    _local_controls_read_at: float | None = None
    _local_controls_task: asyncio.Task[None] | None = None
    _local_controls_closed: bool = False
    _local_controls_pass_seconds: float = 0.0
    _local_controls_timer: Callable[[], None] | None = None
    # A first discovery may show its partial result (set by managed sources).
    progressive_discovery: bool = False
    # Plan 3.14: the origin of the descriptions this coordinator stores (None:
    # the app cloud) and the positive list of its access (None: every path).
    inventory_origin: str | None = None
    offered_path: Callable[[str], bool] | None = None
    # P49b step 7: the brand a local setup read, for a plant without a cloud.
    brand_hint: str | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        client: BrakedResourceClient,
        gateway: Gateway,
        config_entry: ConfigEntry[Any],
        polling_profile: PollingProfile = PollingProfile.STANDARD,
        *,
        startup_session: StartupSession | None = None,
        connection_id: str | None = None,
        target_id: str | None = None,
    ) -> None:
        # Every cadence value of this binding (the app cloud's, by profile).
        read_plan = self.plan_for(polling_profile)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}-{gateway.gateway_id[-4:]}",
            # A wake-up with no due group performs no cloud request.
            update_interval=read_plan.wake_interval,
            config_entry=config_entry,
        )
        self._read_plan = read_plan
        # Probes, marks, purposes and events beside the due groups (OA-5a).
        self.read_cycle = ReadCycle(read_plan)
        self.write_plan: WritePlan = APP_WRITE_PLAN
        self.client = client
        self.connection_id = connection_id
        self.gateway = gateway
        self.plant_model = PlantModel.from_pointt_gateway(
            config_entry.entry_id, gateway, target_id=target_id
        )
        self.startup_session = startup_session or StartupSession((gateway.gateway_id,))
        self.startup_data = self.startup_session.gateway(gateway.gateway_id)
        self._startup_reader = StartupReader(
            client, gateway.gateway_id, self.startup_data, roots=ROOT_RESOURCE_PATHS
        )
        self._main_cycle_failed = False
        # #60: this cycle sent no cloud request (nothing was due).
        self._cycle_idle = False
        # X120: the listeners a cycle without news notifies.
        self._clock_listeners: dict[object, CALLBACK_TYPE] = {}
        self._config_entry = config_entry
        self.polling_profile = polling_profile
        self._poll_intervals = dict(read_plan.intervals)
        self.resources: dict[str, Resource] = {}
        # X105: the answers shared by the entities of one update pass.
        self.pass_memo: PassMemo | None = None
        self.registered_start_counter_paths: set[str] = set()
        self.registered_start_counter_shapes: dict[str, set[bool]] = {}
        self._start_counter_recovery_limited = False
        self.holiday_timezones: dict[str, tzinfo | None] = {}
        self._paths_by_group: dict[PollGroup, tuple[str, ...]] = {}
        self._deferred_poll_paths: tuple[str, ...] = ()
        self._next_update: dict[PollGroup, float] = {}
        self._cloud_backoff_until = 0.0
        self._negative_until: dict[str, float] = {}
        # P21.6: HTTP 500 answers in a row, per reading.
        self._server_error_streak: dict[str, int] = {}
        # X78: cycles in a row whose bulk item and single read gave no
        # readable value, per reading, and the pauses this caused.
        self._malformed_streak: dict[str, int] = {}
        self._malformed_pauses = 0
        # P21.9/X150: requests whose answers were a wave of 406 or of 404.
        self._waves: Counter[str] = Counter()
        # X149: the repair notice of controls missing for more than an hour.
        self._missing_controls: MissingControlsNotice | None = None
        # R111 (#111): settings of controls in the registry that the last
        # discovery got as not there, and since when they are noticed.
        self._unoffered: frozenset[str] = frozenset()
        self._unoffered_since: dict[str, datetime] = {}
        # #138: the last time the hybrid strategy explained missing prices.
        self._prices_explained_at: datetime | None = None
        self._prices_were_explained = False
        # #182: the last time the operating mode explained missing setpoints.
        self._setpoints_explained_at: dict[str, datetime] = {}
        self._setpoints_were_explained: set[str] = set()
        # #182: the operating mode of each side last read since the start.
        self._setpoint_modes_read: dict[str, object] = {}
        self._gateway_failure_count = 0
        self._circuit_open_until = 0.0
        # I1: the load profile of an iCom gateway; None on every other one.
        icom = is_icom_gateway(gateway)
        self._icom_holidays = icom
        # The empty value of a free holiday slot of an iCom gateway without
        # delete resources (icom_holiday_marker): read from its file only
        # when needed, the dates of the slots it watches, and the readings of
        # them last looked at.
        self._icom_marker: str | None = None
        self._icom_marker_loaded = False
        self._icom_marker_paths: tuple[str, ...] | None = None
        self._icom_marker_seen: dict[str, Resource] = {}
        self._icom_bulk = AdaptiveBulkSize() if icom else None
        self._icom_circuit_pause = GrowingCircuitPause() if icom else None
        # O80: monotonic time the breaker first opened in the current outage;
        # None while closed. Only the first opening logs a warning.
        self._circuit_outage_since: float | None = None
        # O81: the failed batch request was reported once in this outage.
        self._batch_failure_logged = False
        # NX-04: the same for a sign-in service that did not answer.
        self._sign_in_failure_logged = False
        # Readings that came back with server errors in an answered batch
        # request; reported once, the outage ends when they answered again.
        self._bulk_server_error_paths: set[str] = set()
        # The fault sources are read in the first cycle that answers again
        # after their state was lost to a failure (see ``_fault_order``).
        self._fault_reread_due = False
        # #60: failed refreshes are an error only once the outage lasts.
        self._refresh_outage = RefreshOutageLog(_LOGGER, self.name, read_plan)
        # H-B3-2: the last values stay shown over a short cloud blip.
        self.cloud_hold = CloudHold(
            cycles=read_plan.hold_cycles, max_seconds=read_plan.hold_max.total_seconds()
        )
        # True once the entities were told a value is shown over a failure.
        self._hold_displayed = False
        # F: which readings failed in the last refresh with failures.
        self.last_failed_refresh = LastFailedRefresh()
        self._update_lock = asyncio.Lock()
        # X115: the traces of the last write transactions (diagnostics).
        self.write_traces = WriteTraces()
        # U-07: a polling cycle lets a waiting write go first between two
        # requests; what the writes published meanwhile.
        self._poll_yield = PollYield(self._update_lock)
        self._cycle_writes = CycleWrites()
        self._cycle_snapshots: dict[str, ResourceSnapshot] | None = None
        # P03.6: the second reading a mode change with a variable tariff may
        # need after its first one came in.
        self._second_pass: SecondPass | None = None
        # R-07: per CAN hot water circuit (its ``activeDhwTimeProgram``), the
        # program a switch made active that no discovery has read yet.
        self._programs_after_switch: dict[str, str] = {}
        # L-05: what the gateway reports about loading its heating system;
        # None until the first cycle checked it.
        self._system_state: SystemState | None = None
        self._manual_setpoint_tasks: dict[str, asyncio.Task[None]] = {}
        self._manual_setpoint_attempted: set[str] = set()
        self._manual_setpoint_candidates: dict[str, str] = {}
        self._manual_setpoint_recovery_closed = False
        self.zone_recovery = RecoveryBudget()
        # P93: the reads of a heating circuit's temporary setpoint after a
        # change to auto (``circuit_temporary_lookup``).
        self.circuit_temporary_lookup = lookup_budget()
        # P93: lookups of an episode that got no answer.
        self._lookup_unanswered: dict[str, int] = {}
        self._polls_total = 0
        self._poll_failures = 0
        self._last_poll_duration_ms: float | None = None
        self._total_poll_duration_ms = 0.0
        self._maximum_poll_duration_ms = 0.0
        self._polls_longer_than_interval = 0
        self._cycles_over_budget = 0
        # O94: the latest cycle durations, for the 95th percentile.
        self._recent_poll_durations_ms: deque[float] = deque(
            maxlen=RECENT_POLL_DURATIONS
        )
        # (finished, seconds) of the cycles, the durations strictly falling:
        # the first entry finished after a time is the longest cycle since.
        self._cycle_durations: deque[tuple[datetime, float]] = deque()
        # Monotonic starts of the cycles in progress: a refresh started while
        # another one runs waits for it and is in progress as well.
        self._cycles_running: list[float] = []
        # Paths of a due group already read in an earlier, budget-limited
        # cycle -> monotonic read time: they are not read again until the
        # group completes (P41), while it keeps making progress (``_progress``).
        self._budget_progress: dict[PollGroup, dict[str, float]] = {}
        # O41: one wake-up per tick; paths of longer groups read a few ticks
        # before their group's deadline (their slot) wait here until it.
        self._tick_seconds = read_plan.wake_interval.total_seconds()
        self._spread_progress: dict[PollGroup, dict[str, float]] = {}
        # COORD-3: paths of a group that a failed batch kept from completing,
        # read in that cycle -> monotonic read time. Each waits one interval
        # of its group, so a failing batch does not read the others each tick.
        self._interrupted_progress: dict[PollGroup, dict[str, float]] = {}
        # The paths of that failed batch, read again alone in later cycles.
        self._failing_batch_paths: frozenset[str] = frozenset()
        # SEC-2: the last explicit refresh that read every group, and how
        # many explicit refreshes read everything or only the controls.
        self._last_full_refresh: float | None = None
        self._explicit_refreshes_full = 0
        self._explicit_refreshes_control_only = 0
        self._poll_slots: dict[str, tuple[PollGroup, int]] = {}
        self._poll_slots_key: tuple[object, ...] = ()
        # O45: paired readings shown from the local access -> monotonic time
        # their cloud copy is read next; when they left that state (UTC) and
        # cloud copies to read in the next cycle after such a switch.
        self._local_served: dict[str, float] = {}
        self._served_left: dict[str, datetime] = {}
        self._urgent_reads: set[str] = set()
        # #131: the radio devices of the live group, read in turn; an explicit
        # full refresh reads all of them once.
        self._radio_rotation = CloudRotation()
        self._radio_read_all = False
        # #131 V3: radio device readings paused after a server error.
        self._radio_server_error_pauses = 0
        # #131: monotonic time of the last turn (or full read) of the devices.
        self._radio_turn_at: float | None = None
        # The turn state before the turn of the cycle in progress: a cycle
        # that fails takes it back, so an outage reads every device after it.
        self._radio_turn_undo: tuple[int, float | None, bool, int, int] | None = None
        # #131 V3: per paused reading the success it held and the wall time
        # its pause ends; that value stays valid through the first pause.
        self._radio_held: dict[str, tuple[datetime, datetime]] = {}
        # FX7R: a heat source's collections of heating and hot water nothing
        # needs (not read), and those that may have an entity in this run.
        self._unread_collections: frozenset[str] = frozenset()
        self._needed_collections: set[str] = set()
        # T2: readings to read once a few seconds after confirmed zone writes,
        # one timer for a series of writes.
        self._zone_follow_up: set[str] = set()
        self._zone_follow_up_unsub: CALLBACK_TYPE | None = None
        # Readings read again after a write (the follow-up reads above and
        # the read of a write whose outcome is open), waiting for a cycle; a
        # failure of one fails no cycle (``_follow_up_only``).
        self._follow_up_pending: set[str] = set()
        # The follow-up reads of the cycle in progress no group reads in it.
        self._follow_up_only: frozenset[str] = frozenset()
        # Readings kept after a firmware rediscovery; a 404 drops them.
        self._kept_after_firmware: set[str] = set()
        # Managed setups attach a per-target view; legacy setups keep None.
        self.local_selection: LocalSelection | None = None
        # Managed setups attach a guard: counters never count backwards when
        # their source changes. Views are decided once per update, not per read.
        self.counter_guard: CounterGuard | None = None
        self._counter_views: dict[str, ResourceSnapshot | None] = {}
        self._validity_unsub: CALLBACK_TYPE | None = None
        # The expiry the armed timer waits for; re-armed only when it changes.
        self._validity_due: datetime | None = None
        self._validity_index: dict[str, PollGroup] = {}
        # Holds the scheduled tuples themselves, so equal keys mean equal plans.
        self._validity_index_key: tuple[tuple[PollGroup, tuple[str, ...]], ...] = ()
        # Like HA's own refresh timer, the expiry timer ends when HA stops.
        self._validity_stop_unsub: CALLBACK_TYPE | None = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._validity_stopped
        )
        self._rate_limit_events = 0
        # Monotonic times of the rate limits within the repair window.
        self._rate_limit_times: deque[float] = deque()
        self._energy_counter_resets = 0
        # NRG-3: the produced heat falls while the heat pump defrosts; such a
        # decrease is counted apart from the counter resets.
        self._produced_heat_decreases = 0
        self._capability_metrics: dict[str, CapabilityMetrics] = {}
        self._unknown_enum_value_counts: Counter[str] = Counter()
        self._contract_changes: Counter[str] = Counter()
        self.discovery_diagnostics = DiscoveryDiagnostics()
        # #146: refusals with HTTP 428 and failed bulk items, kept per gateway
        # over source restarts (a managed source builds a new coordinator).
        self.gateway_access = gateway_access(
            hass, config_entry.entry_id, gateway.gateway_id
        )
        self.gateway_access.note_gateway(gateway)
        self.discovery_diagnostics.item_errors = self.gateway_access.item_errors
        # Set once a finished discovery settled the room controller evidence
        # (``circuit_controls.room_controller_check_complete``); never unset.
        self.room_controller_checked = False
        # The evidence answers of the later searches for missing parts, since
        # the last full discovery (M1: a failed evidence read is made up).
        self._room_controller_evidence: dict[str, bool] = {}
        # P46: resources discovered before, and the search for missing ones.
        self.inventory: DiscoveryInventory | None = None
        self.discovery_recovery = DiscoveryRecovery()
        # X128: the late reads of the last discovery that the search for
        # missing parts looks for (none known before); an answer without
        # data ends their search.
        self._late_search: set[str] = set()
        # Fault sources of the last discovery whose read met a rate limit:
        # read once more after the next cycle that returned data. X55: also
        # those that got no answer (a server error, a timeout, left out),
        # then after a delay (``_fault_candidate_delays``), the last
        # one again without a limit.
        self._fault_candidates_pending: tuple[str, ...] = ()
        self._fault_candidates_retry_at: float | None = None
        self._fault_candidate_failures = 0
        # P22: firmware versions seen and the discovery a change triggers.
        self.firmware = FirmwareWatch()
        # L-26: circuits fitted while running plan one bounded search.
        self.circuit_watch = CircuitWatch()
        self._discovery_cycle_failed = False
        # A first discovery shows its partial result after a time limit; the
        # start of the period since the last partial result (None: not now).
        self._partial_started: float | None = None
        self._partial_shown = False
        # P47: started with the stored inventory while the cloud did not answer.
        self.startup_mode = "live"
        self._startup_reason: str | None = None
        self._inventory_age_seconds: int | None = None
        self._stored_resources: dict[str, Resource] = {}
        self._reconcile_due: float | None = None
        # A6: a discovery the owner asked for in the options dialog.
        self._rescan_due: float | None = None
        self.rescan_result: str | None = None
        # P07.6: a sent program command waits for a search that starts after
        # it; a discovery clears it when it starts and sets it again when it
        # fails. A failed one is tried again after a growing wait.
        self._program_search_wanted = False
        self._program_search_failures = 0
        self._program_search_retry_at: float | None = None
        self._reconcile_attempts = 0
        self._reconcile_postponed = 0
        self._reconcile_result: str | None = None
        self._assume_stored = False
        self._inventory_confirmed_at: float | None = None
        self._write_service = WriteService(
            client,
            read_back_schedule=write_read_back_schedule(
                gateway, icom=icom, plan=self.write_plan
            ),
        )
        # P16c.3: the controls' readings through the local access of an iCom
        # gateway while its cloud cannot be used.
        self._local_controls: dict[str, ResourceSnapshot] = {}
        self._local_controls_live = False
        self._local_controls_read_at: float | None = None
        self._local_controls_task: asyncio.Task[None] | None = None
        # S11/S12: the write context (an RRC controller or not), the write
        # counters of the RRC contracts and their structured writes.
        self._control_context: ControlContext = GENERIC_CONTEXT
        self._control_context_key: tuple[object, ...] | None = None
        # P11.6: whether the request of the last confirmed write got no answer
        # in time (its read-back confirmed it); read right after the write.
        self.last_write_put_timed_out = False
        # P11.9: the last state of the hybrid update notice (None: not set).
        self._hybrid_update_state: tuple[bool, str | None] | None = None
        # L-10: the circuits of the last cooling update notice (None: not set).
        self._cooling_update_state: tuple[str, ...] | None = None
        # P11.5: the optimised hours of the tariff optimisation (iCom).
        self.tbso_hours = OptimisedHours()
        self.price_day = PriceDay()
        # X142: a room setpoint of 0 °C at a switch point of the program.
        self.setpoint_transitions = SetpointTransitions()
        # X143: the controller signals the cloud lists (diagnostics only).
        self.cloud_signals = CloudSignals()
        self.rrc_write_stats = RrcWriteStats()
        # I194: the sent changes awaiting confirmation and their reads.
        self.confirmation_reads = ConfirmationReads(self)
        self.write_confirmations = self.confirmation_reads.tracker
        self.rrc_struct_writes = RrcStructWrite()
        self._rrc_program_service = RrcProgramService(self.app_client)
        self._holiday_write_service = HolidayWriteService(self.app_client)
        self._icom_holiday_write_service = IcomHolidayWriteService(
            self.app_client,
            read_back_delays=write_read_back_schedule(
                gateway, icom=icom, plan=self.write_plan
            ),
        )
        # Z2: the weekly switch program writes and their value-free counters.
        self._switch_program_service = SwitchProgramService(self.app_client)
        self.switch_program_write_stats = RrcWriteStats()
        self.faults = FaultTracker(
            hass, config_entry.entry_id, gateway.gateway_id, fault_family(gateway)
        )
        self.faults.state_limit = self._fault_state_limit
        # O51: control paths whose entities are all disabled poll slowly.
        from .entity_use import entity_use

        self.entity_use = entity_use(hass, config_entry)
        self._remove_use_listener: CALLBACK_TYPE | None = self.entity_use.add_listener(
            self._entity_use_changed
        )

    @property
    def app_client(self) -> PointTClient:
        """The client of the app cloud, for its requests beyond ``client``;
        asked only for a view that carries the function (``capabilities``)."""
        return cast(PointTClient, self.client)

    @property
    def read_plan(self) -> ReadPlan:
        """The binding's cadence, fixed for the coordinator's life (Plan 3.9)."""
        return self._read_plan

    def plan_for(self, polling_profile: PollingProfile) -> ReadPlan:
        """The read plan this coordinator is built with: the app cloud's by
        profile; the source of another kind of access gives its own."""
        return apply_read_plan(app_read_plan(polling_profile), {}, None)

    def rebuild_read_plan(self, plan: ReadPlan) -> None:
        """Plan 3.11: the plan computed once more (with the paths of the first
        complete discovery): its intervals and every value that follows them."""
        self._read_plan = plan
        self.read_cycle.plan = plan
        self._poll_intervals = dict(plan.intervals)
        self.cloud_hold.cycles = plan.hold_cycles
        self.cloud_hold.max_seconds = plan.hold_max.total_seconds()
        self._refresh_outage = RefreshOutageLog(_LOGGER, self.name, plan)

    def _poll_group(self, resource: Resource) -> PollGroup:
        """The group a resource is polled in (O51: a control path whose
        entities are all disabled uses the slow group)."""
        context = self.control_context()
        group = poll_group(resource, **rrc_kwargs(context.rrc_plant), icom=context.icom)
        if (
            group is PollGroup.CONTROL
            and resource.path in self.entity_use.disabled_paths(self.gateway.gateway_id)
            and slows_when_unused(resource.path)
        ):
            return PollGroup.SLOW
        if (
            group is PollGroup.SLOW
            and context.rrc_plant
            and rrc_contract_readings.is_reading(resource.path)
            and resource.path in self.entity_use.disabled_paths(self.gateway.gateway_id)
        ):
            # GA095 question 7: a plain reading of a room controller nobody
            # shows (the temperature gradient, the eco values ...) is read
            # once an hour until one of its entities is enabled.
            return PollGroup.HOURLY
        return group

    def control_context(self) -> ControlContext:
        """S11: whether this gateway is an RRC 2.0 room controller.

        Recomputed only when the readings change (a new snapshot mapping or
        new paths); entity properties ask for it often.
        """
        data, resources = self.data, self.resources
        # The component list may be read again in place: its reading counts.
        system_info = self._latest_resource(SYSTEM_INFO_PATH)
        # P11.9: from the plant model's last inputs (a cheap read).
        update_required = coordinator_update_required(self)
        # P17.0: the bus of the system, read like the component list.
        bus_reading = self._latest_resource(BUS_PATH)
        cached = self._control_context_key
        if (
            cached is None
            or cached[0] is not data
            or cached[1] is not resources
            or cached[2] != len(resources)
            or cached[3] != self.gateway.device_type
            or cached[4] != self.room_controller_checked
            or cached[5] is not system_info
            or cached[6] is not update_required
            or cached[7] is not bus_reading
            or cached[8] is not self.view_capabilities
        ):
            from .device import is_rrc_plant

            context = (
                self._rrc_control_context()
                if is_rrc_plant(self)
                else GENERIC_CONTEXT
                if self.room_controller_checked
                else UNCHECKED_CONTEXT
            )
            if is_icom_gateway(self.gateway):
                context = replace(
                    context,
                    icom=True,
                    hmi800_hp_light=icom_components(system_info).hmi800_hp_light,
                )
            if update_required is not False:
                context = replace(context, hybrid_update_required=update_required)
            # P17.0: the device family (reported device type only) and the bus.
            family = context_family(self.gateway.device_type)
            bus = bus_of(
                bus_reading.value
                if bus_reading is not None and bus_reading.has_value
                else None
            )
            if family is not None or bus is not None:
                context = replace(context, family=family, bus=bus)
            if self.view_capabilities is not APP_VIEW:
                context = replace(context, capabilities=self.view_capabilities)
            self._control_context = context
            self._control_context_key = (
                data,
                resources,
                len(resources),
                self.gateway.device_type,
                self.room_controller_checked,
                system_info,
                update_required,
                bus_reading,
                self.view_capabilities,
            )
        return self._control_context

    def _latest_resource(self, path: str) -> Resource | None:
        """The polled reading of a path, else the discovered resource."""
        snapshot = (self.data or {}).get(path)
        return snapshot.resource if snapshot is not None else self.resources.get(path)

    def _rrc_control_context(self) -> ControlContext:
        """An RRC plant whose heat source type reads as a heat pump alone
        (P09.4: a hybrid plant is no heat pump here); any other or no reading
        keeps the plain one. The energy values keep their own reading of the
        type (``rrc_energy.legacy_meaning``)."""
        if self.rrc_heat_source_is_heat_pump():
            return RRC_HEAT_PUMP_CONTEXT
        return RRC_CONTEXT

    def rrc_heat_source_is_heat_pump(self) -> bool:
        """Whether the heat source type a room controller reports
        (``/heatSources/type``) is a heat pump alone, not a hybrid plant.

        Read like the write context reads it; False without a current value.
        The caller decides whether the gateway is a room controller.
        """
        from .rrc_energy import HEAT_SOURCE_TYPE_PATH, is_heat_pump_only

        resource = self._latest_resource(HEAT_SOURCE_TYPE_PATH)
        return (
            resource is not None
            and resource.has_value
            and is_heat_pump_only(resource.value)
        )

    @callback
    def _entity_use_changed(self) -> None:
        """An entity was enabled or disabled: poll its paths at their pace.

        A path that moves to a group read more often (an entity was enabled
        again) and whose cloud copy is older than that group's interval is
        read at once, like a reading that switched back to its cloud value
        (O45), instead of waiting for the group's next deadline.
        """
        if not self.resources:
            return
        before = {
            path: group
            for group, paths in self._paths_by_group.items()
            for path in paths
        }
        self._rebuild_poll_groups()
        now = dt_util.utcnow()
        faster = False
        for group, paths in self._paths_by_group.items():
            interval = self._poll_intervals[group]
            for path in paths:
                previous = before.get(path)
                snapshot = (self.data or {}).get(path)
                if (
                    previous is None
                    or previous is group
                    or self._poll_intervals[previous] <= interval
                    or snapshot is None
                    or now - snapshot.last_success < interval
                ):
                    continue
                self._urgent_reads.add(path)
                faster = True
        if faster:
            self._request_switch_read()

    async def async_load_fault_state(self) -> None:
        """Load the persisted active-fault baseline before the first refresh."""
        await self.faults.async_load()

    def _cloud_refusal(self, error: BaseException) -> None:
        """A rate limit pauses the cloud access, a refused sign-in asks for a
        new one; any other error changes neither."""
        if isinstance(error, RateLimited):
            self._activate_rate_limit_backoff(error, monotonic())
        if isinstance(error, AuthenticationError):
            self._request_reauthentication()

    def _request_reauthentication(self) -> None:
        """Managed sources override this to repair only their owning access."""
        self._config_entry.async_start_reauth(self.hass)

    async def async_request_refresh(self) -> None:
        """Force all dynamic groups due for an explicit Home Assistant refresh.

        SEC-2: a further explicit refresh within the shortest group interval
        of the profile reads only the controls, so an automation that asks
        every few seconds does not read the whole plant each time.
        """
        if self.read_cycle.replaces_next_cycle:
            await self._async_explicit_cycle()
            return
        now_monotonic = monotonic()
        full = (
            self._last_full_refresh is None
            or now_monotonic - self._last_full_refresh >= self._explicit_refresh_gap()
        )
        groups = tuple(self._poll_intervals) if full else (PollGroup.CONTROL,)
        for group in groups:
            self._next_update[group] = min(
                self._next_update.get(group, now_monotonic), now_monotonic
            )
        if full:
            self._last_full_refresh = now_monotonic
            self._explicit_refreshes_full += 1
            # Everything is read again, also paths read early or at the
            # slower rate of locally shown readings.
            self._spread_progress.clear()
            self._interrupted_progress.clear()
            for path in self._local_served:
                self._local_served[path] = 0.0
            # #131: and every radio device, outside its turn.
            self._radio_read_all = True
        else:
            self._explicit_refreshes_control_only += 1
            self._spread_progress.pop(PollGroup.CONTROL, None)
            self._interrupted_progress.pop(PollGroup.CONTROL, None)
        await super().async_request_refresh()

    async def _async_explicit_cycle(self) -> None:
        """Plan 3.9: the explicit refresh takes the place of the next cycle and
        asks with the purpose ``explicit``; groups it did not read (the gate
        let nothing through) keep their deadlines, so no extra cycle follows."""
        self.read_cycle.explicit_pending = True
        try:
            await self.async_refresh()
        finally:
            # Not taken up (a pause, a discovery cycle): it lapses.
            self.read_cycle.explicit_pending = False

    def _explicit_refresh_gap(self) -> float:
        """SEC-2: the minimum time between two full explicit refreshes."""
        return min(self._poll_intervals.values()).total_seconds()

    async def _async_request_switch_refresh(self) -> None:
        """O45: read switched readings now, without forcing any group."""
        await DataUpdateCoordinator.async_request_refresh(self)

    def _queue_manual_setpoint_recovery(
        self, mode_path: str, snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """Start one bounded series until the target or its mode recovers."""
        if (
            self._manual_setpoint_recovery_closed
            or _manual_setpoint_mode_path(mode_path) != mode_path
        ):
            return
        mode = snapshots.get(mode_path)
        zone = zone_mode_path(mode_path) is not None
        wanted = "manual"
        if zone:
            # A zone offers the setpoint of its current mode only: the one of
            # the other mode is not looked for, and a later change starts anew.
            if mode is None or not _snapshot_is_fresh(mode):
                return
            setpoint_path, other = targets_for_mode(mode_path, mode.resource.value)
            if setpoint_path is None or other is None:
                return
            self._reset_manual_setpoint_recovery(other)
            wanted = required_mode(setpoint_path)
        else:
            setpoint_path = (
                mode_path.removesuffix("/operationMode") + "/manualRoomSetpoint"
            )
            temporary_path = circuit_temporary_path(mode_path)
            if (
                temporary_path is not None
                and mode is not None
                and _snapshot_is_fresh(mode)
            ):
                if mode.resource.value == "auto":
                    # As before, no manual setpoint is looked for in auto; P93:
                    # the temporary setpoint of the mode once instead.
                    self._reset_manual_setpoint_recovery(setpoint_path)
                    self._queue_circuit_temporary_lookup(
                        mode_path, temporary_path, snapshots
                    )
                    return
                # Another mode: the next change to auto may look again.
                self._reset_manual_setpoint_recovery(temporary_path)
        target = snapshots.get(setpoint_path)
        if _snapshot_is_fresh(target) or (
            mode is not None
            and _snapshot_is_fresh(mode)
            and mode.resource.value != wanted
        ):
            self._reset_manual_setpoint_recovery(setpoint_path)
            return
        if not _manual_mode_active(mode_path, snapshots, wanted):
            return
        if zone and setpoint_path not in self._manual_setpoint_attempted:
            if not self.zone_recovery.allow(setpoint_path, monotonic()):
                return
            # A "not found" from the time of another mode no longer holds.
            self._negative_until.pop(setpoint_path, None)
        if target is None:
            if not self.startup_data.reserve_discovery((setpoint_path,)):
                return
            # This exact path belongs to a reported circuit in its manual mode
            # (or a zone in the mode of this setpoint). Keep it eligible for
            # normal group reads after the short series.
            self._manual_setpoint_candidates[setpoint_path] = mode_path
        if setpoint_path in self._manual_setpoint_attempted:
            return
        self._manual_setpoint_attempted.add(setpoint_path)
        self._manual_setpoint_tasks[setpoint_path] = (
            self.hass.async_create_background_task(
                self._async_recover_manual_setpoint(mode_path, setpoint_path),
                f"{DOMAIN} recover manual setpoint",
                eager_start=False,
            )
        )

    def _queue_circuit_temporary_lookup(
        self,
        mode_path: str,
        setpoint_path: str,
        snapshots: dict[str, ResourceSnapshot],
    ) -> None:
        """P93: read a circuit's temporary setpoint once after a change to auto.

        Only while it is not known or answered "not found" (another failure
        of a known setpoint is left to the regular poll), once per change of
        the mode, within the budget; never on a room controller. While the
        cloud pauses nothing is started and no budget is used: a later poll
        asks. A pause of the setpoint for another reason than "not found" (a
        refusal, lasting server errors) holds.
        """
        target = snapshots.get(setpoint_path)
        if (
            _snapshot_is_fresh(target)
            or (target is not None and target.last_error_category != NOT_FOUND_CATEGORY)
            or setpoint_path in self._manual_setpoint_attempted
            or self.control_context().rrc_plant
        ):
            return
        now = monotonic()
        metrics = self._capability_metrics.get(setpoint_path)
        if (
            now < self._cloud_backoff_until
            or now < self._circuit_open_until
            or self._shared_pause_remaining() > 0
            or (
                self._resource_is_paused(setpoint_path, now)
                and metrics is not None
                and metrics.last_result != "not_found"
            )
        ):
            return
        if setpoint_path not in self.resources and not (
            self.startup_data.reserve_discovery((setpoint_path,))
        ):
            return
        if not self.circuit_temporary_lookup.allow(setpoint_path, now):
            return
        if setpoint_path not in self.resources:
            # Found, it is polled with its group from then on.
            self._manual_setpoint_candidates[setpoint_path] = mode_path
        # A "not found" from the time of another mode (the start's discovery
        # pauses it for a day) no longer holds.
        self._negative_until.pop(setpoint_path, None)
        self._manual_setpoint_attempted.add(setpoint_path)
        self._manual_setpoint_tasks[setpoint_path] = (
            self.hass.async_create_background_task(
                self._async_recover_manual_setpoint(mode_path, setpoint_path),
                f"{DOMAIN} look up temporary setpoint",
                eager_start=False,
            )
        )

    def _reset_manual_setpoint_recovery(self, setpoint_path: str) -> None:
        """End this episode without letting an old task remove its successor."""
        self._lookup_unanswered.pop(setpoint_path, None)
        self.zone_recovery.forget(setpoint_path)
        self.circuit_temporary_lookup.forget(setpoint_path)
        self._manual_setpoint_attempted.discard(setpoint_path)
        self._manual_setpoint_candidates.pop(setpoint_path, None)
        task = self._manual_setpoint_tasks.pop(setpoint_path, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _async_recover_manual_setpoint(
        self, mode_path: str, setpoint_path: str
    ) -> None:
        """Recheck only the missing value without bypassing cloud rate limits.

        P93: a circuit's temporary setpoint is read once (``LOOKUP_DELAYS``).
        """
        temporary = is_circuit_temporary(setpoint_path)
        # P93: the controller answered for it (found, or not offered).
        answered = False
        try:
            for delay in LOOKUP_DELAYS if temporary else MANUAL_SETPOINT_RETRY_DELAYS:
                await asyncio.sleep(delay)
                async with self._update_lock:
                    snapshots = dict(self.data or {})
                    target = snapshots.get(setpoint_path)
                    if (
                        self._manual_setpoint_recovery_closed
                        or not _manual_mode_active(
                            mode_path, snapshots, target_mode(setpoint_path)
                        )
                        or _snapshot_is_fresh(target)
                    ):
                        return
                    now = monotonic()
                    if (
                        now < self._cloud_backoff_until
                        or now < self._circuit_open_until
                        or self._shared_pause_remaining() > 0
                        or self._resource_is_paused(setpoint_path, now)
                    ):
                        return
                    try:
                        results = await self.client.get_resources_bulk(
                            self.gateway.gateway_id,
                            (setpoint_path,),
                            retryable=False,
                        )
                    except RateLimited as err:
                        self._record_capability(
                            setpoint_path, "rate_limited", SnapshotSource.BATCH
                        )
                        self._activate_rate_limit_backoff(err, monotonic())
                        return
                    except AuthenticationError:
                        self._record_capability(
                            setpoint_path, "authentication_error", SnapshotSource.BATCH
                        )
                        self._request_reauthentication()
                        return
                    except PointTError as err:
                        # Transport problems remain subject to normal polling.
                        self._record_capability(
                            setpoint_path, _pointt_result(err), SnapshotSource.BATCH
                        )
                        return
                    successes = self._apply_results(
                        snapshots,
                        results,
                        attempted_at=datetime.now(UTC),
                        now_monotonic=monotonic(),
                        source=SnapshotSource.BATCH,
                    )
                    # A targeted read must not clear an unrelated failed main
                    # cycle or reset the coordinator's normal polling timer.
                    self.data = snapshots
                    self.async_update_listeners()
                    for result in results:
                        if result.status == 429 or isinstance(
                            result.error, RateLimited
                        ):
                            error = (
                                result.error
                                if isinstance(result.error, RateLimited)
                                else RateLimited(retry_after=None)
                            )
                            self._activate_rate_limit_backoff(error, monotonic())
                            return
                    # AUTH-1: a 401 for this one item of an answered request
                    # says nothing about the sign-in. As in the regular poll it
                    # is a temporary failure of the reading, and the regular
                    # poll reads it again; only a whole request decides about
                    # a new sign-in (the AuthenticationError above).
                    # A 406 is a short refusal of the gateway, no answer.
                    answered = bool(successes) or (
                        bool(results)
                        and all(result.status in (403, 404) for result in results)
                    )
                    if (
                        successes
                        or not results
                        or any(
                            result.status not in (403, 404, 406) for result in results
                        )
                    ):
                        if successes and is_zone_target(setpoint_path):
                            self.zone_recovery.recovered += 1
                        elif successes and temporary:
                            self.circuit_temporary_lookup.recovered += 1
                        return
        finally:
            if self._manual_setpoint_tasks.get(setpoint_path) is asyncio.current_task():
                self._manual_setpoint_tasks.pop(setpoint_path, None)
            if is_zone_target(setpoint_path) and setpoint_path not in self.resources:
                # Not found in this series: a later poll may start another,
                # within the budget; until then the setpoint is not polled.
                self._manual_setpoint_attempted.discard(setpoint_path)
                self._manual_setpoint_candidates.pop(setpoint_path, None)
            elif (
                temporary
                and setpoint_path not in self.resources
                and setpoint_path not in self._manual_setpoint_tasks
            ):
                # P93: not offered in this mode: neither polled nor asked
                # again before the next change to auto. Without an answer (an
                # error, a pause at the time of the read) a later poll may ask
                # once more, within the budget; a cancelled read (the mode
                # changed, an unload) counts for nothing.
                self._manual_setpoint_candidates.pop(setpoint_path, None)
                task = asyncio.current_task()
                if answered:
                    self._lookup_unanswered.pop(setpoint_path, None)
                elif (task is None or not task.cancelling()) and (
                    count := self._lookup_unanswered.get(setpoint_path, 0) + 1
                ) <= LOOKUP_RETRIES_WITHOUT_ANSWER:
                    self._lookup_unanswered[setpoint_path] = count
                    self._manual_setpoint_attempted.discard(setpoint_path)

    def cancel_manual_setpoint_recovery(self) -> None:
        """Cancel outstanding recovery tasks when the integration is unloaded."""
        self._manual_setpoint_recovery_closed = True
        for task in self._manual_setpoint_tasks.values():
            task.cancel()
        self._manual_setpoint_tasks.clear()
        self._manual_setpoint_attempted.clear()
        self._manual_setpoint_candidates.clear()
        self._lookup_unanswered.clear()

    @asynccontextmanager
    async def _write_transaction(
        self,
        deadline: timedelta | None = None,
        *,
        steps: int = 1,
        read_back: tuple[float, ...] | None = None,
        kind: str = KIND_OTHER,
        path: str | None = None,
        route: str = "cloud",
    ) -> AsyncIterator[SendWindow]:
        """C58: hold the polling/write lock, but wait for it only so long.

        A write that cannot start sends nothing and is reported at once
        instead of being sent much later. D25: once it holds the lock, the
        transaction has ``deadline`` (``WRITE_TRANSACTION_DEADLINE``), but at
        least what ``steps`` read-backs of this gateway need, for its reads,
        its requests and its read-backs. At the deadline it is cancelled
        like any cancelled write (its reading is no longer current) and ends
        with ``WriteDeadlineExceeded``: the request may have been sent, it is
        never sent again. A write service checks the time left right before
        each request (``ensure_send_window``); a transaction that ends before
        its first request sent nothing and ends with ``WriteBusy``.

        X115: every transaction leaves a trace for the diagnostics
        (``write_traces``): ``kind`` and ``path`` say what it concerns,
        ``route`` its way; its requests and their answers come from the
        transport.
        """
        started_at = datetime.now(UTC)
        started = monotonic()
        window: SendWindow | None = None
        error: BaseException | None = None
        try:
            limit = self._write_deadline(deadline, steps, read_back)
            try:
                await self._poll_yield.acquire_for_write(
                    WRITE_LOCK_TIMEOUT.total_seconds()
                )
            except TimeoutError as err:
                raise WriteBusy(
                    "Another request held the gateway; the change was not sent"
                ) from err
            try:
                with send_window(limit.total_seconds()) as window:
                    async with asyncio.timeout(limit.total_seconds()) as scope:
                        yield window
            except TimeoutError as err:
                if not scope.expired():
                    raise
                _LOGGER.debug(
                    "A write transaction reached its deadline and was stopped"
                )
                if window is not None and not window.sent:
                    raise WriteBusy(
                        "The change could not start in time; it was not sent"
                    ) from err
                raise WriteDeadlineExceeded(
                    "The change was not confirmed in time; nothing is sent again"
                ) from err
            finally:
                self._update_lock.release()
        except BaseException as err:
            error = err
            raise
        finally:
            self.write_traces.add(
                kind=kind,
                path=path,
                route=route,
                started=started_at,
                seconds=monotonic() - started,
                scope=window.scope if window is not None else None,
                sent=window is not None and window.sent,
                error=error,
            )

    def _open_cycle_reading(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """U-07: the requests of this cycle may give way to waiting writes;
        their readings go into ``snapshots``."""
        self._cycle_writes = CycleWrites()
        self._cycle_snapshots = snapshots
        self._poll_yield.open_reading(self._give_way_to_writes)

    def _close_cycle_reading(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """U-07: no more giving way; a reading the cycle requested before a
        write published one is not published over it."""
        self._poll_yield.close_reading()
        self._cycle_snapshots = None
        self._cycle_writes.keep(snapshots, self.resources)

    async def _give_way_to_writes(self) -> None:
        """U-07: let the writes waiting for the lock go first, then go on
        reading; takes in what they published."""
        snapshots = self._cycle_snapshots
        if snapshots is None or not self._poll_yield.may_give_way():
            return
        before = dict(self.data or {})
        urgent = set(self._urgent_reads)
        started = monotonic()
        try:
            await self._poll_yield.give_way()
        finally:
            writes = self._cycle_writes
            writes.turns += 1
            writes.seconds += monotonic() - started
            after = self.data or {}
            for path in changed_paths(before, after):
                snapshots[path] = after[path]
                writes.written[path] = (
                    writes.turns,
                    after[path],
                    self.resources.get(path),
                )
            writes.urgent |= self._urgent_reads - urgent

    def _write_deadline(
        self,
        deadline: timedelta | None,
        steps: int,
        read_back: tuple[float, ...] | None = None,
    ) -> timedelta:
        """D25: the overall deadline, never shorter than ``steps`` read-backs
        with the read-back schedule of this gateway (or ``read_back``, the
        schedule of the write's policy, P03.4) need."""
        limit = deadline if deadline is not None else WRITE_TRANSACTION_DEADLINE
        waits = sum(
            read_back if read_back is not None else self.write_read_back_delays()
        )
        needed = timedelta(seconds=steps * (waits + WRITE_STEP_MARGIN_SECONDS))
        return max(limit, needed)

    async def async_read_live(
        self, readings: tuple[Resource, ...]
    ) -> dict[str, Resource]:
        """P11.6: read these readings again in one request, under the write
        lock, and publish what changed; nothing is written. A change made of
        several writes reads its inputs and checks its result with it."""
        async with self._write_transaction(kind=KIND_READ_LIVE):
            now_monotonic = monotonic()
            if now_monotonic < self._cloud_backoff_until:
                raise RateLimited(self._cloud_backoff_until - now_monotonic)
            try:
                live = await self._async_read_write_guards(readings)
            except PointTError as err:
                if isinstance(err, RateLimited):
                    self._activate_rate_limit_backoff(err, monotonic())
                if isinstance(err, AuthenticationError):
                    self._request_reauthentication()
                raise
            changed = dict(self.data or {})
            published = False
            for before in readings:
                refreshed = live.get(before.path)
                current = changed.get(before.path)
                if refreshed is None or refreshed.path != before.path:
                    continue
                if (
                    current is None
                    or current.resource != refreshed
                    or not current.available
                ):
                    changed[before.path] = ResourceSnapshot(
                        refreshed, True, datetime.now(UTC)
                    )
                    self.resources[before.path] = refreshed
                    published = True
            if published:
                self.async_set_updated_data(changed)
            return live

    def _tariff_guard(self, path: str, context: ControlContext) -> Resource | None:
        """P11.1: the tariff optimisation reading that a mode or setpoint
        write of a heating circuit on an iCom gateway reads with its guards;
        None where the gateway does not report it or the write is free."""
        if not context.icom or not tariff_locks_write(path):
            return None
        if not self.offers(TARIFF_ENABLE_PATH):
            return None
        snapshot = (self.data or {}).get(TARIFF_ENABLE_PATH)
        if snapshot is not None:
            return snapshot.resource
        return self.resources.get(TARIFF_ENABLE_PATH)

    async def _async_read_write_guards(
        self,
        expected: tuple[Resource, ...],
        optional: frozenset[str] = frozenset(),
        local: Any = None,
    ) -> dict[str, Resource]:
        """C35: read every resource a write depends on in one bulk request.

        Paths the bulk response does not answer are read individually, as
        before. Nothing here writes. An ``optional`` path the gateway refuses
        or does not have (403/404) is left out of the result instead of
        ending the write: it only adds a rule, which then keeps its last
        current reading or, without one, does not apply.
        """
        gateway_id = self.gateway.gateway_id
        paths = tuple(dict.fromkeys(before.path for before in expected))
        read: dict[str, Resource] = {}
        absent: set[str] = set()
        results: Iterable[BatchItemResult] = ()
        try:
            if local is None:
                results = await self.client.get_resources_bulk(gateway_id, paths)
        except AuthenticationError, RateLimited, SourceStopped:
            raise
        except PointTError:
            results = ()
        for item in results:
            if item.status == 429 or isinstance(item.error, RateLimited):
                raise (
                    item.error
                    if isinstance(item.error, RateLimited)
                    else RateLimited(retry_after=None)
                )
            resource = item.resource
            if (
                item.ok
                and resource is not None
                and item.path in paths
                and resource.path == item.path
            ):
                read[item.path] = resource
            elif item.path in optional and item.status in (403, 404):
                absent.add(item.path)
        for path in paths:
            if path in read or path in absent:
                continue
            try:
                # P16.2: on the local way one read after the other.
                read[path] = await (local or self.client).get_resource(gateway_id, path)
            except ResourceForbidden, ResourceNotFound:
                if path not in optional:
                    raise
        return read

    def _write_failed(self, path: str, err: BaseException) -> str:
        """Record a failed write step and apply its brake or sign-in request."""
        # C32: a read-back failure after a sent PUT arrives as WriteNotConfirmed;
        # its cause still decides about the cloud brake and the sign-in.
        cause = err.__cause__ if isinstance(err, WriteNotConfirmed) else err
        category = (
            "control_write_unconfirmed"
            if isinstance(err, asyncio.CancelledError)
            else _pointt_result(err if isinstance(err, PointTError) else None)
        )
        self._record_capability(path, category, SnapshotSource.WRITE)
        if isinstance(cause, RateLimited):
            self._activate_rate_limit_backoff(cause, monotonic())
        if isinstance(cause, AuthenticationError):
            self._request_reauthentication()
        return category

    def icom_profile_diagnostics(self) -> dict[str, object] | None:
        """I1: the state of the iCom load profile; None on other gateways."""
        if self._icom_bulk is None or self._icom_circuit_pause is None:
            return None
        return {
            **self._icom_bulk.diagnostics(),
            **self._icom_circuit_pause.diagnostics(),
        }

    def write_read_back_delays(self) -> tuple[float, ...]:
        """S7: the read-back schedule of a write in the current context."""
        return self._write_service.read_back_delays(self.control_context())

    def note_rrc_write_sent(self, path: str) -> None:
        """S12: a structured RRC write for ``path`` went out (pass it as
        ``on_sent`` of ``RrcStructWrite.async_write``)."""
        self.rrc_write_stats.sent(
            self._rrc_write_contract(path, self.control_context()) or CORE_CONTRACT
        )

    def _rrc_write_contract(self, path: str, context: ControlContext) -> str | None:
        """S12: the contract a write on an RRC controller counts for."""
        if not context.rrc_plant:
            return None
        return contract_for(path) or CORE_CONTRACT

    async def async_write_control(
        self,
        path: str,
        value: str | float,
        policy: EnumWritePolicy | NumberWritePolicy,
        *,
        expected: tuple[Resource, ...] = (),
        fresh: tuple[Resource, ...] = (),
    ) -> Resource:
        """Write one allowlisted control and publish its confirmed read-back.

        The write context (S11) is this coordinator's own: on an RRC
        controller the RRC contract policies, the RRC read-back schedule and
        the write counters apply.

        ``expected``: the readings the write depends on; a change since they
        were shown sends nothing (the setting itself and a coupled level only
        by their value).
        ``fresh``: readings that are read again in the same request and
        published, for the limits and rules of the write, without refusing
        it by a change (for example the setting itself after a mode change).
        """
        context = self.control_context()
        contract = self._rrc_write_contract(path, context)
        try:
            return await self._async_write_control(
                path, value, policy, expected, context, contract, fresh
            )
        except WriteValidationError as err:
            if contract is not None:
                self.rrc_write_stats.rejected(contract, _rejection_token(err))
            raise

    async def _async_write_control(
        self,
        path: str,
        value: str | float,
        policy: EnumWritePolicy | NumberWritePolicy,
        expected: tuple[Resource, ...],
        context: ControlContext,
        contract: str | None,
        fresh: tuple[Resource, ...] = (),
    ) -> Resource:
        """P16c: the change on its first way, and at most once on the other.

        Every plant without an iCom access writes through the cloud as before.
        With one, the way follows the readings (``write_route``). The other
        way takes the change only when nothing can have arrived on the first
        (``failover_reason``) and only while it can be used itself; it reads
        everything again on its own way, sends one request and reads it back.
        """
        from .icom_write import (
            KEPT_OTHER_WAY_DOWN,
            LocalWriteStats,
            failover_reason,
            kept_reason,
        )

        route = self.write_route()
        ways: tuple[Any, ...] = route.ways() if route is not None else (None,)
        stats = getattr(route.local, "stats", None) if route is not None else None
        if not isinstance(stats, LocalWriteStats):
            stats = None
        if stats is not None and route is not None:
            stats.chosen(route)
        failover: str | None = None
        for index, local in enumerate(ways):
            attempt = _WayAttempt()
            last = index + 1 >= len(ways)
            try:
                result = await self._async_write_way(
                    path,
                    value,
                    policy,
                    expected,
                    context,
                    contract,
                    fresh,
                    local=local,
                    attempt=attempt,
                )
            except BaseException as err:
                reason = (
                    failover_reason(err, sent=attempt.sent)
                    if not last and isinstance(err, PointTError)
                    else None
                )
                kept: str | None = None
                if reason is not None and not self._way_usable(ways[index + 1]):
                    reason, kept = None, KEPT_OTHER_WAY_DOWN
                if reason is None:
                    if not last and kept is None:
                        kept = kept_reason(err, sent=attempt.sent)
                    if stats is not None and route is not None:
                        stats.finished(
                            route,
                            failover=failover,
                            kept=kept,
                            result=_write_result(err),
                        )
                    raise
                failover = reason
                _LOGGER.debug(
                    "A change takes the other way after the first failed (%s)", reason
                )
                continue
            if stats is not None and route is not None:
                stats.finished(route, failover=failover, kept=None, result="confirmed")
            return result
        raise RuntimeError("No way for the change")  # pragma: no cover

    def _way_usable(self, way: Any) -> bool:
        """P16c: whether the other way may take a change now."""
        if way is None:
            return not self.cloud_unavailable()
        ready = getattr(way, "ready", None)
        return bool(ready()) if callable(ready) else True

    async def _async_write_way(
        self,
        path: str,
        value: str | float,
        policy: EnumWritePolicy | NumberWritePolicy,
        expected: tuple[Resource, ...],
        context: ControlContext,
        contract: str | None,
        fresh: tuple[Resource, ...] = (),
        *,
        local: Any,
        attempt: _WayAttempt,
    ) -> Resource:
        """One way of a change: ``local`` is the local way of an iCom
        access, None the cloud. Everything is read again on this way."""
        sent = False
        self.last_write_put_timed_out = False
        self.last_write_route = "local" if local is not None else "cloud"

        def on_sent() -> None:
            nonlocal sent
            sent = True
            if contract is not None:
                self.rrc_write_stats.sent(contract)

        if (locked := profile_lock(Resource(path), context)) is not None:
            # P17.6: a device profile that keeps this control (for example a
            # read-only ventilation): refused before any request, on the
            # cloud way and on the local way alike.
            raise WriteValidationError(
                f"The device profile keeps this control: {locked}"
            )
        if context.hybrid_update_required is True and path in HYBRID_CONTROL_PATHS:
            # P11.9: an XCU hybrid on a gateway that needs an update.
            raise HybridGatewayUpdateRequired(
                "The gateway needs a firmware update for the hybrid settings"
            )
        by_value = frozenset({path, *coupled_paths(path, policy)})
        read_back = policy.read_back_delays or None
        async with self._write_transaction(
            read_back=read_back,
            kind=KIND_SETTING,
            path=path,
            route="local" if local is not None else "cloud",
        ) as window:
            attempt.window = window
            now_monotonic = monotonic()
            if local is None and now_monotonic < self._cloud_backoff_until:
                raise RateLimited(self._cloud_backoff_until - now_monotonic)
            if local is None and now_monotonic < self._circuit_open_until:
                raise WriteValidationError(
                    "Gateway circuit breaker is active; writing is paused"
                )
            # X72: a reading held over a request of its own without an answer
            # is written as shown; it is read live below in any case.
            snapshot = self.write_snapshot(path)
            if local is not None:
                # Without a usable cloud the setting is shown from its local
                # reading; its limits are read live on the gateway below.
                shown = self.display_snapshot(path)
                if (
                    shown is not None
                    and shown.available
                    and shown.freshness is not Freshness.STALE
                ):
                    snapshot = shown
            if (
                snapshot is None
                or not snapshot.available
                or snapshot.freshness is Freshness.STALE
            ):
                raise WriteValidationError(
                    "Resource is unavailable or has no current metadata"
                )
            # A dialog draft and a climate setpoint may depend on other
            # resources. Recheck them under the polling/write lock and on
            # the gateway before writing, never silently change a mode.
            for before in expected:
                current = self.write_snapshot(before.path)
                if local is not None and not _snapshot_is_fresh(current):
                    # P16.2: without a usable cloud a guard is checked as it
                    # is shown (its local or last valid reading); it is read
                    # live on the gateway below in any case.
                    current = self.display_snapshot(before.path)
                if (
                    not _snapshot_is_fresh(current)
                    or current is None
                    or _guard_changed(before, current.resource, by_value)
                ):
                    raise WriteValidationError("Control changed since it was shown")
            # P11.1: the tariff optimisation of an iCom gateway is read live
            # with the guards of a mode or setpoint write of a heating circuit.
            tariff = self._tariff_guard(path, context)
            if tariff is not None:
                fresh = (*fresh, tariff)
            # S5: an RRC contract setting is checked against the controller's
            # current flags, limits and value, read in the same request as
            # the guards; a change there does not refuse the write by itself.
            reads = expected + tuple(
                item
                for item in fresh
                if all(before.path != item.path for before in expected)
            )
            # A reading read only for a rule of the write (neither the
            # setting nor a guard) may be missing on the gateway now.
            optional = frozenset(
                item.path
                for item in fresh
                if item.path != path
                and all(before.path != item.path for before in expected)
            )
            # L16: the written setting is always read live in this request,
            # so its flags, limits, options and value are the gateway's now.
            reads = with_live_target(reads, snapshot.resource)
            live: dict[str, Resource] = {}
            if reads:
                try:
                    live = await self._async_read_write_guards(reads, optional, local)
                except PointTError as err:
                    # C33: nothing was written. Like any failed read, this
                    # leaves the readings as they are until the next poll.
                    for before in reads if local is None else ():
                        self._record_capability(
                            before.path, _pointt_result(err), SnapshotSource.BATCH
                        )
                    if isinstance(err, RateLimited):
                        self._activate_rate_limit_backoff(err, monotonic())
                    if isinstance(err, AuthenticationError):
                        self._request_reauthentication()
                    raise
                changed = dict(self.data or {})
                for before in reads:
                    refreshed = live.get(before.path)
                    if refreshed is None:
                        continue
                    if refreshed != before and refreshed.path == before.path:
                        changed[before.path] = ResourceSnapshot(
                            refreshed, True, datetime.now(UTC)
                        )
                        self.resources[before.path] = refreshed
                if any(
                    _guard_changed(before, live[before.path], by_value)
                    for before in expected
                ):
                    self._publish_write_data(changed, local)
                    raise WriteValidationError("Control changed on the gateway")
                if any(live.get(before.path, before) != before for before in reads):
                    # The setting itself changed: shown at once, checked below.
                    self._publish_write_data(changed, local)
            if (
                tariff is not None
                and tariff_enabled(
                    live.get(TARIFF_ENABLE_PATH)
                    # Review 6, S1: the local access may not offer the reading;
                    # then its last known cloud value decides, so a change the
                    # cloud would refuse is not sent locally either.
                    if local is None or TARIFF_ENABLE_PATH in live
                    else tariff
                )
                # The live value counts (also On/ON); missing (404) or unknown
                # values do not lock on the cloud way, like the app. R-30: an
                # operating mode is refused here and switches the optimisation
                # off first (``tbso_control``); a setpoint only in an hour
                # whose tariff status is known, like the older apps.
                and (switches_off_first(path) or tariff_status_known(self))
            ):
                raise TariffOptimisationActive("The tariff optimisation is on")
            related: dict[str, Resource] = {}
            if (
                policy.value_check is not None
                or getattr(policy, "sentinel_confirms", None) is not None
            ):
                # A contract rule compares with the other current readings,
                # and so does the read-back rule of a command value (X71).
                related = {
                    item: current.resource
                    for item, current in (self.data or {}).items()
                    if _snapshot_is_fresh(current)
                }
                related.update(live)
            # Only an RRC controller's writes carry the RRC context, contract
            # readings and counters; every other write stays as it was.
            extra: dict[str, Any] = {}
            if context.rrc_plant:
                extra.update(context=context, on_sent=on_sent)
            elif (
                not context.room_controller_checked and policy in GENERIC_ONLY_POLICIES
            ):
                # The generic heating circuit settings wait for the check.
                extra["context"] = context
            elif context.family is not None or context.bus is not None:
                # P17.0: the policies of a device family or bus are chosen
                # with the context (without the RRC parts, which need
                # rrc_plant).
                extra["context"] = context
            if related:
                extra["related"] = related
            service = (
                self._write_service
                if local is None
                else WriteService(local, read_back_schedule=ICOM_READ_BACK_DELAYS)
            )
            try:
                if isinstance(policy, EnumWritePolicy) and isinstance(value, str):
                    result = await service.async_write_enum(
                        self.gateway.gateway_id,
                        snapshot.resource,
                        value,
                        policy,
                        current=live.get(path),
                        **extra,
                    )
                elif (
                    isinstance(policy, NumberWritePolicy)
                    and isinstance(value, int | float)
                    and not isinstance(value, bool)
                ):
                    result = await service.async_write_number(
                        self.gateway.gateway_id,
                        snapshot.resource,
                        float(value),
                        policy,
                        current=live.get(path),
                        **extra,
                    )
                else:
                    raise WriteValidationError(
                        "Control value does not match its write policy"
                    )
            except WriteValidationError, WriteBusy:
                # Refused or not started in time: nothing was sent.
                raise
            except (PointTError, asyncio.CancelledError) as err:
                if isinstance(err, asyncio.CancelledError) and not (
                    window.sent or sent
                ):
                    # Stopped before the request went out (a slow guard
                    # read at the deadline, or a shutdown): nothing changed
                    # on the gateway, so the reading stays as it is.
                    raise
                if local is not None and isinstance(err, WriteNotConfirmed):
                    local.not_confirmed()
                category = self._write_failed(path, err)
                if contract is not None and sent:
                    if isinstance(err, WriteNotConfirmed | asyncio.CancelledError):
                        requested = value

                        def shows(resource: Resource) -> bool:
                            return resource.has_value and confirms_value(
                                policy, resource.value, requested
                            )

                        self.rrc_write_stats.unconfirmed(
                            contract, path, shows, monotonic()
                        )
                    else:
                        self.rrc_write_stats.rejected(contract, category)
                # C33: only a PUT that was sent may have taken effect. Keep
                # its last value only as stale until regular polling succeeds;
                # never let reload or another write reuse it as fresh. A
                # brake, a refusal or a failed read before the PUT changes
                # nothing on the gateway and leaves the reading as it is.
                reading = err.reading if isinstance(err, RrcWriteNotConfirmed) else None
                if reading is not None and reading.path == path:
                    # A valid reading ended the wait (for example a temporary
                    # setpoint the controller ended): it is current.
                    self._publish_write_reading(reading)
                elif isinstance(err, WriteRefused):
                    # P03.3: refused with a client error; nothing was applied
                    # and the reading stays current.
                    pass
                elif isinstance(
                    err, (WriteNotConfirmed, WriteRejected, asyncio.CancelledError)
                ):
                    updated = dict(self.data or {})
                    updated[path] = replace(
                        updated[path],
                        available=False,
                        freshness=Freshness.STALE,
                        last_attempt=datetime.now(UTC),
                        source=SnapshotSource.WRITE,
                        last_error_category=category,
                        ended=True,
                    )
                    if window.sent or sent:
                        # I194: the last reading stays shown, awaiting
                        # confirmation, and the setting is read again soon.
                        self.confirmation_reads.start(
                            path, policy, value, notify=contract is None
                        )
                    self._publish_write_data(updated, local)
                    if window.sent or sent:
                        # X66: a sent change may still take effect late (an
                        # RRC controller often does, any gateway may answer
                        # with a server error): its reading comes with the
                        # next cycle at the latest, not with its group's.
                        self._read_soon_after_write(path)
                raise

            confirmed_at = datetime.now(UTC)
            confirmed = result.resource
            if local is not None:
                local.confirmed()
            # P11.6: a change of several writes stops after a timed-out one.
            self.last_write_put_timed_out = bool(
                getattr(result, "put_timed_out", False)
            )
            snapshots = dict(self.data or {})
            snapshots[path] = ResourceSnapshot(
                resource=confirmed,
                available=True,
                last_success=confirmed_at,
                last_attempt=confirmed_at,
                source=SnapshotSource.WRITE,
            )
            self.resources[path] = confirmed
            self._negative_until.pop(path, None)
            self._record_capability(path, "success", SnapshotSource.WRITE)
            self.confirmation_reads.end(path)
            if contract is not None and sent:
                self.rrc_write_stats.confirmed(contract, path)
                self._follow_up_zone_write(path)
            elif is_program_switch(path):
                # R-07: the name again with the program a switch made active,
                # once; a second reading of an earlier change stays planned.
                self._follow_up_reads(
                    (
                        *after_write_paths(path),
                        *self._program_after_switch(path, confirmed, snapshot.resource),
                    )
                )
            elif after := after_write_paths(path):
                # P03.4/P03.6: the readings that follow this change, once.
                self._follow_up_after_write(path, confirmed.value, after)
            elif confirmed.value != snapshot.resource.value:
                # A new mode may change whether its targets are used: read
                # them once soon, instead of locking them until their group.
                self._follow_up_reads(_mode_target_paths(path))
            self._read_circuit_soon(path)
            self._read_radio_device_soon(path)
            if self.local_selection is not None:
                # Local readings of this circuit from before the confirmation
                # must not override it; read them again soon. The write is
                # confirmed already: nothing here may turn it into a failure.
                try:
                    self.local_selection.note_confirmed_write(path, snapshots[path])
                    self.local_selection.request_refresh(path)
                except Exception:
                    _LOGGER.debug(
                        "Local refresh after a confirmed write failed", exc_info=True
                    )
            if local is not None and path in self._local_controls:
                # P16c.3: the confirmed value is what the controls show now.
                self._local_controls[path] = snapshots[path]
            self._publish_write_data(snapshots, local)
            if (mode_path := _manual_setpoint_mode_path(path)) is not None:
                self._queue_manual_setpoint_recovery(mode_path, snapshots)
            # P09.6, P09.9: a notice after some confirmed hot water changes.
            dhw_notice_after_write(self, path, value, confirmed)
            return confirmed

    @callback
    def _publish_write_data(
        self, data: dict[str, ResourceSnapshot], local: object
    ) -> None:
        """Publish the readings of a write.

        P16.2: a write through the local access says nothing about the cloud.
        A failed cloud cycle then stays failed until a cloud cycle answers, so
        the next change takes the local way too and nothing shows the cloud as
        back.
        """
        if local is None:
            self.async_set_updated_data(data)
            return
        self._keep_cloud_state = True
        try:
            self.async_set_updated_data(data)
        finally:
            self._keep_cloud_state = False

    def _publish_write_reading(self, resource: Resource) -> None:
        """Publish a current reading that a write transaction received."""
        received_at = datetime.now(UTC)
        snapshots = dict(self.data or {})
        snapshots[resource.path] = ResourceSnapshot(
            resource=resource,
            available=True,
            last_success=received_at,
            last_attempt=received_at,
            source=SnapshotSource.WRITE,
        )
        self.resources[resource.path] = resource
        self._negative_until.pop(resource.path, None)
        self._record_capability(resource.path, "success", SnapshotSource.WRITE)
        self.confirmation_reads.end(resource.path)
        self.async_set_updated_data(snapshots)

    def _read_soon_after_write(self, path: str) -> None:
        """ZONE-03, X66: read a path that a sent but unconfirmed write
        concerns with the next regular cycle (at most a minute later) rather
        than with its group, which may be due only in five or ten minutes;
        until then its control is unavailable. Nothing is written again."""
        if path in self.resources:
            self._urgent_reads.add(path)
            self._follow_up_pending.add(path)

    def awaiting(self, path: str) -> bool:
        """I194: whether a sent change of ``path`` awaits confirmation."""
        return self.write_confirmations.awaiting(path)

    def awaiting_snapshot(self, path: str) -> ResourceSnapshot | None:
        """I194: the last reading of a setting whose sent change awaits
        confirmation, as its control and its reading show it (within its
        validity limit); None otherwise. The stored reading stays not
        current (C33): a climate entity, the guards of other controls and a
        reload never take it as current, and a change reads it live."""
        snapshot = (self.data or {}).get(path)
        if (
            snapshot is None
            or snapshot.available
            or not snapshot.ended
            or not self.awaiting(path)
        ):
            return None
        shown = replace(snapshot, available=True, freshness=Freshness.FRESH)
        return None if self._expired(shown, dt_util.utcnow()) else shown

    def read_confirmation_soon(self, path: str) -> None:
        """I194: read the setting of an unconfirmed change now, alone,
        through the urgent reads of a regular cycle (its failure fails no
        cycle, like every follow-up read)."""
        if path in self.resources and not self.hass.is_stopping:
            self._urgent_reads.add(path)
            self._follow_up_pending.add(path)
            self._request_switch_read()

    def _read_radio_device_soon(self, path: str) -> None:
        """#131: a confirmed change of a radio device reads the readings of
        that device read in turn once soon, outside its turn (like the other
        follow-up reads, about five seconds later)."""
        device = device_of(path)
        if device is not None:
            self._follow_up_reads(self._radio_round().paths(device))

    def _follow_up_zone_write(self, path: str) -> None:
        """T2: a confirmed RRC write of a zone changes readings the
        controller derives from it (active setpoint, status, next switch
        point, zone list); read them once about five seconds later instead
        of with the next cycle. Each write of a series moves the one timer;
        the read goes through the urgent reads of a regular cycle, so the
        lock, the backoff, the breaker and the pauses apply."""
        self._follow_up_reads(follow_up_paths(path))

    def _follow_up_after_write(
        self, path: str, value: object, candidates: tuple[str, ...]
    ) -> None:
        """P03.4/P03.6: read the readings that follow a confirmed change once
        about five seconds later; after a mode change with a variable tariff
        in use, once more about ten seconds after they came in."""
        paths = tuple(item for item in candidates if self._follow_up_known(item))
        self._second_pass = (
            SecondPass(paths, status_path=second_pass_status_path(path))
            if paths and second_pass_candidate(path, value)
            else None
        )
        self._follow_up_reads(paths)

    def _check_second_pass(
        self, attempted: set[str], snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """P03.6: after the cycle that read the first follow-up, read the same
        readings once more about ten seconds later (``SECOND_PASS_DELAY``) if
        the tariff asks for it."""
        second = self._second_pass
        if second is None or not second.armed or attempted.isdisjoint(second.paths):
            return
        self._second_pass = None
        readings = {
            path: snapshot.resource
            for path in (TARIFF_ID_PATH, second.status_path)
            if (snapshot := snapshots.get(path)) is not None and snapshot.available
        }
        if second_pass_due(readings, second.status_path):
            self._follow_up_reads(second.paths, delay=SECOND_PASS_DELAY)

    def _follow_up_reads(
        self, candidates: Iterable[str], *, delay: float = FOLLOW_UP_DELAY
    ) -> None:
        """Read these discovered paths once about five seconds (``delay``)
        from now, through the urgent reads of a regular cycle
        (``_follow_up_zone_write``)."""
        paths = [item for item in candidates if self._follow_up_known(item)]
        if not paths or self.hass.is_stopping:
            return
        self._zone_follow_up.update(paths)
        self._cancel_zone_follow_up()
        self._zone_follow_up_unsub = async_call_later(
            self.hass, delay, self._zone_follow_up_due
        )

    @callback
    def _zone_follow_up_due(self, _now: datetime) -> None:
        self._zone_follow_up_unsub = None
        if self._second_pass is not None:
            self._second_pass.armed = True
        due = {path for path in self._zone_follow_up if self._follow_up_known(path)}
        self._urgent_reads.update(due)
        self._follow_up_pending.update(due)
        self._zone_follow_up.clear()
        self._request_switch_read()

    def _follow_up_known(self, path: str) -> bool:
        """A discovered path, or (R-07) a program a switch made active."""
        return path in self.resources or path in self._programs_after_switch.values()

    def _program_after_switch(
        self, path: str, confirmed: Resource, before: Resource
    ) -> tuple[str, ...]:
        """R-07: the hot water program a confirmed switch of a CAN system made
        active (``program_after_switch``), read once with the switch's
        follow-up instead of only at the next discovery. One no discovery
        read yet is read with the programs' group from then on until it
        answers (``_programs_to_find``), never twice in a cycle; a "not
        found" does not pause it for a day. The next discovery reads it as
        well."""
        context = self.control_context()
        if not context.icom or context.bus != BUS_CAN:
            return ()
        program = program_after_switch(path, confirmed, before)
        if program is None:
            return ()
        # A program named before for this circuit is no longer looked for.
        if (earlier := self._programs_after_switch.pop(path, None)) is not None:
            self._urgent_reads.discard(earlier)
            self._follow_up_pending.discard(earlier)
        if program not in self.resources:
            self._programs_after_switch[path] = program
        # A refusal from before the switch no longer holds.
        self._negative_until.pop(program, None)
        return (program,)

    def _programs_to_find(self) -> tuple[str, ...]:
        """R-07: the programs a switch made active that are not read yet; one
        a discovery or a reading found meanwhile is no longer looked for."""
        self._programs_after_switch = {
            path: program
            for path, program in self._programs_after_switch.items()
            if program not in self.resources
        }
        return tuple(self._programs_after_switch.values())

    @callback
    def _cancel_zone_follow_up(self) -> None:
        if self._zone_follow_up_unsub is not None:
            self._zone_follow_up_unsub()
            self._zone_follow_up_unsub = None

    async def async_select_rrc_program(self, path: str, program: int) -> None:
        # ZONE-13: the send is counted, a later reading may confirm it.
        await self.async_run_rrc_operation(
            path,
            lambda: self._rrc_program_service.select(
                self.gateway.gateway_id,
                path,
                program,
                on_sent=lambda: self.note_rrc_write_sent(path),
            ),
            late_check=selection_shows(path, program),
        )

    async def async_edit_rrc_program(
        self, expected: Resource, index: int, minute: int, temperature: float
    ) -> None:
        if WEEK.fullmatch(expected.path) is None:
            raise WriteValidationError("Unsupported RRC schedule path")
        await self.async_run_rrc_operation(
            expected.path,
            lambda: self._rrc_program_service.edit(
                self.gateway.gateway_id,
                expected,
                index,
                minute,
                temperature,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            ),
            late_check=edit_shows(expected, index, minute, temperature),
        )

    async def async_write_rrc_day(
        self, expected: Resource, day: str, points: list[tuple[int, float]]
    ) -> None:
        """TP-17: write one day of an RRC program with a point added or
        deleted; see ``rrc_programs.RrcProgramService.write_day``."""
        schedule = parse_schedule(expected)
        if WEEK.fullmatch(expected.path) is None or schedule is None:
            raise WriteValidationError("Unsupported RRC schedule path")
        desired = projection(day_body(schedule, day, points))
        await self.async_run_rrc_operation(
            expected.path,
            lambda: self._rrc_program_service.write_day(
                self.gateway.gateway_id,
                expected,
                day,
                points,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            ),
            late_check=day_shows(expected.path, day, desired),
        )

    async def async_write_rrc_week(
        self, expected: Resource, points: tuple[RrcSwitchPoint, ...]
    ) -> None:
        """P07.3: write the whole week of an RRC heating program once (a day
        copied to other days); see ``RrcProgramService.write_week``."""
        schedule = parse_schedule(expected)
        if WEEK.fullmatch(expected.path) is None or schedule is None:
            raise WriteValidationError("Unsupported RRC schedule path")
        desired = projection(week_body(schedule, points))
        await self.async_run_rrc_operation(
            expected.path,
            lambda: self._rrc_program_service.write_week(
                self.gateway.gateway_id,
                expected,
                points,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            ),
            late_check=rrc_week_shows(expected.path, desired),
        )

    async def async_write_rrc_dhw_program(
        self, expected: Resource, points: tuple[SwitchPoint, ...]
    ) -> None:
        """TP-19: write the hot water week of an RRC controller once; with a
        heat pump alone, Eco and Eco+ count as offered levels (P07.1)."""
        service = RrcDhwProgramService(
            self.app_client,
            sleep=self._rrc_program_service.sleep,
            delays=self._rrc_program_service.delays,
        )
        heat_pump = self.rrc_heat_source_is_heat_pump()
        await self.async_run_rrc_operation(
            expected.path,
            lambda: service.write(
                self.gateway.gateway_id,
                expected,
                points,
                heat_pump=heat_pump,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            ),
            late_check=week_shows(expected.path, points),
        )

    async def async_reset_rrc_dhw_program(self, expected: Resource) -> bool:
        """P07.4: reset the hot water week of an RRC controller to its default
        program once; True when the week changed, False when it stayed as it
        was (probably the default already). See ``RrcDhwProgramService.reset``.
        """
        service = RrcDhwProgramService(
            self.app_client,
            sleep=self._rrc_program_service.sleep,
            delays=self._rrc_program_service.delays,
        )
        changed: list[bool] = []

        async def operation() -> tuple[Resource, ...]:
            readings, was_changed = await service.reset(
                self.gateway.gateway_id,
                expected,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            )
            changed.append(was_changed)
            return readings

        await self.async_run_rrc_operation(
            expected.path, operation, late_check=reset_shows(expected)
        )
        return not changed or changed[0]

    def rrc_program_admin_issue(self) -> str | None:
        """P07.6 (U-14): why programs cannot be created, renamed, copied or
        deleted now, as a value-free token, or ``None``: a fresh, valid
        program list and every listed name reported as writable."""
        from .rrc_program_admin import NAME_PATH, management_issue

        snapshots = self.data or {}
        programs = snapshots.get(PROGRAM_LIST)
        names: dict[int, Resource | None] = {}
        for path, snapshot in snapshots.items():
            match = NAME_PATH.fullmatch(path)
            if (
                match is not None
                and snapshot.available
                and snapshot.freshness is Freshness.FRESH
            ):
                names[int(match[1])] = snapshot.resource
        fresh = (
            programs is not None
            and programs.available
            and programs.freshness is Freshness.FRESH
        )
        return management_issue(
            programs.resource if fresh and programs is not None else None, names
        )

    def _rrc_program_admin(self) -> RrcProgramAdminService:
        if self.rrc_program_admin_issue() is not None:
            raise WriteValidationError("Programs are not managed on this controller")
        return RrcProgramAdminService(
            self.app_client,
            self.rrc_struct_writes,
            sleep=self._rrc_program_service.sleep,
            delays=self._rrc_program_service.delays,
        )

    async def async_create_rrc_program(self, name: ProgramName) -> int:
        """P07.6: create a program once; its new ID. A search follows, so
        that its week and name are read."""
        service = self._rrc_program_admin()
        created: list[int] = []
        sent = self._rrc_program_command()

        async def operation() -> tuple[Resource, ...]:
            readings, identifier = await service.create(
                self.gateway.gateway_id, name, on_sent=sent.note
            )
            created.append(identifier)
            return readings

        try:
            await self.async_run_rrc_operation(
                PROGRAM_LIST, operation, require_snapshot=False
            )
        finally:
            sent.done()
        return created[0]

    async def async_copy_rrc_program(self, source: Resource, name: ProgramName) -> int:
        """P07.6: create a program with the week of ``source``; its new ID."""
        service = self._rrc_program_admin()
        created: list[int] = []
        sent = self._rrc_program_command()

        async def operation() -> tuple[Resource, ...]:
            readings, identifier = await service.copy(
                self.gateway.gateway_id, source, name, on_sent=sent.note
            )
            created.append(identifier)
            return readings

        try:
            # Two writes, each with its read-back: the creation and the week.
            await self.async_run_rrc_operation(
                PROGRAM_LIST, operation, require_snapshot=False, steps=2
            )
        finally:
            sent.done()
        return created[0]

    async def async_rename_rrc_program(
        self, identifier: int, shown: str | None, name: ProgramName
    ) -> None:
        """P07.6: write a program's name once and read it back."""
        from .rrc_program_admin import name_of, name_path

        service = self._rrc_program_admin()
        path = name_path(identifier)
        programs = (self.data or {}).get(PROGRAM_LIST)
        # A name in the list comes first in the selects: read it back too.
        read_list = programs is not None and identifier in rrc_program_names(
            programs.resource
        )
        await self.async_run_rrc_operation(
            path,
            lambda: service.rename(
                self.gateway.gateway_id,
                identifier,
                shown,
                name,
                on_sent=lambda: self.note_rrc_write_sent(path),
                read_list=read_list,
                on_list_error=self._cloud_refusal,
            ),
            late_check=lambda resource: name_of(resource, identifier) == name.text,
        )

    async def async_delete_rrc_program(
        self, identifier: int, *, last_confirmed: bool = False
    ) -> None:
        """P07.6: delete a program once; the zones are not written. S-17:
        the only program only with ``last_confirmed``."""
        service = self._rrc_program_admin()

        def gone(resource: Resource) -> bool:
            listed = listed_ids(resource)
            return (
                resource.path == PROGRAM_LIST
                and listed is not None
                and identifier not in listed
            )

        sent = self._rrc_program_command()
        try:
            await self.async_run_rrc_operation(
                PROGRAM_LIST,
                lambda: service.delete(
                    self.gateway.gateway_id,
                    identifier,
                    last_confirmed=last_confirmed,
                    on_sent=sent.note,
                ),
                require_snapshot=False,
                late_check=gone,
            )
        finally:
            sent.done()

    def _rrc_program_command(self) -> _ProgramCommand:
        """P07.6: the record of one program command (create, copy, delete):
        whether its request went out, and the search that follows it."""
        return _ProgramCommand(self)

    def _rrc_programs_changed(self) -> None:
        """A program may have been created or deleted: search again, so that
        a new week and name are read (``catalog_paths`` names them only to a
        search). A search running now may have read the list before the
        change, and none starts during a pause: the search is then asked for
        again once it is possible (``_request_program_search``), at most
        once for any number of changes."""
        self._program_search_wanted = True
        self._request_program_search()

    def _request_program_search(self) -> None:
        """Plan the search a program change still waits for, once one can
        run: not during a pause or while the cloud does not answer (asked
        again with each cycle), and not while a discovery runs or one is due
        now, which reads the programs too. A discovery due only later (after
        a failed start or firmware discovery) does not hold it back. After a
        failed search it waits like the discovery recovery (5 min, 15 min,
        1 h …)."""
        if not self._program_search_wanted or self.rescan_state() in (
            "paused",
            "unavailable",
        ):
            return
        now = monotonic()
        if (
            self._program_search_retry_at is not None
            and now < self._program_search_retry_at
        ):
            return
        if (
            self._rescan_due is not None
            or self.rescan_result == "running"
            or any(
                due is not None and due <= now
                for due in (self.firmware.due, self._reconcile_due)
            )
        ):
            return
        self._rescan_due = now
        self.rescan_result = "planned"

    async def async_write_program_name(self, expected: Resource, text: str) -> None:
        """TP-05: write the name of a weekly program (P06.8: or of a
        circuit) once, read it back."""
        if not is_writable_name_path(expected.path):
            raise WriteValidationError("Unsupported program name path")
        service = ProgramNameService(
            self.app_client,
            sleep=self._switch_program_service.sleep,
            delays=self.write_read_back_delays(),
        )
        await self.async_run_rrc_operation(
            expected.path,
            lambda: service.write(
                self.gateway.gateway_id,
                expected,
                text,
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
            ),
            late_check=name_shows(expected.path, text),
        )

    async def async_write_switch_program_mode(
        self, expected: Resource, target: str
    ) -> None:
        """P06.6: change the program type of a heating circuit once and
        publish the confirmed type and the programs A and B read after it;
        see ``SwitchProgramService.async_write_mode``."""
        if _PROGRAM_MODE_PATH.fullmatch(expected.path) is None:
            raise WriteValidationError("Unsupported program type path")
        service = self._switch_program_service
        await self.async_run_rrc_operation(
            expected.path,
            lambda: service.async_write_mode(
                self.gateway.gateway_id,
                expected,
                target,
                delays=self.write_read_back_delays(),
                on_sent=lambda: self.note_rrc_write_sent(expected.path),
                on_list_error=self._cloud_refusal,
            ),
            late_check=lambda resource: (
                resource.path == expected.path
                and resource.has_value
                and resource.value == target
            ),
        )

    async def async_run_rrc_operation(
        self,
        path: str,
        operation: Callable[[], Awaitable[tuple[Resource, ...]]],
        *,
        require_snapshot: bool = True,
        late_check: Callable[[Resource], bool] | None = None,
        steps: int = 1,
    ) -> None:
        """Serialize an RRC write with polling and keep the cloud backoff.

        ``operation`` sends at most one write per step and returns the
        confirmed readings, which are published; see ``rrc_write.RrcStructWrite``.
        ``path`` is the resource the write concerns. It needs a fresh reading
        unless ``require_snapshot`` is false (a creation such as a new event,
        whose list may be empty or not read yet). After an unconfirmed write,
        ``late_check`` tells whether a later regular reading of ``path``
        shows it (CT-C07). The counters (S12) count for the path's contract.
        ``steps``: the writes with their own read-back that ``operation``
        sends one after the other (D25: the deadline covers each of them).
        """
        context = self.control_context()
        contract = self._rrc_write_contract(path, context) or CORE_CONTRACT
        try:
            await self._async_run_rrc_operation(
                path, operation, require_snapshot, late_check, contract, steps
            )
        except WriteValidationError as err:
            self.rrc_write_stats.rejected(contract, _rejection_token(err))
            raise

    async def _async_rrc_operation(
        self, path: str, operation: Callable[[], Awaitable[tuple[Resource, ...]]]
    ) -> None:
        """The former name of ``async_run_rrc_operation``."""
        await self.async_run_rrc_operation(path, operation)

    async def _async_run_rrc_operation(
        self,
        path: str,
        operation: Callable[[], Awaitable[tuple[Resource, ...]]],
        require_snapshot: bool,
        late_check: Callable[[Resource], bool] | None,
        contract: str,
        steps: int = 1,
    ) -> None:
        sent_before = self.rrc_write_stats.sent_count(contract)
        async with self._write_transaction(
            steps=steps, kind=KIND_OPERATION, path=path
        ) as window:
            now = monotonic()
            if now < self._cloud_backoff_until:
                raise RateLimited(self._cloud_backoff_until - now)
            snapshot = (self.data or {}).get(path)
            if now < self._circuit_open_until or (
                require_snapshot
                and (
                    snapshot is None
                    or not snapshot.available
                    or snapshot.freshness is not Freshness.FRESH
                )
            ):
                raise WriteValidationError("RRC resource is unavailable")
            try:
                confirmed = await operation()
            except WriteValidationError, WriteBusy:
                # C33: a refused preflight, such as a program no longer
                # offered, sends nothing and leaves the reading as it is; so
                # does a write that could not start in time (D25).
                raise
            except (PointTError, asyncio.CancelledError) as err:
                if isinstance(err, asyncio.CancelledError) and not (
                    window.sent
                    or self.rrc_write_stats.sent_count(contract) > sent_before
                ):
                    # Stopped before the request went out; nothing was
                    # sent, nothing is unconfirmed, the reading stays.
                    raise
                # C32: a read-back ended by a rate limit or a refused sign-in
                # leaves the step unconfirmed (also inside a partly done
                # copy); its cause still pauses the cloud or asks to sign in.
                self._cloud_refusal(_write_cause(err))
                self._record_capability(
                    path,
                    "rrc_write_unconfirmed"
                    if isinstance(err, asyncio.CancelledError)
                    else _pointt_result(err),
                    SnapshotSource.WRITE,
                )
                unresolved = isinstance(err, WriteNotConfirmed | asyncio.CancelledError)
                if unresolved:
                    self.rrc_write_stats.unconfirmed(
                        contract, path, late_check, monotonic()
                    )
                # C33 (SYSTEM-11): only a write whose outcome is unknown ends
                # the reading. A failed preflight read sent nothing, and a
                # refusal (4xx, 429, sign-in) changed nothing; the reading
                # stays as it is.
                if snapshot is not None and unresolved:
                    updated = dict(self.data or {})
                    updated[path] = replace(
                        snapshot,
                        available=False,
                        freshness=Freshness.STALE,
                        last_error_category="rrc_write_unconfirmed",
                        ended=True,
                    )
                    self.async_set_updated_data(updated)
                    self._read_soon_after_write(path)
                raise
            updated = dict(self.data or {})
            received_at = datetime.now(UTC)
            for resource in confirmed:
                self.resources[resource.path] = resource
                updated[resource.path] = ResourceSnapshot(
                    resource=resource,
                    available=True,
                    last_success=received_at,
                    last_attempt=received_at,
                    source=SnapshotSource.WRITE,
                )
                self._negative_until.pop(resource.path, None)
                self._record_capability(resource.path, "success", SnapshotSource.WRITE)
            if self.rrc_write_stats.sent_count(contract) > sent_before:
                # Counted only for a write that went out (``note_rrc_write_sent``).
                self.rrc_write_stats.confirmed(contract, path)
                self._follow_up_zone_write(path)
            self.async_set_updated_data(updated)

    async def async_create_holiday(self, values: HolidayWriteValues) -> Resource:
        """Create one holiday and publish its confirmed list read-back."""
        return await self._async_write_holiday("create", None, values)

    async def async_update_holiday(
        self,
        holiday_id: int,
        values: HolidayWriteValues,
        *,
        expected: HolidayWriteValues | None = None,
    ) -> Resource:
        """Update one holiday and publish its confirmed list read-back."""
        return await self._async_write_holiday(
            "update", holiday_id, values, expected=expected
        )

    async def async_delete_holiday(
        self, holiday_id: int, *, expected: HolidayWriteValues | None = None
    ) -> Resource:
        """Delete one holiday and publish its confirmed list read-back."""
        return await self._async_write_holiday(
            "delete", holiday_id, None, expected=expected
        )

    async def _async_write_holiday(
        self,
        operation: str,
        holiday_id: int | None,
        values: HolidayWriteValues | None,
        *,
        expected: HolidayWriteValues | None = None,
    ) -> Resource:
        """Run one capability-gated holiday mutation and confirm it."""
        source = values or expected
        icom = source is not None and source.source_path != HOLIDAY_CREATE_PATH
        async with self._write_transaction(
            HOLIDAY_WRITE_DEADLINE,
            steps=ICOM_HOLIDAY_WRITE_STEPS if icom else HOLIDAY_WRITE_STEPS,
            kind=KIND_HOLIDAY,
            path=source.source_path
            if icom and source is not None
            else HOLIDAY_CREATE_PATH,
        ) as window:
            now_monotonic = monotonic()
            if now_monotonic < self._cloud_backoff_until:
                raise RateLimited(self._cloud_backoff_until - now_monotonic)
            if now_monotonic < self._circuit_open_until:
                raise WriteValidationError(
                    "Gateway circuit breaker is active; writing is paused"
                )
            snapshots = self.data or {}
            if source is not None and source.source_path != HOLIDAY_CREATE_PATH:
                if not is_icom_slot(source.source_path) or (
                    holiday_id is not None
                    and str(holiday_id) != source.source_path.rsplit("hm", 1)[-1]
                ):
                    raise WriteValidationError(
                        "Legacy holiday source does not match its identifier"
                    )
                return await self._async_write_icom_holiday(
                    operation, source.source_path, values, expected
                )
            for path in (HOLIDAY_LIST_PATH, HOLIDAY_CONFIGURATION_PATH):
                snapshot = snapshots.get(path)
                if (
                    snapshot is None
                    or not snapshot.available
                    or snapshot.freshness is Freshness.STALE
                ):
                    raise WriteValidationError(
                        "Holiday resources are unavailable or not current"
                    )
            resources = holiday_resources_from_snapshots(snapshots)
            if parse_holiday_write_configuration(resources) is None:
                raise WriteValidationError(
                    "The gateway does not advertise a complete holiday calendar schema"
                )

            try:
                if operation == "create" and values is not None:
                    confirmed = await self._holiday_write_service.async_create(
                        self.gateway.gateway_id,
                        resources,
                        values,
                        fallback_timezone=dt_util.get_default_time_zone(),
                    )
                elif (
                    operation == "update"
                    and holiday_id is not None
                    and values is not None
                ):
                    confirmed = await self._holiday_write_service.async_update(
                        self.gateway.gateway_id,
                        resources,
                        holiday_id,
                        values,
                        fallback_timezone=dt_util.get_default_time_zone(),
                        expected=expected,
                    )
                elif operation == "delete" and holiday_id is not None:
                    confirmed = await self._holiday_write_service.async_delete(
                        self.gateway.gateway_id,
                        resources,
                        holiday_id,
                        fallback_timezone=dt_util.get_default_time_zone(),
                        expected=expected,
                    )
                else:
                    raise WriteValidationError("Invalid holiday write request")
            except RateLimited as err:
                self._record_capability(
                    HOLIDAY_LIST_PATH, "rate_limited", SnapshotSource.WRITE
                )
                self._activate_rate_limit_backoff(err, monotonic())
                raise
            except AuthenticationError:
                self._record_capability(
                    HOLIDAY_LIST_PATH,
                    "authentication_error",
                    SnapshotSource.WRITE,
                )
                self._request_reauthentication()
                raise
            except (HolidayWriteNotConfirmed, HolidayAlreadyExists) as err:
                if err.resource is not None:
                    await self._async_publish_holiday_readback(err.resource)
                if isinstance(err, HolidayWriteNotConfirmed):
                    self._record_capability(
                        HOLIDAY_LIST_PATH, "write_not_confirmed", SnapshotSource.WRITE
                    )
                raise
            except WriteValidationError, WriteBusy:
                raise
            except PointTError as err:
                self._record_capability(
                    HOLIDAY_LIST_PATH, _pointt_result(err), SnapshotSource.WRITE
                )
                raise
            except asyncio.CancelledError:
                if not window.sent:
                    raise  # Stopped before the request went out
                # D25: stopped at the deadline (or on shutdown); the request
                # may have been sent. Read the list with the next cycle.
                self._record_capability(
                    HOLIDAY_LIST_PATH, "write_not_confirmed", SnapshotSource.WRITE
                )
                self._read_soon_after_write(HOLIDAY_LIST_PATH)
                raise

            await self._async_publish_holiday_readback(confirmed)
            self._record_capability(HOLIDAY_LIST_PATH, "success", SnapshotSource.WRITE)
            return confirmed

    async def _async_write_icom_holiday(
        self,
        operation: str,
        source_path: str,
        values: HolidayWriteValues | None,
        expected: HolidayWriteValues | None,
    ) -> Resource:
        """Publish partial read-back under the existing gateway transaction lock."""
        service = self._icom_holiday_write_service
        path = f"{source_path}/startStop"
        resources = holiday_resources_from_snapshots(self.data or {})
        delete_missing = self.icom_delete_missing(source_path)
        try:
            return await service.async_write(
                self.gateway.gateway_id,
                resources,
                operation,
                source_path,
                values,
                expected,
                today=self.holiday_today(),
                delete_missing=delete_missing,
                stored_marker=await self._async_icom_holiday_marker()
                if operation == "delete" and delete_missing
                else None,
            )
        except RateLimited as err:
            self._activate_rate_limit_backoff(err, monotonic())
            self._record_capability(path, "rate_limited", SnapshotSource.WRITE)
            raise
        except AuthenticationError:
            self._request_reauthentication()
            self._record_capability(path, "authentication_error", SnapshotSource.WRITE)
            raise
        except WriteBusy:
            raise
        except PointTError as err:
            cause = err.__cause__
            if isinstance(err, HolidayCircuitsNotConfirmed):
                # The circuits after the dates met a rate limit or an
                # expired sign-in: handled as such, reported as open circuits.
                if isinstance(cause, RateLimited):
                    self._activate_rate_limit_backoff(cause, monotonic())
                elif isinstance(cause, AuthenticationError):
                    self._request_reauthentication()
            self._record_capability(path, _pointt_result(err), SnapshotSource.WRITE)
            raise
        finally:
            updated = dict(self.data or {})
            received_at = datetime.now(UTC)
            for invalidated in service.invalidated:
                if previous := updated.get(invalidated):
                    updated[invalidated] = replace(
                        previous,
                        available=False,
                        freshness=Freshness.STALE,
                        last_error_category="holiday_write_unconfirmed",
                        ended=True,
                    )
            for confirmed_path, resource in service.confirmed.items():
                updated[confirmed_path] = ResourceSnapshot(
                    resource=resource,
                    available=True,
                    last_success=received_at,
                    last_attempt=received_at,
                    source=SnapshotSource.WRITE,
                )
                self.resources[confirmed_path] = resource
                self._negative_until.pop(confirmed_path, None)
            self.async_set_updated_data(updated)

    def icom_delete_missing(self, slot: str) -> bool:
        """Whether an iCom gateway has no delete resource for a holiday slot:
        it answered HTTP 403 or 404 for it when it was discovered."""
        return self._icom_holidays and self._missing_reason(f"{slot}/delete") in (
            "http_403",
            "http_404",
        )

    async def _async_icom_holiday_marker(self) -> str | None:
        """The kept empty value of a free slot, read from its file once."""
        if not self._icom_marker_loaded:
            try:
                self._icom_marker = await async_load_icom_holiday_marker(
                    self._icom_marker_store()
                )
            except Exception as err:  # an optional help for a full calendar
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "The empty value of a free holiday slot could not be read",
                    error=err,
                )
                return None
            self._icom_marker_loaded = True
        return self._icom_marker

    def _icom_marker_store(self) -> Store[dict[str, Any]]:
        return icom_holiday_marker_store(
            self.hass, self._config_entry.entry_id, self.gateway.gateway_id
        )

    async def _async_note_icom_holiday_marker(
        self, snapshots: Mapping[str, ResourceSnapshot]
    ) -> None:
        """Keep the empty value of a free slot for a full calendar.

        Only on an iCom gateway whose slots have no delete resource, and only
        when the dates of a slot were read anew: the readings of the cycle
        are compared, nothing is requested. The file is written only when
        the value changes.
        """
        if not self._icom_holidays:
            return
        if self._icom_marker_paths is None:
            self._icom_marker_paths = tuple(
                f"{slot}/startStop"
                for slot in icom_slots(self.resources)
                if self.icom_delete_missing(slot)
            )
        for path in self._icom_marker_paths:
            snapshot = snapshots.get(path)
            if not _snapshot_is_fresh(snapshot) or snapshot is None:
                continue
            resource = snapshot.resource
            if self._icom_marker_seen.get(path) == resource:
                continue
            self._icom_marker_seen[path] = resource
            if icom_empty(resource):
                await self._async_keep_icom_holiday_marker(str(resource.value))

    async def _async_keep_icom_holiday_marker(self, marker: str) -> None:
        """Write one of the known empty values when it is new (``icom_empty``)."""
        if marker == await self._async_icom_holiday_marker():
            return
        try:
            await self._icom_marker_store().async_save({"marker": marker})
        except Exception as err:  # an optional help for a full calendar
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The empty value of a free holiday slot could not be saved",
                error=err,
            )
            # Tried again with the next reading of a free slot.
            self._icom_marker_seen.clear()
            return
        self._icom_marker = marker

    def icom_holiday_write_diagnostics(self) -> dict[str, object]:
        """The ways of the holiday changes of an iCom gateway, without values
        (only asked for the diagnostics of an iCom gateway)."""
        service = self._icom_holiday_write_service
        return {
            "slots_without_delete": sum(
                self.icom_delete_missing(slot) for slot in icom_slots(self.resources)
            ),
            **service.diagnostics(),
            "empty_value_known": self._icom_marker is not None
            or service.empty_value is not None,
        }

    async def _async_publish_holiday_readback(self, resource: Resource) -> None:
        """Expose the actual list, independently of whether a write matched it."""
        received_at = datetime.now(UTC)
        updated = dict(self.data or {})
        updated[HOLIDAY_LIST_PATH] = ResourceSnapshot(
            resource=resource,
            available=True,
            last_success=received_at,
            last_attempt=received_at,
            source=SnapshotSource.WRITE,
        )
        self.resources[HOLIDAY_LIST_PATH] = resource
        self._negative_until.pop(HOLIDAY_LIST_PATH, None)
        await self._async_prepare_holiday_timezones()
        self.async_set_updated_data(updated)

    def switch_program_readings(self) -> dict[str, Resource]:
        """Z2: the discovered resources with their current readings, for the
        level rules of a program change; P17.6: with the write context."""
        readings = ProgramReadings(self.resources, self.control_context())
        readings.update(
            (path, snapshot.resource)
            for path, snapshot in (self.data or {}).items()
            if _snapshot_is_fresh(snapshot)
        )
        return readings

    def switch_program_mode(self, path: str) -> Resource | None:
        """Z2: the current program type of a heating circuit program, if read."""
        mode_path = program_mode_path(path)
        if mode_path is None:
            return None
        snapshot = (self.data or {}).get(mode_path)
        if snapshot is None or not _snapshot_is_fresh(snapshot):
            return None
        return snapshot.resource

    async def async_write_switch_program(
        self, expected: Resource, points: tuple[SwitchPoint, ...]
    ) -> Resource:
        """Z2: write one weekly switch program as shown and publish its
        confirmed read-back; see ``switch_program_service``."""
        if not is_switch_program_path(expected.path):
            raise WriteValidationError("Unsupported switch program path")
        contract = switch_program_contract(expected.path)
        try:
            return await self._async_write_switch_program(expected, points, contract)
        except WriteValidationError as err:
            self.switch_program_write_stats.rejected(contract, _rejection_token(err))
            raise

    async def async_plan_switch_program(
        self, path: str, plan: SwitchProgramPlan
    ) -> tuple[Resource, Resource | None]:
        """TP-06: read a program fresh, let ``plan`` build the new week from
        that reading and write it once; see ``switch_point_action``.

        ``plan`` gets the fresh reading, the gateway's readings and the fresh
        program type; it returns the week, or ``None`` to send nothing (only
        checked, or the same week). Returns the fresh reading and the
        confirmed one (``None`` when nothing was sent). The write compares
        the program once more right before sending (a second reading).
        """
        if not is_switch_program_path(path):
            raise WriteValidationError("Unsupported switch program path")
        contract = switch_program_contract(path)
        try:
            return await self._async_write_switch_program(
                Resource(path), (), contract, plan=plan
            )
        except WriteValidationError as err:
            self.switch_program_write_stats.rejected(contract, _rejection_token(err))
            raise

    @overload
    async def _async_write_switch_program(
        self, expected: Resource, points: tuple[SwitchPoint, ...], contract: str
    ) -> Resource: ...

    @overload
    async def _async_write_switch_program(
        self,
        expected: Resource,
        points: tuple[SwitchPoint, ...],
        contract: str,
        *,
        plan: SwitchProgramPlan,
    ) -> tuple[Resource, Resource | None]: ...

    async def _async_write_switch_program(
        self,
        expected: Resource,
        points: tuple[SwitchPoint, ...],
        contract: str,
        *,
        plan: SwitchProgramPlan | None = None,
    ) -> Resource | tuple[Resource, Resource | None]:
        path = expected.path
        stats = self.switch_program_write_stats
        sent = False

        def on_sent() -> None:
            nonlocal sent
            sent = True
            stats.sent(contract)

        async with self._write_transaction(kind=KIND_SWITCH_PROGRAM, path=path):
            now = monotonic()
            if now < self._cloud_backoff_until:
                raise RateLimited(self._cloud_backoff_until - now)
            if now < self._circuit_open_until:
                # Its own token, so the dialog says writing is paused.
                raise ContractRejected("circuit_breaker")
            snapshot = (self.data or {}).get(path)
            program_mode = self.switch_program_mode(path)
            fresh: Resource | None = None
            if plan is not None:
                # TP-06: the base of the change is a fresh reading, not the
                # last snapshot; a failed read sends nothing.
                try:
                    fresh = await self.client.get_resource(
                        self.gateway.gateway_id, path
                    )
                    if (mode_path := program_mode_path(path)) is not None and (
                        program_mode is not None or mode_path in self.resources
                    ):
                        program_mode = await self._switch_program_service.read_mode(
                            self.gateway.gateway_id, mode_path
                        )
                except RateLimited as err:
                    self._activate_rate_limit_backoff(err, monotonic())
                    raise
                except AuthenticationError:
                    self._request_reauthentication()
                    raise
                planned = plan(fresh, self.switch_program_readings(), program_mode)
                if planned is None:
                    return fresh, None
                expected, points = fresh, planned
                if snapshot is None:
                    snapshot = ResourceSnapshot(
                        resource=fresh,
                        available=True,
                        last_success=datetime.now(UTC),
                        last_attempt=datetime.now(UTC),
                        source=SnapshotSource.WRITE,
                    )
            elif snapshot is None or not _snapshot_is_fresh(snapshot):
                raise WriteValidationError("The program has no current reading")
            elif snapshot.resource != expected:
                raise WriteValidationError("The program changed since it was shown")
            try:
                confirmed = await self._switch_program_service.async_write(
                    self.gateway.gateway_id,
                    expected,
                    points,
                    self.switch_program_readings(),
                    program_mode=program_mode,
                    delays=self.write_read_back_delays(),
                    on_sent=on_sent,
                )
            except WriteValidationError, WriteBusy:
                # Refused before sending; the reading stays as it is.
                raise
            except (PointTError, asyncio.CancelledError) as err:
                if isinstance(err, RateLimited):
                    self._activate_rate_limit_backoff(err, monotonic())
                if isinstance(err, AuthenticationError):
                    self._request_reauthentication()
                unresolved = sent and isinstance(
                    err, WriteNotConfirmed | asyncio.CancelledError
                )
                category = (
                    _pointt_result(err)
                    if isinstance(err, PointTError) and not unresolved
                    else "write_not_confirmed"
                )
                self._record_capability(path, category, SnapshotSource.WRITE)
                if unresolved:
                    # The week may have been stored: not current until read.
                    stats.unconfirmed(
                        contract, path, program_shows(path, points), monotonic()
                    )
                    updated = dict(self.data or {})
                    updated[path] = replace(
                        snapshot,
                        available=False,
                        freshness=Freshness.STALE,
                        last_error_category="write_not_confirmed",
                        ended=True,
                    )
                    self.async_set_updated_data(updated)
                    self._read_soon_after_write(path)
                elif sent:
                    # The gateway's final answer: nothing changed.
                    stats.rejected(
                        contract,
                        f"device_rejected_{err.status}"
                        if isinstance(err, UnexpectedHttpStatus | WriteRefused)
                        else category,
                    )
                raise
            received_at = datetime.now(UTC)
            updated = dict(self.data or {})
            updated[path] = ResourceSnapshot(
                resource=confirmed,
                available=True,
                last_success=received_at,
                last_attempt=received_at,
                source=SnapshotSource.WRITE,
            )
            self.resources[path] = confirmed
            self._negative_until.pop(path, None)
            self._record_capability(path, "success", SnapshotSource.WRITE)
            if sent:
                stats.confirmed(contract, path)
            self.async_set_updated_data(updated)
            if fresh is not None:
                return fresh, confirmed
            return confirmed

    async def _async_update_data(self) -> dict[str, ResourceSnapshot]:
        # X120: after a cycle that requested and changed nothing, Home
        # Assistant compares the readings (equal) instead of notifying every
        # listener; only the listeners whose state follows the clock (holiday
        # periods, tariff hours, time windows) look again.
        self.always_update = True
        self._cycle_quiet = False
        snapshots = await self._async_update_cycle()
        if self._cycle_quiet:
            self.always_update = False
            self._clock_only = True
            try:
                self.async_update_listeners()
            finally:
                self._clock_only = False
        return snapshots

    @callback
    def async_add_clock_listener(self, update_callback: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """X120: call ``update_callback`` also after a cycle without news.

        Such a cycle (nothing due, nothing requested, the same readings, a
        usable cloud) notifies only these listeners instead of all of them:
        entities and monitors whose state changes with the clock alone. They
        are listeners of the coordinator as well; every other pass reaches
        them that way, once."""
        key = object()
        self._clock_listeners[key] = update_callback

        @callback
        def remove() -> None:
            self._clock_listeners.pop(key, None)

        return remove

    def _requests_sent(self) -> int | None:
        """X120: the cloud requests counted so far; None when not counted."""
        sent = getattr(self.client, "requests_sent", None)
        return sent if isinstance(sent, int) and not isinstance(sent, bool) else None

    def _quiet_cycle(
        self,
        previous: Mapping[str, ResourceSnapshot] | None,
        snapshots: Mapping[str, ResourceSnapshot],
        requests: int | None,
        timezones: Mapping[str, tzinfo | None],
    ) -> bool:
        """X120: nothing was due, no request went out (also none of another
        gateway of the account), the cloud is usable and every reading is the
        one shown before. A pause, an outage, a hold or new readings notify
        every listener as before."""
        if (
            not self._cycle_idle
            or self._main_cycle_failed
            or not self.last_update_success
            or requests is None
            or self._requests_sent() != requests
            or self._cloud_down()[0] is not None
            or self.holiday_timezones != timezones
            or previous is None
            or len(previous) != len(snapshots)
        ):
            return False
        missing = object()
        return all(
            snapshots.get(path, missing) is snapshot
            for path, snapshot in previous.items()
        )

    async def _async_update_cycle(self) -> dict[str, ResourceSnapshot]:
        started = monotonic()
        self._cycles_running.append(started)
        self._polls_total += 1
        previous = self.data
        requests = self._requests_sent()
        timezones = self.holiday_timezones
        try:
            async with self._poll_yield.cycle():
                self._main_cycle_failed = False
                self._discovery_cycle_failed = False
                self._cycle_idle = False
                # P07.6: the search a program change asked for while another
                # one ran or a pause held starts now, once.
                self._request_program_search()
                discovery_cycle = False
                # P01-F1: on single readings, the hourly check of the roots;
                # when they answer, the discovery below runs in this cycle.
                await self._async_check_roots()
                if (
                    self._reconcile_due is not None
                    and self.last_update_success
                    and monotonic() >= self._reconcile_due
                    and monotonic() >= self._cloud_backoff_until
                    and monotonic() >= self._circuit_open_until
                ):
                    # After a start with the inventory: this cycle discovers
                    # instead of polling, so each reading is processed once.
                    discovery_cycle = True
                    snapshots = await self._async_reconcile()
                elif (
                    self.firmware.due is not None
                    and self.last_update_success
                    and monotonic() >= self.firmware.due
                    and monotonic() >= self._cloud_backoff_until
                    and monotonic() >= self._circuit_open_until
                ):
                    discovery_cycle = True
                    snapshots = await self._async_firmware_discovery()
                elif (
                    self._rescan_due is not None
                    and self.last_update_success
                    and monotonic() >= self._rescan_due
                    and monotonic() >= self._cloud_backoff_until
                    and monotonic() >= self._circuit_open_until
                ):
                    discovery_cycle = True
                    snapshots = await self._async_rescan()
                else:
                    self._radio_turn_undo = None
                    try:
                        snapshots = await self._async_update_data_locked()
                    except BaseException:
                        self._take_back_radio_turn()
                        raise
                    finally:
                        self.read_cycle.end(self._next_update)
                self._watch_circuits(snapshots, discovery_cycle=discovery_cycle)
                self.firmware.observe(
                    firmware_values(
                        {
                            path: item.resource
                            for path, item in snapshots.items()
                            if item.available and item.freshness is Freshness.FRESH
                        }
                    ),
                    monotonic(),
                )
                self.startup_data.record_main_cycle(
                    successful=not (
                        self._main_cycle_failed or self._discovery_cycle_failed
                    )
                )
                if not self._cycle_idle:
                    # #60: only an answered request ends an outage; a cycle
                    # with nothing due (O41/O45 leave more of them) does not.
                    self._refresh_outage.recovered()
                    self.cloud_hold.recovered()
                    self.sign_in_rejected = False
                if self._discovery_cycle_failed:
                    # A discovery that failed or met the brake returned the
                    # previous values: nothing is confirmed, searched or read
                    # in addition in this cycle.
                    return snapshots
                self._confirm_inventory(snapshots)
                self._update_system_notice(snapshots)
                self._update_hybrid_update_notice()
                self._update_cooling_update_notice()
                await self._async_read_tariff_hours(snapshots)
                await self._async_read_cloud_signals()
                if (
                    self._fault_candidates_pending
                    and self._shared_pause_remaining() <= 0
                    and (
                        self._fault_candidates_retry_at is None
                        or monotonic() >= self._fault_candidates_retry_at
                    )
                ):
                    await self._async_read_fault_candidates(snapshots)
                # P46: search missing parts only after a cycle that returned
                # data. During an outage the cycle fails first, so a search
                # never uses up an attempt on it.
                if self.discovery_recovery.due(monotonic()):
                    await self._async_recover_missing(snapshots)
                self._sync_missing_controls(snapshots)
                if self.startup_data.healthy and self.startup_session.claim(
                    self.gateway.gateway_id, monotonic()
                ):
                    try:
                        await self.async_read_startup_batch(snapshots)
                    finally:
                        self.startup_session.release()
                await self._async_prepare_holiday_timezones()
                await self._async_note_icom_holiday_marker(snapshots)
                self._cycle_quiet = self._quiet_cycle(
                    previous, snapshots, requests, timezones
                )
                return snapshots
        except Exception as err:
            self.startup_data.record_main_cycle(successful=False)
            if isinstance(err, ConfigEntryAuthFailed) and not self.sign_in_rejected:
                self.sign_in_rejected = True
                # Home Assistant skips the listeners after consecutive
                # failures and plans no further refresh after an
                # authentication error: the entities learn it here.
                self.async_update_listeners()
            if isinstance(err, IdleAfterFailure):
                # B03: the earlier failure goes on; this cycle sent nothing,
                # so it is no further failure and no answer either.
                raise
            self._poll_failures += 1
            # No answer: the last confirmed fault state stays shown within its
            # validity, and the sources are read again once the cloud answers.
            # A rejected sign-in or an unexpected error ends it.
            self.faults.mark_unavailable(hold=isinstance(err, UpdateFailed))
            self._fault_reread_due = True
            if isinstance(err, UpdateFailed):
                self._refresh_outage.failed(err)
                self.cloud_hold.failed(monotonic())
                # #60: Home Assistant logs a failed refresh as an error only
                # while the coordinator still counts as successful; marked
                # here, the outage log decides when the error is due.
                self.last_update_success = False
            else:
                # An unexpected error is no blip of the cloud: no hold.
                self.cloud_hold.cancel()
            raise
        finally:
            if self.cloud_holding():
                self._hold_displayed = True
            elif self._hold_displayed:
                # The outage outlasted the hold, whether the limit passed
                # during this cycle or between two cycles (idle or slow
                # ones). Home Assistant skips the listeners after consecutive
                # failures: the entities learn here that their last values
                # are no longer shown.
                self._hold_displayed = False
                if self.cloud_hold.failures > 0:
                    self.async_update_listeners()
            duration = (monotonic() - started) * 1000
            self._cycles_running.remove(started)
            self._note_cycle_duration(duration)
            self._total_poll_duration_ms += duration
            self._maximum_poll_duration_ms = max(
                self._maximum_poll_duration_ms, duration
            )
            self._recent_poll_durations_ms.append(duration)
            # A longer cycle is not overlapped; the next poll simply starts later.
            if (
                self.update_interval is not None
                and duration > self.update_interval.total_seconds() * 1000
            ):
                self._polls_longer_than_interval += 1

    def _validity_group(self, resource: Resource) -> PollGroup:
        """Use the group the path is actually polled in, as scheduled."""
        key = tuple(self._paths_by_group.items())
        if key != self._validity_index_key:
            self._validity_index = {
                path: group
                for group, paths in reversed(self._paths_by_group.items())
                for path in paths
            }
            self._validity_index_key = key
        return self._validity_index.get(resource.path) or self._poll_group(resource)

    def _scheduled_period(self, resource: Resource) -> timedelta | None:
        """The interval a reading is read at: its group's, and for a radio
        device read in turn (#131) the length of its round."""
        group = self._validity_group(resource)
        interval = self._poll_intervals.get(group)
        if interval is not None and group is PollGroup.FAST:
            rotation = self._radio_round()
            if rotation.device(resource.path) is not None:
                return max(interval, timedelta(seconds=rotation.round_seconds))
        return interval

    def scheduled_interval(self, path: str) -> tuple[bool, timedelta | None]:
        """Return whether the answer is final and the polling interval to match.

        ``None`` means no local cap: static readings (read once), readings that
        can be adjusted through the cloud (never supplied locally) and paths
        this cloud does not provide after its discovery. Before discovery the
        answer is not final. It is always the group's normal interval, also
        while a locally shown reading is read from the cloud at the slower
        rate (O45): the local access keeps its pace and stays the fresher one.
        """
        snapshot = (self.data or {}).get(path)
        if snapshot is None:
            return bool(self.data), None
        if snapshot.resource.metadata.writable:
            return True, None
        return True, self._scheduled_period(snapshot.resource)

    def schedule_token(self) -> tuple[object, ...]:
        """O13: objects replaced whenever ``scheduled_interval`` may answer
        differently (keep both in step); compared by identity only."""
        return (
            self.data,
            self._poll_intervals,
            self.entity_use.disabled_paths(self.gateway.gateway_id),
            *self._paths_by_group.values(),
        )

    def validity_limit(self, snapshot: ResourceSnapshot) -> timedelta | None:
        """Return how long a cloud reading stays valid; ``None`` never expires.

        The next poll starts one interval after the previous cycle finished, so
        each interval is extended by a cycle duration: the longest since the
        reading's last success, including the cycle in progress. A slow failed
        cycle followed by a quick one therefore still covers the delay of the
        slow one.
        """
        if snapshot.source is SnapshotSource.LOCAL:
            return None
        interval = self._scheduled_period(snapshot.resource)
        if interval is None:
            return None
        # A hanging cycle may extend each interval by at most one interval.
        cycle = min(self._longest_cycle_since(snapshot.last_success), interval)
        limit = (interval + cycle) * self.read_plan.validity(
            snapshot.resource.metadata.writable
        )
        path = snapshot.resource.path
        limit += self.read_cycle.extension(path, snapshot.last_success, interval)
        held = self._radio_held.get(path)
        if held is not None and held[0] == snapshot.last_success:
            # #131 V3: paused after one server error; valid through the pause
            # and the rounds after it, as if the pause had been a read.
            limit = max(limit, (held[1] - snapshot.last_success) + limit)
        if path in self._local_served:
            # O45: read at the slower rate while the local reading is shown;
            # never expires only because of that rate.
            return _slower_rate(interval, self.read_plan.paired_interval) + limit
        left = self._served_left.get(path)
        if left is not None and snapshot.last_success < left:
            # Read at the slower rate before the cloud value was shown again:
            # its normal limit counts from the switch, until the copy is read
            # again, but never beyond the limit of that slower rate.
            return min(
                _slower_rate(interval, self.read_plan.paired_interval) + limit,
                (left - snapshot.last_success) + limit,
            )
        return limit

    def _expired(self, snapshot: ResourceSnapshot, now: datetime) -> bool:
        limit = self.validity_limit(snapshot)
        if limit is None:
            return False
        age = now - snapshot.last_success
        return age > limit or age < -CLOCK_SKEW_TOLERANCE

    def _note_cycle_duration(
        self, duration_ms: float, finished_at: datetime | None = None
    ) -> None:
        """Keep a finished cycle for the validity limits (and diagnostics)."""
        self._last_poll_duration_ms = duration_ms
        finished = finished_at or dt_util.utcnow()
        seconds = max(0.0, duration_ms / 1000)
        history = self._cycle_durations
        # A shorter or equal earlier cycle never decides any limit again.
        while history and history[-1][1] <= seconds:
            history.pop()
        history.append((finished, seconds))
        while history and (
            len(history) > CYCLE_HISTORY_ENTRIES
            or history[0][0] < finished - CYCLE_HISTORY_SPAN
        ):
            history.popleft()

    def _longest_cycle_since(self, since: datetime) -> timedelta:
        """The longest cycle that finished at or after ``since``, or the one
        in progress if it already took longer."""
        longest = next(
            (
                seconds
                for finished, seconds in self._cycle_durations
                if finished >= since
            ),
            0.0,
        )
        if self._cycles_running:
            longest = max(longest, monotonic() - min(self._cycles_running))
        return timedelta(seconds=longest)

    def _fault_state_limit(self, confirmed_at: datetime) -> timedelta | None:
        """How long the last confirmed fault state stays shown without a new
        read: the validity limit of the fault sources' group."""
        if PollGroup.NOTIFICATIONS not in self._poll_intervals:
            return None
        interval = self._group_interval(PollGroup.NOTIFICATIONS)
        cycle = min(self._longest_cycle_since(confirmed_at), interval)
        return (interval + cycle) * self.read_plan.validity(False)

    def _cloud_auth_required(self) -> bool:
        """Managed sources report a pending sign-in of their access."""
        return False

    def _cloud_source_stopped(self) -> bool:
        """Managed sources report a stopped or replaced cloud source."""
        return False

    def local_write_client(self) -> Any:
        """A local way that takes every change and never the cloud; None
        normally (a test seam). A managed source decides in ``write_route``."""
        return None

    def write_route(self) -> Any:
        """P16c: the ways of the next change (``icom_write.WriteRoute``); None
        for the cloud alone, as for every plant without an iCom access."""
        local = self.local_write_client()
        if local is None:
            return None
        from .icom_write import FIRST_NO_CLOUD, WriteRoute

        return WriteRoute(local, True, FIRST_NO_CLOUD, cloud=False)

    def writes_locally(self) -> bool:
        """P16.2/P16c: whether the next change takes the local way first."""
        route = self.write_route()
        return route is not None and route.local_first is True

    # ------------------------------------------- P16c.3: controls kept local

    def controls_local(self) -> bool:
        """P16c.3: the cloud cannot be used now, and the controls are read
        and written through the local access of the iCom gateway: there are
        local readings of them and the access can take a change now."""
        if not self._local_controls_live or not self.cloud_unavailable():
            return False
        route = self.write_route()
        return route is not None and route.cloud and route.local_first is True

    def local_control_snapshot(self, path: str) -> ResourceSnapshot | None:
        """P16c.3: the current local reading of a control's path while the
        controls are kept local; None otherwise or once it is too old.

        A reading the local access reads itself anyway (a paired reading that
        cannot be adjusted) comes from it, current, instead of a second
        request (review 6, H4).
        """
        snapshot = self._local_controls.get(path)
        if snapshot is None:
            return self._own_local_reading(path)
        if (
            datetime.now(UTC) - snapshot.last_success
        ).total_seconds() > self._local_control_validity() or not self.controls_local():
            return None
        return snapshot

    def _local_control_validity(self) -> float:
        """How long a local reading of a control is shown: at least six
        minutes, and always longer than two passes and two waits between
        them, so a slow gateway with many readings leaves no gap (review 6,
        M1); the wait is counted from the end of a pass."""
        return max(
            LOCAL_CONTROL_READ_VALIDITY,
            2 * (self._local_controls_pass_seconds + LOCAL_CONTROL_READ_INTERVAL),
        )

    def _own_local_reading(self, path: str) -> ResourceSnapshot | None:
        """The local access's own current reading of a paired reading that
        cannot be adjusted, while the controls are kept local."""
        selection = self.local_selection
        cloud = (self.data or {}).get(path)
        if (
            selection is None
            or cloud is None
            or cloud.resource.metadata.writable
            or not self._local_controls_live
            or not self.controls_local()
        ):
            return None
        found = selection.local_only(path, cloud)
        return found if isinstance(found, ResourceSnapshot) else None

    def _local_control_paths(self) -> tuple[str, ...]:
        """The readings the controls of the plant need: every setting the
        gateway reports as writable and the other readings of a heating or
        hot water circuit (their guards and actual values), without what only
        the cloud writes (holiday periods, time programs), the gateway's own
        settings and what the local access reads itself anyway (review 6,
        H4: no second request for the same reading)."""
        from .icom_write import writable_locally
        from .local_selection import eligible_path

        selection = self.local_selection
        own = selection is not None and selection.has_local_access
        paths = []
        for path, snapshot in (self.data or {}).items():
            if not writable_locally(path) or _cloud_only_write(path):
                continue
            writable = snapshot.resource.metadata.writable
            if not (
                writable or _CIRCUIT_READING.match(path) or path in _CONTROL_GUARDS
            ):
                continue
            if own and not writable and eligible_path(path):
                continue
            paths.append(path)
        return tuple(sorted(paths))

    def _update_local_controls(self) -> None:
        """P16c.3: decide once per update pass whether the controls are kept
        local, and start a local reading of them when one is due."""
        if self.read_only_view or not self._cloud_outage(LOCAL_CONTROLS_OUTAGE_SECONDS):
            self._local_controls_live = False
            if self._local_controls:
                # The cloud answers again: its readings decide alone.
                self._local_controls = {}
            self._local_controls_read_at = None
            self._cancel_local_controls_timer()
            return
        route = self.write_route()
        usable = (
            route is not None
            and route.cloud
            and route.local_first
            and route.local.ready()
        )
        self._local_controls_live = usable and bool(self._local_controls)
        if (
            not usable
            or self._local_controls_task is not None
            or self._local_controls_closed
        ):
            return
        read_at = self._local_controls_read_at
        if self.hass is None or not self.data:
            return
        if (
            read_at is not None
            and (wait := LOCAL_CONTROL_READ_INTERVAL - (monotonic() - read_at)) > 0
        ):
            if self.local_retained and self._local_controls_timer is None:
                # A view kept for local readings has no cycles of its own:
                # it asks again itself (review 6, M2).
                self._local_controls_timer = async_call_later(
                    self.hass, wait, self._local_controls_due
                )
            return
        self._cancel_local_controls_timer()
        self._local_controls_task = self.hass.async_create_background_task(
            self._async_read_controls_locally(route.local),
            "home_comfort_local_controls",
            eager_start=False,
        )

    @callback
    def _local_controls_due(self, _now: datetime) -> None:
        self._local_controls_timer = None
        self._update_local_controls()

    def _cancel_local_controls_timer(self) -> None:
        if (cancel := self._local_controls_timer) is not None:
            self._local_controls_timer = None
            cancel()

    def close_local_controls(self) -> None:
        """P16c.3: the end; no local reading of the controls from now on."""
        self._local_controls_closed = True
        self._cancel_local_controls_timer()
        if (task := self._local_controls_task) is not None:
            self._local_controls_task = None
            task.cancel()

    def open_local_controls(self) -> None:
        """P16c.3: a view kept for local readings goes on reading its
        controls locally (review 6, M2: a new cloud sign-in is no end)."""
        self._local_controls_closed = False
        self._update_local_controls()

    @callback
    def _async_refresh_finished(self) -> None:
        super()._async_refresh_finished()
        # P16c.3: after every cycle, also a failed one after another failed
        # one (Home Assistant does not tell the listeners then).
        self._update_local_controls()

    async def _async_read_controls_locally(self, local: Any) -> None:
        """P16c.3: read the controls' readings through the local access, one
        after the other with its gap; a change goes first.

        Each reading counts at once (review 6, M1), so a long pass leaves no
        gap. A failed reading counts for the access like one of its own (H1):
        two without an answer in a row pause the access, which ends the pass
        before another request.
        """
        from .icom_write import LocalWriteStats, LocalWriteUnavailable

        stats = getattr(local, "stats", None)
        counts = stats.control_reads if isinstance(stats, LocalWriteStats) else {}
        started = monotonic()
        try:
            counts["passes"] = counts.get("passes", 0) + 1
            for path in self._local_control_paths():
                if (
                    not self.cloud_unavailable()
                    or not local.ready()
                    # Review 7: ended, or no longer the pass of this view.
                    or self._local_controls_closed
                    or self._local_controls_task is not asyncio.current_task()
                ):
                    counts["stopped"] = counts.get("stopped", 0) + 1
                    break
                try:
                    resource = await local.read_control(self.gateway.gateway_id, path)
                except LocalWriteUnavailable:
                    counts["stopped"] = counts.get("stopped", 0) + 1
                    break
                except PointTError:
                    counts["failed"] = counts.get("failed", 0) + 1
                    continue
                except Exception:
                    # Never an error of its own: the next pass reads again.
                    _LOGGER.debug("A local reading of the controls failed")
                    counts["failed"] = counts.get("failed", 0) + 1
                    break
                if resource.path != path or not self.cloud_unavailable():
                    continue
                at = datetime.now(UTC)
                before = self._local_controls.get(path)
                self._local_controls = {
                    **self._local_controls,
                    path: ResourceSnapshot(
                        resource, True, at, at, source=SnapshotSource.LOCAL
                    ),
                }
                counts["read"] = counts.get("read", 0) + 1
                # I194: a local reading also decides the wait of a change.
                self.confirmation_reads.observe(resource)
                if before is None or before.resource != resource:
                    self.async_update_listeners()
        finally:
            # Review 7: only the pass that is still this view's own ends it;
            # a cancelled one must not drop the pass started after it.
            own = self._local_controls_task is asyncio.current_task()
            if own:
                self._local_controls_task = None
                # The next pass waits from the end of this one: a slow
                # gateway gets its rest between two passes.
                self._local_controls_read_at = monotonic()
                self._local_controls_pass_seconds = monotonic() - started
        if own and self.cloud_unavailable():
            self.async_update_listeners()

    def control_status(self) -> tuple[str | None, datetime | None]:
        """Why cloud operation is not possible now, and until when if known.

        ``(None, None)`` means controls can be used. The reason never contains
        values, paths or identifiers. P16c.3: while the controls are kept on
        the local access of an iCom gateway, the cloud's reason does not
        stop them.
        """
        reason, until = self._cloud_down()
        if reason is not None and not self.controls_local():
            return reason, until
        from .entity_resources import fresh_resource

        if not any(
            (resource := fresh_resource(self, path)) is not None
            and resource.metadata.writable
            for path in self.data or {}
        ):
            return "not_current", None
        return None, None

    def cloud_down_reason(self) -> str | None:
        """Why the cloud cannot be used now (a fixed code), None when it can.

        The strict state of the last cycle, without the display hold.
        """
        return self._cloud_down()[0]

    def cloud_unavailable(self) -> bool:
        """Without a cloud now: sign-in required, switched off or stopped,
        paused, limited or unreachable.

        Paired readings then show their local values, independent of the
        ``local_values`` option. A view kept for local readings after its
        cloud source stopped counts as without a cloud.
        """
        return self.local_retained or self._cloud_down()[0] is not None

    def counter_cloud_unavailable(self) -> bool:
        """Without a cloud for paired counters: only a durable outage.

        Sign-in required, switched off or stopped, a retained view and pauses
        count at once; an unreachable cloud only after
        ``COUNTER_OUTAGE_SECONDS`` of failed cycles. A single failed cycle
        therefore never switches a counter to the local access, whose higher
        value would hold the lagging cloud counter afterwards.
        """
        return self._cloud_outage(COUNTER_OUTAGE_SECONDS)

    def _cloud_outage(self, seconds: float) -> bool:
        """Without a cloud for at least ``seconds`` when it is unreachable;
        a sign-in, a stopped cloud, a pause and a kept view count at once."""
        if self.local_retained:
            return True
        reason = self._cloud_down()[0]
        if reason != "cloud_unreachable":
            return reason is not None
        since = self._unreachable_since
        return since is not None and monotonic() - since >= seconds

    @property
    def last_update_success(self) -> bool:
        return self.__dict__.get("_update_success", True) is True

    @last_update_success.setter
    def last_update_success(self, value: bool) -> None:
        if value and self._keep_cloud_state:
            return  # P16.2: published by a local write, not by the cloud
        # Remember when the failed cycles began (only the first one counts).
        if value:
            self._unreachable_since = None
        elif self.last_update_success or self._unreachable_since is None:
            self._unreachable_since = monotonic()
        self._update_success = value

    _unreachable_since: float | None = None
    # P16.2: set while a local write publishes its readings.
    _keep_cloud_state: bool = False
    # X120: set while a cycle without news notifies the clock listeners.
    _clock_only: bool = False
    _cycle_quiet: bool = False

    # The last cycle ended with a rejected sign-in (cleared by an answered one);
    # for the "gateway reachable" sensor, which then says unknown, not off.
    sign_in_rejected: bool = False

    def cloud_holding(self) -> bool:
        """Whether entities show their last values over a failed refresh.

        Only for the display and only for a short blip (``cloud_hold``). Never
        with a sign-in to repeat or a stopped source, and never for a write:
        ``control_status`` and the write transaction stay strict.
        """
        return (
            not self.last_update_success
            and self.cloud_hold.holding(monotonic())
            and not self._cloud_auth_required()
            and not self._cloud_source_stopped()
        )

    def _cloud_down(self) -> tuple[str | None, datetime | None]:
        """The reason the cloud cannot be used now, without checking values."""
        now = monotonic()
        if self._cloud_auth_required():
            return "auth_required", None
        if self._cloud_source_stopped():
            return "cloud_stopped", None
        # The account-wide brake (siblings, token refresh, restored pauses)
        # rejects writes as well as this gateway's own pause.
        shared = getattr(getattr(self.client, "backoff", None), "remaining", 0.0)
        shared = shared if isinstance(shared, int | float) else 0.0
        paused = max(self._cloud_backoff_until - now, shared)
        if paused > 0:
            return "rate_limited", _pause_end(paused)
        if now < self._circuit_open_until:
            return "protection_pause", _pause_end(self._circuit_open_until - now)
        if not self.last_update_success:
            return "cloud_unreachable", None
        return None, None

    def source_snapshot(self, path: str, source: str) -> ResourceSnapshot | None:
        """One source alone, for the optional per-source entities (P18).

        ``cloud`` is the cloud reading within its validity limit, ``local``
        the current local reading in the cloud entity's shape.
        """
        if source == "cloud":
            return self.displayed_cloud_snapshot(path)
        cloud = (self.data or {}).get(path)
        if source != "local" or cloud is None or self.local_selection is None:
            return None
        return self.local_selection.local_only(path, cloud)

    def write_snapshot(self, path: str) -> ResourceSnapshot | None:
        """X72: the reading a change of ``path`` starts from.

        The stored reading when it is current. A reading whose own request
        got no answer (no connection, timeout, server error) in a cycle that
        succeeded otherwise, at most ``ReadPlan.hold_cycles`` times in a row and
        within its validity limit, counts with its last good value, as its
        control shows it (``held_readings.held_snapshot``): the change reads
        it live in its own request before anything is sent. So does the last
        reading of a change that awaits confirmation (I194). A failed cycle
        (the display hold), an explicit answer for the reading and an
        unconfirmed change whose wait ended leave the stored reading, which
        refuses the change.
        """
        snapshot = (self.data or {}).get(path)
        if (
            snapshot is None
            or _snapshot_is_fresh(snapshot)
            or not self.last_update_success
            or snapshot.consecutive_failures > self.read_plan.hold_cycles
        ):
            return snapshot
        if (awaiting := self.awaiting_snapshot(path)) is not None:
            return awaiting
        shown = self.displayed_cloud_snapshot(path)
        return shown if _snapshot_is_fresh(shown) else snapshot

    def icom_supplement(self, path: str) -> ResourceSnapshot | None:
        """P69 (#157): the current local answer of a reading the cloud refuses
        (``icom_supplements``); None while the cloud has the reading itself,
        so a cloud that offers it later continues the same entity."""
        selection = self.local_selection
        if selection is None or path in (self.data or {}):
            return None
        return selection.supplement_snapshots().get(path)

    def icom_supplement_resources(self) -> dict[str, Resource]:
        """P69: the readings the cloud refuses that have a current local
        answer, as resources for their entities (none the cloud has)."""
        selection = self.local_selection
        if selection is None:
            return {}
        data = self.data or {}
        return {
            path: snapshot.resource
            for path, snapshot in selection.supplement_snapshots().items()
            if path not in data
        }

    def displayed_cloud_snapshot(self, path: str) -> ResourceSnapshot | None:
        """Return the cloud snapshot, marked unavailable once it has expired.

        Only the displayed copy changes; stored data and the polling schedule
        keep the original snapshot, and a write uses it only through
        ``write_snapshot``.
        """
        snapshot = (self.data or {}).get(path)
        if snapshot is None:
            return None
        if not snapshot.available:
            if snapshot.ended or not _transient_failure(snapshot.last_error_category):
                return snapshot
            # Keep showing the last good value; the attempt failed as a whole.
            shown = replace(snapshot, available=True, freshness=Freshness.FRESH)
        else:
            shown = snapshot
        if not self._expired(shown, dt_util.utcnow()):
            return shown
        return replace(
            shown,
            available=False,
            freshness=Freshness.STALE,
            last_error_category=EXPIRED_CATEGORY,
        )

    def holiday_today(self, now: datetime | None = None) -> date:
        """P08.1: today's date on the gateway (``holiday_today``)."""
        if now is not None:
            return holiday_today(self.data or {}, self.holiday_timezones, now=now)
        return per_pass(
            self,
            "holiday_today",
            lambda: holiday_today(self.data or {}, self.holiday_timezones),
        )

    def holiday_now(self, now: datetime | None = None) -> datetime:
        """X95: the time on the gateway (``holiday_now``)."""
        if now is not None:
            return holiday_now(self.data or {}, now=now)
        return per_pass(self, "holiday_now", lambda: holiday_now(self.data or {}))

    def displayed_holiday_resources(self) -> dict[str, Resource]:
        """The holiday readings as the display shows them.

        Like any other cloud reading, the last good value stays shown within
        its validity limit when a request gets no answer. Only for display:
        writes and their capabilities keep the stored, current readings.
        """
        return per_pass(self, "displayed_holiday_resources", self._shown_holidays)

    def _shown_holidays(self) -> dict[str, Resource]:
        return holiday_resources_from_snapshots(
            {
                path: shown
                for path in self.data or {}
                if (
                    is_holiday_resource_path(path)
                    or path in (HOLIDAY_TIMEZONE_PATH, SYSTEM_INFO_PATH)
                )
                and (shown := self.displayed_cloud_snapshot(path)) is not None
            }
        )

    def display_snapshot(self, path: str) -> ResourceSnapshot | None:
        """Return the snapshot an existing sensor displays.

        A current local reading of an enabled selection comes first, otherwise
        the cloud reading within its validity limit. A failed or paused cloud
        cycle therefore no longer hides readings that are still valid. Without
        a cloud the local reading comes first also with the option off.
        X142: a current room setpoint of 0 °C in the mode auto is shown as
        its last value for a short time, then as "off" (``setpoint_transition``).
        """
        shown = self._shown_reading(path)
        if (root := circuit_root(path)) is None:
            return shown
        transitions: SetpointTransitions | None = getattr(
            self, "setpoint_transitions", None
        )
        if transitions is None:
            return shown
        applies = not is_icom_gateway(self.gateway) and runs_in_auto(
            self._current_value(root + "/operationMode"),
            self._current_value(root + "/currentSuWiMode"),
        )
        return transitions.shown(path, shown, applies=applies, now=monotonic())

    def _current_value(self, path: str) -> object:
        """The value of a current displayed reading, else None."""
        snapshot = self.display_snapshot(path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
            or snapshot.resource.path != path
        ):
            return None
        return snapshot.resource.value

    def _shown_reading(self, path: str) -> ResourceSnapshot | None:
        """``display_snapshot`` before the rule of X142."""
        if self.counter_guard is not None and path in self._counter_views:
            return self._counter_views[path]
        if (supplement := self.icom_supplement(path)) is not None:
            # P69: a reading the cloud refuses, read by the local access.
            return supplement
        if (local := self.local_control_snapshot(path)) is not None and (
            not _snapshot_is_fresh((self.data or {}).get(path))
        ):
            # P16c.3: the cloud cannot be used; read through the local access.
            return local
        selection = self.local_selection
        if selection is None:
            return self.displayed_cloud_snapshot(path)
        # O2: entities ask several times per pass (availability, value, unit,
        # attributes); within one synchronous pass the answer cannot change.
        return selection._cached(
            ("display_snapshot", path), lambda: self._display_snapshot(path)
        )

    def _display_snapshot(self, path: str) -> ResourceSnapshot | None:
        snapshot = self.displayed_cloud_snapshot(path)
        selection = self.local_selection
        if (
            selection is None
            or snapshot is None
            or (
                snapshot.last_error_category == SOURCE_STOPPED_CATEGORY
                and not self.local_retained
            )
        ):
            return snapshot
        return selection.select(path, snapshot, without_cloud=self.cloud_unavailable)

    def _refresh_counter_views(self) -> None:
        """Decide each paired counter once: local first, never backwards.

        X81: every other energy collection goes through the same rule with
        the cloud as its only source, so a single low reading of a heat
        source's own collection (a hybrid system's heat pump) or of the pool
        collection is held as well instead of counting the meter again.
        """
        guard = self.counter_guard
        if guard is None:
            return
        from .local_selection import counter_path

        selection = self.local_selection
        # A removed or switched-off local access no longer binds the cloud.
        local_gone = selection is None or not selection.has_local_access
        views: dict[str, ResourceSnapshot | None] = {}
        for path, stored in (self.data or {}).items():
            paired = counter_path(path)
            if not paired and not (
                stored is not None and is_energy_collection(stored.resource)
            ):
                continue
            cloud = self.displayed_cloud_snapshot(path)
            stopped = (
                cloud is not None
                and cloud.last_error_category == SOURCE_STOPPED_CATEGORY
            )
            if (
                cloud is None
                or (stopped and not self.local_retained)
                or (not paired and not cloud.available)
            ):
                # An unpaired collection without a reading keeps its own
                # state (expired, failed): nothing is held there.
                views[path] = cloud
                continue
            local = (
                selection.counter_candidate(
                    path, cloud, without_cloud=self.counter_cloud_unavailable
                )
                if selection and paired
                else None
            )
            # A stopped cloud kept for local readings: the local access is the
            # sole source, so a reading lacking some parts may continue.
            chosen = guard.decide(
                path,
                (("local", local), ("cloud", cloud)),
                partial=stopped,
                gone=frozenset({"local"}) if local_gone else frozenset(),
            )
            views[path] = (
                chosen
                if chosen is not None
                else replace(
                    cloud,
                    available=False,
                    freshness=Freshness.STALE,
                    last_error_category=COUNTER_HELD_CATEGORY,
                )
            )
        self._counter_views = views

    @callback
    def async_update_listeners(self) -> None:
        if self._clock_only:
            self._notify_clock_listeners()
            return
        # P16c.3: the controls of an iCom plant while the cloud is down.
        self._update_local_controls()
        selection = self.local_selection
        load = update_load(self.hass)
        with ExitStack() as stack:
            if load is not None:
                stack.enter_context(load.measure_pass(len(self._listeners)))
            if selection is not None:
                # Options and local readings cannot change during this
                # synchronous pass: work them out once, not per entity.
                stack.enter_context(selection.update_pass())
                # New readings may answer an earlier confirmed write.
                selection.check_writes(datetime.now(UTC))
            self._refresh_counter_views()
            # P76: a pass started by a listener of this one (new local
            # readings published during it) gives the outer pass its memo
            # back when it ends; after the outermost pass none is left.
            outer = self.pass_memo
            self.pass_memo = PassMemo(self.data)
            try:
                super().async_update_listeners()
            finally:
                self.pass_memo = outer
            # O45: the shown sources of this pass decide the cloud rates.
            if self._update_local_served():
                self._request_switch_read()
        self._schedule_validity_refresh()

    @callback
    def _notify_clock_listeners(self) -> None:
        """X120: the pass after a cycle without news: only the listeners whose
        state follows the clock, with the answers shared within one pass."""
        if not getattr(self, "_clock_listeners", None):
            return
        selection = self.local_selection
        with ExitStack() as stack:
            if selection is not None:
                stack.enter_context(selection.update_pass())
            outer = self.pass_memo  # P76: see async_update_listeners
            self.pass_memo = PassMemo(self.data)
            try:
                for update_callback in tuple(self._clock_listeners.values()):
                    update_callback()
            finally:
                self.pass_memo = outer

    def _served_period(self, path: str) -> timedelta | None:
        """The slower cloud rate this reading may use while shown locally.

        Only paired readings that are no counter, cannot be adjusted through
        the cloud, are not read by a control or calculated entity, and whose
        group is read more often than the slower rate of the read plan.
        """
        from .local_selection import eligible

        snapshot = (self.data or {}).get(path)
        if (
            snapshot is None
            or _CLOUD_COPY_IN_USE.match(path)
            or not eligible(path, snapshot)
        ):
            return None
        interval = self._scheduled_period(snapshot.resource)
        served = self.read_plan.paired_interval
        if interval is None or not _slower_rate_applies(interval, served):
            return None
        return _slower_rate(interval, served)

    def _update_local_served(self) -> bool:
        """Follow which cloud copies the shown local readings make optional.

        A reading counts while ``Use local values for existing entities`` is
        on and its entity shows the local reading. Returns whether a reading
        just switched back to its cloud value and needs a cloud read now.
        """
        selection = self.local_selection
        served: set[str] = set()
        if (
            selection is not None
            and self.update_interval is not None
            and not self.read_only_view
        ):
            # Within one pass: the published readings are worked out once.
            with selection.update_pass():
                if selection.enabled:
                    for path in self.data or {}:
                        if self._served_period(path) is None:
                            continue
                        shown = self.display_snapshot(path)
                        if shown is not None and shown.source is SnapshotSource.LOCAL:
                            served.add(path)
        now = dt_util.utcnow()
        now_monotonic = monotonic()
        urgent = False
        for path in tuple(self._local_served):
            if path in served:
                continue
            del self._local_served[path]
            snapshot = (self.data or {}).get(path)
            if snapshot is None:
                continue
            interval = self._scheduled_period(snapshot.resource)
            if interval is not None and not _slower_rate_applies(
                interval, self.read_plan.paired_interval
            ):
                # Its own group is read this slowly now (O51: its entities
                # were all disabled): no switch to the cloud value, that
                # group's rate and validity simply apply.
                continue
            self._served_left[path] = now
            if (
                interval is not None
                and now - snapshot.last_success >= interval
                and self.read_cycle.stand_in(path, now_monotonic)
            ):
                # Older than its normal rate allows: read it at once.
                self._urgent_reads.add(path)
                urgent = True
        for path in served - self._local_served.keys():
            snapshot = (self.data or {}).get(path)
            period = self._served_period(path)
            if snapshot is None or period is None:  # pragma: no cover - checked
                continue
            age = max(0.0, (now - snapshot.last_success).total_seconds())
            self._local_served[path] = now_monotonic + max(
                0.0, period.total_seconds() - age
            )
            self._served_left.pop(path, None)
            self._urgent_reads.discard(path)
            self._follow_up_pending.discard(path)
        return urgent

    @callback
    def _request_switch_read(self) -> None:
        """Start a cycle now for readings that switched back to the cloud."""
        if self._cloud_down()[0] is not None or self.config_entry is None:
            return  # the next working cycle reads them first
        self.config_entry.async_create_background_task(
            self.hass,
            self._async_request_switch_refresh(),
            "bosch_buderus_heating_cloud_switch_read",
        )

    def _read_circuit_soon(self, path: str) -> None:
        """After a confirmed write, slower cloud copies of the same circuit are
        read with the next regular read of their group, as before O45."""
        from .local_selection import write_scope

        scope = write_scope(path)
        for item in self._local_served:
            if item == scope or item.startswith(scope + "/"):
                self._local_served[item] = 0.0

    @callback
    def _schedule_validity_refresh(self) -> None:
        """Re-evaluate entities when the next reading expires, without a request."""
        if not self._listeners or self.hass.is_stopping:
            self._cancel_validity_timer()
            return
        now = dt_util.utcnow()
        due = min(
            (
                snapshot.last_success + limit
                for snapshot in (self.data or {}).values()
                if (
                    snapshot.available
                    or (
                        not snapshot.ended
                        and _transient_failure(snapshot.last_error_category)
                    )
                )
                and (limit := self.validity_limit(snapshot)) is not None
                and snapshot.last_success + limit >= now
            ),
            default=None,
        )
        # The fault entities end a held state the same way.
        held_until = self.faults.held_until()
        if held_until is not None and held_until >= now:
            due = held_until if due is None else min(due, held_until)
        if (
            due is not None
            and due == self._validity_due
            and self._validity_unsub is not None
        ):
            return  # O14: the armed timer already fires at this time
        self._cancel_validity_timer()
        if due is not None:
            self._validity_due = due
            self._validity_unsub = async_track_point_in_utc_time(
                self.hass, self._validity_reached, due + VALIDITY_TIMER_MARGIN
            )

    @callback
    def _validity_reached(self, _now: datetime) -> None:
        self._validity_unsub = None
        self._validity_due = None
        self.async_update_listeners()

    @callback
    def _cancel_validity_timer(self) -> None:
        self._validity_due = None
        if self._validity_unsub is not None:
            self._validity_unsub()
            self._validity_unsub = None

    @callback
    def _validity_stopped(self, _event: Event) -> None:
        self._validity_stop_unsub = None
        self._cancel_validity_timer()
        self._cancel_zone_follow_up()

    async def async_shutdown(self) -> None:
        # P16c.3: no local reading of the controls after the end.
        self.close_local_controls()
        if self._missing_controls is not None:
            # X149: a new start shows the notice again after its own hour.
            self._missing_controls.clear()
        if self._remove_use_listener is not None:
            self._remove_use_listener()
            self._remove_use_listener = None
        self._cancel_validity_timer()
        self._cancel_zone_follow_up()
        self._zone_follow_up.clear()
        self.confirmation_reads.close()
        if self._validity_stop_unsub is not None:
            self._validity_stop_unsub()
            self._validity_stop_unsub = None
        await super().async_shutdown()

    def diagnostics_summary(self) -> dict[str, object]:
        """Return aggregate runtime state without identifiers or resource values."""
        now = monotonic()
        snapshots = tuple((self.data or {}).values())
        average_duration = (
            self._total_poll_duration_ms / self._polls_total
            if self._polls_total
            else None
        )
        capabilities = self._capability_metrics.values()
        capability_attempts = sum(item.attempts for item in capabilities)
        capability_successful = sum(item.successful for item in capabilities)
        # O94: failed attempts as each path counts them, and the paths whose
        # latest attempt failed (a path may fail several times).
        capability_failed = sum(item.failed for item in capabilities)
        failing_paths = sum(
            item.last_result not in (None, "success") for item in capabilities
        )
        return {
            "last_update_success": self.last_update_success,
            "cloud_hold": self.cloud_hold.diagnostics(monotonic()),
            "last_failed_refresh": self.last_failed_refresh.diagnostics(),
            "polls_total": self._polls_total,
            "poll_failures": self._poll_failures,
            "average_poll_duration_ms": _rounded_duration(average_duration),
            "last_poll_duration_ms": _rounded_duration(self._last_poll_duration_ms),
            "maximum_poll_duration_ms": _rounded_duration(
                self._maximum_poll_duration_ms if self._polls_total else None
            ),
            "p95_poll_duration_ms": _rounded_duration(
                _percentile(self._recent_poll_durations_ms, 0.95)
            ),
            "poll_duration_samples": len(self._recent_poll_durations_ms),
            "poll_interval_seconds": (
                self.update_interval.total_seconds() if self.update_interval else None
            ),
            "polls_longer_than_interval": self._polls_longer_than_interval,
            "cycles_over_budget": self._cycles_over_budget,
            "resources_total": len(snapshots),
            "resources_available": sum(item.available for item in snapshots),
            "resources_unavailable": sum(not item.available for item in snapshots),
            "resources_expired": sum(
                (
                    item.available
                    or (not item.ended and _transient_failure(item.last_error_category))
                )
                and self._expired(item, dt_util.utcnow())
                # FX7R: a collection nothing asks for is no expired reading.
                and item.resource.path not in self._unread_collections
                for item in snapshots
            ),
            "validity_limits_seconds": {
                # Of a measurement; a setting's is the same for the app cloud.
                group.value: interval.total_seconds() * self.read_plan.validity(False)
                for group, interval in self._poll_intervals.items()
            },
            "resources_fresh": sum(
                item.freshness is Freshness.FRESH for item in snapshots
            ),
            "resources_stale": sum(
                item.freshness is Freshness.STALE for item in snapshots
            ),
            "negative_pauses_active": sum(
                until > now for until in self._negative_until.values()
            ),
            "rate_limit_backoff_active": now < self._cloud_backoff_until,
            "rate_limit_events": self._rate_limit_events,
            "rate_limit_events_last_24h": sum(
                now - seen < self.read_plan.rate_limit_window.total_seconds()
                for seen in self._rate_limit_times
            ),
            "energy_counter_resets_detected": self._energy_counter_resets,
            "produced_heat_decreases_detected": self._produced_heat_decreases,
            "unknown_enum_values_detected": sum(
                self._unknown_enum_value_counts.values()
            ),
            "changed_contracts_detected": len(self._contract_changes),
            "circuit_breaker_active": now < self._circuit_open_until,
            "consecutive_gateway_failures": self._gateway_failure_count,
            "polling_profile": self.polling_profile.value,
            "notification_poll_interval_seconds": self._group_interval(
                PollGroup.NOTIFICATIONS
            ).total_seconds(),
            # X78: readings paused after unreadable answers in a row.
            "malformed_reading_pauses": self._malformed_pauses,
            # X150: requests answered by a wave of 406 or of 404 (counts only).
            "answer_waves": {
                "not_acceptable": self._waves["not_acceptable"],
                "not_found": self._waves["not_found"],
            },
            # X55: fault sources of the discovery read again later, and in
            # how many seconds (null: right after a rate limit's pause).
            "fault_sources_waiting": len(self._fault_candidates_pending),
            "fault_sources_retry_in_seconds": (
                max(0, math.ceil(self._fault_candidates_retry_at - now))
                if self._fault_candidates_pending
                and self._fault_candidates_retry_at is not None
                else None
            ),
            # P08-F2: reads without an answer so far; from the fourth on (the
            # discovery and three later reads) the sources no longer count as
            # waiting for an answer.
            "fault_source_reads_without_answer": self._fault_candidate_failures,
            "fault_sources_counted_as_waiting": bool(self._fault_candidates_waiting),
            "capability_attempts": {
                "total": capability_attempts,
                "successful": capability_successful,
                "failed": capability_failed,
                "paths_failing": failing_paths,
                "success_rate_percent": _percentage(
                    capability_successful, capability_attempts
                ),
            },
        }

    def cloud_rate_summary(self) -> dict[str, object]:
        """O41/O45/O51 figures without paths or values, for the diagnostics."""
        return {
            "early_read_paths": sum(
                1 for _, slot in self._slot_plan().values() if slot
            ),
            "local_served_paths": len(self._local_served),
            "local_served_interval_seconds": (
                self.read_plan.paired_interval.total_seconds()
            ),
            "switch_reads_pending": len(self._urgent_reads),
            # SEC-2: explicit refreshes that read everything, those within the
            # minimum gap that read only the controls, and that gap.
            "explicit_refreshes_full": self._explicit_refreshes_full,
            "explicit_refreshes_control_only": self._explicit_refreshes_control_only,
            "explicit_refresh_gap_seconds": self._explicit_refresh_gap(),
            # FX7R: a heat source's collections nothing needs, not read.
            "heat_source_collections_unread": len(self._unread_collections),
            # #131: the radio devices read in turn and the round length;
            # V3: their readings paused after a server error.
            "radio_rotation": {
                **self._radio_round().diagnostics(),
                "server_error_pauses": self._radio_server_error_pauses,
            },
            "controls_slowed_unused": sum(
                1
                for path in self._paths_by_group.get(PollGroup.SLOW, ())
                if (resource := self.resources.get(path)) is not None
                and poll_group(resource, icom=self.control_context().icom)
                is PollGroup.CONTROL
            ),
        }

    def polling_group(self, resource: Resource) -> PollGroup:
        """The group a resource is actually polled in (O51 included)."""
        return self._validity_group(resource)

    def capability_metrics(self, path: str) -> dict[str, object]:
        """Return counters for one resource path."""
        metrics = self._capability_metrics.get(path)
        return (
            metrics.snapshot()
            if metrics is not None
            else CapabilityMetrics().snapshot()
        )

    def resource_pause_remaining_seconds(self, path: str) -> int:
        """Describe a local resource pause without changing the polling state."""
        return max(0, math.ceil(self._negative_until.get(path, 0.0) - monotonic()))

    def record_unknown_enum_value(self, path: str) -> None:
        """Record one distinct undeclared enum value without retaining it."""
        self._unknown_enum_value_counts[path] += 1

    def record_contract_change(self, path: str) -> None:
        """A known reading changed type or unit since discovery (P22)."""
        self._contract_changes[path] += 1

    def unknown_enum_value_count(self, path: str) -> int:
        """Return the number of distinct undeclared enum values seen for a path."""
        return self._unknown_enum_value_counts[path]

    async def _async_update_data_locked(self) -> dict[str, ResourceSnapshot]:
        """Refresh due groups while preventing overlapping gateway polls."""
        if (pause := self.gateway_access.precondition.remaining(monotonic())) > 0:
            # #146: the cloud refused the data (428); no request until the
            # growing pause is over. The cycle is no further failure; marked
            # failed here, a new coordinator (a source start) is not logged as
            # an error by Home Assistant for it.
            self.last_update_success = False
            raise IdleAfterFailure(
                f"The pause after a refusal of the cloud data is active ({pause:.0f} s)"
            )
        if not self.resources:
            return await self._async_discover_data(
                progressive=self.progressive_discovery
            )

        now_monotonic = monotonic()
        if (shared := self._shared_pause_remaining()) > 0:
            # CHAOS-5: the pause of the cloud access (another gateway met the
            # limit) holds this cycle back before any request; no new event.
            self._cloud_backoff_until = max(
                self._cloud_backoff_until, now_monotonic + shared
            )
        if now_monotonic < self._cloud_backoff_until:
            raise UpdateFailed("The cloud rate-limit pause is active")
        if now_monotonic < self._circuit_open_until:
            raise UpdateFailed(
                "The cloud protection pause after gateway errors is active"
            )
        self._follow_collection_needs()
        self.read_cycle.begin(self._next_update, self._poll_intervals, now_monotonic)
        due_groups = tuple(
            group
            for group in self._poll_intervals
            if now_monotonic + POLL_DUE_TOLERANCE_SECONDS
            >= self._next_update.get(group, 0.0)
        )
        if self.read_cycle.unavailable(now_monotonic):
            await self._async_probe_while_unavailable(due_groups, now_monotonic)
        paths_by_group = dict(self._paths_by_group)
        pending_manual = tuple(
            path
            for path, mode_path in self._manual_setpoint_candidates.items()
            if path not in self.resources
            and not is_zone_target(path)  # a zone's series reads it itself
            and _manual_mode_active(mode_path, self.data or {})
        )
        paths_by_group[PollGroup.CONTROL] = (
            *paths_by_group.get(PollGroup.CONTROL, ()),
            *pending_manual,
        )
        # R-07: a program a switch made active, with the programs until read
        # (every program is read with the slow group, ``poll_group``).
        paths_by_group[PollGroup.SLOW] = (
            *paths_by_group.get(PollGroup.SLOW, ()),
            *self._programs_to_find(),
        )
        # L-05: while the gateway loads its system, its status every cycle.
        paths_by_group[PollGroup.FAST] = (
            *paths_by_group.get(PollGroup.FAST, ()),
            *self._system_notice_paths(),
        )
        # O45: a reading that switched back to its cloud value is read now.
        self._update_local_served()
        # Paths of each due group already read in its current period.
        progress = {group: self._progress(group, now_monotonic) for group in due_groups}
        # #131: the radio devices of the live group are read in turn (in
        # their place in the group; read outside its wake-ups after the rest).
        rotation = self._radio_round()
        turn = self._radio_turn(due_groups, now_monotonic)
        in_turn = set(turn)
        candidate_paths = [
            path
            for group in due_groups
            for path in paths_by_group.get(group, ())
            if path not in progress[group]
            and (rotation.device(path) is None or path in in_turn)
            and not self._served_skip(path, now_monotonic)
        ]
        listed = set(candidate_paths)
        candidate_paths += [
            path
            for path in turn
            if path not in listed and not self._served_skip(path, now_monotonic)
        ]
        early = self._early_reads(paths_by_group, due_groups, now_monotonic)
        urgent = tuple(
            path for path in self._urgent_reads if self._follow_up_known(path)
        )
        # A reading read again after a write that no group reads in this
        # cycle: its failure (a server error, no answer in time) is no outage
        # of the gateway; it is not read again in this cycle and comes with
        # its next regular reading.
        regular = {*candidate_paths, *(path for _, path in early)}
        follow_up_only = frozenset(
            path
            for path in urgent
            if path in self._follow_up_pending and path not in regular
        )
        fault_sources = set(paths_by_group.get(PollGroup.NOTIFICATIONS, ()))
        fault_reread = self._fault_reread_due and bool(fault_sources)
        candidate_paths = list(
            dict.fromkeys((*candidate_paths, *(path for _, path in early), *urgent))
        )
        paths = [
            path
            for path in candidate_paths
            if not self._resource_is_paused(path, now_monotonic)
        ]
        if fault_reread and any(path not in fault_sources for path in paths):
            # Read again with a cycle that requests other readings anyway,
            # whether due or not; paused ones stay paused.
            known = set(paths)
            paths += [
                path
                for path in paths_by_group.get(PollGroup.NOTIFICATIONS, ())
                if path in self.resources
                and path not in known
                and not self._resource_is_paused(path, now_monotonic)
            ]
        # Resume work skipped by an interrupted cycle before repeating earlier
        # batches. A consistently failing batch must not starve later resources.
        path_set = set(paths)
        paths = list(
            dict.fromkeys(
                (
                    *[path for path in self._deferred_poll_paths if path in path_set],
                    *paths,
                )
            )
        )
        if probed_paths := self.read_cycle.take_probe(
            now_monotonic, POLL_DUE_TOLERANCE_SECONDS
        ):
            # Plan 3.9: a probe after a failed main cycle reads the failed paths.
            paths += [
                path
                for path in probed_paths
                if path in self.resources and path not in paths
            ]
        if not paths:
            self._main_cycle_failed = not self.last_update_success
            self._cycle_idle = True
            self._advance_groups(due_groups, now_monotonic)
            if not self.last_update_success:
                # B03: nothing confirmed the cloud since the failed cycle; a
                # normal return would report it recovered to Home Assistant.
                raise IdleAfterFailure(
                    "The cloud cycle after a failure requested nothing"
                )
            return dict(self.data or {})

        snapshots = dict(self.data or {})
        successful = 0
        failed_chunks = 0
        gateway_failure = False
        # O82: the error category a whole failed cycle reports.
        failure_category: str | None = None
        cycle_results: list[BatchItemResult] = []
        attempted_paths: set[str] = set()
        interrupted_paths: set[str] = set()
        over_budget = False
        # A request gate held a request back (``RequestDeferred``): not sent.
        deferred = False
        # FAULT-1: the fault sources form the first batch, so the cycle budget
        # never splits them over two cycles. They share it with no other
        # reading, so a failing reading elsewhere never fails them with it.
        # COORD-3: the paths of a batch that failed beside answered ones form
        # their own batches, read last, so they fail no other reading with them.
        # After their state was lost to a failure, the fault sources are read
        # after the others instead: during an outage nothing is sent for them
        # in addition, and the first cycle that answers again reads them.
        faults = [path for path in paths if path in fault_sources]
        failing = [
            path
            for path in paths
            if path in self._failing_batch_paths and path not in fault_sources
        ]
        others = [
            path
            for path in paths
            if path not in self._failing_batch_paths and path not in fault_sources
        ]
        # With a fault read after the others, the fault sources cannot tell
        # them apart either: then only the rest has to be the failing batch.
        probed = set(paths) - fault_sources if fault_reread else set(paths)
        if (
            probed
            and probed <= self._failing_batch_paths
            and (probe := self._outage_probe(paths_by_group, now_monotonic))
        ):
            # COORD-3: only the failing batch is due. Its failure alone cannot
            # tell a broken batch from a cloud outage: one answered reading,
            # read before it, tells them apart.
            others = [probe]
        faults_last = fault_reread and bool(others or failing)
        paths = (
            [*others, *failing, *faults]
            if faults_last
            else [*faults, *others, *failing]
        )
        # I1: an iCom gateway reads smaller batches after a timeout; the
        # fault sources stay one batch (FAULT-1).
        bulk_size = (
            self._icom_bulk.size
            if self._icom_bulk is not None
            else self.read_plan.max_batch
        )
        cycle_timed_out = False
        fault_chunks = tuple(
            chunk_resource_paths(faults, size=self.read_plan.max_batch)
        )
        settings: list[str] = []
        if self.read_cycle.explicit:
            # RV-OA-5a W5: the settings of an explicit refresh form requests of
            # their own, read first; in level low the gate admits only those.
            control = set(paths_by_group.get(PollGroup.CONTROL, ()))
            settings = [path for path in others if path in control]
            others = [path for path in others if path not in control]
        reading_chunks = (
            *chunk_resource_paths(settings, size=bulk_size),
            *chunk_resource_paths(others, size=bulk_size),
            *chunk_resource_paths(failing, size=bulk_size),
        )
        chunks = (
            (*reading_chunks, *fault_chunks)
            if faults_last
            else (*fault_chunks, *reading_chunks)
        )
        bulk_server_errors: list[BatchItemResult] = []
        # P21.6: the gateway answered a reading of this cycle (data or an
        # explicit refusal); only then does a lasting HTTP 500 count.
        gateway_answered = False
        # Requests of follow-up reads alone that failed (``follow_up_only``).
        follow_up_failures = 0
        self._follow_up_only = follow_up_only
        # U-07: before each request a waiting write goes first; the time it
        # takes is not counted against the cycle budget.
        self._open_cycle_reading(snapshots)
        group_of = {
            path: group for group, items in paths_by_group.items() for path in items
        }
        for chunk in chunks:
            await self._give_way_to_writes()
            if (
                attempted_paths
                and monotonic() - now_monotonic - self._cycle_writes.seconds
                >= CYCLE_BUDGET_SECONDS
                and not (faults_last and chunk in fault_chunks)
            ):
                if not over_budget:
                    over_budget = True
                    self._cycles_over_budget += 1
                    _LOGGER.debug(
                        "PointT cycle budget reached; %d readings move to the "
                        "next cycle",
                        len(paths) - len(attempted_paths),
                    )
                if faults_last:
                    continue  # the fault sources read after the others still follow
                break
            attempted_paths.update(chunk)
            self._cycle_writes.requesting(chunk)
            attempted_at = datetime.now(UTC)
            result_source = SnapshotSource.BATCH
            follow_up_chunk = bool(follow_up_only) and follow_up_only.issuperset(chunk)
            # CHAOS-5: a request the pause of the cloud access holds back is
            # no rate limit of the cloud.
            held_back = self._shared_pause_remaining() > 0
            try:
                results = await self._async_read_chunk(
                    chunk, tuple(map(group_of.get, chunk))
                )
            except RequestDeferred:
                # Not sent: as with the cycle budget, the readings keep their
                # values (one interval longer) and come first in the next cycle;
                # no failure counts. An explicit refresh tries its other
                # requests (RV-OA-5a W5: in level low its settings).
                attempted_paths.difference_update(chunk)
                deferred = True
                if self.read_cycle.explicit:
                    self.read_cycle.deferred(chunk, attempted_at)
                    continue
                self.read_cycle.deferred(
                    (path for path in paths if path not in attempted_paths),
                    attempted_at,
                )
                break
            except AuthenticationError as err:
                self._record_chunk_failure(
                    chunk, "authentication_error", SnapshotSource.BATCH
                )
                raise ConfigEntryAuthFailed from err
            except RateLimited as err:
                interrupted_paths.update(chunk)
                failure_category = "rate_limited"
                cycle_results.extend(
                    BatchItemResult(self.gateway.gateway_id, path, 429, error=err)
                    for path in chunk
                )
                self._apply_results(
                    snapshots,
                    tuple(
                        BatchItemResult(self.gateway.gateway_id, path, 429, error=err)
                        for path in chunk
                    ),
                    attempted_at=attempted_at,
                    now_monotonic=now_monotonic,
                    source=SnapshotSource.BATCH,
                    whole_request=True,
                )
                # COORD-5: the pause starts when the cloud answered, which
                # may be a later chunk than the first of this cycle.
                self._activate_rate_limit_backoff(
                    err, monotonic(), counted=not held_back
                )
                failed_chunks += 1
                break
            except PointTError as err:
                if follow_up_chunk and _follow_up_unanswered(err):
                    # A request of follow-up reads alone failed: no outage, no
                    # fallback read; the readings keep their last values
                    # within their validity and come with their groups.
                    follow_up_failures += 1
                    failed = tuple(
                        BatchItemResult(self.gateway.gateway_id, path, None, error=err)
                        for path in chunk
                    )
                    cycle_results.extend(failed)
                    self._apply_results(
                        snapshots,
                        failed,
                        attempted_at=attempted_at,
                        now_monotonic=now_monotonic,
                        source=SnapshotSource.BATCH,
                        whole_request=True,
                        timeout_pause=False,
                        count_server_errors=False,
                    )
                    continue
                interrupted_paths.update(chunk)
                cycle_timed_out = cycle_timed_out or isinstance(err, RequestTimeout)
                cycle_results.extend(
                    BatchItemResult(self.gateway.gateway_id, path, None, error=err)
                    for path in chunk
                )
                self._apply_results(
                    snapshots,
                    tuple(
                        BatchItemResult(self.gateway.gateway_id, path, None, error=err)
                        for path in chunk
                    ),
                    attempted_at=attempted_at,
                    now_monotonic=now_monotonic,
                    source=SnapshotSource.BATCH,
                    whole_request=not isinstance(err, SourceStopped),
                )
                failed_chunks += 1
                failure_category = _pointt_result(err)
                if isinstance(err, SignInUnavailable):
                    # NX-04: the sign-in service did not answer, not the
                    # gateway. No fallback (it needs the same sign-in) and no
                    # count for the gateway breaker; the token manager keeps
                    # the wait before the next sign-in attempt.
                    self._log_sign_in_failure(err)
                    break
                gateway_failure = True
                results = await self._async_core_fallback(chunk)
                self._log_batch_failure(
                    failure_category,
                    fallback_usable=any(item.resource is not None for item in results),
                )
                if not results:
                    break
                result_source = SnapshotSource.FALLBACK

            bulk_item_fallback: tuple[BatchItemResult, ...] = ()
            # P21.9: HTTP 406 for every reading is a short refusal of the
            # gateway, handled like server errors for all readings. X150: so
            # is a 404 for readings that still show a good value, in a request
            # without any data (the gateway had no data for a moment).
            results, wave = without_waves(results, self._wave_held(snapshots, results))
            if wave is not None:
                self._waves[wave] += 1
            # B02: decided before any result is applied or read again.
            gateway_unanswered = _gateway_unanswered(results)
            gateway_answered = gateway_answered or any(
                _answered(item) for item in results
            )
            if result_source is SnapshotSource.BATCH:
                self._log_unusable_bulk_results(results)
                bulk_server_errors.extend(
                    item
                    for item in results
                    # A failed follow-up read is no outage (see below).
                    if _server_error_item(item) and item.path not in follow_up_only
                )
                if not gateway_unanswered and not any(
                    result.status == 429 for result in results
                ):
                    bulk_item_fallback = await self._async_bulk_item_fallback(results)

            # A gateway timeout of the fault sources pauses them only while
            # other readings of this cycle answered: then they are slow
            # themselves. Without such an answer it is an outage, and they are
            # read again as soon as the cloud answers.
            timeout_pause = successful > 0 or fault_sources.isdisjoint(chunk)
            # Read after other readings that answered, the fault sources are
            # slow themselves with any server error or without an answer in
            # time (408, 499), also when all of several failed together:
            # paused, they fail no other cycle.
            pause_slow_faults = (
                faults_last and successful > 0 and not fault_sources.isdisjoint(chunk)
            )
            cycle_results.extend(results)
            follow_up_results = tuple(
                result for result in results if result.path in follow_up_only
            )
            successful += self._apply_results(
                snapshots,
                tuple(result for result in results if result.path not in follow_up_only)
                if follow_up_results
                else results,
                attempted_at=attempted_at,
                now_monotonic=now_monotonic,
                source=result_source,
                pause_readings=not gateway_unanswered,
                timeout_pause=timeout_pause,
                count_server_errors=gateway_answered,
            )
            if follow_up_results:
                # A follow-up read that failed is not paused for being slow
                # and adds to no series of server errors; refusals (403) and
                # missing readings (404) keep their rules.
                successful += self._apply_results(
                    snapshots,
                    follow_up_results,
                    attempted_at=attempted_at,
                    now_monotonic=now_monotonic,
                    source=result_source,
                    pause_readings=not gateway_unanswered,
                    timeout_pause=False,
                    count_server_errors=False,
                )
            if bulk_item_fallback:
                cycle_results.extend(bulk_item_fallback)
                successful += self._apply_results(
                    snapshots,
                    bulk_item_fallback,
                    attempted_at=attempted_at,
                    now_monotonic=now_monotonic,
                    source=SnapshotSource.FALLBACK,
                    timeout_pause=timeout_pause,
                )
            if pause_slow_faults:
                self._pause_slow_fault_sources(
                    results, bulk_item_fallback, fault_sources, now_monotonic
                )
            if result_source is SnapshotSource.BATCH and not gateway_unanswered:
                self._pause_lasting_malformed(
                    results, bulk_item_fallback, now_monotonic
                )
            if any(result.status == 429 for result in results):
                interrupted_paths.update(chunk)
                self._activate_rate_limit_backoff(
                    RateLimited(retry_after=None), monotonic()
                )
                failed_chunks += 1
                break
            if now_monotonic < self._cloud_backoff_until:
                failed_chunks += 1
                break
            if _no_usable_item(results) and not any(
                _answered(item) for item in bulk_item_fallback
            ):
                if follow_up_chunk:
                    # Only follow-up reads, none answered: no outage.
                    follow_up_failures += 1
                    continue
                # No reading of the request answered, nor a single read of
                # one: the gateway did not answer. A single read that answered
                # (a batch with one reading, such as the fault list read
                # alone) lets the cycle read on.
                if successful > 0 and len(results) == 1:
                    self._pause_lone_unanswered_reading(results[0], now_monotonic)
                interrupted_paths.update(chunk)
                failed_chunks += 1
                gateway_failure = True
                break

        self._close_cycle_reading(snapshots)
        self._follow_up_only = frozenset()
        self._log_bulk_server_errors(
            bulk_server_errors,
            answered={
                result.path
                for result in cycle_results
                if result.resource is not None
                or _explicit_client_error(result.status, result.path)
            },
        )
        if attempted_faults := fault_sources & attempted_paths:
            answered = {
                result.path
                for result in cycle_results
                if result.resource is not None
                or _explicit_client_error(result.status, result.path)
            }
            # Read in the cycle that answered again: done, whatever the
            # result (a slow source is paused, others keep their cadence).
            # Read first and not answered: read again after the others.
            self._fault_reread_due = not faults_last and any(
                path not in answered for path in attempted_faults
            )
        self._deferred_poll_paths = tuple(
            path for path in paths if path not in attempted_paths
        )
        # A switched reading was requested once; afterwards its normal rate.
        self._urgent_reads -= attempted_paths
        # Unless a write asked for it while the cycle gave way to it.
        self._urgent_reads |= self._cycle_writes.urgent
        self._follow_up_pending &= self._urgent_reads
        self._check_second_pass(attempted_paths, snapshots)
        if self._icom_bulk is not None:
            # I1: halve once after a timeout; recover after good cycles.
            if cycle_timed_out:
                self._icom_bulk.record_timeout()
            elif not failed_chunks and not follow_up_failures:
                self._icom_bulk.record_good_cycle()
        self._main_cycle_failed = bool(failed_chunks) or any(
            not result.ok
            and result.status not in (403, 404, 406)
            and result.path not in follow_up_only
            for result in cycle_results
        )
        if successful == 0 and (refusal := _precondition_refused(cycle_results)):
            # #146: the cloud refuses the data itself; it is no outage of the
            # gateway (no breaker) but a failed cycle with a longer pause.
            failed_chunks += 1
            failure_category = _refusal_category(refusal)
            self._note_precondition_refused(refusal)
        elif successful > 0 and self.gateway_access.precondition.active:
            self._clear_precondition()
        if not failed_chunks:
            # O81, COORD-3: only a cycle in which every batch answered ends
            # the outage; a later failure then warns again. A batch that keeps
            # failing beside working ones stays one outage.
            self._batch_failure_logged = False
            self._sign_in_failure_logged = False
        for path in () if over_budget or deferred else self._deferred_poll_paths:
            # Readings skipped only for the cycle budget keep their values.
            if (previous := snapshots.get(path)) is not None:
                # No request was made: retain the attempt timestamp and counters.
                snapshots[path] = replace(
                    previous,
                    available=False,
                    freshness=Freshness.STALE,
                    last_error_category="poll_deferred",
                )
        self.faults.record_results(cycle_results)
        self._note_product_type(*product_type_answer(cycle_results))
        self.faults.record_deferred_paths(self._deferred_poll_paths)
        successful_fault_resources = {
            result.path: result.resource
            for result in cycle_results
            if result.resource is not None and is_fault_resource_path(result.path)
        }
        self.faults.process_resources(
            successful_fault_resources,
            successful_paths={
                result.path for result in cycle_results if result.resource is not None
            },
        )
        active = (item.fingerprint for item in self.faults.active)
        if self.read_cycle.codes_changed(active, now_monotonic):
            # Plan 3.9: the settings follow a change of the active faults.
            self._next_update[PollGroup.CONTROL] = now_monotonic

        cycle_failed = successful == 0 and bool(failed_chunks)
        # F: kept for the diagnostics, so a short outage can be traced.
        self.last_failed_refresh.observe(
            (
                (
                    result.path,
                    result.status,
                    _result_category(result.error, result.status),
                )
                for result in cycle_results
                if not result.ok and result.status not in (403, 404, 406)
            ),
            cycle_failed=cycle_failed,
            category=(
                (failure_category or _cycle_failure_category(cycle_results))
                if cycle_failed
                else None
            ),
        )
        # COORD-3: a cycle in which nothing answered fails, also one that read
        # only the batch that failed beside answered ones before; while those
        # wait for their interval, a reading of them is read with it.
        if cycle_failed:
            # The failing batch stays apart: after the outage, its failure
            # alone again fails no other reading (COORD-3).
            # Retain failures without declaring the coordinator healthy. A later
            # cycle with only paused paths must not resurrect old fresh snapshots.
            self.data = snapshots
            if gateway_failure:
                self._record_gateway_failure(now_monotonic)
            failed_paths = interrupted_paths or attempted_paths
            if self.read_cycle.failed(
                [path for path in paths if path in failed_paths], now_monotonic
            ):
                # Plan 3.9: probes read the failed paths; the groups keep their pace.
                self._advance_groups(due_groups, now_monotonic)
            if not self.last_update_success:
                # HA skips listeners after consecutive failures; publish the
                # readings that failed explicitly in this cycle.
                self.async_update_listeners()
            raise UpdateFailed(
                "The cloud returned no usable resources ("
                f"{failure_category or _cycle_failure_category(cycle_results)})"
            )
        if (
            successful == 0
            and not gateway_answered
            and attempted_paths
            and attempted_paths <= follow_up_only
        ):
            # Only follow-up reads, and none answered: as a cycle that
            # requested nothing it ends no outage and no hold (#60); after a
            # failure the failure goes on (B03).
            self._cycle_idle = True
            if not self.last_update_success:
                self.data = snapshots
                raise IdleAfterFailure(
                    "The cloud cycle after a failure read only follow-up "
                    "readings, without an answer"
                )
        confirmed_paths = {
            path
            for path in attempted_paths
            if path in snapshots and snapshots[path].available
        }
        # Local path errors keep their normal cadence. Only an interrupted
        # batch or deferred work should prevent a group from advancing.
        completed_paths = (attempted_paths - interrupted_paths) | confirmed_paths
        for group, path in early:
            # O41: read before its group's deadline; not again until then.
            if path in completed_paths:
                self._spread_progress.setdefault(group, {})[path] = now_monotonic
        if deferred and not attempted_paths:
            # Nothing of this cycle was sent: as a cycle that requested
            # nothing, it ends no outage (#60, B03) and advances no group.
            self._cycle_idle = True
            if not self.last_update_success:
                self.data = snapshots
                raise IdleAfterFailure("The cloud cycle after a failure sent nothing")
            return snapshots
        if successful == 0 and not (over_budget or deferred):
            self._advance_groups(due_groups, now_monotonic)
            return snapshots
        self._record_gateway_recovery(monotonic())
        self.read_cycle.recovered()
        # Paths of a failed batch beside answered ones (COORD-3), read apart
        # with an outage probe only with follow-up reads; the fault sources
        # keep their own batch and order.
        self._failing_batch_paths = frozenset(
            interrupted_paths - completed_paths - fault_sources
            if self.read_plan.follow_up_reads
            else ()
        )
        # Advance complete groups even if a different group was interrupted.
        completed_groups = tuple(
            group
            for group in due_groups
            if all(
                path not in path_set
                or path in completed_paths
                or path in progress[group]
                for path in paths_by_group.get(group, ())
            )
        )
        self._advance_groups(completed_groups, now_monotonic)
        for group in due_groups:
            if group in completed_groups:
                self._budget_progress.pop(group, None)
            elif over_budget or deferred:
                # Remember what this group already got; the rest comes next.
                self._budget_progress.setdefault(group, {}).update(
                    (path, now_monotonic)
                    for path in paths_by_group.get(group, ())
                    if path in completed_paths
                )
            else:
                # COORD-3: a failed batch keeps this group due; the paths it
                # got are not read again before their own interval passed.
                self._interrupted_progress.setdefault(group, {}).update(
                    (path, now_monotonic)
                    for path in paths_by_group.get(group, ())
                    if path in completed_paths
                )
        return snapshots

    def restore_start_counter_path(self, path: str, *, scalar: bool = False) -> None:
        """Remember only bounded, exact leaves from this gateway's registry."""
        if is_start_counter_path(path) and (
            path in self.registered_start_counter_paths
            or len(self.registered_start_counter_paths) < MAX_DISCOVERY_RESOURCES
        ):
            self.registered_start_counter_paths.add(path)
            self.registered_start_counter_shapes.setdefault(path, set()).add(scalar)

    def _merge_start_counter_candidates(self) -> None:
        """Schedule advertised and registered leaves within the normal budget."""
        advertised = {
            path
            for path, report in self.discovery_diagnostics.paths.items()
            if report.source is DiscoveryPathSource.REFERENCE
            and is_start_counter_path(path)
            and report.bulk_result != "not_attempted"
        }
        for path in (*sorted(self.registered_start_counter_paths), *sorted(advertised)):
            if path not in self.resources:
                if not self.startup_data.reserve_discovery((path,)):
                    self._start_counter_recovery_limited = True
                    continue
                # No type or fresh reading is inferred from a failed request.
                self.resources[path] = Resource(path=path)
            report = self.discovery_diagnostics.paths.get(path)
            if report is None or report.discovered:
                continue
            result = report.fallback_result or report.bulk_result
            if result == "http_403" or (
                result == "http_404" and path not in self.registered_start_counter_paths
            ):
                pause = self._refusal_pause(path, 403 if result == "http_403" else 404)
                self._negative_until[path] = monotonic() + pause.total_seconds()

    def start_counter_recovery_diagnostics(self) -> dict[str, object]:
        """Describe recovery coverage without disclosing paths or readings."""
        snapshots = self.data or {}
        return {
            "registered_paths": len(self.registered_start_counter_paths),
            "waiting_for_first_response": sum(
                is_start_counter_path(path) and path not in snapshots
                for path in self.resources
            ),
            "resource_limit_reached": self._start_counter_recovery_limited,
        }

    async def _async_discover_data(
        self, *, announce: bool = True, progressive: bool = False, fresh: bool = False
    ) -> dict[str, ResourceSnapshot]:
        """Discover the bounded tree and use its values as the first snapshot.

        ``announce`` false: the caller reports missing parts itself once it
        kept the earlier ones (START-5). ``progressive``: a first discovery
        that shows what it has found after a time limit (discovery_partial).
        """
        previous = (self.resources, self.data)
        # P07.6: this discovery reads every program that exists now.
        program_search = self._program_search_wanted
        self._program_search_wanted = False
        self._partial_started = monotonic() if progressive else None
        self._partial_shown = False
        try:
            discovered = await self._async_discover_data_once(
                announce=announce, fresh=fresh
            )
        except BaseException:
            if program_search:
                # The programs were not read: the search a program command
                # waits for is not lost.
                self._program_search_wanted = True
                self._program_search_failures += 1
                index = min(self._program_search_failures, len(RECOVERY_SCHEDULE))
                self._program_search_retry_at = (
                    monotonic() + RECOVERY_SCHEDULE[index - 1]
                )
            if self._partial_shown:
                # Nothing of it is a result: a new discovery starts from zero.
                self.resources, self.data = previous
                self._rebuild_poll_groups()
            raise
        else:
            self._program_search_failures = 0
            self._program_search_retry_at = None
            return discovered
        finally:
            self._partial_started = None

    def _partial_allowed(self) -> bool:
        return False

    def _publish_partial(self) -> None:
        """Hook: the partial result is set; whoever shows it may do so now."""

    def _discovery_progress(self, found: dict[str, Resource]) -> None:
        """A block of the first discovery was answered: after the time limit,
        and once the kind of plant is decided, show what was found so far."""
        started = self._partial_started
        if (
            started is None
            or not partial_time_passed(started, monotonic())
            or not self._partial_allowed()
            or not profile_settled(
                self.discovery_diagnostics, found, self.gateway.device_type
            )
        ):
            return
        self._partial_started = monotonic()
        self._partial_shown = True
        self.discovery_diagnostics.partial_publications += 1
        updated_at = datetime.now(UTC)
        self.resources = dict(found)
        self.data = {
            path: ResourceSnapshot(
                resource=resource,
                available=True,
                last_success=updated_at,
                last_attempt=updated_at,
                source=SnapshotSource.DISCOVERY,
            )
            for path, resource in found.items()
        }
        self._rebuild_poll_groups()
        self._publish_partial()
        DataUpdateCoordinator.async_update_listeners(self)

    async def _discover_resources(self, **options: Any) -> dict[str, Resource]:
        """The discovery of this coordinator's access (``fresh``: after a
        firmware change or on request); a subclass may discover its own way."""
        options.pop("fresh", None)
        return await async_discover_resources(
            self.client, self.gateway.gateway_id, **options
        )

    async def _async_discover_data_once(
        self, *, announce: bool, fresh: bool = False
    ) -> dict[str, ResourceSnapshot]:
        held_back = self._shared_pause_remaining() > 0
        try:
            resources = await self._discover_resources(
                fresh=fresh,
                roots=(
                    *sorted(self.registered_start_counter_paths),
                    *ROOT_RESOURCE_PATHS,
                ),
                diagnostics=self.discovery_diagnostics,
                startup_data=self.startup_data,
                gateway=self.gateway,
                rrc_evidence=self.rrc_evidence(),
                # Optional probes may go on outside the shared budget (#131).
                maximum_extra_probes=MAX_EXTRA_PROBES,
                on_progress=self._discovery_progress,
                known_values=_known_probe_values(self),
            )
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            self._activate_rate_limit_backoff(err, monotonic(), counted=not held_back)
            self.last_failed_refresh.cycle_failure("rate_limited")
            raise UpdateFailed(
                "The cloud rate limit was reached during discovery"
            ) from err
        except PointTError as err:
            # No reading of this cycle explains the failure: an older report
            # would name the category of an earlier outage.
            self.last_failed_refresh.cycle_failure(_pointt_result(err))
            raise UpdateFailed("The cloud resources could not be discovered") from err
        finally:
            _keep_module_probes(self)
        leaf_readings = False
        if not resources and (refusal := self.discovery_diagnostics.access_refusal()):
            # X111: an iCom gateway whose roots are all refused with 428 may
            # still answer single readings; they are used if they answer.
            resources = await self._async_probe_leaves(refusal)
            leaf_readings = bool(resources)
        if not resources:
            if refusal := self.discovery_diagnostics.access_refusal():
                # RV1-R5: on single readings, a discovery the roots refuse
                # again with 428 while the probe gets no answer raises no
                # notice and no pause; the single readings in use stay. Only
                # this discovery fails; the roots are checked again an hour
                # later. A changed password (423) is noted as before.
                if not (
                    refusal == PRECONDITION_STATUS
                    and self.gateway_access.leaf_probe.reading_leaves
                    and self.resources
                ):
                    self._note_precondition_refused(refusal)
                self.last_failed_refresh.cycle_failure(_refusal_category(refusal))
                raise UpdateFailed(
                    "The cloud refuses the data of this gateway "
                    f"({_refusal_category(refusal).replace('_', ' ')})"
                )
            self.last_failed_refresh.cycle_failure("unknown")
            raise UpdateFailed("The cloud discovery returned no resources")
        self._clear_precondition()
        # P01-F1: on single readings the roots are checked again every hour.
        if leaf_readings:
            self.gateway_access.leaf_probe.leaves_in_use(monotonic())
        else:
            self.gateway_access.leaf_probe.roots_answer()
        self._note_product_type(
            *discovery_answer(self.discovery_diagnostics.paths, bool(resources))
        )

        successful_resources = dict(resources)
        candidates = tuple(
            path
            for path in fault_resource_candidates(
                successful_resources, device_type=self.gateway.device_type
            )
            if path not in successful_resources
        )
        probe_results: tuple[BatchItemResult, ...] = ()
        self._keep_fault_candidates((), rate_limited=False)
        if candidates:
            try:
                probe_results = await self.client.get_resources_bulk(
                    self.gateway.gateway_id, candidates
                )
            except AuthenticationError as err:
                raise ConfigEntryAuthFailed from err
            except PointTError as err:
                # A rate limit (also one the targeted reads met before): the
                # fault sources are read after the pause. X55: no answer at
                # all (a timeout, a server error): read again later.
                kept = self._keep_fault_candidates(
                    candidates if _unanswered_request(err) else (),
                    rate_limited=isinstance(err, RateLimited),
                )
                self.faults.record_unread_sources(candidates, read_again=bool(kept))
                _LOGGER.warning(
                    "Optional PointT fault-resource discovery failed; "
                    "continuing with the main resource tree"
                )
            else:
                waiting = self._keep_fault_candidates(
                    _unanswered_candidates(candidates, probe_results),
                    rate_limited=bool(_rate_limited_paths(candidates, probe_results)),
                )
                self.faults.record_results(probe_results, read_again=waiting)
                for result in probe_results:
                    if result.resource is not None:
                        successful_resources[result.path] = result.resource

        placeholder_paths = {
            result.path
            for result in probe_results
            if result.resource is None and result.status in (403, 404)
        }
        self.resources = {
            **successful_resources,
            **{
                path: Resource(path=path)
                for path in sorted(placeholder_paths)
                if path not in successful_resources
            },
        }
        self._merge_start_counter_candidates()
        self._room_controller_evidence = {}
        if room_controller_check_complete(self.discovery_diagnostics):
            # The generic heating circuit settings may appear from now on.
            self.room_controller_checked = True
        if discovery_fully_answered(self.discovery_diagnostics):
            # FAULT-2: a required fault source this tree no longer has is gone.
            self.faults.reconcile_discovery(successful_resources)
        self.faults.process_resources(
            {
                path: resource
                for path, resource in successful_resources.items()
                if is_fault_resource_path(path)
            },
            successful_paths={
                path for path in successful_resources if is_fault_resource_path(path)
            },
        )
        for path in successful_resources:
            self._record_capability(path, "success", SnapshotSource.DISCOVERY)
        for result in probe_results:
            if result.resource is None:
                self._record_capability(
                    result.path,
                    _result_category(result.error, result.status),
                    SnapshotSource.DISCOVERY,
                )
                if result.status in (403, 404):
                    pause = self._refusal_pause(result.path, result.status)
                    self._negative_until[result.path] = (
                        monotonic() + pause.total_seconds()
                    )
        self._rebuild_poll_groups()
        now_monotonic = monotonic()
        self._next_update = {
            group: now_monotonic + self._group_interval(group).total_seconds()
            for group in self._poll_intervals
        }
        # Everything was just read: a new period for every path.
        self._spread_progress.clear()
        self._interrupted_progress.clear()
        self._failing_batch_paths = frozenset()
        for path in successful_resources:
            self._urgent_reads.discard(path)
            self._follow_up_pending.discard(path)
            self._note_cloud_read(path, now_monotonic)
        updated_at = datetime.now(UTC)
        snapshots = {
            path: ResourceSnapshot(
                resource=resource,
                available=True,
                last_success=updated_at,
                last_attempt=updated_at,
                source=SnapshotSource.DISCOVERY,
            )
            for path, resource in successful_resources.items()
        }
        self._merge_startup_resources(snapshots)
        # A manual setpoint may be absent during discovery even though
        # the circuit already reports Manual. Attempt bounded recovery.
        for path, snapshot in snapshots.items():
            if (
                path.startswith("/heatingCircuits/")
                and path.endswith("/operationMode")
                and snapshot.resource.value == "manual"
            ):
                self._queue_manual_setpoint_recovery(path, snapshots)
        self._plan_discovery_recovery(successful_resources, announce=announce)
        return snapshots

    def start_from_inventory(
        self,
        resources: dict[str, Resource],
        *,
        reason: str,
        age_seconds: int | None,
        seen: Mapping[str, datetime],
        rate_limit: RateLimited | None = None,
    ) -> None:
        """Start with the stored resources while the cloud does not answer.

        Every entity exists at once but stays unavailable: no stored value is
        shown as current. The normal poll reads the stored paths directly, and
        after the first working cycle a discovery compares the inventory with
        the plant (P46 handles parts that are missing then).
        """
        self.startup_mode = "inventory"
        self._startup_reason = reason
        self._inventory_age_seconds = age_seconds
        self._stored_resources = dict(resources)
        self.resources = dict(resources)
        self._rebuild_poll_groups()
        now_monotonic = monotonic()
        self._next_update = dict.fromkeys(self._poll_intervals, now_monotonic)
        self._spread_progress.clear()
        self._interrupted_progress.clear()
        self._failing_batch_paths = frozenset()
        self.data = {
            path: ResourceSnapshot(
                resource=resource,
                available=False,
                last_success=seen.get(path, datetime.now(UTC)),
                freshness=Freshness.STALE,
                last_error_category="startup_inventory",
                # Never shown as a last good value (P12): only a real answer
                # replaces it, also after a first poll without any answer.
                ended=True,
            )
            for path, resource in resources.items()
        }
        self.last_update_success = False
        self._reconcile_due = now_monotonic
        if rate_limit is not None:
            # The account was rate limited during start-up: keep the brake.
            self._activate_rate_limit_backoff(rate_limit, now_monotonic)

    def stored_resources(self) -> dict[str, Resource]:
        """Resources to build entities from before the first fresh reading."""
        return self._stored_resources

    @contextmanager
    def stored_as_fresh(self) -> Iterator[None]:
        """Decide entity creation as a normal start would, from stored data."""
        self._assume_stored = True
        try:
            yield
        finally:
            self._assume_stored = False

    def assumed_fresh(self, path: str) -> Resource | None:
        return self._stored_resources.get(path) if self._assume_stored else None

    @property
    def assuming_stored(self) -> bool:
        """P71: within ``stored_as_fresh``; an answer worked out there differs."""
        return self._assume_stored

    def _confirm_inventory(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """Once a day, mark stored resources read successfully as current."""
        if self.inventory is None:
            return
        now = monotonic()
        if (
            self._inventory_confirmed_at is not None
            and now - self._inventory_confirmed_at < INVENTORY_CONFIRM_SECONDS
        ):
            return
        fresh = [path for path, item in snapshots.items() if _snapshot_is_fresh(item)]
        if not fresh:
            return
        self._inventory_confirmed_at = now
        self.inventory.confirm(self.gateway.gateway_id, fresh)

    async def _async_firmware_discovery(self) -> dict[str, ResourceSnapshot]:
        """After a firmware change, discover the plant once more (P22)."""
        watch = self.firmware
        watch.attempts += 1
        previous_resources = dict(self.resources)
        previous_data = dict(self.data or {})
        # New firmware: earlier "not found"/"forbidden" pauses no longer hold.
        self._negative_until.clear()
        self._server_error_streak.clear()
        self._malformed_streak.clear()
        try:
            discovered = await self._async_discover_data(announce=False, fresh=True)
        except UpdateFailed:
            self._discovery_cycle_failed = True
            now = monotonic()
            if now < self._cloud_backoff_until:
                watch.attempts -= 1
                watch.postponed += 1
                watch.due = self._cloud_backoff_until
                watch.result = "postponed"
            else:
                watch.failed(now, RECOVERY_SCHEDULE)
            return dict(self.data or {})
        watch.due = None
        watch.result = "success"
        self._keep_previous_resources(previous_resources, previous_data, discovered)
        self.discovery_recovery.announce()
        _LOGGER.info(
            "PointT capabilities checked again after a firmware change: %d resources",
            len(self.resources),
        )
        return discovered

    def _keep_previous_resources(
        self,
        previous_resources: dict[str, Resource],
        previous_data: dict[str, ResourceSnapshot],
        discovered: dict[str, ResourceSnapshot],
    ) -> None:
        """After a further discovery, readings it did not report stay."""
        # P41: a reading the gateway does not report right after its update is
        # kept and polled as before; its own answers decide (404 ends it).
        room = max(0, MAX_DISCOVERY_RESOURCES - len(self.resources))
        kept = dict(
            islice(
                (
                    (path, resource)
                    for path, resource in previous_resources.items()
                    if path not in self.resources
                ),
                room,
            )
        )
        if kept:
            self.resources.update(kept)
            self._rebuild_poll_groups()
            self._kept_after_firmware = set(kept)
            for path in kept:
                if path in previous_data and path not in discovered:
                    discovered[path] = previous_data[path]
                # Polled as before; not also searched as missing (P46), and
                # missing anew later from then on (X149, P85).
                self.discovery_recovery.missing.pop(path, None)
                self.discovery_recovery.since.pop(path, None)
            recovery = self.discovery_recovery
            # START-5: only the parts not kept are missing.
            recovery.initially_missing = len(recovery.missing)
            if recovery.state == "pending" and not recovery.missing:
                recovery.state, recovery._next_due = "complete", None

    def _watch_circuits(
        self, snapshots: Mapping[str, ResourceSnapshot], *, discovery_cycle: bool
    ) -> None:
        """L-26: a circuit list read now with a new entry plans one search.

        A discovery cycle only remembers the entries it read. The search
        waits for the spacing of the watch and for every pause (A6).
        """
        current = circuit_entries(
            {
                path: item.resource
                for path, item in snapshots.items()
                if item.available and item.freshness is Freshness.FRESH
            }
        )
        watch = self.circuit_watch
        if discovery_cycle:
            watch.remember(current)
        else:
            watch.observe(current)
        now = monotonic()
        if not watch.may_plan(now):
            return
        state = self.request_rescan()
        if state == "planned":
            watch.planned(now)
        elif state == "running":
            # A discovery is already on its way; it reads the lists itself.
            watch.pending = False

    def rescan_state(self) -> str:
        """A6: whether a requested discovery can be planned now.

        ``ready``, ``paused`` (a cloud or protection pause holds),
        ``running`` (a discovery is already planned or running) or
        ``unavailable`` (the cloud does not answer now).
        """
        now = monotonic()
        if (
            self._cloud_auth_required()
            or self._cloud_source_stopped()
            or not self.last_update_success
        ):
            return "unavailable"
        shared = getattr(getattr(self.client, "backoff", None), "remaining", 0.0)
        shared = shared if isinstance(shared, int | float) else 0.0
        if (
            max(self._cloud_backoff_until - now, shared) > 0
            or now < self._circuit_open_until
        ):
            return "paused"
        if (
            self._rescan_due is not None
            or self.rescan_result == "running"
            or self.firmware.due is not None
            or self._reconcile_due is not None
        ):
            return "running"
        return "ready"

    def request_rescan(self) -> str:
        """A6: search the plant again with the next regular cycle.

        Within the normal cloud limits: the discovery waits for a pause and
        keeps every reading it does not report (no entity is removed).
        Returns ``planned`` or the reason it is refused (``rescan_state``).
        """
        state = self.rescan_state()
        if state != "ready":
            return state
        self._rescan_due = monotonic()
        self.rescan_result = "planned"
        return "planned"

    async def _async_rescan(self) -> dict[str, ResourceSnapshot]:
        """A6: the requested discovery, like the one after a firmware change."""
        self._rescan_due = None
        self.rescan_result = "running"
        previous_resources = dict(self.resources)
        previous_data = dict(self.data or {})
        self._negative_until.clear()
        self._server_error_streak.clear()
        self._malformed_streak.clear()
        try:
            discovered = await self._async_discover_data(announce=False, fresh=True)
        except UpdateFailed:
            self._discovery_cycle_failed = True
            if monotonic() < self._cloud_backoff_until:
                # A pause moves the discovery; it is not lost.
                self._rescan_due = self._cloud_backoff_until
                self.rescan_result = "postponed"
            else:
                self.rescan_result = "failed"
            return dict(self.data or {})
        self.rescan_result = "success"
        self._keep_previous_resources(previous_resources, previous_data, discovered)
        self.discovery_recovery.announce()
        _LOGGER.info(
            "PointT discovery completed on request: %d resources", len(self.resources)
        )
        return discovered

    async def _async_reconcile(self) -> dict[str, ResourceSnapshot]:
        """After a start with the inventory, discover the plant once."""
        self._reconcile_attempts += 1
        try:
            discovered = await self._async_discover_data()
        except UpdateFailed:
            self._discovery_cycle_failed = True
            now = monotonic()
            if now < self._cloud_backoff_until:
                # A rate limit moves the discovery; it does not use an attempt.
                self._reconcile_attempts -= 1
                self._reconcile_postponed += 1
                self._reconcile_due = self._cloud_backoff_until
                self._reconcile_result = "postponed"
            else:
                index = min(self._reconcile_attempts, len(RECOVERY_SCHEDULE)) - 1
                self._reconcile_due = now + RECOVERY_SCHEDULE[index]
                self._reconcile_result = "failed"
            return dict(self.data or {})
        self._reconcile_due = None
        self._reconcile_result = "success"
        self._stored_resources = {}
        # This discovery also checked the capabilities of a changed firmware.
        self.firmware.due = None
        _LOGGER.info(
            "PointT discovery completed after starting with the saved inventory"
        )
        return discovered

    def startup_inventory_diagnostics(self, now: float) -> dict[str, object]:
        """How this gateway started, without identifiers or values."""
        return {
            "mode": self.startup_mode,
            "reason": self._startup_reason,
            "inventory_age_hours": (
                self._inventory_age_seconds // 3600
                if self._inventory_age_seconds is not None
                else None
            ),
            "discovery_attempts": self._reconcile_attempts,
            "discovery_postponed": self._reconcile_postponed,
            "discovery_result": self._reconcile_result,
            "next_discovery_in_seconds": (
                max(0, math.ceil(self._reconcile_due - now))
                if self._reconcile_due is not None
                else None
            ),
        }

    def _drop_kept_resource(self, path: str) -> None:
        """A reading kept after a firmware update that now answers 404."""
        self._kept_after_firmware.discard(path)
        if self.resources.pop(path, None) is not None:
            self._rebuild_poll_groups()

    def _rebuild_poll_groups(self, unread: frozenset[str] | None = None) -> None:
        self._icom_marker_paths = None
        self._unread_collections = (
            self._collections_not_needed() if unread is None else unread
        )
        self._paths_by_group = {
            group: tuple(
                path
                for path, resource in self.resources.items()
                if path not in self._unread_collections
                and (self.offered_path is None or self.offered_path(path))
                and self._poll_group(resource) is group
            )
            for group in self._poll_intervals
        }

    def _collections_not_needed(self, *, remember: bool = False) -> frozenset[str]:
        """FX7R: the heat source's collections of heating and hot water that
        neither an entity nor a calculation needs (``counter_reads``).
        ``remember``: one that may have an entity now stays read for the
        rest of the run (only judged in a cycle, on complete readings). In
        doubt (the decision fails) everything is read."""
        try:
            shown, unread = collection_needs(self)
        except Exception:  # reading as usual is the safe answer
            _LOGGER.debug(
                "Working out the unneeded counter reads failed", exc_info=True
            )
            return frozenset()
        if remember:
            self._needed_collections.update(shown)
        return unread - self._needed_collections

    def _follow_collection_needs(self) -> None:
        """FX7R: once per cycle; a collection needed again is read at once."""
        unread = self._collections_not_needed(remember=True)
        if unread != self._unread_collections:
            self._urgent_reads.update(self._unread_collections - unread)
            self._rebuild_poll_groups(unread)

    def rrc_evidence(self) -> tuple[str, ...]:
        """C8: what the current and the stored readings show of an RRC 2.0
        room controller; empty for every other gateway."""
        stored = (
            self.inventory.resources(self.gateway.gateway_id)
            if self.inventory is not None
            else {}
        )
        return profile_evidence(self.gateway.device_type, {**stored, **self.resources})

    def _expected_resources(self) -> dict[str, Resource]:
        """The inventory's parts the active access offers (Plan 3.5: filtered
        once, here; the search and the missing controls inherit it)."""
        if self.inventory is None:
            return {}
        return self.view_capabilities.gateway.offered(
            self.inventory.resources(self.gateway.gateway_id)
        )

    def _missing_reason(self, path: str) -> str:
        report = self.discovery_diagnostics.paths.get(path)
        if report is None:
            return "not_referenced"
        return report.fallback_result or report.bulk_result

    def _plan_discovery_recovery(
        self, discovered: dict[str, Resource], *, announce: bool = True
    ) -> None:
        """Compare with the parts known before and plan a bounded search (P46)."""
        reference = self._expected_resources()
        self.firmware.compare_with_last_start(
            firmware_values(reference), firmware_values(discovered)
        )
        missing = {
            path: self._missing_reason(path)
            for path in reference
            if path not in self.resources
            and path != LICENSE_PATH
            and not is_startup_path(path)
        }
        # X148: these were read before; they are searched beyond the schedule.
        known = tuple(missing)
        # Without a stored inventory (first start, upgrade), a root that ended
        # with a temporary error is searched again as well. With an inventory,
        # a root never seen before is not expected.
        for root in () if reference else ROOT_RESOURCE_PATHS:
            if root in self.resources or root in missing:
                continue
            reason = self._missing_reason(root)
            if self.discovery_diagnostics.paths.get(root) is not None and (
                is_transient_result(reason)
            ):
                missing[root] = reason
        # X128: the late reads (below refused sections, the readings the cloud
        # does not list, the targeted reads) that a failed request left
        # unread are searched again on the same schedule, not only after the
        # next start. A part known before keeps its own rule.
        self._late_search = set()
        for path in self.discovery_diagnostics.late_unread:
            if (
                path in self.resources
                or path in missing
                or path == LICENSE_PATH
                or is_startup_path(path)
                or not _late_unanswered(reason := self._missing_reason(path))
            ):
                continue
            missing[path] = reason
            self._late_search.add(path)
        # #113 (RRC-01): RRC zones without their program list offer no program
        # selection. A list that failed or was not read is searched again on
        # its own, within the same bounded schedule as every other part.
        if (
            program_list_expected(self.resources)
            and PROGRAM_LIST not in self.resources
            and PROGRAM_LIST not in missing
        ):
            missing[PROGRAM_LIST] = self._missing_reason(PROGRAM_LIST)
        if self.rrc_evidence():
            # C8: an RRC controller reads only its device list and firmware
            # leaves below /devices; parts an earlier release read there are
            # neither searched nor expected any more.
            outside = [
                path
                for path in missing
                if path.startswith("/devices/")
                and not in_device_scope(path, self.resources.get(DEVICE_LIST))
            ]
            for path in outside:
                del missing[path]
            if outside and self.inventory is not None:
                self.inventory.forget(self.gateway.gateway_id, outside)
            # The device list is the only source of the radio devices: a
            # list that got no answer is searched again like the program list.
            if (
                DEVICE_LIST not in self.resources
                and DEVICE_LIST not in missing
                and is_transient_result(reason := self._missing_reason(DEVICE_LIST))
            ):
                missing[DEVICE_LIST] = reason
            # VER-01: so is an event list the controller names; until it
            # reads, the calendar writes nothing.
            for path in EVENT_LIST_PATHS:
                listed = self.discovery_diagnostics.paths.get(path)
                if (
                    listed is not None
                    and listed.source is DiscoveryPathSource.REFERENCE
                    and path not in self.resources
                    and path not in missing
                    and is_transient_result(reason := self._missing_reason(path))
                ):
                    missing[path] = reason
        if self.inventory is not None:
            self.inventory.record(
                self.gateway, discovered, origin=self.inventory_origin
            )
        self._unoffered = unoffered_settings(
            self.hass,
            self._config_entry.entry_id,
            self.gateway.gateway_id,
            {
                path: not report.discovered
                and not _late_unanswered(report.fallback_result or report.bulk_result)
                for path, report in self.discovery_diagnostics.paths.items()
            },
        )
        self.discovery_recovery.plan(
            missing,
            len(reference),
            monotonic(),
            announce=announce,
            late=self._late_search,
            known=known,
            offered=self.offered_path,
        )

    async def _async_recover_missing(
        self, snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """Search the missing subtrees once, after this cycle's poll."""
        recovery = self.discovery_recovery
        now_monotonic = monotonic()
        if recovery.known and self.inventory is not None:
            # X148: a part not seen within the age limit of the inventory is
            # no longer expected, and no longer searched after the schedule
            # (P79: nor every hour during it).
            expected = self._expected_resources()
            recovery.expire([path for path in recovery.missing if path not in expected])
            if not recovery.missing:
                self._forget_ended()
                return
            if not recovery.due(now_monotonic):
                # P79: the hourly search was for that part only.
                return
        budget = MAX_DISCOVERY_RESOURCES - len(self.resources)
        if (
            len(self.resources) > MAX_DISCOVERY_RESOURCES
            or self.discovery_diagnostics.extra_probes_requested > 0
        ):
            # The start read beyond the shared budget with its allowance
            # (#131): the search for the missing parts has the same bound.
            budget += MAX_EXTRA_PROBES
        if budget <= 0:
            self._give_up_recovery("resource_limit")
            return
        report = DiscoveryDiagnostics()
        held_back = self._shared_pause_remaining() > 0
        try:
            found = await self._discover_resources(
                # P79: between two steps of the schedule only the parts known
                # before, all in one search.
                roots=recovery.roots(now_monotonic),
                maximum_resources=budget,
                diagnostics=report,
                # Start-up values are queued, not read, within the shared budget.
                startup_data=self.startup_data,
                gateway=self.gateway,
                rediscovery=True,
                rrc_evidence=self.rrc_evidence(),
            )
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            # The poll already succeeded; the brake applies from the next cycle.
            self._activate_rate_limit_backoff(err, monotonic(), counted=not held_back)
            recovery.postpone(limited_at=now_monotonic)
            self._forget_ended()
            return
        except PointTError as err:
            if _connection_problem(err) or isinstance(err, ServiceUnavailable):
                # No answer is no result: the search is repeated later without
                # using up an attempt (P41).
                recovery.postpone(now_monotonic)
                self._forget_ended()
                return
            recovery.finish((), now_monotonic, result=_result_category(err, None))
            if recovery.state == "given_up":
                self._forget_given_up()
            self._forget_ended()
            return
        found = {
            path: resource
            for path, resource in found.items()
            if not is_startup_path(path) and path != LICENSE_PATH
        }
        added = {
            path: resource
            for path, resource in found.items()
            if path not in self.resources
        }
        if added:
            self.resources.update(added)
            self._rebuild_poll_groups()
            updated_at = datetime.now(UTC)
            for path in added:
                self._record_capability(path, "success", SnapshotSource.DISCOVERY)
            # The listeners of every platform add entities for fresh resources.
            snapshots.update(
                {
                    path: ResourceSnapshot(
                        resource=resource,
                        available=True,
                        last_success=updated_at,
                        last_attempt=updated_at,
                        source=SnapshotSource.DISCOVERY,
                    )
                    for path, resource in added.items()
                }
            )
            faults = {
                path: resource
                for path, resource in added.items()
                if is_fault_resource_path(path)
            }
            if faults:
                self.faults.process_resources(faults, successful_paths=set(faults))
            for path, resource in added.items():
                if (
                    path.startswith("/heatingCircuits/")
                    and path.endswith("/operationMode")
                    and resource.value == "manual"
                ):
                    self._queue_manual_setpoint_recovery(path, snapshots)
        if self.inventory is not None and found:
            self.inventory.record(self.gateway, found, origin=self.inventory_origin)
        if not self.room_controller_checked:
            # An evidence path the start-up discovery could not read may be
            # answered by this search; the check need not wait for a restart.
            self._room_controller_evidence.update(evidence_answers(report))
            if room_controller_check_complete(
                self.discovery_diagnostics, self._room_controller_evidence
            ):
                self.room_controller_checked = True
        for path in [
            path
            for path in recovery.missing
            if path in self._late_search and path not in found
        ]:
            item = report.paths.get(path)
            if item is not None and not _late_unanswered(
                item.fallback_result or item.bulk_result
            ):
                # X128: the cloud answered the late read without data
                # (refused, not there or another answer about the reading,
                # P61 K5); it is not searched again.
                recovery.drop(path)
        recovery.finish(
            found, now_monotonic, result="success" if found else "nothing_found"
        )
        if recovery.state == "given_up":
            self._forget_given_up()
        self._forget_ended()

    def _keep_fault_candidates(
        self, pending: tuple[str, ...], *, rate_limited: bool
    ) -> tuple[str, ...]:
        """X55: the fault sources of a discovery that are read again later.

        After a rate limit they are read right after its pause, as before;
        without an answer they wait 15 minutes, one hour and six hours, and
        then six hours again without a limit (P08-F2), until they answer or
        the next discovery. Returns the sources that still count as waiting
        for an answer (``_fault_candidates_waiting``).
        """
        delays = self._fault_candidate_delays
        if pending and not rate_limited:
            delay = delays[min(self._fault_candidate_failures, len(delays) - 1)]
            self._fault_candidate_failures += 1
            self._fault_candidates_retry_at = monotonic() + delay.total_seconds()
        elif pending:
            self._fault_candidates_retry_at = None
        self._fault_candidates_pending = pending
        if not pending:
            self._fault_candidates_retry_at = None
            self._fault_candidate_failures = 0
        return self._fault_candidates_waiting

    @property
    def _fault_candidates_waiting(self) -> tuple[str, ...]:
        """P08-F2: the fault sources read again that still count as waiting
        for an answer (Z2-H9): those of the discovery and of the first three
        later reads. From the third later read without an answer on they are
        still read every six hours, but the local error list of an iCom
        gateway no longer waits for them and decides alone."""
        if self._fault_candidate_failures > len(self._fault_candidate_delays):
            return ()
        return self._fault_candidates_pending

    @property
    def _fault_candidate_delays(self) -> tuple[timedelta, ...]:
        """X55: the waits before the later reads of the fault sources."""
        return (self.read_plan.gateway_timeout_pause, *FAULT_CANDIDATE_LATER_DELAYS)

    async def _async_read_fault_candidates(
        self, snapshots: dict[str, ResourceSnapshot]
    ) -> None:
        """Read the fault sources a rate limit kept from the discovery, once
        the pause is over; a further rate limit moves them to a later cycle.
        X55: those without an answer are read once their delay is over."""
        candidates = tuple(
            path
            for path in self._fault_candidates_pending
            if path not in self.resources
        )
        if not candidates:
            self._keep_fault_candidates((), rate_limited=False)
            return
        held_back = self._shared_pause_remaining() > 0
        try:
            results = await self.client.get_resources_bulk(
                self.gateway.gateway_id, candidates
            )
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            # The poll already succeeded; the brake applies from the next cycle.
            self._activate_rate_limit_backoff(err, monotonic(), counted=not held_back)
            return
        except RequestDeferred:
            return  # not sent: they wait for a later cycle
        except PointTError as err:
            waiting = self._keep_fault_candidates(
                candidates if _unanswered_request(err) else (), rate_limited=False
            )
            self.faults.record_unread_sources(candidates, read_again=bool(waiting))
            _LOGGER.debug(
                "Optional PointT fault sources still not read; %s",
                "read again later"
                if self._fault_candidates_pending
                else "continuing without them",
            )
            return
        waiting = self._keep_fault_candidates(
            _unanswered_candidates(candidates, results),
            rate_limited=bool(_rate_limited_paths(candidates, results)),
        )
        self.faults.record_results(results, read_again=waiting)
        added = {
            result.path: result.resource
            for result in results
            if result.resource is not None and result.path not in self.resources
        }
        placeholders = {
            result.path: Resource(path=result.path)
            for result in results
            if result.resource is None
            and result.status in (403, 404)
            and result.path not in self.resources
        }
        now_monotonic = monotonic()
        for result in results:
            if result.resource is not None:
                continue
            self._record_capability(
                result.path,
                _result_category(result.error, result.status),
                SnapshotSource.DISCOVERY,
            )
            if result.status in (403, 404):
                pause = self._refusal_pause(result.path, result.status)
                self._negative_until[result.path] = (
                    now_monotonic + pause.total_seconds()
                )
        if not added and not placeholders:
            return
        self.resources.update({**placeholders, **added})
        self._rebuild_poll_groups()
        updated_at = datetime.now(UTC)
        for path in added:
            self._record_capability(path, "success", SnapshotSource.DISCOVERY)
            self._note_cloud_read(path, now_monotonic)
        snapshots.update(
            {
                path: ResourceSnapshot(
                    resource=resource,
                    available=True,
                    last_success=updated_at,
                    last_attempt=updated_at,
                    source=SnapshotSource.DISCOVERY,
                )
                for path, resource in added.items()
            }
        )
        faults = {
            path: resource
            for path, resource in added.items()
            if is_fault_resource_path(path)
        }
        if faults:
            self.faults.process_resources(faults, successful_paths=set(faults))
        if self.inventory is not None and added:
            self.inventory.record(self.gateway, added, origin=self.inventory_origin)

    @property
    def missing_controls_named(self) -> int:
        """X149: the controls the repair notice names now."""
        notice = self._missing_controls
        return notice.count if notice is not None else 0

    def _note_found_by_read(self) -> None:
        """K2: a missing part that a regular or targeted read (such as the
        setpoint read after a mode change) has answered with a value since
        is found again, as if the search had found it; a single failed read
        later does not name it as missing since the start."""
        recovery = self.discovery_recovery
        if not recovery.missing:
            return
        found = recovery.found_by_read(
            [
                path
                for path in recovery.missing
                if (resource := self.resources.get(path)) is not None
                and holds_value(resource)
            ]
        )
        if found and self.inventory is not None:
            self.inventory.record(
                self.gateway,
                {path: self.resources[path] for path in found},
                origin=self.inventory_origin,
            )

    def _update_setpoint_gap_explanations(
        self,
        snapshots: Mapping[str, ResourceSnapshot],
        now: datetime,
        gaps: Iterable[str],
    ) -> None:
        """#182: account for setpoints the current mode of their heating
        circuit or zone side does not use (``setpoint_gap_explanations``);
        each side follows its own mode."""

        def fresh(path: str) -> object:
            snapshot = snapshots.get(path)
            if snapshot is None or not _snapshot_is_fresh(snapshot):
                return None
            return snapshot.resource.value

        # A mode whose read fails keeps the value last read since the start:
        # one failed read neither hides a notice nor starts the hour again.
        # A mode not offered (any more) or never read since the start
        # explains as before (rule 1).
        read = self._setpoint_modes_read
        for path in [path for path in read if path not in snapshots]:
            del read[path]
        for path, snapshot in snapshots.items():
            if is_side_mode(path) and _snapshot_is_fresh(snapshot):
                read[path] = snapshot.resource.value

        def last_mode(path: str) -> object:
            snapshot = snapshots.get(path)
            if snapshot is None or snapshot.last_error_category in _MODE_GONE:
                return None
            return read.get(path)

        explained, required = setpoint_gap_explanations(
            fresh,
            snapshots,
            gaps,
            icom=self.control_context().icom,
            last_mode=last_mode,
        )

        # Start a new grace period when a setpoint becomes required again.
        for path in explained | (required & self._setpoints_were_explained):
            self._setpoints_explained_at[path] = now

        # A setpoint neither explained nor required keeps its last
        # explanation: it is reported an hour after it. The remembered set
        # only marks the setpoints whose grace period starts again once their
        # mode requires them.
        self._setpoints_were_explained.difference_update(required)
        self._setpoints_were_explained.update(explained)

    def _sync_missing_controls(
        self, snapshots: Mapping[str, ResourceSnapshot] | None = None
    ) -> None:
        """X149: name the controls whose reading has been missing for more than
        an hour in a repair notice; remove it once they are back."""
        self._note_found_by_read()
        missing = self.discovery_recovery.missing_since()
        # R111: also the settings the gateway no longer offers, as long as
        # they stay missing; the inventory may no longer expect them.
        now = dt_util.utcnow()
        self._unoffered_since = {
            path: self._unoffered_since.get(path, now)
            for path in self._unoffered
            if path not in self.resources
        }
        # #138: while the hybrid strategy is not cost, the gateway may offer
        # no energy prices; a missing price counts only from the last time
        # the strategy explained it, so it is named an hour after the switch
        # to cost at the earliest.
        snapshot = (snapshots or {}).get(HYBRID_STRATEGY_PATH)
        strategy = (
            snapshot.resource
            if snapshot is not None
            else self.resources.get(HYBRID_STRATEGY_PATH)
        )
        explained = hybrid_prices_explained(strategy)
        if explained:
            self._prices_explained_at = now
        elif self._prices_were_explained and any(map(counts_as_price, missing)):
            # Switched to cost: the prices come back within minutes, search
            # them soon instead of at the next hourly search.
            self.discovery_recovery.search_soon(monotonic())
        self._prices_were_explained = explained
        missing = price_gaps_from(missing, self._prices_explained_at)
        unoffered = price_gaps_from(self._unoffered_since, self._prices_explained_at)

        # #182: the operating mode may explain missing setpoints.
        current = snapshots if snapshots is not None else (self.data or {})
        self._update_setpoint_gap_explanations(current, now, (*missing, *unoffered))

        missing = gaps_from(missing, self._setpoints_explained_at)
        unoffered = gaps_from(unoffered, self._setpoints_explained_at)

        notice = self._missing_controls
        if not missing and not unoffered and (notice is None or not notice.count):
            return
        if notice is None:
            notice = self._missing_controls = MissingControlsNotice(
                self.hass,
                self._config_entry,
                self.connection_id,
                self.gateway.gateway_id,
            )
        notice.update(
            missing_controls(
                self.hass,
                self._config_entry.entry_id,
                self.gateway.gateway_id,
                missing,
                now,
                unoffered,
            )
        )

    def _forget_ended(self) -> None:
        """X148: parts the search ended without giving up the others (never
        known, or aged out) are no longer expected at the next start."""
        ended = self.discovery_recovery.take_ended()
        if ended and self.inventory is not None:
            self.inventory.forget(self.gateway.gateway_id, ended)

    def _give_up_recovery(self, result: str) -> None:
        self.discovery_recovery.give_up(result)
        self._forget_given_up()

    def _forget_given_up(self) -> None:
        """After a full day of searching, a part is no longer expected.

        Its registry entries stay; a later discovery that finds it again simply
        brings it back. This avoids a warning at every start for parts that
        were removed or exist only in some operating modes.
        """
        if self.inventory is not None:
            self.inventory.forget(
                self.gateway.gateway_id, tuple(self.discovery_recovery.missing)
            )

    def _merge_startup_resources(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """Keep the actual read timestamp, including across automatic setup retries."""
        for read in self.startup_data.cached_reads():
            if read.resource is None or read.last_success is None:
                continue
            path, resource = read.path, read.resource
            if path in snapshots and snapshots[path].last_success >= read.last_success:
                continue
            self.resources[path] = resource
            snapshots[path] = ResourceSnapshot(
                resource=resource,
                available=True,
                last_success=read.last_success,
                last_attempt=read.last_attempt,
                source=SnapshotSource.STARTUP,
            )
        self._paths_by_group = {
            group: tuple(
                path
                for path, resource in self.resources.items()
                if self._poll_group(resource) is group
            )
            for group in self._poll_intervals
        }

    async def async_read_startup_batch(
        self,
        snapshots: dict[str, ResourceSnapshot],
        *,
        budget: float = STARTUP_BUDGET_SECONDS,
    ) -> bool:
        """Apply supplementary results to HA without changing main-poll health."""
        held_back = self._shared_pause_remaining() > 0
        try:
            batch = await self._startup_reader.async_read_batch(
                self.resources.keys(), budget=budget
            )
        except AuthenticationError as err:
            self.startup_session.close()
            raise ConfigEntryAuthFailed from err
        for path, category in batch.outcomes:
            self._record_capability(path, category, SnapshotSource.STARTUP)
        if batch.rate_limit is not None:
            self._activate_rate_limit_backoff(
                batch.rate_limit, monotonic(), counted=not held_back
            )
        if batch.attempted:
            self._merge_startup_resources(snapshots)
            await self._async_prepare_holiday_timezones()
        return batch.attempted

    async def _async_prepare_holiday_timezones(self) -> None:
        """Prepare named zones before publishing resource snapshots to listeners."""
        self.holiday_timezones = await async_resolve_holiday_timezones(
            self.resources, self.holiday_timezones
        )

    async def _async_core_fallback(
        self, chunk: tuple[str, ...]
    ) -> tuple[BatchItemResult, ...]:
        """Read only a small set of essential paths after one batch failure."""
        if not self.read_plan.follow_up_reads:
            return ()
        prioritized = tuple(path for path in _FALLBACK_PRIORITY_PATHS if path in chunk)[
            :MAX_FALLBACK_PATHS
        ]
        return await self._async_single_get_fallback(prioritized)

    async def _async_bulk_item_fallback(
        self, results: tuple[BatchItemResult, ...]
    ) -> tuple[BatchItemResult, ...]:
        """Retry a bounded set of recoverable bulk items with individual GETs."""
        if not self.read_plan.follow_up_reads:
            return ()
        recoverable = tuple(
            (result.path, reason)
            for result in results
            if (reason := result.fallback_reason) is not None
            # #131 V3: a server error of a radio device is not read again in
            # the same cycle; the reading pauses instead.
            and not self._radio_server_error(result)
            # R-07: nor is a program a switch made active and not read yet;
            # its group reads it later.
            and result.path not in self._programs_after_switch.values()
            # Nor a follow-up read after a write: its group reads it.
            and result.path not in self._follow_up_only
        )
        if not recoverable:
            return ()
        reasons = dict(recoverable)
        paths = tuple(path for path, _reason in recoverable)
        selected = tuple(path for path in _FALLBACK_PRIORITY_PATHS if path in paths)
        selected += tuple(path for path in paths if path not in selected)
        selected = selected[:MAX_FALLBACK_PATHS]
        return await self._async_single_get_fallback(
            selected,
            reasons={path: reasons[path] for path in selected},
        )

    async def _async_single_get_fallback(
        self,
        paths: tuple[str, ...],
        *,
        reasons: dict[str, str] | None = None,
    ) -> tuple[BatchItemResult, ...]:
        """Read a bounded, preselected set of paths individually."""
        results: list[BatchItemResult] = []
        for path in paths:
            fallback_reason = (
                reasons.get(path, "batch_failure") if reasons else "batch_failure"
            )
            await self._give_way_to_writes()
            self._cycle_writes.requesting((path,))
            held_back = self._shared_pause_remaining() > 0
            try:
                resource = await self.client.get_resource(
                    self.gateway.gateway_id,
                    path,
                    fallback_reason=fallback_reason,
                )
            except AuthenticationError as err:
                self._record_capability(
                    path, "authentication_error", SnapshotSource.FALLBACK
                )
                raise ConfigEntryAuthFailed from err
            except RequestDeferred:
                break  # not sent: the readings keep their values
            except RateLimited as err:
                self._record_capability(path, "rate_limited", SnapshotSource.FALLBACK)
                self._activate_rate_limit_backoff(
                    err, monotonic(), counted=not held_back
                )
                break
            except ResourceError as err:
                results.append(
                    BatchItemResult(
                        gateway_id=self.gateway.gateway_id,
                        path=path,
                        status=err.status,
                        error=err,
                    )
                )
            except PointTError as err:
                status = err.status if isinstance(err, UnexpectedHttpStatus) else None
                if (
                    isinstance(err, ProtocolError)
                    and not isinstance(err, ResourceOmitted)
                ) or _explicit_client_error(status):
                    # Invalid data or a client error for this very reading ends
                    # it; _apply_results records the capability result (and
                    # keeps a 409 of the variable tariff, P03.2).
                    results.append(
                        BatchItemResult(
                            gateway_id=self.gateway.gateway_id,
                            path=path,
                            status=status,
                            error=err,
                        )
                    )
                    continue
                self._record_capability(
                    path, _pointt_result(err), SnapshotSource.FALLBACK
                )
                if _connection_problem(err):
                    # A clear connection problem: no further single reads.
                    break
                continue
            else:
                results.append(
                    BatchItemResult(
                        gateway_id=self.gateway.gateway_id,
                        path=path,
                        status=200,
                        resource=resource,
                    )
                )
        return tuple(results)

    def _log_unusable_bulk_results(
        self,
        results: tuple[BatchItemResult, ...],
    ) -> None:
        """Log value-free details for bulk items that could not be parsed."""
        self.gateway_access.item_errors.record(results)
        for result in results:
            if result.resource is not None:
                continue
            _LOGGER.debug(
                "Ignoring PointT bulk item %s: status=%s, server_status=%s, "
                "gateway_status=%s, error=%s (%s)%s",
                resource_path_template(result.path),
                result.status,
                result.server_status,
                result.gateway_status,
                type(result.error).__name__ if result.error else "none",
                result.error or "no parsed resource",
                f", details={dict(result.error_details)}"
                if result.error_details
                else "",
            )

    def _system_notice_applies(self) -> bool:
        """L-05: only a PointT heating gateway that is neither a room
        controller nor an iCom gateway."""
        from .device import is_rrc_plant

        return self._icom_bulk is None and not is_rrc_plant(self)

    def _system_notice_paths(self) -> tuple[str, ...]:
        """L-05: the status readings read with every cycle while the gateway
        loads its system or has not detected it."""
        state = self._system_state
        if state is None or not (state.loading or state.not_detected):
            return ()
        return tuple(path for path in WATCHED_PATHS if path in self.resources)

    def _update_system_notice(self, snapshots: dict[str, ResourceSnapshot]) -> None:
        """L-05: show or remove the notice after each cycle; when loading has
        just completed, search the plant again once."""
        readings = {
            path: snapshot.resource
            for path in WATCHED_PATHS
            if (snapshot := snapshots.get(path)) is not None and snapshot.available
        }
        state = (
            system_state(readings) if self._system_notice_applies() else SystemState()
        )
        before = self._system_state
        self._system_state = state
        if before is None or before.notice != state.notice:
            for notice in NOTICES:
                issue_id = repair_id(
                    SYSTEM_NOTICE_ISSUE_PREFIX + notice + "_",
                    self._config_entry,
                    self.connection_id or "",
                    self.gateway.gateway_id,
                )
                if notice == state.notice:
                    ir.async_create_issue(
                        self.hass,
                        DOMAIN,
                        issue_id,
                        data=repair_data(self._config_entry, self.connection_id or ""),
                        is_fixable=False,
                        severity=ir.IssueSeverity.WARNING,
                        translation_key=notice,
                    )
                else:
                    ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        if before is not None and before.loading and state.completed:
            # The system is loaded now: parts that were missing may be there.
            _LOGGER.info("The gateway finished loading the heating system")
            self.request_rescan()

    async def _async_read_tariff_hours(
        self, snapshots: Mapping[str, ResourceSnapshot]
    ) -> None:
        """P11.5: the optimised hours of an iCom heat pump, once a day; not
        during a pause of the cloud access or in a read-only view."""
        if (
            self.read_only_view
            or self._shared_pause_remaining() > 0
            or monotonic() < self._cloud_backoff_until
        ):
            return
        await self.tbso_hours.async_refresh(
            self,
            snapshots,
            on_rate_limit=lambda error: self._activate_rate_limit_backoff(
                error, monotonic()
            ),
        )
        # F-07: the price list of the current day of a K30/K40, once a day.
        await async_read_price_day(
            self,
            on_rate_limit=lambda error: self._activate_rate_limit_backoff(
                error, monotonic()
            ),
        )

    def cloud_signals_apply(self) -> bool:
        """X143: the signals are read on this gateway: a K30/K40 family
        gateway (K30 RF, K40 RF, MX300, MX400) by its reported type, whose
        local access documents them; never an iCom gateway or a room
        controller."""
        from .program_names import k30_k40_gateway

        return k30_k40_gateway(self.gateway.device_type)

    async def _async_read_cloud_signals(self) -> None:
        """X143: the signals the cloud lists, once after the start and then
        daily, one request per cycle; never during a pause of the cloud
        access, in a read-only view or before the discovery."""
        now = monotonic()
        if (
            self.read_only_view
            or not self.resources
            or not self.last_update_success
            or self._shared_pause_remaining() > 0
            or now < self._cloud_backoff_until
            or now < self._circuit_open_until
            or not self.cloud_signals_apply()
        ):
            return
        await self.cloud_signals.async_refresh(
            self.app_client,
            self.gateway.gateway_id,
            now,
            on_rate_limit=lambda error: self._activate_rate_limit_backoff(
                error, monotonic()
            ),
            probe_circuits=self._signal_probe_circuits,
        )

    def _signal_probe_circuits(self) -> tuple[int, ...]:
        """X143 option A (#155): the heating circuits whose known signals are
        read directly when the cloud refuses the list: those with a reading;
        none while a local access of this gateway reads the signals itself."""
        selection = self.local_selection
        if selection is not None and selection.has_local_access:
            return ()
        return tuple(
            sorted(
                {
                    int(match.group(1))
                    for path in self.resources
                    if (match := _PROBE_CIRCUIT.match(path))
                }
            )
        )

    def _update_hybrid_update_notice(self) -> None:
        """P11.9: the repair notice of an XCU hybrid manager on a K30/K40
        whose gateway firmware is older than 14.00.00; removed once the
        condition ends (also when the firmware is no longer known)."""
        required = coordinator_update_required(self) is True
        firmware = None
        if required:
            from .plant_inputs import existing_tracker

            tracker = existing_tracker(self)
            inputs = tracker.last_inputs if tracker is not None else None
            firmware = inputs.gateway_firmware if inputs is not None else None
        state = (required, firmware)
        if state == self._hybrid_update_state:
            return
        self._hybrid_update_state = state
        issue_id = repair_id(
            HYBRID_UPDATE_ISSUE_KEY + "_",
            self._config_entry,
            self.connection_id or "",
            self.gateway.gateway_id,
        )
        if not required:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            data=repair_data(self._config_entry, self.connection_id or ""),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=HYBRID_UPDATE_ISSUE_KEY,
            translation_placeholders={
                "firmware": firmware or "",
                "minimum": HYBRID_UPDATE_MINIMUM,
            },
        )

    def _update_cooling_update_notice(self) -> None:
        """L-10: the repair notice of a heating circuit whose cooling needs a
        newer gateway firmware (``cooling_gateway_update``); removed once
        the pattern is gone after a discovery."""
        circuits = circuits_needing_cooling_update(self.discovery_diagnostics.paths)
        if circuits == self._cooling_update_state:
            return
        self._cooling_update_state = circuits
        issue_id = repair_id(
            COOLING_UPDATE_ISSUE_KEY + "_",
            self._config_entry,
            self.connection_id or "",
            self.gateway.gateway_id,
        )
        if not circuits:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            data=repair_data(self._config_entry, self.connection_id or ""),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=COOLING_UPDATE_ISSUE_KEY,
            translation_placeholders={"circuits": ", ".join(circuits)},
        )

    async def _async_probe_leaves(self, refusal: int) -> dict[str, Resource]:
        """X111: read the single readings of an iCom gateway once, in one bulk
        request, when the cloud refused every root with 428.

        The readings that answer with data become the discovered resources;
        the others stay unread. Only reads: never a write, a password, terms
        of use or a pairing call. A refused discovery runs only after the
        growing pause, so this is at most one request per pause.
        """
        if refusal != PRECONDITION_STATUS or not is_icom_gateway(self.gateway):
            return {}
        probe = self.gateway_access.leaf_probe
        try:
            results = await self.client.get_resources_bulk(
                self.gateway.gateway_id, ICOM_LEAF_PROBE_PATHS
            )
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            self._activate_rate_limit_backoff(err, monotonic())
            probe.record_failure("rate_limited")
            return {}
        except PointTError as err:
            probe.record_failure(_pointt_result(err))
            return {}
        self.gateway_access.item_errors.record(results)
        if any(result.status == 429 for result in results):
            # X122: a rate limit of a single reading pauses the cloud
            # requests like one of the whole request; nothing is used.
            self._activate_rate_limit_backoff(
                RateLimited(retry_after=None), monotonic()
            )
            probe.record_failure("rate_limited")
            return {}
        found = {
            result.path: result.resource
            for result in results
            if result.resource is not None
            and (result.resource.has_value or result.resource.has_values)
        }
        if not any(
            holds_value(resource) or (resource.has_values and resource.values)
            for resource in found.values()
        ):
            # Only null values: no reading with data, the refusal stays.
            found = {}
        probe.record(results, found)
        if found:
            _LOGGER.warning(
                "The cloud refuses the main data of this iCom gateway (HTTP 428); "
                "%d single readings answer and are used. The main data are "
                "checked again every hour; once they answer, everything is read",
                len(found),
            )
        return found

    async def _async_check_roots(self) -> None:
        """P01-F1: while the gateway runs on the single readings of the 428
        probe (X111), read its main paths again once an hour.

        One bulk request of a few roots. When one answers with data, the full
        discovery is planned now (like a requested one, it keeps the single
        readings it does not report). A refusal, a timeout or a rate limit
        leaves the single readings in use until the next check an hour
        later. Waits for every pause; never runs during a discovery.
        """
        probe = self.gateway_access.leaf_probe
        now = monotonic()
        if (
            not probe.root_check_wanted(now)
            or not self.resources
            or not self.last_update_success
            or now < self._cloud_backoff_until
            or now < self._circuit_open_until
            or self._shared_pause_remaining() > 0
            or self._rescan_due is not None
            or self.rescan_result == "running"
        ):
            return
        try:
            results = await self.client.get_resources_bulk(
                self.gateway.gateway_id, ROOT_CHECK_PATHS
            )
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except RateLimited as err:
            self._activate_rate_limit_backoff(err, monotonic())
            probe.record_root_check(monotonic(), "rate_limited")
            return
        except PointTError as err:
            probe.record_root_check(monotonic(), _pointt_result(err))
            return
        self.gateway_access.item_errors.record(results)
        if any(result.status == 429 for result in results):
            # X122: a rate limit of a single root pauses the cloud requests
            # like one of the whole request; no discovery is planned.
            self._activate_rate_limit_backoff(
                RateLimited(retry_after=None), monotonic()
            )
            probe.record_root_check(monotonic(), "rate_limited")
            return
        if any(
            result.resource is not None and result.resource.references
            for result in results
        ):
            # X128: only a root that lists something; an empty list is no
            # data, and a discovery would be refused again.
            probe.record_root_check(monotonic(), "answered")
            self._rescan_due = monotonic()
            self.rescan_result = "planned"
            _LOGGER.info(
                "The cloud answers the main data of this iCom gateway again; "
                "the integration discovers everything now"
            )
            return
        refused = refusal_status(result.status for result in results)
        probe.record_root_check(
            monotonic(), f"http_{refused}" if refused is not None else "no_data"
        )

    def _precondition_issue_id(self) -> str:
        return repair_id(
            PRECONDITION_ISSUE_PREFIX,
            self._config_entry,
            self.connection_id or "",
            self.gateway.gateway_id,
        )

    def _note_precondition_refused(self, status: int = 428) -> None:
        """#146, P01.8: the cloud answers the data of this gateway with 428
        (precondition required) or 423 (device password changed).

        Raises the repair note (once per outage, identical afterwards) and
        sets the next, longer pause. A gateway whose cloud pairing is
        incomplete cannot be helped by asking every minute. The note names
        the app the gateway is paired in.
        """
        precondition = self.gateway_access.precondition
        first = not precondition.active
        pause = precondition.refused(monotonic(), status)
        changed = status == PASSWORD_CHANGED_STATUS
        translation_key = refusal_translation_key(
            status,
            icom=is_icom_gateway(self.gateway),
            user_password_set=self.gateway_access.user_password_set,
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._precondition_issue_id(),
            data=repair_data(self._config_entry, self.connection_id or ""),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=translation_key,
            translation_placeholders={
                "app": app_name(self._configured_brand(), bool(self.rrc_evidence()))
            },
        )
        _LOGGER.log(
            logging.WARNING if first else logging.DEBUG,
            "The cloud refuses the data of a gateway with HTTP %d (%s). Next "
            "request in %.0f minutes (refusal %d in a row)",
            status,
            "the device password was changed"
            if changed
            else "precondition required; the cloud pairing of the gateway may be "
            "incomplete"
            + (
                ", and the gateway list reports no personal password for it"
                if translation_key == PERSONAL_PASSWORD_TRANSLATION_KEY
                else ""
            ),
            pause / 60,
            precondition.failures,
        )

    def _note_product_type(self, status: int | None, answered: bool) -> None:
        """P01.9: the cloud reports a room controller as not supported.

        HTTP 400 on its product type while other paths of the gateway answer
        raises a repair notice; an answer of the product type ends it. A 400
        without any other answer stays the original error.
        """
        if status is None:
            return
        issue_id = repair_id(
            ROOM_CONTROLLER_ISSUE_PREFIX,
            self._config_entry,
            self.connection_id or "",
            self.gateway.gateway_id,
        )
        access = self.gateway_access
        if not_supported(status, answered, bool(self.rrc_evidence())):
            if access.product_type_status != status:
                _LOGGER.warning(
                    "The cloud answers the product type of this room controller "
                    "with HTTP 400 while its other data arrive: it reports the "
                    "device as not supported"
                )
            access.product_type_status = status
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                data=repair_data(self._config_entry, self.connection_id or ""),
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ROOM_CONTROLLER_ISSUE_KEY,
            )
        elif status == 200:
            access.product_type_status = None
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    def _configured_brand(self) -> object:
        """The brand the cloud access was set up with, or None (P01.8)."""
        from .configuration import ConfigurationError
        from .configuration_access import EntryConfiguration
        from .const import CONF_BRAND

        try:
            return (
                EntryConfiguration(self._config_entry, self.connection_id)
                .cloud_data()
                .get(CONF_BRAND)
            )
        except ConfigurationError:
            return None

    def _clear_precondition(self) -> None:
        """Data arrived: the refusal and its repair note end."""
        if self.gateway_access.precondition.cleared():
            _LOGGER.info("The cloud data of the gateway are available again")
        ir.async_delete_issue(self.hass, DOMAIN, self._precondition_issue_id())

    def _apply_results(
        self,
        snapshots: dict[str, ResourceSnapshot],
        results: tuple[BatchItemResult, ...],
        *,
        attempted_at: datetime,
        now_monotonic: float,
        source: SnapshotSource,
        whole_request: bool = False,
        pause_readings: bool = True,
        timeout_pause: bool = True,
        count_server_errors: bool = True,
    ) -> int:
        """Apply partial results without discarding last-good values.

        ``pause_readings`` false: a failure pauses no reading of its own (B02).
        ``timeout_pause`` false: a gateway timeout, or no answer in time (408,
        499), pauses no reading.
        ``count_server_errors`` false: no other reading answered, so an HTTP
        500 neither counts towards nor ends the pause of its reading (P21.6).
        """
        successful = 0
        affected_modes: set[str] = set()
        missing_manual_setpoints: set[str] = set()
        for result in results:
            if (mode_path := _manual_setpoint_mode_path(result.path)) is not None:
                affected_modes.add(mode_path)
            if (
                result.resource is not None
                and (
                    is_null_reading(result.resource)
                    or carries_no_value(result.resource)
                )
                and (known := snapshots.get(result.path)) is not None
                and holds_value(known.resource)
            ):
                # HTTP 200 with a null value, or without any value: no new
                # reading, the last good value stays (as for a path the answer
                # did not contain) and the path stays in its poll group.
                result = null_without_answer(result)
            if result.resource is not None:
                previous = snapshots.get(result.path)
                if previous is not None:
                    resets, decreases = _energy_decreases(
                        previous.resource, result.resource
                    )
                    self._energy_counter_resets += resets
                    self._produced_heat_decreases += decreases
                self._record_capability(result.path, "success", source)
                self._note_cloud_read(result.path, now_monotonic)
                snapshots[result.path] = ResourceSnapshot(
                    resource=result.resource,
                    available=True,
                    last_success=attempted_at,
                    last_attempt=attempted_at,
                    source=source,
                )
                self.resources[result.path] = result.resource
                # CT-C07: a regular reading may confirm an unconfirmed write.
                self.rrc_write_stats.observe(result.resource, now_monotonic)
                self.confirmation_reads.observe(result.resource)
                self.switch_program_write_stats.observe(result.resource, now_monotonic)
                if (
                    result.path in self._manual_setpoint_candidates
                    or is_start_counter_path(result.path)
                    # R-07: a program a switch made active, read for the first time.
                    or result.path in self._programs_after_switch.values()
                ):
                    # Both a targeted read and a later regular read can discover
                    # the value for the first time. Register normal polling once.
                    group = self._poll_group(result.resource)
                    if (
                        group in self._poll_intervals
                        and result.path not in self._paths_by_group.get(group, ())
                    ):
                        self._paths_by_group[group] = (
                            *self._paths_by_group.get(group, ()),
                            result.path,
                        )
                self._negative_until.pop(result.path, None)
                self._server_error_streak.pop(result.path, None)
                self._malformed_streak.pop(result.path, None)
                successful += 1
                continue

            result_category = _result_category(result.error, result.status)
            self._record_capability(result.path, result_category, source)
            if result.status == 404 and (
                is_zone_target(result.path)
                or (
                    result.path.startswith("/heatingCircuits/")
                    and result.path.endswith("/manualRoomSetpoint")
                )
            ):
                missing_manual_setpoints.add(result.path)
            previous = snapshots.get(result.path)
            if previous is not None:
                category = _error_category(result.error, result.status)
                no_answer = _no_answer(result, whole_request=whole_request)
                if no_answer and not _transient_failure(category):
                    category = f"{NO_ANSWER_PREFIX}{category}"
                failed = replace(
                    previous,
                    available=False,
                    last_attempt=attempted_at,
                    freshness=Freshness.STALE,
                    last_error_category=category,
                    consecutive_failures=previous.consecutive_failures + 1,
                    ended=previous.ended or not no_answer,
                )
                snapshots[result.path] = failed
                if pause_readings and (
                    timeout_pause or not no_answer_in_time(result.status)
                ):
                    self._pause_failed_resource(failed, result.status, now_monotonic)
            elif result.status in (403, 404):
                if result.status == 404 and (
                    result.path in self._manual_setpoint_candidates
                    or result.path in self.registered_start_counter_paths
                    or is_season_dependent(result.path)
                    or result.path in self._programs_after_switch.values()
                ):
                    # Registered counters and pending manual targets recover
                    # through their regular groups. A 404 must not introduce
                    # a day-long pause for either established recovery path.
                    # So does a leaf that only some season mode offers, and
                    # (R-07) a program the gateway just named as active.
                    self._negative_until.pop(result.path, None)
                else:
                    pause = self._refusal_pause(result.path, result.status)
                    self._negative_until[result.path] = (
                        now_monotonic + pause.total_seconds()
                    )
            if pause_readings and timeout_pause and count_server_errors:
                self._pause_lasting_server_error(result, now_monotonic)
            _LOGGER.debug(
                "PointT resource unavailable: %s", resource_path_template(result.path)
            )
        for mode_path in sorted(affected_modes):
            self._queue_manual_setpoint_recovery(mode_path, snapshots)
        for setpoint_path in missing_manual_setpoints:
            mode_path = self._manual_setpoint_candidates.get(setpoint_path)
            if mode_path is not None and _manual_mode_active(
                mode_path, snapshots, target_mode(setpoint_path)
            ):
                # Only an absent manual target on a confirmed manual circuit
                # gets this exception. Forbidden-resource pauses remain intact.
                self._negative_until.pop(setpoint_path, None)
        return successful

    def _wave_held(
        self,
        snapshots: Mapping[str, ResourceSnapshot],
        results: tuple[BatchItemResult, ...],
    ) -> frozenset[str]:
        """X150: the readings answered 404 that still show a good value: not
        ended by an explicit answer and within their validity limit. Only
        looked at when enough of them came without any data."""
        paths = [item.path for item in results if item.status == NOT_FOUND]
        if len(paths) < MIN_WAVE_ITEMS or any(
            item.resource is not None for item in results
        ):
            return frozenset()
        now = dt_util.utcnow()
        return frozenset(
            path
            for path in paths
            if (snapshot := snapshots.get(path)) is not None
            and not snapshot.ended
            and holds_value(snapshot.resource)
            and not self._expired(snapshot, now)
        )

    def _record_capability(
        self, path: str, result: str, source: SnapshotSource
    ) -> None:
        metrics = self._capability_metrics.get(path)
        if metrics is None:
            metrics = self._capability_metrics[path] = CapabilityMetrics()
        metrics.record(result=result, source=source)

    def _record_chunk_failure(
        self, paths: tuple[str, ...], result: str, source: SnapshotSource
    ) -> None:
        for path in paths:
            self._record_capability(path, result, source)

    def _pause_failed_resource(
        self,
        snapshot: ResourceSnapshot,
        status: int | None,
        now_monotonic: float,
    ) -> None:
        pause: timedelta | None = None
        if status == 404:
            if snapshot.resource.path in self._kept_after_firmware:
                # Kept only through a firmware update: its own 404 ends it.
                self._drop_kept_resource(snapshot.resource.path)
                return
            # A last-good snapshot proves this resource exists. Retry it at its
            # next group poll; another read after an error is permitted.
            self._negative_until.pop(snapshot.resource.path, None)
            return
        elif (
            status == 403 and snapshot.consecutive_failures >= FORBIDDEN_PAUSE_THRESHOLD
        ):
            # P78: a reading given before waits at most an hour.
            pause = self._refusal_pause(snapshot.resource.path, status)
        elif no_answer_in_time(status):
            # P03.2: no answer in time (408, 499) waits like a gateway timeout.
            pause = self.read_plan.gateway_timeout_pause
        if pause is not None:
            self._negative_until[snapshot.resource.path] = (
                now_monotonic + pause.total_seconds()
            )

    def _refusal_pause(self, path: str, status: int | None) -> timedelta:
        """The pause of a reading the cloud refused (403) or does not have
        (404), as an answer about the reading itself.

        P78 (#166): a reading the plant gave before is refused or missing only
        for now (``KNOWN_READING_PAUSE``); any other keeps its day-long pause.
        """
        pause = FORBIDDEN_PAUSE if status == 403 else NOT_FOUND_PAUSE
        if self._known_reading(path):
            return min(pause, KNOWN_READING_PAUSE)
        return pause

    def _known_reading(self, path: str) -> bool:
        """P78: whether the plant gave this reading before: in this run (any
        successful read or write, also before a further discovery), or as
        the stored inventory knows it (read within its age limit)."""
        metrics = self._capability_metrics.get(path)
        if metrics is not None and metrics.successful:
            return True
        return self.inventory is not None and self.inventory.knows(
            self.gateway.gateway_id, path
        )

    def _pause_lone_unanswered_reading(
        self, result: BatchItemResult, now_monotonic: float
    ) -> None:
        """A reading read in a batch of its own got no answer, nor did its single
        read, while other readings of the cycle answered: it is slow itself.

        It waits like a gateway timeout (15 minutes), so its group does not stay
        due and it is not requested every minute beside a probe. A lasting HTTP
        500 keeps its own count (P21.6). A fault source read like this is paused
        the same way (``_pause_slow_fault_sources``).
        """
        if result.status == 500:
            return
        self._negative_until[result.path] = (
            now_monotonic + self.read_plan.gateway_timeout_pause.total_seconds()
        )

    def _pause_lasting_server_error(
        self, result: BatchItemResult, now_monotonic: float
    ) -> None:
        """P21.6: pause one reading that keeps answering HTTP 500.

        Only answers of a gateway that answered other readings count (the
        caller checks this); a request without any answer says nothing about
        the reading and leaves the count as it is. Another answer of the
        reading ends the series. The pause holds back only this reading.
        """
        if result.status is None:
            return
        if self._radio_server_error(result):
            # #131 V3: a radio device reading pauses after its first server
            # error, without a single read in the same cycle.
            self._server_error_streak.pop(result.path, None)
            self._negative_until[result.path] = (
                now_monotonic + self.read_plan.gateway_timeout_pause.total_seconds()
            )
            self._radio_server_error_pauses += 1
            snapshot = (self.data or {}).get(result.path)
            held = self._radio_held.get(result.path)
            if (
                snapshot is not None
                and (held is None or held[0] != snapshot.last_success)
                and not self._expired(snapshot, dt_util.utcnow())
            ):
                # Only the first pause after a success keeps the value valid:
                # a reading that keeps failing still expires.
                self._radio_held[result.path] = (
                    snapshot.last_success,
                    dt_util.utcnow() + self.read_plan.gateway_timeout_pause,
                )
            return
        if result.status != 500:
            self._server_error_streak.pop(result.path, None)
            return
        streak = self._server_error_streak.get(result.path, 0) + 1
        self._server_error_streak[result.path] = streak
        if streak >= SERVER_ERROR_PAUSE_THRESHOLD:
            self._negative_until[result.path] = (
                now_monotonic + self.read_plan.gateway_timeout_pause.total_seconds()
            )

    def _pause_lasting_malformed(
        self,
        results: tuple[BatchItemResult, ...],
        single_reads: tuple[BatchItemResult, ...],
        now_monotonic: float,
    ) -> None:
        """X78: pause a reading whose answers keep giving no readable value.

        A bulk item with data that cannot be read, or one the bulk answer
        left out, gets a single read in the same cycle. When that gives no
        value either, three cycles in a row, the reading waits like a gateway
        timeout (15 minutes) instead of a single read in every cycle. A value
        ends the series. Meanwhile its value follows the usual rules: data
        that cannot be read has ended it (X92), a left-out reading keeps it
        within its validity limit.
        """
        recovered = {item.path for item in single_reads if item.resource is not None}
        for item in results:
            if item.resource is not None or not isinstance(item.error, ProtocolError):
                continue
            if item.path in recovered:
                self._malformed_streak.pop(item.path, None)
                continue
            streak = self._malformed_streak.get(item.path, 0) + 1
            self._malformed_streak[item.path] = streak
            if streak >= MALFORMED_PAUSE_THRESHOLD:
                self._negative_until[item.path] = (
                    now_monotonic + self.read_plan.gateway_timeout_pause.total_seconds()
                )
                self._malformed_pauses += 1

    def _pause_slow_fault_sources(
        self,
        results: tuple[BatchItemResult, ...],
        single_reads: tuple[BatchItemResult, ...],
        fault_sources: set[str],
        now_monotonic: float,
    ) -> None:
        """Pause fault sources that kept a server error, or got no answer in
        time (408, 499), after answered readings.

        A single read that answered (a value or an explicit client error)
        keeps the source's cadence.
        """
        answered = {
            item.path
            for item in single_reads
            if item.resource is not None
            or _explicit_client_error(item.status, item.path)
        }
        until = now_monotonic + self.read_plan.gateway_timeout_pause.total_seconds()
        for item in results:
            if (
                item.path in fault_sources
                and item.path not in answered
                and _slow_item(item)
            ):
                self._negative_until[item.path] = until

    def _outage_probe(
        self, paths_by_group: dict[PollGroup, tuple[str, ...]], now_monotonic: float
    ) -> str | None:
        """COORD-3: the reading the cloud answered last, outside the failing batch.

        Read beside the failing batch, it shows whether the cloud still
        answers; during an outage it stays the same reading. No fault source
        (their reads keep their own cadence), no reading an explicit answer
        ended and no locally shown reading whose cloud read is not due (O45).
        """
        data = self.data or {}
        probe: tuple[datetime, str] | None = None
        for group, group_paths in paths_by_group.items():
            if group is PollGroup.NOTIFICATIONS:
                continue
            for path in group_paths:
                snapshot = data.get(path)
                if (
                    snapshot is None
                    or snapshot.ended
                    or snapshot.source is SnapshotSource.LOCAL
                    or path not in self.resources
                    or path in self._failing_batch_paths
                    or self._resource_is_paused(path, now_monotonic)
                    or self._served_skip(path, now_monotonic)
                ):
                    continue
                if probe is None or snapshot.last_success > probe[0]:
                    probe = (snapshot.last_success, path)
        return probe[1] if probe is not None else None

    def _resource_is_paused(self, path: str, now_monotonic: float) -> bool:
        until = self._negative_until.get(path)
        if until is None:
            return False
        if now_monotonic >= until:
            del self._negative_until[path]
            return False
        return True

    async def _async_read_chunk(
        self, chunk: Sequence[str], groups: tuple[PollGroup | None, ...]
    ) -> tuple[BatchItemResult, ...]:
        """One bulk query of the cycle with its purpose and mark; an explicit
        refresh of settings alone that the level of the gate does not admit
        as a whole asks again for the settings (RV-OA-5a W5)."""
        with self.read_cycle.request(groups, chunk):
            try:
                return await self.client.get_resources_bulk(
                    self.gateway.gateway_id, chunk
                )
            except RequestDeferred as err:
                subset = self.read_cycle.settings_subset(groups, err)
                if subset is None:
                    raise
                client = cast(SubsetResourceClient, self.client)
                return await client.get_resources_bulk(
                    self.gateway.gateway_id, chunk, subset=subset
                )

    async def _async_probe_while_unavailable(
        self, due_groups: tuple[PollGroup, ...], now_monotonic: float
    ) -> None:
        """Plan 3.9 (RV-OA-5a W1): past the hold limit one read of the probe
        path of the plan replaces each main cycle and the due groups keep
        their pace; nothing else is read in its wake-ups (no probes of failed
        paths, no early or follow-up reads). Once it answers the cycle goes
        on as planned."""
        self._advance_groups(due_groups, now_monotonic)
        if PollGroup.FAST not in due_groups:
            self._cycle_idle = True
            raise IdleAfterFailure("Unavailable: the probe waits for the main interval")
        path = self.read_cycle.take_unavailable_probe()
        assert path is not None  # unavailable only with a probe path
        try:
            with self.read_cycle.request((None,), (path,)):
                results = await self.client.get_resources_bulk(
                    self.gateway.gateway_id, (path,)
                )
        except RequestDeferred as err:
            self._cycle_idle = True
            raise IdleAfterFailure("The gate held the probe back") from err
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed from err
        except PointTError as err:
            self._cloud_refusal(err)
            raise UpdateFailed(
                f"The probe of an unavailable gateway failed ({_pointt_result(err)})"
            ) from err
        if not any(result.ok or result.status in (403, 404, 406) for result in results):
            raise UpdateFailed("The probe of an unavailable gateway got no answer")
        self.read_cycle.recovered()

    def _advance_groups(
        self, groups: tuple[PollGroup, ...], now_monotonic: float
    ) -> None:
        for group in groups:
            self._next_update[group] = (
                now_monotonic + self._group_interval(group).total_seconds()
            )
            # A new period: paths read before this deadline are due again.
            self._spread_progress.pop(group, None)
            self._interrupted_progress.pop(group, None)

    def _progress(self, group: PollGroup, now_monotonic: float) -> set[str]:
        """Paths of a group already read for its current period (O41 slots,
        P41 budget); they wait for the group to complete.

        This holds only while the group keeps making progress: once none of
        its paths was read for one period of the group and one wake-up, the
        group starts over and every path is read again. A group that stays
        incomplete (another of its paths keeps failing) therefore never keeps
        a path unread until its value expires, while a group split over
        several budget-limited cycles still reads each path once. One wake-up
        of slack, because a slot read and the group's own read each fall on
        the first wake-up after their time.

        COORD-3: a path read in a cycle that a failed batch interrupted waits
        only for its own interval: read again from then on, it keeps its pace
        while the failing batch keeps the group due.
        """
        interval = self._group_interval(group).total_seconds()
        interrupted = {
            path
            for path, read_at in self._interrupted_progress.get(group, {}).items()
            if now_monotonic + POLL_DUE_TOLERANCE_SECONDS < read_at + interval
        }
        read = {
            **self._budget_progress.get(group, {}),
            **self._spread_progress.get(group, {}),
        }
        limit = interval + self._tick_seconds
        if not read or now_monotonic - max(read.values()) >= limit:
            return interrupted
        return set(read) | interrupted

    def _group_interval(self, group: PollGroup) -> timedelta:
        interval = self._poll_intervals[group]
        if group is not PollGroup.NOTIFICATIONS or not self.faults.active_faults:
            return interval
        # X78: shorter only while a real fault (fault, critical, unknown) is
        # active, never for maintenance or information notices.
        return min(interval, self.read_plan.active_fault_interval)

    def _slot_plan(self) -> dict[str, tuple[PollGroup, int]]:
        """O41: the slot of each path, planned again when the groups change."""
        key = tuple(self._paths_by_group.items())
        if key != self._poll_slots_key:
            tick = self._tick_seconds
            self._poll_slots = plan_poll_slots(
                self._paths_by_group,
                {
                    group: max(1, round(interval.total_seconds() / tick))
                    for group, interval in self._poll_intervals.items()
                },
                capacity=self.read_plan.max_batch,
                previous=self._poll_slots,
                # FAULT-1: the fault sources only count when read together.
                atomic=(PollGroup.NOTIFICATIONS,),
            )
            self._poll_slots_key = key
        return self._poll_slots

    def _radio_round(self) -> CloudRotation:
        """#131: the turns of the radio devices of the live group, planned
        again when its paths change. Not on an iCom gateway, whose
        ``/devices`` are the devices of its bus, not radio devices."""
        rotation = self._radio_rotation
        interval = self._poll_intervals.get(PollGroup.FAST)
        if interval is None or is_icom_gateway(self.gateway):
            rotation.update((), interval.total_seconds() if interval else 60.0)
        else:
            rotation.update(
                self._paths_by_group.get(PollGroup.FAST, ()), interval.total_seconds()
            )
        return rotation

    def _radio_turn(
        self, due_groups: tuple[PollGroup, ...], now_monotonic: float
    ) -> tuple[str, ...]:
        """#131: the readings of the radio devices to read in this cycle.

        With each wake-up of the live group the devices of the next turn,
        and any device with a reading that is missing or expired without an
        explicit answer that ended it (as after a start or an outage: read at
        once, not only in its turn). One turn per interval of the
        live group. Every device is read when no turn was taken for longer
        than a round and a wake-up (wake-ups were left out, for example
        during a pause) and with an explicit full refresh.
        Readings an interrupted cycle left over come first again.
        Paused readings stay paused (the caller filters them).
        """
        rotation = self._radio_round()
        if not rotation.devices:
            return ()
        devices: tuple[str, ...] = ()
        interval = self._poll_intervals[PollGroup.FAST].total_seconds()
        # The live group is due since longer than a round and a wake-up:
        # wake-ups were left out (a pause of the cloud requests, a long gap
        # after the discovery). A slow cycle never comes near it.
        last = self._radio_turn_at
        # Before the first turn: the live group has been due since longer.
        since = (
            last
            if last is not None
            else self._next_update.get(PollGroup.FAST, now_monotonic)
        )
        resumed = (
            PollGroup.FAST in due_groups
            and now_monotonic - since > rotation.round_seconds + interval
        )
        # One turn per interval of the live group, also while the group stays
        # due (a batch that keeps failing, a cycle over its budget) and with
        # wake-ups shorter than the interval (cloud-friendly profile).
        turn_due = PollGroup.FAST in due_groups and (
            last is None
            or now_monotonic >= last + interval - POLL_DUE_TOLERANCE_SECONDS
        )
        if self._radio_read_all or resumed:
            self._radio_turn_undo = self._radio_turn_state(last, self._radio_read_all)
            self._radio_turn_at = now_monotonic
            if self._radio_read_all:
                rotation.full_reads += 1
            else:
                rotation.catch_up_devices += len(rotation.devices)
            self._radio_read_all = False
            devices = rotation.devices
        elif turn_due:
            self._radio_turn_undo = self._radio_turn_state(last, False)
            self._radio_turn_at = now_monotonic
            turn = set(rotation.take_turn())
            data = self.data or {}
            now = dt_util.utcnow()
            late = {
                device
                for device in rotation.devices
                if device not in turn
                and any(
                    (snapshot := data.get(path)) is None
                    or (not snapshot.ended and self._expired(snapshot, now))
                    for path in rotation.paths(device)
                    if not self._resource_is_paused(path, now_monotonic)
                )
            }
            rotation.catch_up_devices += len(late)
            devices = tuple(
                device
                for device in rotation.devices
                if device in turn or device in late
            )
        left = tuple(
            path
            for path in self._deferred_poll_paths
            if rotation.device(path) is not None
        )
        return tuple(
            dict.fromkeys(
                (
                    *left,
                    *(path for device in devices for path in rotation.paths(device)),
                )
            )
        )

    def _take_back_radio_turn(self) -> None:
        """#131: a failed cycle read none of its turn; the next one takes the
        same turn again, and after an outage longer than a round and a
        wake-up every device is read."""
        undo, self._radio_turn_undo = self._radio_turn_undo, None
        if undo is not None:
            rotation = self._radio_round()
            position, self._radio_turn_at, read_all = undo[:3]
            rotation.turns_taken -= rotation.position - position
            rotation.position = position
            rotation.catch_up_devices, rotation.full_reads = undo[3:]
            self._radio_read_all = self._radio_read_all or read_all

    def _radio_turn_state(
        self, turn_at: float | None, read_all: bool
    ) -> tuple[int, float | None, bool, int, int]:
        """#131: the turn state a failed cycle goes back to."""
        rotation = self._radio_round()
        return (
            rotation.position,
            turn_at,
            read_all,
            rotation.catch_up_devices,
            rotation.full_reads,
        )

    def _radio_server_error(self, result: BatchItemResult) -> bool:
        """#131 V3: a server error (5xx) of a radio device reading read in
        turn (not the bus devices of an iCom gateway, not the room devices of
        a room controller, not the fault lists of the devices)."""
        return (
            result.resource is None
            and result.status is not None
            and 500 <= result.status <= 599
            and self._radio_round().device(result.path) is not None
        )

    def _early_reads(
        self,
        paths_by_group: Mapping[PollGroup, tuple[str, ...]],
        due_groups: tuple[PollGroup, ...],
        now_monotonic: float,
    ) -> tuple[tuple[PollGroup, str], ...]:
        """O41: paths of groups not due yet whose slot is due in this cycle.

        Slot ``s`` is read ``s`` ticks before the group's deadline, once per
        period of the group; the group itself then reads only the rest.
        """
        slots = self._slot_plan()
        tick = self._tick_seconds
        rotation = self._radio_round()
        early: list[tuple[PollGroup, str]] = []
        for group, paths in paths_by_group.items():
            deadline = self._next_update.get(group)
            if group in due_groups or deadline is None:
                continue
            period = round(self._group_interval(group).total_seconds() / tick)
            done = self._progress(group, now_monotonic)
            for path in paths:
                planned = slots.get(path)
                if (
                    planned is None
                    or planned[0] is not group
                    or not 0 < planned[1] < period
                    or path in done
                    or now_monotonic + POLL_DUE_TOLERANCE_SECONDS
                    < deadline - planned[1] * tick
                    or self._served_skip(path, now_monotonic)
                    # #131: a radio device waits for its turn.
                    or rotation.device(path) is not None
                ):
                    continue
                early.append((group, path))
        return tuple(early)

    def _served_skip(self, path: str, now_monotonic: float) -> bool:
        """O45: a locally shown reading whose slower cloud read is not due.

        Its group's read nearest to the due time counts (half an interval
        early at most), so the reads stay in step with the group.
        """
        due = self._local_served.get(path)
        if due is None:
            return False
        if self.read_plan.paired_reads is PairedReads.SKIP_WHILE_LOCAL:
            return True  # Plan 3.9: not read while the local reading is valid
        resource = self.resources.get(path)
        interval = self._scheduled_period(resource) if resource is not None else None
        if interval is None:
            return False
        return now_monotonic + interval.total_seconds() / 2 < due

    def _note_cloud_read(self, path: str, now_monotonic: float) -> None:
        """A successful cloud read: the slower rate counts from here."""
        self._served_left.pop(path, None)
        if path in self._local_served:
            period = self._served_period(path)
            if period is None:
                del self._local_served[path]
            else:
                self._local_served[path] = now_monotonic + period.total_seconds()

    def _record_gateway_failure(self, now_monotonic: float) -> None:
        self._gateway_failure_count += 1
        if self._gateway_failure_count >= self.read_plan.circuit_failures:
            # I1: on an iCom gateway each further opening of one outage
            # pauses longer (5, 10, 20, then 30 minutes).
            pause = (
                self._icom_circuit_pause.next_pause_seconds()
                if self._icom_circuit_pause is not None
                else self.read_plan.circuit_open.total_seconds()
            )
            self._circuit_open_until = now_monotonic + pause
            if self._circuit_outage_since is None:
                # O80: one warning when the breaker opens; while the outage
                # lasts, each further opening is a debug message.
                self._circuit_outage_since = now_monotonic
                _LOGGER.warning(
                    "PointT gateway circuit breaker opened after %d consecutive "
                    "failures; the next attempt follows in %.0f seconds",
                    self._gateway_failure_count,
                    pause,
                )
            else:
                _LOGGER.debug(
                    "PointT gateway circuit breaker opened again after %d "
                    "consecutive failures; the next attempt follows in %.0f seconds",
                    self._gateway_failure_count,
                    pause,
                )

    def _log_sign_in_failure(self, err: SignInUnavailable) -> None:
        """NX-04: warn once per outage that the sign-in service did not answer."""
        if self._sign_in_failure_logged:
            _LOGGER.debug(
                "PointT refresh failed again: the sign-in service did not answer"
            )
            return
        self._sign_in_failure_logged = True
        wait = err.retry_after
        _LOGGER.warning(
            "PointT refresh failed: the sign-in service did not answer%s. The "
            "gateway is not affected by this; the next sign-in attempt follows "
            "by itself. Further failures of this outage are logged at debug level",
            f" (next attempt in about {wait:.0f} seconds)" if wait else "",
        )

    def _log_batch_failure(self, category: str, *, fallback_usable: bool) -> None:
        """O81: warn once per outage; a working fallback is only a debug note."""
        if fallback_usable:
            _LOGGER.debug(
                "PointT batch refresh failed (%s); the bounded core fallback answered",
                category,
            )
            return
        if self._batch_failure_logged:
            _LOGGER.debug(
                "PointT batch refresh failed again (%s); the bounded core "
                "fallback did not answer",
                category,
            )
            return
        self._batch_failure_logged = True
        _LOGGER.warning(
            "PointT batch refresh failed (%s); the bounded core fallback did not "
            "answer either. Further failures of this outage are logged at debug "
            "level",
            category,
        )

    def _log_bulk_server_errors(
        self, items: list[BatchItemResult], *, answered: set[str]
    ) -> None:
        """Warn once per outage when an answered batch request returned
        server errors for readings.

        The outage ends only when each of those readings answered again in a
        later request: a reading that keeps failing (and is paused meanwhile)
        stays one outage.
        """
        ongoing = bool(self._bulk_server_error_paths)
        failing = {item.path for item in items}
        # A reading no longer in the inventory cannot answer again.
        self._bulk_server_error_paths = {
            path
            for path in self._bulk_server_error_paths
            if path not in answered
            and (path in self.resources or path in self._manual_setpoint_candidates)
        } | failing
        count = len(items)
        if not count:
            return
        statuses = ", ".join(sorted({str(item.status) for item in items}))
        if ongoing:
            _LOGGER.debug(
                "PointT answered a batch request again with server errors for "
                "%d readings (HTTP %s)",
                count,
                statuses,
            )
            return
        _LOGGER.warning(
            "PointT answered a batch request, but %d readings came back with "
            "server errors (HTTP %s). Further such answers of this outage are "
            "logged at debug level",
            count,
            statuses,
        )

    def _record_gateway_recovery(self, now_monotonic: float) -> None:
        """Close the breaker after a usable cycle; report a recovered outage once."""
        self._gateway_failure_count = 0
        self._circuit_open_until = 0.0
        if self._icom_circuit_pause is not None:
            self._icom_circuit_pause.reset()
        # The batch warning (O81) ends only with a cycle without a failed
        # batch (COORD-3), not with every usable one.
        since, self._circuit_outage_since = self._circuit_outage_since, None
        if since is not None:
            _LOGGER.info(
                "PointT gateway answers again; the circuit breaker closed after "
                "%.0f seconds",
                max(0.0, now_monotonic - since),
            )
            # X148: after an outage (a power cut of the plant, for example)
            # parts known before may be back; search them again soon.
            self.discovery_recovery.restart(now_monotonic)

    def _shared_pause_remaining(self) -> float:
        """Seconds the pause of the whole cloud access still holds requests."""
        shared = getattr(getattr(self.client, "backoff", None), "remaining", 0.0)
        if isinstance(shared, bool) or not isinstance(shared, int | float):
            return 0.0
        return max(0.0, float(shared))

    def _activate_rate_limit_backoff(
        self, error: RateLimited, now_monotonic: float, *, counted: bool = True
    ) -> None:
        """Pause cloud polling after a rate limit.

        ``counted`` false: the pause of the cloud access held the request back
        before it was sent (CHAOS-5). It pauses this gateway as well, but is
        no event of its own: no count, no warning and no repair.

        P03-F2: the pause of the sign-in service is no rate limit of this
        cloud either: the polling waits for the token, uncounted.

        Plan 3.12: with a request gate as the owner of the pauses
        (``RecoveryPolicy.pause_owner``) the event is only counted.
        """
        owns_pause = self.read_plan.recovery.pause_owner is PauseOwner.COORDINATOR
        if isinstance(error, SignInRateLimited):
            counted = False
        requested = (
            DEFAULT_RATE_LIMIT_BACKOFF.total_seconds()
            if error.retry_after is None
            else error.retry_after
        )
        update_interval = self.update_interval or DEFAULT_RATE_LIMIT_BACKOFF
        delay = min(
            max(requested, update_interval.total_seconds()),
            MAX_RATE_LIMIT_BACKOFF.total_seconds(),
        )
        if not counted:
            if owns_pause:
                self._cloud_backoff_until = max(
                    self._cloud_backoff_until, now_monotonic + delay
                )
            return
        if owns_pause:
            self._cloud_backoff_until = now_monotonic + delay
        self._rate_limit_events += 1
        # CHAOS-5: repeated means within the window; older limits expire.
        self._rate_limit_times.append(now_monotonic)
        window = self.read_plan.rate_limit_window.total_seconds()
        while now_monotonic - self._rate_limit_times[0] >= window:
            self._rate_limit_times.popleft()
        if (
            len(self._rate_limit_times) >= self.read_plan.rate_limit_repair
            # The repair offers the cloud-friendly profile; with it in use
            # already, it would change nothing and only come back.
            and self.polling_profile is not PollingProfile.CLOUD_FRIENDLY
        ):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                repair_id(
                    RATE_LIMIT_ISSUE_PREFIX, self._config_entry, self.connection_id
                ),
                data=repair_data(self._config_entry, self.connection_id),
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="managed_rate_limit"
                if self._config_entry.version == 4
                else "repeated_rate_limit",
            )
        _LOGGER.warning(
            "PointT rate limit reached; cloud polling paused for %.0f seconds",
            delay,
        )


class _ProgramCommand:
    """P07.6: one program command (create, copy or delete). Only a request
    that went out may have changed the programs and asks for a search; a
    command refused before sending (the limit, a changed list, a pending
    write) asks for none."""

    __slots__ = ("_coordinator", "sent")

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self._coordinator = coordinator
        self.sent = False

    def note(self) -> None:
        """The ``on_sent`` of the command's requests."""
        self.sent = True
        self._coordinator.note_rrc_write_sent(PROGRAM_LIST)

    def done(self) -> None:
        if self.sent:
            self._coordinator._rrc_programs_changed()


def _rejection_token(err: WriteValidationError) -> str:
    """S12: a value-free token of why a write was refused before sending."""
    if isinstance(err, ContractRejected):
        return err.reason
    if isinstance(err, ControlUnused):
        return "unused"
    if isinstance(err, ControlLocked):
        return "locked"
    if isinstance(err, RrcWritePending):
        return "pending"
    return "validation"


def _known_probe_values(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, Resource]:
    """The values of the targeted reads' rules that the discovery itself does
    not read: the number of refrigerant circuits, read once after the
    discovery; the last value read, else the one the inventory keeps."""
    found: dict[str, Resource] = {}
    try:
        cached = {
            read.path: read.resource for read in coordinator.startup_data.cached_reads()
        }
        stored = (
            coordinator.inventory.resources(coordinator.gateway.gateway_id)
            if coordinator.inventory is not None
            else {}
        )
        for path in (CIRCUIT_COUNT_PATH,):
            resource = (
                cached.get(path) or coordinator.resources.get(path) or stored.get(path)
            )
            if resource is not None and resource.has_value:
                found[path] = resource
    except Exception:  # a value the rules miss only means no targeted read
        _LOGGER.debug("Values for targeted reads not available", exc_info=True)
    return found


def _late_unanswered(reason: str) -> bool:
    """X128: a late read that got no answer: not sent, a rate limit, no
    answer at all or a temporary error. P61 K5: as in the regular poll, an
    authorization error of the single reading and no answer in time on the
    cloud side (401, 408, 499) are no answer either; a refusal, a missing
    path and every other answer about the reading (403, 404, 406, ...) are."""
    return reason in (
        "not_attempted",
        "pending",
        "rate_limited",
        "http_401",
        "http_408",
        "http_429",
        "http_499",
    ) or is_transient_result(reason)


def _keep_module_probes(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """The results of a discovery's targeted reads go into the plant model's
    stored row (diagnostics only; they never decide a read)."""
    report = getattr(coordinator, "discovery_diagnostics", None)
    results = getattr(report, "module_probe_results", None)
    if results is None:
        return
    try:
        from .plant_inputs import set_probe_results

        set_probe_results(coordinator, results)
    except Exception:  # the stored row never disturbs a discovery
        _LOGGER.debug("Results of targeted reads not kept", exc_info=True)


def _write_cause(error: BaseException) -> BaseException:
    """The error behind a write step that ended unconfirmed or partly done
    (C32): the read-back failure it was raised from, else the error."""
    while isinstance(error, WriteError) and error.__cause__ is not None:
        error = error.__cause__
    return error
