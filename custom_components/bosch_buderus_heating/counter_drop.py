"""A large drop of an energy counter is held until it is confirmed.

The shown counter entities hold such a drop already (``counter_selection``):
a single low reading (for example a whole collection read as 0) would
otherwise count the whole meter again. The calculated values that read the
raw counters (net heat, defrost energy, performance factors) use the same
rule: readings with a large drop are ignored until the drop has lasted
``RESET_CONFIRM_SECONDS`` over at least ``RESET_CONFIRM_READINGS`` readings
of the same counter; only then is it taken as a replaced or reset counter.
A gateway that reports 0 for two readings in a row (a restart, read every
minute over the local access) therefore never counts as a reset. A reading
without a drop ends a hold.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final

# Within the shown counters, a drop by more than this share is held.
DROP_FRACTION: Final = 0.1
# X81: a drop counts as a reset only once it has lasted this long and was
# read this many times (the first low reading included).
RESET_CONFIRM_SECONDS: Final = 15 * 60
RESET_CONFIRM_READINGS: Final = 3
_CONFIRM_TIME: Final = timedelta(seconds=RESET_CONFIRM_SECONDS)


def large_drop(value: float, reference: float, *, at_least: float = 0.0) -> bool:
    """``value`` is more than ``DROP_FRACTION`` (and more than ``at_least``)
    below ``reference``."""
    return value < reference * (1 - DROP_FRACTION) and value < reference - at_least


@dataclass(slots=True)
class PendingDrop:
    """A drop seen but not confirmed yet: its first and last reading time and
    the number of readings that showed it."""

    first: datetime
    last: datetime
    readings: int = 1

    def note(self, observed_at: datetime) -> None:
        """Count a reading with a newer reading time; the same one again is
        no new reading."""
        if observed_at > self.last:
            self.last = observed_at
            self.readings += 1

    @property
    def confirmed(self) -> bool:
        return (
            self.readings >= RESET_CONFIRM_READINGS
            and self.last - self.first >= _CONFIRM_TIME
        )


class DropHold:
    """Holds the readings of a counter with a large drop until confirmed."""

    __slots__ = ("_held",)

    def __init__(self) -> None:
        self._held: dict[str, PendingDrop] = {}

    def held(self, key: str, dropped: bool, observed_at: datetime | None) -> bool:
        """Whether to ignore this reading of ``key``.

        True while a drop is not confirmed (``PendingDrop.confirmed``); the
        reading that confirms it is let through as a real reset. A reading
        without a reading time counts as a new one at the current time.
        """
        if not dropped:
            self._held.pop(key, None)
            return False
        at = observed_at if observed_at is not None else datetime.now(UTC)
        pending = self._held.get(key)
        if pending is None:
            self._held[key] = PendingDrop(at, at)
            return True
        if observed_at is None and at <= pending.last:
            at = pending.last + timedelta(microseconds=1)
        pending.note(at)
        if not pending.confirmed:
            return True
        del self._held[key]
        return False

    def clear(self) -> None:
        self._held.clear()
