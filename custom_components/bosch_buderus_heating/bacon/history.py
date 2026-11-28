"""P18.3: daily and monthly electricity use of additional-cloud devices.

For each selected air conditioner and water heater of the additional cloud
the history service of its region is asked for the electricity use per day,
and for older months without days per month, and every value is added as an
external statistic of Home Assistant's recorder: one row per day at local
midnight (one per month on its first day for the older months), the value as
the state and the running sum as the sum, in kWh. Nothing becomes the state
of an entity, and nothing is added to the energy dashboard by itself.

Load on the cloud, per device: a cycle 15 minutes after the start and then
every 3 hours, at most ``MAX_REQUESTS`` requests per cycle, months included;
a first filling reaches back ``FIRST_FILL_DAYS`` days (from the first day of
that month) and is spread over cycles. X46: a month query with more pages goes
on in the next cycle with the token of its next page, kept in the state.
Every cycle reads the last ``RECOMPUTE_DAYS`` days again, so a day the
service changes later is recalculated. Requests share the slot and the token
of the other cloud requests and the pause of this cloud (X108: apart from the
heating cloud's); a 401 renews the token once.

The import of a device stops for the session when the service refuses it
(403, a second 401, 404, 405 or a schema error answer to its query), logged
once; the other devices go on. Any other error answer is retried an hour
later. Where an import stands is stored privately per entry
under a keyed digest of the device (``async_gateway_digest``), never its
identifier. An empty state first reads the last recorded row of each
statistic and continues from there, so no sum runs backwards and no day is
counted twice.

Expected, untested on a real device: the amounts are taken as kWh.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from typing import TYPE_CHECKING, Any, Final, Literal
from weakref import WeakKeyDictionary

import aiohttp
from homeassistant.core import (
    CALLBACK_TYPE,
    HomeAssistant,
    async_get_hass,
    callback,
)
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ..const import DOMAIN
from ..ha_compat import device_by_identifier
from ..json_answer import load_answer
from ..log_helpers import log_failure
from ..name_translations import name_part
from ..rrc_energy_statistics import async_gateway_digest, day_start, row_day
from . import dhw, rac
from .client import BaconClient
from .models import MAX_BYTES, USER_AGENT, BaconError, device_key, identifier
from .rac_energy import graphql_url, schema_refusal

if TYPE_CHECKING:
    from ..platform_scope import PlatformScope
    from .access import BaconAccess

_LOGGER = logging.getLogger(__name__)

CADENCE: Final = timedelta(hours=3)
START_DELAY: Final = timedelta(minutes=15)
# Waiting for the recorder, the device or after a failed cycle.
RETRY_DELAY: Final = timedelta(hours=1)
MAX_REQUESTS: Final = 8
FIRST_FILL_DAYS: Final = 400
RECOMPUTE_DAYS: Final = 31
# Days asked in one request (one page for a daily answer).
CHUNK_DAYS: Final = 31
# Months before the days that are asked for (ten years).
MAX_MONTHS: Final = 120
# Largest plausible electricity use (rejects garbage, not a device limit).
MAX_KWH_PER_DAY: Final = 1000.0
STORE_VERSION: Final = 1
# The import states of each entry in memory, shared by its devices.
_STORES_KEY: Final = f"{DOMAIN}_bacon_history_stores"
STATE_VERSION: Final = 1
# The service refuses the import: it stops for the session.
STOPPING: Final = frozenset(
    {"history_rejected", "history_unsupported", "query_rejected"}
)
_PAUSES: Final = frozenset({"paused", "rate_limited"})
# A timestamp after 2100 is no time of a record.
_MAX_STAMP: Final = 4_102_444_800
_EPOCH: Final = date(1970, 1, 1)

type Interval = Literal["DAILY", "MONTHLY"]
# Statistic slug -> [(day, value, sum)].
type Rows = dict[str, list[tuple[date, float, float]]]


@dataclass(frozen=True, slots=True)
class Query:
    """One history query of the service and the name of its answer."""

    operation: str
    alias: str
    text: str
    # The query takes the interval as a variable.
    interval_variable: bool


def _rac_query(operation: str, alias: str, interval: Interval) -> Query:
    return Query(
        operation,
        alias,
        f"query {operation}($serialNumbers: [ID!]!, $start: AWSTimestamp!, "
        "$end: AWSTimestamp!, $currentTimeZoneOffset: Int!, $firstDayOfWeek: "
        "WEEKDAY!, $nextToken: AWSTimestamp!) { "
        f"{alias}: cumulateRacEmonRecords(serialNumbers: $serialNumbers, "
        "timestamp: { between: [$start,$end] timeZoneOffset: "
        "$currentTimeZoneOffset firstDayOfWeek: $firstDayOfWeek } , "
        f"interval: {interval}, transformation: DIFF, groupFunction: SUM, "
        "nextToken: $nextToken) { items { timestamp "
        "totalElectricalEnergyConsumptionHeat totalElectricalEnergyConsumptionCool "
        "totalElectricalEnergyConsumptionDry totalElectricalEnergyConsumptionFan } "
        "nextToken } }",
        False,
    )


def _water_query(operation: str, records: str) -> Query:
    return Query(
        operation,
        "dhwConsumptions",
        f"query {operation}($serialNumbers: [ID!]!, $start: AWSTimestamp!, "
        "$end: AWSTimestamp!, $currentTimeZoneOffset: Int!, $firstDayOfWeek: "
        "WEEKDAY!, $nextToken: AWSTimestamp!, $interval: Interval!) { "
        f"dhwConsumptions: {records}(serialNumbers: $serialNumbers, "
        "timestamp: { between: [$start,$end] timeZoneOffset: "
        "$currentTimeZoneOffset firstDayOfWeek: $firstDayOfWeek } , "
        "interval: $interval, transformation: DIFF, groupFunction: SUM, "
        "nextToken: $nextToken) { items { timestamp totalEnergyConsumption } "
        "nextToken } }",
        True,
    )


@dataclass(frozen=True, slots=True)
class HistoryFamily:
    """The statistics of one device family and the queries that fill them."""

    name: str
    # Statistic slug -> field of an answer item.
    fields: Mapping[str, str]
    daily: Query
    monthly: Query


_HPWH = _water_query("getHpwhConsumptions", "cumulateHpwhEmonRecords")
_DHW = _water_query("getDhwConsumptions", "cumulateDhwEmonRecords")
FAMILIES: Final = {
    "rac": HistoryFamily(
        "rac",
        {
            "rac_electricity_heating": "totalElectricalEnergyConsumptionHeat",
            "rac_electricity_cooling": "totalElectricalEnergyConsumptionCool",
            "rac_electricity_dry": "totalElectricalEnergyConsumptionDry",
            "rac_electricity_fan": "totalElectricalEnergyConsumptionFan",
        },
        _rac_query(
            "getRacDailyExtendedConsumptions", "dailyExtendedConsumptions", "DAILY"
        ),
        _rac_query(
            "getRacMonthlyExtendedConsumptions",
            "monthlyExtendedConsumptions",
            "MONTHLY",
        ),
    ),
    # Heat Pump Water Heater.
    "hpwh": HistoryFamily(
        "hpwh", {"hpwh_electricity": "totalEnergyConsumption"}, _HPWH, _HPWH
    ),
    # Hot Water Series.
    "dhw": HistoryFamily("dhw", {"dhw_energy": "totalEnergyConsumption"}, _DHW, _DHW),
}
SLUGS: Final = tuple(slug for item in FAMILIES.values() for slug in item.fields)


def family_of(device: Any) -> str | None:
    """The history family of a device, by its appliance type."""
    if rac.supported(device):
        return "rac"
    name = dhw.family(device)
    return "hpwh" if name == "rwh" else "dhw" if name == "midea" else None


def name_key(slug: str) -> str:
    """The translation key of a statistic's name part."""
    return f"name_part_bacon_history_{slug}"


def statistic_id(digest: str, slug: str) -> str:
    """``bosch_buderus_heating:bacon_<digest>_<slug>``, by the device digest."""
    return f"{DOMAIN}:bacon_{digest[:12]}_{slug}"


def store_key(entry_id: str) -> str:
    """The private import state of every device of one entry."""
    return f"{DOMAIN}.bacon_history.{entry_id}"


async def async_remove_history_store(hass: HomeAssistant, entry_id: str) -> None:
    """Delete the import state of a removed entry, also from memory.

    A save that is running finishes first; later saves of the removed entry
    write nothing, so the file is not created again.
    """
    stores: dict[str, _EntryStore] = hass.data.get(_STORES_KEY, {})
    if (cached := stores.pop(entry_id, None)) is not None:
        await cached.close()
    await Store[dict[str, Any]](
        hass, STORE_VERSION, store_key(entry_id), private=True
    ).async_remove()


# ------------------------------------------------------------------ answers


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def day_of(stamp: object, offset_minutes: int) -> date | None:
    """The local day of a record time (seconds since 1970).

    The service groups by the time zone offset it was sent. The day is the
    one whose local midnight is nearest, so a time at local midnight and one
    at midnight UTC give the same day, and a summer time shift of an hour
    does not move it.
    """
    number = _number(stamp)
    if number is None or not 0 <= number <= _MAX_STAMP:
        return None
    days = round((number + offset_minutes * 60) / 86400)
    return _EPOCH + timedelta(days=days)


def answer_page(body: object, alias: str) -> tuple[list[object], int | None]:
    """The items and the next token of one answer.

    An error answer without data refuses the query only for a schema error
    (X80); any other error answer is temporary. A missing or invalid next
    token ends the pages.
    """
    if not isinstance(body, dict):
        raise BaconError("invalid_history")
    data = body.get("data")
    result = data.get(alias) if isinstance(data, dict) else None
    if result is None and body.get("errors"):
        raise BaconError("query_rejected" if schema_refusal(body) else "history_error")
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise BaconError("invalid_history")
    token = result.get("nextToken") if isinstance(result, dict) else None
    if isinstance(token, bool) or not isinstance(token, int) or token < 0:
        token = None
    return items, token


@dataclass(slots=True)
class Parsed:
    """The valid values of an answer by day, and the invalid entries."""

    values: dict[date, dict[str, float]] = field(default_factory=dict)
    invalid: int = 0


def parse_records(
    items: list[object],
    family: HistoryFamily,
    *,
    offset_minutes: int,
    first: date,
    last: date,
    monthly: bool,
) -> Parsed:
    """Valid values of the asked days (or months, on their first day).

    A value that is no finite number, negative or above the plausible
    amount is left out, never taken as 0, and counted. A day given twice
    with different values is left out as a whole.
    """
    parsed = Parsed()
    limit = MAX_KWH_PER_DAY * (31 if monthly else 1)
    conflicts: set[date] = set()
    for item in items:
        if not isinstance(item, dict):
            parsed.invalid += 1
            continue
        day = day_of(item.get("timestamp"), offset_minutes)
        if day is None or (monthly and day.day != 1):
            parsed.invalid += 1
            continue
        if not first <= day <= last:
            continue
        values: dict[str, float] = {}
        for slug, wire in family.fields.items():
            value = _number(item.get(wire))
            if value is None or not 0 <= value <= limit:
                parsed.invalid += 1
                continue
            values[slug] = value
        if not values:
            continue
        known = parsed.values.get(day)
        if day in conflicts or (known is not None and known != values):
            conflicts.add(day)
            parsed.invalid += 1
            continue
        parsed.values[day] = values
    for day in conflicts:
        parsed.values.pop(day, None)
    return parsed


# -------------------------------------------------------------------- state


def _iso(day: date | None) -> str | None:
    return day.isoformat() if day is not None else None


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _when(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _amounts(value: object) -> dict[str, float]:
    result: dict[str, float] = {}
    if isinstance(value, dict):
        for slug, raw in value.items():
            number = _number(raw)
            if slug in SLUGS and number is not None and number >= 0:
                result[slug] = number
    return result


@dataclass(slots=True)
class HistoryState:
    """Where the import of one device stands; stored privately.

    The sum of a statistic at a day is ``base`` plus every value of
    ``recent`` up to that day. ``recent`` holds the last ``RECOMPUTE_DAYS``
    days, so a changed day among them can be recalculated. A statistic
    starts with its first value above zero (``active``: slug -> that day).
    """

    family: str | None = None
    # The first day with daily rows: the first of a month.
    window_start: date | None = None
    # The first day not yet read completely.
    cursor: date | None = None
    months_done: bool = False
    months_refused: bool = False
    # X46: the months of an unfinished month query, the token of its next
    # page and whether it was started from the first page again once.
    months_read: dict[date, dict[str, float]] = field(default_factory=dict)
    months_token: int | None = None
    # The first month of the query that issued the token: a token belongs to
    # its query and is sent with the same variables.
    months_start: date | None = None
    months_restarted: bool = False
    # Days up to this one are recorded already: never written again.
    floor: date | None = None
    last_day: date | None = None
    zone: str | None = None
    statistics_checked: bool = False
    base: dict[str, float] = field(default_factory=dict)
    recent: dict[date, dict[str, float]] = field(default_factory=dict)
    active: dict[str, date] = field(default_factory=dict)
    imported_days: int = 0
    imported_months: int = 0
    invalid_records: int = 0
    cycles: int = 0
    last_requests: int = 0
    next_due: datetime | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "version": STATE_VERSION,
            "family": self.family,
            "window_start": _iso(self.window_start),
            "cursor": _iso(self.cursor),
            "months_done": self.months_done,
            "months_refused": self.months_refused,
            "months_read": {
                day.isoformat(): dict(values)
                for day, values in sorted(self.months_read.items())
            },
            "months_token": self.months_token,
            "months_start": _iso(self.months_start),
            "months_restarted": self.months_restarted,
            "floor": _iso(self.floor),
            "last_day": _iso(self.last_day),
            "zone": self.zone,
            "statistics_checked": self.statistics_checked,
            "base": dict(self.base),
            "recent": {
                day.isoformat(): dict(values)
                for day, values in sorted(self.recent.items())
            },
            "active": {slug: day.isoformat() for slug, day in self.active.items()},
            "imported_days": self.imported_days,
            "imported_months": self.imported_months,
            "invalid_records": self.invalid_records,
            "cycles": self.cycles,
            "last_requests": self.last_requests,
            "next_due": self.next_due.isoformat() if self.next_due else None,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: object) -> HistoryState:
        """A stored state; anything unreadable starts over (never a guess)."""
        if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
            return cls()

        def count(name: str) -> int:
            value = data.get(name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                return 0
            return value

        recent: dict[date, dict[str, float]] = {}
        if isinstance(raw := data.get("recent"), dict):
            for text, values in raw.items():
                if (day := _day(text)) is not None:
                    recent[day] = _amounts(values)
        months_read: dict[date, dict[str, float]] = {}
        if isinstance(raw := data.get("months_read"), dict):
            for text, values in raw.items():
                if (day := _day(text)) is not None and day.day == 1:
                    months_read[day] = _amounts(values)
        months_token = data.get("months_token")
        if isinstance(months_token, bool) or not isinstance(months_token, int):
            months_token = None
        active: dict[str, date] = {}
        if isinstance(raw := data.get("active"), dict):
            for slug, text in raw.items():
                if slug in SLUGS and (day := _day(text)) is not None:
                    active[slug] = day
        last_day = _day(data.get("last_day"))
        if last_day is None and recent:
            return cls()  # values without their position cannot be continued
        family = data.get("family")
        zone = data.get("zone")
        reason = data.get("reason")
        return cls(
            family=family if family in FAMILIES else None,
            window_start=_day(data.get("window_start")),
            cursor=_day(data.get("cursor")),
            months_done=data.get("months_done") is True,
            months_refused=data.get("months_refused") is True,
            months_read=months_read,
            months_token=months_token if months_token and months_token > 0 else None,
            months_start=_day(data.get("months_start")),
            months_restarted=data.get("months_restarted") is True,
            floor=_day(data.get("floor")),
            last_day=last_day,
            zone=zone if isinstance(zone, str) else None,
            statistics_checked=data.get("statistics_checked") is True,
            base=_amounts(data.get("base")),
            recent=recent,
            active=active,
            imported_days=count("imported_days"),
            imported_months=count("imported_months"),
            invalid_records=count("invalid_records"),
            cycles=count("cycles"),
            last_requests=count("last_requests"),
            next_due=_when(data.get("next_due")),
            reason=reason if isinstance(reason, str) else None,
        )


def _activate(state: HistoryState, values: Mapping[str, float], day: date) -> None:
    for slug, value in values.items():
        if value > 0 and (slug not in state.active or day < state.active[slug]):
            state.active[slug] = day


def merge_months(
    state: HistoryState, months: Mapping[date, Mapping[str, float]]
) -> Rows:
    """Add the older months, before any day; return their rows.

    Only months before the first daily day are taken, each on its first
    day, and only once: they come before every daily row, so every sum
    goes on from them.
    """
    rows: Rows = {}
    if state.window_start is None or state.last_day is not None:
        return rows
    for month, values in sorted(months.items()):
        if month >= state.window_start or (state.floor and month <= state.floor):
            continue
        _activate(state, values, month)
        state.imported_months += 1
        for slug, value in values.items():
            state.base[slug] = state.base.get(slug, 0.0) + value
            if slug in state.active and month >= state.active[slug]:
                rows.setdefault(slug, []).append(
                    (month, value, round(state.base[slug], 6))
                )
    return rows


def _sum_before(state: HistoryState, slug: str, day: date) -> float:
    return state.base.get(slug, 0.0) + sum(
        values.get(slug, 0.0) for when, values in state.recent.items() if when < day
    )


def merge_days(
    state: HistoryState, days: Mapping[date, Mapping[str, float]], today: date
) -> Rows:
    """Add the days of one answer and return the rows to write.

    Only completed days (never today) from the first daily day on and after
    ``floor``. A new day extends the sums; a known day of the last
    ``RECOMPUTE_DAYS`` days whose values changed recalculates the sums from
    that day on; an older day is left alone.
    """
    window = (
        state.last_day - timedelta(days=RECOMPUTE_DAYS - 1)
        if state.last_day is not None
        else None
    )
    changed: date | None = None
    for day, values in sorted(days.items()):
        if day >= today or (state.window_start and day < state.window_start):
            continue
        if state.floor is not None and day <= state.floor:
            continue
        if state.last_day is not None and day <= state.last_day:
            assert window is not None
            if day < window or state.recent.get(day) == dict(values):
                continue
        if day not in state.recent:
            state.imported_days += 1
        state.recent[day] = dict(values)
        _activate(state, values, day)
        changed = day if changed is None else min(changed, day)
    if changed is None:
        return {}
    state.last_day = max(state.last_day or changed, max(state.recent))
    rows: Rows = {}
    sums = {slug: _sum_before(state, slug, changed) for slug in state.active}
    for day, values in sorted(state.recent.items()):
        if day < changed:
            continue
        for slug, value in values.items():
            if slug not in state.active or day < state.active[slug]:
                continue
            sums[slug] += value
            rows.setdefault(slug, []).append((day, value, round(sums[slug], 6)))
    # Days older than the recalculation window go into the base sums.
    oldest = state.last_day - timedelta(days=RECOMPUTE_DAYS - 1)
    for day in sorted(state.recent):
        if day >= oldest:
            break
        for slug, value in state.recent.pop(day).items():
            state.base[slug] = state.base.get(slug, 0.0) + value
    return rows


def continue_from(
    state: HistoryState, last_rows: Mapping[str, tuple[date, float | None]]
) -> None:
    """Go on from the statistics already recorded, for an empty state.

    No day up to the newest recorded row is written again, every sum goes
    on from its row, and no months are asked any more.
    """
    state.statistics_checked = True
    if not last_rows:
        return
    floor = max(day for day, _total in last_rows.values())
    state.floor = state.last_day = floor
    state.months_done = True
    state.cursor = floor + timedelta(days=1)
    for slug, (_row, total) in last_rows.items():
        state.base[slug] = max(0.0, total) if total is not None else 0.0
        state.active[slug] = floor


def first_of_month(day: date) -> date:
    return day.replace(day=1)


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


# -------------------------------------------------------------------- cycle

type Fetch = Callable[
    [Query, Interval, date, date, int], Awaitable[tuple[list[object], int | None]]
]
type Write = Callable[[Rows], None]


@dataclass(slots=True)
class CycleResult:
    """What one cycle did, without values."""

    requests: int = 0
    reason: str | None = None


class _BudgetSpent(Exception):
    pass


# X46: answers to a stored next token that mean the token is no longer
# valid; the month query then starts once from its first page again.
_TOKEN_FAILURES: Final = frozenset(
    {"query_rejected", "invalid_history", "history_error"}
)


class _TokenRepeated(Exception):
    pass


async def run_cycle(
    state: HistoryState,
    family: HistoryFamily,
    fetch: Fetch,
    write: Write,
    *,
    today: date,
    offset_minutes: int,
    max_requests: int = MAX_REQUESTS,
) -> CycleResult:
    """Read new months and days with at most ``max_requests`` requests.

    The rows of every complete answer are written at once, so a failure
    later in the cycle keeps what was read before it. A failure of the
    service (``BaconError``) ends the cycle and is raised.
    """
    result = CycleResult()
    state.cycles += 1
    state.reason = None
    if state.window_start is None:
        state.window_start = first_of_month(today - timedelta(days=FIRST_FILL_DAYS))
    if state.cursor is None:
        state.cursor = state.window_start

    async def read(
        interval: Interval,
        first: date,
        last: date,
        token: int = 0,
        page_read: Callable[[list[object], int | None], None] | None = None,
    ) -> list[object]:
        query = family.monthly if interval == "MONTHLY" else family.daily
        seen, items = {token}, list[object]()
        while True:
            if result.requests >= max_requests:
                raise _BudgetSpent
            result.requests += 1
            page, following = await fetch(query, interval, first, last, token)
            if page_read is not None:
                page_read(page, following)
            else:
                items.extend(page)
            if following is None:
                return items
            if following in seen:
                raise _TokenRepeated
            seen.add(following)
            token = following

    async def read_months() -> None:
        """X46: the months, page by page over several cycles if need be.

        The months of each page and the token of the next one stay in the
        state, so the next cycle goes on where this one stopped. A token is
        sent with the first month of the query that issued it. If a stored
        token fails, the query starts once from its first page again, from the
        month after the last one read; a page read after that allows another
        new start, so the import never stalls on a token.
        """
        assert state.window_start is not None
        first = add_months(state.window_start, -MAX_MONTHS)
        last = state.window_start - timedelta(days=1)

        def page_read(page: list[object], following: int | None) -> None:
            parsed = parse_records(
                page,
                family,
                offset_minutes=offset_minutes,
                first=first,
                last=last,
                monthly=True,
            )
            state.invalid_records += parsed.invalid
            state.months_read.update(parsed.values)
            state.months_token = following
            state.months_restarted = False

        while True:
            token = state.months_token or 0
            if token:
                start = state.months_start or first
            elif state.months_read:
                # Skip the months read before (the pages come oldest first).
                start = max(first, add_months(max(state.months_read), 1))
            else:
                start = first
            if start > last:
                break
            state.months_start = start
            try:
                await read("MONTHLY", start, last, token, page_read)
            except BaconError as err:
                # The token of the request that failed (the next page's).
                if (
                    state.months_token
                    and err.category in _TOKEN_FAILURES
                    and not state.months_restarted
                ):
                    state.months_restarted = True
                    state.months_token = None
                    continue
                if err.category != "query_rejected":
                    raise
                # The days still come; the months stay out for good.
                state.months_refused = True
            except _TokenRepeated:
                # The next cycle starts after the months read so far.
                state.months_token = None
                raise
            break
        if rows := merge_months(state, state.months_read):
            write(rows)
        state.months_read, state.months_token = {}, None
        state.months_start, state.months_restarted = None, False

    try:
        if not state.months_done and state.last_day is None:
            await read_months()
            state.months_done = True
        yesterday = today - timedelta(days=1)
        start = max(state.window_start, state.cursor - timedelta(days=RECOMPUTE_DAYS))
        if state.floor is not None:
            start = max(start, state.floor + timedelta(days=1))
        while start <= yesterday:
            end = min(start + timedelta(days=CHUNK_DAYS - 1), yesterday)
            items = await read("DAILY", start, end)
            parsed = parse_records(
                items,
                family,
                offset_minutes=offset_minutes,
                first=start,
                last=end,
                monthly=False,
            )
            state.invalid_records += parsed.invalid
            if rows := merge_days(state, parsed.values, today):
                write(rows)
            state.cursor = max(state.cursor, end + timedelta(days=1))
            start = end + timedelta(days=1)
    except _BudgetSpent:
        state.reason = result.reason = "request_budget_reached"
    except _TokenRepeated:
        state.reason = result.reason = "next_token_repeated"
    finally:
        state.last_requests = result.requests
    return result


# ------------------------------------------------------------------ service


def _local_midnight(day: date, zone: tzinfo) -> int:
    return int(datetime.combine(day, time(0), tzinfo=zone).timestamp())


async def fetch_page(
    client: BaconClient,
    serial: str,
    query: Query,
    variables: dict[str, object],
) -> tuple[list[object], int | None]:
    """One page of one query; the shared pause applies, a 401 renews once."""
    client.check_request()
    try:
        result = await _fetch(client, identifier(serial), query, variables)
    except Exception:
        client._guard()
        raise
    client._guard()
    return result


async def _fetch(
    client: BaconClient, serial: str, query: Query, variables: dict[str, object]
) -> tuple[list[object], int | None]:
    if client.clock() < client.retry_at:
        raise BaconError("paused", client.retry_at - client.clock())
    token = await client.access_token()
    for attempt in range(2):
        async with client._semaphore:
            client.check_request()
            if client.clock() < client.retry_at:
                raise BaconError("paused", client.retry_at - client.clock())
            result = await _request(
                client, serial, query, variables, token, retry=attempt == 0
            )
        if result is not None:
            return result
        token = await client.access_token(rejected=token)
    raise BaconError("history_rejected")


async def _request(
    client: BaconClient,
    serial: str,
    query: Query,
    variables: dict[str, object],
    token: str,
    *,
    retry: bool,
) -> tuple[list[object], int | None] | None:
    """One bounded POST; None requests one token refresh."""
    body = {
        "operationName": query.operation,
        "query": query.text,
        "variables": {"serialNumbers": [serial], **variables},
    }
    try:
        async with client.session.post(
            graphql_url(client),
            json=body,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": USER_AGENT,
                "Accept": "application/json",
            },
            timeout=aiohttp.ClientTimeout(total=20),
            allow_redirects=False,
        ) as response:
            client._guard()
            status = response.status
            if status == 401 and retry:
                return None
            if status in (401, 403):
                raise BaconError("history_rejected")
            if status == 429:
                raise client._rate_limited(response)
            if status in (404, 405):
                raise BaconError("history_unsupported")
            if status != 200:
                raise BaconError("service_unavailable")
            raw = bytearray()
            async for chunk in response.content.iter_chunked(16384):
                raw.extend(chunk)
                if len(raw) > MAX_BYTES:
                    raise BaconError("invalid_history")
            return answer_page(load_answer(bytes(raw)), query.alias)
    except (TimeoutError, aiohttp.ClientError) as err:
        raise BaconError("connection") from err
    except (ValueError, UnicodeError) as err:
        raise BaconError("invalid_history") from err


class _EntryStore:
    """The import states of every device of one entry, in one private file."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store[dict[str, Any]](
            hass, STORE_VERSION, store_key(entry_id), private=True
        )
        self._data: dict[str, Any] | None = None
        self._lock = asyncio.Lock()
        self._closed = False

    async def close(self) -> None:
        """No more saves: the entry is removed (after a running save)."""
        async with self._lock:
            self._closed = True

    async def load(self, digest: str) -> object:
        async with self._lock:
            if self._data is None:
                try:
                    loaded = await self._store.async_load()
                except Exception as err:
                    log_failure(
                        _LOGGER,
                        logging.WARNING,
                        "The stored daily energy import could not be read",
                        error=err,
                    )
                    loaded = None
                devices = loaded.get("devices") if isinstance(loaded, dict) else None
                self._data = dict(devices) if isinstance(devices, dict) else {}
            return self._data.get(digest)

    async def save(self, digest: str, state: dict[str, object]) -> None:
        async with self._lock:
            if self._closed:
                return
            if self._data is None:
                self._data = {}
            self._data[digest] = state
            await self._store.async_save({"devices": dict(self._data)})


def _entry_store(hass: HomeAssistant, entry_id: str) -> _EntryStore:
    stores: dict[str, _EntryStore] = hass.data.setdefault(_STORES_KEY, {})
    if entry_id not in stores:
        stores[entry_id] = _EntryStore(hass, entry_id)
    return stores[entry_id]


class DeviceHistory:
    """The import of one device."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        account: BaconAccess,
        serial: str,
        *,
        now: Callable[[], datetime] = dt_util.utcnow,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._account = account
        self.serial = serial
        assert account.client.subject is not None
        self._subject = account.client.subject
        self._identity = device_key(self._subject, serial)
        self._store = _entry_store(hass, entry_id)
        self._now = now
        self.family = family_of(account.devices[serial])
        self.digest = ""
        self.state = HistoryState()
        self.stopped: str | None = None
        self.waiting: str | None = "not_started"
        self._loaded = False
        self._closed = False
        self._running = False
        self._unsub: CALLBACK_TYPE | None = None
        self._task: asyncio.Task[None] | None = None
        # Known to the diagnostics of the account's connection.
        _HISTORIES.setdefault(account.client, {})[serial] = self

    # ------------------------------------------------------------ lifecycle
    async def async_start(self) -> None:
        self.digest = await async_gateway_digest(self._hass, self._identity)
        self.state = HistoryState.from_dict(await self._store.load(self.digest))
        if self.state.family not in (None, self.family):
            # Another kind of device under the same identity: start over.
            self.state = HistoryState()
        self.state.family = self.family
        self._loaded = True
        earliest = self._now() + START_DELAY
        due = self.state.next_due
        self._schedule(due if due is not None and due > earliest else earliest)

    @callback
    def stop(self) -> None:
        self._closed = True
        registry = _HISTORIES.get(self._account.client, {})
        if registry.get(self.serial) is self:
            del registry[self.serial]
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        if self._task is not None and not self._task.done():
            self._task.cancel()

    @callback
    def _schedule(self, when: datetime) -> None:
        if self._closed:
            return
        if self._unsub is not None:
            self._unsub()
        self.state.next_due = when
        self._unsub = async_track_point_in_utc_time(self._hass, self._due, when)

    @callback
    def _due(self, _now: datetime) -> None:
        self._unsub = None
        if self._closed or self._running:
            return
        self._task = self._hass.async_create_background_task(
            self.async_run(), "bosch_buderus_heating_bacon_history"
        )

    # ---------------------------------------------------------------- cycle
    def _current(self) -> bool:
        """The device is still selected, with the same account."""
        return (
            not self._closed
            and self.serial in self._account.selected
            and self._account.client.subject == self._subject
            and family_of(self._account.devices[self.serial]) == self.family
        )

    def _blocked(self) -> str | None:
        if "recorder" not in self._hass.config.components:
            return "recorder_unavailable"
        if not self._current():
            return "not_current"
        # Assigned to the account (the device itself may be offline).
        if self._account.devices[self.serial].online is None:
            return "not_assigned"
        return None

    async def async_run(self) -> None:
        """One cycle now (also from tests), then the next one is planned."""
        if self._running or self._closed or not self._loaded or self.stopped:
            return
        self._running = True
        now = self._now()
        delay = CADENCE
        keep = True
        try:
            if (blocked := self._blocked()) is not None:
                self.waiting = blocked
                delay = RETRY_DELAY
                return
            self.waiting = None
            assert self.family is not None
            family = FAMILIES[self.family]
            zone = dt_util.get_default_time_zone()
            zone_name = str(zone)
            state = self.state
            if state.zone is not None and state.zone != zone_name:
                # Rows of known days were written at the old local midnight:
                # they are never written again, the sums go on.
                state.floor = max(
                    filter(None, (state.floor, state.last_day)), default=None
                )
            state.zone = zone_name
            if state.last_day is None and not state.statistics_checked:
                continue_from(state, await self._last_rows(family, zone))
            offset = int(
                (dt_util.now().utcoffset() or timedelta()).total_seconds() // 60
            )

            async def fetch(
                query: Query, interval: Interval, first: date, last: date, token: int
            ) -> tuple[list[object], int | None]:
                variables: dict[str, object] = {
                    "start": _local_midnight(first, zone),
                    "end": _local_midnight(last + timedelta(days=1), zone) - 1,
                    "currentTimeZoneOffset": offset,
                    "firstDayOfWeek": "MONDAY",
                    "nextToken": token,
                }
                if query.interval_variable:
                    variables["interval"] = interval
                return await fetch_page(
                    self._account.client, self.serial, query, variables
                )

            await run_cycle(
                state,
                family,
                fetch,
                lambda rows: self._write(rows, zone),
                today=now.astimezone(zone).date(),
                offset_minutes=offset,
            )
        except BaconError as err:
            category = err.category
            self.state.reason = category
            if category in STOPPING:
                self.stopped = category
                if self._unsub is not None:
                    self._unsub()
                    self._unsub = None
                _LOGGER.info(
                    "The history service does not offer the daily energy use "
                    "of a device of the additional cloud (%s); it is not asked "
                    "again until the next start",
                    category,
                )
                return
            if category == "source_stopped":
                # Days of this cycle may be in the state but not written:
                # the stored state stays as it was, so a device selected
                # again reads and writes them.
                keep = False
                self.stop()
                return
            delay = (
                timedelta(seconds=max(60.0, float(err.retry_after)))
                if category in _PAUSES
                else RETRY_DELAY
            )
        except asyncio.CancelledError:
            raise
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The daily energy import of the additional cloud failed",
                error=err,
            )
            self.state.reason = "import_failed"
            delay = RETRY_DELAY
        finally:
            self._running = False
            if not self.stopped:
                self._schedule(now + delay)
            if keep:
                await self._save()

    async def _last_rows(
        self, family: HistoryFamily, zone: tzinfo
    ) -> dict[str, tuple[date, float | None]]:
        """The last recorded row of every statistic of this device."""
        from homeassistant.components.recorder.statistics import get_last_statistics
        from homeassistant.helpers.recorder import get_instance

        instance = get_instance(self._hass)
        found: dict[str, tuple[date, float | None]] = {}
        for slug in family.fields:
            wanted = statistic_id(self.digest, slug)
            rows = await instance.async_add_executor_job(
                get_last_statistics, self._hass, 1, wanted, False, {"sum"}
            )
            for row in rows.get(wanted, ()):
                start = row.get("start")
                if isinstance(start, int | float):
                    total = row.get("sum")
                    found[slug] = (
                        row_day(start, zone),
                        float(total) if isinstance(total, int | float) else None,
                    )
        return found

    async def _save(self) -> None:
        if not self._loaded or not self.digest:
            return
        try:
            await self._store.save(self.digest, self.state.to_dict())
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The daily energy import could not be stored",
                error=err,
            )

    def _name(self, slug: str) -> str:
        from homeassistant.helpers import device_registry as dr

        part = name_part(self._hass.config.language, name_key(slug))
        entry = device_by_identifier(
            dr.async_get(self._hass), (DOMAIN, self._identity), self._entry_id
        )
        device = entry.name_by_user or entry.name if entry is not None else None
        return f"{device} {part}" if device else part

    def _write(self, rows: Rows, zone: tzinfo) -> None:
        """Add the rows of one answer to the recorder, while still current."""
        if not self._current():
            raise BaconError("source_stopped")
        from homeassistant.components.recorder.models import (
            StatisticData,
            StatisticMeanType,
            StatisticMetaData,
        )
        from homeassistant.components.recorder.statistics import (
            async_add_external_statistics,
        )

        for slug, items in rows.items():
            if not items:
                continue
            metadata = StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=self._name(slug),
                source=DOMAIN,
                statistic_id=statistic_id(self.digest, slug),
                unit_class="energy",
                unit_of_measurement="kWh",
            )
            async_add_external_statistics(
                self._hass,
                metadata,
                [
                    StatisticData(start=day_start(day, zone), state=value, sum=total)
                    for day, value, total in items
                ],
            )

    # ---------------------------------------------------------- diagnostics
    def days_behind(self) -> int | None:
        last = self.state.last_day
        if last is None:
            return None
        return (dt_util.as_local(self._now()).date() - last).days


_HISTORIES: WeakKeyDictionary[BaconClient, dict[str, DeviceHistory]] = (
    WeakKeyDictionary()
)


def track(scope: PlatformScope, account: BaconAccess) -> None:
    """Start the import of every identified device of an account.

    Only with the recorder; a device gets its import once its appliance type
    is known.
    """
    hass = async_get_hass()
    if "recorder" not in hass.config.components:
        return
    histories: dict[str, DeviceHistory] = {}

    @callback
    def discover() -> None:
        if account.client.subject is None:
            return
        for serial, device in account.devices.items():
            if serial in histories or family_of(device) is None:
                continue
            history = DeviceHistory(hass, scope.entry_id, account, serial)
            histories[serial] = history
            hass.async_create_task(
                history.async_start(), "bosch_buderus_heating_bacon_history_start"
            )

    @callback
    def stop() -> None:
        for history in histories.values():
            history.stop()

    scope.async_on_unload(account.add_listener(discover))
    scope.async_on_unload(stop)
    discover()


def diagnostics(client: BaconClient) -> dict[str, object]:
    """Where the imports stand per family, without values, dates or names."""
    histories = tuple(_HISTORIES.get(client, {}).values())
    report: dict[str, object] = {}
    for name in FAMILIES:
        items = [item for item in histories if item.family == name]
        behind = [d for item in items if (d := item.days_behind()) is not None]
        report[name] = {
            "devices": len(items),
            "imported_days": sum(item.state.imported_days for item in items),
            "imported_months": sum(item.state.imported_months for item in items),
            "months_refused": sum(item.state.months_refused for item in items),
            # X46: month queries that go on in a later cycle.
            "months_in_progress": sum(
                bool(item.state.months_token or item.state.months_read)
                for item in items
            ),
            "invalid_records": sum(item.state.invalid_records for item in items),
            "days_behind": max(behind) if behind else None,
            "last_cycle_requests": max(
                (item.state.last_requests for item in items), default=0
            ),
            "stopped": sorted({item.stopped for item in items if item.stopped}),
            "waiting": sorted({item.waiting for item in items if item.waiting}),
            "reasons": sorted(
                {item.state.reason for item in items if item.state.reason}
            ),
        }
    return report
