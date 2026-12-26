"""The write path of the Open Web API (Plan 3.10, 3.12; package OA-6).

The coordinator keeps its write transaction (lock, deadline, guards, one
request, read-back, publishing); what an access with a quota changes lives
here, so the coordinator only wires it:

- **Ways** (``WriteWay``): ``ready()``, ``write(path, value)``,
  ``read_back(paths)``. The write service of a coordinator keeps a list of
  ways (``write_ways``); the cloud way is the client of the coordinator.
  The local access of a K40 only reads: a plant in OL writes through the Open
  Web API, never locally; a backup way (OA-RES) only while the backup runs.
  The ways of an iCom plant stay those of ``icom_write.WriteRoute`` (P16c).
- **Schedule** (``OPEN_WEB_API_WRITE_PLAN``): one PUT, read back after 3 s
  and 10 s as a bulk query; above the target of the writes exactly once,
  after 10 s. The guards are read in one bulk query, only those outside their
  validity (``read_guards``). The deadline of the transaction is the
  coordinator's (``WRITE_TRANSACTION_DEADLINE`` 60 s); the write lock of the
  plant waits at most ``WRITE_LOCK_TIMEOUT`` (75 s).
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
  reason; the climate offers no "off" under O and OL (``off_blocked``).
- **Messages** (``service_error``): the translated errors of Plan 3.12.
- **Hooks OA-RES and OA-7**: ``write_lock(hass, target)`` is the one write
  lock of a plant; ``write_locked(hass, target)`` holds it (at most
  ``WRITE_LOCK_TIMEOUT``, else ``WriteBusy``) and ``write_in_flight`` says
  whether a change runs (the check of G8 in the change of a cloud).
"""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass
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
from .write_policies import OPEN_WEB_API_WRITE_PLAN, WritePlan
from .writes import (
    ControlContext,
    EnumWritePolicy,
    NumberWritePolicy,
    Reader,
    WriteBusy,
    WriteService,
)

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
# The reasons of the gate that name a time (HeldBack.until).
COOLDOWN: Final = "cooldown"
PAUSED: Final = frozenset({"paused_gateway", "paused_access"})
# The one function of an Open Web API account: the settings of the gateway
# (the PUT templates of the pin). Every other function of the app's account
# (holidays, programs, clock, ...) is refused with a clear message.
GATEWAY_SETTINGS: Final = "gateway_settings"
# How long a change waits for the write lock of its plant (the coordinator's
# WRITE_LOCK_TIMEOUT).
WRITE_LOCK_TIMEOUT: Final = 75.0


class WriteBlocked(WriteValidationError):
    """The active access does not take this change (``blocked_by_access``):
    refused before any request; ``reason`` is the ``AccessBlock``."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"The access does not take this change ({reason})")
        self.reason = reason


class WriteDeferred(WriteValidationError):
    """The request gate held a request of the change back: nothing was sent,
    nothing is repeated. ``reason`` is the gate's, ``until`` the wall time
    a cooldown or pause ends (None without one)."""

    def __init__(self, reason: str, until: float | None = None) -> None:
        super().__init__(f"The change was not sent ({reason})")
        self.reason = reason
        self.until = until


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

    async def read_back(self, paths: Sequence[str]) -> Mapping[str, Resource]:
        """Read these paths in one request (bulk query)."""


def _answered(
    results: Iterable[BatchItemResult], paths: Sequence[str]
) -> dict[str, Resource]:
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

    async def read_back(self, paths: Sequence[str]) -> Mapping[str, Resource]:
        wanted = list(dict.fromkeys(paths))
        results = tuple(await self.client.get_resources_bulk(self.gateway_id, wanted))
        return _answered(results, wanted)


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
class WayWriteService(WriteService):
    """The write service of a coordinator with a list of ways (Plan 3.10):
    the first way that is ready takes the change; a second way is hooked in
    without a change here (OA-U-26)."""

    def __init__(
        self,
        ways: Sequence[WriteWay],
        *,
        plan: WritePlan = OPEN_WEB_API_WRITE_PLAN,
        generation: Callable[[], object] = lambda: None,
        above_target: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not ways:
            raise ValueError("A write service needs a way")
        self.ways = list(ways)
        self._plan = plan
        self._generation = generation
        self._above_target = above_target
        self._way: WriteWay = self.ways[0]
        # The base service reads and writes only single paths of its client.
        client = cast("ResourceClient", _WayClient(self))
        super().__init__(client, sleep=sleep, read_back_schedule=plan.read_back_delays)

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
        way = self.way()
        generation = self._generation()

        async def read_back(gateway_id: str, path: str) -> Resource:
            if self._generation() != generation:
                # Never confirmed over the old way (OA-F-31).
                raise GenerationChanged("The access changed during the change")
            return (await way.read_back((path,)))[path]

        self._way = way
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
            if on_sent is not None and getattr(err, "request_sent", None) is not False:
                on_sent()
            raise
        if on_sent is not None:
            on_sent()


class _WayClient:
    """The reads of the base service (fresh reads of a contract) on the way
    that takes the change."""

    def __init__(self, service: WayWriteService) -> None:
        self._service = service

    async def get_resource(self, gateway_id: str, path: str, **_: object) -> Resource:
        return (await self._service.way().read_back((path,)))[path]

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> None:
        await self._service.way().write(path, value)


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
            and str(snapshot.freshness) == "fresh"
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
        and str(snapshot.freshness) == "fresh"
    )


def blocked_error(reason: str | None = None) -> ServiceValidationError:
    """The refusal of a change the active access does not take; a key
    without write permission says so (Plan 3.12)."""
    key = KEY_READ_ONLY if reason == AccessBlock.KEY_READ_ONLY else BLOCKED_BY_ACCESS
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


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
    WRITE_LOCK_TIMEOUT for it; WriteBusy when it is not free by then."""
    lock = write_lock(hass, target)
    try:
        async with asyncio.timeout(WRITE_LOCK_TIMEOUT):
            await lock.acquire()
    except TimeoutError as err:
        raise WriteBusy("Another change of the plant is running") from err
    try:
        yield
    finally:
        lock.release()


# --------------------------------------------------------------- messages
def _local_time(wall: float | None) -> str:
    """The local time a cooldown or pause ends; with the date when it is not
    today."""
    if wall is None:
        return ""
    local = dt_util.as_local(datetime.fromtimestamp(wall, UTC))
    if local.date() == dt_util.now().date():
        return local.strftime("%H:%M")
    return local.strftime("%Y-%m-%d %H:%M")


def service_error(
    error: BaseException, cooldown: Callable[[], float | None] = lambda: None
) -> HomeAssistantError | None:
    """The translated message of a change refused or held back by an access
    with a quota (Plan 3.12), None for any other error. ``cooldown`` gives
    the end of the path's cooldown when the evidence named no time."""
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
            return _limited(error.until)
        if error.reason == HELD_BY_LEVEL:
            return ServiceValidationError(
                translation_domain=DOMAIN, translation_key=WRITE_THROTTLED
            )
        if error.reason in PAUSED:
            return _rate_limited(error.until)
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=CLOUD_UNAVAILABLE
        )
    if isinstance(error, GatewayRateLimited):
        return _rate_limited(None)
    if isinstance(error, WriteNotConfirmed) and isinstance(
        error.__cause__, GenerationChanged
    ):
        return HomeAssistantError(
            translation_domain=DOMAIN, translation_key=WRITE_UNCONFIRMED
        )
    return None


@runtime_checkable
class CooldownOwner(Protocol):
    """A coordinator that knows when the cooldown of a written path ends."""

    def write_cooldown_until(self, path: str) -> float | None:
        """The wall time the cooldown ends, None without one."""


async def translated[T](coordinator: object, path: str, write: Awaitable[T]) -> T:
    """Run a change; a refusal of an access with a quota becomes its
    translated message (``service_error``), any other error stays."""
    try:
        return await write
    except PointTError as err:
        owner = coordinator if isinstance(coordinator, CooldownOwner) else None
        found = service_error(
            err, lambda: None if owner is None else owner.write_cooldown_until(path)
        )
        if found is None:
            raise
        raise found from err


def _limited(until: float | None) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=WRITE_LIMITED,
        translation_placeholders={"time": _local_time(until)},
    )


def _rate_limited(until: float | None) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=CLOUD_RATE_LIMITED,
        translation_placeholders={"time": _local_time(until)},
    )
