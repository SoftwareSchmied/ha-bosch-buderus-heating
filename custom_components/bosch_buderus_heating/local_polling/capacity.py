"""LAT01: how much of a minute the local polling plan needs, per read track.

Each track (controller signals, other data points) reads one value at a time.
The load of a track is a planning figure: the starts per minute its regular
plan needs (60 / target interval of each confirmed, active reading of the
track, as the planner schedules them) times the time one read occupies the
track, over the 57 seconds of a minute in which reads start (the 60 seconds
of a section without its reserve). One read occupies its track for the
current spacing between two starts of the track (latency brake included), or
for the average time its recent reads took end to end (from their start until
their result was handled) when that is longer.

The data point track may also use the slot of the signal track while that has
no work (LAT01 B), so its minute can hold more than one read at a time. Of the
time the plan of the signal track leaves free, ``BORROW_SHARE`` counts for the
data point track as well: signals keep priority, a borrowed read starts only
while no signal is due and can still hold the slot when one becomes due. The
spacing of the data point track holds between all its starts, borrowed or not,
so its starts alone never count for more than its own minute. The load of a
track is thus the share of the time it can use that its plan needs: above
100 % the plan of the track no longer fits into the minute and its readings
fall behind their intervals. Nothing here sends a request.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from ..local_budget import TRACKS, ReadTrack, track_for
from .inventory import ResourceInventory
from .policy import FAST_PERIOD, SECTION_RESERVE, fast_eligible

SECTION_SECONDS = 60.0
USABLE_SECONDS = SECTION_SECONDS - SECTION_RESERVE
# LAT01 C: a choice of fast reads that brings the data point track to this
# load or more asks for a confirmation; above the limit it is refused, and a
# running access reads its fast readings at the usual pace while the track
# would need more than the limit.
FAST_WARN_PERCENT = 80
FAST_LIMIT_PERCENT = 100
# The share of the free time of the signal track that counts for the data
# point track. In simulations of a slow Home Assistant host (153 live data
# points, 57 signal reads a minute) with 0 to 10 fast reads, the readings
# started to come later from about 100 % with this share; with all of the free
# time they did so already from about 90 %.
BORROW_SHARE = 0.5


def _milliseconds(value: float | None) -> float | None:
    return round(value * 1000, 1) if value is not None else None


@dataclass(frozen=True, slots=True)
class TrackLoad:
    """Fixed figures of one track only: no path, value or identifier."""

    # Starts per minute the plan of the track needs.
    needed: float
    # The current spacing between two starts of the track (brake included),
    # the average gateway time and the average end-to-end time of its recent
    # reads, in seconds (None before the first answer).
    start_gap: float
    average_response: float | None
    average_read: float | None
    # Seconds a minute the track may use besides its own: the data point
    # track the counted share of the free time of the signal track.
    borrowable: float = 0.0

    @property
    def occupied(self) -> float:
        """How long one read occupies the track, in seconds."""
        return max(self.start_gap, self.average_read or 0.0)

    @property
    def seconds(self) -> float:
        """The seconds of a minute the plan of the track occupies."""
        return self.needed * self.occupied

    @property
    def percent(self) -> int:
        """The share of the time the track can use that its plan needs, not
        capped at 100."""
        return _percent(self.needed, self.start_gap, self.average_read, self.borrowable)

    @property
    def response_ms(self) -> int | None:
        """The average gateway time in whole milliseconds."""
        return (
            round(self.average_response * 1000)
            if self.average_response is not None
            else None
        )

    @property
    def spacing_ms(self) -> int:
        """The current spacing between two starts in whole milliseconds."""
        return round(self.start_gap * 1000)

    def diagnostics(self) -> dict[str, object]:
        return {
            "percent": self.percent,
            "needed_starts_per_minute": round(self.needed, 1),
            "start_gap_ms": self.spacing_ms,
            "average_response_ms": _milliseconds(self.average_response),
            "average_read_ms": _milliseconds(self.average_read),
            "borrowable_seconds": round(self.borrowable, 1),
        }


def _percent(
    needed: float, start_gap: float, average_read: float | None, borrowable: float
) -> int:
    """Starts and occupation of a track as a share of the time it can use:
    its starts keep its spacing within its own minute, its reads may also
    occupy the ``borrowable`` seconds."""
    occupied = max(start_gap, average_read or 0.0)
    share = max(
        needed * start_gap / USABLE_SECONDS,
        needed * occupied / (USABLE_SECONDS + max(0.0, borrowable)),
    )
    return round(share * 100)


def borrowable_seconds(signals: TrackLoad) -> float:
    """The seconds a minute the data point track may count from the signal
    track: ``BORROW_SHARE`` of the time the plan of the signal track leaves
    free (none when that plan fills the minute). None either before the
    signal track has finished a read: until then its spacing is the 100 ms
    minimum, and the time a signal read takes is not known yet."""
    if signals.average_read is None:
        return 0.0
    return BORROW_SHARE * max(0.0, USABLE_SECONDS - signals.seconds)


def read_load(
    signals: TrackLoad, data_points: TrackLoad, brake_active: bool
) -> ReadLoad:
    """The load of both tracks; the data point track counts the time it may
    borrow from the signal track."""
    return ReadLoad(
        signals,
        replace(data_points, borrowable=borrowable_seconds(signals)),
        brake_active,
    )


@dataclass(frozen=True, slots=True)
class ReadLoad:
    """The load of both tracks of a running local access."""

    signals: TrackLoad
    data_points: TrackLoad
    brake_active: bool

    def track(self, track: ReadTrack) -> TrackLoad:
        return self.signals if track is ReadTrack.SIGNALS else self.data_points

    def diagnostics(self) -> dict[str, object]:
        return {
            "brake_active": self.brake_active,
            **{track.value: self.track(track).diagnostics() for track in TRACKS},
        }


def needed_starts(
    inventory: ResourceInventory,
    track: ReadTrack | None = None,
    *,
    base: bool = False,
) -> float:
    """Starts per minute of the regular plan of ``track`` (both without one):
    each confirmed, active reading with its current target interval (class,
    setting, paired cloud and the hourly rule for unused signals included;
    LAT01 C: fast reads too). ``base``: with the usual interval of every
    reading, as without fast reads."""
    period = inventory.base_period if base else inventory.period
    total = 0.0
    for record in inventory.records.values():
        if not record.confirmed or not record.active:
            continue
        if track is not None and track_for(record.request.definition.template) is not (
            track
        ):
            continue
        interval = period(record.request)
        if interval:
            total += SECTION_SECONDS / interval
    return total


def fast_extra(inventory: ResourceInventory, paths: frozenset[str]) -> float:
    """LAT01 C: the starts per minute that reading ``paths`` every
    ``FAST_PERIOD`` seconds adds to their usual plan: 60 / 10 less the
    60 / usual interval each already needs. Only readings that would be read
    fast: confirmed, active, with a usable value, live data points."""
    total = 0.0
    for record in inventory.records.values():
        if (
            record.request.path not in paths
            or not record.confirmed
            or not record.active
            or record.invalid
            or not fast_eligible(record.request)
        ):
            continue
        interval = inventory.base_period(record.request)
        if interval:
            total += max(
                0.0, SECTION_SECONDS / FAST_PERIOD - SECTION_SECONDS / interval
            )
    return total


@dataclass(frozen=True, slots=True)
class FastEstimate:
    """LAT01 C: the load of the data point track with a choice of fast reads.

    Planning figures only (no request): the starts per minute of the usual
    plan of the track plus the ones the fast reads add, times the time one
    read occupies the track without the latency brake (fast reads stop while
    it is active) or the average end-to-end time when that is longer, over
    the time the track can use (its own minute and the seconds it may borrow
    from the signal track, see ``borrowable_seconds``).
    """

    base_percent: int
    percent: int
    extra_per_minute: float
    counted: int

    @property
    def verdict(self) -> str:
        return fast_verdict(self.percent)


def fast_verdict(percent: int) -> str:
    """``ok``, ``warn`` (from ``FAST_WARN_PERCENT``) or ``overload``
    (above ``FAST_LIMIT_PERCENT``)."""
    if percent > FAST_LIMIT_PERCENT:
        return "overload"
    if percent >= FAST_WARN_PERCENT:
        return "warn"
    return "ok"


def fast_estimate(
    inventory: ResourceInventory,
    paths: frozenset[str],
    spacing: float,
    average_read: float | None,
    borrowable: float = 0.0,
) -> FastEstimate:
    """The load of the data point track with ``paths`` read fast; ``spacing``
    is the spacing of the track without the brake, ``borrowable`` the
    seconds a minute it may borrow from the signal track."""
    needed = needed_starts(inventory, ReadTrack.DATA_POINTS, base=True)
    extra = fast_extra(inventory, paths)
    counted = sum(
        1
        for record in inventory.records.values()
        if record.request.path in paths
        and record.confirmed
        and record.active
        and not record.invalid
        and fast_eligible(record.request)
    )

    def percent(starts: float) -> int:
        return _percent(starts, spacing, average_read, borrowable)

    return FastEstimate(percent(needed), percent(needed + extra), extra, counted)


def _combine_track(items: list[TrackLoad]) -> TrackLoad:
    responses = [item.average_response for item in items]
    reads = [item.average_read for item in items]
    return TrackLoad(
        needed=sum(item.needed for item in items),
        start_gap=max(item.start_gap for item in items),
        average_response=max(
            (value for value in responses if value is not None), default=None
        ),
        average_read=max((value for value in reads if value is not None), default=None),
    )


def combine(parts: Iterable[ReadLoad]) -> ReadLoad | None:
    """Several local accesses of one gateway share its tracks: their needs
    add up, the widest spacing and the longest times count, and the data
    point track borrows from the free time of the shared signal track."""
    items = list(parts)
    if not items:
        return None
    if len(items) == 1:
        return items[0]
    return read_load(
        _combine_track([item.signals for item in items]),
        _combine_track([item.data_points for item in items]),
        any(item.brake_active for item in items),
    )
