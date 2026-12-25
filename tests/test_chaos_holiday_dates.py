"""Property tests of the holiday dates: PointT holiday lists, iCom slots,
the holidays of a CAN bus and the events of a room controller.

The invariants: reading never fails on a gateway's value; whole days keep
their first and last day from the dialog through the stored value back to
the dialog and the calendar (the last day inclusive where it is stored, the
end exclusive in Home Assistant); a time keeps its wall clock across clock
changes or is refused as nonexistent or ambiguous; what is written is read
back the same.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.calendar.const import (
    EVENT_END,
    EVENT_START,
    EVENT_SUMMARY,
)
from homeassistant.exceptions import HomeAssistantError
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import can_holiday, rrc_events
from custom_components.bosch_buderus_heating.calendar import (
    BoschBuderusHolidayCalendar,
)
from custom_components.bosch_buderus_heating.config_flow import (
    _holiday_date_suggestions,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.holiday_writes import (
    HolidayDateRangeError,
    HolidayFirstDayError,
    HolidayTimeError,
    HolidayTimeRangeError,
    create_holiday_values,
    update_holiday_values,
)
from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_CONFIGURATION_PATH,
    HOLIDAY_LIST_PATH,
    HolidayNameCodec,
    HolidayWriteConfiguration,
    gateway_today,
    parse_holiday_state,
)
from custom_components.bosch_buderus_heating.legacy_holiday_writes import (
    ICOM_FIRST_DATE,
    IcomHolidayWriteService,
)
from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
    icom_dates,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.rrc_event_calendar import (
    RrcEventCalendar,
    _dates,
)
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests.helpers.chaos_parsers import (
    day_spans,
    days,
    json_values,
    quarter_hours,
    time_zones,
    wall_time_kind,
)
from tests.helpers.options_menu import outcome as flow_outcome
from tests.test_calendar import _coordinator, _writable_holiday_resources
from tests.test_config_flow import (
    _configure_options,
    _entry_with_writable_holiday,
    _new_holiday_input,
    _open_new_holiday,
)

pytestmark = pytest.mark.chaos

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ICOM_SLOT = "/system/holidayModes/hm1"

_ROW_KEYS = st.sampled_from(
    (
        "id",
        "startDate",
        "endDate",
        "start",
        "end",
        "startDateTime",
        "endDateTime",
        "from",
        "until",
        "validTo",
        "startTime",
        "endTime",
        "name",
        "timeZone",
        "utcOffset",
        "assignedTo",
        "heatingMode",
        "dhwMode",
        "fixTemperature",
        "nameConfig",
    )
)
_DATE_PART_KEYS = st.sampled_from(("year", "month", "day", "hour", "minute", "second"))
_ROWS = st.lists(
    st.dictionaries(_ROW_KEYS, json_values(keys=_DATE_PART_KEYS), max_size=8),
    max_size=4,
)


def _configuration(mode: str, source_path: str = "/holidayMode"):
    return HolidayWriteConfiguration(
        date_time_mode=mode,
        assigned_to=("hc1", "dhw1"),
        heating_mode="ECO",
        dhw_mode="OFF",
        ventilation_mode=None,
        thermal_disinfection=None,
        fix_temperature=17.0,
        name_codec=HolidayNameCodec("BASE64", "UTF8", 32)
        if source_path == "/holidayMode"
        else None,
        heating_modes=("OFF", "ECO"),
        dhw_modes=("OFF", "LOW"),
        ventilation_modes=(),
        thermal_disinfection_modes=(),
        fix_temperature_min=10.0,
        fix_temperature_max=25.0,
        source_path=source_path,
    )


def _state(rows, zone):
    resource = Resource(HOLIDAY_LIST_PATH, value=rows, has_value=True)
    return parse_holiday_state(
        {HOLIDAY_LIST_PATH: resource}, fallback_timezone=zone, now=NOW
    )


def _stored(values, holiday_id: int = 3) -> list[dict]:
    return [{"id": holiday_id, **values.as_payload()}]


def _text(value: str, *, writable: bool = True) -> Resource:
    return Resource(
        "/x",
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=writable),
    )


def _last_instant(moment: datetime) -> datetime:
    return moment - timedelta(microseconds=1)


# --- PointT holiday lists: reading -----------------------------------------


@example(rows=[{"id": 1, "startDate": "2026-01-01", "endDate": "9999-12-31"}], zone=UTC)
@example(
    rows=[{"id": 1, "start": "2026-01-01T00:00:00", "end": "9999-12-31T24:00:00"}],
    zone=UTC,
)
@example(
    rows=[
        {
            "id": 1,
            "start": {"year": 2026, "month": 1, "day": 1},
            "end": {"year": 10**30, "month": 1, "day": 1},
        }
    ],
    zone=UTC,
)
@example(
    rows=[
        {
            "id": 1,
            "start": {"year": 2026, "month": 1, "day": 1},
            "end": {"year": 2026, "month": 1, "day": 2, "hour": 10**30},
        }
    ],
    zone=UTC,
)
@given(rows=_ROWS, zone=time_zones)
def test_any_holiday_rows_give_a_holiday_state_without_error(rows, zone) -> None:
    state = _state(rows, zone)
    for period in state.periods:
        assert period.start < period.end
        assert 2000 <= period.start.year <= 2100
        assert 2000 <= _last_instant(period.end).year <= 2100


def test_an_open_end_date_leaves_the_other_holidays_readable() -> None:
    """A row the calendar cannot hold (the year 9999 as an open end, a
    year or an hour beyond any calendar) counts as unreadable; the other
    holidays of the list stay."""
    valid = {"id": 2, "startDate": "2030-08-01", "endDate": "2030-08-03"}
    for broken in (
        {"id": 1, "startDate": "2030-01-01", "endDate": "9999-12-31"},
        {"id": 1, "start": "2030-01-01T00:00:00", "end": "9999-12-31T24:00:00"},
        {
            "id": 1,
            "start": {"year": 2030, "month": 1, "day": 1},
            "end": {"year": 10**30, "month": 1, "day": 1},
        },
        {
            "id": 1,
            "start": {"year": 2030, "month": 1, "day": 1},
            "end": {"year": 2030, "month": 1, "day": 2, "hour": 10**30},
        },
    ):
        state = _state([broken, valid], UTC)
        assert [period.identifier for period in state.periods] == ["2"]
        assert state.invalid_period_count == 1


# --- PointT holiday lists: whole days --------------------------------------


@example(span=(date(2100, 12, 20), date(2100, 12, 31)), zone=UTC)
@example(span=(date(2000, 1, 1), date(2000, 1, 1)), zone=UTC)
@example(
    span=(date(2026, 9, 6), date(2026, 9, 6)),
    zone=ZoneInfo("America/Santiago"),
)
@given(span=day_spans(), zone=time_zones)
def test_whole_days_keep_first_and_last_day_from_dialog_to_store_and_back(
    span, zone
) -> None:
    first, last = span
    configuration = _configuration("date")
    # The dialog takes the last day; Home Assistant ends after it.
    values = create_holiday_values(
        first, last + timedelta(days=1), "Trip", configuration, zone
    )
    assert (values.start_date, values.end_date) == (
        first.isoformat(),
        last.isoformat(),
    )
    (period,) = _state(_stored(values), zone).periods
    assert period.all_day
    assert period.start.date() == first
    assert period.end.date() == last + timedelta(days=1)
    assert period.write_values == values
    suggestions = _holiday_date_suggestions(
        SimpleNamespace(period=period, configuration=configuration)
    )
    assert suggestions == {
        "holiday_start": first.isoformat(),
        "holiday_end": last.isoformat(),
    }
    # Saved again as shown, the holiday is stored unchanged.
    again = update_holiday_values(
        period,
        date.fromisoformat(suggestions["holiday_start"]),
        date.fromisoformat(suggestions["holiday_end"]) + timedelta(days=1),
        "Trip",
        configuration,
        zone,
        change_name=False,
    )
    assert again == values


@given(first=days(), back=st.integers(min_value=1, max_value=400), zone=time_zones)
def test_whole_days_with_the_end_before_the_start_are_refused(
    first, back, zone
) -> None:
    last = first - timedelta(days=back)
    with pytest.raises(HolidayTimeRangeError):
        create_holiday_values(
            first, last + timedelta(days=1), "Trip", _configuration("date"), zone
        )


@pytest.mark.parametrize("mode", ["date", "dateTime"])
@pytest.mark.parametrize(
    ("first", "after"),
    [
        (date(1999, 12, 30), date(2000, 1, 2)),
        (date(2100, 12, 30), date(2101, 1, 3)),
        (date(2150, 1, 1), date(2150, 1, 8)),
        (date(1, 1, 1), date(1, 1, 2)),
        (date(9999, 12, 30), date(9999, 12, 31)),
    ],
)
@pytest.mark.parametrize("source_path", ["/holidayMode", ICOM_SLOT])
def test_holiday_dates_the_list_cannot_hold_are_refused_before_sending(
    mode, first, after, source_path
) -> None:
    """Days before 2000 or after 2100 are refused with their own message:
    such a holiday would never be read back."""
    if source_path == ICOM_SLOT and mode == "dateTime":
        return
    with pytest.raises(HolidayDateRangeError) as raised:
        create_holiday_values(
            first, after, "Trip", _configuration(mode, source_path), UTC
        )
    assert raised.value.translation_key == "holiday_dates_out_of_range"


# --- PointT holiday lists: times -------------------------------------------


@example(
    day=date(2026, 3, 29),
    start_clock=time(2, 30),
    hours=4,
    zone=ZoneInfo("Europe/Berlin"),
)
@example(
    day=date(2026, 10, 25),
    start_clock=time(2, 30),
    hours=4,
    zone=ZoneInfo("Europe/Berlin"),
)
@given(
    day=days(),
    start_clock=quarter_hours(),
    hours=st.integers(min_value=1, max_value=24 * 30),
    zone=time_zones,
)
def test_holiday_times_keep_their_wall_clock_or_are_refused(
    day, start_clock, hours, zone
) -> None:
    start = datetime.combine(day, start_clock)
    end = start + timedelta(hours=hours)
    configuration = _configuration("dateTime")
    kinds = {wall_time_kind(start, zone), wall_time_kind(end, zone)}
    if kinds != {"unique"}:
        with pytest.raises(HolidayTimeError) as raised:
            create_holiday_values(start, end, "Trip", configuration, zone)
        assert raised.value.translation_key in {
            "holiday_time_nonexistent",
            "holiday_time_ambiguous",
        }
        return
    if end.year > 2100:
        with pytest.raises(HolidayDateRangeError):
            create_holiday_values(start, end, "Trip", configuration, zone)
        return
    values = create_holiday_values(start, end, "Trip", configuration, zone)
    assert values.start_date == start.isoformat(timespec="seconds")
    assert values.end_date == end.isoformat(timespec="seconds")
    (period,) = _state(_stored(values), zone).periods
    assert period.start.replace(tzinfo=None) == start
    assert period.end.replace(tzinfo=None) == end
    # The same instants, whatever zone the calendar hands them in.
    aware = create_holiday_values(
        start.replace(tzinfo=zone).astimezone(UTC),
        end.replace(tzinfo=zone).astimezone(UTC),
        "Trip",
        configuration,
        zone,
    )
    assert aware == values
    suggestions = _holiday_date_suggestions(
        SimpleNamespace(period=period, configuration=configuration)
    )
    assert suggestions == {
        "holiday_start": start.isoformat(timespec="minutes"),
        "holiday_end": end.isoformat(timespec="minutes"),
    }


@given(day=days(), zone=time_zones)
def test_midnight_to_midnight_in_time_mode_is_a_whole_day(day, zone) -> None:
    start = datetime.combine(day, time())
    end = start + timedelta(days=1)
    if {wall_time_kind(start, zone), wall_time_kind(end, zone)} != {"unique"}:
        return
    if end.year > 2100:
        return
    values = create_holiday_values(start, end, "Trip", _configuration("dateTime"), zone)
    (period,) = _state(_stored(values), zone).periods
    assert period.all_day
    assert (period.start.date(), period.end.date()) == (day, day + timedelta(days=1))


# --- iCom holiday slots -----------------------------------------------------


@example(span=(date(2100, 12, 31), date(2100, 12, 31)))
@example(span=(date(2016, 1, 1), date(2016, 1, 1)))
@given(span=day_spans())
def test_icom_slot_keeps_first_and_last_day_from_dialog_to_slot_and_back(
    span,
) -> None:
    first, last = span
    configuration = _configuration("date", ICOM_SLOT)
    stored = f"{first.isoformat()}/{last.isoformat()}"
    if stored in ICOM_EMPTY_PERIODS:
        # The values that mark an unused slot cannot hold a holiday.
        with pytest.raises(WriteValidationError):
            IcomHolidayWriteService._validate_dates(
                create_holiday_values(
                    first, last + timedelta(days=1), "", configuration, UTC
                )
            )
        return
    values = create_holiday_values(
        first, last + timedelta(days=1), "", configuration, UTC
    )
    # N-08: read from 2000 on, written from 2009 on, like the app.
    assert icom_dates(_text(stored)) == (first, last)
    if first < ICOM_FIRST_DATE:
        with pytest.raises(HolidayFirstDayError):
            IcomHolidayWriteService._validate_dates(values)
        return
    IcomHolidayWriteService._validate_dates(values)
    assert f"{values.start_date}/{values.end_date}" == stored


@given(
    text=st.one_of(st.text(max_size=24), st.sampled_from(sorted(ICOM_EMPTY_PERIODS)))
)
def test_icom_dates_read_only_what_a_write_would_take(text) -> None:
    read = icom_dates(_text(text))
    if read is None:
        return
    first, last = read
    assert first <= last
    assert text == f"{first.isoformat()}/{last.isoformat()}"


# --- the holiday of a heating circuit on a CAN bus --------------------------


@given(span=day_spans(first=date(2005, 1, 1)))
def test_can_bus_period_is_read_as_written(span) -> None:
    first, last = span
    text = can_holiday.period_text(first, last)
    if first < can_holiday.FIRST_DAY or text is None:
        assert first < can_holiday.FIRST_DAY or f"{first}/{last}" in ICOM_EMPTY_PERIODS
        return
    assert icom_dates(_text(text)) == (first, last)


@given(
    span=day_spans(first=date(2012, 1, 1), longest=40),
    offset=st.integers(min_value=-3 * 24 * 60, max_value=45 * 24 * 60),
    zone=time_zones,
)
def test_can_bus_holiday_applies_on_its_days_in_the_local_calendar(
    span, offset, zone
) -> None:
    first, last = span
    text = can_holiday.period_text(first, last)
    if text is None:
        return
    resources = {
        "/heatingCircuits/hc1/holidayMode/startStop": _text(text),
        "/heatingCircuits/hc1/holidayMode/activated": _text("ON"),
    }
    start_of_first = datetime.combine(first, time(), zone)
    now = (start_of_first.astimezone(UTC) + timedelta(minutes=offset)).astimezone(zone)
    result = can_holiday.circuit_holiday(resources, "hc1", zone, now)
    assert result is not None
    active, start, end = result
    assert start is not None and end is not None and start < end
    assert start.date() == first
    today = now.date()
    if first == last:
        # One day applies for that whole day, however long it is.
        assert active is (today == first)
    else:
        # From the start of the first day to the start of the last one.
        assert active is (first <= today < last)


@given(
    moment=st.datetimes(
        min_value=datetime(2000, 1, 2),
        max_value=datetime(2100, 12, 30),
        timezones=st.just(UTC),
    ),
    deviation=st.one_of(st.none(), st.integers(min_value=-86_400, max_value=86_400)),
    zone=time_zones,
)
def test_gateway_today_is_the_local_day_of_the_gateway_clock(
    moment, deviation, zone
) -> None:
    today = gateway_today(moment, deviation, zone)
    assert today == (moment + timedelta(seconds=deviation or 0)).astimezone(zone).date()


# --- events of a room controller --------------------------------------------


@given(
    span=day_spans(first=rrc_events.FIRST_DAY, last=rrc_events.LAST_DAY),
    zone=time_zones,
)
def test_room_controller_event_keeps_its_days_from_calendar_to_list_and_back(
    span, zone
) -> None:
    first, last = span
    after = last + timedelta(days=1)
    assert _dates(first, after, zone) == (first, last)
    start = datetime.combine(first, time())
    end = datetime.combine(after, time())
    if {wall_time_kind(start, zone), wall_time_kind(end, zone)} == {"unique"}:
        # Midnight in the controller's zone, handed over in UTC.
        assert _dates(
            start.replace(tzinfo=zone).astimezone(UTC),
            end.replace(tzinfo=zone).astimezone(UTC),
            zone,
        ) == (first, last)
    rrc_events.check_dates(first, last, first)
    fields = rrc_events.EventFields(rrc_events.encode_name("Trip"), first, last, "away")
    (wire,) = fields.wire()
    event = rrc_events.parse_entry({"id": 4, **wire}, "/events/list1")
    assert event is not None and event.fields == fields
    begin, finish = RrcEventCalendar._bounds(event, zone)
    assert (begin.date(), finish.date()) == (first, after)
    assert begin < finish


@given(
    first=days(rrc_events.FIRST_DAY, rrc_events.LAST_DAY),
    clock=quarter_hours(),
    zone=time_zones,
)
def test_room_controller_event_times_other_than_midnight_are_refused(
    first, clock, zone
) -> None:
    start = datetime.combine(first, clock)
    end = start + timedelta(days=1)
    if clock == time():
        return
    with pytest.raises(ContractRejected):
        _dates(start, end, zone)


@given(name=st.text(min_size=1, max_size=40))
def test_room_controller_event_names_are_read_back_as_written(name) -> None:
    try:
        text = rrc_events.name_text(name)
    except ContractRejected:
        return
    assert 1 <= len(text.encode()) <= rrc_events.MAX_NAME_BYTES
    wire = rrc_events.wire_name(text)
    assert (
        rrc_events.display_name(
            rrc_events.EventFields(wire, date(2030, 1, 1), date(2030, 1, 1), "away")
        )
        == text
    )


@given(text=st.text(max_size=40), limit=st.integers(min_value=1, max_value=40))
def test_shortened_names_fit_and_are_a_prefix(text, limit) -> None:
    short = rrc_events.shorten_utf8(text, limit)
    assert len(short.encode()) <= limit
    assert text.startswith(short)


# --- the calendar refuses dates the list cannot hold ------------------------


@pytest.mark.parametrize("operation", ["create", "update"])
async def test_calendar_refuses_a_holiday_after_2100_without_writing(
    hass, operation
) -> None:
    coordinator = _coordinator(hass, _writable_holiday_resources())
    coordinator.async_create_holiday = AsyncMock()
    coordinator.async_update_holiday = AsyncMock()
    entity = BoschBuderusHolidayCalendar(coordinator)
    event = {
        EVENT_START: datetime(2101, 3, 2, 8),
        EVENT_END: datetime(2101, 3, 9, 8),
        EVENT_SUMMARY: "Trip",
    }
    with pytest.raises(HomeAssistantError) as caught:
        if operation == "create":
            await entity.async_create_event(**event)
        else:
            (period,) = entity._state.periods
            await entity.async_update_event(entity._uid_for_period(period), event)
    assert caught.value.translation_domain == DOMAIN
    assert caught.value.translation_key == "holiday_dates_out_of_range"
    coordinator.async_create_holiday.assert_not_awaited()
    coordinator.async_update_holiday.assert_not_awaited()


_ANY_MOMENT = st.one_of(
    st.dates(),
    st.datetimes(),
    st.datetimes(timezones=time_zones),
    st.sampled_from(
        (
            date.min,
            date.max,
            datetime.min,
            datetime.max,
            datetime.max.replace(tzinfo=UTC),
            datetime.min.replace(tzinfo=UTC),
        )
    ),
)


@example(
    start=datetime(9999, 12, 31, 23),
    end=datetime.max,
    mode="dateTime",
    zone=ZoneInfo("America/New_York"),
)
@example(start=date(9999, 12, 30), end=date.max, mode="date", zone=UTC)
@given(
    start=_ANY_MOMENT,
    end=_ANY_MOMENT,
    mode=st.sampled_from(("date", "dateTime")),
    zone=time_zones,
)
def test_any_calendar_input_is_taken_or_refused_with_a_message(
    start, end, mode, zone
) -> None:
    try:
        values = create_holiday_values(start, end, "Trip", _configuration(mode), zone)
    except WriteValidationError:
        return
    (period,) = _state(_stored(values), zone).periods
    assert period.write_values == values


async def test_dialog_refuses_whole_days_beyond_2100_without_sending(
    hass, enable_custom_integrations
) -> None:
    entry, coordinator = _entry_with_writable_holiday(hass)
    coordinator.async_create_holiday = AsyncMock()
    config = coordinator.data[HOLIDAY_CONFIGURATION_PATH].resource.value["values"]
    config["date"]["allowedValues"] = ["date"]
    result = await _open_new_holiday(hass, entry)
    for start, end in (
        ("2101-08-01", "2101-08-03"),
        ("2100-12-30", "9999-12-31"),
        ("1999-12-30", "2000-01-02"),
    ):
        values = _new_holiday_input(
            result,
            holiday_start=start,
            holiday_end=end,
            holiday_fix_temperature=19.0,
        )
        result = await _configure_options(hass, result["flow_id"], values)
        assert result["errors"] == {"base": "holiday_dates_out_of_range"}
    coordinator.async_create_holiday.assert_not_awaited()
    values.update(holiday_start="2100-12-30", holiday_end="2100-12-31")
    result = await _configure_options(hass, result["flow_id"], values)
    assert await flow_outcome(hass, result) == "holiday_created"
    written = coordinator.async_create_holiday.await_args.args[0]
    assert (written.start_date, written.end_date) == ("2100-12-30", "2100-12-31")


async def test_dialog_refuses_a_time_with_an_offset_beyond_the_calendar(
    hass, enable_custom_integrations
) -> None:
    entry, coordinator = _entry_with_writable_holiday(hass)
    coordinator.async_create_holiday = AsyncMock()
    result = await _open_new_holiday(hass, entry)
    values = _new_holiday_input(
        result,
        holiday_start="9999-12-31T08:00-05:00",
        holiday_end="9999-12-31T23:45-12:00",
    )
    result = await _configure_options(hass, result["flow_id"], values)
    assert result["errors"] == {"base": "invalid_holiday_details"}
    coordinator.async_create_holiday.assert_not_awaited()
