"""Air conditioners on a PointT gateway (``deviceType`` ``rac``).

A separate backend from the air conditioners of the second cloud
(``bacon``): the unit is a gateway of the PointT account list and is read
and written through normal PointT resources below ``/airConditioning``.
One bulk request per cycle reads a fixed list of paths; nothing runs the
heating discovery. #187: like the apps, the functions (power, mode, setpoint,
room temperature, fan, louvres, extra functions, timers), the schedule state
and the solar state are taken from the references of their lists, which
carry each member with its value and metadata; a member is read on its own
only where its list carries no value for it or the unit has no readable
list. Writes go through the shared write service with the slow read-back
schedule, one PUT per action on the member's own path and no retry; the
fresh reading before and the read-back after it read the list the value came
from. The weekly programs are
read along in the same bulk request and changed through the shared program
write (``switch_program_service``): fresh reading of the program and its
configuration, one PUT of the whole week, read-back, no retry.

Expected, untested on a real installation, including the paths and their
meaning.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Final, Literal

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .aircon_policies import (
    ACTIVE_PROGRAM,
    ADVANCED_FUNCTIONS,
    BASE,
    LIST_MEMBERS,
    LIST_OF,
    LISTED_PATHS,
    NOTIFICATIONS,
    OFFERING_LISTS,
    POLL_PATHS,
    PROGRAM_IDS,
    PV_LIST,
    READ_PROGRAM_IDS,
    SCHEDULE_BASE,
    SCHEDULE_CONFIGURATION,
    SCHEDULE_LIST,
    STANDARD_FUNCTIONS,
    WRITE_GUARDS,
    WRITE_READ_ALONG,
)
from .cloud_hold import GRACE_MAX_SECONDS
from .configuration_access import EntryConfiguration
from .const import DOMAIN, PollingProfile
from .family_hold import CloudHoldCoordinator, explicit_refusal
from .faults import FaultFamily, FaultTracker
from .name_match import same_name
from .pointt import (
    AuthenticationError,
    BatchItemResult,
    Gateway,
    PointTClient,
    PointTError,
    Resource,
    WriteValidationError,
)
from .pointt.const import WRITE_TOTAL_TIMEOUT
from .pointt.exceptions import (
    InvalidPayload,
    RateLimited,
    ResourceOmitted,
    SourceStopped,
)
from .refusal_wave import (
    SETTLED_REFUSALS,
    settled_refusal,
    without_refusal_wave,
)
from .switch_program_edit import edit_issue
from .switch_program_service import (
    SwitchProgramChanged,
    SwitchProgramPlan,
    SwitchProgramService,
)
from .switch_programs import SwitchPoint, program_kind
from .write_policies import RRC_READ_BACK_DELAYS, ControlContext
from .write_trace import (
    KIND_SETTING,
    KIND_SWITCH_PROGRAM,
    WriteTraces,
    traced_transaction,
)
from .write_window import send_window
from .writes import (
    EnumWritePolicy,
    NumberWritePolicy,
    WriteBusy,
    WriteDeadlineExceeded,
    WriteService,
    assess_control,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import BoschBuderusConfigEntry

_LOGGER = logging.getLogger(__name__)

AIRCON_DEVICE_TYPE: Final = "rac"
# P17.0: the write context of an air conditioner; its own policies (P17.7:
# the solar operation) apply only with it.
AIRCON_CONTEXT: Final = ControlContext(family=AIRCON_DEVICE_TYPE)
BUS_PATH: Final = "/system/bus"
MODEL_PATH: Final = "/system/appliance/model"
DETECTION_PATHS: Final = (BUS_PATH, MODEL_PATH)
MIDEA_GATEWAY_CONNECTOR_MODEL: Final = "rac-midea-gatewayconnector"

type SystemType = Literal["midea", "midea_gateway_connector", "sharp"]
SYSTEM_TYPES: Final[tuple[SystemType, ...]] = (
    "midea",
    "midea_gateway_connector",
    "sharp",
)

# The unit applies a change late (its first reading after a command can
# still show the old value): read back after 1, 2, 4 and 8 seconds, never
# write twice.
READ_BACK_DELAYS: Final = RRC_READ_BACK_DELAYS
# A write waits so long for a running poll, then is reported busy unsent.
WRITE_LOCK_TIMEOUT: Final = 60.0
# The fresh reading, the PUT and the read-back of one action.
WRITE_DEADLINE_SECONDS: Final = 2 * WRITE_TOTAL_TIMEOUT + sum(READ_BACK_DELAYS)
# A program change reads the program and its configuration, reads the program
# once more right before the PUT, then sends and reads back.
PROGRAM_WRITE_DEADLINE_SECONDS: Final = 3 * WRITE_TOTAL_TIMEOUT + sum(READ_BACK_DELAYS)
# The cycle a confirmed change asks for runs within so many seconds (the
# refresh request waits at most for the ten seconds of the debouncer).
FOLLOW_UP_WINDOW_SECONDS: Final = 15.0


def is_aircon_gateway(gateway: Gateway | None) -> bool:
    """Use the reported transport family only, never a retail name."""
    return gateway is not None and same_name(gateway.device_type, AIRCON_DEVICE_TYPE)


def system_type(bus: object, model: object) -> SystemType | None:
    """The unit family from ``/system/bus`` and ``/system/appliance/model``.

    ``Midea`` with the connector model is the gateway connector, any other
    Midea model (also an empty one) a Midea unit, ``Echonet`` a Sharp unit;
    ``No_Bus`` or anything else is no air conditioner (nothing is guessed).
    """
    if bus == "Midea":
        return (
            "midea_gateway_connector"
            if same_name(model, MIDEA_GATEWAY_CONNECTOR_MODEL)
            else "midea"
        )
    if bus == "Echonet":
        return "sharp"
    return None


def embedded(listing: Resource | None, path: str) -> Resource | None:
    """#187: the reading of ``path`` a list carries in its references (value
    and metadata; the program configuration with its mode objects), or
    None."""
    if listing is None:
        return None
    for reference in listing.references:
        resource = reference.resource
        if (
            reference.path == path
            and resource is not None
            and (
                resource.has_value
                or (path == SCHEDULE_CONFIGURATION and resource.program_fields)
            )
        ):
            return resource
    return None


def _list_state(item: BatchItemResult) -> str:
    """How a list answered: ``read``, ``refused`` (the unit has no usable
    list: 403, 404 or an answer that is no list) or ``unanswered`` (no
    answer this cycle: a server error, a refusal wave, a timeout, an omitted
    path)."""
    if item.ok and item.resource is not None:
        return "read"
    if item.status in SETTLED_REFUSALS:
        return "refused"
    if (
        item.status == 200
        and isinstance(item.error, InvalidPayload)
        and not isinstance(item.error, ResourceOmitted)
    ):
        return "refused"
    return "unanswered"


# The names of the lists in the diagnostics.
LIST_NAMES: Final = {
    STANDARD_FUNCTIONS: "standard",
    ADVANCED_FUNCTIONS: "advanced",
    SCHEDULE_LIST: "schedule",
    PV_LIST: "solar",
}


# W1: the members of a list that does not answer in a cycle (server error,
# timeout) keep their last reading from that list for three polling intervals
# after its last answer, the validity limit of every cloud reading
# (``coordinator.VALIDITY_INTERVALS``); the slack covers the cycle's own
# duration. An explicit refusal of the list (403, 404) ends them at once.
LIST_HOLD_INTERVALS: Final = 3
LIST_HOLD_SLACK_SECONDS: Final = 15


DAYS: Final = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
MAX_SWITCH_POINTS: Final = 7 * 24


def program_path(program: object) -> str:
    return f"{SCHEDULE_BASE}/{program}"


def _mask_program(path: str) -> str:
    """P51b: a trace names no program of the unit (like the rest of its
    diagnostics); its configuration stays."""
    return re.sub(
        rf"^{re.escape(SCHEDULE_BASE)}/program[^/]*",
        f"{SCHEDULE_BASE}/{{program}}",
        path,
    )


def parse_switch_points(resource: Resource | None) -> list[dict[str, object]] | None:
    """Readable switch points of a program (``switchPoints`` of a
    ``switchProgram``): day, time and the parameters the unit reports.
    Anything malformed gives None instead of a partial program."""
    points = resource.program_fields.get("switchPoints") if resource else None
    if not isinstance(points, list) or len(points) > MAX_SWITCH_POINTS:
        return None
    parsed: list[dict[str, object]] = []
    for point in points:
        if not isinstance(point, dict):
            return None
        day, minutes = point.get("dayOfWeek"), point.get("time")
        parameters = point.get("parameters")
        if (
            day not in DAYS
            or isinstance(minutes, bool)
            or not isinstance(minutes, int)
            or not 0 <= minutes <= 1440
            or not isinstance(parameters, dict)
        ):
            return None
        mode, setpoint = (
            parameters.get("operationMode"),
            parameters.get("temperatureSetpoint"),
        )
        fan = parameters.get("fanSpeed")
        parsed.append(
            {
                "day": day,
                "time": f"{minutes // 60:02d}:{minutes % 60:02d}",
                "mode": mode if isinstance(mode, str) else None,
                "setpoint": float(setpoint)
                if isinstance(setpoint, int | float) and not isinstance(setpoint, bool)
                else None,
                "fan": fan if isinstance(fan, str) else None,
            }
        )
    return parsed


@dataclass(frozen=True, slots=True)
class AirconSnapshot:
    """One cycle: the readable resources and why the others are missing."""

    resources: Mapping[str, Resource] = field(default_factory=dict)
    missing: Mapping[str, str] = field(default_factory=dict)
    received: float = 0.0
    # #187: the members taken from a list, with that list.
    sources: Mapping[str, str] = field(default_factory=dict)


# K8: at most this many members of a list in the diagnostics.
MAX_DIAGNOSTIC_MEMBERS: Final = 32


def _member_name(path: str) -> str:
    """A member path without the common prefix (``/airConditioning/``)."""
    return path.removeprefix(f"{BASE}/").removeprefix("/")


def _member_metadata(resource: Resource) -> dict[str, object]:
    """K8: what a list says about a member, without its value: unit, limits,
    step, write flag, number of options and whether a value came along."""
    metadata = resource.metadata
    return {
        "type": metadata.resource_type or "none",
        "unit": metadata.unit,
        "min": metadata.minimum,
        "max": metadata.maximum,
        "step": metadata.step_size,
        "writeable": metadata.writable,
        "options": len(metadata.allowed_values),
        "has_value": resource.has_value,
    }


def _no_answer(err: Exception) -> bool:
    """A failed cycle that got no answer: no connection, a timeout, a server
    error or a limit, but no explicit refusal of the request."""
    return isinstance(err, UpdateFailed) and not explicit_refusal(
        getattr(err.__cause__, "status", None)
    )


class AirconCoordinator(CloudHoldCoordinator[AirconSnapshot]):
    """Poll one air conditioner and write its controls.

    Over a short cloud blip the entities show their last readings (see
    ``family_hold``); ``current()`` stays strict for every write.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        client: PointTClient,
        gateway: Gateway,
        entry: BoschBuderusConfigEntry,
        *,
        connection_id: str | None = None,
    ) -> None:
        self.connection_id = connection_id
        friendly = (
            EntryConfiguration(entry, connection_id).polling_profile()
            is PollingProfile.CLOUD_FRIENDLY
        )
        self.interval = 120 if friendly else 60
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} air conditioner",
            update_interval=timedelta(seconds=self.interval),
            config_entry=entry,
        )
        self.client = client
        self.gateway = gateway
        self.system: SystemType | None = None
        # "pending" until both detection paths answered, then "detected" or
        # "no_air_conditioner" (kept until the next start).
        self.detection = "pending"
        self.error: str | None = None
        self.data = AirconSnapshot()
        self._lock = asyncio.Lock()
        self._write_service = WriteService(client, read_back_schedule=READ_BACK_DELAYS)
        self._program_service = SwitchProgramService(client)
        self.writes_sent = 0
        self.writes_refused = 0
        self.program_writes: dict[str, int] = {}
        # P51b (X115): the traces of the last changes (diagnostics).
        self.write_traces = WriteTraces()
        # P01.7: the unit's notifications. Their entities appear once the
        # list answered (``notifications_read``); 403 or 404 adds nothing.
        self.faults = FaultTracker(
            hass, entry.entry_id, gateway.gateway_id, FaultFamily.AIR_CONDITIONER
        )
        self.notifications_read = False
        self._faults_loaded = False
        # #187: the members read on their own (their list carries no value
        # for them, or the unit has no readable list), read along with the
        # lists from the next cycle on; how each list answered in the last
        # cycle with readings, and when it was last read.
        self._leaf_paths: tuple[str, ...] = ()
        # W1: the members held from a list that did not answer.
        self._held_paths: tuple[str, ...] = ()
        self._list_states: dict[str, str] = {}
        self._lists_read: dict[str, datetime] = {}
        # When the reading right after a confirmed change was asked for; a
        # refusal came in the cycle in progress.
        self._follow_up_due: float | None = None
        self._cycle_refused = False

    # Readings

    def current(self) -> bool:
        """Whether the last cycle succeeded and is not older than two."""
        return bool(
            self.last_update_success
            and self.system is not None
            and self.data.received
            and monotonic() - self.data.received <= 2 * self.interval
        )

    def shown(self) -> bool:
        """The display: the readings are current, or the last cycle failed
        within the hold (short cloud blip) and they were current before."""
        if self.current():
            return True
        return bool(
            self.cloud_holding()
            and self.system is not None
            and self.data.received
            and monotonic() - self.data.received
            <= 2 * self.interval + GRACE_MAX_SECONDS
        )

    def _hold_blocked(self) -> bool:
        return self._source_stopped()

    def resource(self, path: str) -> Resource | None:
        """The reading of ``path`` as displayed (current, or held over a short
        cloud blip); None when missing or outdated. A write checks
        ``current()`` itself."""
        return self.data.resources.get(path) if self.shown() else None

    def value(self, path: str) -> object:
        resource = self.resource(path)
        return resource.value if resource is not None and resource.has_value else None

    def referenced(self, path: str) -> bool:
        """Whether the unit names the function in its function lists.

        #187: as in the apps, the standard functions (power, mode, setpoint,
        room temperature, fan, louvres) belong to ``standardFunctions``, the
        extra functions and the timers to ``advancedFunctions``
        (``LIST_MEMBERS``). A function either list names counts; otherwise
        its own readable list decides, and without one the readable leaf
        decides alone. Schedules and the solar state are no offered
        functions (``OFFERING_LISTS``).
        """
        own = LIST_OF.get(path)
        if own not in OFFERING_LISTS:
            return True
        if any(
            reference.path == path
            for listing in OFFERING_LISTS
            if (resource := self.data.resources.get(listing)) is not None
            for reference in resource.references
        ):
            return True
        listing = self.data.resources.get(own)
        return listing is None or not listing.references

    def control_context(self) -> ControlContext:
        """The write context of every control of the unit."""
        return AIRCON_CONTEXT

    def control_ready(self, path: str) -> bool:
        """A current, referenced and writable control with a released policy."""
        resource = self.resource(path)
        return (
            resource is not None
            and self.referenced(path)
            and assess_control(resource, AIRCON_CONTEXT).eligible
        )

    async def _async_update_data(self) -> AirconSnapshot:
        async with self._lock:
            due, self._follow_up_due = self._follow_up_due, None
            follow_up = (
                due is not None and monotonic() - due <= FOLLOW_UP_WINDOW_SECONDS
            )
            try:
                return await self.hold_cycle(lambda: self._read_cycle(follow_up))
            except Exception as err:
                # As on a heating system: without an answer the last confirmed
                # fault state stays shown within its validity limit (held) but
                # is no longer confirmed, and the bell and the entities learn
                # it. An explicit refusal, a rejected sign-in, a stopped source
                # or an unexpected error ends it.
                self.faults.mark_unavailable(hold=_no_answer(err))
                raise
            finally:
                self.settle_hold()

    async def _read_cycle(self, follow_up: bool) -> AirconSnapshot:
        """One cycle; ``follow_up``: the reading right after a confirmed
        change. Without an answer for it (no connection, a timeout, a server
        error) it is no outage: the readings of the last cycle stay within
        their validity and the next regular cycle reads them. A refusal, a
        rate limit and a rejected sign-in keep their rules."""
        error = self.error
        self._cycle_refused = False
        try:
            return await self._read()
        except UpdateFailed as err:
            if not (
                follow_up
                and self.last_update_success
                and self.data is not None
                and self.data.received
                and not self._cycle_refused
                and self.error != "rate_limited"
                and _no_answer(err)
            ):
                raise
            self.error = error
            return self.data

    async def _read(self) -> AirconSnapshot:
        resources: dict[str, Resource] = {}
        missing: dict[str, str] = {}
        try:
            if self.detection == "pending":
                await self._detect()
            if self.system is None:
                self.error = None
                return AirconSnapshot(received=monotonic())
            # #187: the lists and the notifications, the members read on their
            # own in the last cycle and the offered programs: one request.
            paths = (*POLL_PATHS, *self._leaf_paths, *self._program_paths())
            # Paths the unit does not offer (403 or 404 in the last cycle with
            # readings, for example its notifications) answer so every time.
            settled = self._settled_refusals()
            results = await self._bulk(paths, settled)
            self._collect(results, paths, resources, missing)
            states = {
                item.path: _list_state(item)
                for item in results
                if item.path in LIST_MEMBERS
            }
            sources, needed, held = self._from_lists(resources, missing, states)
            # A member whose list carries no value for it, first seen in this
            # cycle (or a unit without a readable list): read on its own in a
            # second request, from the next cycle on along with the lists.
            extra = tuple(path for path in needed if path not in paths)
            if extra:
                more = await self._bulk(extra, settled)
                self._collect(more, extra, resources, missing)
                results = (*results, *more)
        except AuthenticationError as err:
            self.error = "authentication"
            raise ConfigEntryAuthFailed("Air conditioner sign-in failed") from err
        except SourceStopped:
            raise
        except PointTError as err:
            self.error = (
                "rate_limited" if isinstance(err, RateLimited) else ("request_failed")
            )
            if explicit_refusal(getattr(err, "status", None)):
                self._cycle_refused = True
                self.hold_refuses()
            raise UpdateFailed("Air conditioner request failed") from err
        await self._read_notifications(results)
        if not resources.keys() - set(held):
            # W1: readings held from a list are no answer of this cycle.
            # Offline or unreachable: every entity becomes unavailable (after
            # the hold over a short blip) and the unit is not detected again.
            # An explicit refusal is never held.
            self.error = "no_reading"
            if any(
                explicit_refusal(item.status) and not settled_refusal(item, settled)
                for item in results
            ):
                self._cycle_refused = True
                self.hold_refuses()
            raise UpdateFailed("The air conditioner answered no path")
        self.error = None
        self._leaf_paths = needed
        self._held_paths = held
        self._list_states = states
        now = dt_util.utcnow()
        for listing, state in states.items():
            if state == "read":
                self._lists_read[listing] = now
        return AirconSnapshot(resources, missing, monotonic(), sources)

    async def _bulk(
        self, paths: tuple[str, ...], settled: Mapping[str, int]
    ) -> tuple[BatchItemResult, ...]:
        """One bulk request of the cycle. P21.9: a wave of 406 answers is a
        short refusal of the whole gateway; its items count as answers
        without data (held)."""
        return without_refusal_wave(
            await self.client.get_resources_bulk(self.gateway.gateway_id, paths),
            settled,
        )

    def _collect(
        self,
        results: tuple[BatchItemResult, ...],
        paths: tuple[str, ...],
        resources: dict[str, Resource],
        missing: dict[str, str],
    ) -> None:
        for item in results:
            if item.status == 429 or isinstance(item.error, RateLimited):
                self.error = "rate_limited"
                raise UpdateFailed("Air conditioner requests are paused")
            if item.ok and item.resource is not None and item.path in paths:
                resources[item.path] = item.resource
                missing.pop(item.path, None)
            elif item.path in paths:
                missing[item.path] = (
                    f"http_{item.status}" if item.status else "invalid_payload"
                )

    def _from_lists(
        self,
        resources: dict[str, Resource],
        missing: dict[str, str],
        states: Mapping[str, str],
    ) -> tuple[dict[str, str], tuple[str, ...], tuple[str, ...]]:
        """#187: the members with the reading their list carries, as in the
        apps, the members still to be read on their own and the members held.

        A member a readable list carries with a value takes that reading (a
        reading of its own path in this cycle gives way to it). One a list
        names without a value, one whose own list the unit does not offer
        (403, 404, no list) or names nothing, and one of the schedule or
        solar list that list does not carry, is read on its own. Without an
        answer of its list in this cycle only a member read on its own before
        stays so; a function a readable function list does not name is not
        offered (not kept).

        W1: a member taken from a list that got no answer in this cycle
        (server error, timeout) keeps its last reading from that list within
        the validity limit (``_list_hold_valid``), as a single reading
        without an answer keeps its last good value."""
        sources: dict[str, str] = {}
        needed: list[str] = []
        held: list[str] = []
        listings = {
            listing: resources[listing]
            for listing in LIST_MEMBERS
            if listing in resources
        }
        for path in LISTED_PATHS:
            named = False
            for listing, resource in listings.items():
                if not any(reference.path == path for reference in resource.references):
                    continue
                named = True
                reading = embedded(resource, path)
                if reading is not None:
                    resources[path] = reading
                    missing.pop(path, None)
                    sources[path] = listing
                    break
            if path in sources:
                continue
            previous = self.data.sources.get(path)
            if (
                previous is not None
                and previous not in listings
                and states.get(previous) == "unanswered"
                and self._list_hold_valid(previous)
                and (last := self.data.resources.get(path)) is not None
            ):
                resources[path] = last
                missing.pop(path, None)
                sources[path] = previous
                held.append(path)
                continue
            own = LIST_OF[path]
            own_listing = listings.get(own)
            if (
                named
                or (own_listing is not None and not own_listing.references)
                or (own_listing is not None and own not in OFFERING_LISTS)
                or (own_listing is None and states.get(own) == "refused")
                or (own_listing is None and path in self._leaf_paths)
            ):
                needed.append(path)
            else:
                resources.pop(path, None)
                missing.pop(path, None)
        return sources, tuple(needed), tuple(held)

    def _list_hold_valid(self, listing: str) -> bool:
        """W1: whether the last answer of ``listing`` is within the validity
        limit of a cloud reading (three polling intervals)."""
        read_at = self._lists_read.get(listing)
        limit = timedelta(
            seconds=LIST_HOLD_INTERVALS * self.interval + LIST_HOLD_SLACK_SECONDS
        )
        return read_at is not None and dt_util.utcnow() - read_at <= limit

    def _settled_refusals(self) -> dict[str, int]:
        """The paths that answered 403 or 404 in the last cycle with readings,
        with that answer."""
        return {
            path: status
            for status in SETTLED_REFUSALS
            for path, reason in self.data.missing.items()
            if reason == f"http_{status}"
        }

    async def _read_notifications(self, results: tuple[BatchItemResult, ...]) -> None:
        """P01.7: the notifications of the bulk answer, as on a heating gateway."""
        if not self._faults_loaded:
            await self.faults.async_load()
            self._faults_loaded = True
        answers = tuple(item for item in results if item.path == NOTIFICATIONS)
        self.faults.record_results(answers)
        listed = {
            item.path: item.resource
            for item in answers
            if item.ok and item.resource is not None
        }
        if listed:
            self.notifications_read = True
            self.faults.process_resources(listed, successful_paths=set(listed))
        elif answers:
            # Read without data: the state is no longer confirmed, and the bell
            # and the entities learn it. Whether it stays held is decided above
            # by the answer of the list.
            self.faults.mark_unavailable(hold=True)

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        await self.faults.async_close()

    def _program_paths(self) -> tuple[str, ...]:
        """The programs the unit offered in the last cycle (the allowed values
        of the active program), read along in the same bulk request: no
        request of their own. RAC-D16: only the two programs the apps read."""
        active = self.data.resources.get(ACTIVE_PROGRAM)
        if active is None:
            return ()
        named = [*active.metadata.allowed_values, active.value]
        return tuple(
            program_path(program) for program in READ_PROGRAM_IDS if program in named
        )

    def program_paths(self) -> tuple[str, ...]:
        """The programs with a current reading, sorted."""
        return tuple(
            sorted(
                path
                for path in self.data.resources
                if program_kind(path) is not None and self.resource(path) is not None
            )
        )

    def program_readings(self) -> dict[str, Resource]:
        """The current readings, for the program rules."""
        return dict(self.data.resources) if self.shown() else {}

    def program_active(self, path: str) -> bool | None:
        """Whether ``path`` is the active program; ``None`` when unknown."""
        value = self.value(ACTIVE_PROGRAM)
        # A list or an object is no program (never looked up in the set).
        if not isinstance(value, str) or value not in PROGRAM_IDS:
            return None
        return program_path(value) == path

    def switch_points(self) -> list[dict[str, object]] | None:
        """The switch points of the active program, or None when unknown."""
        value = self.value(ACTIVE_PROGRAM)
        if not isinstance(value, str) or value not in PROGRAM_IDS:
            return None
        return parse_switch_points(self.resource(program_path(value)))

    async def _detect(self) -> None:
        results = await self.client.get_resources_bulk(
            self.gateway.gateway_id, DETECTION_PATHS
        )
        read = {
            item.path: item.resource.value
            for item in results
            if item.ok and item.resource is not None and item.resource.has_value
        }
        if any(item.status == 429 for item in results):
            raise RateLimited(None)
        if BUS_PATH not in read:
            # Not answered: detected again in the next cycle.
            if any(
                item.path == BUS_PATH and item.status in (403, 404) for item in results
            ):
                self.detection = "no_air_conditioner"
            return
        self.system = system_type(read.get(BUS_PATH), read.get(MODEL_PATH))
        self.detection = "detected" if self.system else "no_air_conditioner"

    # Writes

    def control_status(self) -> tuple[str | None, datetime | None]:
        """Why a command cannot be sent now (``control.cloud_down_error``)."""
        if self._source_stopped():
            return "cloud_stopped", None
        remaining = getattr(getattr(self.client, "backoff", None), "remaining", 0.0)
        if isinstance(remaining, int | float) and remaining > 0:
            return "rate_limited", dt_util.utcnow() + timedelta(seconds=remaining)
        if not self.last_update_success:
            return "cloud_unreachable", None
        return None, None

    def _source_stopped(self) -> bool:
        return False

    @asynccontextmanager
    async def _transaction(
        self,
        deadline: float | None = None,
        *,
        kind: str = KIND_SETTING,
        path: str | None = None,
    ) -> AsyncIterator[None]:
        """One change under the unit's lock; P51b: traced like a change of a
        gateway (``write_traces``), ``kind`` and ``path`` say what it
        concerns."""
        if deadline is None:
            deadline = WRITE_DEADLINE_SECONDS
        with traced_transaction(
            self.write_traces, kind=kind, path=path, mask=_mask_program
        ) as run:
            try:
                async with asyncio.timeout(WRITE_LOCK_TIMEOUT):
                    await self._lock.acquire()
            except TimeoutError as err:
                raise WriteBusy(
                    "A reading held the unit; the change was not sent"
                ) from err
            try:
                with send_window(deadline) as window:
                    run.window = window
                    try:
                        async with asyncio.timeout(deadline) as scope:
                            yield
                    except TimeoutError as err:
                        if not scope.expired():
                            raise
                        if window.sent:
                            raise WriteDeadlineExceeded(
                                "The change was not confirmed in time; not sent again"
                            ) from err
                        raise WriteBusy("The change could not start in time") from err
            finally:
                self._lock.release()

    async def async_write(
        self,
        path: str,
        value: str | float,
        policy: EnumWritePolicy | NumberWritePolicy,
    ) -> Resource:
        """Read the control (and what it depends on) fresh, send it once and
        confirm it by reading back. Nothing is sent again."""
        if not self.current() or path not in self.data.resources:
            raise WriteValidationError("The control has no current reading")
        gateway_id = self.gateway.gateway_id
        # #187: a member taken from a list is read through that list, before
        # the change and for its read-back (as the apps reload the list after
        # a change); the PUT goes to its own path.
        source = self.data.sources.get(path)
        reader = self._list_reader(source) if source is not None else None
        async with self._transaction(path=path):
            guards = WRITE_GUARDS.get(path, ())
            fresh = await self._fresh_readings(
                gateway_id, (path, *WRITE_READ_ALONG.get(path, ()), *guards)
            )
            resource = fresh.get(path)
            if resource is None:
                raise WriteValidationError("The control cannot be read now")
            self._publish(fresh)
            if any(
                guard in self.data.resources and guard not in fresh for guard in guards
            ):
                # A reading the change depends on (the unit's solar state)
                # exists on this unit but cannot be read now.
                raise WriteValidationError("A reading of the change cannot be read now")
            try:
                if isinstance(policy, EnumWritePolicy) and isinstance(value, str):
                    result = await self._write_service.async_write_enum(
                        gateway_id,
                        resource,
                        value,
                        policy,
                        current=resource,
                        related=fresh,
                        on_sent=self._sent,
                        context=AIRCON_CONTEXT,
                        reader=reader,
                    )
                elif (
                    isinstance(policy, NumberWritePolicy)
                    and isinstance(value, int | float)
                    and not isinstance(value, bool)
                ):
                    result = await self._write_service.async_write_number(
                        gateway_id,
                        resource,
                        float(value),
                        policy,
                        current=resource,
                        related=fresh,
                        on_sent=self._sent,
                        context=AIRCON_CONTEXT,
                        reader=reader,
                    )
                else:
                    raise WriteValidationError("Value does not match the control")
            except WriteValidationError:
                self.writes_refused += 1
                raise
            self._publish({path: result.resource})
        # Other values may follow a change (a mode resets the fan, for
        # example): read them again instead of trusting the cache. Without an
        # answer this reading is no outage (``_read_cycle``).
        self._follow_up_due = monotonic()
        await self.async_request_refresh()
        return result.resource

    def _sent(self) -> None:
        self.writes_sent += 1

    # Weekly programs

    def _count_program(self, outcome: str) -> None:
        self.program_writes[outcome] = self.program_writes.get(outcome, 0) + 1

    async def async_plan_switch_program(
        self, path: str, plan: SwitchProgramPlan
    ) -> tuple[Resource, Resource | None]:
        """The action ``set_switch_points``: read the program and its
        configuration fresh, let ``plan`` build the week from that reading
        and write it once; ``(fresh, confirmed)``, ``confirmed`` is ``None``
        when nothing was sent."""
        return await self._async_program_write(path, None, (), plan)

    async def async_write_switch_program(
        self, expected: Resource, points: tuple[SwitchPoint, ...]
    ) -> Resource:
        """The options dialog: write the week over the program as shown."""
        _fresh, confirmed = await self._async_program_write(
            expected.path, expected, points, None
        )
        assert confirmed is not None
        return confirmed

    async def _async_program_write(
        self,
        path: str,
        expected: Resource | None,
        points: tuple[SwitchPoint, ...],
        plan: SwitchProgramPlan | None,
    ) -> tuple[Resource, Resource | None]:
        kind = program_kind(path)
        if kind is None or kind.key != "aircon":
            raise WriteValidationError("Unsupported switch program path")
        if not self.current() or path not in self.data.resources:
            raise WriteValidationError("The program has no current reading")
        if expected is not None and self.data.resources[path] != expected:
            self._count_program("refused")
            raise SwitchProgramChanged
        gateway_id = self.gateway.gateway_id
        try:
            async with self._transaction(
                PROGRAM_WRITE_DEADLINE_SECONDS, kind=KIND_SWITCH_PROGRAM, path=path
            ):
                fresh = await self._fresh_readings(
                    gateway_id, (path, SCHEDULE_CONFIGURATION)
                )
                program = fresh.get(path)
                if program is None:
                    raise WriteValidationError("The program cannot be read now")
                self._publish(fresh)
                # The rules need the current configuration: one that cannot
                # be read now is not taken from the last cycle.
                readings = {
                    key: value
                    for key, value in self.data.resources.items()
                    if key != SCHEDULE_CONFIGURATION
                }
                readings.update(fresh)
                if plan is not None:
                    planned = plan(program, readings, None)
                    if planned is None:
                        return program, None
                    expected, points = program, planned
                assert expected is not None
                # The shared write checks the rules against these readings,
                # compares the program once more and sends it once.
                confirmed = await self._program_service.async_write(
                    gateway_id,
                    expected,
                    points,
                    readings,
                    delays=READ_BACK_DELAYS,
                    on_sent=self._program_sent,
                )
                self._publish({path: confirmed})
        except WriteValidationError:
            self.writes_refused += 1
            self._count_program("refused")
            raise
        except PointTError:
            self._count_program("failed")
            raise
        self._count_program("confirmed")
        return program, confirmed

    def _program_sent(self) -> None:
        self.writes_sent += 1
        self._count_program("sent")

    async def _fresh(
        self, gateway_id: str, paths: tuple[str, ...]
    ) -> dict[str, Resource]:
        results = await self.client.get_resources_bulk(
            gateway_id, paths, retryable=False
        )
        read: dict[str, Resource] = {}
        for item in results:
            if item.status == 429 or isinstance(item.error, RateLimited):
                raise (
                    item.error
                    if isinstance(item.error, RateLimited)
                    else (RateLimited(None))
                )
            if item.ok and item.resource is not None and item.path in paths:
                read[item.path] = item.resource
        return read

    async def _fresh_readings(
        self, gateway_id: str, paths: tuple[str, ...]
    ) -> dict[str, Resource]:
        """#187: the current readings of ``paths`` in one request: a member
        taken from a list through that list (with every member the list
        carries again), any other path on its own."""
        sources = self.data.sources
        read = await self._fresh(
            gateway_id, tuple(dict.fromkeys(sources.get(path, path) for path in paths))
        )
        fresh = {path: resource for path, resource in read.items()}
        for listing in LIST_MEMBERS:
            if listing not in read:
                continue
            for member in LIST_MEMBERS[listing]:
                if sources.get(member) != listing:
                    continue
                reading = embedded(read[listing], member)
                if reading is not None:
                    fresh[member] = reading
        return fresh

    def _list_reader(self, listing: str) -> Callable[[str, str], Awaitable[Resource]]:
        """#187: the read-back of a member through its list."""

        async def read(gateway_id: str, path: str) -> Resource:
            resource = await self.client.get_resource(gateway_id, listing)
            reading = embedded(resource, path)
            if reading is None:
                raise InvalidPayload("The list carried no value for the change")
            return reading

        return read

    async def async_reading_shows(self, path: str, value: object) -> bool:
        """RAC-D06: read ``path`` fresh (through its list), publish it and
        tell whether it shows ``value``; a reading that fails shows
        nothing. Nothing is sent."""
        try:
            async with self._lock:
                fresh = await self._fresh_readings(self.gateway.gateway_id, (path,))
        except PointTError:
            return False
        self._publish(fresh)
        reading = fresh.get(path)
        return reading is not None and reading.has_value and reading.value == value

    def _publish(self, fresh: Mapping[str, Resource]) -> None:
        if not fresh:
            return
        resources = {**self.data.resources, **fresh}
        missing = {
            path: reason
            for path, reason in self.data.missing.items()
            if path not in fresh
        }
        self.async_set_updated_data(
            AirconSnapshot(resources, missing, self.data.received, self.data.sources)
        )

    # Diagnostics

    def diagnostics(self) -> dict[str, object]:
        """Shape and freshness only: no values, names, serials or programs."""
        # Program IDs stay out of the report; only whether one was read.
        resources = {
            path: resource
            for path, resource in self.data.resources.items()
            if not path.startswith(f"{SCHEDULE_BASE}/program")
        }
        functions = {
            key: len(listing.references) if listing is not None else None
            for key, listing in (
                ("standard", resources.get(STANDARD_FUNCTIONS)),
                ("advanced", resources.get(ADVANCED_FUNCTIONS)),
            )
        }
        sources = self.data.sources
        return {
            "profile": "pointt_air_conditioner",
            "write_support": True,
            "confirmed_on_hardware": False,
            "system_type": self.system,
            "detection": self.detection,
            "error": self.error,
            "fresh": self.current(),
            "cloud_hold": self.hold_diagnostics(),
            "interval_seconds": self.interval,
            "readable_path_count": len(resources),
            "missing_paths": {
                path: reason
                for path, reason in sorted(self.data.missing.items())
                if not path.startswith(f"{SCHEDULE_BASE}/program")
            },
            "writable_paths": sorted(
                path
                for path, resource in resources.items()
                if resource.metadata.writable
            ),
            "eligible_controls": sorted(
                path for path in resources if self.control_ready(path)
            ),
            "function_references": functions,
            # #187: how each list answered, how many members it named and
            # carried with a value (types and field names only, no values),
            # when it was last read, and where each member's reading came from.
            "lists": self._list_diagnostics(),
            "value_sources": {
                "list": sorted(path for path in sources if path in resources),
                "own_path": sorted(
                    path
                    for path in LISTED_PATHS
                    if path in resources and path not in sources
                ),
                # W1: held from a list that did not answer in the last cycle.
                "held": sorted(self._held_paths),
            },
            "own_path_reads": list(self._leaf_paths),
            "active_program_read": len(resources) < len(self.data.resources),
            "programs_read": len(self.program_paths()),
            "program_edit_issues": self._program_issues(),
            "program_writes": dict(sorted(self.program_writes.items())),
            "writes_sent": self.writes_sent,
            "writes_refused": self.writes_refused,
            # P51b (X115): the last changes with their requests and answers;
            # masked paths and fixed codes, no values or programs.
            "write_traces": self.write_traces.as_dict(),
        }

    def _list_diagnostics(self) -> dict[str, object]:
        report: dict[str, object] = {}
        for listing, name in LIST_NAMES.items():
            resource = self.data.resources.get(listing)
            carried = [
                reference.resource
                for reference in (resource.references if resource else ())
                if reference.resource is not None
            ]
            read_at = self._lists_read.get(listing)
            report[name] = {
                "state": self._list_states.get(listing, "not_read"),
                "references": len(resource.references) if resource else None,
                "with_value": len(carried),
                "types": sorted(
                    {item.metadata.resource_type or "none" for item in carried}
                ),
                "unknown_fields": sorted(
                    {field for item in carried for field in item.unknown_fields}
                )[:20],
                "read_at": read_at.isoformat(timespec="seconds") if read_at else None,
                # K8: the metadata of each member the list carries (no values),
                # to compare units, limits, steps and write flags with the apps.
                "members": {
                    _member_name(item.path): _member_metadata(item)
                    for item in carried[:MAX_DIAGNOSTIC_MEMBERS]
                },
            }
        return report

    def _program_issues(self) -> list[str]:
        """Why each program cannot be changed (``editable`` otherwise);
        tokens only, no program IDs."""
        readings = self.program_readings()
        return sorted(
            {
                edit_issue(resource, readings) or "editable"
                for path in self.program_paths()
                if (resource := self.resource(path)) is not None
            }
        )
