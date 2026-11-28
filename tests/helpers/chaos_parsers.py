"""Shared Hypothesis strategies of the property tests for values, units and
dates (``tests/test_chaos_*.py``).

The time zones are chosen for their clock changes: daylight saving time at
2:00 or 3:00 (Europe), at midnight (America/Santiago, America/Havana,
Africa/Cairo, Asia/Tehran until 2022), by 30 minutes (Australia/Lord_Howe),
a whole skipped day (Pacific/Apia, 30 December 2011), odd offsets
(Asia/Kathmandu, Pacific/Chatham) and none at all (UTC).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

from hypothesis import strategies as st

TIME_ZONE_NAMES = (
    "Europe/Berlin",
    "Europe/London",
    "Europe/Helsinki",
    "Europe/Lisbon",
    "America/New_York",
    "America/Santiago",
    "America/Havana",
    "America/Sao_Paulo",
    "Africa/Cairo",
    "Asia/Tehran",
    "Australia/Lord_Howe",
    "Pacific/Apia",
    "Asia/Kathmandu",
    "Pacific/Chatham",
    "UTC",
)

time_zones = st.sampled_from(TIME_ZONE_NAMES).map(ZoneInfo)

# Days around the clock changes, the leap days and the turns of month and
# year are drawn more often than others.
_SPECIAL_DAYS = (
    date(2000, 1, 1),
    date(2011, 12, 29),
    date(2011, 12, 30),
    date(2011, 12, 31),
    date(2024, 2, 28),
    date(2024, 2, 29),
    date(2024, 3, 1),
    date(2026, 3, 28),
    date(2026, 3, 29),
    date(2026, 3, 30),
    date(2026, 9, 5),
    date(2026, 9, 6),
    date(2026, 10, 25),
    date(2026, 11, 1),
    date(2026, 12, 31),
    date(2027, 1, 1),
    date(2028, 2, 29),
    date(2099, 12, 31),
    date(2100, 2, 28),
    date(2100, 3, 1),
    date(2100, 12, 31),
)


def days(first: date = date(2000, 1, 1), last: date = date(2100, 12, 31)):
    """A day from ``first`` to ``last``, special days preferred."""
    special = [day for day in _SPECIAL_DAYS if first <= day <= last]
    plain = st.dates(min_value=first, max_value=last)
    return st.one_of(st.sampled_from(special), plain) if special else plain


@st.composite
def day_spans(
    draw: st.DrawFn,
    first: date = date(2000, 1, 1),
    last: date = date(2100, 12, 31),
    longest: int = 400,
) -> tuple[date, date]:
    """An inclusive span of whole days (first and last day) within bounds."""
    start = draw(days(first, last))
    length = draw(st.integers(min_value=0, max_value=longest))
    end = min(start + timedelta(days=length), last)
    return start, end


def quarter_hours():
    """A clock time on the quarter-hour grid."""
    return st.integers(min_value=0, max_value=95).map(
        lambda index: time(index // 4, index % 4 * 15)
    )


def wall_time_kind(value: datetime, zone: tzinfo) -> str:
    """``"unique"``, ``"nonexistent"`` or ``"ambiguous"`` for a local
    wall time in ``zone``."""
    naive = value.replace(tzinfo=None)
    instants = set()
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold)
        if candidate.astimezone(zone).replace(tzinfo=None) == naive:
            instants.add(candidate.timestamp())
    if not instants:
        return "nonexistent"
    return "ambiguous" if len(instants) > 1 else "unique"


# Any JSON value, with numbers and texts a gateway might send in a wrong
# place: huge and non-finite numbers, dates at the edges of the calendar and
# of the time zones.
EDGE_TEXTS = (
    "",
    " ",
    "2026-01-01",
    "2028-02-29",
    "2026-02-29",
    "0001-01-01",
    "9999-12-31",
    "2100-12-31",
    "1999-12-31",
    "2026-03-29T02:30:00",
    "2026-10-25T02:30:00",
    "2026-01-01T24:00:00",
    "2100-12-31T24:00:00",
    "9999-12-31T24:00:00",
    "9999-12-31T23:59:59-14:00",
    "0001-01-01T00:00:00+14:00",
    "2026-01-01T00:00:00Z",
    "2026-01-01/2026-01-31",
    "2009-01-01/2009-01-01",
    "9999-12-31/9999-12-31",
    "NaN",
    "-inf",
    "3276.7",
    "°C",
    "Celsius",
)

json_scalars = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(10**20), max_value=10**20),
    st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=24),
    st.sampled_from(EDGE_TEXTS),
)


def json_values(keys=None, max_leaves: int = 12):
    """Nested JSON (lists and objects) with the scalars above; ``keys``
    draws the keys of an object (any short text without it)."""
    if keys is None:
        keys = st.text(max_size=12)
    return st.recursive(
        json_scalars,
        lambda children: st.one_of(
            st.lists(children, max_size=4),
            st.dictionaries(keys, children, max_size=6),
        ),
        max_leaves=max_leaves,
    )
