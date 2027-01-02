"""Tests for validated PointT holiday calendar writes."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, call, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.holiday_writes import (
    HolidayAlreadyExists,
    HolidayChangedError,
    HolidayTimeStepError,
    HolidayWriteNotConfirmed,
    HolidayWriteService,
    configure_holiday_values,
    create_holiday_values,
    holiday_resources_from_snapshots,
    update_holiday_values,
)
from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_LIST_PATH,
    HOLIDAY_TIMEZONE_PATH,
    HolidayNameCodec,
    HolidayPeriod,
    HolidayWriteConfiguration,
    HolidayWriteValues,
    parse_holiday_state,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceForbidden,
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteValidationError,
)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2026-10-22", "2026-10-29"),
        ("2026-10-31", "2026-11-01"),
        ("2026-12-31", "2027-01-01"),
        ("2028-02-28", "2028-02-29"),
        ("2028-02-29", "2028-03-01"),
        ("2027-03-27", "2027-03-29"),
        ("2027-10-30", "2027-11-01"),
    ],
)
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_midnight_dates_reach_the_write_unchanged(start, end, operation):
    timezone = ZoneInfo("Europe/Berlin")
    values = create_holiday_values(
        datetime.fromisoformat(start),
        datetime.fromisoformat(end),
        "Test",
        _configuration(),
        timezone,
    )
    assert values.start_date == start + "T00:00:00"
    assert values.end_date == end + "T00:00:00"
    client = AsyncMock()
    previous = _resource(7, replace(values, fix_temperature=18))
    final = _resource(8 if operation == "create" else 7, values)
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True)
        if operation == "create"
        else previous,
        final,
    ]
    service = HolidayWriteService(client, sleep=AsyncMock())
    if operation == "create":
        result = await service.async_create(
            "gateway-one", {}, values, fallback_timezone=ZoneInfo("Europe/Berlin")
        )
        payload = client.create_holiday_period.await_args.args[1]
    else:
        result = await service.async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: previous},
            7,
            values,
            fallback_timezone=ZoneInfo("Europe/Berlin"),
        )
        payload = client.update_holiday_period.await_args.args[2]
    assert result is final
    assert payload["startDate"] == start + "T00:00:00"
    assert payload["endDate"] == end + "T00:00:00"


async def test_settings_edit_preserves_the_instant_of_legacy_midnight():
    legacy = replace(_values(), end_date="2030-08-08T24:00:00")
    desired = replace(legacy, fix_temperature=18)
    expected = replace(desired, end_date="2030-08-09T00:00:00")
    client = AsyncMock()
    previous = _resource(7, legacy)
    client.get_resource.side_effect = [previous, _resource(7, expected)]
    result = await HolidayWriteService(client, sleep=AsyncMock()).async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: previous},
        7,
        desired,
        fallback_timezone=ZoneInfo("Europe/Berlin"),
    )
    client.update_holiday_period.assert_awaited_once_with(
        "gateway-one", 7, expected.as_payload()
    )
    before = parse_holiday_state(
        {HOLIDAY_LIST_PATH: previous}, fallback_timezone=ZoneInfo("Europe/Berlin")
    ).periods[0]
    after = parse_holiday_state(
        {HOLIDAY_LIST_PATH: result}, fallback_timezone=ZoneInfo("Europe/Berlin")
    ).periods[0]
    assert (
        before.end
        == after.end
        == datetime(2030, 8, 9, tzinfo=ZoneInfo("Europe/Berlin"))
    )


@pytest.mark.parametrize(
    "end", ["2030-08-08T24:15:00", "not-a-dateT24:00:00", "9999-12-31T24:00:00"]
)
async def test_invalid_legacy_midnight_never_reaches_the_gateway(end):
    client = AsyncMock()
    with pytest.raises(WriteValidationError):
        await HolidayWriteService(client).async_create(
            "gateway-one", {}, replace(_values(), end_date=end), fallback_timezone=UTC
        )
    client.get_resource.assert_not_awaited()
    client.create_holiday_period.assert_not_awaited()


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("difference", ["end", "temperature"])
async def test_partial_save_retains_actual_state_without_claiming_success(
    operation, difference
):
    desired = replace(_values(), end_date="2030-08-09T00:00:00")
    actual = replace(
        desired,
        **(
            {"end_date": "2030-08-08T23:45:00"}
            if difference == "end"
            else {"fix_temperature": 16}
        ),
    )
    readback = _resource(7, actual)
    client = AsyncMock()
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True)
        if operation == "create"
        else _resource(7, _values()),
        readback,
        readback,
        readback,
    ]
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed) as error:
        if operation == "create":
            await service.async_create(
                "gateway-one", {}, desired, fallback_timezone=ZoneInfo("Europe/Berlin")
            )
        else:
            await service.async_update(
                "gateway-one",
                {HOLIDAY_LIST_PATH: _resource(7, _values())},
                7,
                desired,
                fallback_timezone=ZoneInfo("Europe/Berlin"),
            )
    assert error.value.resource is readback
    assert error.value.actual.write_values == actual
    assert error.value.requested.write_values == desired
    assert error.value.requested.end == datetime(
        2030, 8, 9, tzinfo=ZoneInfo("Europe/Berlin")
    )
    assert "2030" not in str(error.value)
    assert desired.name not in str(error.value)
    assert client.get_resource.await_count == 4
    if operation == "create":
        client.create_holiday_period.assert_awaited_once()
    else:
        client.update_holiday_period.assert_awaited_once()


async def test_eventually_matching_readback_succeeds_without_another_post():
    desired = replace(_values(), end_date="2030-08-09T00:00:00")
    final = _resource(7, desired)
    client = AsyncMock()
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True),
        _resource(7, replace(desired, end_date="2030-08-08T23:45:00")),
        RequestTimeout(),
        final,
    ]
    result = await HolidayWriteService(client, sleep=AsyncMock()).async_create(
        "gateway-one", {}, desired, fallback_timezone=UTC
    )
    assert result is final
    client.create_holiday_period.assert_awaited_once()


@pytest.mark.parametrize(
    "retry_values",
    [
        None,
        {"end_date": "2030-08-09T00:00:00"},
        {"name": "TmV3"},
        {"start_date": "2030-08-02T08:00:00"},
    ],
)
async def test_retry_of_unknown_creation_checks_original_write_without_another_post(
    retry_values,
):
    original = _values()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client = AsyncMock()
    client.get_resource.return_value = empty
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, original, fallback_timezone=UTC)
    # Opening another form or using the calendar reaches this same service.
    client.get_resource.side_effect = [
        RequestTimeout(),
        Resource(path=HOLIDAY_LIST_PATH),
        _resource(7, original),
    ]
    retry = replace(original, **(retry_values or {}))
    if retry_values:
        with pytest.raises(HolidayAlreadyExists) as error:
            await service.async_create("gateway-one", {}, retry, fallback_timezone=UTC)
        assert error.value.previous_request
    else:
        assert await service.async_create(
            "gateway-one", {}, retry, fallback_timezone=UTC
        )
    client.create_holiday_period.assert_awaited_once_with(
        "gateway-one", original.as_payload()
    )


@pytest.mark.parametrize(
    "error",
    [AuthenticationError(), RateLimited(60), ResourceForbidden(HOLIDAY_LIST_PATH, 403)],
)
async def test_explicit_post_refusal_allows_a_later_creation(error):
    client = AsyncMock()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.get_resource.return_value = empty
    client.create_holiday_period.side_effect = error
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(type(error)):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.side_effect = None
    client.get_resource.side_effect = [empty, _resource(7, _values())]
    await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    assert client.create_holiday_period.await_count == 2


@pytest.mark.parametrize(
    "error", [asyncio.CancelledError(), RuntimeError("response lost")]
)
async def test_interruption_after_sending_cannot_repeat_creation(error):
    client = AsyncMock()
    client.get_resource.return_value = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.create_holiday_period.side_effect = error
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(type(error)):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.get_resource.return_value = _resource(7, _values())
    await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()


@pytest.mark.parametrize(
    "last", ["malformed", "timeout", "empty", "ambiguous", "unreadable"]
)
async def test_failed_confirmation_only_exposes_a_valid_unambiguous_period(last):
    desired = replace(_values(), end_date="2030-08-09T00:00:00")
    shortened = replace(desired, end_date="2030-08-08T23:45:00")
    actual = _resource(7, shortened)
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    response = {
        # P08.4: a row without its own ID makes the list unusable.
        "malformed": Resource(
            path=HOLIDAY_LIST_PATH, value=[{"startDate": "bad"}], has_value=True
        ),
        # A row that keeps its ID but cannot be read is no period.
        "unreadable": Resource(
            path=HOLIDAY_LIST_PATH, value=[{"id": 7}], has_value=True
        ),
        "timeout": RequestTimeout(),
        "empty": empty,
        "ambiguous": replace(
            actual,
            value=[
                {"id": 7, **shortened.as_payload()},
                {"id": 8, **shortened.as_payload()},
            ],
        ),
    }[last]
    client = AsyncMock()
    client.get_resource.side_effect = [empty, actual, response]
    service = HolidayWriteService(client, sleep=AsyncMock(), read_back_attempts=2)
    with pytest.raises(HolidayWriteNotConfirmed) as error:
        await service.async_create("gateway-one", {}, desired, fallback_timezone=UTC)
    if last in ("malformed", "timeout"):
        assert error.value.resource is actual
        assert error.value.actual.write_values == shortened
    else:
        assert error.value.resource is response
        assert error.value.actual is None
        assert error.value.requested is None
    client.create_holiday_period.assert_awaited_once()


async def test_retry_after_a_shortened_holiday_is_visible_does_not_post_again():
    desired = replace(_values(), end_date="2030-08-09T00:00:00")
    actual = _resource(7, replace(desired, end_date="2030-08-08T23:45:00"))
    client = AsyncMock()
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True),
        actual,
        actual,
        actual,
    ]
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, desired, fallback_timezone=UTC)
    client.get_resource.side_effect = None
    client.get_resource.return_value = actual
    with pytest.raises(HolidayAlreadyExists):
        await service.async_create("gateway-one", {}, desired, fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()


@pytest.mark.parametrize("error", [RateLimited(30), AuthenticationError()])
async def test_retry_after_readback_interrupt_does_not_repeat_post(error):
    client = AsyncMock()
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True),
        error,
    ]
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(type(error)):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.get_resource.side_effect = None
    client.get_resource.return_value = _resource(7, _values())
    await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()


async def test_unknown_creation_does_not_block_a_different_gateway():
    client = AsyncMock()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.get_resource.return_value = empty
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.get_resource.side_effect = [empty, _resource(7, _values())]
    await service.async_create("gateway-two", {}, _values(), fallback_timezone=UTC)
    assert client.create_holiday_period.await_args_list == [
        call("gateway-one", _values().as_payload()),
        call("gateway-two", _values().as_payload()),
    ]


def _configuration(*, date_time_mode: str = "dateTime") -> HolidayWriteConfiguration:
    return HolidayWriteConfiguration(
        date_time_mode=date_time_mode,
        assigned_to=("hc1", "dhw1"),
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode="OFF",
        thermal_disinfection="ON",
        fix_temperature=17.0,
        name_codec=HolidayNameCodec("BASE64", "UTF8", 32),
        heating_modes=("OFF", "ECO", "FIX_TEMPERATURE", "SATURDAY"),
        dhw_modes=("OFF", "ECO", "LOW", "HIGH", "OFF_TD", "SATURDAY"),
        ventilation_modes=("OFF", "MIN", "RED", "NOM", "MAX", "DEM"),
        thermal_disinfection_modes=("ON", "OFF"),
        fix_temperature_min=10.0,
        fix_temperature_max=25.0,
    )


def _values() -> HolidayWriteValues:
    return HolidayWriteValues(
        start_date="2030-08-01T08:00:00",
        end_date="2030-08-08T18:00:00",
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        assigned_to=("hc1", "dhw1"),
        name="VGVzdA==",
        thermal_disinfection="ON",
        fix_temperature=17.0,
    )


def _resource(holiday_id: int, values: HolidayWriteValues) -> Resource:
    return Resource(
        path=HOLIDAY_LIST_PATH,
        value=[{"id": holiday_id, **values.as_payload()}],
        has_value=True,
    )


async def test_write_resolves_new_period_zones_in_baseline_and_readback() -> None:
    values = _values()
    baseline = _resource(1, replace(values, start_date="2030-08-02T08:00:00"))
    baseline.value[0]["timeZone"] = "Asia/Tokyo"
    confirmed = Resource(
        HOLIDAY_LIST_PATH,
        value=[
            baseline.value[0],
            {"id": 2, **values.as_payload(), "timeZone": "Asia/Kathmandu"},
        ],
        has_value=True,
    )
    client = AsyncMock()
    client.get_resource.side_effect = [baseline, confirmed]
    service = HolidayWriteService(client, sleep=AsyncMock())
    observed = []
    original = dt_util.async_get_time_zone

    async def resolve(name):
        observed.append(name)
        return await original(name)

    with patch.object(dt_util, "async_get_time_zone", side_effect=resolve):
        assert (
            await service.async_create("gateway-one", {}, values, fallback_timezone=UTC)
            is confirmed
        )
    assert observed == ["Asia/Tokyo", "Asia/Kathmandu"]
    client.create_holiday_period.assert_awaited_once_with(
        "gateway-one", values.as_payload()
    )
    assert client.get_resource.await_count == 2


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"values": None},
        {"value": [{"id": 7}]},
        {"value": [{"id": 7, "startDate": "bad", "endDate": "bad"}]},
        {"value": [None]},
        {"value": {"periods": []}},
        {"value": [{"id": 8, **_values().as_payload()}] * 65},
        {"value": [{"id": 8, **_values().as_payload()}] * 2},
    ],
)
async def test_delete_requires_a_complete_valid_list(payload: dict) -> None:
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource

    client = AsyncMock()
    client.get_resource.return_value = parse_resource(payload, path=HOLIDAY_LIST_PATH)
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(WriteNotConfirmed):
        await service.async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            fallback_timezone=UTC,
        )
    client.delete_holiday_period.assert_awaited_once()
    assert client.get_resource.await_count == 3


def _with_unreadable(*rows: dict) -> Resource:
    """P08.4: a list with readable rows and one row 9 whose dates are bad."""
    return Resource(
        path=HOLIDAY_LIST_PATH,
        value=[*rows, {"id": 9, "startDate": "bad", "endDate": "bad", "name": "x"}],
        has_value=True,
    )


async def test_an_unreadable_row_does_not_block_the_other_holidays() -> None:
    values = _values()
    created = replace(
        values, start_date="2030-09-01T08:00:00", end_date="2030-09-08T18:00:00"
    )
    row7 = {"id": 7, **values.as_payload()}
    before = _with_unreadable(row7)
    client = AsyncMock()
    service = HolidayWriteService(client, sleep=AsyncMock())
    resources = {HOLIDAY_LIST_PATH: before}
    # Create: a new ID that no row had before.
    after_create = _with_unreadable(row7, {"id": 10, **created.as_payload()})
    client.get_resource.side_effect = [before, after_create]
    assert (
        await service.async_create(
            "gateway-one", resources, created, fallback_timezone=UTC
        )
        is after_create
    )
    # Update row 7.
    changed = replace(values, fix_temperature=18.0)
    after_update = _with_unreadable({"id": 7, **changed.as_payload()})
    client.get_resource.side_effect = [before, after_update]
    assert (
        await service.async_update(
            "gateway-one", resources, 7, changed, fallback_timezone=UTC, expected=values
        )
        is after_update
    )
    # Delete row 7; row 9 stays as it is.
    after_delete = _with_unreadable()
    client.get_resource.side_effect = [before, after_delete]
    assert (
        await service.async_delete(
            "gateway-one", resources, 7, fallback_timezone=UTC, expected=values
        )
        is after_delete
    )
    client.create_holiday_period.assert_awaited_once()
    client.update_holiday_period.assert_awaited_once()
    client.delete_holiday_period.assert_awaited_once_with("gateway-one", 7)
    # The unreadable row is no holiday of the calendar and cannot be edited.
    state = parse_holiday_state(resources, fallback_timezone=UTC)
    assert [period.identifier for period in state.periods] == ["7"]
    assert state.invalid_period_count == 1


async def test_a_creation_under_the_id_of_an_unreadable_row_is_not_confirmed() -> None:
    """P08.4: row 9 existed before, unreadable; a matching row 9 afterwards
    is not taken as the new holiday."""
    values = _values()
    before = _with_unreadable()
    after = Resource(
        path=HOLIDAY_LIST_PATH, value=[{"id": 9, **values.as_payload()}], has_value=True
    )
    client = AsyncMock()
    client.get_resource.side_effect = [before, after, after, after]
    with pytest.raises(HolidayWriteNotConfirmed):
        await HolidayWriteService(client, sleep=AsyncMock()).async_create(
            "gateway-one", {}, values, fallback_timezone=UTC
        )
    client.create_holiday_period.assert_awaited_once()


@pytest.mark.parametrize(
    "rows",
    [
        [{"startDate": "bad"}],  # no ID
        [{"id": "seven", "startDate": "bad"}],  # no numeric ID
        [{"id": 9, "startDate": "bad"}, {"id": 9, "startDate": "bad"}],  # twice
        ["not a row"],
    ],
)
@pytest.mark.parametrize("operation", ["create", "update", "delete"])
async def test_rows_without_their_own_id_still_block_changes(
    rows: list, operation: str
) -> None:
    values = _values()
    live = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[{"id": 7, **values.as_payload()}, *rows],
        has_value=True,
    )
    client = AsyncMock()
    client.get_resource.return_value = live
    service = HolidayWriteService(client, sleep=AsyncMock())
    resources = {HOLIDAY_LIST_PATH: _resource(7, values)}
    with pytest.raises(WriteValidationError, match="incomplete"):
        if operation == "create":
            await service.async_create(
                "gateway-one",
                resources,
                replace(
                    values,
                    start_date="2030-09-01T08:00:00",
                    end_date="2030-09-08T18:00:00",
                ),
                fallback_timezone=UTC,
            )
        elif operation == "update":
            await service.async_update(
                "gateway-one",
                resources,
                7,
                replace(values, fix_temperature=18.0),
                fallback_timezone=UTC,
            )
        else:
            await service.async_delete(
                "gateway-one", resources, 7, fallback_timezone=UTC, expected=values
            )
    client.create_holiday_period.assert_not_awaited()
    client.update_holiday_period.assert_not_awaited()
    client.delete_holiday_period.assert_not_awaited()


def _limit(count: int) -> dict[str, Resource]:
    from custom_components.bosch_buderus_heating.holidays import (
        HOLIDAY_ACTIVE_MODES_PATH,
    )
    from custom_components.bosch_buderus_heating.pointt import ResourceMetadata

    return {
        HOLIDAY_ACTIVE_MODES_PATH: Resource(
            path=HOLIDAY_ACTIVE_MODES_PATH,
            values=("",),
            has_values=True,
            metadata=ResourceMetadata(
                resource_type="arrayData",
                allowed_values=("", *(f"hm{n}" for n in range(1, count + 1))),
            ),
        )
    }


def _rows(count: int, *, unreadable: int = 0) -> Resource:
    rows = [
        {
            "id": n,
            **replace(
                _values(),
                start_date=f"2031-01-{n:02d}T08:00:00",
                end_date=f"2031-02-{n:02d}T08:00:00",
            ).as_payload(),
        }
        for n in range(1, count + 1)
    ]
    rows += [{"id": 100 + n, "startDate": "bad"} for n in range(unreadable)]
    return Resource(path=HOLIDAY_LIST_PATH, value=rows, has_value=True)


@pytest.mark.parametrize(
    "stored,unreadable,limit,sent",
    [
        (8, 0, 8, False),  # K40: 8 places, 8 holidays
        (7, 1, 8, False),  # an unreadable row takes a place too
        (7, 0, 8, True),
        (8, 0, None, True),  # unknown limit: the gateway decides
    ],
)
async def test_a_full_holiday_list_is_refused_before_sending(
    stored: int, unreadable: int, limit: int | None, sent: bool
) -> None:
    from custom_components.bosch_buderus_heating.holiday_writes import (
        HolidayLimitReached,
    )

    values = replace(_values(), start_date="2030-08-01T08:00:00")
    before = _rows(stored, unreadable=unreadable)
    after = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[*before.value, {"id": 50, **values.as_payload()}],
        has_value=True,
    )
    client = AsyncMock()
    client.get_resource.side_effect = [before, after]
    service = HolidayWriteService(client, sleep=AsyncMock())
    resources = _limit(limit) if limit is not None else {}
    if sent:
        assert (
            await service.async_create(
                "gateway-one", resources, values, fallback_timezone=UTC
            )
            is after
        )
        client.create_holiday_period.assert_awaited_once()
    else:
        with pytest.raises(HolidayLimitReached) as refused:
            await service.async_create(
                "gateway-one", resources, values, fallback_timezone=UTC
            )
        assert refused.value.limit == limit
        assert refused.value.translation_key == "holiday_limit_reached"
        client.create_holiday_period.assert_not_awaited()
        # Nothing pending: a later attempt with a free place is sent.
        client.get_resource.side_effect = [_rows(stored - 1), after]
        await service.async_create(
            "gateway-one", resources, values, fallback_timezone=UTC
        )
        client.create_holiday_period.assert_awaited_once()


async def test_confirmed_delete_checks_live_details_and_keeps_other_holidays() -> None:
    client = AsyncMock()
    current = _resource(7, _values())
    remaining = _resource(8, replace(_values(), start_date="2030-08-02T08:00:00"))
    client.get_resource.side_effect = [current, remaining]
    result = await HolidayWriteService(client, sleep=AsyncMock()).async_delete(
        "gateway-two",
        {HOLIDAY_LIST_PATH: current},
        7,
        fallback_timezone=UTC,
        expected=_values(),
    )
    assert result is remaining
    assert client.mock_calls[0] == call.get_resource("gateway-two", HOLIDAY_LIST_PATH)
    assert client.mock_calls[1] == call.delete_holiday_period("gateway-two", 7)
    client.delete_holiday_period.assert_awaited_once_with("gateway-two", 7)
    assert client.get_resource.await_count == 2


@pytest.mark.parametrize(
    "live",
    [
        _resource(7, replace(_values(), start_date="2030-08-02T08:00:00")),
        _resource(7, replace(_values(), name="TmV3")),
        _resource(7, replace(_values(), fix_temperature=19.0)),
        _resource(8, _values()),
        Resource(path=HOLIDAY_LIST_PATH, value=[], has_value=True),
    ],
)
async def test_confirmed_delete_rejects_changed_or_disappeared_live_period(
    live,
) -> None:
    client = AsyncMock()
    client.get_resource.return_value = live
    with pytest.raises(HolidayChangedError):
        await HolidayWriteService(client, sleep=AsyncMock()).async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            fallback_timezone=UTC,
            expected=_values(),
        )
    client.delete_holiday_period.assert_not_awaited()


@pytest.mark.parametrize(
    "error",
    [
        RateLimited(60),
        AuthenticationError("expired"),
        RequestTimeout("timeout"),
        ServiceUnavailable("offline"),
    ],
)
async def test_confirmed_delete_does_not_write_when_live_read_fails(error) -> None:
    client = AsyncMock()
    client.get_resource.side_effect = error
    with pytest.raises(type(error)):
        await HolidayWriteService(client, sleep=AsyncMock()).async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            fallback_timezone=UTC,
            expected=_values(),
        )
    client.delete_holiday_period.assert_not_awaited()


async def test_confirmed_delete_requires_valid_preflight_and_readback() -> None:
    client = AsyncMock()
    current = _resource(7, _values())
    client.get_resource.return_value = Resource(
        path=HOLIDAY_LIST_PATH, value=[{"id": 7}], has_value=True
    )
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(WriteValidationError):
        await service.async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: current},
            7,
            fallback_timezone=UTC,
            expected=_values(),
        )
    client.delete_holiday_period.assert_not_awaited()

    client.get_resource.reset_mock()
    client.get_resource.return_value = current
    with pytest.raises(WriteNotConfirmed):
        await service.async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: current},
            7,
            fallback_timezone=UTC,
            expected=_values(),
        )
    client.delete_holiday_period.assert_awaited_once()
    assert client.get_resource.await_count == 4


async def test_delete_accepts_explicit_empty_values_list() -> None:
    client = AsyncMock()
    client.get_resource.return_value = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    await HolidayWriteService(client, sleep=AsyncMock()).async_delete(
        "gateway-one",
        {HOLIDAY_LIST_PATH: _resource(7, _values())},
        7,
        fallback_timezone=UTC,
    )
    client.get_resource.assert_awaited_once()


def test_service_rejects_invalid_confirmation_configuration() -> None:
    with pytest.raises(ValueError, match="negative"):
        HolidayWriteService(AsyncMock(), read_back_delay=-1)
    with pytest.raises(ValueError, match="positive"):
        HolidayWriteService(AsyncMock(), read_back_attempts=0)


async def test_create_is_sent_once_and_confirmed_by_a_new_id() -> None:
    client = AsyncMock()
    client.get_resource.return_value = _resource(2, _values())
    sleep = AsyncMock()
    service = HolidayWriteService(client, sleep=sleep, read_back_delay=0)
    previous = _resource(1, replace(_values(), start_date="2030-08-02T08:00:00"))
    client.get_resource.side_effect = [previous, client.get_resource.return_value]

    result = await service.async_create(
        "gateway-one",
        {HOLIDAY_LIST_PATH: previous},
        _values(),
        fallback_timezone=UTC,
    )

    assert result == client.get_resource.return_value
    client.create_holiday_period.assert_awaited_once_with(
        "gateway-one", _values().as_payload()
    )
    assert (
        client.get_resource.await_args_list
        == [call("gateway-one", HOLIDAY_LIST_PATH)] * 2
    )


@pytest.mark.parametrize("error", [RequestTimeout(), ServiceUnavailable()])
async def test_interrupted_create_is_not_repeated(error) -> None:
    client = AsyncMock()
    client.create_holiday_period.side_effect = error
    client.get_resource.return_value = _resource(1, _values())
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True),
        client.get_resource.return_value,
    ]
    service = HolidayWriteService(client, sleep=AsyncMock(), read_back_delay=0)

    await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)

    assert client.create_holiday_period.await_count == 1


@pytest.mark.parametrize("operation", ["update", "delete"])
async def test_interrupted_holiday_mutations_are_confirmed(operation):
    client = AsyncMock()
    previous = _resource(7, _values())
    if operation == "update":
        client.update_holiday_period.side_effect = ServiceUnavailable()
        client.get_resource.side_effect = [previous, previous]
        confirmed = await HolidayWriteService(client, sleep=AsyncMock()).async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: previous},
            7,
            _values(),
            fallback_timezone=UTC,
        )
        assert confirmed == previous
        client.update_holiday_period.assert_awaited_once()
    else:
        client.delete_holiday_period.side_effect = ServiceUnavailable()
        empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
        client.get_resource.return_value = empty
        confirmed = await HolidayWriteService(client, sleep=AsyncMock()).async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: previous},
            7,
            fallback_timezone=UTC,
        )
        assert confirmed == empty
        client.delete_holiday_period.assert_awaited_once()


async def test_update_and_delete_require_matching_read_back() -> None:
    client = AsyncMock()
    service = HolidayWriteService(client, sleep=AsyncMock(), read_back_delay=0)
    existing = _resource(7, _values())
    client.get_resource.return_value = existing

    await service.async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: existing},
        7,
        _values(),
        fallback_timezone=UTC,
    )
    client.update_holiday_period.assert_awaited_once_with(
        "gateway-one", 7, _values().as_payload()
    )

    client.get_resource.return_value = Resource(
        path=HOLIDAY_LIST_PATH, value=[], has_value=True
    )
    await service.async_delete(
        "gateway-one", {HOLIDAY_LIST_PATH: existing}, 7, fallback_timezone=UTC
    )
    client.delete_holiday_period.assert_awaited_once_with("gateway-one", 7)


async def test_unconfirmed_write_fails_after_bounded_read_back() -> None:
    client = AsyncMock()
    client.get_resource.return_value = Resource(
        path=HOLIDAY_LIST_PATH, value=[], has_value=True
    )
    client.get_resource.side_effect = [
        _resource(7, _values()),
        client.get_resource.return_value,
        client.get_resource.return_value,
    ]
    service = HolidayWriteService(
        client, sleep=AsyncMock(), read_back_delay=0, read_back_attempts=2
    )

    with pytest.raises(WriteNotConfirmed):
        await service.async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            _values(),
            fallback_timezone=UTC,
        )

    assert client.update_holiday_period.await_count == 1
    assert client.get_resource.await_count == 3


async def test_temporary_read_back_errors_are_bounded() -> None:
    client = AsyncMock()
    client.get_resource.side_effect = [
        Resource(path=HOLIDAY_LIST_PATH, has_values=True),
        ServiceUnavailable(),
        RequestTimeout(),
    ]
    service = HolidayWriteService(
        client, sleep=AsyncMock(), read_back_delay=0, read_back_attempts=2
    )

    with pytest.raises(HolidayWriteNotConfirmed) as error:
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)

    assert isinstance(error.value.__cause__, RequestTimeout)
    assert error.value.resource is None
    assert client.create_holiday_period.await_count == 1
    assert client.get_resource.await_count == 3


async def test_create_does_not_duplicate_a_preexisting_uncached_period() -> None:
    client = AsyncMock()
    client.get_resource.return_value = _resource(7, _values())
    client.create_holiday_period.side_effect = RequestTimeout()
    with pytest.raises(HolidayAlreadyExists) as error:
        await HolidayWriteService(client, sleep=AsyncMock()).async_create(
            "gateway-one", {}, _values(), fallback_timezone=UTC
        )
    assert client.mock_calls[0] == call.get_resource("gateway-one", HOLIDAY_LIST_PATH)
    client.create_holiday_period.assert_not_awaited()
    assert error.value.resource is client.get_resource.return_value


@pytest.mark.parametrize("operation", ["create", "update"])
async def test_invalid_live_holiday_list_prevents_mutation(operation: str) -> None:
    client = AsyncMock()
    client.get_resource.return_value = Resource(path=HOLIDAY_LIST_PATH)
    service = HolidayWriteService(client, sleep=AsyncMock())
    resources = {HOLIDAY_LIST_PATH: _resource(7, _values())}
    with pytest.raises(WriteValidationError, match="incomplete"):
        if operation == "create":
            await service.async_create(
                "gateway-one", resources, _values(), fallback_timezone=UTC
            )
        else:
            await service.async_update(
                "gateway-one", resources, 7, _values(), fallback_timezone=UTC
            )
    client.create_holiday_period.assert_not_awaited()
    client.update_holiday_period.assert_not_awaited()


async def test_date_edit_preserves_live_modes_and_temperature() -> None:
    client = AsyncMock()
    baseline = _values()
    desired = replace(baseline, start_date="2030-08-02T08:00:00")
    live = replace(baseline, fix_temperature=21.0, dhw_mode="HIGH")
    merged = replace(live, start_date=desired.start_date)
    client.get_resource.side_effect = [_resource(7, live), _resource(7, merged)]
    await HolidayWriteService(client, sleep=AsyncMock()).async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: _resource(7, baseline)},
        7,
        desired,
        expected=baseline,
        fallback_timezone=UTC,
    )
    client.update_holiday_period.assert_awaited_once_with(
        "gateway-one", 7, merged.as_payload()
    )
    assert client.mock_calls[0] == call.get_resource("gateway-one", HOLIDAY_LIST_PATH)


async def test_options_edit_preserves_calendar_change_while_waiting_for_lock() -> None:
    client = AsyncMock()
    baseline = _values()
    desired = replace(baseline, dhw_mode="HIGH")
    live = replace(baseline, start_date="2030-08-02T08:00:00")
    merged = replace(live, dhw_mode="HIGH")
    client.get_resource.side_effect = [_resource(7, live), _resource(7, merged)]
    await HolidayWriteService(client, sleep=AsyncMock()).async_update(
        "gateway-one",
        {HOLIDAY_LIST_PATH: _resource(7, live)},
        7,
        desired,
        expected=baseline,
        fallback_timezone=UTC,
    )
    client.update_holiday_period.assert_awaited_once_with(
        "gateway-one", 7, merged.as_payload()
    )


@pytest.mark.parametrize(
    "live",
    [
        replace(_values(), fix_temperature=22.0),
        None,
    ],
)
async def test_changed_or_removed_holiday_rejects_conflicting_update(live) -> None:
    client = AsyncMock()
    client.get_resource.return_value = (
        _resource(7, live)
        if live
        else Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    )
    with pytest.raises(WriteValidationError):
        await HolidayWriteService(client, sleep=AsyncMock()).async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            replace(_values(), fix_temperature=20.0),
            fallback_timezone=UTC,
        )
    client.update_holiday_period.assert_not_awaited()


async def test_merging_independent_date_edits_cannot_reverse_the_timespan() -> None:
    client = AsyncMock()
    client.get_resource.return_value = _resource(
        7, replace(_values(), end_date="2030-08-03T08:00:00")
    )
    with pytest.raises(WriteValidationError, match="timespan"):
        await HolidayWriteService(client, sleep=AsyncMock()).async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: _resource(7, _values())},
            7,
            replace(_values(), start_date="2030-08-04T08:00:00"),
            fallback_timezone=UTC,
        )
    client.update_holiday_period.assert_not_awaited()


async def test_update_and_delete_reject_an_id_missing_from_current_list() -> None:
    client = AsyncMock()
    service = HolidayWriteService(client, sleep=AsyncMock(), read_back_delay=0)
    empty = Resource(path=HOLIDAY_LIST_PATH, value=[], has_value=True)

    with pytest.raises(WriteValidationError, match="not present"):
        await service.async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: empty},
            7,
            _values(),
            fallback_timezone=UTC,
        )
    with pytest.raises(WriteValidationError, match="not present"):
        await service.async_delete(
            "gateway-one",
            {HOLIDAY_LIST_PATH: empty},
            7,
            fallback_timezone=UTC,
        )
    client.update_holiday_period.assert_not_awaited()
    client.delete_holiday_period.assert_not_awaited()


def test_create_uses_safe_defaults_base64_and_exact_midnight_end() -> None:
    timezone = ZoneInfo("Europe/Berlin")

    values = create_holiday_values(
        datetime(2030, 8, 1, 8, 15, tzinfo=timezone),
        datetime(2030, 8, 9, 0, 0, tzinfo=timezone),
        "Summer holiday",
        _configuration(),
        timezone,
    )

    assert values.start_date == "2030-08-01T08:15:00"
    assert values.end_date == "2030-08-09T00:00:00"
    assert values.name == "U3VtbWVyIGhvbGlkYXk="
    assert values.assigned_to == ("hc1", "dhw1")
    assert values.heating_mode == "FIX_TEMPERATURE"
    assert values.dhw_mode == "OFF"


def test_all_day_calendar_end_is_converted_to_inclusive_pointt_date() -> None:
    values = create_holiday_values(
        date(2030, 8, 1),
        date(2030, 8, 9),
        "Holiday",
        _configuration(date_time_mode="date"),
        UTC,
    )

    assert values.start_date == "2030-08-01"
    assert values.end_date == "2030-08-08"


def test_all_day_only_gateway_rejects_non_midnight_datetime() -> None:
    with pytest.raises(WriteValidationError, match="all-day"):
        create_holiday_values(
            datetime(2030, 8, 1, 8, tzinfo=UTC),
            datetime(2030, 8, 2, 8, tzinfo=UTC),
            "Holiday",
            _configuration(date_time_mode="date"),
            UTC,
        )


def test_a_date_mode_taken_from_the_first_holiday_writes_dates_alone() -> None:
    """P08.7: both modes offered and the first holiday a date alone."""
    from custom_components.bosch_buderus_heating.holidays import (
        HOLIDAY_CONFIGURATION_PATH,
        parse_holiday_write_configuration,
    )

    resources = {
        HOLIDAY_LIST_PATH: Resource(
            path=HOLIDAY_LIST_PATH,
            value=[{"id": 1, "startDate": "2030-07-01", "endDate": "2030-07-03"}],
            has_value=True,
        ),
        HOLIDAY_CONFIGURATION_PATH: Resource(
            path=HOLIDAY_CONFIGURATION_PATH,
            value={
                "date": {"allowedValues": ["date", "dateTime"]},
                "assignedTo": {"allowedValues": ["hc1"]},
            },
            has_value=True,
        ),
    }
    configuration = parse_holiday_write_configuration(resources)
    assert configuration.date_time_mode == "date"
    with pytest.raises(WriteValidationError, match="all-day"):
        create_holiday_values(
            datetime(2030, 8, 1, 8, tzinfo=UTC),
            datetime(2030, 8, 2, 8, tzinfo=UTC),
            "Holiday",
            configuration,
            UTC,
        )
    values = create_holiday_values(
        date(2030, 8, 1), date(2030, 8, 3), "", configuration, UTC
    )
    assert (values.start_date, values.end_date) == ("2030-08-01", "2030-08-02")


@pytest.mark.parametrize(
    ("start", "end", "start_offset", "end_offset"),
    [
        (
            datetime(2027, 3, 27, 23, tzinfo=ZoneInfo("Europe/Berlin")),
            datetime(2027, 3, 28, 4, tzinfo=ZoneInfo("Europe/Berlin")),
            3600,
            7200,
        ),
        (
            datetime(2027, 10, 30, 23, tzinfo=ZoneInfo("Europe/Berlin")),
            datetime(2027, 10, 31, 4, tzinfo=ZoneInfo("Europe/Berlin")),
            7200,
            3600,
        ),
    ],
)
def test_holiday_round_trip_preserves_wall_time_across_dst_changes(
    start: datetime,
    end: datetime,
    start_offset: int,
    end_offset: int,
) -> None:
    timezone = ZoneInfo("Europe/Berlin")
    values = create_holiday_values(start, end, "DST test", _configuration(), timezone)
    resources = {
        HOLIDAY_LIST_PATH: _resource(7, values),
        HOLIDAY_TIMEZONE_PATH: Resource(
            path=HOLIDAY_TIMEZONE_PATH,
            value="Europe/Berlin",
            has_value=True,
        ),
    }

    period = parse_holiday_state(
        resources, timezones={"Europe/Berlin": timezone}
    ).periods[0]

    assert period.start.hour == start.hour
    assert period.end.hour == end.hour
    assert period.start.utcoffset() is not None
    assert period.end.utcoffset() is not None
    assert period.start.utcoffset().total_seconds() == start_offset
    assert period.end.utcoffset().total_seconds() == end_offset


def test_unknown_date_mode_is_rejected() -> None:
    with pytest.raises(WriteValidationError, match="Unsupported"):
        create_holiday_values(
            date(2030, 8, 1),
            date(2030, 8, 2),
            "Holiday",
            _configuration(date_time_mode="vendor-mode"),
            UTC,
        )


@pytest.mark.parametrize("field", ["holiday_start", "holiday_end"])
@pytest.mark.parametrize("clock", [(22, 38, 0, 0), (22, 45, 1, 0), (22, 45, 0, 1)])
def test_holiday_time_step_error_identifies_the_invalid_endpoint(field, clock):
    endpoints = {
        "holiday_start": datetime(2026, 9, 20, 22, 45),
        "holiday_end": datetime(2026, 9, 24, 15),
    }
    current = endpoints[field]
    endpoints[field] = datetime(current.year, current.month, current.day, *clock)
    with pytest.raises(HolidayTimeStepError) as caught:
        create_holiday_values(
            endpoints["holiday_start"],
            endpoints["holiday_end"],
            "Trip",
            _configuration(),
            ZoneInfo("Europe/Berlin"),
        )
    assert caught.value.field == field
    assert caught.value.translation_key == "holiday_time_step"


@pytest.mark.parametrize("minute", [0, 15, 30, 45])
@pytest.mark.parametrize(
    "zone", ["Europe/Berlin", "America/New_York", "Asia/Kathmandu"]
)
def test_holiday_quarter_hours_preserve_local_time(minute, zone):
    timezone = ZoneInfo(zone)
    start = datetime(2026, 9, 20, 22, minute, tzinfo=timezone)
    end = datetime(2026, 9, 24, 15, tzinfo=timezone)
    # Calendar callers can submit UTC; step validation uses installation time.
    values = create_holiday_values(
        start.astimezone(UTC), end.astimezone(UTC), "Trip", _configuration(), timezone
    )
    assert values.start_date == start.replace(tzinfo=None).isoformat(timespec="seconds")
    assert values.end_date == end.replace(tzinfo=None).isoformat(timespec="seconds")


@pytest.mark.parametrize(
    ("zone", "wall_time", "reason"),
    [
        ("Europe/Berlin", "2026-03-29T02:30:00", "nonexistent"),
        ("Europe/Berlin", "2026-10-25T02:30:00", "ambiguous"),
        ("America/Los_Angeles", "2026-03-08T02:30:00", "nonexistent"),
        ("America/Los_Angeles", "2026-11-01T01:30:00", "ambiguous"),
        ("Australia/Lord_Howe", "2026-10-04T02:15:00", "nonexistent"),
        ("Australia/Lord_Howe", "2026-04-05T01:45:00", "ambiguous"),
    ],
)
@pytest.mark.parametrize("endpoint", ["start", "end"])
def test_holiday_writes_reject_invalid_local_clock_times(
    zone, wall_time, reason, endpoint
):
    selected = datetime.fromisoformat(wall_time)
    start = selected if endpoint == "start" else selected.replace(hour=0, minute=0)
    end = selected if endpoint == "end" else selected.replace(hour=5, minute=0)
    with pytest.raises(WriteValidationError, match=reason):
        create_holiday_values(start, end, "Trip", _configuration(), ZoneInfo(zone))


@pytest.mark.parametrize("fold", [0, 1])
@pytest.mark.parametrize("utc_input", [False, True])
def test_aware_time_cannot_disambiguate_an_offset_free_pointt_value(fold, utc_input):
    zone = ZoneInfo("Europe/Berlin")
    start = datetime(2026, 10, 25, 2, 30, tzinfo=zone, fold=fold)
    if utc_input:
        start = start.astimezone(UTC)
    with pytest.raises(WriteValidationError, match="ambiguous"):
        create_holiday_values(
            start,
            datetime(2026, 10, 25, 5, tzinfo=zone),
            "Trip",
            _configuration(),
            zone,
        )


@pytest.mark.parametrize(
    "zone", ["UTC", "Asia/Kolkata", "Pacific/Kiritimati", "Etc/GMT+12"]
)
def test_valid_wall_times_keep_their_date_in_distant_time_zones(zone):
    values = create_holiday_values(
        datetime(2026, 9, 20, 22),
        datetime(2026, 9, 24, 15),
        "Trip",
        _configuration(),
        ZoneInfo(zone),
    )
    assert values.start_date == "2026-09-20T22:00:00"
    assert values.end_date == "2026-09-24T15:00:00"


def test_update_preserves_all_non_calendar_fields() -> None:
    current = _values()
    period = HolidayPeriod(
        start=datetime(2030, 8, 1, 8, tzinfo=UTC),
        end=datetime(2030, 8, 8, 18, tzinfo=UTC),
        identifier="7",
        name="Test",
        write_values=current,
    )

    updated = update_holiday_values(
        period,
        datetime(2030, 8, 2, 9, tzinfo=UTC),
        datetime(2030, 8, 9, 19, tzinfo=UTC),
        "Test",
        _configuration(),
        UTC,
    )

    assert updated == HolidayWriteValues(
        start_date="2030-08-02T09:00:00",
        end_date="2030-08-09T19:00:00",
        heating_mode=current.heating_mode,
        dhw_mode=current.dhw_mode,
        ventilation_mode=current.ventilation_mode,
        assigned_to=current.assigned_to,
        name=current.name,
        thermal_disinfection=current.thermal_disinfection,
        fix_temperature=current.fix_temperature,
    )


def test_detail_configuration_changes_only_selected_supported_fields() -> None:
    current = replace(
        _values(), ventilation_mode="NOM", assigned_to=("hc1", "dhw1", "vent1")
    )
    period = HolidayPeriod(
        start=datetime(2030, 8, 1, 8, tzinfo=UTC),
        end=datetime(2030, 8, 8, 18, tzinfo=UTC),
        identifier="7",
        write_values=current,
    )

    configured = configure_holiday_values(
        period,
        replace(_configuration(), assigned_to=("hc1", "dhw1", "vent1")),
        assigned_to=["hc1", "vent1"],
        heating_mode="ECO",
        dhw_mode="LOW",
        ventilation_mode="DEM",
        thermal_disinfection="OFF",
        fix_temperature=18.5,
    )

    assert configured == replace(
        current,
        assigned_to=("hc1", "vent1"),
        heating_mode="ECO",
        dhw_mode="LOW",
        ventilation_mode="DEM",
        thermal_disinfection="OFF",
        fix_temperature=18.5,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"assigned_to": []},
        {"assigned_to": ["hc2"]},
        {"assigned_to": ["hc1", "hc1"]},
        {"heating_mode": "VENDOR"},
        {"dhw_mode": "VENDOR"},
        {"ventilation_mode": "VENDOR"},
        {"thermal_disinfection": "VENDOR"},
        {"fix_temperature": 30.0},
    ],
)
def test_detail_configuration_rejects_unadvertised_values(
    changes: dict[str, Any],
) -> None:
    current = replace(_values(), ventilation_mode="NOM")
    period = HolidayPeriod(
        start=datetime(2030, 8, 1, 8, tzinfo=UTC),
        end=datetime(2030, 8, 8, 18, tzinfo=UTC),
        identifier="7",
        write_values=current,
    )
    values = {
        "assigned_to": ["hc1", "dhw1"],
        "heating_mode": "FIX_TEMPERATURE",
        "dhw_mode": "OFF",
        "ventilation_mode": "NOM",
        "thermal_disinfection": "ON",
        "fix_temperature": 17.0,
    }
    values.update(changes)

    with pytest.raises(WriteValidationError):
        configure_holiday_values(period, _configuration(), **values)


def test_detail_configuration_requires_complete_period_and_safe_temperature() -> None:
    incomplete = HolidayPeriod(
        start=datetime(2030, 8, 1, 8, tzinfo=UTC),
        end=datetime(2030, 8, 8, 18, tzinfo=UTC),
        identifier="7",
    )
    arguments = {
        "assigned_to": ["hc1"],
        "heating_mode": "FIX_TEMPERATURE",
        "dhw_mode": "OFF",
        "ventilation_mode": "OFF",
        "thermal_disinfection": "ON",
        "fix_temperature": 17.0,
    }
    with pytest.raises(WriteValidationError, match="complete writable"):
        configure_holiday_values(incomplete, _configuration(), **arguments)

    period = replace(incomplete, write_values=_values())
    with pytest.raises(WriteValidationError, match="must be finite"):
        configure_holiday_values(
            period, _configuration(), **{**arguments, "fix_temperature": float("nan")}
        )

    no_limits = replace(
        _configuration(), fix_temperature_min=None, fix_temperature_max=None
    )
    with pytest.raises(WriteValidationError, match="safe fixed-temperature limits"):
        configure_holiday_values(
            period, no_limits, **{**arguments, "fix_temperature": 18.0}
        )

    with pytest.raises(WriteValidationError, match="not configurable"):
        configure_holiday_values(
            period,
            replace(_configuration(), ventilation_modes=()),
            **{**arguments, "ventilation_mode": "OFF"},
        )


def test_update_rejects_incomplete_period_and_unsupported_rename() -> None:
    incomplete = HolidayPeriod(
        start=datetime(2030, 8, 1, tzinfo=UTC),
        end=datetime(2030, 8, 2, tzinfo=UTC),
        identifier="not-numeric",
    )
    with pytest.raises(WriteValidationError, match="complete writable"):
        update_holiday_values(
            incomplete,
            incomplete.start,
            incomplete.end,
            "Holiday",
            _configuration(),
            UTC,
        )

    current = _values()
    period = HolidayPeriod(
        start=datetime(2030, 8, 1, tzinfo=UTC),
        end=datetime(2030, 8, 2, tzinfo=UTC),
        identifier="7",
        write_values=current,
    )
    ascii_configuration = replace(
        _configuration(), name_codec=HolidayNameCodec("ASCII", None, 32)
    )
    with pytest.raises(WriteValidationError, match="storing holiday names"):
        update_holiday_values(
            period,
            period.start,
            period.end,
            "Renamed",
            ascii_configuration,
            UTC,
        )
    # R-20: clearing the name needs no storage; it asks for the default, as
    # an empty text with a name format (like the app), as null without one.
    for configuration, expected in (
        (ascii_configuration, ""),
        (replace(_configuration(), name_codec=None), None),
    ):
        cleared = update_holiday_values(
            period, period.start, period.end, "  ", configuration, UTC
        )
        assert cleared.name == expected


@pytest.mark.parametrize("summary", ["", " ", "\t "])
def test_an_empty_holiday_name_asks_for_the_default_name(summary: str) -> None:
    """R-20: an empty name is sent as "" where a name format is reported."""
    created = create_holiday_values(
        date(2030, 8, 1), date(2030, 8, 2), summary, _configuration(), UTC
    )
    assert created.name == "" and created.as_payload()["name"] == ""
    without = create_holiday_values(
        date(2030, 8, 1),
        date(2030, 8, 2),
        summary,
        replace(_configuration(), name_codec=None),
        UTC,
    )
    assert without.name is None and without.as_payload()["name"] is None
    period = HolidayPeriod(
        start=datetime(2030, 8, 1, 8, tzinfo=UTC),
        end=datetime(2030, 8, 8, 18, tzinfo=UTC),
        identifier="7",
        name="Test",
        write_values=_values(),
    )
    updated = update_holiday_values(
        period, period.start, period.end, summary, _configuration(), UTC
    )
    assert updated.name == "" and updated.as_payload()["name"] == ""
    # A name that is only kept is never sent as null.
    kept = update_holiday_values(
        period,
        period.start,
        period.end,
        summary,
        _configuration(),
        UTC,
        change_name=False,
    )
    assert kept.name == "VGVzdA=="


@pytest.mark.parametrize("stored", [None, "", "missing"])
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_a_default_name_is_confirmed_when_read_back_empty(
    stored: str | None, operation: str
) -> None:
    """P08.3: null, an empty text or no name at all confirm the default
    name; one POST or PUT, never repeated."""
    values = replace(_values(), name=None)
    readback = {"id": 8 if operation == "create" else 7, **values.as_payload()}
    if stored == "missing":
        del readback["name"]
    else:
        readback["name"] = stored
    final = Resource(path=HOLIDAY_LIST_PATH, value=[readback], has_value=True)
    client = AsyncMock()
    previous = _resource(7, _values())
    service = HolidayWriteService(client, sleep=AsyncMock())
    if operation == "create":
        client.get_resource.side_effect = [
            Resource(path=HOLIDAY_LIST_PATH, has_values=True),
            final,
        ]
        result = await service.async_create(
            "gateway-one", {}, values, fallback_timezone=UTC
        )
        assert client.create_holiday_period.await_args.args[1]["name"] is None
        client.create_holiday_period.assert_awaited_once()
    else:
        client.get_resource.side_effect = [previous, final]
        result = await service.async_update(
            "gateway-one",
            {HOLIDAY_LIST_PATH: previous},
            7,
            values,
            fallback_timezone=UTC,
        )
        assert client.update_holiday_period.await_args.args[2]["name"] is None
        client.update_holiday_period.assert_awaited_once()
    assert result is final


@pytest.mark.parametrize("operation", ["create", "update"])
async def test_a_default_text_read_back_is_not_taken_as_confirmed(
    operation: str,
) -> None:
    """P08.3: should the gateway store a text of its own instead, the change
    is reported as not confirmed and is not sent again."""
    values = replace(_values(), name=None)
    other = _resource(
        8 if operation == "create" else 7, replace(values, name="SG9saWRheQ==")
    )
    client = AsyncMock()
    previous = _resource(7, _values())
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed):
        if operation == "create":
            client.get_resource.side_effect = [
                Resource(path=HOLIDAY_LIST_PATH, has_values=True),
                other,
                other,
                other,
            ]
            await service.async_create("gateway-one", {}, values, fallback_timezone=UTC)
        else:
            client.get_resource.side_effect = [previous, other, other, other]
            await service.async_update(
                "gateway-one",
                {HOLIDAY_LIST_PATH: previous},
                7,
                values,
                fallback_timezone=UTC,
            )
    assert (
        client.create_holiday_period.await_count
        + client.update_holiday_period.await_count
        == 1
    )


@pytest.mark.parametrize("summary", ["x" * 81, "bad\x00name"])
def test_invalid_holiday_names_are_rejected(summary: str) -> None:
    with pytest.raises(WriteValidationError, match="Holiday name"):
        create_holiday_values(
            date(2030, 8, 1),
            date(2030, 8, 2),
            summary,
            _configuration(),
            UTC,
        )


def test_cloud_name_limit_is_enforced() -> None:
    configuration = HolidayWriteConfiguration(
        date_time_mode="dateTime",
        assigned_to=("hc1",),
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        thermal_disinfection=None,
        fix_temperature=17.0,
        name_codec=HolidayNameCodec("BASE64", "UTF8", 4),
        heating_modes=("FIX_TEMPERATURE",),
        dhw_modes=("OFF",),
        ventilation_modes=(),
        thermal_disinfection_modes=(),
        fix_temperature_min=10.0,
        fix_temperature_max=25.0,
    )
    with pytest.raises(WriteValidationError, match="must not exceed 4"):
        create_holiday_values(
            date(2030, 8, 1), date(2030, 8, 2), "Long name", configuration, UTC
        )


def test_snapshot_resource_extraction_is_bounded_to_holiday_paths() -> None:
    holiday = Resource(path=HOLIDAY_LIST_PATH)
    resources = holiday_resources_from_snapshots(
        {
            HOLIDAY_LIST_PATH: SimpleNamespace(resource=holiday, available=True),
            "/private": SimpleNamespace(
                resource=Resource(path="/private"), available=True
            ),
            "/missing": SimpleNamespace(resource=None, available=True),
        }
    )

    assert resources == {HOLIDAY_LIST_PATH: holiday}


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2030, 1, 1, 8, 1), datetime(2030, 1, 2, 8, 0)),
        (datetime(2030, 1, 2, 8, 0), datetime(2030, 1, 1, 8, 0)),
        (date(2030, 1, 1), datetime(2030, 1, 2, 8, 0)),
    ],
)
def test_invalid_calendar_times_are_rejected(
    start: date | datetime, end: date | datetime
) -> None:
    with pytest.raises(WriteValidationError):
        create_holiday_values(start, end, "Holiday", _configuration(), UTC)


@pytest.mark.parametrize(
    "changed",
    [
        {"heating_modes": ("ECO",)},
        {"dhw_modes": ("LOW",)},
        {"fix_temperature_min": 18.0},
    ],
)
def test_creation_rejects_defaults_missing_from_advertised_contract(changed):
    from dataclasses import replace
    from datetime import UTC, datetime

    configuration = replace(_configuration(), **changed)
    with pytest.raises(WriteValidationError):
        create_holiday_values(
            datetime(2030, 8, 1, tzinfo=UTC),
            datetime(2030, 8, 2, tzinfo=UTC),
            "Holiday",
            configuration,
            UTC,
        )


async def test_holiday_service_rechecks_modes_before_sending_create_or_update():
    from custom_components.bosch_buderus_heating.holidays import (
        HOLIDAY_CONFIGURATION_PATH,
    )

    config = Resource(
        path=HOLIDAY_CONFIGURATION_PATH,
        value={
            "values": {
                "date": {"allowedValues": ["dateTime"]},
                "assignedTo": {"allowedValues": ["hc1", "dhw1"]},
                "heatingMode": {"allowedValues": ["ECO", "VendorMode"]},
                "dhwMode": {"allowedValues": ["LOW"]},
            }
        },
        has_value=True,
    )
    empty = Resource(path=HOLIDAY_LIST_PATH, value=[], has_value=True)
    client = AsyncMock()
    service = HolidayWriteService(client, sleep=AsyncMock())
    resources = {HOLIDAY_LIST_PATH: empty, HOLIDAY_CONFIGURATION_PATH: config}
    with pytest.raises(WriteValidationError):
        await service.async_create(
            "gateway-one", resources, _values(), fallback_timezone=UTC
        )
    client.create_holiday_period.assert_not_awaited()
    values = replace(
        _values(), heating_mode="VendorMode", dhw_mode="LOW", thermal_disinfection=None
    )
    client.get_resource.side_effect = [empty, _resource(8, values)]
    await service.async_create("gateway-one", resources, values, fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once_with(
        "gateway-one", values.as_payload()
    )
    resources[HOLIDAY_LIST_PATH] = _resource(8, values)
    client.get_resource.side_effect = [_resource(8, values)]
    with pytest.raises(WriteValidationError):
        await service.async_update(
            "gateway-one",
            resources,
            8,
            replace(values, dhw_mode="OFF"),
            fallback_timezone=UTC,
            expected=values,
        )
    client.update_holiday_period.assert_not_awaited()
    desired = replace(values, heating_mode="ECO")
    client.get_resource.side_effect = [_resource(8, values), _resource(8, desired)]
    await service.async_update(
        "gateway-one", resources, 8, desired, fallback_timezone=UTC, expected=values
    )
    client.update_holiday_period.assert_awaited_once_with(
        "gateway-one", 8, desired.as_payload()
    )


@pytest.mark.parametrize(
    "changed",
    [
        {"assigned_to": ()},
        {"heating_mode": "unoffered"},
        {"fix_temperature": float("nan")},
        {"fix_temperature": 40},
    ],
)
def test_holiday_contract_rejects_invalid_choices(changed):
    from custom_components.bosch_buderus_heating.holiday_writes import (
        validate_holiday_values,
    )

    values = replace(_values(), ventilation_mode="OFF", **changed)
    with pytest.raises(WriteValidationError):
        validate_holiday_values(values, _configuration())


def _connection_error(kind: str) -> Exception:
    """C36: errors of a request that never reached the cloud."""
    import aiohttp

    from custom_components.bosch_buderus_heating.pointt import RequestTimeout as Timeout

    if kind == "connect":
        error: Exception = ServiceUnavailable()
        error.__cause__ = aiohttp.ClientConnectorError(
            SimpleNamespace(host="cloud", port=443, ssl=True), OSError(101, "down")
        )
    else:
        error = Timeout("connect timeout")
        error.__cause__ = aiohttp.ConnectionTimeoutError()
    return error


@pytest.mark.parametrize("kind", ["connect", "connect_timeout", "400", "422"])
async def test_final_refusal_or_unsent_post_releases_the_creation_block(kind):
    from custom_components.bosch_buderus_heating.pointt import UnexpectedHttpStatus

    error = (
        UnexpectedHttpStatus(int(kind)) if kind.isdecimal() else _connection_error(kind)
    )
    client = AsyncMock()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.get_resource.return_value = empty
    client.create_holiday_period.side_effect = error
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(type(error)):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    assert client.get_resource.await_count == 1  # preflight only, no read-back
    # Corrected data are sent: exactly one new POST, then confirmed.
    corrected = replace(_values(), start_date="2030-08-02T08:00:00")
    client.create_holiday_period.side_effect = None
    client.get_resource.side_effect = [empty, _resource(7, corrected)]
    await service.async_create("gateway-one", {}, corrected, fallback_timezone=UTC)
    assert client.create_holiday_period.await_count == 2
    assert client.create_holiday_period.await_args.args[1] == corrected.as_payload()


@pytest.mark.parametrize(
    "error",
    [
        ServiceUnavailable(503),
        RequestTimeout(),
        ServiceUnavailable(),  # connection lost without a known phase
    ],
)
async def test_unknown_outcome_keeps_blocking_a_second_post(error):
    from custom_components.bosch_buderus_heating.pointt import UnexpectedHttpStatus

    client = AsyncMock()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.get_resource.return_value = empty
    client.create_holiday_period.side_effect = error
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()
    # A redirect is no final refusal either.
    client.create_holiday_period.side_effect = UnexpectedHttpStatus(302)
    service = HolidayWriteService(client, sleep=AsyncMock())
    with pytest.raises(UnexpectedHttpStatus):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    assert client.create_holiday_period.await_count == 2


@pytest.mark.parametrize("appeared", [False, True])
async def test_creation_block_ends_ten_minutes_after_an_unresolved_post(appeared):
    now = [1000.0]
    client = AsyncMock()
    empty = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.get_resource.return_value = empty
    client.create_holiday_period.side_effect = ServiceUnavailable(504)
    service = HolidayWriteService(client, sleep=AsyncMock(), clock=lambda: now[0])
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)

    now[0] += 599
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()

    now[0] += 1
    client.create_holiday_period.side_effect = None
    late = _resource(7, _values())
    if appeared:
        # The first request did create it after all: never a second POST.
        client.get_resource.return_value = late
        assert (
            await service.async_create(
                "gateway-one", {}, _values(), fallback_timezone=UTC
            )
            is late
        )
        client.create_holiday_period.assert_awaited_once()
    else:
        client.get_resource.side_effect = [empty, empty, late]
        assert (
            await service.async_create(
                "gateway-one", {}, _values(), fallback_timezone=UTC
            )
            is late
        )
        assert client.create_holiday_period.await_count == 2
    assert "gateway-one" not in service._pending_creations


async def test_expired_block_with_an_invalid_list_stays_in_place():
    now = [0.0]
    client = AsyncMock()
    client.get_resource.return_value = Resource(path=HOLIDAY_LIST_PATH, has_values=True)
    client.create_holiday_period.side_effect = RequestTimeout()
    service = HolidayWriteService(client, sleep=AsyncMock(), clock=lambda: now[0])
    with pytest.raises(HolidayWriteNotConfirmed):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    now[0] = 3600
    client.get_resource.return_value = Resource(path=HOLIDAY_LIST_PATH)
    with pytest.raises(WriteValidationError, match="incomplete"):
        await service.async_create("gateway-one", {}, _values(), fallback_timezone=UTC)
    client.create_holiday_period.assert_awaited_once()
    assert "gateway-one" in service._pending_creations
