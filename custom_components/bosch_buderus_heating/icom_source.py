"""Run one verified local iCom gateway as a source of readings.

The source reads the paired readings (icom_plan) from the gateway one after
the other and publishes them as a local source state, so the existing source
choice (local_selection) treats them like any other local readings. Writing
stays with the cloud. The gateway is slow and may hang for good after days of
requests, so the access is careful:

* one request at a time, with a gap after each (icom_client);
* each reading has the period of the K40 polling policy, at least the
  configured local interval and never below 120 s;
* a path the gateway does not offer (404, 403) is asked again after a week;
  one that gave a value in this run (or that a survey of the tree answered)
  is missing only for now (X153, #166): it is asked again after 5 and 15
  minutes and then hourly until it answers, and its last value stays until
  it expires; a circuit directory that listed circuits keeps them the same
  way;
* two failed requests in a row (timeout, no connection, no answer of the
  gateway) pause the whole access; each further pause in a row is longer
  (1, 2, 5, 10, 20, 30 minutes) until a reading works again; an overload
  answer (429, 503) pauses for at least its Retry-After;
* a path the gateway answers unusably (a server error, an empty answer, a
  text that is no JSON object) fails alone and is asked again after a
  minute; only six such answers in a row, without any usable one, pause the
  access;
* a wrong password (answers that cannot be decrypted) stops the access for
  good until the passwords are entered again;
* the gateway ID read locally must stay the cloud's gateway ID; it is checked
  at the start, hourly and after every pause. Another gateway stops the access;
* a check that the device at the address refuses (for example 400 or 410)
  pauses the access like a busy gateway; three such checks in a row show a
  repair note that names the address, until the gateway is recognised again.

For a system without a cloud (P16b.1, beta) the access reads none of these
readings itself: the system's view reads the whole tree through it
(``tree_read``), with the same gap, pauses and stop.

P69 (#157): with a cloud, the access also reads a fixed list of readings the
cloud refuses or never reaches (icom_supplements), only while the cloud's
last discovery did not get them, in its own turns and with its own periods;
they feed the cloud's entities of the same paths. Without a cloud the view
reads them with the tree, so the access reads none of them itself.

X146: with and without a cloud, the access surveys the gateway's tree for the
diagnostics (icom_inventory) once after the start and then daily, only while
none of its own reads is due and the system's view has not read for a while.
A survey ends at the first failed connection, a series of unusable answers
or any pause; it never pauses the access for its own sake, never changes a
reading and creates nothing.

Nothing in the diagnostics names a password, a key, an address or an ID.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Protocol, cast

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.util import dt as dt_util

from .configuration import (
    LOCAL_KIND,
    ConfigurationError,
    StoredBinding,
    StoredConnection,
)
from .connection_runtime import ConnectionRuntime, SourceContext
from .const import DOMAIN
from .entity_use import entity_use
from .gateway_identity import GatewayNamespace
from .icom_access import (
    IDENTITY_UNVERIFIED,
    IDENTITY_UUID,
    IDENTITY_VALUES,
    IcomAccess,
    IcomAccessError,
    comparable_id,
    describe_reported_id,
    is_icom_connection,
    load_icom_access,
)
from .icom_client import (
    PATH_FAILURES,
    PATH_PROBLEMS,
    RESET,
    IcomClient,
    IcomError,
    IcomFailure,
    IcomProblem,
    IcomReply,
    failure_kind,
    other_private_password,
)
from .icom_identity import (
    FALLBACK_PATHS,
    PROOF_PATHS,
    Verdict,
    compare,
    fingerprint,
)
from .icom_inventory import TreeInventory, result_code
from .icom_plan import DIRECTORIES, FAULT_PATH, circuit_ids, fault_list, readings
from .icom_supplements import OK as SURVEY_OK
from .icom_supplements import (
    CloudView,
    SupplementReading,
    SupplementReadings,
    expand,
    paced,
    wanted,
)
from .icom_write import LocalWriteStats
from .local_api.catalog import ReadRequest
from .local_api.decoder import decode_resource
from .local_api.errors import LocalResourceError
from .local_api.models import LocalObservation
from .local_polling.inventory import (
    NOT_FOUND_RETRY,
    SEEN_NOT_FOUND_RETRY,
    Freshness,
    ResourceView,
    late_after,
)
from .local_polling.policy import period
from .local_state import LocalCondition, LocalSourceState, forget_validated
from .log_helpers import log_failure
from .pointt.exceptions import InvalidPayload
from .pointt.parsers import parse_resource

_LOGGER = logging.getLogger(__name__)

# The shortest period of any reading, whatever the local interval says.
MIN_INTERVAL = 120
DEFAULT_INTERVAL = 120
# A reading expires after this many periods without a new answer.
EXPIRY_PERIODS = 3
# Reads per round before the state is published and the next round starts.
ROUND_LIMIT = 25
# The longest wait for due work; shorter than the pauses so a closed or
# changed source is noticed.
IDLE_MAX = 30.0
# Pauses of the whole access in a row, in seconds; the last one repeats.
PAUSES = (60.0, 120.0, 300.0, 600.0, 1200.0, 1800.0)
# Failed requests in a row (nothing usable came back) that pause the access.
FAILURES_BEFORE_PAUSE = 2
# Unusable answers of single paths in a row (no usable answer between them)
# that pause the access: the gateway answers, but nothing it says is usable.
PATH_FAILURES_BEFORE_PAUSE = 6
# Answers that cannot be decrypted in a row that stop the access for good;
# a single one (after a restart too) is looked at again after RETRY_SECONDS.
UNDECRYPTABLE_BEFORE_STOP = 2
# Paths whose answer no iCom gateway decrypts with its passwords (all
# surveyed gateways, while their other answers decrypt): a fault of the path,
# never counted for the stop above.
UNDECRYPTABLE_PATHS = frozenset({"/gateway/firmware"})
IDENTITY_PERIOD = 3600.0
# Checks of the gateway in a row that the device at the address refuses
# (failure_kind ADDRESS, for example 400 or 410) before a repair note names
# the address. Each such check pauses the access, the next one follows after
# the pause (one minute, then two): about three minutes after the first
# refusal, never for a single one.
REFUSALS_BEFORE_NOTE = 3
REFUSAL_NOTE = "icom_address_refused"
DISCOVERY_PERIOD = 86400.0
DISCOVERY_RETRY = 900.0
# A reading that failed once is asked again after this long, at most.
RETRY_SECONDS = 60.0
# Condition changes kept for the diagnostics.
CONDITION_CHANGES = 20
# X146: the survey of the tree waits this long after the last read of the
# system's view (or of its controls), so their reads go first.
VIEW_QUIET = 10.0
# P69: how often the list of readings the cloud refuses is worked out again
# from the cloud's discovery (no request).
SUPPLEMENT_PLAN_PERIOD = 60.0
# The ends of a cloud discovery that ran through within its bounds.
_DISCOVERY_ENDS = frozenset({"complete", "depth_limit", "resource_limit"})
# P16b.1: a system without a cloud is read in full by its view (icom_plant)
# through this access. A switch, so the view of the paired readings can come
# back without touching the access.
LOCAL_PLANT_TREE = True
_DOWN = frozenset({LocalCondition.PAUSED, LocalCondition.UNAVAILABLE})
_TRANSPORT = frozenset(
    {
        IcomProblem.CONNECT,
        IcomProblem.TIMEOUT,
        IcomProblem.INVALID_RESPONSE,
    }
)


class IcomTreeUnavailable(Exception):
    """P16b.1: the access cannot read for the system's view now (paused,
    stopped, not confirmed); nothing was sent."""


class _Factory(Protocol):
    hass: HomeAssistant
    entry: ConfigEntry[Any]
    runtime: Callable[[], ConnectionRuntime]


class IcomConnection:
    """The local connection of an iCom gateway (the counterpart of the K40's)."""

    def __init__(
        self, factory: _Factory, identifier: str, record: StoredConnection
    ) -> None:
        self.factory, self.identifier, self.record = factory, identifier, record
        self.sources: dict[str, IcomSource] = {}
        self.closed = False

    async def connect(self) -> None:
        if (
            self.closed
            or self.record.kind != LOCAL_KIND
            or not is_icom_connection(self.record.to_data())
        ):
            raise ConfigurationError("unsupported_connection")

    def source(self, binding_id: str, binding: StoredBinding) -> IcomSource:
        if (
            self.closed
            or binding.connection_id != self.identifier
            or binding.adapter != LOCAL_KIND
        ):
            raise ConfigurationError("local_configuration_changed")
        source = IcomSource(self, binding_id, binding)
        self.sources[binding_id] = source
        return source

    async def close(self) -> None:
        self.closed = True
        await asyncio.gather(*(s.close() for s in tuple(self.sources.values())))


@dataclass(slots=True)
class _Record:
    request: ReadRequest
    due: float
    observation: LocalObservation | None = None
    attempted: bool = False
    last_attempt: float | None = None
    previous_success: float | None = None
    actual_interval: float | None = None
    scheduled_period: int | None = None
    problem: str | None = None
    # The last failed request that gave nothing usable (a fixed code); it does
    # not withdraw a reading before its expiry.
    last_failure: str | None = None
    failures: int = 0
    # The gateway does not offer this path (asked again after a week).
    absent: bool = False
    # X153: the path gave a value in this run (or a survey answered it), so a
    # 404 or 403 is taken as missing only for now.
    seen: bool = False
    # X153: such answers in a row since the last value (the retry stage).
    transient: int = 0


@dataclass(frozen=True, slots=True)
class _Verdict:
    """What an operation asks of the run loop: nothing, a pause or the end."""

    delay: float | None = None
    reason: str | None = None
    stop: bool = False


_OK = _Verdict()
_STOP = _Verdict(stop=True)


@dataclass(frozen=True, slots=True)
class _ServiceView:
    """What the connection status reads of a running source."""

    gateway_pause_seconds: float


class _ServiceSnapshot:
    def __init__(self, source: IcomSource) -> None:
        self._source = source

    def snapshot(self) -> _ServiceView:
        return _ServiceView(self._source.pause_remaining())


class IcomSource:
    def __init__(
        self, connection: IcomConnection, binding_id: str, binding: StoredBinding
    ) -> None:
        self.connection, self.binding_id, self.binding = connection, binding_id, binding
        self.context: SourceContext | None = None
        self.client: IcomClient | None = None
        self._session: aiohttp.ClientSession | None = None
        self._access: IcomAccess | None = None
        self._records: dict[str, _Record] = {}
        self._circuits: dict[str, tuple[str, ...]] = {}
        self._discovery_due = 0.0
        self._identity_at: float | None = None
        # When a check last recognised the gateway (also before a pause): a
        # cloud reading of a static value older than that says nothing about
        # the gateway now (X76).
        self._recognised_at: float | None = None
        self._confirmed = False
        self._condition: LocalCondition | None = None
        self._problem: str | None = None
        self._closed = False
        self._failures_in_row = 0
        self._path_failures_in_row = 0
        self._undecryptable = 0
        # The last undecryptable answer fits an empty private password: the
        # gateway's private password was reset (checked offline only).
        self._reset_seen = False
        # R-12: whether the repair "Set private password" is shown.
        self._reset_note = False
        # The last check of the gateway's own ID while running: kinds, counts
        # and a verdict only (never the ID).
        self._identity_check: dict[str, object] | None = None
        # The decrypted answers of the client when the running check began:
        # a check confirms only with one more (another device may answer
        # at the gateway's old address, refusing every path).
        self._decrypted_before_check = 0
        # Checks in a row that ended with a refusal naming the address, and
        # whether the running check ended so.
        self._refusals = 0
        self._refused = False
        self._pauses = 0
        self._pause_total = 0
        self._pause_until: float | None = None
        self._pause_reason: str | None = None
        self._down_since: float | None = None
        self._changes: deque[dict[str, object]] = deque(maxlen=CONDITION_CHANGES)
        self._wake = asyncio.Event()
        self._expiry: asyncio.TimerHandle | None = None
        self._warned = False
        # P16.2: counts of the local writes (beta), never a value.
        self.write_stats = LocalWriteStats()
        # P16.3: the search for the gateway at another address, while paused.
        self._follow: asyncio.Task[None] | None = None
        # P16b.1: what a failed read of the system's view asks of the run
        # loop (a pause or the end); taken over by the loop.
        self._pending: _Verdict | None = None
        # X146: the survey of the tree for the diagnostics, and the reads of
        # the system's view running now and the end of the last one.
        self.inventory = TreeInventory()
        self._view_reads = 0
        self._view_read_at: float | None = None
        # P69: the readings the cloud refuses, read here for its entities.
        self.supplements = SupplementReadings()
        # GA96 (Q5): the entity use the plan of the supplements followed.
        self._supplement_use: tuple[frozenset[str], frozenset[str]] | None = None
        self._supplement_plan_at: float | None = None
        # The paths of the list a calculated value combined (the pump of a
        # circuit for its activity): used, also while their own entities are
        # disabled, until the entity use changes (a calculation still reading
        # one notes it again); replaced, never changed, so its identity tells
        # a change. The plan followed the set it holds.
        self._calculation_inputs: frozenset[str] = frozenset()
        self._supplement_inputs: frozenset[str] | None = None
        self._surveys_seen = 0
        # X153: circuit directories missing in a row after they listed circuits.
        self._directories_missing = 0

    # ------------------------------------------------------------ interface

    @property
    def service(self) -> _ServiceSnapshot:
        """The pause of the access, as the connection status reads it."""
        return _ServiceSnapshot(self)

    @property
    def pause_reason(self) -> str | None:
        """Why the access pauses now (a fixed code); None without a pause."""
        return self._pause_reason if self._pause_remaining_raw() > 0 else None

    def pause_remaining(self) -> float:
        return round(self._pause_remaining_raw())

    def _pause_remaining_raw(self) -> float:
        if self._pause_until is None:
            return 0.0
        return max(0.0, self._pause_until - monotonic())

    def current(self) -> bool:
        return (
            not self._closed
            and not self.connection.closed
            and self.context is not None
            and self.context.configuration_current
        )

    def refresh(self, paths: tuple[str, ...]) -> int:
        """Read these paths again soon (after a confirmed cloud write).

        Only readings the access already has, at most eight; a paused or
        stopped access ignores it, and the regular gap still holds.
        """
        if not self.current() or self.client is None or self._pause_until is not None:
            return 0
        now = monotonic()
        count = 0
        for path in paths:
            record = self._records.get(path)
            if record is None or record.absent or count >= 8:
                continue
            record.due = min(record.due, now)
            count += 1
        if count:
            self._wake.set()
        return count

    def rescan_state(self) -> str:
        """X154: whether a search on request can start now (``rescan``):
        ``ready``, ``running`` (a search is due or running), ``paused`` or
        ``unavailable``. While the system's view reads the whole tree, that
        view searches (its discovery): the access has nothing of its own."""
        if not self.current() or self.client is None or self.tree_mode():
            return "unavailable"
        if self._pause_remaining_raw() > 0 or self._pending is not None:
            return "paused"
        if not self._confirmed or self._condition is not LocalCondition.READY:
            return "unavailable"
        if self._discovery_due <= monotonic():
            return "running"
        return "ready"

    def rescan(self) -> str:
        """X154: search the circuits of the gateway again with the next turn
        of the access, and ask the readings it did not offer again then (not
        only after a week). Like the regular search, it removes nothing the
        gateway did not answer for; within the access's gap and pauses.

        P85: like ``_forget_refusals``, also the readings missing only for
        now (X153, not only after up to an hour) and the readings of the list
        the gateway refused (P69, not only after the next survey)."""
        state = self.rescan_state()
        if state != "ready":
            return state
        self._forget_refusals()
        self._wake.set()
        return "planned"

    def write_ready(self) -> IcomClient | None:
        """P16.2: the client for a local write, None when one must not be sent.

        Only a running access that recognised its gateway and is neither
        paused nor waiting for new passwords; a write never wakes a paused
        gateway, also not one whose pause a failed request asked for and the
        run loop has not begun yet (X76).
        """
        return self.client if self.write_block() is None else None

    def write_block(self) -> str | None:
        """#179: why ``write_ready`` gives no client, as a fixed code
        (``stopped``, ``pausing``, ``paused``, ``unconfirmed``,
        ``not_ready``), None when it gives one."""
        if not self.current() or self.client is None:
            return "stopped"
        if self._pending is not None:
            return "pausing"
        if self._pause_remaining_raw() > 0:
            return "paused"
        if not self._confirmed:
            return "unconfirmed"
        if self._condition is not LocalCondition.READY:
            return "not_ready"
        return None

    def count_write_request(self, error: IcomError | None, *, reading: bool) -> None:
        """X76: a request of a local change, counted like the access's own
        reads, so its failures pause and stop the access as well.

        A reading of the change (its checks and its read-back) counts like
        one of the access's reads: an answer resets the count of failures, a
        missing path is no failure. The write itself counts only a failure of
        the connection (no connection, no answer in time, no iCom answer):
        what the gateway answers to a value says nothing about it.
        """
        if not self.current():
            return
        if error is None:
            if reading:
                self._succeeded()
            return
        if reading or error.problem in _TRANSPORT:
            self._tree_failed(error)

    def tree_mode(self) -> bool:
        """P16b.1: whether the system's view reads the whole tree through this
        access (a system without a cloud). The access then reads nothing of
        its own but the gateway's ID.

        X152: also while the system's cloud access is switched off, and while
        its view is handed to that cloud switched on again (until it
        publishes): the same view, so the gateway is never asked twice.
        """
        context = self.context
        if not LOCAL_PLANT_TREE or context is None:
            return False
        if not self._cloud_bound():
            return self._local_plant()
        check = getattr(context.runtime, "local_tree_target", None)
        return callable(check) and check(self.binding.target_id) is True

    async def tree_read(self, path: str) -> IcomReply:
        """P16b.1: one read of the system's view, through this access.

        The same client, gap and order as the access's own reads; a failure
        counts like one of them, so its pauses and its stop hold for the view
        as well. Raises IcomTreeUnavailable without a request while the
        access is paused, stopped or not confirmed, and IcomError for a
        failed read.
        """
        if not self.tree_mode():
            raise IcomTreeUnavailable
        return await self.control_read(path)

    async def control_read(self, path: str) -> IcomReply:
        """One read for the system (its view, or its controls while the cloud
        cannot be used, P16c), counted like one of the access's own reads.
        Raises IcomTreeUnavailable without a request while the access is
        paused, stopped or not confirmed, and IcomError for a failed read.
        """
        client = self.write_ready()
        if client is None or self._pending is not None:
            # Also once a failure asked for a pause the loop has not begun.
            raise IcomTreeUnavailable
        self._view_reads += 1
        try:
            reply = await client.get(path)
        except IcomError as error:
            self._tree_failed(error, path)
            raise
        finally:
            self._view_reads -= 1
            self._view_read_at = monotonic()
        if self.current():
            self._succeeded()
            self._pauses = 0
        return reply

    def _tree_failed(self, error: IcomError, path: str | None = None) -> None:
        if not self.current():
            return
        if error.problem in PATH_PROBLEMS:
            # The gateway answered, only not for this path.
            self._succeeded()
            return
        verdict = self._failed(error, path=path)
        if verdict is not _OK and self._pending is None:
            self._pending = verdict
            self._wake.set()

    @property
    def access(self) -> IcomAccess | None:
        """The stored access this source runs with (P16.3)."""
        return self._access

    @property
    def private_password_reset(self) -> bool:
        """Whether the gateway answers as one whose private password was reset."""
        return self._reset_seen

    def _note_undecryptable(self, error: IcomError) -> None:
        """Look offline whether the answer fits a reset private password.

        Uses the answer already received; the access keeps reading with its
        stored key only.
        """
        access = self._access
        if access is None or error.answer is None:
            return
        found = other_private_password(
            access.gateway_password, access.private_password, error.answer
        )
        self._reset_seen = found is not None and found.variant == RESET

    async def test_connection(self) -> tuple[str, int]:
        """Read the gateway ID once on explicit request (the connection test).

        Uses the running client and its gap. An access set up by its own ID
        whose gateway now reports another, an unusable or no ID is judged by
        its values, as at setup: only a clear contradiction is another
        gateway. Returns a result key and the elapsed milliseconds.
        """
        client, access = self.client, self._access
        if client is None or access is None or not self.current():
            return "not_running", 0
        started = monotonic()

        def elapsed() -> int:
            return round((monotonic() - started) * 1000)

        try:
            try:
                reply = await client.get(access.identity_path)
            except IcomError as error:
                if error.problem not in PATH_PROBLEMS:
                    raise
                if access.identity_method == IDENTITY_UNVERIFIED:
                    # The gateway answered; an unverified access checks no more.
                    return "ok", elapsed()
                value: object = None
                offered = False
            else:
                value, offered = reply.document.get("value"), True
                if access.usable(value) and access.confirms(value):
                    return "ok", elapsed()
            # No longer confirmed by its ID or version: the values decide.
            verdict, _ = await self._compare_identity(value, offered=offered)
        except IcomError as error:
            if error.problem is IcomProblem.UNDECRYPTABLE:
                self._note_undecryptable(error)
                if self._reset_seen:
                    return "auth_reset", elapsed()
            return _TEST_RESULTS.get(error.problem, "unreachable"), elapsed()
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            return "not_running", 0
        if verdict is Verdict.CONTRADICTION:
            return "other_gateway", elapsed()
        return "ok", elapsed()

    def diagnostics(self) -> dict[str, object]:
        """Counts, ages and fixed codes; no value, password, address or ID."""
        now = monotonic()
        client = self.client
        metrics = client.metrics if client is not None else None
        return {
            "protocol": "icom",
            "condition": self._condition.value if self._condition else "unavailable",
            "identity_confirmed": self._confirmed,
            "identity_method": self._access.identity_method
            if self._access is not None
            else None,
            # Which form of the private password the setup proved, and whether
            # an answer showed a reset private password: codes only.
            "private_password": {
                "variant": self._access.private_password_variant
                if self._access is not None
                else None,
                "reset_detected": self._reset_seen,
            },
            # How the setup recognised the gateway: what /gateway/uuid
            # answered (kind and length, a text masked), whether it was the
            # cloud's ID, the verdict of the values and how many matched.
            "setup_check": dict(self._access.setup_check)
            if self._access is not None
            else {},
            # The last check of the own ID while running (same fields).
            "identity_check": dict(self._identity_check)
            if self._identity_check is not None
            else None,
            "problem": self._problem,
            "request_metrics": {
                "requests": metrics.requests if metrics else 0,
                "answered": metrics.answered if metrics else 0,
                "last_duration_ms": metrics.last_duration_ms if metrics else None,
            },
            "failures_by_class": dict(sorted(metrics.failures.items()))
            if metrics
            else {},
            "condition_changes": list(self._changes),
            "pauses": {
                "in_a_row": self._pauses,
                "total": self._pause_total,
                "remaining_seconds": self.pause_remaining(),
                "reason": self.pause_reason,
            },
            # P16.2: the local writes (beta): the chosen way and counts only.
            "local_writes": self.write_stats.as_dict(),
            # P16.3: the searches for the gateway (counts, a masked name).
            "address_search": _address_diagnostics(self.connection.factory.hass),
            "circuits": {key: len(ids) for key, ids in sorted(self._circuits.items())},
            # X153: circuit directories that listed circuits and now answer
            # 404 or 403 in a row (their circuits are kept); 0 normally.
            "circuit_directories_missing": self._directories_missing,
            "discovery_complete": len(self._circuits) == len(DIRECTORIES),
            "identity_check_age_seconds": None
            if self._identity_at is None
            else round(now - self._identity_at),
            # X146: the survey of the gateway's tree (masked paths and codes).
            "tree_inventory": self.inventory.diagnostics(now, self._cloud_forbidden()),
            # P69: the readings the cloud refuses, read locally (paths,
            # periods, ages and codes; never a value).
            "local_supplements": self.supplements.diagnostics(now),
            "resources": [
                {
                    "path": record.request.definition.template,
                    "freshness": self._view(record, now).freshness.value,
                    "available": self._view(record, now).available,
                    "age_seconds": self._view(record, now).age_seconds,
                    "target_interval_seconds": record.scheduled_period
                    or self.period(record.request),
                    "problem": record.problem or record.last_failure,
                    "absent": record.absent,
                    # X153: a path that gave a value and now answers 404 or
                    # 403: how often in a row and when it is asked again.
                    "transient_not_found": _transient(
                        record.transient, record.due, now
                    ),
                }
                for record in self._records.values()
                if record.attempted
            ],
        }

    # --------------------------------------------------------------- policy

    def interval(self) -> int:
        """The configured local interval, at least 120 s."""
        context = self.context
        value: object = DEFAULT_INTERVAL
        if context is not None:
            options = context.runtime.snapshot.to_options()
            settings = cast(
                Mapping[str, Mapping[str, object]], options.get("connections", {})
            ).get(self.connection.identifier, {})
            value = settings.get("local_interval", DEFAULT_INTERVAL)
        if type(value) is not int:
            return DEFAULT_INTERVAL
        return max(MIN_INTERVAL, value)

    def period(self, request: ReadRequest) -> int:
        """The period of one reading: the K40 policy class, slowed to ours."""
        return period(request, self.interval()) or self.interval()

    # ---------------------------------------------------------------- state

    def _note(self, condition: LocalCondition, reason: str | None) -> None:
        if condition is self._condition:
            return
        self._condition = condition
        self._changes.append(
            {
                "at": dt_util.utcnow().isoformat(timespec="seconds"),
                "condition": condition.value,
                "reason": reason,
            }
        )
        now = monotonic()
        if condition in _DOWN or condition is LocalCondition.AUTH_REQUIRED:
            if self._down_since is None:
                self._down_since = now
        elif condition is LocalCondition.READY and self._down_since is not None:
            _LOGGER.info(
                "The local iCom access is available again after %d s",
                round(now - self._down_since),
            )
            self._down_since = None
            self._warned = False

    def _view(self, record: _Record, now: float) -> ResourceView:
        observation = record.observation
        if observation is None:
            return ResourceView(
                record.request,
                Freshness.UNCONFIRMED,
                False,
                None,
                record.scheduled_period,
                record.actual_interval,
                record.problem,
                None,
            )
        interval = record.scheduled_period or self.period(record.request)
        age = max(0.0, now - observation.observed_monotonic)
        if age >= EXPIRY_PERIODS * interval:
            freshness = Freshness.EXPIRED
        elif age > late_after(interval):
            freshness = Freshness.LATE
        else:
            freshness = Freshness.FRESH
        return ResourceView(
            record.request,
            freshness,
            freshness is not Freshness.EXPIRED and record.problem is None,
            round(age, 1),
            interval,
            record.actual_interval,
            record.problem,
            observation,
        )

    def _publish(
        self,
        condition: LocalCondition,
        problem: str | None = None,
        *,
        reason: str | None = None,
    ) -> None:
        context = self.context
        if context is None or not self.current():
            return
        self._condition_publish(condition, problem, reason)
        now = monotonic()
        identity = context.identity_context(GatewayNamespace.K40_LOCAL)
        confirmed = self._confirmed and condition in (
            LocalCondition.READY,
            LocalCondition.PAUSED,
        )
        records = [r for r in self._records.values() if r.attempted]
        views = tuple(self._view(r, now) for r in records)
        observations = tuple(r.observation for r in records if r.observation)
        context.publish_local(
            LocalSourceState(
                identity,
                condition,
                confirmed,
                observations,
                resources=views,
                problem=problem,
            )
        )
        self._schedule_expiry(views, now)

    def _condition_publish(
        self, condition: LocalCondition, problem: str | None, reason: str | None
    ) -> None:
        self._problem = problem
        self._note(condition, problem or reason)

    def _schedule_expiry(self, views: tuple[ResourceView, ...], now: float) -> None:
        """Publish again when the first reading expires, so it is withdrawn."""
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        waits = [
            view.observation.observed_monotonic
            + EXPIRY_PERIODS * (view.target_interval_seconds or MIN_INTERVAL)
            - now
            for view in views
            if view.available and view.observation is not None
        ]
        # P69: an expired local reading of the cloud's refused list as well.
        waits.extend(self.supplements.expiries(now))
        if not waits or self._closed:
            return
        self._expiry = asyncio.get_running_loop().call_later(
            max(1.0, min(waits)) + 0.5, self._expire
        )

    def _expire(self) -> None:
        self._expiry = None
        if self._condition is not None and self.current():
            self._publish(self._condition, self._problem, reason=self._pause_reason)

    # ------------------------------------------------------------- run loop

    async def run(self, context: SourceContext) -> None:
        self.context = context
        try:
            await self._run()
        finally:
            if self._expiry is not None:
                self._expiry.cancel()
                self._expiry = None
        # A stopped access stays published for the settings and the status;
        # a changed connection replaces this source through the normal
        # lifecycle.
        await asyncio.Future[None]()

    async def _run(self) -> None:
        context = self.context
        assert context is not None
        self._publish(LocalCondition.INITIALIZING)
        try:
            access = load_icom_access(self.connection.record.to_data())
            locator = cast(dict[str, Any], self.binding.to_data()["locator"])
            if (
                locator["namespace"] != GatewayNamespace.K40_LOCAL
                or locator["value"] != access.gateway_id
            ):
                raise IcomAccessError("local_identity_conflict")
        except IcomAccessError:
            self._publish(LocalCondition.AUTH_REQUIRED, "icom_revalidation_required")
            return
        self._access = access
        self._session = async_create_clientsession(
            self.connection.factory.hass, auto_cleanup=False
        )
        self.client = IcomClient(
            self._session, access.host, access.key, port=access.port
        )
        self._discovery_due = monotonic()
        while self.current():
            if not self._has_cloud_system():
                await self._wait_for_cloud_system()
                continue
            verdict = await self._check_identity()
            if verdict is _OK:
                verdict = await self._poll()
            if verdict.stop:
                return
            if verdict.delay is not None:
                await self._pause(verdict)

    def _has_cloud_system(self) -> bool:
        """Whether a cloud connection still supplies the system of this access,
        or the system is shown from its local readings alone (P16.1).

        Otherwise nothing uses the readings, so the gateway is not asked (it
        is slow and easily overloaded).
        """
        if self.context is None:
            return True
        return self._cloud_bound() or self._local_plant()

    def _cloud_bound(self) -> bool:
        """A cloud connection supplies the system of this access."""
        context = self.context
        if context is None:
            return False
        target_id = self.binding.target_id
        return any(
            binding.target_id == target_id and binding.adapter != LOCAL_KIND
            for binding in context.runtime.snapshot.bindings.values()
        )

    def _local_plant(self) -> bool:
        """The system is shown without a cloud (marked ``local_plant``)."""
        context = self.context
        if context is None:
            return False
        targets = context.runtime.snapshot.to_options().get("targets", {})
        target = (
            targets.get(self.binding.target_id) if isinstance(targets, dict) else None
        )
        return isinstance(target, dict) and target.get("local_plant") is True

    async def _wait_for_cloud_system(self) -> None:
        """Make no request until a cloud connection supplies the system again."""
        if self._condition is not LocalCondition.UNAVAILABLE or self._pause_until:
            self._publish(LocalCondition.UNAVAILABLE, reason="no_cloud_system")
        self.inventory.abort(monotonic(), "no_cloud_system")
        self._identity_at = None
        self._wake.clear()
        try:
            async with asyncio.timeout(IDLE_MAX):
                await self._wake.wait()
        except TimeoutError:
            pass

    async def _pause(self, verdict: _Verdict) -> None:
        """Publish the pause and wait it out; every pause in a row is longer."""
        assert verdict.delay is not None
        self._pauses += 1
        self._pause_total += 1
        self._pause_reason = verdict.reason
        self._pause_until = monotonic() + verdict.delay
        # X146: a survey ends with any pause; the next one follows at its date.
        self.inventory.abort(monotonic(), "paused")
        # Readings of a confirmed access stay current until their expiry,
        # but only for the first pause; a longer outage withdraws them.
        condition = (
            LocalCondition.PAUSED
            if self._confirmed and self._pauses == 1
            else LocalCondition.UNAVAILABLE
        )
        if not self._warned and self._pauses == 2:
            self._warned = True
            _LOGGER.warning(
                "The local iCom gateway does not answer; trying again after pauses"
            )
        self._publish(condition, reason=verdict.reason)
        if verdict.reason == "connection" and (
            self._follow is None or self._follow.done()
        ):
            # P16.3: perhaps the gateway got another address.
            from .icom_address import follow

            self._follow = asyncio.create_task(follow(self))
        await asyncio.sleep(verdict.delay)
        self._pause_until = None
        # The gateway may have been restarted (or replaced): check it again.
        self._identity_at = None

    def _pause_for(self, error: IcomError, reason: str | None = None) -> _Verdict:
        """The pause after a failure: growing, or the gateway's own request."""
        delay = max(self._grown_pause(), error.retry_after or 0.0)
        if reason is None:
            reason = (
                "rate_limited" if error.problem is IcomProblem.BUSY else "connection"
            )
        return _Verdict(delay=delay, reason=reason)

    def _grown_pause(self) -> float:
        return PAUSES[min(self._pauses, len(PAUSES) - 1)]

    def _failed(
        self, error: IcomError, *, first_check: bool = False, path: str | None = None
    ) -> _Verdict:
        """Judge a failed request: a verdict, or _OK to go on with the next.

        An undecryptable answer of a path in UNDECRYPTABLE_PATHS is a fault
        of that path: it neither counts for the stop nor resets the count.
        """
        problem = error.problem
        if problem is IcomProblem.UNDECRYPTABLE and path in UNDECRYPTABLE_PATHS:
            return _OK
        if problem is IcomProblem.UNDECRYPTABLE:
            self._note_undecryptable(error)
            self._undecryptable += 1
            if self._undecryptable >= UNDECRYPTABLE_BEFORE_STOP:
                self._publish(LocalCondition.AUTH_REQUIRED, "auth_required")
                if self._reset_seen:
                    self._show_reset_note()
                return _STOP
            return _OK
        if problem is IcomProblem.BUSY:
            return self._pause_for(error)
        if problem in PATH_FAILURES:
            # The gateway answered: no failure of the connection.
            self._failures_in_row = 0
            self._path_failures_in_row += 1
            if self._path_failures_in_row >= PATH_FAILURES_BEFORE_PAUSE:
                self._path_failures_in_row = 0
                return self._pause_for(error)
            return _OK
        if problem in _TRANSPORT:
            self._failures_in_row += 1
            if self._failures_in_row >= FAILURES_BEFORE_PAUSE or first_check:
                self._failures_in_row = 0
                return self._pause_for(error)
        return _OK

    def _succeeded(self) -> None:
        self._failures_in_row = 0
        self._path_failures_in_row = 0
        self._undecryptable = 0
        self._reset_seen = False
        if self._reset_note:
            self._withdraw_reset_note()

    def _show_reset_note(self) -> None:
        """R-12: the repair that sets a new private password (reset state)."""
        from .icom_private_password import show_issue

        factory = self.connection.factory
        show_issue(factory.hass, factory.entry.entry_id, self.connection.identifier)
        self._reset_note = True

    def _withdraw_reset_note(self) -> None:
        from .icom_private_password import withdraw_issue

        factory = self.connection.factory
        withdraw_issue(factory.hass, factory.entry.entry_id, self.connection.identifier)
        self._reset_note = False

    async def _check_identity(self) -> _Verdict:
        """The gateway must still be the one that was recognised at setup.

        An access recognised by its own ID or by a stored version reading
        whose gateway no longer confirms it (no ID, "-1", another ID, no
        version reading or another one, for example after a firmware update)
        is judged by its values as at setup: only a clear contradiction
        pauses it, and it is never stopped for good.
        """
        client, access = self.client, self._access
        assert client is not None and access is not None
        if (
            self._identity_at is not None
            and monotonic() - self._identity_at < IDENTITY_PERIOD
        ):
            return _OK
        self._refused = False
        verdict = await self._check_identity_once(client, access)
        self._count_refusals()
        return verdict

    async def _check_identity_once(
        self, client: IcomClient, access: IcomAccess
    ) -> _Verdict:
        """One check of the gateway, judged as _check_identity says."""
        self._decrypted_before_check = client.metrics.decrypted
        try:
            reply = await client.get(access.identity_path)
        except IcomError as error:
            if error.problem is IcomProblem.UNUSABLE:
                # A text of the gateway that is no JSON object: the passwords
                # fit, only no ID was read; judged like an unusable ID.
                return await self._identity_by_values(None, offered=True)
            if error.problem in PATH_PROBLEMS:
                if access.identity_method == IDENTITY_UNVERIFIED:
                    # An unverified access has nothing to confirm: a gateway
                    # that does not offer the path still answers its other
                    # paths with the passwords.
                    self._identity_check = {
                        "uuid": describe_reported_id(None, read=False),
                        "method": IDENTITY_UNVERIFIED,
                    }
                    return await self._identity_by_answer()
                return await self._identity_by_values(None, offered=False)
            return self._after_identity_failure(error)
        if not self.current():
            return _STOP
        value = reply.document.get("value")
        if not (access.usable(value) and access.confirms(value)):
            # The values decide, as at setup.
            return await self._identity_by_values(value, offered=True)
        if access.identity_method == IDENTITY_UUID:
            self._identity_check = {
                "uuid": describe_reported_id(value),
                "uuid_matches_cloud": True,
                "method": IDENTITY_UUID,
            }
        elif access.identity_method == IDENTITY_VALUES:
            self._identity_check = {
                "fingerprint_matches": True,
                "method": IDENTITY_VALUES,
            }
        self._identity_confirmed()
        return _OK

    async def _compare_identity(
        self, reported: object, *, offered: bool
    ) -> tuple[Verdict, dict[str, object]]:
        """Compare the gateway's values with the cloud's, as the setup does.

        For an access whose own ID or stored version reading no longer
        confirms the gateway. Reads only the paths the cloud has a current
        reading of; the outcome is noted for the log and diagnostics (kinds
        and counts, never an ID or a version). Returns the verdict and the
        local readings. Raises IcomError for a failed request other than a
        missing path.
        """
        from .icom_setup import readings_of

        client, context, access = self.client, self.context, self._access
        assert client is not None and access is not None
        cloud = (
            readings_of(
                context.runtime, context.runtime.snapshot, self.binding.target_id
            )
            if context is not None
            else {}
        )
        local: dict[str, object] = {}
        for path in FALLBACK_PATHS:
            if path not in cloud:
                continue
            try:
                reply = await client.get(path)
            except IcomError as error:
                if error.problem in PATH_PROBLEMS or error.problem in PATH_FAILURES:
                    # Only this value is missing from the comparison.
                    continue
                raise
            local[path] = reply.document.get("value")
        recognised = self._recognised_at
        outcome = compare(
            local,
            cloud,
            newer_than=None if recognised is None else monotonic() - recognised,
        )
        check: dict[str, object]
        if access.identity_method == IDENTITY_VALUES:
            check = {"fingerprint_matches": False if offered else None}
        else:
            usable = isinstance(reported, str) and comparable_id(reported) is not None
            check = {
                "uuid": describe_reported_id(reported, read=offered),
                "uuid_matches_cloud": False if usable else None,
            }
        check.update(
            {
                "values_verdict": outcome.verdict.value,
                "values_matching": outcome.matches,
                "values_read": len(local),
                "method": IDENTITY_VALUES
                if outcome.verdict is Verdict.CONFIRMED
                else IDENTITY_UNVERIFIED
                if outcome.verdict is Verdict.INSUFFICIENT
                else None,
            }
        )
        self._identity_check = check
        _LOGGER.debug(
            "iCom identity check while running: own ID %s, the cloud's ID: %s, "
            "stored version reading matches: %s, values: %s (%s of %s matching), "
            "reading on: %s",
            check.get("uuid", "not used"),
            check.get("uuid_matches_cloud"),
            check.get("fingerprint_matches", "not used"),
            check["values_verdict"],
            check["values_matching"],
            check["values_read"],
            check["method"] or "no, paused",
        )
        return outcome.verdict, local

    async def _identity_by_values(self, reported: object, *, offered: bool) -> _Verdict:
        """The values decide whether a gateway that no longer confirms reads on."""
        try:
            verdict, local = await self._compare_identity(reported, offered=offered)
        except IcomError as error:
            return self._after_identity_failure(error)
        if not self.current():
            return _STOP
        if verdict is Verdict.CONTRADICTION:
            # Only a clear contradiction: the readings are withdrawn and the
            # gateway is looked at again after a pause.
            self._confirmed = False
            return _Verdict(delay=self._grown_pause(), reason="identity_contradiction")
        if verdict is Verdict.CONFIRMED:
            self._renew_fingerprint(local)
        return await self._identity_by_answer()

    async def _identity_by_answer(self) -> _Verdict:
        """Confirm the gateway only with an answer of this check that
        decrypted with the passwords (also a text that is no JSON object); a
        path every iCom gateway answers is read when none did. Only when each
        of them refuses the request (401, 403, 404) is the device at the
        address not the gateway (for example another device got its
        address): the readings are withdrawn and the access pauses for its
        connection, so the gateway is looked for at another address. A server
        error or an empty answer may be a busy gateway: the access pauses for
        its identity, like a gateway whose ID cannot be read.
        """
        client = self.client
        assert client is not None
        unclear: IcomError | None = None
        if client.metrics.decrypted <= self._decrypted_before_check:
            for path in PROOF_PATHS:
                try:
                    await client.get(path)
                except IcomError as error:
                    if client.metrics.decrypted > self._decrypted_before_check:
                        break  # the key fits; only the text is unusable
                    if error.problem in PATH_PROBLEMS:
                        continue
                    if error.problem in PATH_FAILURES:
                        # A path that may only be busy outweighs a refusal,
                        # as at setup.
                        if unclear is None or failure_kind(error) is IcomFailure.BUSY:
                            unclear = error
                        continue
                    return self._after_identity_failure(error)
                break
            if not self.current():
                return _STOP
        answered = client.metrics.decrypted > self._decrypted_before_check
        if self._identity_check is not None:
            self._identity_check["answer_decrypted"] = answered
        if not answered and unclear is not None:
            _LOGGER.debug(
                "iCom identity check while running: no answer decrypted, but "
                "not every path was refused; checked again after a pause"
            )
            return self._after_identity_failure(unclear)
        if not answered:
            _LOGGER.debug(
                "iCom identity check while running: no answer decrypted; "
                "the gateway is looked for again"
            )
            self._confirmed = False
            self._forget_refusals()
            return _Verdict(delay=self._grown_pause(), reason="connection")
        self._identity_confirmed()
        return _OK

    def _forget_refusals(self) -> None:
        """Another device answers at the address: the paths and circuit
        directories it refused say nothing about the gateway. They are read
        again as soon as the gateway is recognised again, not only after a
        week (paths) or a day (directories); P85: so are the refused readings
        of the list (P69), not only after the next survey."""
        now = monotonic()
        for record in self._records.values():
            if record.absent or record.transient:
                record.absent, record.transient = False, 0
                record.due = now
        self.supplements.forget_refusals(now)
        self._discovery_due = now

    def _renew_fingerprint(self, local: Mapping[str, object]) -> None:
        """After a confirming check, recognise the gateway by its new version.

        Only for an access recognised by a version reading, for example after
        a firmware update. The entry is updated once (the access then starts
        again with the new reading); the diagnostics note it.
        """
        access = self._access
        renewed = fingerprint(local)
        if (
            access is None
            or access.identity_method != IDENTITY_VALUES
            or renewed is None
            or renewed == (access.fingerprint_path, access.fingerprint)
        ):
            return
        self._access = replace(
            access, fingerprint_path=renewed[0], fingerprint=renewed[1]
        )
        if self._identity_check is not None:
            self._identity_check["fingerprint_updated"] = True
        _LOGGER.debug("iCom access: the stored version reading was renewed")
        hass = self.connection.factory.hass
        hass.loop.call_soon(self._store_fingerprint, renewed)

    def _store_fingerprint(self, renewed: tuple[str, str]) -> None:
        context = self.context
        if context is None or not self.current():
            return
        try:
            context.runtime.management.update_icom_fingerprint(
                self.connection.identifier, renewed
            )
        except Exception:  # the access reads on with it in memory
            _LOGGER.debug(
                "The renewed version reading of the iCom access was not stored"
            )

    def _identity_confirmed(self) -> None:
        self._succeeded()
        self._identity_at = self._recognised_at = monotonic()
        self.inventory.recognised(self._identity_at)
        # The gateway answers at its address: no refusal to note.
        self._withdraw_refusal_note()
        if not self._confirmed or self._condition is not LocalCondition.READY:
            self._confirmed = True
            self._publish(LocalCondition.READY)
            # P16.3: the gateway answers at its address: nothing to offer.
            from .icom_address import withdraw

            factory = self.connection.factory
            withdraw(factory.hass, factory.entry.entry_id, self.connection.identifier)

    def _count_refusals(self) -> None:
        """Count a check that ended with a refusal naming the address; any
        other end of a check (confirmed, busy, no answer, a missing path that
        another answer replaced, another gateway) starts the count again.
        From REFUSALS_BEFORE_NOTE in a row a repair note names the address;
        the access pauses and tries again as before."""
        if not self._refused:
            self._refusals = 0
            return
        self._refusals += 1
        if self._refusals >= REFUSALS_BEFORE_NOTE:
            self._show_refusal_note()

    def _show_refusal_note(self) -> None:
        """The repair note of a gateway that keeps refusing at its address.

        It names the address only (never a password or an ID) and points to
        Change iCom access data. Not kept over a restart of Home Assistant:
        the checks after the start decide again.
        """
        from .icom_address import address

        access = self._access
        assert access is not None  # a check runs with its access
        factory = self.connection.factory
        entry_id, connection_id = factory.entry.entry_id, self.connection.identifier
        ir.async_create_issue(
            factory.hass,
            DOMAIN,
            refusal_issue_id(entry_id, connection_id),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=REFUSAL_NOTE,
            translation_placeholders={"address": address(access.host, access.port)},
            data={"entry_id": entry_id, "connection_id": connection_id},
        )

    def _withdraw_refusal_note(self) -> None:
        factory = self.connection.factory
        ir.async_delete_issue(
            factory.hass,
            DOMAIN,
            refusal_issue_id(factory.entry.entry_id, self.connection.identifier),
        )

    def _after_identity_failure(self, error: IcomError) -> _Verdict:
        # A refusal naming the address counts for the repair note.
        self._refused = failure_kind(error) is IcomFailure.ADDRESS
        if error.problem in PATH_PROBLEMS or error.problem in PATH_FAILURES:
            # A gateway without an ID, or one whose answer failed (a server
            # error, an empty answer), cannot be confirmed: tried again later.
            return self._pause_for(error, "identity_unavailable")
        verdict = self._failed(error, first_check=True)
        if verdict is _OK:
            # One undecryptable answer of a confirmed access: look again soon.
            return _Verdict(delay=RETRY_SECONDS, reason="undecryptable")
        return verdict

    async def _poll(self) -> _Verdict:
        while self.current():
            now = monotonic()
            if not self._has_cloud_system():
                return _OK
            pending, self._pending = self._pending, None
            if pending is not None:
                # A read of the system's view asks for a pause or the end.
                return pending
            if self._identity_at is None or now - self._identity_at >= IDENTITY_PERIOD:
                return _OK
            if self.tree_mode():
                verdict = await self._inventory_step(now) if not self._records else None
                if verdict is None:
                    await self._tree_idle(now)
                elif verdict is not _OK:
                    return verdict
                continue
            if now >= self._discovery_due:
                verdict = await self._discover()
                if verdict is not _OK:
                    return verdict
                # The paths found are due from now on: before anything else.
                continue
            due = sorted(
                (r for r in self._records.values() if r.due <= now),
                key=lambda r: r.due,
            )[:ROUND_LIMIT]
            extra = self._supplements_due(now)[: ROUND_LIMIT - len(due)]
            if not due and not extra:
                # X146: the survey only reads while nothing of its own is due.
                verdict = await self._inventory_step(now)
                if verdict is None:
                    await self._idle(now)
                elif verdict is not _OK:
                    return verdict
                continue
            for record in due:
                if not self.current():
                    return _STOP
                verdict = await self._read(record)
                if verdict is not _OK:
                    return verdict
            for path in extra:
                if not self.current():
                    return _STOP
                verdict = await self._read_supplement(path)
                if verdict is not _OK:
                    return verdict
            self._publish(LocalCondition.READY)
        return _STOP

    async def _tree_idle(self, now: float) -> None:
        """P16b.1: the view reads everything; the access only keeps its own
        readings out and waits for the next check of the gateway's ID."""
        if self._records or self.supplements:
            self._records.clear()
            # P69: the view reads the refused readings with the tree.
            self.supplements.clear()
            self._publish(LocalCondition.READY)
        # Read at once when a cloud supplies the system again.
        self._discovery_due = now
        due = (self._identity_at or now) + IDENTITY_PERIOD
        self._wake.clear()
        try:
            async with asyncio.timeout(min(IDLE_MAX, max(0.5, due - now))):
                await self._wake.wait()
        except TimeoutError:
            pass

    async def _idle(self, now: float) -> None:
        upcoming = [r.due for r in self._records.values()]
        upcoming.append(self._discovery_due)
        if self._confirmed and (supplement := self.supplements.next_due()) is not None:
            upcoming.append(supplement)
        if self._identity_at is not None:
            upcoming.append(self._identity_at + IDENTITY_PERIOD)
        if self.inventory.due is not None:
            upcoming.append(self.inventory.due)
        wait = min(IDLE_MAX, max(0.5, min(upcoming) - now))
        self._wake.clear()
        try:
            async with asyncio.timeout(wait):
                await self._wake.wait()
        except TimeoutError:
            pass

    # ------------------------------------------------------- X146: survey

    def _view_quiet(self, now: float) -> bool:
        """No read of the system's view (or its controls) runs or ran within
        VIEW_QUIET seconds: the survey may read."""
        return self._view_reads == 0 and (
            self._view_read_at is None or now - self._view_read_at >= VIEW_QUIET
        )

    async def _inventory_step(self, now: float) -> _Verdict | None:
        """One read of the survey of the tree; None when it has none now.

        Only for a recognised gateway, never while a pause is asked for or
        the system's view reads. A path the gateway does not offer counts as
        an answer, like for the own reads. A failed connection ends the
        survey without counting as a failure of the access; an overload
        answer or an undecryptable one counts as for the own reads (the
        gateway asks for a pause, or the passwords no longer fit), and so
        ends the survey with the pause. Unusable answers end it after
        FAILURES_IN_ROW in a row, without a pause.
        """
        inventory, client = self.inventory, self.client
        if (
            client is None
            or not self._confirmed
            or self._pending is not None
            or not inventory.wanted(now)
            or not self._view_quiet(now)
        ):
            return None
        if not inventory.running:
            inventory.begin(
                now,
                dt_util.utcnow().isoformat(timespec="seconds"),
                circuits=self._circuits.get("hc", ()),
                cloud_forbidden=self._cloud_forbidden(),
                # P69: every survey answers the paths of the refused list.
                extra_candidates=tuple(expand(self._circuits)),
            )
        path = inventory.next_path(now)
        if path is None:
            return None
        try:
            reply = await client.get(path)
        except IcomError as error:
            return self._inventory_failed(path, error)
        if not self.current():
            return _STOP
        self._succeeded()
        inventory.answered(path, reply.document)
        return _OK

    def _inventory_failed(self, path: str, error: IcomError) -> _Verdict:
        inventory, code, now = self.inventory, result_code(error), monotonic()
        if not self.current():
            return _STOP
        if error.problem in PATH_PROBLEMS:
            self._succeeded()
            inventory.refused(path, code)
            return _OK
        if error.problem is IcomProblem.UNDECRYPTABLE and path in UNDECRYPTABLE_PATHS:
            # A fault of this path alone: shown with its code, no failure.
            inventory.refused(path, code)
            return _OK
        series = inventory.failed(path, code)
        if error.problem in (IcomProblem.BUSY, IcomProblem.UNDECRYPTABLE):
            verdict = self._failed(error)
            if verdict is not _OK:
                inventory.abort(now, "stopped" if verdict.stop else "paused")
            return verdict
        if error.problem in PATH_FAILURES:
            if series:
                inventory.abort(now, "failure_series")
            return _OK
        # No connection, no answer in time, no iCom answer: the own reads
        # judge the gateway; the survey stops at once.
        inventory.abort(now, "connection")
        return _OK

    def _cloud_forbidden(self) -> frozenset[str]:
        """The paths the cloud's discovery of this system refused with 403
        (what it already knows, never a request)."""
        context = self.context
        if context is None:
            return frozenset()
        runtime = context.runtime
        found: set[str] = set()
        for key, binding in runtime.snapshot.bindings.items():
            if binding.target_id != self.binding.target_id or binding.adapter != (
                "pointt"
            ):
                continue
            report = getattr(runtime.source_data(key), "discovery_diagnostics", None)
            paths = getattr(report, "paths", None)
            if not isinstance(paths, Mapping):
                continue
            for path, item in tuple(paths.items()):
                if isinstance(path, str) and "http_403" in (
                    getattr(item, "bulk_result", None),
                    getattr(item, "fallback_result", None),
                ):
                    found.add(path)
        return frozenset(found)

    # ------------------------------------- P69: readings the cloud refuses

    def supplement_readings(self) -> Mapping[str, SupplementReading]:
        """P69: the current local answers of the readings the cloud refuses,
        in the cloud's form; empty unless the access is recognised and ready
        or merely paused (like its own readings)."""
        if not self._supplements_shown():
            return {}
        return self.supplements.current(monotonic())

    def _supplements_shown(self) -> bool:
        """Whether the answers of the refused list are shown now."""
        return bool(
            self.current()
            and self._confirmed
            and self._condition in (LocalCondition.READY, LocalCondition.PAUSED)
            and self.supplements
        )

    def _supplements_due(self, now: float) -> list[str]:
        """The paths of the refused list to read now (none before the
        gateway was recognised)."""
        if not self._confirmed:
            return []
        self._plan_supplements(now)
        return self.supplements.due(now)

    def note_calculation_input(self, path: str) -> bool | None:
        """A calculated value combined the local answer of ``path``: from
        now on the path is used (read at the period of its kind), also while
        its own entity is disabled; the plan follows at once.

        Whether the answer the access shows of it is young enough for the
        calculation (``SupplementReadings.current_as_input``): an answer
        of the slower period of an unused path is not, and the path is read
        again at once. None while the access shows no answer of it."""
        if path not in self._calculation_inputs:
            self._calculation_inputs = self._calculation_inputs | {path}
            self._wake.set()
        if not self._supplements_shown():
            return None
        return self.supplements.current_as_input(path, monotonic())

    def _plan_supplements(self, now: float) -> None:
        """Take over a finished survey of the tree, then, at most once a
        minute, which paths the cloud's last discovery did not get. Without
        such a discovery (not yet, or one running) the plan stays and is
        tried again after a minute or with a change of the use."""
        inventory = self.inventory
        if inventory.completed != self._surveys_seen:
            self._surveys_seen = inventory.completed
            results = inventory.results()
            self.supplements.survey(results, now)
            self._survey_records(results, now)
        use = self._entity_use()
        if not _same_use(use, self._supplement_use):
            # The use changed (an entity enabled or disabled, also one of a
            # calculated value): the inputs of the calculations count anew,
            # each one still read notes its path again with its next read.
            self._calculation_inputs = frozenset()
        inputs = self._calculation_inputs
        if (
            self._supplement_plan_at is not None
            and now - self._supplement_plan_at < SUPPLEMENT_PLAN_PERIOD
            and _same_use(use, self._supplement_use)
            and inputs is self._supplement_inputs
        ):
            return
        # GA96 (Q5): the use in Home Assistant is part of the plan; a change
        # (an entity enabled or disabled, a new input of a calculated value)
        # plans again at once. Noted also without a finished discovery, so
        # the plan is tried again only after a minute or with a change.
        self._supplement_plan_at = now
        self._supplement_use = use
        self._supplement_inputs = inputs
        view = self._cloud_view()
        if view is None:
            return
        paths = wanted(expand(self._circuits), view)
        if use is not None or inputs:
            unused, noted = use if use is not None else ((), ())
            paths = paced(paths, unused=unused, noted=noted, inputs=inputs)
        self.supplements.plan(paths, now)

    def _entity_use(self) -> tuple[frozenset[str], frozenset[str]] | None:
        """The paths of this gateway only disabled entities show and the ones
        of the entities Home Assistant knows (``entity_use``); None before
        the gateway is known."""
        access = self._access
        if access is None:
            return None
        factory = self.connection.factory
        use = entity_use(factory.hass, factory.entry)
        return use.disabled_paths(access.gateway_id), use.noted_paths(access.gateway_id)

    def _survey_records(self, results: Mapping[str, str], now: float) -> None:
        """X153: a path of the own reads that a survey of the tree answered
        has given a value in this run: a 404 or 403 of it is missing only for
        now, and one waiting for a week is asked again at once."""
        for path, record in self._records.items():
            if results.get(path) != SURVEY_OK:
                continue
            record.seen = True
            if record.absent:
                record.absent, record.problem = False, None
                record.due = min(record.due, now)

    def _cloud_view(self) -> CloudView | None:
        """What the cloud's last finished discovery of this system knows: the
        paths it reads and the result of each path it asked (no request)."""
        context = self.context
        if context is None:
            return None
        runtime = context.runtime
        for key, binding in runtime.snapshot.bindings.items():
            if binding.target_id != self.binding.target_id or binding.adapter != (
                "pointt"
            ):
                continue
            data = runtime.source_data(key)
            report = getattr(data, "discovery_diagnostics", None)
            resources = getattr(data, "resources", None)
            paths = getattr(report, "paths", None)
            if (
                getattr(report, "stop_reason", None) not in _DISCOVERY_ENDS
                or not isinstance(paths, Mapping)
                or not isinstance(resources, Mapping)
            ):
                continue
            results: dict[str, str] = {}
            for path, item in tuple(paths.items()):
                result = getattr(item, "fallback_result", None) or getattr(
                    item, "bulk_result", None
                )
                if isinstance(path, str) and isinstance(result, str):
                    results[path] = result
            return CloudView(
                frozenset(path for path in resources if isinstance(path, str)),
                results,
            )
        return None

    async def _read_supplement(self, path: str) -> _Verdict:
        """One read of the refused list, counted like one of the own reads:
        a refusal (403, 404) waits for the next survey, a failed request is
        asked again soon and counts for the pauses."""
        client = self.client
        assert client is not None
        started = monotonic()
        try:
            reply = await client.get(path)
        except IcomError as error:
            if not self.current():
                return _STOP
            if error.problem in PATH_PROBLEMS:
                # The gateway answered, only not for this path.
                self._succeeded()
                self.supplements.refused(path, result_code(error), started)
                return _OK
            self.supplements.failed(path, result_code(error), started)
            return self._failed(error, path=path)
        if not self.current():
            return _STOP
        self._succeeded()
        try:
            resource = parse_resource(reply.document, path=path)
        except InvalidPayload, ValueError, KeyError, TypeError:
            self.supplements.undecodable(path, started)
            return _OK
        if resource.references or not resource.has_value:
            # A directory or an answer without a value: no reading.
            self.supplements.undecodable(path, started)
            return _OK
        self.supplements.answered(path, resource, monotonic(), datetime.now(UTC))
        self._pauses = 0
        return _OK

    async def _discover(self) -> _Verdict:
        """Read the circuit directories and rebuild the paths to read."""
        client = self.client
        assert client is not None
        found: dict[str, tuple[str, ...]] = {}
        complete = True
        missing = False
        for key, (directory, prefix) in DIRECTORIES.items():
            try:
                reply = await client.get(directory)
            except IcomError as error:
                if error.problem in PATH_PROBLEMS:
                    self._failures_in_row = 0
                    if self._circuits.get(key):
                        # X153: it listed circuits before: missing only for
                        # now; its circuits and their readings stay.
                        missing = True
                        continue
                    # No such circuits on this installation.
                    found[key] = ()
                    continue
                verdict = self._failed(error)
                if verdict is not _OK:
                    return verdict
                complete = False
                continue
            self._succeeded()
            found[key] = circuit_ids(reply.document, directory, prefix)
        previous = dict(self._circuits)
        for key, ids in found.items():
            previous[key] = ids
        self._circuits = previous
        delay = DISCOVERY_PERIOD if complete else DISCOVERY_RETRY
        if missing:
            stage = min(self._directories_missing, len(SEEN_NOT_FOUND_RETRY) - 1)
            delay = min(delay, SEEN_NOT_FOUND_RETRY[stage])
            self._directories_missing += 1
        else:
            self._directories_missing = 0
        self._discovery_due = monotonic() + delay
        self._rebuild()
        return _OK

    def _rebuild(self) -> None:
        wanted = readings(
            self._circuits.get("hc", ()),
            self._circuits.get("dhw", ()),
            self._circuits.get("hs", ()),
        ).requests
        now = monotonic()
        keep = {request.path for request in wanted}
        for path in tuple(self._records):
            if path not in keep:
                del self._records[path]
        for request in wanted:
            self._records.setdefault(request.path, _Record(request, now))

    async def _read(self, record: _Record) -> _Verdict:
        client, context = self.client, self.context
        assert client is not None and context is not None
        started = monotonic()
        record.attempted = True
        record.last_attempt = started
        try:
            reply = await client.get(record.request.path)
        except IcomError as error:
            return self._after_read_failure(record, error, started)
        if not self.current():
            return _STOP
        self._succeeded()
        interval = self.period(record.request)
        try:
            if record.request.path == FAULT_PATH:
                observation = _fault_observation(
                    record.request,
                    reply.document,
                    context.identity_context(GatewayNamespace.K40_LOCAL),
                )
            else:
                observation = decode_resource(
                    record.request,
                    reply.body,
                    context=context.identity_context(GatewayNamespace.K40_LOCAL),
                    observed_at=datetime.now(UTC),
                    observed_monotonic=monotonic(),
                )
        except LocalResourceError, ValueError, KeyError, TypeError:
            # An answer the decoder cannot use is a problem of this path only.
            record.observation, record.problem = None, "local_decode_failed"
            # P85 (P83 B10): the gateway answered the path, so it is no longer
            # missing (X153); a later 404 starts the retries anew.
            record.transient = 0
            record.due = started + interval
            return _OK
        if record.previous_success is not None:
            record.actual_interval = observation.observed_monotonic - (
                record.previous_success
            )
        record.previous_success = observation.observed_monotonic
        record.observation, record.problem, record.absent = observation, None, False
        record.failures, record.last_failure = 0, None
        record.seen, record.transient = True, 0
        record.scheduled_period = interval
        record.due = started + interval
        self._pauses = 0
        return _OK

    def _after_read_failure(
        self, record: _Record, error: IcomError, started: float
    ) -> _Verdict:
        if error.problem in PATH_PROBLEMS:
            # The gateway answered, only not for this path.
            self._succeeded()
            if record.seen:
                # X153 (#166): it gave a value in this run, so it is missing
                # only for now (a busy gateway can answer 404 for a path it
                # has): asked again after 5 and 15 minutes, then hourly; the
                # last value stays until it expires.
                stage = min(record.transient, len(SEEN_NOT_FOUND_RETRY) - 1)
                record.transient += 1
                record.last_failure = error.problem.value
                record.due = started + SEEN_NOT_FOUND_RETRY[stage]
                return _OK
            record.observation, record.absent = None, True
            record.problem = error.problem.value
            record.due = started + NOT_FOUND_RETRY
            return _OK
        # A failed request says nothing about the path: one missing only for
        # now (X153) keeps its retry stage, asked again within RETRY_SECONDS
        # (P85, as a timeout of a K30/K40 path, P83).
        record.failures += 1
        record.last_failure = error.problem.value
        record.due = started + min(RETRY_SECONDS, float(self.period(record.request)))
        return self._failed(error, path=record.request.path)

    async def close(self) -> None:
        self._closed = True
        self._wake.set()
        self.inventory.abort(monotonic(), "stopped")
        # Unloaded, removed, switched off or started again with new data:
        # the next access decides again.
        self._withdraw_refusal_note()
        if self._reset_note:
            self._withdraw_reset_note()
        if self._follow is not None and not self._follow.done():
            self._follow.cancel()
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        session, self._session = self._session, None
        if session is not None:
            try:
                # Created without auto_cleanup: detached, never closed (the
                # connector belongs to Home Assistant).
                session.detach()
            except Exception as error:
                log_failure(
                    _LOGGER,
                    logging.ERROR,
                    "A connection resource could not be closed",
                    error=error,
                )
        # X105: the check cache of the published states is not needed any more.
        forget_validated(self.binding.connection_id)


def _same_use(
    use: tuple[frozenset[str], frozenset[str]] | None,
    before: tuple[frozenset[str], frozenset[str]] | None,
) -> bool:
    """Whether the entity use is the one the plan followed (``entity_use``
    replaces its sets on a change, so their identity tells it)."""
    if use is None or before is None:
        return use is before
    return use[0] is before[0] and use[1] is before[1]


def _transient(stage: int, due: float, now: float) -> dict[str, int] | None:
    """X153: the retry stage of a path missing only for now, or None."""
    if not stage:
        return None
    return {"stage": stage, "next_in_seconds": round(max(0.0, due - now))}


def refusal_issue_id(entry_id: str, connection_id: str) -> str:
    """The repair note of one iCom access that keeps being refused."""
    return f"{REFUSAL_NOTE}_{entry_id}_{connection_id}"


def _address_diagnostics(hass: HomeAssistant) -> dict[str, object]:
    from .icom_address import diagnostics

    return diagnostics(hass)


def _fault_observation(
    request: ReadRequest, document: Mapping[str, Any], context: Any
) -> LocalObservation:
    """P16.4: the gateway's error list as a reading of the fault tracking.

    The iCom list carries fields and text numbers the K40 decoder does not
    accept; it is passed on in the cloud's form instead (icom_plan.fault_list).
    """
    faults = fault_list(document)
    if faults is None or document.get("id", FAULT_PATH) != FAULT_PATH:
        raise ValueError("not_a_fault_list")
    return LocalObservation(
        request=request,
        context=context,
        observed_at=datetime.now(UTC),
        observed_monotonic=monotonic(),
        type="errorList",
        reported_writeable=False,
        recordable=None,
        data=cast(Any, faults),
        document={"id": FAULT_PATH, "type": "errorList"},
    )


_TEST_RESULTS: dict[IcomProblem, str] = {
    IcomProblem.UNDECRYPTABLE: "auth_required",
    IcomProblem.BUSY: "paused",
    IcomProblem.TIMEOUT: "unreachable",
    IcomProblem.CONNECT: "unreachable",
}
