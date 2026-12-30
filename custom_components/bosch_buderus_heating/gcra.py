"""The GCRA mirror and the request book of the request gate (Plan 3.7).

Pure arithmetic without Home Assistant (R-15); every time is a steady time
in seconds (the monotonic clock injected into the gate), never the wall
clock, so a jump of the wall clock, summer time or midnight changes nothing.

- ``GcraBucket`` mirrors one rule of the server as a GCRA bucket: it holds only
  its theoretical arrival time (TAT). It starts full and refills steadily by
  one token every ``window / quota`` seconds (measured: the daily rule
  "default" has no reset at a day change). The available tokens at a time
  are ``quota - (TAT - now) / interval``; taking n tokens moves the TAT by n
  intervals. A header of the server aligns it: the estimate never shows more
  than the server said (``a_est = min(a_observed, a_est projected)``).
- ``RequestBook`` is the own book of requests: quarter-hour slots per
  purpose over a sliding day. Besides the 96 slots of the day the running
  slot is kept (97 in all), so a request leaves the book only when it is
  24 hours old (an exact sliding window, INV-31); older slots are dropped,
  so the book never grows beyond 97 slots.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from typing import Final

# The request book: 96 slots of a quarter of an hour = 24 hours, and the
# running slot besides them.
SLOT_SECONDS: Final = 900.0
SLOTS: Final = 96
BOOK_SLOTS: Final = SLOTS + 1
DAY_SECONDS: Final = SLOT_SECONDS * SLOTS
# TOR-KL KL-B1: a saved entry may lie at most this far ahead of the start
# (the wall clock went back a little between saving and the start); it
# counts in the current slot. One further ahead is left out, in the own book
# and in the book of other programs alike: the wall clock is not to be
# trusted then. Own requests left out come back as the reconciled deficit
# of the first header; left-out use of other programs gives no hint.
AHEAD_SECONDS: Final = SLOT_SECONDS


class GcraBucket:
    """The mirror of one rule of the server (see the module docstring)."""

    __slots__ = ("quota", "tat", "window")

    def __init__(self, quota: int, window: float, tat: float | None = None) -> None:
        if quota < 1 or window <= 0:
            raise ValueError("A bucket needs a positive quota and window")
        self.quota = quota
        self.window = float(window)
        # None: nothing is known yet; the bucket counts as full.
        self.tat = tat

    @property
    def interval(self) -> float:
        """Seconds per token."""
        return self.window / self.quota

    def available(self, now: float) -> float:
        """The tokens there are at ``now`` (a fraction while one refills)."""
        if self.tat is None:
            return float(self.quota)
        used = max(0.0, self.tat - now) / self.interval
        # Rounded to a millionth: a = 6 of a header stays 6, whatever the floats.
        return max(0.0, round(self.quota - used, 6))

    def wait_for(self, now: float, count: int = 1) -> float:
        """Seconds until ``count`` tokens are there (0 when they are)."""
        start = now if self.tat is None else max(self.tat, now)
        return max(0.0, start + count * self.interval - now - self.window)

    def take(self, now: float, count: int = 1) -> None:
        """Book ``count`` tokens; the bucket never holds less than none (a
        bucket has no debt, so a later header is not held down)."""
        start = now if self.tat is None else max(self.tat, now)
        self.tat = min(start + count * self.interval, now + self.window)

    def observe(self, now: float, available: int, *, replace: bool = False) -> None:
        """Align with ``a`` of a header: the estimate is the smaller of the
        server's value and the own projection (a header that comes late never
        shows more budget); ``replace`` takes the server's value as it is
        (the first header after a start)."""
        seen = now + max(0, self.quota - available) * self.interval
        if replace or self.tat is None:
            self.tat = seen
        else:
            self.tat = max(self.tat, seen)

    def resize(self, now: float, quota: int, window: float) -> None:
        """Take a new policy (q, w) and keep the tokens there are (a later
        header with more never raises the estimate, as in ``observe``)."""
        if (
            quota < 1
            or window <= 0
            or (quota, float(window))
            == (
                self.quota,
                self.window,
            )
        ):
            return
        left = None if self.tat is None else self.available(now)
        self.quota, self.window = quota, float(window)
        if left is not None:
            self.tat = now + max(0.0, quota - left) * self.interval


# Wall times in a snapshot are rounded to milliseconds; 10 ms covers that
# and the error of the floats.
_ROUNDING: Final = 0.01


def slot_of(now: float) -> int:
    """The quarter-hour slot of a steady time."""
    return math.floor(now / SLOT_SECONDS)


class RequestBook:
    """The own requests per quarter-hour slot and purpose, sliding 24 hours."""

    __slots__ = ("_slots",)

    def __init__(self) -> None:
        self._slots: dict[int, dict[str, float]] = {}

    def __len__(self) -> int:
        return len(self._slots)

    def _prune(self, now: float) -> int:
        current = slot_of(now)
        for index in [index for index in self._slots if index <= current - BOOK_SLOTS]:
            del self._slots[index]
        return current

    def add(self, now: float, purpose: str, amount: float = 1.0) -> None:
        """Book requests of a purpose in the slot of ``now``."""
        current = self._prune(now)
        slot = self._slots.setdefault(current, {})
        slot[purpose] = slot.get(purpose, 0.0) + amount

    def spread(self, now: float, purpose: str, amount: int) -> None:
        """Book whole requests evenly over the 96 slots of the last 24 hours
        (the newest slots take the remainder), so they age like real entries
        (the deficit after a start, M-61)."""
        current = self._prune(now)
        base, rest = divmod(amount, SLOTS)
        for age in range(SLOTS):
            count = base + (1 if age < rest else 0)
            if count:
                slot = self._slots.setdefault(current - age, {})
                slot[purpose] = slot.get(purpose, 0.0) + count

    def total(self, now: float, purposes: Iterable[str] | None = None) -> float:
        """The requests of the last 24 hours (of the given purposes)."""
        self._prune(now)
        wanted = None if purposes is None else frozenset(purposes)
        return sum(
            amount
            for slot in self._slots.values()
            for purpose, amount in slot.items()
            if wanted is None or purpose in wanted
        )

    def by_purpose(self, now: float) -> dict[str, float]:
        """The requests of the last 24 hours per purpose."""
        self._prune(now)
        found: dict[str, float] = {}
        for slot in self._slots.values():
            for purpose, amount in slot.items():
                found[purpose] = found.get(purpose, 0.0) + amount
        return found

    def entries(self, now: float) -> Iterator[tuple[float, str, float]]:
        """(start of the slot as a steady time, purpose, amount) of each entry."""
        self._prune(now)
        for index, slot in sorted(self._slots.items()):
            for purpose, amount in sorted(slot.items()):
                yield index * SLOT_SECONDS, purpose, amount

    def restore(self, now: float, entries: Iterable[tuple[float, str, float]]) -> None:
        """Entries of an earlier run (start of their slot as a steady time of
        this run); one that lies at most AHEAD_SECONDS ahead counts in the
        current slot, one further ahead and older ones than the book keeps
        are left out (the same rule for every book). A slot of the earlier run that
        straddles two slots of this one counts in the later (it is never
        forgotten before it is a day old), a start off by a rounding error
        in its own."""
        current = slot_of(now)
        for start, purpose, amount in entries:
            if start > now + AHEAD_SECONDS:
                continue
            index = min(slot_of(start + SLOT_SECONDS - _ROUNDING), current)
            if index <= current - BOOK_SLOTS or amount <= 0:
                continue
            slot = self._slots.setdefault(index, {})
            slot[purpose] = slot.get(purpose, 0.0) + amount
