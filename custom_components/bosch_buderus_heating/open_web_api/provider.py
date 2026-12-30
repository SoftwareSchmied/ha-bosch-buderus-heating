"""The provider of the Open Web API (Plan 3.9, 3.12, 3.13; package OA-4a).

One provider per access (one key). It sends every request of the access
through the request gate (one ticket per request, INV-29) with the client of
the Open Web API, and it applies the rules of Plan 3.12 to every answer
(open_web_api/phases.py):

- the phase of the access (``next_phase``): a single 401 of the current key
  epoch holds the access and is confirmed by one ``GET /gateways`` after at
  least five minutes; a confirmed 401 raises ``ApiKeyRejected`` from then
  on without sending anything (the coordinator turns it into Home
  Assistant's reauthentication through ``SourceUpdates``); while the access
  holds, a request is held back (``HeldBack``, "not sent");
- the state of each gateway (``next_binding``): 504, 422 and a 403 to a
  whole request of the gateway change only that gateway (INV-35); a gateway
  that sends nothing is checked when its check is due, before the next
  request, with one probe of ``/system/basicInfo`` or one list;
- what the key may do (``permission``): the first 403 to a PUT, never a 403
  to a GET; kept by the store of the gate through ``snapshot()``,
  ``restored`` and ``on_change`` and dropped with a new key epoch;
- a path that answers 404 in two cycles an hour apart is no longer asked;
  a path an answer refuses with 403 (a single read or an entry of a bulk
  answer) is not asked until the next search;
- a request that never left (no connection, DNS, TLS: ``request_sent`` is
  False) is sent once more with a new ticket after a short wait, as the app
  cloud repeats it; a request that may have arrived is never repeated.

The list of gateways is kept for an hour (one request at a time; a dialog
asks for a fresh one). Nothing here reads a value, decides a cadence or
knows Home Assistant (R-15); the clock is injected.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from ..cloud_http import SecretValue
from ..platform_gate import CACHE_SECONDS, PlatformGate
from ..pointt.exceptions import (
    ApiKeyRejected,
    GatewayUnsupported,
    PathNotOffered,
    PointTError,
    RequestDeferred,
    RequestTimeout,
    ResourceForbidden,
    ServiceUnavailable,
    SourceStopped,
    WriteLimited,
    WriteRefused,
)
from ..pointt.models import BatchItemResult, JsonValue, Resource
from ..request_gate import (
    GateClock,
    HeldBack,
    Purpose,
    RequestGate,
    Subset,
    SystemClock,
    current_purpose,
    current_reading,
)
from .client import (
    BASIC_INFO_PATH,
    MAX_QUERY_PATHS,
    QUERY_PATH,
    GatewayEntry,
    GatewayKind,
    OpenWebApiClient,
    PageTicket,
    PathCheck,
    path_not_offered,
)
from .phases import (
    AUTH_CONFIRM_SECONDS,
    PERMISSIONS,
    AccessEvent,
    AccessState,
    BindingAction,
    BindingEvent,
    BindingState,
    BindingTrack,
    NotFound,
    Permission,
    Phase,
    PhaseEvent,
    confirmation_due,
    ended_hint,
    next_binding,
    next_permission,
    next_phase,
    note_not_found,
)

_LOGGER = logging.getLogger(__name__)

# A request that never left is sent once more after this wait (as the app
# cloud's read retry, pointt/transport.py RetryPolicy.base_delay).
UNSENT_RETRY_SECONDS: Final = 0.25
# The list of gateways is kept this long (Plan 3.7, platform gate).
GATEWAY_LIST_SECONDS: Final = CACHE_SECONDS
# F-59 (c): a search in which every path answers 404 counts only when a
# second one comes at least this long after the first.
ENDED_CONFIRM_SECONDS: Final = 3600.0
# The version of the snapshot the store of the gate keeps for this access.
SNAPSHOT_VERSION: Final = 1
# The reasons of a request held back by the provider (not sent).
KEY_UNCONFIRMED: Final = "key_unconfirmed"
STALE_KEY: Final = "stale_key"

type StateListener = Callable[[], None]


def still_forbidden(path: str) -> ResourceForbidden:
    """A path an answer refused with 403, not asked until the next search;
    nothing was sent."""
    error = ResourceForbidden(path, 0)
    error.args = ("The path was refused with 403 until the next search",)
    return error


@dataclass(frozen=True, slots=True)
class EntryIdentity:
    """The unique ID and the title of a new entry with the Open Web API only."""

    unique_id: str
    title: str


def entry_identity(flow_id: str, gateways: Sequence[GatewayEntry]) -> EntryIdentity:
    """As for every new entry today: the unique ID of the installation; the
    title names the type of the first gateway the Open Web API serves
    ("Home Comfort K40"), never its ID."""
    first = next((gateway for gateway in gateways if gateway.offered), None)
    title = "Home Comfort" if first is None else f"Home Comfort {first.kind.upper()}"
    return EntryIdentity("installation_" + flow_id, title)


def _sent_status(error: PointTError) -> int | None:
    status = getattr(error, "status", None)
    return status if type(status) is int and status > 0 else None


class OpenWebApiProvider:
    """The requests and the rules of one Open Web API access (module docstring)."""

    def __init__(
        self,
        client: OpenWebApiClient,
        gate: RequestGate,
        *,
        access: str,
        clock: GateClock | None = None,
        allowed_by_kind: Mapping[GatewayKind, PathCheck] | None = None,
        key_expired: Callable[[], bool] = lambda: False,
        restored: Mapping[str, object] | None = None,
        on_change: Callable[[bool], None] | None = None,
        on_state: StateListener | None = None,
    ) -> None:
        self._client = client
        self._gate = gate
        # The scope of the platform endpoints in the gate: the access.
        self._access = access
        self._clock: GateClock = clock or SystemClock()
        self._allowed_by_kind = dict(allowed_by_kind or {})
        self._key_expired = key_expired
        self._on_change = on_change
        self._on_state = on_state
        self._state = AccessState(epoch=client.epoch)
        self._tracks: dict[str, BindingTrack] = {}
        self._permission: Permission = "unknown"
        self._not_found: dict[str, dict[str, NotFound]] = {}
        self._forbidden: dict[str, set[str]] = {}
        self._numbers: dict[str, int] = {}
        self._gateways: tuple[GatewayEntry, ...] | None = None
        self._listed_at: float | None = None
        # GET /gateways of this access (scope: the access, Plan 3.7).
        self._platform: PlatformGate[tuple[GatewayEntry, ...]] = PlatformGate(
            gate, access, fetch_pages=self._fetch_list, clock=self._clock
        )
        self._confirm_lock = asyncio.Lock()
        self._probe_locks: dict[str, asyncio.Lock] = {}
        self._all_not_found_since: float | None = None
        # F-59, RV-OA-UX3 W-1/KL-1 (ON-2 P10): whether the Open Web API ended
        # for this access (None: not known yet) and per gateway whether the
        # note "not supported" is due (True), not due after a good answer
        # (False) or not known yet (absent); restored from the store of the
        # request gate for the same key epoch, so a fresh provider after a
        # reload or a restart does not report "no" before it knows.
        self._ended: bool | None = None
        self._repairs: set[str] = set()
        self._unsupported: dict[str, bool] = {}
        if restored is not None:
            self._restore(restored)

    def __repr__(self) -> str:
        return f"<OpenWebApiProvider {self._state.phase.value}>"

    # ------------------------------------------------------------ state
    @property
    def phase(self) -> Phase:
        return self._state.phase

    @property
    def epoch(self) -> int:
        return self._state.epoch

    @property
    def holding(self) -> bool:
        """A single 401 waits for its confirmation."""
        return self._state.holding

    @property
    def permission(self) -> Permission:
        return self._permission

    @property
    def ended_hint(self) -> bool:
        """F-59 (a): a new key asked for seven days, the key not expired."""
        return ended_hint(
            self._state, self._clock.monotonic(), key_expired=self._key_expired()
        )

    @property
    def access_ended(self) -> bool | None:
        """F-59 (b, c): a new key of an access that has needed one for at
        least ENDED_CONFIRM_SECONDS was refused (401 or 404), or every path
        of two searches an hour apart answered 404 and the list of the key
        confirmed it (401 or 404); False after a good answer or a new key
        whose list answered; None while not known (a fresh provider without
        a stored state)."""
        return self._ended

    def binding_state(self, gateway_id: str) -> BindingState:
        return self._tracks.get(gateway_id, BindingTrack()).state

    def unsupported_repair(self, gateway_id: str) -> bool:
        """The repair of a gateway the Open Web API does not serve is due
        (after the failed 6-h check, or stored so before a restart)."""
        return self._unsupported.get(gateway_id) is True

    def unsupported_known(self, gateway_id: str) -> bool | None:
        """Whether the repair of a gateway is due; None while not known (no
        check failed and no good answer since a start without a stored
        state)."""
        return self._unsupported.get(gateway_id)

    def facts(self) -> tuple[bool | None, dict[str, bool]]:
        """What the store of the request gate keeps for the notes of this
        access in its key epoch: ``access_ended`` and the known states of
        the gateways (``unsupported_known``)."""
        return self._ended, dict(self._unsupported)

    def withdrawn(self, gateway_id: str) -> frozenset[str]:
        """The paths of a gateway no longer asked (404 in two cycles)."""
        return frozenset(
            path
            for path, found in self._not_found.get(gateway_id, {}).items()
            if found.withdrawn
        )

    def forbidden(self, gateway_id: str) -> frozenset[str]:
        """The paths an answer refused with 403, not asked until the next search."""
        return frozenset(self._forbidden.get(gateway_id, ()))

    def confirmation_in(self) -> float | None:
        """Seconds until a held 401 may be confirmed (0: now), None without one."""
        held = self._state.held_since
        if held is None:
            return None
        return max(0.0, held + AUTH_CONFIRM_SECONDS - self._clock.monotonic())

    def replace_key(self, key: object, epoch: int) -> None:
        """A new key (Plan 3.13: ``auth_epoch + 1``): the permission is unknown
        again and every gateway starts over; answers of the old key change
        nothing."""
        if not isinstance(key, SecretValue):
            raise TypeError("The key of an access is a SecretValue")
        if epoch <= self._state.epoch:
            raise ValueError("A new key needs a newer epoch")
        self._client.replace_key(key, epoch)
        self._platform.forget()
        self._step(AccessEvent.NEW_KEY, epoch=epoch)
        self._tracks.clear()
        self._forbidden.clear()
        self._repairs.clear()
        # Every gateway starts over: its state is not known again.
        self._unsupported.clear()
        self._all_not_found_since = None
        # F-59 (b): a new key is saved only once its list answered
        # (check_key, Plan 6.3): the Open Web API has not ended.
        self._ended = False
        self._set_permission("unknown")
        self._notify()

    def note_event(self, kind: AccessEvent) -> None:
        """An event of the access from outside (switched off or on, no
        binding, stopped)."""
        self._step(kind)

    # ------------------------------------------------------------ requests
    def resource_client(self, gateway_id: str) -> OpenWebApiResourceClient:
        """The resource client of one gateway (Plan 3.9, ``ResourceClient``)."""
        return OpenWebApiResourceClient(self, gateway_id)

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        purpose: Purpose | None = None,
        reading: Hashable | None = None,
        subset: Subset = Subset.ALL,
    ) -> Resource:
        """One resource of a gateway; ``subset`` for the admission of the
        gate (in level low discovery only reads its core parts)."""
        if path in self.withdrawn(gateway_id):
            raise path_not_offered(path)
        if path in self.forbidden(gateway_id):
            raise still_forbidden(path)
        self._check_kind(gateway_id, "GET", path)

        async def send() -> Resource:
            return await self._client.get_resource(gateway_id, path)

        result: Resource = await self._send(
            gateway_id,
            "GET",
            path,
            send,
            purpose=purpose,
            reading=reading,
            subset=subset,
        )
        self._found(gateway_id, path)
        return result

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        purpose: Purpose | None = None,
        reading: Hashable | None = None,
        subset: Subset = Subset.ALL,
    ) -> tuple[BatchItemResult, ...]:
        """Any number of resources, at most 10 per bulk query, each query with
        its own ticket; a withdrawn path and a path refused with 403 (until
        the next search) are answered without asking."""
        wanted = list(dict.fromkeys(paths))
        withdrawn = self.withdrawn(gateway_id)
        refused = self.forbidden(gateway_id)
        results: dict[str, BatchItemResult] = {}
        for path in wanted:
            if path in withdrawn:
                error: PointTError = path_not_offered(path)
            elif path in refused:
                error = still_forbidden(path)
            else:
                continue
            results[path] = BatchItemResult(gateway_id, path, None, error=error)
        asked = [path for path in wanted if path not in results]
        for path in asked:
            self._check_kind(gateway_id, "GET", path)
        for start in range(0, len(asked), MAX_QUERY_PATHS):
            chunk = asked[start : start + MAX_QUERY_PATHS]

            async def send(
                chunk: Sequence[str] = chunk,
            ) -> tuple[BatchItemResult, ...]:
                return await self._client.query(gateway_id, chunk)

            answered: tuple[BatchItemResult, ...] = await self._send(
                gateway_id,
                "GET",
                QUERY_PATH,
                send,
                purpose=purpose,
                paths=chunk,
                reading=reading,
                subset=subset,
            )
            for item in answered:
                self._entry(gateway_id, item)
                results[item.path] = item
        return tuple(results[path] for path in wanted)

    async def put(self, gateway_id: str, path: str, value: JsonValue) -> None:
        """One write with one PUT (purpose ``write``); never repeated."""
        self._check_kind(gateway_id, "PUT", path)

        async def send() -> None:
            await self._client.put_resource_value(gateway_id, path, value)

        await self._send(gateway_id, "PUT", path, send, purpose=Purpose.WRITE)

    async def recording(
        self,
        gateway_id: str,
        path: str,
        interval: str,
        *,
        start: date | None = None,
        end: date | None = None,
        purpose: Purpose | None = None,
    ) -> JsonValue:
        """One recording, always its own request."""

        async def send() -> JsonValue:
            return await self._client.get_recording(
                gateway_id, path, interval, start=start, end=end
            )

        result: JsonValue = await self._send(
            gateway_id, "GET", path, send, purpose=purpose or Purpose.RECORDING
        )
        return result

    async def probe(self, gateway_id: str) -> bool:
        """One probe of ``/system/basicInfo`` (always single, purpose
        ``probe_recovery``); True when the gateway answered."""

        async def send() -> Resource:
            return await self._client.get_resource(gateway_id, BASIC_INFO_PATH)

        try:
            await self._send(
                gateway_id,
                "GET",
                BASIC_INFO_PATH,
                send,
                purpose=Purpose.PROBE_RECOVERY,
                checked=True,
            )
        except PointTError:
            return False
        return True

    # ------------------------------------------------------------ the list
    async def list_gateways(self, *, fresh: bool = False) -> tuple[GatewayEntry, ...]:
        """The gateways of the key: kept for an hour, ``fresh`` for a dialog.
        While a single 401 waits for its confirmation, the kept list (or
        ``HeldBack``) until the confirmation is due."""
        await self._ensure_access(list_only=True)
        if self._state.holding and self._gateways is not None:
            return self._gateways
        return await self._list(fresh=fresh)

    async def check_listed(
        self, gateway_id: str, *, fresh: bool = False
    ) -> BindingState:
        """Whether the list of the key names the gateway; its binding state.
        ``fresh`` after a 403 and for the hourly check of a missing gateway."""
        entries = await self.list_gateways(fresh=fresh)
        self._number(gateway_id)
        found = any(entry.gateway_id == gateway_id for entry in entries)
        self._bstep(
            gateway_id, BindingEvent.LISTED if found else BindingEvent.NOT_LISTED
        )
        return self.binding_state(gateway_id)

    async def async_confirm_key(self) -> bool:
        """Confirm a held 401 with one ``GET /gateways`` once it is due;
        False when nothing was due."""
        if not confirmation_due(self._state.held_since, self._clock.monotonic()):
            return False
        async with self._confirm_lock:
            if self._state.holding:
                # The phase takes what the answer means.
                with contextlib.suppress(PointTError):
                    await self._list(fresh=True, confirming=True)
        return True

    async def _list(
        self, *, fresh: bool, confirming: bool = False
    ) -> tuple[GatewayEntry, ...]:
        """The list through the platform gate of the access (kept for an
        hour, single flight, a fresh one at most every 10 s)."""
        try:
            return await self._platform.get(fresh=fresh)
        except RequestDeferred:
            raise
        except ApiKeyRejected as err:
            raise self._rejected(err, confirming=confirming) from None
        except PointTError as err:
            self._transport_failure(None, err)
            raise

    async def _fetch_list(self, ticket: PageTicket) -> tuple[GatewayEntry, ...]:
        """GET /gateways, each page with its own ticket of the platform gate."""
        sent_epoch = self._client.epoch
        entries = await self._client.list_gateways(ticket=ticket)
        self._step(AccessEvent.ANSWERED, epoch=sent_epoch)
        self._gateways, self._listed_at = entries, self._clock.monotonic()
        for entry in entries:
            self._number(entry.gateway_id)
        return entries

    # ------------------------------------------------------------ sending
    async def _send[T](
        self,
        gateway_id: str,
        method: str,
        path: str,
        operation: Callable[[], Awaitable[T]],
        *,
        purpose: Purpose | None,
        paths: Sequence[str] = (),
        reading: Hashable | None = None,
        subset: Subset = Subset.ALL,
        checked: bool = False,
    ) -> T:
        """Send one request of a gateway through the gate and apply the
        rules to its answer (module docstring)."""
        await self._ensure_access()
        if not checked:
            await self._binding_ready(gateway_id)
        self._number(gateway_id)
        purpose = Purpose(purpose or current_purpose())
        if reading is None and purpose is not Purpose.PROBE_RECOVERY:
            # The producer marks the requests of one read cycle (OA-5a).
            reading = current_reading()
        for attempt in (1, 2):
            sent_epoch = self._client.epoch
            try:
                async with self._gate.admit(
                    gateway_id,
                    path,
                    method,
                    purpose,
                    paths=paths,
                    subset=subset,
                    epoch=sent_epoch,
                    reading=reading,
                ):
                    result = await operation()
            except RequestDeferred:
                raise
            except PointTError as err:
                if attempt == 1 and getattr(err, "request_sent", None) is False:
                    # Never sent: once more with a new ticket (Plan 3.7).
                    await self._clock.sleep(UNSENT_RETRY_SECONDS)
                    await self._ensure_access()
                    continue
                replacement = self._failed(gateway_id, method, path, err, sent_epoch)
                if isinstance(replacement, BindingAction):
                    await self._list_for(gateway_id)
                    raise
                if replacement is err:
                    raise
                raise replacement from None
            self._answered(gateway_id, method, sent_epoch)
            return result
        raise AssertionError("unreachable")  # pragma: no cover

    async def _ensure_access(self, *, list_only: bool = False) -> None:
        """Refuse a request the phase of the access does not let out."""
        state = self._state
        if state.holding and confirmation_due(
            state.held_since, self._clock.monotonic()
        ):
            await self.async_confirm_key()
            state = self._state
        if state.phase is Phase.AUTH_REQUIRED:
            raise self._key_error()
        if state.phase in (
            Phase.STOPPED,
            Phase.DISABLED,
            Phase.IDLE,
            Phase.UNSUPPORTED,
        ):
            raise SourceStopped()
        if state.holding and not (list_only and self._gateways is not None):
            raise HeldBack(KEY_UNCONFIRMED)

    async def _binding_ready(self, gateway_id: str) -> None:
        """A gateway that sends nothing is checked when its check is due,
        before the request; otherwise the request is held back."""
        track = self._tracks.get(gateway_id)
        if track is None or track.sends:
            return
        lock = self._probe_locks.setdefault(gateway_id, asyncio.Lock())
        async with lock:
            track = self._tracks.get(gateway_id, BindingTrack())
            if track.due(self._clock.monotonic()):
                if track.state == "not_listed":
                    with contextlib.suppress(RequestDeferred):
                        await self.check_listed(gateway_id, fresh=True)
                elif not await self.probe(gateway_id) and self._tracks.get(
                    gateway_id, BindingTrack()
                ).due(self._clock.monotonic()):
                    # A failure the rules did not count (a 404, say).
                    self._bstep(gateway_id, BindingEvent.PROBE_FAILED)
            track = self._tracks.get(gateway_id, BindingTrack())
        if not track.sends:
            raise HeldBack(track.state)

    async def _list_for(self, gateway_id: str) -> None:
        """A 403 to a whole request: the list decides once (not listed or
        access denied)."""
        try:
            await self.check_listed(gateway_id, fresh=True)
        except RequestDeferred:
            # Not asked (spacing, a pause): the next 403 asks again.
            return
        except PointTError:
            # Undecided: the gateway is probed again with its daily check.
            self._bstep(gateway_id, BindingEvent.LISTED)

    def _failed(
        self,
        gateway_id: str,
        method: str,
        path: str,
        error: PointTError,
        sent_epoch: int,
    ) -> PointTError | BindingAction:
        """Apply the rules of Plan 3.12 to an error; the error to raise, or
        the action to carry out first (the list after a 403)."""
        if isinstance(error, ApiKeyRejected):
            replacement = self._rejected(error, confirming=False)
            if (
                method == "PUT"
                and isinstance(replacement, HeldBack)
                and replacement.reason == KEY_UNCONFIRMED
            ):
                # A write gets a clear answer (the access holds all the same);
                # it is never sent again (OA-F-03).
                return error
            return replacement
        stale = sent_epoch != self._state.epoch
        status = _sent_status(error)
        if isinstance(error, WriteRefused) and not isinstance(error, WriteLimited):
            if status is not None:
                self._set_permission(
                    next_permission(
                        self._permission,
                        method=method,
                        status=status,
                        sent_epoch=sent_epoch,
                        epoch=self._state.epoch,
                    )
                )
            return error
        if stale:
            return error  # an answer to an older key changes nothing
        if isinstance(error, GatewayUnsupported):
            self._bstep(gateway_id, BindingEvent.UNSUPPORTED)
            return error
        if isinstance(error, ResourceForbidden) and method == "GET":
            if path in (QUERY_PATH, BASIC_INFO_PATH):
                if self._tracks.get(gateway_id, BindingTrack()).sends:
                    self._bstep(gateway_id, BindingEvent.FORBIDDEN)
                    return BindingAction.LIST_GATEWAYS
                self._bstep(gateway_id, BindingEvent.PROBE_FAILED)
                return error
            self._forbidden.setdefault(gateway_id, set()).add(path)
            return error
        if isinstance(error, PathNotOffered) and status == 404:
            self._note_not_found(gateway_id, path)
            return error
        self._transport_failure(gateway_id, error)
        return error

    def _transport_failure(self, gateway_id: str | None, error: PointTError) -> None:
        if isinstance(error, ServiceUnavailable) and _sent_status(error) == 504:
            if gateway_id is not None:
                self._bstep(gateway_id, BindingEvent.OFFLINE)
            return
        if isinstance(error, ServiceUnavailable | RequestTimeout):
            self._step(AccessEvent.UNREACHABLE)
            if (
                gateway_id is not None
                and not self._tracks.get(gateway_id, BindingTrack()).sends
            ):
                self._bstep(gateway_id, BindingEvent.PROBE_FAILED)

    def _rejected(self, error: ApiKeyRejected, *, confirming: bool) -> PointTError:
        """A 401: held, confirmed or of an older key (Plan 3.12)."""
        if error.epoch is not None and error.epoch != self._state.epoch:
            return HeldBack(STALE_KEY)
        self._step(
            AccessEvent.CONFIRMED if confirming else AccessEvent.REJECTED,
            epoch=error.epoch,
        )
        if self._state.phase is Phase.AUTH_REQUIRED:
            return self._key_error()
        return HeldBack(KEY_UNCONFIRMED)

    def _key_error(self) -> ApiKeyRejected:
        category = "expired" if self._key_expired() else "invalid"
        return ApiKeyRejected(category, epoch=self._state.epoch)

    def _answered(self, gateway_id: str, method: str, sent_epoch: int) -> None:
        if sent_epoch != self._state.epoch:
            return
        self._step(AccessEvent.ANSWERED, epoch=sent_epoch)
        self._bstep(gateway_id, BindingEvent.ANSWERED)
        self._repairs.discard(gateway_id)
        self._all_not_found_since = None
        if self._ended is not False or self._unsupported.get(gateway_id) is not False:
            # Known now: served, not ended (the store keeps it).
            self._ended = False
            self._unsupported[gateway_id] = False
            self._notify()
        self._set_permission(
            next_permission(
                self._permission,
                method=method,
                status=200,
                sent_epoch=sent_epoch,
                epoch=self._state.epoch,
            )
        )

    def _entry(self, gateway_id: str, item: BatchItemResult) -> None:
        """One entry of a bulk answer: a 404 or a 403 of its path."""
        error = item.error
        if error is None:
            self._found(gateway_id, item.path)
        elif isinstance(error, PathNotOffered) and item.status == 404:
            self._note_not_found(gateway_id, item.path)
        elif isinstance(error, ResourceForbidden) and item.path != BASIC_INFO_PATH:
            # /system/basicInfo is always 403 inside a bulk query.
            self._forbidden.setdefault(gateway_id, set()).add(item.path)

    def _found(self, gateway_id: str, path: str) -> None:
        found = self._not_found.get(gateway_id)
        if found is not None:
            found.pop(path, None)

    def _note_not_found(self, gateway_id: str, path: str) -> None:
        found = self._not_found.setdefault(gateway_id, {})
        found[path] = note_not_found(found.get(path), self._clock.monotonic())

    def note_search(self, gateway_id: str, *, all_not_found: bool) -> None:
        """F-59 (c): a new search of a gateway ended; when every path of two
        searches at least an hour apart answered 404, the list of the key is
        asked: a 401 or 404 there ends the Open Web API (repair); a list that
        answers does not. The weekly search of OA-5b reports here."""
        self._forbidden.pop(gateway_id, None)
        if not all_not_found or self._state.phase is not Phase.READY:
            self._all_not_found_since = None
            return
        now = self._clock.monotonic()
        if self._all_not_found_since is None:
            self._all_not_found_since = now

    def note_new_key_refused(self) -> bool:
        """F-59 (b): the list of a new key of this access answered 401 or
        404 (``check_key`` in the dialog; no request of its own) while the
        stored key has been refused for at least ENDED_CONFIRM_SECONDS (its
        401 confirmed over ``GET /gateways``): the Open Web API counts as
        ended (repair) until a good answer or a new key that answers.
        Returns whether it counts as ended now."""
        since = self._state.auth_required_since
        if (
            self._state.phase is not Phase.AUTH_REQUIRED
            or since is None
            or self._clock.monotonic() - since < ENDED_CONFIRM_SECONDS
        ):
            return self._ended is True
        if self._ended is not True:
            self._ended = True
            self._notify()
        return True

    async def async_check_ended(self) -> bool:
        """F-59 (c): the confirmation over ``GET /gateways`` after the
        minimum time; True when the Open Web API counts as ended."""
        since = self._all_not_found_since
        if since is None or self._clock.monotonic() - since < ENDED_CONFIRM_SECONDS:
            return self._ended is True
        try:
            # The list as the sources ask it (kept for an hour): no request
            # of its own (OA-F-34).
            await self._list(fresh=False)
        except ApiKeyRejected:
            self._ended = True
        except HeldBack as err:
            self._ended = err.reason == KEY_UNCONFIRMED
        except PathNotOffered:
            self._ended = True
        except PointTError:
            pass
        else:
            self._all_not_found_since = None
        if self._ended:
            self._notify()
        return self._ended is True

    def _check_kind(self, gateway_id: str, method: str, path: str) -> None:
        """The positive list of the gateway's own type, when it is known
        (the client and the gate check the union of all types)."""
        entry = next(
            (
                gateway
                for gateway in self._gateways or ()
                if gateway.gateway_id == gateway_id
            ),
            None,
        )
        allowed = self._allowed_by_kind.get(entry.kind) if entry else None
        if allowed is not None and not allowed(method, path):
            raise path_not_offered(path)

    # ------------------------------------------------------------ steps
    def _step(self, kind: AccessEvent, *, epoch: int | None = None) -> None:
        before = self._state
        self._state, _actions = next_phase(
            before, PhaseEvent(kind, self._clock.monotonic(), epoch)
        )
        if self._state != before:
            if self._state.phase is Phase.AUTH_REQUIRED:
                _LOGGER.debug("The key of an Open Web API access needs renewal")
            self._notify()

    def _bstep(self, gateway_id: str, event: BindingEvent) -> None:
        before = self._tracks.get(gateway_id, BindingTrack())
        track, actions = next_binding(before, event, now=self._clock.monotonic())
        if track == BindingTrack():
            self._tracks.pop(gateway_id, None)
        else:
            self._tracks[gateway_id] = track
        if BindingAction.REPAIR in actions:
            self._repairs.add(gateway_id)
            self._unsupported[gateway_id] = True
        if track.state != before.state or BindingAction.REPAIR in actions:
            self._notify()

    def _set_permission(self, permission: Permission) -> None:
        if permission != self._permission:
            self._permission = permission
            if self._on_change is not None:
                self._on_change(True)
            self._notify()

    def _notify(self) -> None:
        if self._on_state is not None:
            try:
                self._on_state()
            except Exception:
                _LOGGER.debug("A listener of an Open Web API access failed")

    def _number(self, gateway_id: str) -> int:
        return self._numbers.setdefault(gateway_id, len(self._numbers) + 1)

    # ------------------------------------------------------------ store
    def snapshot(self) -> dict[str, object]:
        """What the store of the gate keeps for this access: the permission
        of the key with its epoch (a new epoch drops it)."""
        return {
            "version": SNAPSHOT_VERSION,
            "epoch": self._state.epoch,
            "permission": self._permission,
        }

    def _restore(self, data: Mapping[str, object]) -> None:
        if (
            data.get("version") != SNAPSHOT_VERSION
            or data.get("epoch") != self._state.epoch
        ):
            return
        permission = data.get("permission")
        if permission in PERMISSIONS:
            self._permission = permission
        # ON-2 P10: the facts of the notes as the store kept them (each one
        # optional, an unreadable one stays unknown).
        ended = data.get("ended")
        if isinstance(ended, bool):
            self._ended = ended
        unsupported = data.get("unsupported")
        if isinstance(unsupported, Mapping):
            for gateway_id, due in unsupported.items():
                if isinstance(gateway_id, str) and isinstance(due, bool):
                    self._unsupported[gateway_id] = due
                    if due:
                        self._repairs.add(gateway_id)

    # ------------------------------------------------------------ diagnostics
    def diagnostics(self) -> dict[str, object]:
        """Phase, holds, permission, the state and budget of each gateway as a
        running number, the list and the counts of the client: never the
        key, a gateway ID or a request ID; it sends nothing."""
        now = self._clock.monotonic()
        client = self._client.diagnostics()
        listed = self._gateways or ()
        gateways: list[dict[str, object]] = []
        for gateway_id, number in sorted(self._numbers.items(), key=lambda i: i[1]):
            track = self._tracks.get(gateway_id, BindingTrack())
            report: dict[str, object] = {
                "gateway": number,
                "binding_state": track.state,
                "kind": next(
                    (
                        entry.kind.value
                        for entry in listed
                        if entry.gateway_id == gateway_id
                    ),
                    None,
                ),
                "withdrawn_paths": len(self.withdrawn(gateway_id)),
                "forbidden_paths": len(self.forbidden(gateway_id)),
            }
            if track.state == "gateway_unsupported":
                report["checks"] = track.stage
                report["repair"] = track.repair
            if track.check_at is not None:
                report["next_check_seconds"] = round(max(0.0, track.check_at - now))
            view = self._gate.view(gateway_id)
            if view is not None:
                report["budget"] = {
                    "level": view.level.value,
                    "available": round(view.available, 1),
                    "quota": view.quota,
                    "unknown": view.unknown,
                    "own_book": view.own_book,
                    "book": {key: round(value, 1) for key, value in view.book.items()},
                    # TOR-KL KL-T4: the use of other programs of 24 h and the
                    # part of the reconciled shortfall it explains (numbers).
                    "foreign": round(view.foreign, 1),
                    "explained": round(view.explained, 1),
                    "paused": view.paused_until is not None,
                }
            gateways.append(report)
        confirm = self.confirmation_in()
        return {
            "phase": self._state.phase.value,
            "key_held": self._state.holding,
            "confirmation_seconds": None if confirm is None else round(confirm),
            "permission": self._permission,
            "ended_hint": self.ended_hint,
            "access_ended": self._ended,
            "gateway_list": {
                "count": len(listed),
                "kinds": sorted({entry.kind.value for entry in listed}),
                "age_seconds": None
                if self._listed_at is None
                else round(now - self._listed_at),
                "more_pages": client.get("gateway_list_more_pages") is True,
            },
            "gateways": gateways,
            "errors": client.get("errors", {}),
            "last_error": client.get("last_error"),
            "rate_headers_unusable": client.get("rate_headers_unusable", 0),
        }


class OpenWebApiResourceClient:
    """The resource client of one gateway (Plan 3.9, R4 ``ResourceClient``):
    every request through the provider, the purpose from the producer."""

    def __init__(self, provider: OpenWebApiProvider, gateway_id: str) -> None:
        self._provider = provider
        self.gateway_id = gateway_id

    def __repr__(self) -> str:
        return "<OpenWebApiResourceClient>"

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        subset: Subset = Subset.ALL,
        **_: object,
    ) -> Resource:
        return await self._provider.get_resource(
            self._own(gateway_id), path, subset=subset
        )

    async def get_resources_bulk(
        self,
        gateway_id: str,
        paths: Iterable[str],
        *,
        subset: Subset = Subset.ALL,
        **_: object,
    ) -> tuple[BatchItemResult, ...]:
        return await self._provider.query(
            self._own(gateway_id), list(paths), subset=subset
        )

    async def put_resource_value(
        self, gateway_id: str, path: str, value: JsonValue
    ) -> Resource | None:
        await self._provider.put(self._own(gateway_id), path, value)
        return None

    async def get_recording(
        self, gateway_id: str, path: str, interval: str, **options: object
    ) -> JsonValue:
        start, end = options.get("start"), options.get("end")
        return await self._provider.recording(
            self._own(gateway_id),
            path,
            interval,
            start=start if isinstance(start, date) else None,
            end=end if isinstance(end, date) else None,
        )

    def _own(self, gateway_id: str) -> str:
        if gateway_id != self.gateway_id:
            raise ValueError("A resource client serves its own gateway only")
        return gateway_id
