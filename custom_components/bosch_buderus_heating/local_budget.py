"""Shared local admission, wire pacing and conservative persistent pauses."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import statistics
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import count
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, cast

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.util.file import write_utf8_file_atomic

from .const import DOMAIN
from .local_api.json import unique_object

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant

    from .local_probe import ProbeContext

# T1/LAT01: the spacing between two starts of a track, measured from the start
# of a read: the average gateway time of the recent reads of the track (from
# sending the request headers to receiving the response headers) plus a
# margin of half that average, at most 100 ms; never below 100 ms (also
# before the first answer) and never above 1 s. After a timeout or a server
# error the brake doubles it in both tracks for 5 minutes, still at most 1 s.
MINIMUM_START_GAP = 0.1
SPACING_MARGIN_FACTOR = 0.5
MAXIMUM_SPACING_MARGIN = 0.1
MAXIMUM_START_GAP = 1.0
# The shortest wait a deferred read or set-up operation is told to keep
# before it asks again; separate from the start spacing, so that a busy track
# is not asked more often than before.
MINIMUM_RETRY_SECONDS = 0.2
BRAKE_SECONDS = 300.0
RESPONSE_WINDOW = 32
BRAKE_REASONS = frozenset({"timeout", "server_error"})
# LAT01: at most two reads at once, at most one per track; the data point
# track may borrow the slot of the signal track while that has no work.
MAXIMUM_PARALLEL = 2
MAXIMUM_PER_TRACK = 1
SETUP_WAIT_LIMIT = 120.0
MAX_GROUPS = 256
MAX_ALIASES = 2048
MAX_STORE_BYTES = 1024 * 1024
# Like the cloud's upper limit: a gateway never pauses the local access longer.
MAX_LOCAL_PAUSE_SECONDS = 86400.0
# A failed save of the pauses is tried again after this long.
SAVE_RETRY_SECONDS = 60.0
# A pause is saved again only when it gets longer by more than this; the
# same failure noted twice (by the read and by the polling) writes once.
PAUSE_SAVE_MARGIN = 1.0
BUDGET_KEY = f"{DOMAIN}.local_budget"
_SEQUENCE = count()
_ALIAS = re.compile(r"[0-9a-f]{64}")
_REASONS = frozenset(
    {"rate_limited", "service_unavailable", "connection", "legacy", "failure"}
)
_LOGGER = logging.getLogger(__name__)


class ReadTrack(StrEnum):
    """LAT01: the two tracks of the local reads of a gateway.

    The gateway answers controller signals (``/signals/{signalId}`` and the
    list ``/signals``) one after the other and about ten times as slowly as
    other readings, which it answers alongside. Each track has its own start
    spacing and answer times; pauses, the brake and set-up operations hold
    for both.
    """

    SIGNALS = "signals"
    DATA_POINTS = "data_points"


TRACKS: tuple[ReadTrack, ...] = (ReadTrack.SIGNALS, ReadTrack.DATA_POINTS)
SIGNAL_TEMPLATES = frozenset({"/signals", "/signals/{signalId}"})


def track_for(template: str) -> ReadTrack:
    """The track of a read, from the template of its path."""
    return ReadTrack.SIGNALS if template in SIGNAL_TEMPLATES else ReadTrack.DATA_POINTS


class LocalBudgetError(ValueError):
    """Fixed storage/capacity codes only; no endpoint or private response text."""


class BudgetDeferred(ValueError):
    def __init__(self, seconds: float = MINIMUM_RETRY_SECONDS) -> None:
        self.seconds = max(MINIMUM_RETRY_SECONDS, seconds)
        super().__init__("local_budget_deferred")


def _seconds(value: object) -> float:
    if type(value) not in (int, float):
        raise LocalBudgetError("invalid_local_read_pause")
    result = float(cast(int | float, value))
    if not math.isfinite(result) or result < 0:
        raise LocalBudgetError("invalid_local_read_pause")
    return result


def _pause_seconds(value: object) -> float:
    """A valid pause, at most ``MAX_LOCAL_PAUSE_SECONDS`` long."""
    return min(_seconds(value), MAX_LOCAL_PAUSE_SECONDS)


def _key(kind: str, *values: str) -> str:
    return hashlib.sha256(json.dumps((kind, *values)).encode()).hexdigest()


def _window() -> deque[float]:
    return deque(maxlen=RESPONSE_WINDOW)


@dataclass(eq=False, slots=True)
class _Track:
    """The spacing and the answer times of one track (LAT01)."""

    admission_at: float = 0.0
    http_at: float = 0.0
    # The gateway times of the recent reads (seconds), which the spacing
    # follows, and how long the recent reads took from their start until
    # their result was handled (end to end), for the load figure only.
    responses: deque[float] = field(default_factory=_window)
    reads: deque[float] = field(default_factory=_window)

    def merge(self, other: _Track) -> None:
        self.admission_at = max(self.admission_at, other.admission_at)
        self.http_at = max(self.http_at, other.http_at)
        if not self.responses:
            self.responses.extend(other.responses)
        if not self.reads:
            self.reads.extend(other.reads)


def _tracks() -> dict[ReadTrack, _Track]:
    return {track: _Track() for track in TRACKS}


def _average(values: deque[float]) -> float | None:
    return statistics.fmean(values) if values else None


@dataclass(eq=False, slots=True)
class _State:
    aliases: set[str] = field(default_factory=set)
    leases: set[BudgetLease] = field(default_factory=set)
    parent: _State | None = None
    pause_until: float = 0.0
    reason: str = "failure"
    exclusive_waiters: int = 0
    # LAT01: the spacing and the answer times of each track.
    tracks: dict[ReadTrack, _Track] = field(default_factory=_tracks)
    # T1: the latency brake, for both tracks.
    brake_until: float = 0.0
    brake_reason: str | None = None

    def root(self) -> _State:
        state = self
        while state.parent is not None:
            state = state.parent
        if state is not self:
            self.parent = state
        return state


@dataclass(eq=False, slots=True)
class BudgetLease:
    """A bounded admitted operation, including its DNS/TLS and cleanup."""

    state: _State = field(repr=False)
    exclusive: bool = False
    sequence: int = field(default_factory=lambda: next(_SEQUENCE))
    released: bool = False
    # LAT01: the track of a read; None for a set-up operation, which holds
    # both tracks.
    track: ReadTrack | None = None
    # LAT01: a second data point read in the slot of the signal track.
    borrowed: bool = False


class LocalReadBudget:
    """One handle per caller, sharing its gateway state through the manager.

    Standalone handles support isolated transport tests. HA callers obtain
    handles from local_budget_manager; replacing a handle never clears a pause.
    """

    def __init__(
        self,
        context: ProbeContext,
        *,
        clock: Callable[[], float] = monotonic,
        manager: LocalBudgetManager | None = None,
        state: _State | None = None,
    ) -> None:
        self._scope = (context.identity.owner_id, context.identity.connection_id)
        self._clock = clock
        self._manager = manager
        self._state = state or _State()

    def check_scope(self, context: ProbeContext) -> None:
        if self._scope != (context.identity.owner_id, context.identity.connection_id):
            raise ValueError("local_read_budget_scope_mismatch")

    def _usable(self) -> None:
        if self._manager is not None:
            self._manager.check_ready()

    def busy_for(self, track: ReadTrack, *, borrow: bool = False) -> bool:
        """No read of ``track`` can start now: one of it runs, two reads run,
        or a set-up operation runs or waits (LAT01).

        ``borrow``: the caller knows the signal track has no work, so a
        second data point read may use its slot while no signal read runs.
        Never two signal reads, never more than two reads.
        """
        state = self._state.root()
        limit = MAXIMUM_PER_TRACK
        if (
            borrow
            and track is ReadTrack.DATA_POINTS
            and not any(lease.track is ReadTrack.SIGNALS for lease in state.leases)
        ):
            limit += 1
        return (
            len(state.leases) >= MAXIMUM_PARALLEL
            or sum(lease.track is track for lease in state.leases) >= limit
            or any(lease.exclusive for lease in state.leases)
            or state.exclusive_waiters > 0
        )

    @property
    def busy(self) -> bool:
        """No read of either track can start now."""
        return all(self.busy_for(track) for track in TRACKS)

    def remaining_for(self, track: ReadTrack) -> float:
        """How long until a read of ``track`` may start and send its headers."""
        state = self._state.root()
        lane = state.tracks[track]
        return max(
            0.0,
            max(state.pause_until, lane.admission_at, lane.http_at) - self._clock(),
        )

    @property
    def remaining_seconds(self) -> float:
        """The longest wait of the tracks (a pause included)."""
        return max(self.remaining_for(track) for track in TRACKS)

    def start_wait(
        self, now: float | None = None, *, track: ReadTrack = ReadTrack.DATA_POINTS
    ) -> float:
        """How long until the next read of ``track`` may start (T1).

        Only the start of the previous read of the track and a pause count,
        measured with the given clock reading; the spacing of the request
        headers is kept separately while the read runs.
        """
        state = self._state.root()
        if now is None:
            now = self._clock()
        return max(0.0, max(state.pause_until, state.tracks[track].admission_at) - now)

    def start_gap(
        self,
        now: float | None = None,
        *,
        track: ReadTrack = ReadTrack.DATA_POINTS,
        braked: bool = True,
    ) -> float:
        """The current spacing between two starts of ``track``, in seconds.

        The average gateway time of the recent reads of the track (LAT01: the
        average, so a slow answer widens the spacing at once) plus a margin of
        ``SPACING_MARGIN_FACTOR`` times that average, at most
        ``MAXIMUM_SPACING_MARGIN``; at least ``MINIMUM_START_GAP``, also
        before the first answer. While the brake is active twice that. Never
        more than ``MAXIMUM_START_GAP``. ``braked=False``: the
        spacing the answer times alone give, without the brake (to work out
        what a reading costs, whether the brake is active or not).
        """
        state = self._state.root()
        if now is None:
            now = self._clock()
        gap = MINIMUM_START_GAP
        average = _average(state.tracks[track].responses)
        if average is not None:
            margin = min(SPACING_MARGIN_FACTOR * average, MAXIMUM_SPACING_MARGIN)
            gap = max(gap, average + margin)
        if braked and now < state.brake_until:
            gap *= 2
        return min(MAXIMUM_START_GAP, gap)

    def observe(
        self, seconds: float, *, track: ReadTrack = ReadTrack.DATA_POINTS
    ) -> None:
        """Note the gateway time of a read of ``track`` (T6): from sending the
        request headers to receiving the response headers. Connection set-up,
        the transfer and decoding of the body and other work of Home
        Assistant do not belong to it."""
        if math.isfinite(seconds) and seconds >= 0:
            self._state.root().tracks[track].responses.append(seconds)

    def observe_read(
        self, seconds: float, *, track: ReadTrack = ReadTrack.DATA_POINTS
    ) -> None:
        """Note how long a read of ``track`` took end to end, from its start
        until its result was handled (LAT01). Only the load figure uses it,
        never the spacing."""
        if math.isfinite(seconds) and seconds >= 0:
            self._state.root().tracks[track].reads.append(seconds)

    def average_response(self, track: ReadTrack) -> float | None:
        """The average gateway time of the recent reads of ``track`` (s)."""
        return _average(self._state.root().tracks[track].responses)

    def average_read(self, track: ReadTrack) -> float | None:
        """The average end-to-end time of the recent reads of ``track`` (s)."""
        return _average(self._state.root().tracks[track].reads)

    @property
    def brake_active(self) -> bool:
        return self._clock() < self._state.root().brake_until

    def brake(self, reason: str) -> None:
        """Double the spacing for ``BRAKE_SECONDS`` after a timeout or a server
        error (T1); pauses of the access stay separate and take precedence."""
        if reason not in BRAKE_REASONS:
            raise LocalBudgetError("invalid_local_brake_reason")
        state = self._state.root()
        state.brake_until = self._clock() + BRAKE_SECONDS
        state.brake_reason = reason

    def start_spacing(self) -> dict[str, object]:
        """The spacing and the brake for the diagnostics, fixed codes only."""
        state = self._state.root()
        now = self._clock()
        active = now < state.brake_until

        def milliseconds(value: float | None) -> float | None:
            return round(value * 1000, 1) if value is not None else None

        return {
            "base_ms": round(MINIMUM_START_GAP * 1000),
            "brake_active": active,
            "brake_reason": state.brake_reason if active else None,
            "brake_remaining_seconds": round(state.brake_until - now) if active else 0,
            "tracks": {
                track.value: {
                    "current_ms": round(self.start_gap(now, track=track) * 1000),
                    "average_response_ms": milliseconds(_average(lane.responses)),
                    "response_samples": len(lane.responses),
                    "average_read_ms": milliseconds(_average(lane.reads)),
                    "read_samples": len(lane.reads),
                }
                for track, lane in state.tracks.items()
            },
        }

    @property
    def pause_seconds(self) -> float:
        return max(0.0, self._state.root().pause_until - self._clock())

    @property
    def pause_reason(self) -> str | None:
        """Why the access pauses now (a fixed code), or None without a pause."""
        return self._state.root().reason if self.pause_seconds else None

    def defer(self, seconds: float) -> None:
        """Standalone compatibility; managed pauses must be awaited and saved."""
        if self._manager is not None:
            raise LocalBudgetError("local_budget_persistence_required")
        seconds = _pause_seconds(seconds)
        state = self._state.root()
        state.pause_until = max(state.pause_until, self._clock() + seconds)

    async def pause(self, seconds: float, reason: str = "failure") -> None:
        seconds = _pause_seconds(seconds)
        if reason not in _REASONS:
            raise LocalBudgetError("invalid_local_pause_reason")
        state = self._state.root()
        now = self._clock()
        deadline = now + seconds
        if deadline <= max(state.pause_until, now):
            # No pause, or the running one already holds it and is saved (or
            # saving is tried again): nothing to write.
            return
        extends = deadline - max(state.pause_until, now)
        state.pause_until = deadline
        state.reason = reason
        if self._manager is not None and extends > PAUSE_SAVE_MARGIN:
            await self._manager.persist()

    async def bind_peers(self, peers: tuple[str, ...]) -> None:
        if self._manager is not None:
            await self._manager.link(self, {_key("endpoint", peer) for peer in peers})

    async def bind_gateway(self, gateway_id: str) -> None:
        """Load grouping only, called after a successful identity assessment."""
        if not gateway_id or len(gateway_id) > 256:
            raise LocalBudgetError("invalid_local_budget_identity")
        if self._manager is not None:
            await self._manager.link(self, {_key("local_gateway", gateway_id)})

    def claim(
        self,
        *,
        exclusive: bool = False,
        track: ReadTrack = ReadTrack.DATA_POINTS,
        borrow: bool = False,
    ) -> BudgetLease | None:
        """Admit a read of ``track``, or a set-up operation (``exclusive``)
        that holds both tracks; None when it cannot start now. ``borrow``:
        see ``busy_for``; the spacing of the track holds between all its
        starts."""
        self._usable()
        state = self._state.root()
        now = self._clock()
        held = tuple(state.tracks) if exclusive else (track,)
        if max(
            state.pause_until, *(state.tracks[key].admission_at for key in held)
        ) > now or (state.leases if exclusive else self.busy_for(track, borrow=borrow)):
            return None
        lease = BudgetLease(
            state,
            exclusive,
            track=None if exclusive else track,
            borrowed=not exclusive
            and any(other.track is track for other in state.leases),
        )
        state.leases.add(lease)
        for key in held:
            state.tracks[key].admission_at = now + self.start_gap(now, track=key)
        return lease

    def release(self, lease: BudgetLease) -> None:
        if lease.released:
            return
        lease.released = True
        lease.state.root().leases.discard(lease)

    def check_lease(self, lease: BudgetLease) -> None:
        self._usable()
        state = self._state.root()
        admitted = sorted(state.leases, key=lambda value: value.sequence)
        if (
            lease.released
            or lease.state.root() is not state
            or lease not in admitted[:MAXIMUM_PARALLEL]
            or (
                lease.track is not None
                and not lease.borrowed
                and any(
                    other.track is lease.track and other.sequence < lease.sequence
                    for other in admitted
                )
            )
            or (lease.exclusive and len(admitted) != 1)
            or any(other.exclusive and other is not lease for other in admitted)
            or self.pause_seconds
        ):
            raise BudgetDeferred(self.remaining_seconds)

    async def start_http(
        self, lease: BudgetLease, is_current: Callable[[], bool]
    ) -> None:
        """Called by the trace before aiohttp serializes or writes headers."""
        while True:
            if not is_current():
                from .local_transport import StaleLocalRequest

                raise StaleLocalRequest()
            self.check_lease(lease)
            state = self._state.root()
            now = self._clock()
            # A read spaces the headers of its track; a set-up operation
            # those of both.
            held = tuple(state.tracks) if lease.track is None else (lease.track,)
            wait = max(state.tracks[key].http_at for key in held) - now
            if wait <= 0:
                for key in held:
                    state.tracks[key].http_at = now + self.start_gap(now, track=key)
                return
            await asyncio.sleep(wait)

    @asynccontextmanager
    async def slot(
        self,
        *,
        is_current: Callable[[], bool],
        exclusive: bool = True,
        active_reserve: float = 0.0,
    ) -> AsyncIterator[BudgetLease]:
        """A setup operation waits boundedly; normal readers never queue here."""
        lease = None
        state = self._state.root()
        if exclusive:
            if state.exclusive_waiters >= 8:
                raise BudgetDeferred()
            state.exclusive_waiters += 1
        try:
            async with asyncio.timeout(
                max(0.0, SETUP_WAIT_LIMIT - _seconds(active_reserve))
            ):
                while lease is None:
                    if not is_current():
                        from .local_transport import StaleLocalRequest

                        raise StaleLocalRequest()
                    if self.pause_seconds:
                        raise BudgetDeferred(self.pause_seconds)
                    lease = self.claim(exclusive=exclusive)
                    if lease is None:
                        await asyncio.sleep(
                            max(0.01, min(self.remaining_seconds, 0.25))
                        )
            yield lease
        finally:
            if exclusive:
                state.root().exclusive_waiters -= 1
            if lease is not None:
                self.release(lease)


def _read(path: Path) -> bytes | None:
    try:
        with path.open("rb") as stream:
            return stream.read(MAX_STORE_BYTES + 1)
    except FileNotFoundError:
        return None


def _load(path: Path) -> list[dict[str, object]]:
    body = _read(path)
    return [] if body is None else _parse(body)


def _restore(path: Path) -> tuple[list[dict[str, object]], bool]:
    """The saved pauses, and whether an unreadable file was set aside.

    An unreadable file (broken bytes, another form or version) is kept as
    the only backup next to it and the access starts without saved pauses,
    instead of staying closed until someone removes the file. A failure to
    read or move the file is a storage failure that is tried again.
    """
    try:
        return _load(path), False
    except LocalBudgetError:
        path.replace(path.with_name(path.name + ".corrupt"))
        return [], True


def _parse(body: bytes) -> list[dict[str, object]]:
    """The usable pauses of a saved file.

    Tolerant of what a later release may add to the same version: further
    fields are ignored, an unknown reason counts as ``failure``, and rows or
    aliases that cannot be used are left out (within the limits). Only
    unreadable bytes and another form or version raise.
    """
    if len(body) > MAX_STORE_BYTES:
        raise LocalBudgetError("invalid_local_budget_store")
    try:
        data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object)
    except ValueError, RecursionError:
        raise LocalBudgetError("invalid_local_budget_store") from None
    if (
        not isinstance(data, dict)
        or type(data.get("version")) is not int
        or data["version"] != 1
        or not isinstance(data.get("pauses"), list)
    ):
        raise LocalBudgetError("invalid_local_budget_store")
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for row in data["pauses"]:
        if len(rows) >= MAX_GROUPS:
            break
        if not isinstance(row, dict) or not isinstance(row.get("aliases"), list):
            continue
        remaining = row.get("remaining")
        try:
            _seconds(remaining)
        except LocalBudgetError:
            continue
        aliases: list[str] = []
        for alias in row["aliases"]:
            if (
                isinstance(alias, str)
                and _ALIAS.fullmatch(alias) is not None
                and alias not in seen
                and len(seen) < MAX_ALIASES
            ):
                seen.add(alias)
                aliases.append(alias)
        if not aliases:
            continue
        reason = row.get("reason")
        rows.append(
            {
                "aliases": aliases,
                "remaining": remaining,
                "reason": reason
                if isinstance(reason, str) and reason in _REASONS
                else "failure",
            }
        )
    return rows


def _save(path: Path, rows: list[dict[str, object]]) -> None:
    # Serialized once and compact; the produced bytes are checked before and
    # after writing. Files written before with indentation load the same way.
    try:
        body = json.dumps(
            {"version": 1, "pauses": rows}, allow_nan=False, separators=(",", ":")
        ).encode()
    except ValueError:
        raise LocalBudgetError("invalid_local_read_pause") from None
    if _parse(body) != rows:
        raise LocalBudgetError("local_budget_storage_unconfirmed")
    path.parent.mkdir(parents=True, exist_ok=True)
    write_utf8_file_atomic(str(path), body, True, mode="wb")
    if _read(path) != body:
        raise LocalBudgetError("local_budget_storage_unconfirmed")


class LocalBudgetManager:
    """One HA-wide owner; endpoint aliases and verified IDs share load limits."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        clock: Callable[[], float] = monotonic,
        path: Path | None = None,
    ) -> None:
        self._hass = hass
        self._clock = clock
        # The store of the pauses; another place only in a test set-up.
        self._path = (
            Path(hass.config.path(".storage", BUDGET_KEY)) if path is None else path
        )
        self._lock = asyncio.Lock()
        self._aliases: dict[str, _State] = {}
        self._loaded = False
        self._closed = False
        # A pause that could not be saved yet: kept in memory and saved later.
        self._unsaved = False
        self._save_warned = False
        self._saving = 0
        self._checkpoint: asyncio.TimerHandle | None = None
        self._stop_unsub: Callable[[], None] | None = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, self._stopping
        )

    def check_ready(self, *, allow_saving: bool = False) -> None:
        if self._closed:
            # T8: Home Assistant stops (or the integration unloads); not a
            # storage problem.
            raise LocalBudgetError("local_budget_closed")
        if not self._loaded:
            raise LocalBudgetError("local_budget_storage_failed")
        if self._saving and not allow_saving:
            raise BudgetDeferred()

    async def _io[T](self, operation: Callable[[], T]) -> T:
        future = self._hass.async_add_executor_job(operation)
        cancelled = False
        while not future.done():
            try:
                await asyncio.shield(future)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        try:
            value = future.result()
        except Exception:
            raise LocalBudgetError("local_budget_storage_failed") from None
        if cancelled:
            raise asyncio.CancelledError
        return value

    async def initialize(self) -> None:
        if self._loaded:
            return
        async with self._lock:
            if self._loaded:
                return
            rows, set_aside = await self._io(lambda: _restore(self._path))
            if set_aside:
                _LOGGER.warning(
                    "The saved pauses of the local access could not be read; "
                    "they were kept as a backup and the local access starts "
                    "without them"
                )
            for row in rows:
                aliases = set(cast(list[str], row["aliases"]))
                state = _State(
                    aliases,
                    # Never longer than the limit, also from an older file.
                    pause_until=self._clock() + _pause_seconds(row["remaining"]),
                    reason=cast(str, row["reason"]),
                )
                for alias in aliases:
                    self._aliases[alias] = state
            self._loaded = True
            self._schedule_checkpoint()

    async def budget(
        self,
        context: ProbeContext,
        *,
        target_id: str | None = None,
        gateway_id: str | None = None,
    ) -> LocalReadBudget:
        await self.initialize()
        self.check_ready(allow_saving=True)
        aliases = {
            _key("endpoint", context.endpoint.host),
            _key(
                "connection", context.identity.owner_id, context.identity.connection_id
            ),
        }
        if target_id:
            aliases.add(_key("target", context.identity.owner_id, target_id))
        if gateway_id:
            aliases.add(_key("local_gateway", gateway_id))
        handle = LocalReadBudget(context, clock=self._clock, manager=self)
        await self.link(handle, aliases)
        return handle

    async def link(self, handle: LocalReadBudget, aliases: set[str]) -> None:
        self.check_ready(allow_saving=True)
        roots = {self._aliases[a].root() for a in aliases if a in self._aliases}
        roots.add(handle._state.root())
        all_aliases = aliases.union(*(root.aliases for root in roots))
        if len(set(self._aliases) | all_aliases) > MAX_ALIASES:
            raise LocalBudgetError("local_budget_capacity")
        current_roots = {state.root() for state in self._aliases.values()}
        if len(current_roots - roots) + 1 > MAX_GROUPS:
            raise LocalBudgetError("local_budget_capacity")
        state = next((root for root in roots if root.aliases), handle._state.root())
        changed = (
            not all_aliases <= state.aliases
            or sum(bool(root.aliases) for root in roots) > 1
        )
        for other in roots - {state}:
            state.leases.update(other.leases)
            other.leases.clear()
            for key, lane in state.tracks.items():
                lane.merge(other.tracks[key])
            if other.brake_until > state.brake_until:
                state.brake_until, state.brake_reason = (
                    other.brake_until,
                    other.brake_reason,
                )
            if other.pause_until > state.pause_until:
                state.pause_until, state.reason = other.pause_until, other.reason
            state.exclusive_waiters += other.exclusive_waiters
            other.parent = state
        state.aliases.update(all_aliases)
        for alias in all_aliases:
            self._aliases[alias] = state
        if changed and state.pause_until > self._clock():
            await self.persist()

    def _snapshot(self) -> list[dict[str, object]]:
        return sorted(
            (
                {
                    "aliases": sorted(state.aliases),
                    "remaining": max(0.0, state.pause_until - self._clock()),
                    "reason": state.reason,
                }
                for state in {s.root() for s in self._aliases.values()}
                if state.pause_until > self._clock()
            ),
            key=lambda row: cast(list[str], row["aliases"])[0],
        )

    async def persist(self) -> None:
        # Block new admission before the first await, including other gateways.
        self._saving += 1
        task = asyncio.create_task(self._persist())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _persist(self) -> None:
        try:
            async with self._lock:
                rows = self._snapshot()
                try:
                    await self._io(lambda: _save(self._path, rows))
                except LocalBudgetError:
                    # The pauses stay in effect in memory; local reads go on
                    # and the save is tried again later.
                    self._unsaved = True
                    if not self._save_warned:
                        self._save_warned = True
                        _LOGGER.warning(
                            "The pauses of the local access could not be saved; "
                            "they stay in effect and saving is tried again later"
                        )
                else:
                    self._unsaved = False
                    self._save_warned = False
        finally:
            self._saving -= 1
            self._schedule_checkpoint()

    def _schedule_checkpoint(self) -> None:
        if self._checkpoint is not None:
            self._checkpoint.cancel()
            self._checkpoint = None
        if self._closed or not self._loaded:
            return
        if not self._unsaved and not self._snapshot():
            return

        async def checkpoint() -> None:
            with suppress(LocalBudgetError):
                await self.persist()

        self._checkpoint = asyncio.get_running_loop().call_later(
            SAVE_RETRY_SECONDS if self._unsaved else 60,
            lambda: self._hass.async_create_task(
                checkpoint(), "local budget checkpoint"
            ),
        )

    async def _stopping(self, event: Event) -> None:
        self._stop_unsub = None
        await self.close()

    async def close(self) -> None:
        self._closed = True
        if self._stop_unsub is not None:
            self._stop_unsub()
            self._stop_unsub = None
        if self._checkpoint is not None:
            self._checkpoint.cancel()
            self._checkpoint = None
        if self._loaded:
            await self.persist()


def local_budget_manager(hass: HomeAssistant) -> LocalBudgetManager:
    if BUDGET_KEY not in hass.data:
        hass.data[BUDGET_KEY] = LocalBudgetManager(hass)
    return cast(LocalBudgetManager, hass.data[BUDGET_KEY])
