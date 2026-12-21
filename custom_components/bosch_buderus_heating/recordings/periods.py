"""The values of a series for today, yesterday, a month and a year.

The periods follow the days of the plant. A finished month of energy is
the plant's own month value once it is confirmed (P77: the plant leaves
hours with negative energy, a defrost, out of its hours and days but nets
them in its months); any other month is the sum of its days when every day
since the first of the month (or since the first recorded day) is known,
otherwise the plant's own month value (the month still running: the known
days, or its month value where larger); a year is the sum of its months
since the first recorded month. A value is final when every
part is final; a value of a past period is only shown once it is final
(``manager``), so "previous month" changes after the first confirmed read
of the finished month.

``c = 0`` is a gap, never a zero (rule 7): a day without data is no day of
a month's sum (the plant's month value is used instead), a period that is
a gap has no value, and a month that is a gap adds nothing to its year.

L-42: "today" is the day still running as the plant recorded it so far (its
day value, never final); only the solar yield has it (``measures``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from typing import Final

from .ledger import Cell, Ledger
from .parse import add_months, month_start
from .series import Quantity

# P77: whether the plant recorded a day completely (``DailyValue.complete``).
type Complete = Callable[[date], bool]


class Period(StrEnum):
    YESTERDAY = "yesterday"
    PREVIOUS_MONTH = "previous_month"
    PREVIOUS_YEAR = "previous_year"
    CURRENT_MONTH = "current_month"
    CURRENT_YEAR = "current_year"
    # L-42: the day still running (the solar yield only).
    TODAY = "today"

    @property
    def past(self) -> bool:
        return self in _PAST


_PAST: Final = frozenset(
    {Period.YESTERDAY, Period.PREVIOUS_MONTH, Period.PREVIOUS_YEAR}
)
# The periods every measure has; "today" only some (``measures``).
STANDARD_PERIODS: Final = (
    Period.YESTERDAY,
    Period.PREVIOUS_MONTH,
    Period.PREVIOUS_YEAR,
    Period.CURRENT_MONTH,
    Period.CURRENT_YEAR,
)
# Coarser resolution wins when parts are combined.
_RESOLUTIONS: Final = ("hourly", "daily", "monthly")
# P77: a finished month of energy waits this many days after its end for the
# plant's own month value to be confirmed before its days stand in.
MONTH_CONFIRM_DAYS: Final = 3


@dataclass(frozen=True, slots=True)
class PeriodValue:
    """``y``/``c`` of a period from ``start`` up to (excluding) ``end``."""

    start: date
    end: date
    y: float
    c: float
    final: bool
    resolution: str
    sources: frozenset[str]
    # Parts counted as 0 because they had no data at all in the period
    # (``eheater``, see ``RecordingsManager.recorded``).
    missing: frozenset[str] = frozenset()
    # P77: days summed in although the plant recorded them only partly.
    incomplete_days: int = 0

    @property
    def gap(self) -> bool:
        """No data in the period (``c = 0``): no value, never a zero."""
        return self.c <= 0

    def value(self, mean: bool) -> float | None:
        if self.gap:
            return None
        return self.y / self.c if mean else self.y


def bounds(period: Period, today: date) -> tuple[date, date]:
    """First day and the day after the last day of a period."""
    if period is Period.TODAY:
        return today, today + timedelta(days=1)
    if period is Period.YESTERDAY:
        return today - timedelta(days=1), today
    if period is Period.CURRENT_MONTH:
        first = month_start(today)
        return first, add_months(first, 1)
    if period is Period.PREVIOUS_MONTH:
        first = add_months(month_start(today), -1)
        return first, add_months(first, 1)
    if period is Period.CURRENT_YEAR:
        return date(today.year, 1, 1), date(today.year + 1, 1, 1)
    return date(today.year - 1, 1, 1), date(today.year, 1, 1)


def combine(values: list[PeriodValue]) -> PeriodValue | None:
    """The sum of the same period of several series (electricity); a gap
    when one of them is a gap."""
    if not values:
        return None
    first = values[0]
    # A part counted as 0 (``missing``) is no gap of the sum.
    gap = any(item.gap and not item.missing for item in values)
    return PeriodValue(
        first.start,
        first.end,
        0.0 if gap else sum(item.y for item in values),
        0.0 if gap else sum(item.c for item in values),
        all(item.final for item in values),
        max((item.resolution for item in values), key=_RESOLUTIONS.index),
        frozenset().union(*(item.sources for item in values)),
        frozenset().union(*(item.missing for item in values)),
        # The parts share their days.
        max(item.incomplete_days for item in values),
    )


def _cell_value(cell: Cell, start: date, end: date, resolution: str) -> PeriodValue:
    """A day or month of the plant; without data (``c <= 0``) a gap, whatever
    placeholder the plant sent as its sum."""
    gap = float(cell[1]) <= 0
    return PeriodValue(
        start,
        end,
        0.0 if gap else float(cell[0]),
        0.0 if gap else float(cell[1]),
        bool(cell[4]),
        resolution,
        frozenset({str(cell[2])}),
    )


def _day(ledger: Ledger, day: date) -> PeriodValue | None:
    cell = ledger.day(day)
    if cell is None:
        return None
    return _cell_value(cell, day, day + timedelta(days=1), "daily")


def _incomplete(days: list[PeriodValue], complete: Complete | None, today: date) -> int:
    """P77: how many of the days before today the plant recorded only partly
    (today is never complete yet)."""
    if complete is None:
        return 0
    return sum(1 for item in days if item.start < today and not complete(item.start))


def _plant_month(
    ledger: Ledger, cell: Cell | None, end: date, today: date
) -> str | None:
    """P77: the plant's own value of a finished month of energy.

    The plant leaves the hours with negative energy (a defrost that takes
    heat back from the hot water) out of its hourly recording, but its month
    value nets them: heating plus hot water then is the total. So a finished
    month of energy takes the plant's month value once it is confirmed
    (``final``). Until then, for ``MONTH_CONFIRM_DAYS`` days after the end, the
    sum of the days stands in without being final (a past month waits for
    the month value); afterwards the days count as before. None: no such
    value (another quantity, a month still running, no data)."""
    if (
        today < end
        or ledger.series.quantity is not Quantity.ENERGY
        or cell is None
        or float(cell[1]) <= 0
        # P88: the month value holds a value discarded as implausible: the
        # days count, here and in the imported statistics.
        or _holds_discarded(ledger, cell, add_months(end, -1), end)
    ):
        return None
    if cell[4]:
        return "final"
    if today < end + timedelta(days=MONTH_CONFIRM_DAYS):
        return "open"
    return None


def _holds_discarded(ledger: Ledger, cell: Cell, first: date, end: date) -> bool:
    """P88: the plant's month value holds a value of the month discarded as
    implausible: it exceeds the sum of the month's days by at least half the
    largest one. Without every day the plant's value stays (as before)."""
    largest = ledger.doubtful.get(first.isoformat()[:7])
    if largest is None:
        return False
    total = 0.0
    day = first
    while day < end:
        value = _day(ledger, day)
        if value is None or value.gap:
            return False
        total += value.y
        day += timedelta(days=1)
    return float(cell[0]) - total >= largest / 2


def month_value(
    ledger: Ledger, first: date, today: date, complete: Complete | None = None
) -> PeriodValue | None:
    """One month, from the plant's month value (a finished month of energy,
    ``_plant_month``), from its days or else from the plant's month value.
    ``complete``: whether the plant recorded a day completely (P77); a sum of
    days names those it did not (``incomplete_days``)."""
    end = add_months(first, 1)
    history = ledger.first_day()
    if history is None or history >= end or first > today:
        return None
    cell = ledger.month(first)
    plant = _plant_month(ledger, cell, end, today)
    if plant == "final" and cell is not None:
        return _cell_value(cell, first, end, "monthly")
    last = min(end - timedelta(days=1), today)
    begin = max(first, history)
    days: list[PeriodValue] = []
    day = begin
    while day <= last:
        value = _day(ledger, day)
        if value is None or value.gap:
            # A day without data: the month needs the plant's month value.
            break
        days.append(value)
        day += timedelta(days=1)
    else:
        if days:
            # A month still running is never final; a finished one whose
            # month value is still open waits for it.
            return PeriodValue(
                first,
                end,
                sum(item.y for item in days),
                sum(item.c for item in days),
                all(item.final for item in days)
                and last == end - timedelta(days=1)
                and plant != "open",
                "daily",
                frozenset().union(*(item.sources for item in days)),
                incomplete_days=_incomplete(days, complete, today),
            )
    if today < end:
        return _running_month(ledger, first, begin, last, cell, complete, today)
    if cell is None:
        return None
    return _cell_value(cell, first, end, "monthly")


def _running_month(
    ledger: Ledger,
    first: date,
    begin: date,
    last: date,
    cell: Cell | None,
    complete: Complete | None,
    today: date,
) -> PeriodValue | None:
    """The month still running with a day missing. Its month value is read
    at the start of Home Assistant and not again, so the known days count;
    for a sum the month value stays where it is the larger one (both are a
    lower bound). Never final."""
    end = add_months(first, 1)
    known = [
        value
        for offset in range((last - begin).days + 1)
        if (value := _day(ledger, begin + timedelta(days=offset))) is not None
        and not value.gap
    ]
    y = sum(item.y for item in known)
    if (
        cell is not None
        and float(cell[1]) > 0
        and (not known or (not ledger.series.mean and float(cell[0]) > y))
    ):
        return PeriodValue(
            first,
            end,
            float(cell[0]),
            float(cell[1]),
            False,
            "monthly",
            frozenset({str(cell[2])}),
        )
    if not known:
        return None
    return PeriodValue(
        first,
        end,
        y,
        sum(item.c for item in known),
        False,
        "daily",
        frozenset().union(*(item.sources for item in known)),
        incomplete_days=_incomplete(known, complete, today),
    )


def year_value(
    ledger: Ledger, year: int, today: date, complete: Complete | None = None
) -> PeriodValue | None:
    history = ledger.first_day()
    if history is None or history.year > year or year > today.year:
        return None
    first = month_start(max(date(year, 1, 1), history))
    last = month_start(min(date(year, 12, 31), today))
    months: list[PeriodValue] = []
    month = first
    while month <= last:
        value = month_value(ledger, month, today, complete)
        if value is None:
            return None
        months.append(value)
        month = add_months(month, 1)
    if not months:
        return None
    # A month without data adds nothing (its sum is 0, ``_cell_value``); a
    # year of gaps only is a gap.
    return PeriodValue(
        date(year, 1, 1),
        date(year + 1, 1, 1),
        sum(item.y for item in months),
        sum(item.c for item in months),
        all(item.final for item in months) and last == date(year, 12, 1),
        max((item.resolution for item in months), key=_RESOLUTIONS.index),
        frozenset().union(*(item.sources for item in months)),
        incomplete_days=sum(item.incomplete_days for item in months),
    )


def period_value(
    ledger: Ledger, period: Period, today: date, complete: Complete | None = None
) -> PeriodValue | None:
    """The value of ``period`` as the plant recorded it, or None."""
    start, _ = bounds(period, today)
    if period in (Period.YESTERDAY, Period.TODAY):
        return _day(ledger, start)
    if period in (Period.CURRENT_MONTH, Period.PREVIOUS_MONTH):
        return month_value(ledger, start, today, complete)
    return year_value(ledger, start.year, today, complete)
