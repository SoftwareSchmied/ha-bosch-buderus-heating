"""P18.3: the daily and monthly electricity use of additional-cloud devices."""

import asyncio
import json
import math
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.bacon import history
from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.history import (
    FAMILIES,
    MAX_REQUESTS,
    DeviceHistory,
    HistoryState,
    answer_page,
    day_of,
    merge_days,
    parse_records,
    run_cycle,
)
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.pointt.transport import RateLimitBackoff
from tests.test_bacon_contracts import provider, token
from tests.test_bacon_session import emit, environment
from tests.test_pointt_transport_and_client import serve

RAC = FAMILIES["rac"]
HPWH = FAMILIES["hpwh"]
DHW = FAMILIES["dhw"]
EPOCH = date(1970, 1, 1)
RAC_FIELDS = {
    "heat": "totalElectricalEnergyConsumptionHeat",
    "cool": "totalElectricalEnergyConsumptionCool",
    "dry": "totalElectricalEnergyConsumptionDry",
    "fan": "totalElectricalEnergyConsumptionFan",
}


def midnight(day, offset=60):
    """The time of local midnight of a day at a UTC offset in minutes."""
    return (day - EPOCH).days * 86400 - offset * 60


def rac_item(day, offset=60, **values):
    item = {"timestamp": midnight(day, offset)}
    item.update({RAC_FIELDS[key]: value for key, value in values.items()})
    return item


# --- day of a record -------------------------------------------------------


@pytest.mark.parametrize("offset", [60, 120, 330, -300, -570, 0, 840])
def test_local_midnight_and_a_utc_label_give_the_same_day(offset):
    day = date(2026, 11, 24)
    assert day_of(midnight(day, offset), offset) == day
    # The same day labelled at midnight UTC.
    if -720 < offset < 720:
        assert day_of(midnight(day, 0), offset) == day
    # A summer time hour later or earlier keeps the day.
    assert day_of(midnight(day, offset) + 3600, offset) == day
    assert day_of(midnight(day, offset) - 3600, offset) == day


@pytest.mark.parametrize("stamp", [None, True, "1764000000", -1, 5e9, math.nan])
def test_no_day_without_a_valid_time(stamp):
    assert day_of(stamp, 60) is None


# --- answers ---------------------------------------------------------------


def body(items, token=None, alias="dailyExtendedConsumptions"):
    return {"data": {alias: {"items": items, "nextToken": token}}}


def test_an_answer_gives_items_and_the_next_token():
    assert answer_page(body([1], 5), "dailyExtendedConsumptions") == ([1], 5)
    assert answer_page(body([], None), "dailyExtendedConsumptions") == ([], None)
    for bad in (True, -1, "5", 1.5):
        assert answer_page(body([], bad), "dailyExtendedConsumptions")[1] is None


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        {"data": None},
        {"data": {"other": {"items": []}}},
        body(None),
        body({"a": 1}),
    ],
)
def test_an_unusable_answer_is_invalid(answer):
    with pytest.raises(BaconError, match="invalid_history"):
        answer_page(answer, "dailyExtendedConsumptions")


@pytest.mark.parametrize(
    ("errors", "category"),
    [
        ([{"message": "Validation error"}], "query_rejected"),
        (
            [
                {
                    "message": "Validation error of type FieldUndefined: Field "
                    "'dhwConsumptions' in type 'Query' is undefined"
                }
            ],
            "query_rejected",
        ),
        ([{"errorType": "ValidationError"}], "query_rejected"),
        ([{"extensions": {"classification": "InvalidSyntax"}}], "query_rejected"),
        # X80: anything else is temporary and retried later.
        ([{"message": "x"}], "history_error"),
        ([{"errorType": "ExecutionTimeout", "message": "timed out"}], "history_error"),
        ([{"errorType": "Lambda:Unhandled"}], "history_error"),
        (["text"], "history_error"),
    ],
)
def test_only_a_schema_error_answer_is_a_refused_query(errors, category):
    refused = {"data": None, "errors": errors}
    with pytest.raises(BaconError, match=f"^{category}$"):
        answer_page(refused, "dhwConsumptions")
    partial = {"data": {"dhwConsumptions": None}, "errors": errors}
    with pytest.raises(BaconError, match=f"^{category}$"):
        answer_page(partial, "dhwConsumptions")


def test_invalid_values_leave_the_value_out_and_are_counted():
    day = date(2026, 11, 20)
    items = [
        rac_item(day, heat=1.5, cool=None, dry=-1, fan=1000.5),
        rac_item(day + timedelta(days=1), heat=math.nan, cool=True, dry=0, fan=2),
        rac_item(day + timedelta(days=2), heat=1000, cool=0.25, dry=0, fan=0),
        {"timestamp": None, RAC_FIELDS["heat"]: 1},
        "item",
        rac_item(day + timedelta(days=40), heat=1),  # outside: ignored
    ]
    parsed = parse_records(
        items,
        RAC,
        offset_minutes=60,
        first=day,
        last=day + timedelta(days=30),
        monthly=False,
    )
    assert parsed.values == {
        day: {"rac_electricity_heating": 1.5},
        day + timedelta(days=1): {
            "rac_electricity_dry": 0.0,
            "rac_electricity_fan": 2.0,
        },
        day + timedelta(days=2): {
            "rac_electricity_heating": 1000.0,
            "rac_electricity_cooling": 0.25,
            "rac_electricity_dry": 0.0,
            "rac_electricity_fan": 0.0,
        },
    }
    assert parsed.invalid == 7


def test_a_day_given_twice_with_other_values_is_left_out():
    day = date(2026, 11, 20)
    items = [
        rac_item(day, heat=1, cool=0, dry=0, fan=0),
        rac_item(day, heat=2, cool=0, dry=0, fan=0),
        rac_item(day + timedelta(days=1), heat=1, cool=0, dry=0, fan=0),
        rac_item(day + timedelta(days=1), heat=1, cool=0, dry=0, fan=0),
        rac_item(day, heat=1, cool=0, dry=0, fan=0),
    ]
    parsed = parse_records(
        items,
        RAC,
        offset_minutes=60,
        first=day,
        last=day + timedelta(days=5),
        monthly=False,
    )
    assert list(parsed.values) == [day + timedelta(days=1)]
    assert parsed.invalid == 2


def test_months_are_taken_on_their_first_day_only():
    items = [
        {"timestamp": midnight(date(2025, 3, 1)), "totalEnergyConsumption": 40},
        {"timestamp": midnight(date(2025, 3, 2)), "totalEnergyConsumption": 1},
        {"timestamp": midnight(date(2025, 4, 1)), "totalEnergyConsumption": 31000},
        {"timestamp": midnight(date(2025, 5, 1)), "totalEnergyConsumption": 31001},
    ]
    parsed = parse_records(
        items,
        HPWH,
        offset_minutes=60,
        first=date(2025, 1, 1),
        last=date(2025, 12, 31),
        monthly=True,
    )
    assert parsed.values == {
        date(2025, 3, 1): {"hpwh_electricity": 40.0},
        date(2025, 4, 1): {"hpwh_electricity": 31000.0},
    }
    assert parsed.invalid == 2


# --- sums --------------------------------------------------------------------


def days(start, *values, slug="hpwh_electricity"):
    return {
        start + timedelta(days=i): ({slug: v} if v is not None else {})
        for i, v in enumerate(values)
    }


def test_three_days_give_three_rows_with_a_rising_sum_and_never_today():
    state = HistoryState(window_start=date(2026, 1, 1))
    today = date(2026, 11, 26)
    rows = merge_days(state, days(date(2026, 11, 23), 1.5, 2.0, 0.5, 9.0), today)
    assert rows == {
        "hpwh_electricity": [
            (date(2026, 11, 23), 1.5, 1.5),
            (date(2026, 11, 24), 2.0, 3.5),
            (date(2026, 11, 25), 0.5, 4.0),
        ]
    }
    assert state.last_day == date(2026, 11, 25) and state.imported_days == 3


def test_a_changed_recent_day_recalculates_the_following_sums():
    state = HistoryState(window_start=date(2026, 1, 1))
    today = date(2026, 11, 26)
    merge_days(state, days(date(2026, 11, 22), 1, 1, 1, 1), today)
    rows = merge_days(state, days(date(2026, 11, 24), 3, 1), today)
    assert rows == {
        "hpwh_electricity": [
            (date(2026, 11, 24), 3, 5.0),
            (date(2026, 11, 25), 1, 6.0),
        ]
    }
    # Unchanged days write nothing.
    assert merge_days(state, days(date(2026, 11, 22), 1, 1, 3, 1), today) == {}
    assert state.imported_days == 4


def test_a_day_outside_the_recalculation_window_is_left_alone():
    state = HistoryState(window_start=date(2026, 1, 1))
    today = date(2026, 11, 26)
    merge_days(state, days(date(2026, 9, 1), *([1.0] * 60)), today)
    assert sum(state.base.values()) == 29.0 and len(state.recent) == 31
    assert merge_days(state, days(date(2026, 9, 1), 50.0), today) == {}
    rows = merge_days(state, days(date(2026, 10, 30), 2.0), today)
    # 29 days in the base, 30 recent days before it, then the changed day.
    assert rows["hpwh_electricity"][0] == (date(2026, 10, 30), 2.0, 61.0)


def test_a_statistic_starts_with_its_first_value_above_zero():
    state = HistoryState(window_start=date(2026, 1, 1))
    today = date(2026, 11, 26)
    rows = merge_days(state, days(date(2026, 11, 20), 0, 0, 2, 0), today)
    assert rows == {
        "hpwh_electricity": [
            (date(2026, 11, 22), 2, 2.0),
            (date(2026, 11, 23), 0, 2.0),
        ]
    }
    # A statistic that never has a value above zero gets no row.
    other = HistoryState(window_start=date(2026, 1, 1))
    assert merge_days(other, days(date(2026, 11, 20), 0, 0), today) == {}


def test_days_up_to_the_floor_are_never_written_again():
    state = HistoryState(window_start=date(2026, 1, 1), floor=date(2026, 11, 23))
    rows = merge_days(
        state, days(date(2026, 11, 22), 4.0, 4.0, 1.0), date(2026, 11, 26)
    )
    assert rows == {"hpwh_electricity": [(date(2026, 11, 24), 1.0, 1.0)]}


def test_months_only_before_the_days_and_only_once():
    state = HistoryState(window_start=date(2025, 10, 1))
    months = {
        date(2025, 8, 1): {"hpwh_electricity": 10.0},
        date(2025, 9, 1): {"hpwh_electricity": 0.0},
        date(2025, 10, 1): {"hpwh_electricity": 99.0},  # has days
    }
    rows = history.merge_months(state, months)
    assert rows == {
        "hpwh_electricity": [
            (date(2025, 8, 1), 10.0, 10.0),
            (date(2025, 9, 1), 0.0, 10.0),
        ]
    }
    assert state.imported_months == 2
    # Once a day is written, no month comes any more.
    merge_days(state, days(date(2025, 10, 1), 1.0), date(2026, 11, 26))
    assert (
        history.merge_months(state, {date(2025, 7, 1): {"hpwh_electricity": 5.0}}) == {}
    )


# --- cycles --------------------------------------------------------------------


class Service:
    """A history service in memory: items per query, pages of ``page`` items."""

    def __init__(self, daily=None, monthly=None, page=40, offset=60):
        self.daily = daily or {}
        self.monthly = monthly or {}
        self.page = page
        self.offset = offset
        self.calls = []
        self.refuse = set()
        self.loop_token = False

    async def fetch(self, query, interval, first, last, token):
        self.calls.append((query.operation, interval, first, last, token))
        if (query.operation, interval) in self.refuse:
            raise BaconError("query_rejected")
        source = self.monthly if interval == "MONTHLY" else self.daily
        found = [
            {"timestamp": midnight(day, self.offset), **values}
            for day, values in sorted(source.items())
            if first <= day <= last
        ]
        chunk = found[token : token + self.page]
        following = token + self.page if token + self.page < len(found) else None
        if self.loop_token and following is not None:
            following = 1
        return chunk, following


def hpwh_days(first, last, value=1.0):
    count = (last - first).days + 1
    return {
        first + timedelta(days=i): {"totalEnergyConsumption": value}
        for i in range(count)
    }


async def cycles(state, service, today, family=HPWH, rounds=1):
    written = []
    results = []
    for _ in range(rounds):
        results.append(
            await run_cycle(
                state,
                family,
                service.fetch,
                written.append,
                today=today,
                offset_minutes=60,
            )
        )
    return written, results


def flatten(written, slug="hpwh_electricity"):
    return [row for rows in written for row in rows.get(slug, [])]


async def test_two_years_give_months_then_days_and_a_monotone_sum():
    today = date(2026, 11, 26)
    service = Service(
        daily=hpwh_days(date(2024, 11, 1), date(2026, 11, 26), 1.0),
        monthly={date(2024, m, 1): {"totalEnergyConsumption": 30.0} for m in (11, 12)}
        | {date(2025, m, 1): {"totalEnergyConsumption": 30.0} for m in range(1, 13)},
    )
    state = HistoryState()
    written, results = await cycles(state, service, today, rounds=4)
    # The days begin on the first of the month 400 days back.
    assert state.window_start == date(2025, 10, 1)
    rows = flatten(written)
    months = [row for row in rows if row[0] < state.window_start]
    daily = [row for row in rows if row[0] >= state.window_start]
    assert [row[0] for row in months] == [
        date(2024, 11, 1),
        date(2024, 12, 1),
        *[date(2025, m, 1) for m in range(1, 10)],
    ]
    assert all(row[1] == 30.0 for row in months)
    assert daily[0][0] == date(2025, 10, 1) and daily[-1][0] == date(2026, 11, 25)
    # No month has both; the sum only rises.
    month_keys = {(row[0].year, row[0].month) for row in months}
    assert not month_keys & {(row[0].year, row[0].month) for row in daily}
    sums = [row[2] for row in sorted(rows)]
    assert sums == sorted(sums) and sums[-1] == 11 * 30.0 + len(daily) * 1.0
    # At most eight requests a cycle, months included.
    assert all(result.requests <= MAX_REQUESTS for result in results)
    assert results[0].reason == "request_budget_reached"
    assert state.imported_months == 11 and state.months_done
    monthly = [call for call in service.calls if call[1] == "MONTHLY"]
    assert len(monthly) == 1
    assert monthly[0][2] == date(2015, 10, 1) and monthly[0][3] == date(2025, 9, 30)


async def test_more_pages_than_the_budget_go_on_in_the_next_cycle():
    today = date(2026, 11, 26)
    service = Service(daily=hpwh_days(date(2025, 10, 1), date(2026, 11, 25)), page=3)
    state = HistoryState(months_done=True)
    written, results = await cycles(state, service, today, rounds=1)
    assert results[0].requests == MAX_REQUESTS
    assert results[0].reason == "request_budget_reached"
    # The incomplete chunk wrote nothing; the next cycle goes on.
    assert flatten(written) == []
    service.page = 40
    written, results = await cycles(state, service, today, rounds=3)
    assert flatten(written)[-1][0] == date(2026, 11, 25)


def ten_years_of_months(value=10.0):
    """120 months before the daily window of 2026-11-26 (2025-10-01)."""
    return {
        history.add_months(date(2015, 10, 1), i): {"totalEnergyConsumption": value}
        for i in range(120)
    }


async def test_more_month_pages_than_the_budget_go_on_from_the_stored_token():
    """X46: twelve month pages and eight requests a cycle: the next cycle
    goes on with the stored token (also after a restart), never from 0."""
    today = date(2026, 11, 26)
    service = Service(
        daily=hpwh_days(date(2025, 10, 1), date(2026, 11, 25)),
        monthly=ten_years_of_months(),
        page=10,
    )
    state = HistoryState()
    written, results = await cycles(state, service, today)
    assert results[0].reason == "request_budget_reached"
    assert not state.months_done and state.months_token == 80
    assert len(state.months_read) == 80 and flatten(written) == []
    # A restart in between keeps where the months stand.
    stored = json.loads(json.dumps(state.to_dict()))
    state = HistoryState.from_dict(stored)
    assert state.months_token == 80 and len(state.months_read) == 80
    written, _ = await cycles(state, service, today)
    monthly = [call[4] for call in service.calls if call[1] == "MONTHLY"]
    assert monthly == list(range(0, 120, 10))
    months = [row for row in flatten(written) if row[0] < date(2025, 10, 1)]
    assert len(months) == 120 and state.imported_months == 120
    assert months[-1][2] == 1200.0
    assert state.months_done and state.months_read == {}
    assert state.months_token is None
    # The days follow and go on from the sum of the months.
    service.page = 40
    more, _ = await cycles(state, service, today, rounds=3)
    rows = flatten(written) + flatten(more)
    sums = [row[2] for row in sorted(rows)]
    assert sums == sorted(sums) and rows[-1][0] == date(2026, 11, 25)
    assert not any(call[1] == "MONTHLY" for call in service.calls[12:])


@pytest.mark.parametrize("category", ["query_rejected", "invalid_history"])
async def test_a_failing_stored_token_starts_once_after_the_months_read(category):
    """X46: a stored token the service no longer takes: the month query
    starts once from its first page again, from the month after the last one
    read, and no month is counted twice."""
    today = date(2026, 11, 26)
    service = Service(monthly=ten_years_of_months(), page=10)
    state = HistoryState()
    await cycles(state, service, today)
    assert state.months_token == 80
    last_read = max(state.months_read)
    taken = service.fetch

    async def stale(query, interval, first, last, token):
        if interval == "MONTHLY" and token == 80:
            service.calls.append((query.operation, interval, first, last, token))
            raise BaconError(category)
        return await taken(query, interval, first, last, token)

    service.fetch = stale
    service.calls.clear()
    written, _ = await cycles(state, service, today)
    monthly = [(call[2], call[4]) for call in service.calls if call[1] == "MONTHLY"]
    assert monthly[0] == (date(2015, 10, 1), 80)
    assert monthly[1] == (history.add_months(last_read, 1), 0)
    months = [row for row in flatten(written) if row[0] < date(2025, 10, 1)]
    assert len(months) == 120 == len({row[0] for row in months})
    assert state.months_done and not state.months_refused


async def test_tokens_that_keep_failing_never_stall_the_months():
    """X46: every stored token fails; each new start reads a page, which
    allows the next new start, so the months still finish and the days
    follow (no endless retry with the same token)."""
    today = date(2026, 11, 26)
    service = Service(
        daily=hpwh_days(date(2026, 10, 1), date(2026, 11, 25)),
        monthly=ten_years_of_months(),
        page=10,
    )
    state = HistoryState()
    await cycles(state, service, today)
    taken = service.fetch

    async def stale(query, interval, first, last, token):
        if interval == "MONTHLY" and token:
            raise BaconError("history_error", 0)
        return await taken(query, interval, first, last, token)

    service.fetch = stale
    written, _ = await cycles(state, service, today, rounds=6)
    months = [row for row in flatten(written) if row[0] < date(2025, 10, 1)]
    assert len(months) == 120 == len({row[0] for row in months})
    assert state.months_done and flatten(written)[-1][0] == date(2026, 11, 25)


async def test_a_stored_token_is_sent_with_the_start_of_its_query():
    """X46: a query that began after the months read issues its own tokens;
    after a restart such a token goes out with that query's first month."""
    today = date(2026, 11, 26)
    service = Service(monthly=ten_years_of_months(), page=10)
    state = HistoryState(
        window_start=date(2025, 10, 1),
        cursor=date(2025, 10, 1),
        months_read={
            history.add_months(date(2015, 10, 1), i): {"hpwh_electricity": 10.0}
            for i in range(30)
        },
    )
    await cycles(state, service, today)
    started = history.add_months(date(2015, 10, 1), 30)
    assert state.months_token == 80 and state.months_start == started
    state = HistoryState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert state.months_start == started
    service.calls.clear()
    written, _ = await cycles(state, service, today)
    assert service.calls[0][2:] == (started, date(2025, 9, 30), 80)
    months = [row for row in flatten(written) if row[0] < date(2025, 10, 1)]
    assert len(months) == 120 == len({row[0] for row in months})


async def test_a_repeated_next_token_ends_the_cycle():
    service = Service(daily=hpwh_days(date(2025, 10, 1), date(2026, 11, 25)), page=5)
    service.loop_token = True
    state = HistoryState(months_done=True)
    _written, results = await cycles(state, service, date(2026, 11, 26))
    assert results[0].reason == "next_token_repeated"
    assert results[0].requests == 2
    assert state.reason == "next_token_repeated"


async def test_a_refused_month_query_keeps_the_days():
    service = Service(daily=hpwh_days(date(2026, 10, 1), date(2026, 11, 25)))
    service.refuse.add(("getDhwConsumptions", "MONTHLY"))
    state = HistoryState()
    written, _results = await cycles(
        state, service, date(2026, 11, 26), family=DHW, rounds=3
    )
    assert state.months_refused and state.months_done
    assert flatten(written, "dhw_energy")[-1][0] == date(2026, 11, 25)
    # A refused day query ends the cycle with that answer.
    service.refuse.add(("getDhwConsumptions", "DAILY"))
    with pytest.raises(BaconError, match="query_rejected"):
        await cycles(HistoryState(), service, date(2026, 11, 26), family=DHW)


async def test_each_family_asks_its_own_query():
    for family, operation in (
        (RAC, "getRacDailyExtendedConsumptions"),
        (HPWH, "getHpwhConsumptions"),
        (DHW, "getDhwConsumptions"),
    ):
        service = Service()
        await cycles(
            HistoryState(months_done=True), service, date(2026, 11, 26), family
        )
        assert {call[0] for call in service.calls} == {operation}
    service = Service()
    await cycles(HistoryState(), service, date(2026, 11, 26), RAC)
    assert service.calls[0][:2] == ("getRacMonthlyExtendedConsumptions", "MONTHLY")


async def test_a_restart_reads_only_the_recalculation_window_again():
    today = date(2026, 11, 26)
    service = Service(daily=hpwh_days(date(2025, 10, 1), date(2026, 11, 25)))
    state = HistoryState(months_done=True)
    await cycles(state, service, today, rounds=3)
    stored = json.loads(json.dumps(state.to_dict()))
    restored = HistoryState.from_dict(stored)
    assert restored.to_dict() == state.to_dict()
    service.calls.clear()
    written, _ = await cycles(restored, service, today)
    assert service.calls[0][2] == date(2026, 10, 26)
    # Nothing changed: no row is written twice.
    assert flatten(written) == []
    assert restored.imported_days == state.imported_days


@pytest.mark.parametrize(
    "stored",
    [None, [], {"version": 2}, {"version": 1, "recent": {"2026-11-01": {}}}],
)
def test_an_unreadable_state_starts_over(stored):
    assert HistoryState.from_dict(stored).to_dict() == HistoryState().to_dict()


async def test_continuing_recorded_sums_writes_no_recorded_day_again():
    today = date(2026, 11, 26)
    state = HistoryState()
    history.continue_from(state, {"hpwh_electricity": (date(2026, 11, 20), 500.0)})
    assert state.months_done and state.cursor == date(2026, 11, 21)
    service = Service(daily=hpwh_days(date(2026, 10, 1), date(2026, 11, 25), 2.0))
    written, _ = await cycles(state, service, today)
    rows = flatten(written)
    assert rows[0] == (date(2026, 11, 21), 2.0, 502.0)
    assert rows[-1] == (date(2026, 11, 25), 2.0, 510.0)
    assert not any(call[1] == "MONTHLY" for call in service.calls)


# --- the service over HTTP ----------------------------------------------------


@pytest.mark.usefixtures("socket_enabled")
async def test_one_post_per_page_with_the_query_of_the_family():
    seen = []

    async def graphql(request):
        seen.append(await request.json())
        return web.json_response(body([], None, "dhwConsumptions"))

    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(http, provider(), url=url + "/devices")
        result = await history.fetch_page(
            client, "serial-A", HPWH.daily, {"start": 1, "interval": "DAILY"}
        )
    assert result == ([], None)
    (request,) = seen
    assert request["operationName"] == "getHpwhConsumptions"
    assert request["query"] == HPWH.daily.text
    assert "cumulateHpwhEmonRecords" in request["query"]
    assert request["variables"] == {
        "serialNumbers": ["serial-A"],
        "start": 1,
        "interval": "DAILY",
    }


def test_the_us_region_asks_its_history_service():
    posts = []

    class Response:
        status = 200
        content = SimpleNamespace(iter_chunked=None)

        def __init__(self):
            self.headers = {}

        async def __aenter__(self):
            async def chunks(_size):
                yield json.dumps(body([], None)).encode()

            self.content = SimpleNamespace(iter_chunked=chunks)
            return self

        async def __aexit__(self, *args):
            return None

    def post(url, **kwargs):
        posts.append(url)
        return Response()

    client = BaconClient(SimpleNamespace(post=post), provider())
    client.region = "us"
    asyncio.run(history.fetch_page(client, "serial-A", RAC.daily, {}))
    assert posts == ["https://history.use1.bacon.bosch-tt-cw.com/graphql"]


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(
    ("statuses", "category"),
    [
        ((401, 401), "history_rejected"),
        ((403,), "history_rejected"),
        ((404,), "history_unsupported"),
        ((405,), "history_unsupported"),
        ((500,), "service_unavailable"),
        ((429,), "rate_limited"),
    ],
)
async def test_answers_of_the_service(statuses, category):
    calls = []

    async def graphql(request):
        calls.append(request.headers["Authorization"])
        return web.Response(
            status=statuses[min(len(calls), len(statuses)) - 1],
            headers={"Retry-After": "120"},
        )

    tokens = provider()
    tokens.get_access_token.side_effect = [token(), token(signature="renewed")]
    backoff = RateLimitBackoff()
    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(http, tokens, url=url + "/devices", backoff=backoff)
        with pytest.raises(BaconError, match=category):
            await history.fetch_page(client, "serial-A", RAC.daily, {})
    assert len(calls) == len(statuses)
    assert (backoff.remaining > 0) is (category == "rate_limited")


@pytest.mark.usefixtures("socket_enabled")
async def test_a_401_renews_the_token_once_and_an_oversized_answer_is_invalid():
    calls = []

    async def graphql(request):
        calls.append(request.headers["Authorization"])
        if len(calls) == 1:
            return web.Response(status=401)
        return web.Response(body=b"[" + b" " * (128 * 1024) + b"]")

    tokens = provider()
    tokens.get_access_token.side_effect = [token(), token(signature="renewed")]
    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(http, tokens, url=url + "/devices")
        with pytest.raises(BaconError, match="invalid_history"):
            await history.fetch_page(client, "serial-A", RAC.daily, {})
    assert calls == ["Bearer " + token(), "Bearer " + token(signature="renewed")]


# --- the import of a device in Home Assistant ----------------------------------


class GraphQL:
    """A local history service: HTTP status codes and pages of synthetic days."""

    def __init__(self, items=None, statuses=None, errors=False):
        self.items = items or []
        self.statuses = list(statuses or [])
        self.errors = errors
        self.requests = []

    async def __call__(self, request):
        payload = await request.json()
        self.requests.append(payload)
        if self.statuses:
            return web.Response(
                status=self.statuses.pop(0), headers={"Retry-After": "600"}
            )
        if self.errors:
            message = self.errors if isinstance(self.errors, str) else "x"
            return web.json_response({"data": None, "errors": [{"message": message}]})
        alias = (
            "dhwConsumptions"
            if payload["operationName"] in ("getHpwhConsumptions", "getDhwConsumptions")
            else "monthlyExtendedConsumptions"
            if "Monthly" in payload["operationName"]
            else "dailyExtendedConsumptions"
        )
        variables = payload["variables"]
        found = [
            item
            for item in self.items
            if variables["start"] <= item["timestamp"] <= variables["end"]
        ]
        return web.json_response(body(found, None, alias))


def device_account(model, serial="serial-A", account=None):
    account = account or environment()
    emit(
        account,
        "topics/info",
        {"online": True, "timestamp": 5, "appliance": {"type": model}},
        serial,
    )
    return account


async def importer(hass, http, url, account, serial="serial-A", recent=False):
    hass.config.components.add("recorder")
    account.client.session = http
    account.client.url = url + "/devices"
    imported = DeviceHistory(hass, "entry", account, serial)
    with patch.object(DeviceHistory, "_last_rows", return_value={}):
        await imported.async_start()
    if recent:
        # Only the days of this month are left to read.
        imported.state.months_done = True
        imported.state.window_start = date(2026, 11, 1)
    return imported


@pytest.fixture
def statistics():
    added = []
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics",
        side_effect=lambda hass, meta, rows: added.append((meta, rows)),
    ):
        yield added


async def run(imported):
    async def empty():
        return {}

    imported._last_rows = lambda *args: empty()
    await imported.async_run()


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(
    ("statuses", "category"),
    [
        ((403,), "history_rejected"),
        ((401, 401), "history_rejected"),
        ((404,), "history_unsupported"),
        ((405,), "history_unsupported"),
    ],
)
async def test_a_refusal_stops_the_device_for_the_session(
    hass, caplog, statistics, statuses, category
):
    service = GraphQL(statuses=statuses)
    account = device_account("hpwh_vw_v1")
    tokens = account.client.tokens
    tokens.get_access_token.side_effect = None
    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        imported = await importer(hass, http, url, account)
        await run(imported)
        assert imported.stopped == category and imported._unsub is None
        await run(imported)
    assert len(service.requests) == len(statuses)
    assert caplog.text.count("does not offer the daily energy use") == 1
    assert statistics == []
    report = history.diagnostics(account.client)
    assert report["hpwh"]["stopped"] == [category]


@pytest.mark.usefixtures("socket_enabled")
async def test_an_error_answer_of_hot_water_series_stops_only_that_device(
    hass, statistics, freezer
):
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    await hass.config.async_update(time_zone="Europe/Berlin")
    refused, working = (
        GraphQL(errors="Validation error of type FieldUndefined"),
        GraphQL(items=[rac_item(date(2026, 11, 24), heat=1.0, cool=0, dry=0, fan=0)]),
    )
    account = device_account("Hot Water Series")
    device_account("cl_7000i", "serial-B", account)
    async with (
        serve([("POST", "/graphql", refused)]) as first,
        serve([("POST", "/graphql", working)]) as second,
        aiohttp.ClientSession() as http,
    ):
        water = await importer(hass, http, first, account, recent=True)
        await run(water)
        assert water.stopped == "query_rejected"
        other = BaconClient(http, provider(), url=second + "/devices")
        other.subject = "account-A"
        account.client = other
        climate = await importer(hass, http, second, account, "serial-B", recent=True)
        await run(climate)
        water.stop()
        climate.stop()
    assert climate.stopped is None
    assert {r["operationName"] for r in refused.requests} == {"getDhwConsumptions"}
    assert {r["operationName"] for r in working.requests} >= {
        "getRacDailyExtendedConsumptions"
    }
    assert [meta["statistic_id"].rsplit("_", 3)[-3:] for meta, _ in statistics] == [
        ["rac", "electricity", "heating"]
    ]


@pytest.mark.usefixtures("socket_enabled")
async def test_a_temporary_error_answer_retries_in_an_hour(hass, statistics, freezer):
    """X80: an error answer that is no schema error (here a failed data
    source) never stops the import; the next cycle an hour later imports."""
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    await hass.config.async_update(time_zone="Europe/Berlin")
    service = GraphQL(
        items=[rac_item(date(2026, 11, 24), heat=1.0, cool=0, dry=0, fan=0)],
        errors="Data source failed",
    )
    account = device_account("cl_7000i")
    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        imported = await importer(hass, http, url, account, recent=True)
        await run(imported)
        assert imported.stopped is None
        assert imported.state.reason == "history_error"
        assert imported.state.next_due == datetime(2026, 11, 26, 8, 0, tzinfo=UTC)
        assert statistics == []
        assert history.diagnostics(account.client)["rac"]["reasons"] == [
            "history_error"
        ]
        service.errors = False
        freezer.move_to(datetime(2026, 11, 26, 8, 0, tzinfo=UTC))
        await run(imported)
        imported.stop()
    assert imported.stopped is None and imported.state.reason is None
    assert [meta["statistic_id"].rsplit("_", 3)[-3:] for meta, _ in statistics] == [
        ["rac", "electricity", "heating"]
    ]


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(
    ("status", "delay"), [(429, timedelta(seconds=600)), (500, timedelta(hours=1))]
)
async def test_a_pause_waits_and_other_failures_retry_in_an_hour(
    hass, statistics, freezer, status, delay
):
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    service = GraphQL(statuses=[status])
    account = device_account("cl_7000i")
    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        imported = await importer(hass, http, url, account)
        await run(imported)
        assert imported.stopped is None
        assert imported.state.next_due == dt_util.utcnow() + delay
        imported.stop()
    assert imported.state.invalid_records == 0


@pytest.mark.usefixtures("socket_enabled")
async def test_a_device_deselected_during_a_cycle_writes_nothing(
    hass, statistics, freezer
):
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    account = device_account("cl_7000i")
    items = [rac_item(date(2026, 11, 24), heat=1.0, cool=0, dry=0, fan=0)]

    class Deselecting(GraphQL):
        deselect = True

        async def __call__(self, request):
            if self.deselect:
                account.selected = ("serial-B",)
            return await super().__call__(request)

    service = Deselecting(items=items)
    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        imported = await importer(hass, http, url, account, recent=True)
        await run(imported)
        assert service.requests and statistics == []
        assert imported.state.reason == "source_stopped", imported.state.to_dict()
        assert imported._closed and imported._unsub is None
        # Selected again: the day read in the aborted cycle is still written.
        service.deselect = False
        account.selected = ("serial-A",)
        again = await importer(hass, http, url, account, recent=True)
        await run(again)
        again.stop()
    assert again.state.reason is None, again.state.to_dict()
    assert [meta["statistic_id"].rsplit("_", 3)[-3:] for meta, _ in statistics] == [
        ["rac", "electricity", "heating"]
    ]


@pytest.mark.usefixtures("socket_enabled")
async def test_a_new_time_zone_never_writes_known_days_again(hass, statistics, freezer):
    freezer.move_to(datetime(2026, 11, 26, 7, 0, tzinfo=UTC))
    await hass.config.async_update(time_zone="Europe/Berlin")
    items = [
        rac_item(date(2026, 11, d), heat=1.0, cool=0, dry=0, fan=0)
        for d in range(20, 26)
    ]
    service = GraphQL(items=items)
    account = device_account("cl_7000i")
    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        imported = await importer(hass, http, url, account, recent=True)
        await run(imported)
        assert imported.state.last_day == date(2026, 11, 25)
        assert len(statistics) == 1 and len(statistics[0][1]) == 6
        # Another zone: the known days stay, only later days come.
        await hass.config.async_update(time_zone="America/New_York")
        items.append(rac_item(date(2026, 11, 24), heat=5.0, cool=0, dry=0, fan=0))
        service.items = items[:4] + items[6:]
        await run(imported)
        imported.stop()
    assert imported.state.floor == date(2026, 11, 25)
    assert imported.state.zone == "America/New_York"
    assert len(statistics) == 1


async def test_waiting_for_recorder_and_assignment(hass):
    account = device_account("cl_7000i")
    imported = DeviceHistory(hass, "entry", account, "serial-A")
    with patch.object(DeviceHistory, "_last_rows", return_value={}):
        await imported.async_start()
    await imported.async_run()
    assert imported.waiting == "recorder_unavailable"
    hass.config.components.add("recorder")
    account._set_membership(("serial-B",))
    await imported.async_run()
    assert imported.waiting == "not_assigned"
    imported.stop()


async def test_removing_an_entry_forgets_its_import_states(hass, hass_storage):
    """The removed entry's import states leave the memory with their file; a
    cycle that ends after the removal does not write the file again."""
    from custom_components.bosch_buderus_heating.const import DOMAIN

    stores = f"{DOMAIN}_bacon_history_stores"
    store = history._entry_store(hass, "entry-1")
    other = history._entry_store(hass, "entry-2")
    await store.save("digest", {"cursor": 1})
    await other.save("digest", {"cursor": 1})
    key = history.store_key("entry-1")
    assert key in hass_storage
    await history.async_remove_history_store(hass, "entry-1")
    assert key not in hass_storage
    assert set(hass.data[stores]) == {"entry-2"}
    await store.save("digest", {"cursor": 2})
    assert key not in hass_storage
    assert history.store_key("entry-2") in hass_storage
    again = history._entry_store(hass, "entry-1")
    assert again is not store
    assert await again.load("digest") is None


async def test_removing_an_entry_without_import_states_in_memory(hass, hass_storage):
    key = history.store_key("entry-1")
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": {}}
    await history.async_remove_history_store(hass, "entry-1")
    assert key not in hass_storage
