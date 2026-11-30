"""X106: days and times of the stored energy histories, written as ISO text.

Pure logic: no Home Assistant import.
"""

from __future__ import annotations

from datetime import date, datetime


def iso_day(day: date | None) -> str | None:
    """A day as stored, or None."""
    return day.isoformat() if day is not None else None


def stored_day(value: object) -> date | None:
    """A stored day; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def stored_time(value: object) -> datetime | None:
    """A stored point in time with its time zone; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None
