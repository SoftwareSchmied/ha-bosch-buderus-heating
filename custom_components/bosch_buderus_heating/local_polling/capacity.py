"""LAT01: how much of the reads a minute allows the local polling plan needs.

The value is a planning figure, not a load of the gateway: the starts per
minute the regular plan needs (60 / target interval of each confirmed, active
reading, signals and resource paths alike, as the planner schedules them)
over the starts a minute allows (the 60 seconds of a section without its
reserve, divided by the current spacing between two starts, including the
latency brake). Above 100 % the plan no longer fits into the minute and the
readings fall behind their intervals. Nothing here sends a request.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .inventory import ResourceInventory
from .policy import SECTION_RESERVE

SECTION_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class ReadCapacity:
    """Fixed figures only: no path, value or identifier."""

    # Starts per minute the plan needs and the minute allows.
    needed: float
    possible: float
    # The current spacing between two starts and the median gateway time of
    # the recent reads, in seconds (None before the first answer).
    start_gap: float
    median_response: float | None
    brake_active: bool

    @property
    def percent(self) -> int:
        """The share of the possible starts the plan needs, not capped at 100."""
        return round(self.needed / self.possible * 100) if self.possible > 0 else 0

    def attributes(self) -> dict[str, object]:
        return {
            "needed_starts_per_minute": round(self.needed, 1),
            "possible_starts_per_minute": round(self.possible, 1),
            "start_gap_ms": round(self.start_gap * 1000),
            "median_response_ms": round(self.median_response * 1000, 1)
            if self.median_response is not None
            else None,
            "brake_active": self.brake_active,
        }

    def diagnostics(self) -> dict[str, object]:
        return {"percent": self.percent, **self.attributes()}


def needed_starts(inventory: ResourceInventory) -> float:
    """Starts per minute of the regular plan: each confirmed, active reading
    with its current target interval (class, setting, paired cloud and the
    hourly rule for unused signals included)."""
    total = 0.0
    for record in inventory.records.values():
        if not record.confirmed or not record.active:
            continue
        interval = inventory.period(record.request)
        if interval:
            total += SECTION_SECONDS / interval
    return total


def possible_starts(start_gap: float) -> float:
    """Starts a minute allows with this spacing between two starts."""
    usable = SECTION_SECONDS - SECTION_RESERVE
    return usable / start_gap if start_gap > 0 else 0.0


def combine(parts: Iterable[ReadCapacity]) -> ReadCapacity | None:
    """Several local accesses of one gateway share its spacing: their needs
    add up, the widest spacing counts."""
    items = list(parts)
    if not items:
        return None
    if len(items) == 1:
        return items[0]
    medians = [
        item.median_response for item in items if item.median_response is not None
    ]
    return ReadCapacity(
        needed=sum(item.needed for item in items),
        possible=min(item.possible for item in items),
        start_gap=max(item.start_gap for item in items),
        median_response=max(medians) if medians else None,
        brake_active=any(item.brake_active for item in items),
    )
