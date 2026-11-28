"""Property tests of the calendar arithmetic of recordings and histories:
months, the length of local days, the placing of hours across clock changes
and the days of a history.

The invariants: an hour is placed on the local day it belongs to, also on
the days of a clock change (23 or 25 hours); month arithmetic is exact and
reversible; a period never starts after it ends.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.bacon.history import day_of
from custom_components.bosch_buderus_heating.gateway_clock import (
    clock_text,
    deviation_seconds,
    difference_seconds,
    parse_clock,
    plain_clock,
)
from custom_components.bosch_buderus_heating.local_api.models import (
    Recording,
    RecordingGroup,
    RecordingSample,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.recordings.parse import (
    add_months,
    day_hours,
    local_midnight,
    month_start,
    parse_cloud,
    parse_local,
)
from custom_components.bosch_buderus_heating.recordings.periods import (
    Period,
    bounds,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    SERIES,
    Quantity,
)
from custom_components.bosch_buderus_heating.wallbox_charge_log_action import (
    months_before,
)
from tests.helpers.chaos_parsers import EDGE_TEXTS, days, time_zones

pytestmark = pytest.mark.chaos

ENERGY = next(
    series
    for series in SERIES
    if series.quantity is Quantity.ENERGY
    and not series.minute_sums
    and not series.cloud_only
)
# The recordings start in 2010 (EARLIEST); days from then on.
RECORDED_DAYS = days(date(2010, 1, 1), date(2100, 12, 30))
# Zones whose clock changes by a whole hour (the hours of a day are whole).
WHOLE_HOUR_ZONES = st.sampled_from(
    (
        "Europe/Berlin",
        "Europe/London",
        "Europe/Helsinki",
        "America/New_York",
        "America/Santiago",
        "America/Havana",
        "Africa/Cairo",
        "Asia/Tehran",
        "Asia/Kathmandu",
        "UTC",
    )
).map(ZoneInfo)


@given(
    day=st.dates(min_value=date(100, 1, 1), max_value=date(9900, 12, 31)),
    first=st.integers(min_value=-240, max_value=240),
    second=st.integers(min_value=-240, max_value=240),
)
def test_month_arithmetic_is_exact_and_reversible(day, first, second) -> None:
    month = add_months(day, first)
    assert month.day == 1
    assert add_months(month, second) == add_months(day, first + second)
    assert add_months(month, -first) == month_start(day)
    assert (month.year - day.year) * 12 + month.month - day.month == first


@given(
    day=st.dates(min_value=date(2, 1, 1), max_value=date(9999, 12, 31)),
    months=st.integers(min_value=0, max_value=12),
)
def test_months_before_keep_the_day_or_take_the_last_of_a_shorter_month(
    day, months
) -> None:
    earlier = months_before(day, months)
    assert earlier <= day
    assert (day.year - earlier.year) * 12 + day.month - earlier.month == months
    following = add_months(earlier, 1)
    assert earlier.day == min(day.day, (following - timedelta(days=1)).day)


@given(today=st.dates(min_value=date(2, 1, 1), max_value=date(9998, 12, 31)))
def test_every_period_starts_before_it_ends(today) -> None:
    for period in Period:
        first, after = bounds(period, today)
        assert first < after
        if period in (Period.CURRENT_MONTH, Period.CURRENT_YEAR):
            assert first <= today < after
        else:
            assert after <= today + timedelta(days=1) and after <= add_months(today, 1)


@example(day=date(2026, 3, 29), zone=ZoneInfo("Europe/Berlin"))
@example(day=date(2026, 10, 25), zone=ZoneInfo("Europe/Berlin"))
@example(day=date(2026, 9, 6), zone=ZoneInfo("America/Santiago"))
@given(day=RECORDED_DAYS, zone=WHOLE_HOUR_ZONES)
def test_the_hours_of_a_cloud_day_are_placed_on_that_day(day, zone) -> None:
    hours = day_hours(day, zone)
    assert hours in (23, 24, 25)
    payload = {
        "type": "yRecording",
        "unitOfMeasure": "kWh",
        "recording": [{"y": 1.0, "c": 1} for _ in range(hours)],
    }
    parsed = parse_cloud(payload, ENERGY, day.isoformat(), zone)
    assert parsed is not None
    assert not parsed.unplaced_days
    assert [sample.day for sample in parsed.samples] == [day] * hours
    starts = [sample.hour for sample in parsed.samples]
    assert None not in starts
    assert starts == sorted(set(starts))
    for start in starts:
        assert datetime.fromtimestamp(start, UTC).astimezone(zone).date() == day
    end = int(local_midnight(day + timedelta(days=1), zone).timestamp())
    assert starts[-1] + 3600 == end
    # Counted on the clock instead (24 values on a day of 23 or 25 hours):
    # the day is kept as a day, its hours are not placed.
    if hours != 24:
        clock = {**payload, "recording": [{"y": 1.0, "c": 1}] * 24}
        parsed = parse_cloud(clock, ENERGY, day.isoformat(), zone)
        assert parsed is not None and day in parsed.unplaced_days
        assert all(sample.hour is None for sample in parsed.samples)


def _fixed(moment: datetime) -> datetime:
    """The instant with the fixed UTC offset it has in its zone (a wall time
    that does not exist moves on to the instant it stands for)."""
    real = moment.astimezone(UTC).astimezone(moment.tzinfo)
    return real.astimezone(timezone(real.utcoffset()))


@example(day=date(2026, 3, 29), zone=ZoneInfo("Europe/Berlin"), by_clock=False)
@example(day=date(2026, 10, 25), zone=ZoneInfo("Europe/Berlin"), by_clock=True)
@given(day=RECORDED_DAYS, zone=WHOLE_HOUR_ZONES, by_clock=st.booleans())
def test_the_hours_of_a_local_day_are_placed_on_that_day(day, zone, by_clock) -> None:
    """A group from local midnight to the last hour of the day, with the
    plant's offsets at both ends, as the local data port answers it."""
    # The answer carries fixed offsets ("+01:00"), as the decoder reads them.
    first = _fixed(local_midnight(day, zone))
    last = _fixed(datetime.combine(day, time(23), zone))
    elapsed = round((last - first).total_seconds() / 3600) + 1
    count = 24 if by_clock else elapsed
    group = RecordingGroup(
        "PT1H",
        first,
        last,
        tuple(RecordingSample(1.0, 1) for _ in range(count)),
    )
    recording = Recording(
        ResourceReference("/x", "/x"), "yRecordingExtended", "kWh", (group,), ()
    )
    parsed = parse_local(recording, ENERGY, zone)
    assert parsed is not None
    if first.time() != time() or last.time() != time(23):
        # Midnight or 23:00 does not exist that day: the plant's day has
        # another first or last hour; such a group is not this form.
        return
    assert {sample.day for sample in parsed.samples} <= {day}
    placed = [sample.hour for sample in parsed.samples if sample.hour is not None]
    for start in placed:
        assert datetime.fromtimestamp(start, UTC).astimezone(zone).date() == day
    if count == elapsed:
        assert len(placed) == elapsed
        assert day in parsed.complete_days
    else:
        assert not placed and day in parsed.unplaced_days


@given(
    day=st.dates(min_value=date(1970, 1, 2), max_value=date(2099, 12, 30)),
    offset=st.integers(min_value=-719, max_value=719),
)
def test_a_history_record_at_local_or_utc_midnight_belongs_to_that_day(
    day, offset
) -> None:
    utc_midnight = datetime.combine(day, time(), UTC).timestamp()
    assert day_of(utc_midnight, offset) == day
    assert day_of(utc_midnight - offset * 60, offset) == day
    # An hour of summer time later or earlier stays on the same day.
    assert day_of(utc_midnight - offset * 60 + 3600, offset) == day
    assert day_of(utc_midnight - offset * 60 - 3600, offset) == day


@example(
    at=datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
    seconds=-17,
    zone=ZoneInfo("Europe/Berlin"),
)
@given(
    # The gateway's clock has whole seconds; so has this one.
    at=st.datetimes(
        min_value=datetime(2001, 1, 2),
        max_value=datetime(2099, 12, 30),
        timezones=st.just(UTC),
    ).map(lambda moment: moment.replace(microsecond=0)),
    seconds=st.integers(min_value=-1799, max_value=1799),
    zone=time_zones,
)
def test_a_gateway_clock_in_the_set_form_gives_its_deviation_exactly(
    at, seconds, zone
) -> None:
    """Also in the hour that comes twice when summer time ends: the reading
    closer to the time of Home Assistant counts."""
    text = clock_text(at + timedelta(seconds=seconds), zone)
    assert plain_clock(text)
    assert difference_seconds(text, at, zone) == seconds
    assert deviation_seconds(text, at, zone) == seconds
    reported = parse_clock(text, zone)
    assert reported is not None and reported.tzinfo is zone


@given(
    value=st.one_of(st.text(max_size=40), st.sampled_from(EDGE_TEXTS)),
    at=st.datetimes(timezones=time_zones),
    zone=time_zones,
)
def test_any_gateway_clock_text_gives_a_deviation_or_none(value, at, zone) -> None:
    deviation = deviation_seconds(value, at, zone)
    assert deviation is None or abs(deviation) <= 366 * 86400
    difference_seconds(value, at, zone)
