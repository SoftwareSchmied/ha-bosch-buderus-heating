"""P17b (P17.2 k, U-39): the holiday of a heating circuit on a CAN bus.

An iCom gateway on a CAN bus keeps one holiday per heating circuit:
`/heatingCircuits/hcN/holidayMode/startStop` holds the period as
`YYYY-MM-DD/YYYY-MM-DD` and `.../holidayMode/activated` switches it with
`ON` and `OFF` (read in any case). The holiday applies while it is on and
the time on the gateway (X95: the caller's `gateway_now`) lies within the
period: from the start of the first day
to the start of its end date, the return day (X74: the end date is not
extended to its end). A holiday of a single day (first day and return day
the same) applies for that whole day. Expected, untested on a real
installation.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Final

from .legacy_bus_controls import HOLIDAY_ACTIVATED_SUFFIX, HOLIDAY_PERIOD_SUFFIX
from .legacy_holidays import ICOM_EMPTY_PERIODS, icom_dates
from .pointt import Resource

_CIRCUIT: Final = re.compile(r"hc[1-9][0-9]{0,2}")
# The earliest day the app offers for such a holiday.
FIRST_DAY: Final = date(2012, 1, 1)
LAST_YEAR: Final = 2100
ON: Final = "ON"
OFF: Final = "OFF"


def holiday_paths(circuit: object) -> tuple[str, str] | None:
    """The period and the switch of a heating circuit (`hcN`), or None."""
    if not isinstance(circuit, str) or not _CIRCUIT.fullmatch(circuit):
        return None
    root = f"/heatingCircuits/{circuit}"
    return f"{root}{HOLIDAY_PERIOD_SUFFIX}", f"{root}{HOLIDAY_ACTIVATED_SUFFIX}"


def period_text(start: date, end: date) -> str | None:
    """The period as the gateway stores it, or None for a period it cannot
    take: an end before the start, a day before 2012 or after 2100, or one
    of the values that mark an unused period."""
    if end < start or start < FIRST_DAY or end.year > LAST_YEAR:
        return None
    text = f"{start.isoformat()}/{end.isoformat()}"
    return None if text in ICOM_EMPTY_PERIODS else text


def switched_on(resource: Resource | None) -> bool | None:
    """`ON` True, `OFF` False (any case, surrounding spaces ignored);
    anything else unknown."""
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    if not isinstance(value, str):
        return None
    token = value.strip().casefold()
    return True if token == "on" else False if token == "off" else None


def shows_period(text: str) -> Callable[[Resource], bool]:
    """Whether a reading holds exactly this period."""

    def shows(resource: Resource) -> bool:
        return bool(resource.has_value and resource.value == text)

    return shows


def shows_switched(on: bool) -> Callable[[Resource], bool]:
    """Whether a reading shows the holiday switched on (or off)."""

    def shows(resource: Resource) -> bool:
        return switched_on(resource) is on

    return shows


def circuit_holiday(
    resources: Mapping[str, Resource],
    circuit: str,
    timezone: tzinfo,
    now: datetime,
) -> tuple[bool | None, datetime | None, datetime | None] | None:
    """Whether the holiday of a heating circuit on a CAN bus applies now,
    with its start and end; None where the circuit has no such holiday
    (its period was not read).

    Off: no holiday. On: a holiday while `now` lies within the period,
    unknown when the period cannot be read. An unknown switch is unknown.
    """
    paths = holiday_paths(circuit)
    if paths is None or paths[0] not in resources:
        return None
    on = switched_on(resources.get(paths[1]))
    if on is None:
        return None, None, None
    if not on:
        return False, None, None
    dates = icom_dates(resources.get(paths[0]))
    if dates is None:
        return None, None, None
    start = datetime.combine(dates[0], time.min, timezone)
    # A holiday of a single day (first and last day the same) applies for
    # that whole day.
    last = dates[1] + timedelta(days=1) if dates[1] == dates[0] else dates[1]
    end = datetime.combine(last, time.min, timezone)
    return start <= now < end, start, end
