"""The write path of the Open Web API (Plan 3.10, 3.12; package OA-6).

The coordinator keeps its write transaction (lock, deadline, guards, one
request, read-back, publishing); what an access with a quota changes lives
here, so the coordinator only wires it:

- **Ways** (``WriteWay``): ``ready()``, ``write(path, value)``,
  ``read_back(paths, optional)``. The write service of a coordinator keeps a list of
  ways (``write_ways``); the cloud way is the client of the coordinator.
  The local access of a K40 only reads: a plant in OL writes through the Open
  Web API, never locally; a backup way (OA-RES) only while the backup runs.
  The ways of an iCom plant stay those of ``icom_write.WriteRoute`` (P16c).
- **Schedule** (``OPEN_WEB_API_WRITE_PLAN``): one PUT, read back after 3 s
  and 10 s as a bulk query; above the target of the writes exactly once,
  after 10 s. The read-back after 10 s takes the readings of a cycle due by
  then along in its bulk query (``bundle``); the cycle then asks only for
  the rest. The guards are read in one bulk query, only those outside their
  validity (``read_guards``). The deadline of the transaction is the
  coordinator's (``WRITE_TRANSACTION_DEADLINE`` 60 s); a change waits for
  the write lock of its plant and the lock of its coordinator at most
  ``WRITE_LOCK_TIMEOUT`` (75 s) in all.
- **Never repeated**: a change is sent once; only the client repeats a burst
  429 once. A request the gate held back (``RequestDeferred``) was not
  sent: ``WriteDeferred``, never a failure that counts, never repeated.
- **Generation**: a read-back never confirms over a way whose generation
  changed during the transaction (``GenerationChanged``): the sent value
  is reported "not confirmed" (``write_unconfirmed``).
- **Locks only after server evidence**: the cooldown of a path is the
  gate's (a 429 on a PUT or a 2xx with the write rule used up); the pinned
  write limits are only shown, never booked (``write_limit``).
- **Missing guards** (B-044, ``MISSING_GUARDS``): a guard whose path the
  access lacks is blocked with a reason unless released with a documented
  reason; the climate offers no "off" of its heating side under O and OL
  (``off_blocked``).
- **New controls** (``AccessWrites``): a coordinator of an access with
  its own write paths names the readings its access can change; a control
  only for others is created only when already registered
  (``control.track_control_entities``).
- **Messages** (``service_error``): the translated errors of Plan 3.12.
- **Hooks OA-RES and OA-7**: ``write_lock(hass, target)`` is the one write
  lock of a plant; ``write_locked(hass, target)`` holds it (at most
  ``WRITE_LOCK_TIMEOUT``, else ``WriteBusy``) and ``write_in_flight`` says
  whether a change runs (the check of G8 in the change of a cloud).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Protocol, cast, runtime_checkable

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .capabilities import (
    AccessBlock,
    GatewayCapabilities,
    ViewCapabilities,
    view_capabilities,
)
from .circuit_switch_off import CENTRAL_SEASON_PATH
from .const import DOMAIN
from .coordinator import Freshness
from .pointt import PointTError, Resource, WriteNotConfirmed, WriteValidationError
from .pointt.exceptions import (
    GatewayRateLimited,
    PathNotOffered,
    RequestDeferred,
    WriteLimited,
)
from .pointt.models import BatchItemResult, JsonValue, WriteRequest, WriteResult
from .request_gate import HELD_BY_LEVEL
from .variable_tariff import TARIFF_ENABLE_PATH
from .write_policies import OPEN_WEB_API_WRITE_PLAN, WritePlan, lock_wait_ends
from .write_policies import WRITE_LOCK_TIMEOUT as WRITE_LOCK_TIMEOUT
from .writes import (
    ControlContext,
    EnumWritePolicy,
    NumberWritePolicy,
    Reader,
    WriteBusy,
    WriteService,
    _not_sent,
)
from .writes import WriteDeferred as WriteDeferred

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .resource_client import ResourceClient

# The translation keys of Plan 3.12 (exceptions, EN/DE in this package).
BLOCKED_BY_ACCESS: Final = "blocked_by_access"
KEY_READ_ONLY: Final = "key_read_only"
WRITE_THROTTLED: Final = "write_throttled"
PATH_NOT_OFFERED: Final = "path_not_offered"
CLOUD_RATE_LIMITED: Final = "cloud_rate_limited"
WRITE_LIMITED: Final = "write_limited"
CLOUD_UNAVAILABLE: Final = "cloud_unavailable"
WRITE_UNCONFIRMED: Final = "write_unconfirmed"
# RV-OA-6 W3: the same refusals when no time is known (never an empty time).
CLOUD_RATE_LIMITED_LATER: Final = "cloud_rate_limited_later"
WRITE_LIMITED_LATER: Final = "write_limited_later"
# The reasons of the gate that name a time (HeldBack.until).
COOLDOWN: Final = "cooldown"
PAUSED: Final = frozenset({"paused_gateway", "paused_access"})
# The one function of an Open Web API account: the settings of the gateway
# (the PUT templates of the pin). Every other function of the app's account
# (holidays, programs, clock, ...) is refused with a clear message.
GATEWAY_SETTINGS: Final = "gateway_settings"


class WriteBlocked(WriteValidationError):
    """The active access does not take this change (``blocked_by_access``):
    refused before any request; ``reason`` is the ``AccessBlock``."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The access does not take this change ({reason})")
        self.reason = reason


class GenerationChanged(PointTError):
    """The access changed during the transaction: the old way never confirms."""


def deferred(error: RequestDeferred) -> WriteDeferred:
    """The refusal of a change whose request the gate held back."""
    return WriteDeferred(
        str(getattr(error, "reason", "deferred")), getattr(error, "until", None)
    )


# ------------------------------------------------------------------ ways
@runtime_checkable
class WriteWay(Protocol):
    """One way a change can take (Plan 3.10)."""

    def ready(self) -> bool:
        """Whether the way can take a change now."""

    async def write(self, path: str, value: JsonValue) -> None:
        """Send the one request of a change."""

    async def read_back(
        self, paths: Sequence[str], optional: Sequence[str] = ()
    ) -> Mapping[str, Resource]:
        """Read these paths in one request (bulk query); an ``optional`` path
        read in the same request is left out when it is not answered."""


def _answered(
    results: Iterable[BatchItemResult], paths: Sequence[str]
) -> dict[str, Resource]:
    """The readings of the answer; every path of ``paths`` is needed."""
    found: dict[str, Resource] = {}
    for item in results:
        resource = item.resource
        if item.ok and resource is not None and resource.path == item.path:
            found[item.path] = resource
    for path in paths:
        if path in found:
            continue
        error = next(
            (
                item.error
                for item in results
                if item.path == path and item.error is not None
            ),
            None,
        )
        raise error or PointTError("The read-back did not answer the path")
    return found


@dataclass(slots=True)
class ClientWay:
    """The cloud way: the resource client of the coordinator."""

    client: Any
    gateway_id: str
    usable: Callable[[], bool] = lambda: True

    def ready(self) -> bool:
        return self.usable()

    async def write(self, path: str, value: JsonValue) -> None:
        await self.client.put_resource_value(self.gateway_id, path, value)

    async def read_back(
        self, paths: Sequence[str], optional: Sequence[str] = ()
    ) -> Mapping[str, Resource]:
        needed = list(dict.fromkeys(paths))
        wanted = list(dict.fromkeys((*needed, *optional)))
        results = tuple(await self.client.get_resources_bulk(self.gateway_id, wanted))
        return _answered(results, needed)


def write_ways(
    cloud: WriteWay,
    *,
    local: WriteWay | None = None,
    reserve: WriteWay | None = None,
    reserve_active: bool = False,
) -> tuple[WriteWay, ...]:
    """The ways of a plant's changes in their order (OA-I-05): the cloud of
    the mode (A and AL: the app, O and OL: the Open Web API); the backup way
    only while the backup runs (OA-RES); the local access of a K40 never (it
    only reads; ``local`` is named so the rule is one place)."""
    del local  # OL writes through the Open Web API, never locally.
    ways: list[WriteWay] = [cloud]
    if reserve is not None and reserve_active:
        ways.append(reserve)
    return tuple(ways)


# ---------------------------------------------------------------- service
async def _read_back_wait(seconds: float) -> None:
    """The wait before a read-back: ``asyncio.sleep`` looked up when it runs
    (OA-5a-N3), not bound once at import as a default value, so a sleep put
    in its place later (a test clock) is the one that waits."""
    await asyncio.sleep(seconds)


class WayWriteService(WriteService):
    """The write service of a coordinator with a list of ways (Plan 3.10):
    the first way that is ready takes the change; a second way is hooked in
    without a change here (OA-U-26). The way is chosen once per change; its
    reads and its request go over it (RV-OA-6 K6).

    ``bundle`` names the readings of a cycle due now; the last read-back of
    the plan's schedule (after 10 s) reads them in its bulk query and hands
    them to ``bundled`` (Plan 3.10: bundled with a due cycle). The read-back
    keeps its time and is one request, as before. Before a change is sent,
    ``forget`` drops what earlier read-backs took along: those values are
    older than the change, its path and the values it moves (RV-OA-6 R4-W1,
    R5-W1)."""

    def __init__(
        self,
        ways: Sequence[WriteWay],
        *,
        plan: WritePlan = OPEN_WEB_API_WRITE_PLAN,
        generation: Callable[[], object] = lambda: None,
        above_target: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        bundle: Callable[[], Sequence[str]] = tuple,
        bundled: Callable[[Mapping[str, Resource]], None] = lambda _found: None,
        forget: Callable[[Sequence[str]], None] = lambda _paths: None,
    ) -> None:
        if not ways:
            raise ValueError("A write service needs a way")
        self.ways = list(ways)
        self._plan = plan
        self._generation = generation
        self._above_target = above_target
        self._bundle = bundle
        self._bundled = bundled
        self._forget = forget
        self._way: WriteWay = self.ways[0]
        # The base service reads and writes only single paths of its client.
        client = cast("ResourceClient", _WayClient(self))
        super().__init__(
            client,
            sleep=_read_back_wait if sleep is None else sleep,
            read_back_schedule=plan.read_back_delays,
        )

    def way(self) -> WriteWay:
        """The first way that can take a change now."""
        for way in self.ways:
            if way.ready():
                return way
        raise WriteDeferred("no_way")

    def read_back_delays(
        self,
        context: ControlContext | None,
        policy: EnumWritePolicy | NumberWritePolicy | None = None,
    ) -> tuple[float, ...]:
        """Plan 3.10: 3 s and 10 s; above the target of the writes once."""
        above = self._plan.above_target_delays
        if (
            above is not None
            and (policy is None or not policy.read_back_delays)
            and self._above_target()
        ):
            return above
        return super().read_back_delays(context, policy)

    async def async_write_enum(self, *args: Any, **kwargs: Any) -> WriteResult:
        """The way is chosen before the fresh reads of the change."""
        self._way = self.way()
        return await super().async_write_enum(*args, **kwargs)

    async def async_write_number(self, *args: Any, **kwargs: Any) -> WriteResult:
        """The way is chosen before the fresh reads of the change."""
        self._way = self.way()
        return await super().async_write_number(*args, **kwargs)

    async def _async_write(
        self,
        request: WriteRequest,
        resource: Resource,
        policy: EnumWritePolicy | NumberWritePolicy,
        context: ControlContext | None,
        on_sent: Callable[[], None] | None,
        *,
        related: Mapping[str, Resource] | None = None,
        reader: Reader | None = None,
    ) -> WriteResult:
        way = self._way
        generation = self._generation()
        delays = self.read_back_delays(context, policy)
        planned = delays in (
            self._plan.read_back_delays,
            self._plan.above_target_delays,
        )
        reads = iter(range(len(delays), 0, -1))
        self._forget((request.path,))

        async def read_back(gateway_id: str, path: str) -> Resource:
            if self._generation() != generation:
                # Never confirmed over the old way (OA-F-31).
                raise GenerationChanged("The access changed during the change")
            last = next(reads, 0) == 1 and planned
            along = (
                tuple(item for item in self._bundle() if item != path) if last else ()
            )
            found = await way.read_back((path,), along)
            if along:
                self._bundled({item: found[item] for item in along if item in found})
            return found[path]

        return await super()._async_write(
            request,
            resource,
            policy,
            context,
            on_sent,
            related=related,
            reader=reader or read_back,
        )

    async def _put(
        self,
        request: WriteRequest,
        resource: Resource,
        on_sent: Callable[[], None] | None,
    ) -> None:
        """The one request of a change on the chosen way; a request the gate
        held back was not sent (``on_sent`` is not called)."""
        try:
            await self._way.write(resource.path, request.value)
        except RequestDeferred as err:
            raise deferred(err) from err
        except BaseException as err:
            if on_sent is not None and not _not_sent(err):
                on_sent()
            raise
        if on_sent is not None:
            on_sent()


class _WayClient:
    """The reads of the base service (fresh reads of a contract) on the way
    chosen for the change."""

    def __init__(self, service: WayWriteService) -> None:
        self._service = service

    async def get_resource(self, gateway_id: str, path: str, **_: object) -> Resource:
        return (await self._service._way.read_back((path,)))[path]

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> None:
        await self._service._way.write(path, value)


# ----------------------------------------------------------------- guards
async def read_guards(
    coordinator: Any,
    expected: tuple[Resource, ...],
    optional: frozenset[str],
    client: Any,
) -> dict[str, Resource]:
    """Plan 3.10: the readings a change depends on: those still within their
    validity as they are, the others in one bulk query (no single reads); an
    ``optional`` path the gateway refuses or lacks is left out. A query the
    gate holds back sends nothing (``WriteDeferred``)."""
    data = coordinator.data or {}
    found: dict[str, Resource] = {}
    wanted: list[str] = []
    for item in expected:
        snapshot = data.get(item.path)
        if (
            snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
            and snapshot.resource.path == item.path
        ):
            found[item.path] = snapshot.resource
        elif item.path not in wanted:
            wanted.append(item.path)
    if not wanted:
        return found
    try:
        results = tuple(
            await client.get_resources_bulk(coordinator.gateway.gateway_id, wanted)
        )
    except RequestDeferred as err:
        raise deferred(err) from err
    for item in results:
        if item.path not in wanted:
            continue
        if item.ok and item.resource is not None:
            found[item.path] = item.resource
        elif item.path in optional and item.status in (403, 404):
            continue
        else:
            if isinstance(item.error, RequestDeferred):
                raise deferred(item.error) from item.error
            raise item.error or PointTError("A guard was not answered")
    missing = [path for path in wanted if path not in found and path not in optional]
    if missing:
        raise PointTError("A guard was not answered")
    return found


# ------------------------------------------------- missing guards (B-044)
@dataclass(frozen=True, slots=True)
class GuardRule:
    """What holds for a guard whose path an access lacks (B-044)."""

    # What the guard protects.
    protects: str
    # True: the change it guards is blocked (fail-closed, NFR-BS-02).
    blocked: bool
    # Why (a release needs a documented reason and a test).
    reason: str


MISSING_GUARDS: Final[Mapping[str, GuardRule]] = {
    CENTRAL_SEASON_PATH: GuardRule(
        "climate off (P91: off with the summer/winter switching, operating mode off)",
        True,
        "which of the central and the circuit's season switching wins is not "
        "known (circuit_switch_off); missing in k40-web and k40-local",
    ),
    "/system/globalSeasonOptimizer/currentMode": GuardRule(
        "a change of the heating side while the central season is unclear",
        False,
        "a reading the plant reports only besides the central season "
        "switching; without it the circuit's own pair (currentSuWiMode, "
        "readable) decides, as today without the reading",
    ),
    "/heatingCircuits/{hc}/controlType": GuardRule(
        "a change of the circuit while its control type changed",
        False,
        "an installer setting that does not change with a change of the "
        "user; the climate decides with its last known reading, as for a "
        "circuit that never reported it (Plan 3.5)",
    ),
    "/heatingCircuits/{hc}/cooling/controlType": GuardRule(
        "a change of the cooling target while the cooling control type changed",
        False,
        "the cooling settings are no PUT path of the Open Web API: no change "
        "of them is sent",
    ),
    TARIFF_ENABLE_PATH: GuardRule(
        "a mode or setpoint change of an iCom circuit during the tariff optimisation",
        False,
        "iCom only; the Open Web API serves no iCom gateway",
    ),
}


def guard_rule(path: str) -> GuardRule | None:
    """The rule of a missing guard (templates with {hc})."""
    found = MISSING_GUARDS.get(path)
    if found is not None:
        return found
    parts = path.split("/")
    if len(parts) > 2 and parts[1] == "heatingCircuits":
        return MISSING_GUARDS.get("/".join([*parts[:2], "{hc}", *parts[3:]]))
    return None


def off_blocked(coordinator: Any) -> bool:
    """B-044, OA-I-08: the climate offers no "off" while the active access
    lacks the central season switching, unless a valid reading of it is
    there (OL with a local reading; k40-local lacks it as well today)."""
    view = view_capabilities(coordinator)
    if view.offers(CENTRAL_SEASON_PATH):
        return False
    rule = MISSING_GUARDS[CENTRAL_SEASON_PATH]
    if not rule.blocked:
        return False
    snapshot = coordinator.display_snapshot(CENTRAL_SEASON_PATH)
    return not (
        snapshot is not None
        and snapshot.available
        and snapshot.freshness is Freshness.FRESH
    )


def blocked_error(reason: str | None = None) -> ServiceValidationError:
    """The refusal of a change the active access does not take; a key
    without write permission says so (Plan 3.12)."""
    key = KEY_READ_ONLY if reason == AccessBlock.KEY_READ_ONLY else BLOCKED_BY_ACCESS
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


# ---------------------------------------------------------- new controls
@runtime_checkable
class AccessWrites(Protocol):
    """A coordinator whose accesses write only some paths (Plan 3.10): new
    controls only for what a configured access of the plant can change."""

    def access_resources(
        self, resources: Mapping[str, Resource]
    ) -> Mapping[str, Resource]:
        """The readings as the configured accesses of the plant can change
        them: a writable reading none of them writes is read-only."""

    def writes_fingerprint(self) -> object:
        """A value that changes whenever ``access_resources`` would mark
        other paths read-only (compared by identity)."""


def writable_by(
    resources: Mapping[str, Resource], writes: Callable[[str], bool]
) -> dict[str, Resource]:
    """``resources`` with every writable reading ``writes`` refuses read-only."""
    return {
        path: (
            resource
            if not resource.metadata.writable or writes(path)
            else replace(resource, metadata=replace(resource.metadata, writable=False))
        )
        for path, resource in resources.items()
    }


# ------------------------------------------------------------------ views
def open_web_api_view(
    read_paths: frozenset[str],
    put_paths: frozenset[str],
    *,
    read_only: bool = False,
) -> ViewCapabilities:
    """The view of a plant through the Open Web API: it reads the paths of
    the positive list, writes the PUT paths of the pin (Plan 3.5, 3.10); a
    key without write permission blocks every change (first 403 on a PUT)."""
    return ViewCapabilities(
        gateway=GatewayCapabilities(paths_read=read_paths, paths_write=put_paths),
        account_features=frozenset({GATEWAY_SETTINGS}),
        write_block=AccessBlock.KEY_READ_ONLY if read_only else None,
    )


# ------------------------------------------------------------------ locks
_WRITE_LOCKS: Final[HassKey[dict[str, asyncio.Lock]]] = HassKey(f"{DOMAIN}.write_locks")


def write_lock(hass: HomeAssistant, target: str) -> asyncio.Lock:
    """Hook OA-RES: the one write lock of a plant, shared by every way and
    every coordinator of the plant."""
    locks = hass.data.setdefault(_WRITE_LOCKS, {})
    return locks.setdefault(target, asyncio.Lock())


def write_in_flight(hass: HomeAssistant, target: str) -> bool:
    """Whether a change of the plant is running (the check of G8)."""
    lock = hass.data.get(_WRITE_LOCKS, {}).get(target)
    return lock is not None and lock.locked()


@asynccontextmanager
async def write_locked(hass: HomeAssistant, target: str) -> AsyncIterator[None]:
    """Hold the write lock of a plant (hook OA-RES, the check of G8): a
    change, or a step that must not run beside one, waits at most
    WRITE_LOCK_TIMEOUT for it, and for any lock it waits for within only
    for the rest of it; WriteBusy when it is not free by then."""
    lock = write_lock(hass, target)
    # One limit for every lock of the change (RV-OA-6 K2): the lock of the
    # coordinator gets only what is left (write_policies.lock_wait).
    ends = asyncio.get_running_loop().time() + WRITE_LOCK_TIMEOUT.total_seconds()
    try:
        async with asyncio.timeout_at(ends):
            await lock.acquire()
    except TimeoutError as err:
        raise WriteBusy("Another change of the plant is running") from err
    try:
        with lock_wait_ends(ends):
            yield
    finally:
        lock.release()


# --------------------------------------------------------------- messages
def _local_time(wall: float) -> str:
    """The local time a cooldown or pause ends; with the date when it is not
    today."""
    local = dt_util.as_local(datetime.fromtimestamp(wall, UTC))
    if local.date() == dt_util.now().date():
        return local.strftime("%H:%M")
    return local.strftime("%Y-%m-%d %H:%M")


def _never(*_args: object) -> float | None:
    return None


def service_error(
    error: BaseException,
    cooldown: Callable[[], float | None] = _never,
    paused: Callable[[], float | None] = _never,
) -> HomeAssistantError | None:
    """The translated message of a change refused or held back by an access
    with a quota (Plan 3.12), None for any other error. When the evidence
    names no time, ``cooldown`` gives the end of the path's cooldown and
    ``paused`` the end of the pause of the gateway (the gate's); without
    any, the message says "later" (RV-OA-6 W3: never an empty time)."""
    if isinstance(error, WriteBlocked):
        return blocked_error(error.reason)
    if isinstance(error, PathNotOffered) and getattr(error, "status", None) == 0:
        return ServiceValidationError(
            translation_domain=DOMAIN, translation_key=PATH_NOT_OFFERED
        )
    if isinstance(error, WriteLimited):
        return _limited(error.until or cooldown())
    if isinstance(error, WriteDeferred):
        if error.reason == COOLDOWN:
            return _limited(error.until or cooldown())
        if error.reason == HELD_BY_LEVEL:
            return ServiceValidationError(
                translation_domain=DOMAIN, translation_key=WRITE_THROTTLED
            )
        if error.reason in PAUSED:
            return _rate_limited(error.until or paused())
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=CLOUD_UNAVAILABLE
        )
    if isinstance(error, GatewayRateLimited):
        wait = error.retry_after
        return _rate_limited(
            time.time() + wait if wait is not None and wait > 0 else paused()
        )
    if isinstance(error, WriteNotConfirmed) and isinstance(
        error.__cause__, GenerationChanged
    ):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=WRITE_UNCONFIRMED
        )
    return None


@runtime_checkable
class CooldownOwner(Protocol):
    """A coordinator that knows when the cooldown of a written path and the
    pause of its gateway end."""

    def write_cooldown_until(self, path: str) -> float | None:
        """The wall time the cooldown ends, None without one."""

    def write_paused_until(self) -> float | None:
        """The wall time the pause of the gateway ends, None without one."""


async def translated[T](coordinator: object, path: str, write: Awaitable[T]) -> T:
    """Run a change; a refusal of an access with a quota becomes its
    translated message (``service_error``), any other error stays."""
    try:
        return await write
    except PointTError as err:
        if isinstance(coordinator, CooldownOwner):
            owner = coordinator
            found = service_error(
                err,
                lambda: owner.write_cooldown_until(path),
                owner.write_paused_until,
            )
        else:
            found = service_error(err)
        if found is None:
            raise
        raise found from err


def _limited(until: float | None) -> HomeAssistantError:
    if until is None:
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=WRITE_LIMITED_LATER
        )
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=WRITE_LIMITED,
        translation_placeholders={"time": _local_time(until)},
    )


def _rate_limited(until: float | None) -> HomeAssistantError:
    if until is None:
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=CLOUD_RATE_LIMITED_LATER
        )
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=CLOUD_RATE_LIMITED,
        translation_placeholders={"time": _local_time(until)},
    )
