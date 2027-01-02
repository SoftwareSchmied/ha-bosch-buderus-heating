"""Fair, bounded scheduling with resumable discovery and shared explicit work."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from ..local_api.catalog import ReadRequest, response_schema
from ..local_budget import (
    MAXIMUM_PARALLEL,
    MINIMUM_START_GAP,
    TRACKS,
    ReadTrack,
    track_for,
)
from ..local_read import ReadResult, ReadState
from ._data import NAME_FACTS
from .inventory import ResourceInventory
from .policy import (
    EXPLICIT_LIMIT,
    EXPLICIT_TIMEOUT,
    MAX_RECORDS,
    RESCAN_SECONDS,
    SECTION_RESERVE,
    SLICE_ATTEMPTS,
    SLICE_PAUSE,
    SLICE_SECONDS,
    PollClass,
    candidates,
    category,
    validate_explicit,
)


class Lane(StrEnum):
    REGULAR = "regular"
    DISCOVERY = "discovery"
    EXPLICIT = "explicit"


WHEEL = (Lane.REGULAR,) * 4 + (Lane.DISCOVERY,) + (Lane.REGULAR,) * 4 + (Lane.EXPLICIT,)
# LAT01: explicit work comes first within its track; the wheel decides
# between regular reads and the search.
_ORDER = {
    Lane.REGULAR: (Lane.REGULAR, Lane.DISCOVERY),
    Lane.DISCOVERY: (Lane.DISCOVERY, Lane.REGULAR),
    Lane.EXPLICIT: (Lane.DISCOVERY, Lane.REGULAR),
}


def request_track(request: ReadRequest) -> ReadTrack:
    """The track a read runs in (LAT01)."""
    return track_for(request.definition.template)


@dataclass(eq=False, slots=True)
class ExplicitOperation:
    requests: tuple[ReadRequest, ...] = field(repr=False)
    deadline: float
    results: dict[str, ReadResult] = field(default_factory=dict, repr=False)
    done: bool = False
    problem: str | None = None
    received_bytes: int = 0


@dataclass(frozen=True, slots=True)
class Work:
    request: ReadRequest = field(repr=False)
    lane: Lane
    sequence: int
    # T3: when the read was started; its next due time counts from here.
    started: float | None = None
    # LAT01: the track the read runs in.
    track: ReadTrack = ReadTrack.DATA_POINTS
    # LAT01: a data point read that may use the slot of the signal track,
    # which had no work when it was picked.
    borrow: bool = False


class PollPlanner:
    def __init__(
        self, inventory: ResourceInventory, now: float, *, offset: float = 0
    ) -> None:
        self.inventory = inventory
        self.epoch = now + offset
        # LAT01: per track the next start, the spacing between two starts
        # (the service sets the budget's current spacing of the track before
        # each pick) and the position of the wheel.
        self.next_starts = dict.fromkeys(TRACKS, self.epoch)
        self.start_gaps = dict.fromkeys(TRACKS, MINIMUM_START_GAP)
        self.wheels = dict.fromkeys(TRACKS, 0)
        self.sequence = 0
        self.cursor = 0
        self.exhausted = False
        self.rescan_at = 0.0
        # P41: what the stored negatives were learned with; a change of either
        # makes the not-yet-confirmed paths worth asking again.
        self.access_key: str | None = None
        self.firmware: str | None = None
        self.restored_firmware: str | None = None
        self.slice_started: float | None = None
        self.slice_attempts = 0
        self.discovery_pause_until = 0.0
        self.inflight: dict[str, Work] = {}
        self.operations: list[ExplicitOperation] = []
        self._candidates = candidates()
        self.discovery_problem: str | None = None
        self.attempts = {lane: 0 for lane in Lane}
        # AENDERUNGEN 0f no. 4 (OA-11c): the paths registered entities read;
        # among the reads due at the same time they go first, each until it
        # has been read once after the start (``read_after_start``, paths).
        self.preferred: Callable[[], frozenset[str]] | None = None
        self.read_after_start: set[str] = set()

    @property
    def wheel(self) -> int:
        """The wheel of the data point track, which the schedule stores."""
        return self.wheels[ReadTrack.DATA_POINTS]

    @wheel.setter
    def wheel(self, value: int) -> None:
        self.wheels[ReadTrack.DATA_POINTS] = value

    def room(self, track: ReadTrack, now: float | None = None) -> bool:
        """Whether a read of ``track`` may start: at most two reads, at most
        one per track (LAT01). With ``now``, a second data point read may
        use the slot of the signal track while that has no work
        (``may_borrow``)."""
        if len(self.inflight) >= MAXIMUM_PARALLEL:
            return False
        if all(work.track is not track for work in self.inflight.values()):
            return True
        return (
            track is ReadTrack.DATA_POINTS and now is not None and self.may_borrow(now)
        )

    def may_borrow(self, now: float) -> bool:
        """LAT01: whether the data point track may use the slot of the signal
        track: no signal read runs and none is due, neither a regular, an
        explicit nor a search read. A signal that becomes due takes the next
        free slot before further data points."""
        if any(work.track is ReadTrack.SIGNALS for work in self.inflight.values()):
            return False
        if self._explicit(now, ReadTrack.SIGNALS) is not None:
            return False
        searching = now >= self.discovery_pause_until
        return not any(
            r.active
            and r.due <= now
            and (r.confirmed or searching)
            and target not in self.inflight
            and request_track(r.request) is ReadTrack.SIGNALS
            for target, r in self.inventory.records.items()
        )

    def hints(self, requests: Iterable[ReadRequest], now: float) -> None:
        """Hints are validated candidates, never a successful local observation."""
        for index, request in enumerate(requests):
            if index >= MAX_RECORDS:
                raise ValueError("local_hint_limit")
            self.inventory.add(request, now)

    def explicit(
        self, requests: tuple[ReadRequest, ...], now: float
    ) -> ExplicitOperation:
        validate_explicit(requests)
        for request in requests:
            response_schema(request)
            if (
                request.definition.template == "/signals/{signalId}"
                and request.path.removeprefix("/signals/")
                not in self.inventory.signal_ids
            ):
                raise ValueError("unconfirmed_local_signal")
        self.expire_operations(now)
        for operation in self.operations:
            if operation.requests == requests:
                return operation
        pending = {
            r.target
            for op in self.operations
            for r in op.requests
            if r.target not in op.results
        }
        if (
            len(self.operations) >= EXPLICIT_LIMIT
            or len(pending | {r.target for r in requests}) > EXPLICIT_LIMIT
        ):
            raise ValueError("local_explicit_queue_full")
        for request in requests:
            if category(request) not in {PollClass.HISTORY, PollClass.ADMINISTRATION}:
                self.inventory.add(request, now)
        operation = ExplicitOperation(requests, now + EXPLICIT_TIMEOUT)
        self.operations.append(operation)
        return operation

    def cancel(self, operation: ExplicitOperation) -> None:
        if operation in self.operations:
            operation.done, operation.problem = True, "cancelled"
            self.operations.remove(operation)

    def reconsider(self, now: float, templates: frozenset[str] | None = None) -> None:
        """A firmware/catalog hint rechecks negatives within ordinary search slots."""
        index = 0
        for record in self.inventory.records.values():
            if not record.confirmed and (
                templates is None or record.request.definition.template in templates
            ):
                record.due = min(record.due, now + index * 0.25)
                record.failures = 0
                index += 1

    def expire_operations(self, now: float) -> None:
        for operation in tuple(self.operations):
            if now >= operation.deadline:
                operation.done, operation.problem = True, "deadline"
                self.operations.remove(operation)

    def _regular(self, now: float, track: ReadTrack) -> ReadRequest | None:
        # The inventory's keys are the targets: worked out once per record.
        # AENDERUNGEN 0f no. 4 (OA-11c): of the reads due at the same time
        # (after a start all of them) the paths of registered entities not
        # read since the start come first, in path order like the local plant
        # view; then, and once each was read, the order of before. DEV-NAME:
        # with this read order the facts of the names (NAME_FACTS, asked first
        # while the search finds them) come after the other reads due at the
        # same time, so a start shows the values of before first (OA-11a-S06);
        # the entities that wait for them are new ones, a registered one waits
        # for none.
        ordered = self.preferred is not None
        first = self.preferred() if self.preferred is not None else frozenset()
        if first and self.read_after_start:
            first = first - self.read_after_start
        due = [
            (
                r.due,
                r.request.path not in first,
                ordered and r.request.path in NAME_FACTS,
                r.request.path if r.request.path in first else "",
                r.created,
                target,
                r,
            )
            for target, r in self.inventory.records.items()
            if r.confirmed
            and r.active
            and r.due <= now
            and target not in self.inflight
            and request_track(r.request) is track
        ]
        return min(due, key=lambda item: item[:6])[6].request if due else None

    def _explicit(self, now: float, track: ReadTrack) -> ReadRequest | None:
        for operation in self.operations:
            if operation.deadline - now <= 5:
                continue
            for request in operation.requests:
                if (
                    request.target not in operation.results
                    and request.target not in self.inflight
                    and request_track(request) is track
                ):
                    return request
        return None

    def restart_search(self, now: float) -> None:
        """A6: search all candidates again from the start, in the usual
        search slots, and ask again for resources not confirmed so far."""
        self._candidates = candidates()
        self.cursor, self.exhausted = 0, False
        self.reconsider(now)

    def _advance_slice(self, now: float) -> None:
        if self.slice_started is not None and (
            self.slice_attempts >= SLICE_ATTEMPTS
            or now - self.slice_started >= SLICE_SECONDS
        ):
            ended = (
                now
                if self.slice_attempts >= SLICE_ATTEMPTS
                else self.slice_started + SLICE_SECONDS
            )
            self.discovery_pause_until = max(
                self.discovery_pause_until, ended + SLICE_PAUSE
            )
            self.slice_attempts, self.slice_started = 0, None
        if self.exhausted and now >= self.rescan_at:
            self._candidates = candidates()
            self.cursor, self.exhausted = 0, False

    def _discovery(self, now: float, track: ReadTrack) -> ReadRequest | None:
        """A search read of ``track``. The search slice is shared by both
        tracks; new candidates come only in the data point track, and one
        that belongs to the signal track (the signal list) is added there
        as a due record (LAT01)."""
        self._advance_slice(now)
        reserved = sum(w.lane is Lane.DISCOVERY for w in self.inflight.values())
        if (
            now < self.discovery_pause_until
            or self.slice_attempts + reserved >= SLICE_ATTEMPTS
        ):
            return None
        due = [
            (r.due, r.created, target, r)
            for target, r in self.inventory.records.items()
            if not r.confirmed
            and r.active
            and r.due <= now
            and target not in self.inflight
            and request_track(r.request) is track
        ]
        if due:
            return min(due, key=lambda item: item[:3])[3].request
        if self.exhausted or track is not ReadTrack.DATA_POINTS:
            return None
        if len(self.inventory.records) >= MAX_RECORDS:
            self.discovery_problem = "local_resource_limit"
            # Treat the search as finished until the next rescan; otherwise the
            # service would wake four times a second at the limit (P41).
            self.exhausted, self.rescan_at = True, now + RESCAN_SECONDS
            return None
        # Bound synchronous iteration even when every candidate is already known.
        for _ in range(128):
            request = next(self._candidates, None)
            if request is None:
                self.exhausted, self.rescan_at = True, now + RESCAN_SECONDS
                return None
            self.cursor += 1
            if request.target not in self.inventory.records:
                self.inventory.add(request, now)
                self.discovery_problem = None
                if request_track(request) is track:
                    return request
        return None

    def pick(self, now: float, track: ReadTrack | None = None) -> Work | None:
        """The next read of ``track``; without a track, of the first track
        that has one (signals first)."""
        if track is None:
            for candidate in TRACKS:
                if (work := self.pick(now, candidate)) is not None:
                    return work
            return None
        self.expire_operations(now)
        if (
            now < self.next_starts[track]
            or now < self.epoch
            or not self.room(track, now)
        ):
            return None
        if (now - self.epoch) % 60 >= 60 - SECTION_RESERVE:
            return None
        # LAT01: explicit work (a read after a change) comes first in its
        # track; it stays bounded by its number of reads and its deadline.
        selected = Lane.EXPLICIT
        request = self._explicit(now, track)
        if request is None:
            for selected in _ORDER[WHEEL[self.wheels[track]]]:
                request = (
                    self._regular(now, track)
                    if selected is Lane.REGULAR
                    else self._discovery(now, track)
                )
                if request is not None:
                    break
        if request is None:
            return None
        self.sequence += 1
        borrow = track is ReadTrack.DATA_POINTS and self.may_borrow(now)
        work = Work(request, selected, self.sequence, now, track, borrow)
        self.inflight[request.target] = work
        if self.preferred is not None:
            self.read_after_start.add(request.path)
        self.wheels[track] = (self.wheels[track] + 1) % len(WHEEL)
        self.next_starts[track] = now + self.start_gaps[track]
        if selected is Lane.DISCOVERY and self.slice_started is None:
            self.slice_started = now
        return work

    def finish(self, work: Work, result: ReadResult, now: float) -> None:
        if self.inflight.get(work.request.target) is not work:
            return
        del self.inflight[work.request.target]
        if result.request != work.request:
            raise ValueError("local_poll_result_mismatch")
        if result.state is ReadState.DEFERRED:
            track = work.track
            self.next_starts[track] = max(
                self.next_starts[track],
                now + (result.retry_after_seconds or self.start_gaps[track]),
            )
            return
        self.attempts[work.lane] += 1
        if work.lane is Lane.DISCOVERY:
            self.slice_attempts += 1
        if work.request.target in self.inventory.records:
            self.inventory.accept(result, now, started=work.started)
        self.expire_operations(now)
        for operation in tuple(self.operations):
            if (
                work.request not in operation.requests
                or work.request.target in operation.results
            ):
                continue
            size = result.response_bytes
            if operation.received_bytes + size > 1024 * 1024:
                operation.done, operation.problem = True, "local_explicit_size_limit"
            else:
                operation.received_bytes += size
                operation.results[work.request.target] = result
                operation.done = (
                    len(operation.results) == len(operation.requests)
                    or result.state is ReadState.ACCESS_ERROR
                )
                if result.state is ReadState.ACCESS_ERROR:
                    operation.problem = "access_error"
            if operation.done:
                self.operations.remove(operation)
        self._advance_slice(now)

    def probe(self, now: float) -> None:
        """#186: the probe read after a pause, when nothing is due.

        Without explicit work and without a due reading that can start, the
        confirmed reading due first is due now: one read shows whether the
        gateway answers again. Its next read then counts from this one.
        """
        if any(
            request.target not in operation.results
            for operation in self.operations
            for request in operation.requests
        ):
            return
        # A search slice whose time ran out pauses the search now, as the
        # next pick would find.
        self._advance_slice(now)
        waiting = [
            (r.due, r.created, target, r)
            for target, r in self.inventory.records.items()
            if r.active and target not in self.inflight
        ]
        # Due counts only what a pick can start: a reading not confirmed yet
        # waits while the search pauses between two slices, so it would leave
        # the access paused until that pause ends.
        if any(
            item[0] <= now and (item[3].confirmed or now >= self.discovery_pause_until)
            for item in waiting
        ):
            return
        confirmed = [item for item in waiting if item[3].confirmed]
        if confirmed:
            min(confirmed, key=lambda item: item[:3])[3].due = now

    def abandon(self, work: Work) -> None:
        if self.inflight.get(work.request.target) is work:
            del self.inflight[work.request.target]

    def next_wake(self, now: float, track: ReadTrack | None = None) -> float:
        """When a read of ``track`` (without one: of either track) can start
        next, as far as the planner knows."""
        if now < self.epoch:
            return self.epoch
        phase = (now - self.epoch) % 60
        if phase >= 60 - SECTION_RESERVE:
            return now + 60 - phase
        if track is None:
            return min(self._next_wake(now, candidate) for candidate in TRACKS)
        return self._next_wake(now, track)

    def _next_wake(self, now: float, track: ReadTrack) -> float:
        if now < self.next_starts[track]:
            return self.next_starts[track]
        # T1: regular or explicit work that is already due starts as soon as
        # the shared budget admits it, not only at the next future due time.
        room = self.room(track, now)
        if room and self._explicit(now, track) is not None:
            return now
        # Unexamined candidates and skipped known candidates need bounded
        # progress; new candidates come in the data point track only.
        searching = (
            track is ReadTrack.DATA_POINTS
            and not self.exhausted
            and now >= self.discovery_pause_until
        )
        # A not yet confirmed record that is already due starts at once as
        # well, under the same limits of the search slice as in ``_discovery``;
        # otherwise it waited for the next other occasion after a finished
        # search.
        reserved = sum(w.lane is Lane.DISCOVERY for w in self.inflight.values())
        search_room = room and self.slice_attempts + reserved < SLICE_ATTEMPTS
        due: list[float] = []
        for target, r in self.inventory.records.items():
            if (
                not r.active
                or target in self.inflight
                or request_track(r.request) is not track
            ):
                continue
            if r.confirmed:
                if room and r.due <= now:
                    return now
                due.append(r.due)
            elif now >= self.discovery_pause_until:
                if search_room and r.due <= now:
                    return now
                due.append(r.due)
        if searching:
            return now + self.start_gaps[track]
        due += [self.discovery_pause_until, self.rescan_at]
        due += [op.deadline for op in self.operations]
        return min((value for value in due if value > now), default=now + 60)
