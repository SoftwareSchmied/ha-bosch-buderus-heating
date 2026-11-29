"""Tests for tolerant PointT holiday resource handling."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_ACTIVATED_PATH,
    HOLIDAY_ACTIVE_MODES_PATH,
    HOLIDAY_CONFIGURATION_PATH,
    HOLIDAY_LIST_PATH,
    HolidayNameCodec,
    circuit_holiday_state,
    encode_holiday_name,
    holiday_capacity,
    holiday_circuits,
    holiday_period_id,
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)


def test_multiple_periods_and_gateway_timezone_are_normalized() -> None:
    resources = {
        "/gateway/tzInfo/timeZone": Resource(
            path="/gateway/tzInfo/timeZone",
            value="Europe/Berlin",
            has_value=True,
        ),
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH,
            value={
                "holidays": [
                    {
                        "id": "one",
                        "name": "Summer trip",
                        "startDate": "2026-07-01",
                        "endDate": "2026-07-12",
                    },
                    {
                        "holidayId": "two",
                        "startDateTime": "2026-12-20T08:00:00+01:00",
                        "endDateTime": "2027-01-03T18:00:00+01:00",
                    },
                ]
            },
            has_value=True,
        ),
        HOLIDAY_ACTIVE_MODES_PATH: Resource(path=HOLIDAY_ACTIVE_MODES_PATH),
    }

    state = parse_holiday_state(
        resources,
        fallback_timezone=UTC,
        timezones={"Europe/Berlin": ZoneInfo("Europe/Berlin")},
    )

    assert state.timezone_source == "gateway"
    assert len(state.periods) == 2
    assert state.periods[0].start.isoformat() == "2026-07-01T00:00:00+02:00"
    assert state.periods[0].end.isoformat() == "2026-07-13T00:00:00+02:00"
    assert state.periods[0].name == "Summer trip"
    assert state.periods[0].all_day
    assert state.active is False
    assert state.invalid_period_count == 0


def test_incomplete_periods_are_ignored_without_losing_valid_entries() -> None:
    resource = Resource(
        path=HOLIDAY_CONFIGURATION_PATH,
        values=(
            {"period": {"from": "2026-08-01", "until": "2026-08-03"}},
            {"start": "2026-08-04"},
            {"start": "not-a-date", "end": "2026-08-06"},
            {"start": "2026-08-08", "end": "2026-08-07"},
        ),
    )

    state = parse_holiday_state(
        {resource.path: resource},
        fallback_timezone=None,
    )

    assert len(state.periods) == 1
    assert state.invalid_period_count == 3
    assert state.timezone_source == "utc_fallback"
    assert state.active is False


def test_active_modes_is_authoritative_and_schedule_is_fallback() -> None:
    period = Resource(
        path=HOLIDAY_LIST_PATH,
        value={
            "start": "2026-08-20T00:00:00Z",
            "end": "2026-08-25T00:00:00Z",
        },
        has_value=True,
    )
    now = datetime(2026, 8, 22, 12, tzinfo=UTC)

    fallback = parse_holiday_state(
        {period.path: period}, fallback_timezone=UTC, now=now
    )
    inactive = parse_holiday_state(
        {
            period.path: period,
            HOLIDAY_ACTIVE_MODES_PATH: Resource(
                path=HOLIDAY_ACTIVE_MODES_PATH,
                value={"activeModes": []},
                has_value=True,
            ),
        },
        fallback_timezone=UTC,
        now=now,
    )
    active = parse_holiday_state(
        {
            HOLIDAY_ACTIVE_MODES_PATH: Resource(
                path=HOLIDAY_ACTIVE_MODES_PATH,
                values=({"mode": "eco"},),
            )
        },
        fallback_timezone=UTC,
        now=now,
    )
    named = parse_holiday_state(
        {
            HOLIDAY_ACTIVE_MODES_PATH: Resource(
                path=HOLIDAY_ACTIVE_MODES_PATH,
                values=("hm1",),
            )
        },
        fallback_timezone=UTC,
        now=now,
    )
    unknown_with_schedule = parse_holiday_state(
        {
            period.path: period,
            HOLIDAY_ACTIVE_MODES_PATH: Resource(
                path=HOLIDAY_ACTIVE_MODES_PATH,
                values=({"mode": "eco"},),
            ),
        },
        fallback_timezone=UTC,
        now=now,
    )
    activated_fallback = parse_holiday_state(
        {
            HOLIDAY_ACTIVATED_PATH: Resource(
                path=HOLIDAY_ACTIVATED_PATH,
                value="on",
                has_value=True,
            )
        },
        fallback_timezone=UTC,
        now=now,
    )

    assert fallback.active is True
    assert inactive.active is False
    # P08.5: an object without known keys is unknown, never on; the
    # holidays decide where they are known.
    assert active.active is None
    assert unknown_with_schedule.active is True
    assert named.active is True
    assert activated_fallback.active is True


def test_structured_dates_and_duplicates_are_supported() -> None:
    duplicate = {
        "identifier": "period-1",
        "start": {"year": 2026, "month": 9, "day": 1, "hour": 0},
        "end": {"year": 2026, "month": 9, "day": 4, "hour": 0},
    }
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        values=(duplicate, {"items": [duplicate]}),
    )

    state = parse_holiday_state({resource.path: resource}, fallback_timezone=UTC)

    assert len(state.periods) == 1
    assert state.periods[0].end.day == 4


def test_empty_supported_list_means_no_active_holiday() -> None:
    resource = Resource(path=HOLIDAY_LIST_PATH, value=[], has_value=True)

    state = parse_holiday_state({resource.path: resource})

    assert state.active is False


def test_epoch_values_period_timezone_and_safe_names_are_supported() -> None:
    start = datetime(2026, 10, 1, 12, tzinfo=UTC).timestamp()
    end = datetime(2026, 10, 2, 12, tzinfo=UTC).timestamp() * 1000
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        values=(
            {
                "startTime": start,
                "endTime": end,
                "timeZone": "Europe/Berlin",
                "title": "  Autumn   break  ",
            },
        ),
    )

    state = parse_holiday_state(
        {resource.path: resource},
        fallback_timezone=UTC,
        timezones={"Europe/Berlin": ZoneInfo("Europe/Berlin")},
    )

    assert state.has_supported_source
    assert state.periods[0].start.isoformat() == "2026-10-01T14:00:00+02:00"
    assert state.periods[0].end.isoformat() == "2026-10-02T14:00:00+02:00"
    assert state.periods[0].name == "Autumn break"
    assert not state.periods[0].all_day


def test_explicit_utc_offset_is_used_for_naive_period_values() -> None:
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value={
            "startDateTime": "2026-10-01T12:00:00",
            "endDateTime": "2026-10-02T12:00:00",
            "timeZoneOffset": "+0230",
        },
        has_value=True,
    )

    state = parse_holiday_state({resource.path: resource})

    assert state.periods[0].start.utcoffset().total_seconds() == 9000


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (True, True),
        (0, False),
        (1.0, True),
        ("inactive", False),
        ("active", True),
        # P08.5: only an entry hmN names an active holiday.
        ("eco", None),
        ("not-supported", None),
        ([], False),
        ([False, True], True),
        ({"enabled": False}, False),
        ({"modes": []}, False),
        ({"vendor": "value"}, None),
        (None, None),
        ("hm1", True),
        (" HM12 ", True),
        ("hm0", None),
        ("hm1234", None),
        ("", False),
        ([""], False),
        (["", "hm1"], True),
        (["foo", "hm3"], True),
        (["eco"], None),
        (["off"], False),
        ({"activeModes": ["hm2"]}, True),
    ],
)
def test_active_mode_payload_variants(payload, expected: bool | None) -> None:
    resource = Resource(
        path=HOLIDAY_ACTIVE_MODES_PATH,
        value=payload,
        has_value=True,
    )

    state = parse_holiday_state({resource.path: resource})

    assert state.active is expected


@pytest.mark.parametrize(
    ("entries", "running", "expected"),
    [
        (["hm2"], False, True),
        ([""], True, False),
        (["eco"], False, None),
        (["eco"], True, True),
    ],
)
def test_an_unknown_active_entry_falls_back_to_the_holidays(
    entries, running: bool, expected: bool | None
) -> None:
    """P08.5: without an entry hmN, a holiday running now decides; an
    explicit empty entry means none is active."""
    now = datetime(2026, 8, 22, 12, tzinfo=UTC)
    resources = {
        HOLIDAY_ACTIVE_MODES_PATH: Resource(
            path=HOLIDAY_ACTIVE_MODES_PATH,
            values=tuple(entries),
            has_values=True,
        )
    }
    if running:
        resources[HOLIDAY_LIST_PATH] = Resource(
            path=HOLIDAY_LIST_PATH,
            value=[{"id": 1, "startDate": "2026-08-20", "endDate": "2026-08-25"}],
            has_value=True,
        )
    state = parse_holiday_state(resources, fallback_timezone=UTC, now=now)
    assert state.active is expected


def test_other_holiday_flags_keep_their_reading() -> None:
    # Only activeModes lists holidays; activated and enabled stay as before.
    for path in (HOLIDAY_ACTIVATED_PATH, "/holidayMode/enabled"):
        resource = Resource(path=path, value="eco", has_value=True)
        assert parse_holiday_state({path: resource}).active is True


def _k40_holidays(*rows: dict, active: tuple | None = None) -> dict[str, Resource]:
    """A K40-shaped list, its configuration and optionally activeModes."""
    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH, value=list(rows), has_value=True
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH,
            value={"assignedTo": {"allowedValues": ["hc1", "dhw1", "vent1"]}},
            has_value=True,
        ),
    }
    if active is not None:
        resources[HOLIDAY_ACTIVE_MODES_PATH] = Resource(
            path=HOLIDAY_ACTIVE_MODES_PATH, values=active, has_values=True
        )
    return resources


def _row(identifier: int, circuits: list[str], start="2026-08-20", end="2026-08-25"):
    return {
        "id": identifier,
        "startDate": f"{start}T00:00:00",
        "endDate": f"{end}T00:00:00",
        "heatingMode": "OFF",
        "dhwMode": "OFF",
        "assignedTo": circuits,
        "fixTemperature": 17.0,
    }


_NOW = datetime(2026, 8, 22, 12, tzinfo=UTC)


def _circuit(resources, circuit: str):
    return circuit_holiday_state(resources, circuit, fallback_timezone=UTC, now=_NOW)


def test_the_k40_circuits_come_from_the_offered_assignments() -> None:
    # P08.6: heating and hot water circuits only, never ventilation.
    assert holiday_circuits(_k40_holidays()) == ("hc1", "dhw1")


@pytest.mark.parametrize("active", [None, ("hm1",)])
def test_a_holiday_for_the_hot_water_only_is_on_there_only(active) -> None:
    resources = _k40_holidays(_row(1, ["dhw1"]), active=active)
    hot_water = _circuit(resources, "dhw1")
    assert hot_water.active is True
    assert hot_water.period.start == datetime(2026, 8, 20, tzinfo=UTC)
    assert _circuit(resources, "hc1").active is False
    assert parse_holiday_state(resources, fallback_timezone=UTC, now=_NOW).active


@pytest.mark.parametrize(
    "active,rows,hc1",
    [
        # An active holiday named by activeModes decides, also before its dates.
        (("hm2",), [_row(2, ["hc1"], "2026-09-01", "2026-09-05")], True),
        (("hm2",), [_row(2, ["dhw1"])], False),
        # Explicitly none active, even while a holiday's dates run.
        (("",), [_row(1, ["hc1"])], False),
        # A holiday named but not readable: the dates decide.
        (("hm3",), [_row(1, ["hc1"])], True),
        # Unknown entries: the dates decide.
        (("eco",), [_row(1, ["dhw1"])], False),
    ],
)
def test_the_active_holidays_name_the_circuits(active, rows, hc1) -> None:
    assert _circuit(_k40_holidays(*rows, active=active), "hc1").active is hc1


@pytest.mark.parametrize(
    "rows",
    [
        # An unreadable row could be the holiday of the circuit.
        [{"id": 4, "startDate": "bad", "endDate": "bad"}],
        # A running holiday without assignments.
        [{**_row(1, ["hc1"]), "assignedTo": "hc1"}],
    ],
)
def test_without_a_complete_list_the_circuit_state_is_unknown(rows) -> None:
    assert _circuit(_k40_holidays(*rows), "hc1").active is None


def test_a_complete_list_without_a_holiday_now_is_off() -> None:
    resources = _k40_holidays(_row(1, ["hc1"], "2026-09-01", "2026-09-05"))
    state = _circuit(resources, "hc1")
    assert state.active is False and state.period is None


def _limited(allowed, rows: int) -> dict[str, Resource]:
    resources = _k40_holidays(*(_row(n, ["hc1"]) for n in range(1, rows + 1)))
    if allowed is not None:
        resources[HOLIDAY_ACTIVE_MODES_PATH] = Resource(
            path=HOLIDAY_ACTIVE_MODES_PATH,
            values=("",),
            has_values=True,
            metadata=ResourceMetadata(
                resource_type="arrayData", allowed_values=allowed
            ),
        )
    return resources


_EIGHT = ("", *(f"hm{n}" for n in range(1, 9)))


@pytest.mark.parametrize(
    "allowed,rows,expected",
    [
        (_EIGHT, 8, (8, 8, True)),
        (_EIGHT, 7, (8, 7, False)),
        (("hm1", "hm2"), 1, (2, 1, False)),
        # Not clearly reported: no limit, no lock.
        (None, 8, None),
        ((), 8, None),
        (("",), 8, None),
        (("", "hm1", "eco"), 8, None),
        (("", "hm1", 2), 8, None),
    ],
)
def test_the_k40_stores_as_many_holidays_as_active_modes_can_name(
    allowed, rows, expected
) -> None:
    capacity = holiday_capacity(_limited(allowed, rows))
    assert (
        None if capacity is None else (capacity.limit, capacity.used, capacity.full)
    ) == expected


def test_an_unusable_list_gives_no_capacity() -> None:
    resources = _limited(_EIGHT, 1)
    resources[HOLIDAY_LIST_PATH] = Resource(
        path=HOLIDAY_LIST_PATH, value=[{"startDate": "bad"}], has_value=True
    )
    assert holiday_capacity(resources) is None


def test_malformed_and_out_of_range_periods_are_bounded() -> None:
    nested: object = "not-a-period"
    for _ in range(8):
        nested = {"items": [nested]}
    candidates = [
        {"start": None, "end": "2026-01-01"},
        {"start": True, "end": "2026-01-01"},
        {"start": "", "end": "2026-01-01"},
        {"start": "not-a-date", "end": "2026-01-01"},
        {"start": "1999-01-01", "end": "1999-01-02"},
        {"start": "2026-01-01", "end": "2101-01-01"},
        {"start": {"year": 2026}, "end": "2026-01-02"},
        {
            "start": {"year": 2026, "month": 13, "day": 1},
            "end": "2026-01-02",
        },
        {"start": 10**30, "end": 10**30 + 1000},
        {"start": [2026, 1, 1], "end": "2026-01-02"},
        nested,
    ]
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value={"periods": candidates},
        has_value=True,
    )

    state = parse_holiday_state({resource.path: resource})

    assert state.periods == ()
    assert state.invalid_period_count == 10


def test_candidate_count_and_user_text_are_bounded() -> None:
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[
            {
                "id": str(index),
                "name": "x" * 81,
                "start": f"2026-01-{index % 28 + 1:02d}",
                "end": f"2026-02-{index % 28 + 1:02d}",
            }
            for index in range(70)
        ],
        has_value=True,
    )

    state = parse_holiday_state({resource.path: resource})

    assert len(state.periods) == 64
    assert all(period.name is None for period in state.periods)


def test_writable_configuration_and_period_are_strictly_parsed() -> None:
    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH,
            value=[
                {
                    "id": 7,
                    "startDate": "2030-08-01T08:00:00",
                    "endDate": "2030-08-08T24:00:00",
                    "heatingMode": "FIX_TEMPERATURE",
                    "dhwMode": "OFF",
                    "ventilationMode": None,
                    "assignedTo": ["hc1", "dhw1"],
                    "name": "VXJsYXVi",
                    "thermalDesinfection": "ON",
                    "fixTemperature": 17.0,
                }
            ],
            has_value=True,
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH,
            value={
                "values": {
                    "date": {"allowedValues": ["dateTime"]},
                    "heatingMode": {"allowedValues": ["OFF", "FIX_TEMPERATURE"]},
                    "dhwMode": {"allowedValues": ["OFF", "ECO"]},
                    "ventilationMode": {"allowedValues": []},
                    "assignedTo": {"allowedValues": ["hc1", "dhw1"]},
                    "thermalDesinfection": {"allowedValues": ["ON", "OFF"]},
                    "fixTemperature": {"minValue": 0.0, "maxValue": 50.0},
                    "name": {
                        "stringConfig": {
                            "codingType": "BASE64",
                            "charset": "UTF8",
                            "maxLength": 32,
                        }
                    },
                }
            },
            has_value=True,
        ),
    }

    configuration = parse_holiday_write_configuration(resources)
    state = parse_holiday_state(resources, fallback_timezone=UTC)

    assert configuration is not None
    assert configuration.assigned_to == ("hc1", "dhw1")
    assert configuration.heating_mode == "FIX_TEMPERATURE"
    assert configuration.thermal_disinfection == "ON"
    assert configuration.heating_modes == ("OFF", "FIX_TEMPERATURE")
    assert configuration.dhw_modes == ("OFF", "ECO")
    assert configuration.fix_temperature_min == 0.0
    assert configuration.fix_temperature_max == 50.0
    assert state.periods[0].name == "Urlaub"
    assert state.periods[0].end.isoformat() == "2030-08-09T00:00:00+00:00"
    assert not state.periods[0].all_day
    assert holiday_period_id(state.periods[0]) == 7
    assert state.periods[0].write_values is not None


def test_write_configuration_requires_a_list_and_accepts_new_modes() -> None:
    configuration = Resource(
        path=HOLIDAY_CONFIGURATION_PATH,
        value={
            "values": {
                "date": {"allowedValues": ["dateTime"]},
                "heatingMode": {"allowedValues": ["VENDOR_NEW_MODE"]},
                "assignedTo": {"allowedValues": ["hc1"]},
            }
        },
        has_value=True,
    )
    holiday_list = Resource(path=HOLIDAY_LIST_PATH)

    assert (
        parse_holiday_write_configuration(
            {HOLIDAY_LIST_PATH: holiday_list, HOLIDAY_CONFIGURATION_PATH: configuration}
        )
        is not None
    )
    assert (
        parse_holiday_write_configuration({HOLIDAY_CONFIGURATION_PATH: configuration})
        is None
    )


def test_name_encoding_is_bounded_and_codec_specific() -> None:
    assert (
        encode_holiday_name("Urlaub", HolidayNameCodec("BASE64", "UTF8", 32))
        == "VXJsYXVi"
    )
    assert encode_holiday_name("Holiday", HolidayNameCodec("ASCII", None, 32)) is None
    assert encode_holiday_name("x" * 33, HolidayNameCodec("BASE64", "UTF8", 32)) is None
    assert encode_holiday_name("Name", None) is None
    assert encode_holiday_name("\ud800", HolidayNameCodec("BASE64", "UTF8", 32)) is None


def test_period_level_name_configuration_decodes_without_global_config() -> None:
    period = Resource(
        path=HOLIDAY_LIST_PATH,
        value={
            "id": 7,
            "startDate": "2030-08-01T08:00:00",
            "endDate": "2030-08-08T18:00:00",
            "name": "VXJsYXVi",
            "nameConfig": {
                "codingType": "BASE64",
                "charset": "UTF-8",
                "maxLength": 32,
            },
        },
        has_value=True,
    )

    state = parse_holiday_state({HOLIDAY_LIST_PATH: period})

    assert state.periods[0].name == "Urlaub"


def test_datetime_midnight_to_end_of_day_is_exposed_as_all_day() -> None:
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value={
            "id": 7,
            "startDate": "2030-08-01T00:00:00",
            "endDate": "2030-08-08T24:00:00",
        },
        has_value=True,
    )

    period = parse_holiday_state({HOLIDAY_LIST_PATH: resource}).periods[0]

    assert period.all_day
    assert period.start.date() == date(2030, 8, 1)
    assert period.end.date() == date(2030, 8, 9)


@pytest.mark.parametrize(
    "changed_values",
    [
        {"assignedTo": {"allowedValues": []}},
        {"assignedTo": None},
    ],
)
def test_write_configuration_rejects_unsafe_variants(changed_values: dict) -> None:
    values = {
        "date": {"allowedValues": ["dateTime"]},
        "heatingMode": {"allowedValues": ["FIX_TEMPERATURE", "OFF"]},
        "dhwMode": {"allowedValues": ["OFF"]},
        "ventilationMode": {"allowedValues": []},
        "assignedTo": {"allowedValues": ["hc1"]},
        "thermalDesinfection": {"allowedValues": ["ON", "OFF"]},
        "fixTemperature": {"minValue": 10.0, "maxValue": 25.0},
    }
    values.update(changed_values)
    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH,
            metadata=ResourceMetadata(writable=True),
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH,
            value={"values": values},
            has_value=True,
        ),
    }

    assert parse_holiday_write_configuration(resources) is None


@pytest.mark.parametrize(
    ("fix", "expected"),
    [
        # X95: a K40 reports 18 °C for a new holiday within 5 to 30 °C.
        ({"value": 18.0, "minValue": 5.0, "maxValue": 30.0}, 18.0),
        ({"value": 40.0, "minValue": 5.0, "maxValue": 30.0}, 17.0),
        ({"value": float("nan"), "minValue": 5.0, "maxValue": 30.0}, 17.0),
        ({"value": "18", "minValue": 5.0, "maxValue": 30.0}, 17.0),
        ({"minValue": 5.0, "maxValue": 30.0}, 17.0),
        ({"value": 18.0}, 17.0),
    ],
)
def test_a_new_holiday_takes_the_reported_temperature(
    fix: dict, expected: float
) -> None:
    values = {
        "date": {"allowedValues": ["dateTime"]},
        "heatingMode": {"allowedValues": ["FIX_TEMPERATURE", "OFF"]},
        "dhwMode": {"allowedValues": ["OFF"]},
        "assignedTo": {"allowedValues": ["hc1"]},
        "fixTemperature": fix,
    }
    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH, metadata=ResourceMetadata(writable=True)
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH, value={"values": values}, has_value=True
        ),
    }
    configuration = parse_holiday_write_configuration(resources)
    assert configuration is not None
    assert configuration.fix_temperature == expected


@pytest.mark.parametrize(
    ("changed_field", "changed_value"),
    [
        ("heatingMode", "bad\nmode"),
        ("dhwMode", 1),
        ("ventilationMode", 123),
        ("thermalDesinfection", ""),
        ("assignedTo", []),
        ("assignedTo", ["unknown1"]),
        ("fixTemperature", "17"),
    ],
)
def test_incomplete_period_is_visible_but_never_writable(
    changed_field: str, changed_value: object
) -> None:
    payload = {
        "id": 7,
        "startDate": "2030-08-01T08:00:00",
        "endDate": "2030-08-08T18:00:00",
        "heatingMode": "FIX_TEMPERATURE",
        "dhwMode": "OFF",
        "ventilationMode": None,
        "assignedTo": ["hc1"],
        "name": None,
        "thermalDesinfection": None,
        "fixTemperature": 17.0,
    }
    payload[changed_field] = changed_value
    resource = Resource(path=HOLIDAY_LIST_PATH, value=payload, has_value=True)

    state = parse_holiday_state({HOLIDAY_LIST_PATH: resource})

    assert len(state.periods) == 1
    assert state.periods[0].write_values is None


def test_invalid_encoded_name_is_not_exposed() -> None:
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value={
            "id": 7,
            "startDate": "2030-08-01",
            "endDate": "2030-08-02",
            "name": "not-base64!",
            "nameConfig": {
                "codingType": "BASE64",
                "charset": "UTF8",
                "maxLength": 32,
            },
        },
        has_value=True,
    )

    assert parse_holiday_state({HOLIDAY_LIST_PATH: resource}).periods[0].name is None


def _configuration(**values):
    values = {
        "date": {"allowedValues": ["dateTime"]},
        "assignedTo": {"allowedValues": ["hc1"]},
        **values,
    }
    return parse_holiday_write_configuration(
        {
            HOLIDAY_LIST_PATH: Resource(
                path=HOLIDAY_LIST_PATH, value=[], has_value=True
            ),
            HOLIDAY_CONFIGURATION_PATH: Resource(
                path=HOLIDAY_CONFIGURATION_PATH,
                value={"values": values},
                has_value=True,
            ),
        }
    )


@pytest.mark.parametrize(
    ("field", "value", "modes"),
    [
        ("heatingMode", 42, ("heating_modes", ())),
        ("heatingMode", {"allowedValues": ["ECO", 42]}, ("heating_modes", ("ECO",))),
        ("dhwMode", {}, ("dhw_modes", ())),
        (
            "ventilationMode",
            {"allowedValues": ["bad\ncode", "OFF"]},
            ("ventilation_modes", ("OFF",)),
        ),
    ],
)
def test_an_unreadable_holiday_option_leaves_the_others(field, value, modes):
    """S14: options are kept one by one; an unreadable list offers none."""
    configuration = _configuration(**{field: value})
    assert configuration is not None
    name, expected = modes
    assert getattr(configuration, name) == expected


@pytest.mark.parametrize(
    "date", [None, {"allowedValues": []}, {"allowedValues": ["DATE_TIME"]}, 7]
)
def test_without_a_known_date_mode_holidays_use_date_and_time(date):
    """S14: date and time on the 15-minute grid."""
    configuration = _configuration(date=date)
    assert configuration is not None
    assert configuration.date_time_mode == "dateTime"


def test_a_date_only_mode_stays_date():
    configuration = _configuration(date={"allowedValues": ["date"]})
    assert configuration is not None and configuration.date_time_mode == "date"


def _with_first_holiday(date, *starts: str):
    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH,
            value=[
                {"id": number, "startDate": start, "endDate": start}
                for number, start in enumerate(starts, 1)
            ],
            has_value=True,
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH,
            value={"values": {"date": date, "assignedTo": {"allowedValues": ["hc1"]}}},
            has_value=True,
        ),
    }
    return parse_holiday_write_configuration(resources).date_time_mode


@pytest.mark.parametrize(
    "date",
    [
        {"allowedValues": ["date", "dateTime"]},
        {"allowedValues": ["dateTime", "date"]},
        None,
        {"allowedValues": []},
        {"allowedValues": ["DATE_TIME"]},
    ],
)
@pytest.mark.parametrize(
    "starts,mode",
    [
        (("2030-08-01",), "date"),
        (("2030-8-1",), "date"),
        (("2030-08-01T00:00:00",), "dateTime"),
        # A date with more behind it is no date alone (full match).
        (("2030-08-01 08:00",), "dateTime"),
        # Only the first holiday in the order the gateway lists them.
        (("2030-08-01T08:00:00", "2030-09-01"), "dateTime"),
        (("2030-09-01", "2030-08-01T08:00:00"), "date"),
        ((), "dateTime"),
    ],
)
def test_without_one_known_mode_the_first_holiday_shows_the_format(date, starts, mode):
    """P08.7 (U-20 a): only a date alone means dates only."""
    assert _with_first_holiday(date, *starts) == mode


@pytest.mark.parametrize("mode", ["date", "dateTime"])
def test_one_known_mode_decides_whatever_the_holidays_look_like(mode):
    assert _with_first_holiday({"allowedValues": [mode]}, "2030-08-01") == mode
    assert _with_first_holiday({"allowedValues": [mode]}, "2030-08-01T08:00:00") == mode


@pytest.mark.parametrize(
    "field,value",
    [
        ("fixTemperature", {"minValue": float("nan")}),
        ("fixTemperature", {"maxValue": float("inf")}),
        ("fixTemperature", {"minValue": 25.0, "maxValue": 10.0}),
        ("assignedTo", {"allowedValues": ["zone9"]}),
    ],
)
def test_malformed_holiday_contract_cannot_be_treated_as_an_omitted_field(field, value):
    values = {
        "date": {"allowedValues": ["dateTime"]},
        "assignedTo": {"allowedValues": ["hc1"]},
        field: value,
    }
    resources = {
        HOLIDAY_LIST_PATH: Resource(path=HOLIDAY_LIST_PATH, value=[], has_value=True),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH, value={"values": values}, has_value=True
        ),
    }
    assert parse_holiday_write_configuration(resources) is None


@pytest.mark.parametrize(
    ("start", "end", "all_day"),
    [
        # C39: the form written for an all-day calendar event.
        ("2030-09-01T00:00:00", "2030-09-08T00:00:00", True),
        ("2030-09-01T00:00:00", "2030-09-08T24:00:00", True),
        ("2030-09-01T00:00:00", "2030-09-08T12:00:00", False),
        ("2030-09-01T08:00:00", "2030-09-08T00:00:00", False),
    ],
)
def test_midnight_to_midnight_periods_are_all_day(start, end, all_day) -> None:
    zone = ZoneInfo("Europe/Berlin")
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[{"id": 3, "startDate": start, "endDate": end}],
        has_value=True,
    )
    (period,) = parse_holiday_state(
        {HOLIDAY_LIST_PATH: resource}, fallback_timezone=zone
    ).periods
    assert period.all_day is all_day
    assert period.start == datetime.fromisoformat(start).replace(tzinfo=zone)


def test_all_day_calendar_holiday_reads_back_as_all_day() -> None:
    from custom_components.bosch_buderus_heating.holiday_writes import (
        create_holiday_values,
    )
    from custom_components.bosch_buderus_heating.holidays import (
        HolidayWriteConfiguration,
    )

    configuration = HolidayWriteConfiguration(
        date_time_mode="dateTime",
        assigned_to=("hc1", "dhw1"),
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        thermal_disinfection=None,
        fix_temperature=17.0,
        name_codec=HolidayNameCodec("BASE64", "UTF16", 49),
        heating_modes=("FIX_TEMPERATURE", "OFF"),
        dhw_modes=("OFF", "ECO"),
        ventilation_modes=(),
        thermal_disinfection_modes=(),
        fix_temperature_min=5.0,
        fix_temperature_max=30.0,
    )
    zone = ZoneInfo("Europe/Berlin")
    created = create_holiday_values(
        date(2030, 9, 1), date(2030, 9, 8), "Urlaub", configuration, zone
    )
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[{"id": 3, **created.as_payload()}],
        has_value=True,
    )
    (period,) = parse_holiday_state(
        {HOLIDAY_LIST_PATH: resource}, fallback_timezone=zone
    ).periods
    assert period.all_day
    assert (period.start.date(), period.end.date()) == (
        date(2030, 9, 1),
        date(2030, 9, 8),
    )


def test_rows_with_several_synonyms_are_always_read_the_same_way() -> None:
    """D28: the documented priority decides, never the hash seed.

    A row with a separate date and time of day is read by its date, a named
    zone wins over a fixed offset, and ``id`` and ``name`` win over their
    synonyms. Before, the choice changed with each Home Assistant start.
    """
    from custom_components.bosch_buderus_heating import holidays

    for keys in (
        holidays._START_KEYS,
        holidays._END_KEYS,
        holidays._ID_KEYS,
        holidays._NAME_KEYS,
        holidays._TIME_ZONE_KEYS,
    ):
        assert isinstance(keys, tuple) and len(set(keys)) == len(keys)
    resource = Resource(
        path=HOLIDAY_LIST_PATH,
        values=(
            {
                "id": "7",
                "uuid": "other",
                "name": "Winter",
                "title": "Other",
                "startDate": "2026-12-24",
                "startTime": "2026-12-24T10:00:00",
                "endDate": "2026-12-26",
                "endTime": "2026-12-26T18:00:00",
                "timeZone": "Europe/Berlin",
                "offset": "+05:00",
            },
        ),
    )
    state = parse_holiday_state(
        {resource.path: resource},
        fallback_timezone=UTC,
        timezones={"Europe/Berlin": ZoneInfo("Europe/Berlin")},
    )
    period = state.periods[0]
    assert period.all_day
    assert period.start.isoformat() == "2026-12-24T00:00:00+01:00"
    assert period.end.isoformat() == "2026-12-27T00:00:00+01:00"
    assert period.name == "Winter"
    assert period.identifier == "7"


def test_the_synonym_priority_does_not_depend_on_the_hash_seed() -> None:
    """D28: the same row gives the same period under different hash seeds."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    package = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    script = (
        # Only the holidays module and what it imports: the package itself
        # would load Home Assistant first, which takes most of the time.
        "import sys, types\n"
        f"for name, path in (('custom_components', {str(package.parent)!r}),"
        f" ('custom_components.bosch_buderus_heating', {str(package)!r})):\n"
        "    sys.modules[name] = types.ModuleType(name)\n"
        "    sys.modules[name].__path__ = [path]\n"
        "from custom_components.bosch_buderus_heating import holidays as h\n"
        "row = {k: str(i) for i, k in enumerate(h._START_KEYS + h._END_KEYS)}\n"
        "print(h._find_value(row, h._START_KEYS), h._find_value(row, h._END_KEYS))\n"
    )
    # The four interpreters run side by side; each one only imports and prints.
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        for seed in ("1", "2", "3", "4")
    ]
    seen = set()
    try:
        for process in processes:
            output, errors = process.communicate(timeout=60)
            assert process.returncode == 0, errors
            seen.add(output.strip())
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()
    assert seen == {"0 12"}


def test_a_new_k40_holiday_takes_the_captured_temperature() -> None:
    """X95: the real K40 capture reports 18 °C within 5 to 30 °C."""
    from tests.helpers.rrc_cloud import load_tree

    configuration = parse_holiday_write_configuration(
        load_tree("captures/k40-cloud-2026-11-05.json")
    )
    assert configuration is not None
    assert configuration.fix_temperature == 18.0
