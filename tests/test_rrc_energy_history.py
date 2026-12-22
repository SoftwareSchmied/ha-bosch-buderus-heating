"""W5 (CT-G05): the energy history of an RRC 2.0 room controller, read in
bounded cycles (``rrc_energy``, without Home Assistant).

The records come from ``energy.json`` (synthetic, documented shapes). Everything
is expected, untested on real hardware.
"""

from __future__ import annotations

import itertools
import json
import math
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating import rrc_energy
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    RequestTimeout,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.rrc_energy import (
    DIGEST_DAYS,
    HEAT_SOURCE_TYPE_PATH,
    HEAT_SOURCE_WAIT,
    MAX_REQUESTS,
    UNSUPPORTED_WAIT,
    HistoryRefused,
    HistoryState,
    continue_from,
    legacy_meaning,
    merge,
    parse_day,
    parse_records,
    preferred_mode,
    run_cycle,
    uses_legacy_keys,
)

FIXTURE = Path(__file__).parent / "fixtures" / "contracts" / "rrc" / "energy.json"
TODAY = date(2026, 10, 20)
NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
NEW_FIRMWARE = "05.04.00"
OLD_FIRMWARE = "05.02.07"


# P14.6: the hourly pages of a controller by the ``next`` that asks for them.
type HourlyPages = dict[int | None, tuple[list[object], int | None]]


def fixture() -> dict[str, object]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert data["provenance"]["physical_device_verified"] is False
    return data


def records() -> list[dict[str, object]]:
    return list(fixture()["records"])  # type: ignore[arg-type]


def day_record(day: date, **values: float) -> dict[str, object]:
    return {"d": day.strftime("%d-%m-%Y"), "T": 5.0, "eCh": 1.0, **values}


class Source:
    """Answers the history like the controller: ``?entry=N`` from index N
    on, ``?date=`` from that day on (``exact``: only from a day that has a
    record, else an empty list), no query from the first record on,
    ``page`` records per answer."""

    def __init__(
        self,
        items: list[dict[str, object]],
        *,
        page: int = 4,
        gas_unit: str | None = "kWh",
        refuse: frozenset[str] = frozenset(),
        heat_source: str | None = "Heatpump",
        exact: bool = False,
    ) -> None:
        self.items = items
        self.page_size = page
        self.unit = gas_unit
        self.refuse = set(refuse)
        self.heat_source = heat_source
        self.exact = exact
        self.entries_value: int | None = None
        self.calls: list[tuple[str, object]] = []
        # Call number (1-based) -> error raised instead of answering.
        self.errors: dict[int, Exception] = {}
        self.unit_error: Exception | None = None
        self.type_error: Exception | None = None
        # P14.6: the pages of the hourly values by the ``next`` that asks for
        # them (None for the first): (records, next). Without them the
        # controller answers HTTP 404, as one without hourly values.
        self.hourly_answers: HourlyPages | None = None
        self.hourly_error: Exception | None = None

    def _call(self, name: str, detail: object = None) -> None:
        self.calls.append((name, detail))
        if (error := self.errors.get(len(self.calls))) is not None:
            raise error

    async def entries(self) -> int | None:
        self._call("entries")
        return len(self.items) if self.entries_value is None else self.entries_value

    async def page(self, query: Mapping[str, str | int]) -> list[object]:
        self._call("page", dict(query))
        form = next(iter(query), "date")
        if form in self.refuse:
            raise HistoryRefused("HTTP 404")
        if form == "entry":
            start = int(query["entry"])
            return list(self.items[start : start + self.page_size])
        if not query:
            return list(self.items[: self.page_size])
        first = date.fromisoformat(str(query["date"]))
        days = [parse_day(item.get("d")) for item in self.items]
        if self.exact and first not in days:
            return []
        later = [
            item
            for item, day in zip(self.items, days, strict=True)
            if day is not None and day >= first
        ]
        return list(later[: self.page_size])

    async def gas_unit(self) -> str | None:
        self._call("gas_unit")
        if self.unit_error is not None:
            raise self.unit_error
        return self.unit

    async def heat_source_type(self) -> str | None:
        self._call("heat_source_type")
        if self.type_error is not None:
            raise self.type_error
        return self.heat_source

    async def hourly(self, after: int | None) -> tuple[list[object], int | None]:
        self._call("hourly", after)
        if self.hourly_error is not None:
            raise self.hourly_error
        if self.hourly_answers is None:
            raise HistoryRefused("HTTP 404")
        items, following = self.hourly_answers[after]
        return list(items), following

    def queries(self) -> list[object]:
        return [detail for name, detail in self.calls if name == "page"]

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


class Sink:
    """Collects the written rows: slug -> day -> value (later rows win)."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[date, float]] = {}
        self.writes = 0

    def __call__(self, rows: rrc_energy.Rows) -> None:
        self.writes += 1
        for slug, items in rows.items():
            for day, value in items:
                self.rows.setdefault(slug, {})[day] = value


async def cycle(
    state: HistoryState,
    source: Source,
    sink: Sink,
    *,
    firmware: str | None = OLD_FIRMWARE,
    today: date = TODAY,
    now: datetime = NOW,
    heat_source_type: str | None = None,
    offset: tuple[object, float | None, float | None] | None = None,
    prices: object = None,
    replace: Replace | None = None,
) -> rrc_energy.CycleResult:
    return await run_cycle(
        state,
        source,
        today=today,
        now=now,
        firmware=firmware,
        write=sink,
        heat_source_type=heat_source_type,
        offset=offset,
        prices=prices,  # type: ignore[arg-type]
        replace=replace,
    )


class Replace:
    """Stands for the recorder: takes the rows of a finished second reading
    in place of the recorded ones and answers the recorded sum before the
    first row of each statistic (``baselines``)."""

    def __init__(self, baselines: Mapping[str, float] | None = None) -> None:
        self.calls: list[rrc_energy.Rows] = []
        self.baselines = dict(baselines or {})

    async def __call__(self, rows: rrc_energy.Rows) -> Mapping[str, float]:
        self.calls.append(rows)
        return dict(self.baselines)


def roundtrip(state: HistoryState) -> HistoryState:
    """A restart: the state as stored and read again."""
    return HistoryState.from_dict(json.loads(json.dumps(state.to_dict())))


def parsed() -> list[rrc_energy.DayRecord]:
    """The fixture records of a heat pump plant (older keys = electricity)."""
    return parse_records(records(), "electricity")[0]


# ----------------------------------------------------------------- records
def test_records_keep_valid_days_and_numbers_only() -> None:
    read, invalid = parse_records(records(), "electricity")
    days = [record.day for record in read]
    # "$DATE$" and 31 February are no days.
    assert invalid == 2
    assert date(2026, 10, 4) not in days  # a gap stays a gap
    by_day = {record.day: record.values for record in read}
    # Older firmware spells two keys differently; on a heat pump plant they
    # are the heat pump's electricity.
    assert by_day[date(2026, 10, 6)]["heat_pump_electricity_heating"] == 5.5
    assert by_day[date(2026, 10, 6)]["heat_pump_electricity_hot_water"] == 1.5
    # The key itself wins over the gas meaning of the older key.
    assert by_day[date(2026, 10, 6)]["gas_heating"] == 6.5
    # A number as a string counts, a negative amount never.
    assert by_day[date(2026, 10, 8)]["heat_pump_electricity_hot_water"] == 1.0
    assert "electric_heater_heating" not in by_day[date(2026, 10, 8)]
    assert by_day[date(2026, 10, 7)]["outdoor_temperature"] in (-2.0, -2.5)
    assert parse_day("07-10-2026") == date(2026, 10, 7)
    for text in ("2026-10-07", "7-10-2026", "07-13-2026", None, 7):
        assert parse_day(text) is None


@pytest.mark.parametrize(
    ("firmware", "mode"),
    [
        ("05.03.00", "date"),
        ("05.04.00", "date"),
        ("5.10.1", "date"),
        ("05.02.99", "entry"),
        ("04.09.00", "entry"),
        (None, "entry"),
        ("unknown", "entry"),
    ],
)
def test_the_query_form_follows_the_firmware(firmware, mode) -> None:
    assert preferred_mode(firmware) == mode


# --------------------------------------------------------------- merging
def test_sums_run_on_from_the_first_value_and_skip_zero_keys() -> None:
    state = HistoryState(gas_unit_confirmed=True)
    rows = merge(state, parsed(), TODAY)
    heating = dict(rows["heat_pump_electricity_heating"])
    # 3 + 3.5 + 4 + 5 + 5.5 + 6.5 (the later 7 October wins) + 4.5 + 4 + 3.
    assert heating[date(2026, 10, 10)] == pytest.approx(39.0)
    assert heating[date(2026, 10, 7)] == pytest.approx(27.5)
    assert date(2026, 10, 4) not in heating
    # Keys that are zero in every record become no statistic.
    for slug in ("heat_pump_electricity_cooling", "boiler_heat_heating"):
        assert slug not in rows
        assert slug not in state.active
    # The temperature is a daily mean, not a sum.
    temperature = dict(rows["outdoor_temperature"])
    assert temperature[date(2026, 10, 7)] == -2.5
    assert temperature[date(2026, 10, 10)] == 8.5
    # A statistic that starts later starts at zero.
    heater = dict(rows["electric_heater_heating"])
    assert heater[date(2026, 10, 1)] == 0.0
    assert heater[date(2026, 10, 2)] == pytest.approx(0.2)
    assert state.last_day == date(2026, 10, 10)
    assert state.imported_days == 9


def test_only_today_is_left_out_however_old_a_day_is() -> None:
    """P14.2: no day is too old for the import; only the running day waits."""
    state = HistoryState()
    old = TODAY - timedelta(days=DIGEST_DAYS * 3)
    parsed, _ = parse_records(
        [day_record(old), day_record(TODAY - timedelta(days=1)), day_record(TODAY)]
    )
    rows = merge(state, parsed, TODAY)
    assert list(dict(rows["heat_pump_electricity_heating"])) == [
        old,
        TODAY - timedelta(days=1),
    ]
    assert state.last_day == TODAY - timedelta(days=1)
    assert state.first_day == old
    # Its digest is not kept: only the store is bounded, never the import.
    assert old not in state.digests


def test_a_changed_recent_day_recalculates_the_later_sums() -> None:
    state = HistoryState()
    merge(state, parsed(), TODAY)
    changed, _ = parse_records([fixture()["changed_record"]])
    rows = merge(state, changed, TODAY)
    heating = dict(rows["heat_pump_electricity_heating"])
    # 9 October grew from 4 to 6 kWh: it and every later day move by 2.
    assert heating == {
        date(2026, 10, 9): pytest.approx(38.0),
        date(2026, 10, 10): pytest.approx(41.0),
    }
    # An unchanged answer writes nothing.
    assert merge(state, changed, TODAY) == {}


def test_a_change_older_than_the_window_is_counted_and_left_alone() -> None:
    state = HistoryState()
    first = TODAY - timedelta(days=60)
    days = [first + timedelta(days=offset) for offset in range(59)]
    merge(state, parse_records([day_record(day) for day in days])[0], TODAY)
    assert len(state.recent) == rrc_energy.RECOMPUTE_DAYS
    assert first in state.digests
    before = dict(state.base)
    rows = merge(state, parse_records([day_record(first, eCh=9.0)])[0], TODAY)
    assert rows == {}
    assert state.old_changes == 1
    assert state.base == before
    # The same old day unchanged is no change.
    merge(state, parse_records([day_record(first)])[0], TODAY)
    assert state.old_changes == 1


@pytest.mark.parametrize("confirmed", [False, None, True])
def test_gas_is_imported_whatever_its_unit(confirmed) -> None:
    """P14.1: gas is taken as kWh like every other value."""
    state = HistoryState(gas_unit_confirmed=confirmed)
    rows = merge(state, parsed(), TODAY)
    assert dict(rows["gas_heating"])[date(2026, 10, 1)] == 4.0
    assert dict(rows["gas_heating"])[date(2026, 10, 10)] == pytest.approx(47.5)
    assert state.gas_seen is True
    assert "gas_heating" in state.active


def test_the_stored_state_survives_and_bad_data_starts_over() -> None:
    state = HistoryState(
        mode="entry",
        position=7,
        gas_unit_confirmed=True,
        cursor=date(2026, 10, 9),
        floor=date(2026, 9, 30),
        statistics_checked=True,
        heat_source="gas",
        heat_source_errors=1,
        heat_source_unreadable_since=NOW - timedelta(hours=5),
    )
    merge(state, parsed(), TODAY)
    stored = json.loads(json.dumps(state.to_dict()))
    assert HistoryState.from_dict(stored) == state
    for broken in (None, [], {"version": 99}, {"version": 1, "recent": {"x": 1}}):
        assert HistoryState.from_dict(broken) == HistoryState()
    values = {
        **stored,
        "position": -3,
        "mode": "other",
        "base": {"x": 1},
        "cursor": "x",
        "heat_source": "oil",
        "statistics_checked": "yes",
        "heat_source_unreadable_since": "yesterday",
    }
    restored = HistoryState.from_dict(values)
    assert restored.position is None
    assert restored.mode is None
    assert restored.base == {}
    assert restored.cursor is None
    assert restored.heat_source is None
    assert restored.statistics_checked is False
    assert restored.heat_source_unreadable_since is None
    # A state stored before these fields existed is read as it was.
    added = ("cursor", "floor", "statistics_checked", "heat_source")
    older = {
        key: value
        for key, value in stored.items()
        if key not in added
        and key not in ("heat_source_errors", "heat_source_unreadable_since")
    }
    assert HistoryState.from_dict(older).last_day == state.last_day
    # Values without their last day cannot be continued.
    assert HistoryState.from_dict({**stored, "last_day": None}) == HistoryState()


# ----------------------------------------------------------------- cycles
async def test_a_first_filling_by_entry_spends_at_most_eight_requests() -> None:
    first = TODAY - timedelta(days=40)
    items = [day_record(first + timedelta(days=n)) for n in range(40)]
    source = Source(items, page=3)
    state = HistoryState()
    sink = Sink()
    result = await cycle(state, source, sink)
    assert result.requests == len(source.calls) == MAX_REQUESTS
    assert result.reason == "request_budget_reached"
    # The gas unit, the number of entries and six pages.
    assert [name for name, _ in source.calls[:2]] == ["gas_unit", "entries"]
    assert source.queries() == [{"entry": n} for n in range(0, 18, 3)]
    assert state.position == 18
    # The next cycles go on where this one stopped, without the gas unit.
    while state.last_day != TODAY - timedelta(days=1):
        source.calls.clear()
        result = await cycle(state, source, sink)
        assert result.requests <= MAX_REQUESTS
        assert ("gas_unit", None) not in source.calls
    sums = sink.rows["heat_pump_electricity_heating"]
    assert sums[TODAY - timedelta(days=1)] == pytest.approx(40.0)
    assert state.imported_days == 40


async def test_a_first_filling_by_entry_starts_at_the_oldest_entry() -> None:
    """P14.2: entry 0 is the oldest day the controller keeps."""
    source = Source([], page=3)
    source.entries_value = 995
    state = HistoryState(gas_checked_at=NOW)
    await cycle(state, source, Sink())
    assert source.queries()[0] == {"entry": 0}


async def test_new_firmware_reads_by_date_from_the_last_known_day() -> None:
    source = Source(records(), page=4)
    state = HistoryState()
    sink = Sink()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert result.reason is None
    # SYSTEM-04: the first answer comes without a query, every later query
    # names the newest day of the answer before, which surely exists.
    assert source.queries() == [
        {},
        {"date": "2026-10-05"},
        {"date": "2026-10-07"},
        {"date": "2026-10-09"},
        {"date": "2026-10-10"},
    ]
    assert state.mode == "date"
    assert state.last_day == state.cursor == date(2026, 10, 10)
    assert "entries" not in [name for name, _ in source.calls]
    heating = sink.rows["heat_pump_electricity_heating"]
    assert heating[date(2026, 10, 10)] == pytest.approx(39.0)
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.queries() == [{"date": "2026-10-10"}]


async def test_a_refused_form_switches_once_and_not_back_within_the_week() -> None:
    """No ping-pong between the forms: a refused form switches once, and
    once both are refused the reads stop for a week. Only a week after that
    refusal (or with another firmware) is the preferred form asked again."""
    source = Source(records(), refuse=frozenset({"date"}))
    state = HistoryState()
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    assert result.reason == "history_form_switched"
    assert state.mode == "entry"
    assert state.switched
    source.calls.clear()
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    assert result.reason is None
    assert all("entry" in query for query in source.queries())
    # Both forms refused: the reads stop for a week, no ping-pong.
    source.refuse = {"date", "entry"}
    state.position = 0
    source.calls.clear()
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    assert result.reason == "history_unsupported"
    assert result.defer == timedelta(days=7)
    assert state.mode == "entry"
    assert state.unsupported
    # A cycle within the week (for example after a restart) keeps the form
    # switched to and waits only for what is left of the week.
    state = roundtrip(state)
    source.calls.clear()
    result = await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, now=NOW + timedelta(days=6)
    )
    assert result.reason == "history_unsupported"
    assert source.queries() and all("entry" in query for query in source.queries())
    assert state.mode == "entry" and state.switched
    assert result.defer == timedelta(days=1)
    # A firmware update chooses again.
    source.refuse = set()
    source.calls.clear()
    result = await cycle(state, source, Sink(), firmware="05.05.00")
    assert state.mode == "date" and not state.switched and not state.unsupported
    assert state.unsupported_since is None


def forms(source: Source) -> list[str]:
    """The forms of the history reads, in order, each once."""
    asked = [next(iter(query), "date") for query in source.queries()]
    return list(dict.fromkeys(asked))


async def test_a_week_after_both_forms_refused_the_preferred_form_returns() -> None:
    """The form switched to may be one this firmware refuses for good (the
    preferred one was perhaps refused only by a passing fault): a week after
    both were refused, the import begins again in the preferred form, also
    across a restart, and keeps it when it answers."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    first = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    refused_at = NOW + timedelta(hours=3)
    second = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, now=refused_at)
    assert (first.reason, second.reason) == (
        "history_form_switched",
        "history_unsupported",
    )
    assert state.unsupported_since == refused_at
    source.refuse = {"entry"}
    state = roundtrip(state)
    source.calls.clear()
    sink = Sink()
    result = await cycle(
        state, source, sink, firmware=NEW_FIRMWARE, now=refused_at + UNSUPPORTED_WAIT
    )
    assert result.reason is None
    assert forms(source) == ["date"]
    assert state.mode == "date" and not state.switched and not state.unsupported
    assert state.unsupported_since is None
    assert sink.rows["heat_pump_electricity_heating"]


async def test_after_the_week_the_preferred_form_is_asked_once_then_waits() -> None:
    """Still refused after the week: one more switch, then another week of
    waiting; within it, no further switching back and forth."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, now=NOW + timedelta(hours=3)
    )
    when = NOW + timedelta(hours=3) + UNSUPPORTED_WAIT
    reasons, asked, waiting = [], [], []
    for _ in range(3):
        state = roundtrip(state)
        source.calls.clear()
        result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, now=when)
        reasons.append(result.reason)
        asked.append(forms(source))
        waiting.append(state.unsupported)
        when += timedelta(hours=3)
    assert reasons == [
        "history_form_switched",
        "history_unsupported",
        "history_unsupported",
    ]
    assert asked == [["date"], ["entry"], ["entry"]]
    assert waiting == [False, True, True]
    assert state.unsupported_since == NOW + timedelta(hours=3) + UNSUPPORTED_WAIT + (
        timedelta(hours=3)
    )


async def test_a_form_that_answers_again_within_the_week_ends_the_wait() -> None:
    """The form switched to answers again within the week: the wait ends, and
    a later refusal of both forms starts a new week of its own."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    assert state.unsupported_since == NOW
    source.refuse = {"date"}
    later = NOW + timedelta(days=2)
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, now=later)
    assert result.reason is None
    assert state.mode == "entry" and not state.unsupported
    assert state.unsupported_since is None
    source.refuse = {"date", "entry"}
    state.position = 0
    result = await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, now=later + timedelta(days=1)
    )
    assert result.reason == "history_unsupported"
    assert result.defer == UNSUPPORTED_WAIT


async def test_another_firmware_refused_in_both_forms_waits_a_week_of_its_own() -> None:
    """A new firmware chooses its form again and forgets the earlier wait:
    refused in both forms, it waits a full week from its own refusal."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    assert state.unsupported_since == NOW
    updated = NOW + timedelta(days=1)
    first = await cycle(state, source, Sink(), firmware="05.05.00", now=updated)
    later = updated + timedelta(hours=3)
    second = await cycle(state, source, Sink(), firmware="05.05.00", now=later)
    assert (first.reason, second.reason) == (
        "history_form_switched",
        "history_unsupported",
    )
    assert state.unsupported_since == later
    assert second.defer == UNSUPPORTED_WAIT


async def test_a_refusal_stored_without_its_time_keeps_the_time_it_was_found() -> None:
    """The week of a refusal stored without its time starts with the first
    cycle that finds it, also when that cycle ends early (a rate limit)."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    stored = json.loads(json.dumps(state.to_dict()))
    del stored["unsupported_since"]
    state = HistoryState.from_dict(stored)
    found = NOW + timedelta(days=30)
    source.calls.clear()
    source.errors[1] = RateLimited(retry_after=60)
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, now=found)
    assert result.reason == "rate_limited"
    state = roundtrip(state)
    assert state.unsupported and state.unsupported_since == found


async def test_a_refusal_stored_without_its_time_waits_a_week_from_now() -> None:
    """A state stored before the time of the refusal was kept: the week
    starts with the first cycle that finds it."""
    source = Source(records(), refuse=frozenset({"date", "entry"}))
    state = HistoryState()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, now=NOW + timedelta(hours=3)
    )
    stored = json.loads(json.dumps(state.to_dict()))
    del stored["unsupported_since"]
    state = HistoryState.from_dict(stored)
    assert state.unsupported and state.unsupported_since is None
    source.refuse = {"entry"}
    found = NOW + timedelta(days=30)
    source.calls.clear()
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, now=found)
    assert result.reason == "history_unsupported"
    assert forms(source) == ["entry"]
    assert state.unsupported_since == found
    assert result.defer == UNSUPPORTED_WAIT
    source.calls.clear()
    result = await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, now=found + UNSUPPORTED_WAIT
    )
    assert result.reason is None and forms(source) == ["date"]


async def test_a_rate_limit_while_paging_keeps_what_was_read() -> None:
    first = TODAY - timedelta(days=20)
    items = [day_record(first + timedelta(days=n)) for n in range(20)]
    source = Source(items, page=3)
    # gas unit, entries, two pages, then 429.
    source.errors[5] = RateLimited(retry_after=900)
    state = HistoryState()
    sink = Sink()
    result = await cycle(state, source, sink)
    assert result.reason == "rate_limited"
    assert result.retry_after == 900
    assert result.requests == 5
    assert state.position == 6
    assert len(sink.rows["heat_pump_electricity_heating"]) == 6
    source.errors.clear()
    source.calls.clear()
    await cycle(state, source, sink)
    # The entry of the last known day is read again first.
    assert source.queries()[0] == {"entry": 5}
    heating = sink.rows["heat_pump_electricity_heating"]
    assert heating[TODAY - timedelta(days=1)] == pytest.approx(20.0)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (RequestTimeout("timeout"), "request_timeout"),
        (ServiceUnavailable(503), "http_503"),
        (ResourceNotFound("/energy/historyEntries", 404), "http_404"),
    ],
)
async def test_a_failed_read_ends_the_cycle_and_keeps_the_state(error, reason) -> None:
    source = Source(records())
    source.errors[2] = error  # the number of entries
    state = HistoryState()
    result = await cycle(state, source, Sink())
    assert result.reason == reason
    assert state.position is None
    assert state.last_day is None


async def test_server_errors_in_three_cycles_count_as_a_refusal() -> None:
    source = Source(records())
    state = HistoryState(gas_checked_at=NOW)
    for expected in ("http_500", "http_500", "history_form_switched"):
        source.calls.clear()
        source.errors[1] = ServiceUnavailable(500)
        result = await cycle(state, source, Sink())
        assert result.reason == expected
    assert state.mode == "date"
    assert state.server_errors == 0


async def test_a_counter_that_went_back_reads_again_from_the_last_day() -> None:
    first = TODAY - timedelta(days=12)
    items = [day_record(first + timedelta(days=n)) for n in range(10)]
    source = Source(items, page=10)
    state = HistoryState()
    sink = Sink()
    await cycle(state, source, sink)
    before = sink.rows["heat_pump_electricity_heating"][state.last_day]
    # The controller starts its list again with two new days.
    source.items = [
        day_record(first + timedelta(days=9)),
        day_record(first + timedelta(days=10), eCh=2.0),
        day_record(first + timedelta(days=11), eCh=3.0),
    ]
    source.calls.clear()
    await cycle(state, source, sink)
    assert source.queries()[0] == {"entry": 0}
    sums = sink.rows["heat_pump_electricity_heating"]
    assert sums[first + timedelta(days=11)] == pytest.approx(before + 5.0)
    assert all(
        later >= earlier
        for earlier, later in zip(
            list(sums.values()), list(sums.values())[1:], strict=False
        )
    )


@pytest.mark.parametrize(
    ("unit", "token"),
    [
        ("m3", "m3"),
        ("m³", "m3"),
        ("L", "l"),
        ("MBtu", "mbtu"),
        ("kWh", "kwh"),
        (" KWH ", "kwh"),
        ("gallons", "other"),
        ("k\x07Wh", "other"),
        ("m3" * 200, "other"),
        (None, None),
    ],
)
async def test_gas_is_imported_in_every_unit_and_the_unit_is_a_plain_name(
    unit, token
) -> None:
    """P14.1: the gas unit never keeps gas out; it is kept as a token only,
    never as the controller's text."""
    source = Source(records(), gas_unit=unit)
    state = HistoryState()
    sink = Sink()
    result = await cycle(state, source, sink)
    assert result.reason is None
    assert sink.rows["gas_heating"][date(2026, 10, 10)] == pytest.approx(47.5)
    assert sink.rows["gas_hot_water"][date(2026, 10, 1)] == 2.0
    assert "heat_pump_electricity_heating" in sink.rows
    assert state.gas_unit == token
    assert state.gas_unit_confirmed is (token == "kwh")
    assert rrc_energy.gas_unit_token(unit) == token
    assert HistoryState.from_dict(state.to_dict()).gas_unit == token


async def test_a_missing_gas_unit_does_not_stop_the_cycle() -> None:
    source = Source(records())
    source.unit_error = ResourceNotFound("/energy/gas/unit", 404)
    state = HistoryState()
    sink = Sink()
    result = await cycle(state, source, sink)
    assert state.gas_unit_confirmed is False
    assert state.gas_unit is None
    assert result.reason is None
    assert state.last_day == date(2026, 10, 10)
    assert sink.rows["gas_heating"][date(2026, 10, 10)] == pytest.approx(47.5)
    # A unit read before stays through a server error; a refused path has
    # no unit.
    source.unit_error = ServiceUnavailable(500)
    state = HistoryState(gas_unit="m3", gas_checked_at=NOW - timedelta(days=1))
    result = await cycle(state, source, Sink())
    assert result.reason is None
    assert state.gas_unit == "m3"
    source.unit_error = ResourceNotFound("/energy/gas/unit", 404)
    await cycle(state, source, Sink(), now=NOW + timedelta(days=1))
    assert state.gas_unit is None
    # A rate limit there ends the cycle like everywhere else.
    source.unit_error = RateLimited(retry_after=None)
    state = HistoryState()
    result = await cycle(state, source, Sink())
    assert result.reason == "rate_limited"
    assert state.gas_checked_at is None


async def test_an_unanswered_first_gas_unit_holds_the_cycle() -> None:
    """The unit was never read and answers HTTP 500: the cycle reads no page,
    so no day is stored without its gas price. The next cycle asks again and
    prices every day for the unit read."""
    day = TODAY - timedelta(days=2)
    source = Source([day_record(day, gCh=10.0)], gas_unit="m3")
    source.unit_error = ServiceUnavailable(500)
    seen: list[str | None] = []

    def prices(unit: str | None) -> dict[str, float]:
        seen.append(unit)
        factor = rrc_energy.fuel_per_kwh(unit, "natural", "gas")
        return {"electricity": 0.30} | (
            {} if factor is None else {"fuel": 1.20 * factor}
        )

    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink, prices=prices)
    assert result.reason == "gas_unit_open"
    assert source.queries() == [] and source.names() == ["gas_unit"]
    assert sink.rows == {} and state.prices == {}
    assert state.gas_checked_at is None and state.last_day is None
    assert state.gas_unit_open_since == NOW
    state = roundtrip(state)
    source.unit_error = None
    source.items.append(day_record(YESTERDAY, gCh=10.0))
    seen.clear()
    later = NOW + timedelta(hours=3)
    result = await cycle(state, source, sink, prices=prices, now=later)
    assert result.reason is None
    assert seen == ["m3"]
    assert state.gas_unit == "m3" and state.gas_checked_at == later
    assert state.gas_unit_open_since is None
    fuel = 1.20 * 0.12307692
    assert state.prices[day]["fuel"] == pytest.approx(fuel)
    # Sums: both days have their gas cost.
    assert sink.rows["gas_heating_cost"] == {
        day: pytest.approx(10.0 * fuel),
        YESTERDAY: pytest.approx(20.0 * fuel),
    }


@pytest.mark.parametrize(
    ("heat_source_type", "held"),
    [
        ("Heatpump", False),
        ("heat pump", False),
        ("hybridGas", True),
        ("Boiler", True),
        (None, True),
    ],
)
async def test_a_heat_pump_alone_does_not_wait_for_the_gas_unit(
    heat_source_type: str | None, held: bool
) -> None:
    """X54: a controller of a heat pump alone that reports a gas price: an
    unanswered first gas unit holds the import no longer (no gas is burnt);
    a hybrid plant, a boiler or an unknown type still waits."""
    day = TODAY - timedelta(days=2)
    source = Source([day_record(day, gCh=0.0)], gas_unit="m3")
    source.unit_error = ServiceUnavailable(500)

    def prices(unit: str | None) -> dict[str, float]:
        factor = rrc_energy.fuel_per_kwh(unit, "natural", "gas")
        return {"electricity": 0.30} | (
            {} if factor is None else {"fuel": 1.20 * factor}
        )

    state, sink = HistoryState(), Sink()
    result = await cycle(
        state, source, sink, prices=prices, heat_source_type=heat_source_type
    )
    if held:
        assert result.reason == "gas_unit_open"
        assert sink.rows == {}
        return
    assert result.reason is None
    assert state.last_day == day
    assert "heat_pump_electricity_heating" in sink.rows or "gas_heating" in sink.rows
    assert state.prices[day] == {"electricity": 0.30}  # no fuel price guessed
    assert state.gas_checked_at is None  # the unit is asked again


async def test_a_gas_unit_unanswered_for_a_day_no_longer_holds_the_import() -> None:
    """A unit that answers HTTP 500 for a whole day holds the import no
    longer: the days come in without a gas price (never a price per m³
    taken per kWh), and the unit is still asked in every cycle."""
    day = TODAY - timedelta(days=2)
    source = Source([day_record(day, gCh=10.0)], gas_unit="m3")
    source.unit_error = ServiceUnavailable(500)
    seen: list[str | None] = []

    def prices(unit: str | None) -> dict[str, float]:
        seen.append(unit)
        factor = rrc_energy.fuel_per_kwh(unit, "natural", "gas")
        return {"electricity": 0.30} | (
            {} if factor is None else {"fuel": 1.20 * factor}
        )

    state, sink = HistoryState(), Sink()
    for hours in range(0, 24, 3):
        now = NOW + timedelta(hours=hours)
        result = await cycle(state, source, sink, prices=prices, now=now)
        assert result.reason == "gas_unit_open", hours
        assert sink.rows == {}
        state = roundtrip(state)
    day_later = NOW + timedelta(hours=24)
    seen.clear()
    result = await cycle(state, source, sink, prices=prices, now=day_later)
    assert result.reason is None
    assert seen[-1] == "other" and "m3" not in seen
    assert state.gas_checked_at is None
    assert state.prices[day] == {"electricity": 0.30}
    assert sink.rows["gas_heating"][day] == pytest.approx(10.0)
    assert "gas_heating_cost" not in sink.rows
    # Still asked: once it answers, the days from then on have a gas price.
    source.unit_error = None
    source.items.append(day_record(YESTERDAY, gCh=10.0))
    state = roundtrip(state)
    await cycle(state, source, sink, prices=prices, now=day_later + timedelta(hours=3))
    assert seen[-1] == "m3" and state.gas_unit_open_since is None
    assert sink.rows["gas_heating_cost"] == {
        YESTERDAY: pytest.approx(10.0 * 1.20 * 0.12307692)
    }


def electricity_only(unit: str | None) -> dict[str, float]:
    """A heat pump without a gas price: no price follows the gas unit."""
    return {"electricity": 0.30}


def tariff_per_kwh(unit: str | None) -> dict[str, float]:
    """A hybrid system: its gas tariff is a price per kWh whatever the unit."""
    return {"electricity": 0.30, "fuel": 0.12}


def priced_per_unit(unit: str | None) -> dict[str, float]:
    """The gas price of the energy view, per unit of the selected gas unit."""
    factor = rrc_energy.fuel_per_kwh(unit, "natural", "gas")
    return {"electricity": 0.30} | ({} if factor is None else {"fuel": 1.20 * factor})


@pytest.mark.parametrize(
    "prices",
    [None, electricity_only, tariff_per_kwh],
    ids=["no_prices", "electricity_only", "tariff_per_kwh"],
)
async def test_an_unanswered_gas_unit_holds_nothing_when_no_price_follows_it(
    prices,
) -> None:
    """No price depends on the gas unit: a unit answered with HTTP 500 holds
    no day back (it would change no cost). The unit is still asked in the
    next cycle."""
    day = TODAY - timedelta(days=2)
    source = Source([day_record(day, eCh=4.0)], gas_unit=None)
    source.unit_error = ServiceUnavailable(500)
    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink, prices=prices)
    assert result.reason is None
    assert sink.rows["heat_pump_electricity_heating"][day] == pytest.approx(4.0)
    assert state.gas_checked_at is None and state.gas_unit_open_since is None
    state = roundtrip(state)
    source.calls.clear()
    await cycle(state, source, sink, prices=prices, now=NOW + timedelta(hours=3))
    assert source.names()[0] == "gas_unit"


async def test_the_gas_unit_is_read_again_after_a_day() -> None:
    source = Source([], gas_unit="kWh")
    state = HistoryState()
    await cycle(state, source, Sink())
    await cycle(state, source, Sink(), now=NOW + timedelta(hours=23))
    assert [name for name, _ in source.calls].count("gas_unit") == 1
    await cycle(state, source, Sink(), now=NOW + timedelta(hours=24))
    assert [name for name, _ in source.calls].count("gas_unit") == 2


async def test_an_old_change_gives_its_reason() -> None:
    first = TODAY - timedelta(days=60)
    items = [day_record(first + timedelta(days=n)) for n in range(59)]
    source = Source(items, page=100)
    state = HistoryState()
    await cycle(state, source, Sink())
    source.items = [day_record(first, eCh=7.0)]
    state.position = 0
    result = await cycle(state, source, Sink())
    assert result.reason == "history_change_outside_window"


# ------------------------------------------------- deep review (SYSTEM-01..05)
def at(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=9)


def legacy_record(day: date, **values: float) -> dict[str, object]:
    """A record of older firmware: ``eCH``/``eHW`` instead of the keys."""
    return {"d": day.strftime("%d-%m-%Y"), "T": 5.0, "eCH": 3.0, "eHW": 1.0, **values}


def ascending(sums: dict[date, float]) -> bool:
    values = [sums[day] for day in sorted(sums)]
    return all(later >= earlier for earlier, later in itertools.pairwise(values))


async def test_by_entry_the_running_day_is_read_again_once_complete() -> None:
    """SYSTEM-01: the controller lists the running day as its last entry."""
    first = date(2026, 10, 15)
    items = [day_record(first + timedelta(days=n)) for n in range(4)]  # 15.-18.
    items.append(day_record(date(2026, 10, 19), eCh=0.5))  # running
    state, source, sink = HistoryState(), Source(items), Sink()
    day = date(2026, 10, 19)
    await cycle(state, source, sink, today=day, now=at(day))
    assert state.last_day == date(2026, 10, 18)
    assert state.position == 4  # the entry of the running day
    # A day later the 19th is complete and the 20th runs.
    items[-1] = day_record(date(2026, 10, 19), eCh=3.0)
    items.append(day_record(date(2026, 10, 20), eCh=0.2))
    source.calls.clear()
    day = date(2026, 10, 20)
    await cycle(state, source, sink, today=day, now=at(day))
    assert source.queries() == [{"entry": 3}]
    heating = sink.rows["heat_pump_electricity_heating"]
    assert heating[date(2026, 10, 19)] == pytest.approx(7.0)
    assert date(2026, 10, 20) not in heating
    assert state.last_day == date(2026, 10, 19)
    assert state.position == 5
    assert ascending(heating)


async def test_by_entry_a_full_history_is_followed_day_by_day() -> None:
    """SYSTEM-03: a full history keeps its number of entries and drops its
    oldest day, so the same index holds a later day each day."""
    first = date(2026, 9, 1)
    items = [day_record(first + timedelta(days=n)) for n in range(30)]
    state, source, sink = HistoryState(), Source(items, page=40), Sink()
    day = date(2026, 10, 1)
    await cycle(state, source, sink, today=day, now=at(day))
    assert state.last_day == date(2026, 9, 30)
    source.items = [*items[1:], day_record(date(2026, 10, 1), eCh=2.0)]
    assert len(source.items) == 30
    day = date(2026, 10, 2)
    result = await cycle(state, source, sink, today=day, now=at(day))
    assert result.reason is None
    heating = sink.rows["heat_pump_electricity_heating"]
    assert state.last_day == date(2026, 10, 1)
    assert heating[date(2026, 10, 1)] == pytest.approx(32.0)
    # Three days later three more dropped out; still nothing is lost.
    later = [day_record(date(2026, 10, 2) + timedelta(days=n)) for n in range(3)]
    source.items = [*source.items[3:], *later]
    assert len(source.items) == 30
    day = date(2026, 10, 5)
    await cycle(state, source, sink, today=day, now=at(day))
    assert state.last_day == date(2026, 10, 4)
    assert heating[date(2026, 10, 4)] == pytest.approx(35.0)
    assert sorted(heating)[-4:] == [date(2026, 10, n) for n in range(1, 5)]
    assert ascending(heating)


@pytest.mark.parametrize(
    ("heat_source", "meaning"),
    [
        ("Heatpump", "electricity"),
        ("Hybrid", "electricity"),
        ("Hybrid_Gas", "electricity"),
        ("Hybrid_Oil", "electricity"),
        ("Boiler", "gas"),
        ("No_Applicance", "gas"),
        ("GasBoiler", "gas"),
        ("Unknown", "gas"),
        ("", "gas"),
        (None, "gas"),
        (3, "gas"),
    ],
)
def test_older_keys_follow_the_heat_source_type(heat_source, meaning) -> None:
    assert legacy_meaning(heat_source) == meaning


def test_older_keys_on_a_boiler_are_gas_never_heat_pump_electricity() -> None:
    """SYSTEM-02: ``eCH``/``eHW`` are gas on a boiler, no appliance or an
    unknown type; without a known meaning they are left out."""
    item = {"d": "01-10-2026", "T": 5.0, "eCH": 7.0, "eHW": 2.0}
    (gas,), _ = parse_records([item], "gas")
    assert dict(gas.values) == {
        "outdoor_temperature": 5.0,
        "gas_heating": 7.0,
        "gas_hot_water": 2.0,
    }
    (electric,), _ = parse_records([item], "electricity")
    assert dict(electric.values) == {
        "outdoor_temperature": 5.0,
        "heat_pump_electricity_heating": 7.0,
        "heat_pump_electricity_hot_water": 2.0,
    }
    (unknown,), _ = parse_records([item])
    assert dict(unknown.values) == {"outdoor_temperature": 5.0}
    assert uses_legacy_keys([item])
    assert not uses_legacy_keys([day_record(TODAY), "x", {"eCH": None}])


@pytest.mark.parametrize("unit", ["m3", "kWh", "L"])
async def test_a_boiler_with_older_keys_imports_them_as_gas_in_every_unit(
    unit,
) -> None:
    first = TODAY - timedelta(days=5)
    items = [legacy_record(first + timedelta(days=n)) for n in range(5)]
    source = Source(items, heat_source="Boiler", gas_unit=unit)
    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink)
    assert state.heat_source == "gas"
    assert not [slug for slug in sink.rows if slug.startswith("heat_pump")]
    assert result.reason is None
    assert sink.rows["gas_heating"][TODAY - timedelta(days=1)] == 15.0
    assert sink.rows["gas_hot_water"][TODAY - timedelta(days=1)] == 5.0
    assert state.last_day == TODAY - timedelta(days=1)
    # The type is read once, not in every cycle.
    await cycle(state, source, sink)
    assert [name for name, _ in source.calls].count("heat_source_type") == 1


async def test_the_heat_source_type_is_read_only_for_older_keys() -> None:
    source = Source([day_record(TODAY - timedelta(days=1))])
    await cycle(HistoryState(), source, Sink())
    assert "heat_source_type" not in [name for name, _ in source.calls]
    # A type the coordinator already read costs no request.
    source = Source([legacy_record(TODAY - timedelta(days=1))], heat_source=None)
    sink = Sink()
    await cycle(HistoryState(), source, sink, heat_source_type="Heatpump")
    assert "heat_source_type" not in [name for name, _ in source.calls]
    assert sink.rows["heat_pump_electricity_heating"] == {
        TODAY - timedelta(days=1): 3.0
    }


async def test_an_unreadable_heat_source_type_keeps_the_answer_for_later() -> None:
    """E2: a type answered with 5xx holds the days with older keys for up to
    ``HEAT_SOURCE_WAIT``; the type is read again in every cycle."""
    assert timedelta(hours=24) == HEAT_SOURCE_WAIT
    first = TODAY - timedelta(days=3)
    items = [legacy_record(first + timedelta(days=n)) for n in range(3)]
    source = Source(items)
    source.type_error = ServiceUnavailable(500)
    state, sink = HistoryState(), Sink()
    # Every three hours for just under a day: held, nothing lost.
    for hours in range(0, 24, 3):
        when = NOW + timedelta(hours=hours)
        result = await cycle(state, source, sink, now=when)
        assert result.reason == "heat_source_type_unavailable", hours
        # Nothing taken and nothing passed: the page is read again.
        assert sink.rows == {}
        assert state.last_day is None and state.position is None
        assert state.cursor is None
        assert state.server_errors == 0 and not state.switched
        assert state.heat_source_unreadable_since == NOW
        assert result.requests <= MAX_REQUESTS
    assert state.heat_source_errors == 8
    held = HistoryState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert held.heat_source_unreadable_since == NOW  # stored for a restart
    # One second before the day is over: still held.
    result = await cycle(
        state, source, sink, now=NOW + HEAT_SOURCE_WAIT - timedelta(seconds=1)
    )
    assert result.reason == "heat_source_type_unavailable"
    # VER-04: after the day the answers are taken without their older keys,
    # never as gas or heat pump electricity, and no type is stored; one read
    # of the type per cycle, not per page.
    source.page_size = 1
    reads = [name for name, _ in source.calls].count("heat_source_type")
    result = await cycle(state, source, sink, now=NOW + HEAT_SOURCE_WAIT)
    assert result.reason == "legacy_keys_ambiguous"
    assert state.heat_source is None
    assert set(sink.rows) == {"outdoor_temperature"}
    assert state.last_day == TODAY - timedelta(days=1)
    assert [name for name, _ in source.calls].count("heat_source_type") == reads + 1
    # The next cycle reads the type again; once it answers, it is stored
    # and the older keys follow it from the last known day on (read again).
    source.items.append(legacy_record(TODAY))
    source.type_error = None
    await cycle(
        state,
        source,
        sink,
        today=TODAY + timedelta(days=1),
        now=NOW + timedelta(days=1, hours=3),
    )
    assert [name for name, _ in source.calls].count("heat_source_type") == reads + 2
    assert state.heat_source == "electricity" and state.heat_source_errors == 0
    assert state.heat_source_unreadable_since is None
    assert sink.rows["heat_pump_electricity_heating"] == {
        TODAY - timedelta(days=1): 3.0,
        TODAY: 6.0,
    }
    assert "gas_heating" not in sink.rows


async def test_a_type_readable_within_the_day_loses_no_value() -> None:
    """E2: the held days are imported with their older keys once the type
    answers, here 21 hours after the first server error."""
    first = TODAY - timedelta(days=3)
    items = [legacy_record(first + timedelta(days=n)) for n in range(3)]
    source = Source(items, heat_source="Boiler", gas_unit="kWh")
    source.type_error = ServiceUnavailable(503)
    state, sink = HistoryState(), Sink()
    for hours in range(0, 21, 3):
        result = await cycle(state, source, sink, now=NOW + timedelta(hours=hours))
        assert result.reason == "heat_source_type_unavailable"
    assert sink.rows == {}
    source.type_error = None
    result = await cycle(state, source, sink, now=NOW + timedelta(hours=21))
    assert result.reason is None
    assert state.heat_source == "gas"
    assert state.heat_source_unreadable_since is None
    # Every day, with both older values as gas (its unit is confirmed),
    # never as heat pump electricity.
    assert sink.rows["gas_heating"] == {
        first: 3.0,
        first + timedelta(days=1): 6.0,
        first + timedelta(days=2): 9.0,
    }
    assert sink.rows["gas_hot_water"][TODAY - timedelta(days=1)] == 3.0
    assert not [slug for slug in sink.rows if slug.startswith("heat_pump")]
    # A refused type (4xx) is an unknown type at once: gas, no waiting.
    refused = Source(items, gas_unit="m3")
    refused.type_error = ResourceNotFound(HEAT_SOURCE_TYPE_PATH, 404)
    state, sink = HistoryState(), Sink()
    result = await cycle(state, refused, sink)
    assert state.heat_source == "gas"
    assert state.heat_source_unreadable_since is None
    assert result.reason is None
    assert set(sink.rows) == {"outdoor_temperature", "gas_heating", "gas_hot_water"}


async def test_a_firmware_update_ends_the_wait_for_the_type() -> None:
    items = [legacy_record(TODAY - timedelta(days=1))]
    source = Source(items)
    source.type_error = ServiceUnavailable(500)
    state = HistoryState()
    await cycle(state, source, Sink())
    assert state.heat_source_unreadable_since == NOW
    # The day starts again with another firmware.
    later = NOW + timedelta(hours=23)
    result = await cycle(state, source, Sink(), firmware="05.02.08", now=later)
    assert result.reason == "heat_source_type_unavailable"
    assert state.heat_source_unreadable_since == later
    assert state.heat_source_errors == 1
    # A type known from the readings ends the wait as well.
    await cycle(state, source, Sink(), firmware="05.02.08", heat_source_type="Boiler")
    assert state.heat_source_unreadable_since is None
    assert state.heat_source_errors == 0


async def test_the_wait_for_the_type_survives_a_restart() -> None:
    """E2: the start of the wait is stored; a restart neither starts the day
    again nor ends it early."""
    items = [legacy_record(TODAY - timedelta(days=1))]
    source = Source(items)
    source.type_error = ServiceUnavailable(500)
    state = HistoryState()
    await cycle(state, source, Sink())
    restored = HistoryState.from_dict(json.loads(json.dumps(state.to_dict())))
    result = await cycle(restored, source, Sink(), now=NOW + timedelta(hours=12))
    assert result.reason == "heat_source_type_unavailable"
    assert restored.heat_source_unreadable_since == NOW
    restored = HistoryState.from_dict(json.loads(json.dumps(restored.to_dict())))
    result = await cycle(restored, source, Sink(), now=NOW + HEAT_SOURCE_WAIT)
    assert result.reason == "legacy_keys_ambiguous"


async def test_other_answers_to_the_type_read() -> None:
    first = TODAY - timedelta(days=3)
    items = [legacy_record(first + timedelta(days=n)) for n in range(3)]
    # A refused path is an unknown type at once.
    source = Source(items)
    source.type_error = ResourceNotFound(HEAT_SOURCE_TYPE_PATH, 404)
    state = HistoryState()
    await cycle(state, source, Sink())
    assert state.heat_source == "gas"
    # A rate limit there ends the cycle like everywhere else.
    source.type_error = RateLimited(retry_after=60)
    state = HistoryState()
    result = await cycle(state, source, Sink())
    assert result.reason == "rate_limited"
    assert state.heat_source is None and state.last_day is None
    # A firmware update reads the type again.
    state.heat_source = "gas"
    source.type_error = None
    await cycle(state, source, Sink(), firmware="05.02.08")
    assert state.heat_source == "electricity"


async def test_by_date_a_day_without_a_record_never_stops_the_import() -> None:
    """SYSTEM-04: the controller answers a day without a record with an
    empty list; every query names a day it has."""
    offsets = (0, 1, 2, 5, 6, 9, 10, 11)
    days = [date(2026, 10, 1) + timedelta(days=n) for n in offsets]
    items = [day_record(day) for day in days]
    source = Source(items, page=3, exact=True)
    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert result.reason is None
    queries = source.queries()
    assert queries[0] == {}
    assert all(date.fromisoformat(str(q["date"])) in days for q in queries[1:])
    heating = sink.rows["heat_pump_electricity_heating"]
    assert sorted(heating) == days
    assert heating[days[-1]] == pytest.approx(8.0)
    # Days after another gap come with the next cycle.
    source.items = [
        *items,
        day_record(date(2026, 10, 15)),
        day_record(date(2026, 10, 16)),
    ]
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.queries()[0] == {"date": "2026-10-12"}
    assert state.last_day == date(2026, 10, 16)
    assert heating[date(2026, 10, 16)] == pytest.approx(10.0)


@pytest.mark.parametrize("exact", [False, True])
async def test_by_date_a_long_history_is_read_from_its_first_day(exact) -> None:
    """P14.2: no jump to a limit; the reads go on from the first day over as
    many cycles as it takes, never asking for a day before it."""
    first = TODAY - timedelta(days=DIGEST_DAYS + 30)
    days = [first + timedelta(days=n) for n in range(DIGEST_DAYS + 30)]
    if exact:
        days = [day for day in days if day.day != 15]  # gaps in the history
    items = [day_record(day) for day in days]
    source = Source(items, page=20, exact=exact)
    state, sink = HistoryState(gas_checked_at=NOW), Sink()
    cursors: list[date | None] = []
    queries: list[object] = []
    while state.last_day != TODAY - timedelta(days=1):
        assert len(cursors) < 6
        source.calls.clear()
        result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
        assert result.requests <= MAX_REQUESTS
        cursors.append(state.cursor)
        queries.extend(source.queries())
    assert len(cursors) >= 3
    assert queries[0] == {}
    assert all(
        date.fromisoformat(str(query["date"])) >= first  # type: ignore[index]
        for query in queries[1:]
    )
    assert cursors == sorted(cursors)
    assert state.caught_up
    assert state.first_day == first
    heating = sink.rows["heat_pump_electricity_heating"]
    assert sorted(heating) == days
    assert heating[TODAY - timedelta(days=1)] == pytest.approx(len(days))
    assert ascending(heating)


async def test_by_date_a_history_that_started_again_is_read_from_its_start() -> None:
    items = [day_record(date(2026, 10, 1) + timedelta(days=n)) for n in range(5)]
    source = Source(items, page=10, exact=True)
    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert state.cursor == date(2026, 10, 5)
    # The controller lost its history and starts again on 8 October.
    source.items = [
        day_record(date(2026, 10, 8)),
        day_record(date(2026, 10, 9), eCh=2.0),
    ]
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.queries() == [{"date": "2026-10-05"}, {}, {"date": "2026-10-09"}]
    heating = sink.rows["heat_pump_electricity_heating"]
    assert heating[date(2026, 10, 9)] == pytest.approx(8.0)
    assert ascending(heating)
    # The new start is the known day from now on.
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.queries() == [{"date": "2026-10-09"}]


async def test_an_empty_history_by_date_asks_once_per_cycle() -> None:
    source = Source([], exact=True)
    state = HistoryState(gas_checked_at=NOW)
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE)
    # Nothing failed, but there is nothing to import either.
    assert result.reason == "no_records"
    assert source.queries() == [{}]
    assert state.cursor is None and state.last_day is None


def test_an_empty_state_goes_on_from_the_recorded_statistics() -> None:
    """SYSTEM-05: the sums go on from the rows recorded before."""
    state = HistoryState()
    continue_from(
        state,
        {
            "heat_pump_electricity_heating": (date(2026, 10, 5), 100.0),
            "outdoor_temperature": (date(2026, 10, 5), None),
            "pS_unknown": (date(2026, 10, 9), 1.0),
        },
    )
    assert state.statistics_checked
    assert state.floor == state.last_day == date(2026, 10, 5)
    rows = merge(state, parsed(), TODAY)
    heating = dict(rows["heat_pump_electricity_heating"])
    # Days up to 5 October are recorded: never written again.
    assert min(heating) == date(2026, 10, 6)
    assert heating[date(2026, 10, 6)] == pytest.approx(105.5)
    # 5.5 + 6.5 (the later 7 October) + 4.5 + 4 + 3 on top of 100.
    assert heating[date(2026, 10, 10)] == pytest.approx(123.5)
    assert min(dict(rows["outdoor_temperature"])) == date(2026, 10, 6)
    # A statistic not recorded before starts at zero, as without rows.
    hot_water = dict(rows["heat_pump_electricity_hot_water"])
    assert hot_water[date(2026, 10, 6)] == pytest.approx(1.5)
    # A re-read of a recorded day changes nothing.
    assert (
        merge(state, parse_records([day_record(date(2026, 10, 5), eCh=50.0)])[0], TODAY)
        == {}
    )
    # Nothing recorded: the state only notes that it looked.
    empty = HistoryState()
    continue_from(empty, {})
    assert empty == HistoryState(statistics_checked=True)
    # A broken sum never runs a statistic below zero.
    broken = HistoryState()
    continue_from(
        broken,
        {
            "heat_pump_electricity_heating": (date(2026, 10, 5), -3.0),
            "gas_heating": (date(2026, 10, 5), math.nan),
        },
    )
    assert broken.base == {"heat_pump_electricity_heating": 0.0, "gas_heating": 0.0}


# ---------------------------------------- P14.1/P14.2/P14.7: second reading
YESTERDAY = TODAY - timedelta(days=1)
# The fields of an import state as 0.9.3-beta.6 stored it.
BETA6_FIELDS = frozenset(
    {
        "version",
        "mode",
        "switched",
        "unsupported",
        "firmware",
        "position",
        "entries",
        "last_day",
        "cursor",
        "floor",
        "statistics_checked",
        "heat_source",
        "heat_source_errors",
        "heat_source_unreadable_since",
        "base",
        "recent",
        "active",
        "digests",
        "gas_unit_confirmed",
        "gas_seen",
        "server_errors",
        "gas_checked_at",
        "next_due",
        "reason",
        "cycles",
        "last_requests",
        "imported_days",
        "invalid_records",
        "records_seen",
        "old_changes",
    }
)


def history(days: int, **values: float) -> list[dict[str, object]]:
    """``days`` completed days up to yesterday."""
    first = TODAY - timedelta(days=days)
    return [day_record(first + timedelta(days=n), **values) for n in range(days)]


def boiler_record(day: date, **values: float) -> dict[str, object]:
    """A hybrid day: boiler heat and gas next to heat pump and solar values."""
    return {
        "d": day.strftime("%d-%m-%Y"),
        "T": 5.0,
        "pChB": 10.0,
        "pHwB": 5.0,
        "gCh": 20.0,
        "gHw": 10.0,
        "eChB": 1.0,
        "eHwB": 0.5,
        "pS": 2.0,
        "eCh": 3.0,
        "pChH": 9.0,
        **values,
    }


def beta6_state(items: list[dict[str, object]], *, gas: bool) -> HistoryState:
    """What 0.9.3-beta.6 stored after importing ``items`` by date: at most
    the last 400 days, gas only with the unit kWh, no second reading."""
    kept = items[-400:]
    if not gas:
        kept = [
            {key: value for key, value in item.items() if key not in ("gCh", "gHw")}
            for item in kept
        ]
    state = HistoryState(mode="date", firmware=NEW_FIRMWARE, gas_unit_confirmed=gas)
    merge(state, parse_records(kept, "electricity")[0], TODAY)
    state.cursor = state.last_day
    stored = json.loads(json.dumps(state.to_dict()))
    return HistoryState.from_dict(
        {key: value for key, value in stored.items() if key in BETA6_FIELDS}
    )


async def reload(
    state: HistoryState,
    source: Source,
    sink: Sink,
    replace: Replace,
    *,
    restart: bool = False,
    offset: tuple[object, float | None, float | None] | None = None,
    firmware: str = NEW_FIRMWARE,
) -> tuple[HistoryState, list[object]]:
    """Cycles until the second reading is written, each within the budget;
    ``restart`` stores and reads the state again after every cycle."""
    written = len(replace.calls)
    queries: list[object] = []
    for _ in range(12):
        source.calls.clear()
        result = await cycle(
            state, source, sink, firmware=firmware, replace=replace, offset=offset
        )
        assert result.requests <= MAX_REQUESTS
        queries.extend(source.queries())
        if len(replace.calls) > written:
            return state, queries
        if restart:
            state = roundtrip(state)
    raise AssertionError("the second reading did not finish")


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("gas_in_store", [False, True])
async def test_a_beta6_import_reads_the_whole_history_once_and_rewrites_the_sums(
    gas_in_store, restart
) -> None:
    """U-32: a plant that imported with beta.6 (its last 400 days, gas only
    with the unit kWh) reads its whole history once more, and every sum is
    written anew from the first day, the gas in m³ included. A restart in
    between goes on at the cursor of the second reading."""
    items = history(1000, gCh=2.0)
    days = [parse_day(item["d"]) for item in items]
    state = beta6_state(items, gas=gas_in_store)
    assert not state.reloaded and state.rebuild is None
    # The sums before: the last 400 days, gas only with the unit kWh.
    sum_before = rrc_energy._sum_before
    assert sum_before(state, "heat_pump_electricity_heating", TODAY) == 400.0
    assert ("gas_heating" in state.active) is gas_in_store
    source = Source(items, page=50, gas_unit="m3")
    replace, sink = Replace(), Sink()
    state, queries = await reload(state, source, sink, replace, restart=restart)
    # Read once from the first day on, never from the start again.
    assert queries.count({}) == 1
    (rows,) = replace.calls
    for slug, per_day in (("heat_pump_electricity_heating", 1.0), ("gas_heating", 2.0)):
        assert [day for day, _ in rows[slug]] == days, slug  # each day once
        assert [value for _, value in rows[slug]] == pytest.approx(
            [per_day * (n + 1) for n in range(1000)]
        )
    assert [day for day, _ in rows["outdoor_temperature"]] == days
    assert state.reloaded and state.rebuild is None and state.rebuild_rows == {}
    assert state.rebuilds == 1 and state.rebuild_reason is None
    assert state.floor is None and state.first_day == days[0]
    assert sum_before(state, "gas_heating", TODAY) == pytest.approx(2000.0)
    # Another start reads nothing again; the next day goes on from the
    # rewritten sums.
    state = roundtrip(state)
    source.items = [*items, day_record(TODAY, gCh=2.0)]
    source.calls.clear()
    tomorrow = TODAY + timedelta(days=1)
    await cycle(
        state,
        source,
        sink,
        firmware=NEW_FIRMWARE,
        replace=replace,
        today=tomorrow,
        now=NOW + timedelta(days=1),
    )
    assert source.queries()[0] == {"date": YESTERDAY.isoformat()}
    assert {} not in source.queries()
    assert len(replace.calls) == 1
    assert sink.rows["heat_pump_electricity_heating"][TODAY] == pytest.approx(1001.0)
    assert sink.rows["gas_heating"][TODAY] == pytest.approx(2002.0)


async def test_the_rewritten_sums_go_on_from_the_recorded_row_before_them() -> None:
    """A day the controller no longer keeps stays recorded: the second
    reading starts from its sum, and so does every later day."""
    items = history(100)
    state = beta6_state(items, gas=True)
    replace = Replace({"heat_pump_electricity_heating": 50.0})
    sink = Sink()
    state, _ = await reload(state, Source(items, page=50), sink, replace)
    assert dict(replace.calls[0]["heat_pump_electricity_heating"])[
        YESTERDAY
    ] == pytest.approx(100.0)
    source = Source([*items, day_record(TODAY)], page=50)
    await cycle(
        state,
        source,
        sink,
        firmware=NEW_FIRMWARE,
        replace=replace,
        today=TODAY + timedelta(days=1),
    )
    assert sink.rows["heat_pump_electricity_heating"][TODAY] == pytest.approx(151.0)


async def test_a_beta6_store_reads_the_gas_unit_before_any_gas_price() -> None:
    """U-32 after the update: beta.6 stored when it last checked the gas
    unit, but not the unit itself. The first cycle reads the unit before it
    prices anything, so the second reading prices the gas per m³ as the
    controller shows it, never a price per m³ taken per kWh."""
    items = history(40, gCh=2.0)
    data = json.loads(json.dumps(beta6_state(items, gas=False).to_dict()))
    data["gas_checked_at"] = (NOW - timedelta(hours=2)).isoformat()
    state = HistoryState.from_dict(
        {key: value for key, value in data.items() if key in BETA6_FIELDS}
    )
    source = Source(items, page=50, gas_unit="m3")
    seen: list[str | None] = []

    def prices(unit: str | None) -> dict[str, float]:
        seen.append(unit)
        factor = rrc_energy.fuel_per_kwh(unit, "natural", "gas")
        return {"electricity": 0.30} | (
            {} if factor is None else {"fuel": 1.20 * factor}
        )

    replace, sink = Replace(), Sink()
    for n in range(8):
        await cycle(
            state,
            source,
            sink,
            firmware=NEW_FIRMWARE,
            replace=replace,
            prices=prices,
            now=NOW + timedelta(hours=3 * n),
        )
        if replace.calls:
            break
    assert replace.calls, "the second reading did not finish"
    assert seen[0] == "m3"
    assert source.names()[0] == "gas_unit"
    assert state.gas_unit == "m3" and state.gas_checked_at == NOW
    cost = replace.calls[0]["gas_heating_cost"]
    # 40 days of 2 kWh at 1.20 per m³ of natural gas.
    expected = 2.0 * 40 * 1.20 * rrc_energy.NATURAL_GAS_M3_PER_KWH
    assert cost[-1][1] == pytest.approx(expected)


@pytest.mark.parametrize("unit", [None, "kwh", "m3"])
def test_a_stored_gas_check_counts_only_with_the_unit_it_found(unit) -> None:
    """A state stored with its gas unit (none at all included) keeps the
    time of its check; one stored before the unit was kept checks again."""
    checked = NOW - timedelta(hours=2)
    stored = json.loads(
        json.dumps(HistoryState(gas_unit=unit, gas_checked_at=checked).to_dict())
    )
    restored = HistoryState.from_dict(stored)
    assert restored.gas_checked_at == checked and restored.gas_unit == unit
    del stored["gas_unit"]
    assert HistoryState.from_dict(stored).gas_checked_at is None


def beta6_store(items: list[dict[str, object]], *, gas: bool) -> HistoryState:
    """``beta6_state`` as read after the update, with the gas unit checked
    two hours before it (beta.6 stored the time of the check, not the unit)."""
    data = json.loads(json.dumps(beta6_state(items, gas=gas).to_dict()))
    data["gas_checked_at"] = (NOW - timedelta(hours=2)).isoformat()
    return HistoryState.from_dict(
        {key: value for key, value in data.items() if key in BETA6_FIELDS}
    )


async def cycles_until_rewritten(
    state: HistoryState, source: Source, prices: object, hours: range
) -> tuple[Replace, list[str | None]]:
    """Cycles (each after a restart) until the second reading is written."""
    replace, sink, reasons = Replace(), Sink(), []
    for hour in hours:
        state = roundtrip(state)
        result = await cycle(
            state,
            source,
            sink,
            firmware=NEW_FIRMWARE,
            replace=replace,
            prices=prices,
            now=NOW + timedelta(hours=hour),
        )
        reasons.append(result.reason)
        if replace.calls:
            break
    return replace, reasons


@pytest.mark.parametrize("prices", [None, electricity_only, tariff_per_kwh])
async def test_a_beta6_store_without_a_unit_dependent_price_is_not_held(
    prices,
) -> None:
    """After the update the gas unit is read again; a controller that
    answers it with HTTP 500 holds nothing back while no price follows the
    unit: the second reading runs in the first cycle, as before the update."""
    items = history(40)
    source = Source(items, page=50, gas_unit=None)
    source.unit_error = ServiceUnavailable(500)
    replace, reasons = await cycles_until_rewritten(
        beta6_store(items, gas=False), source, prices, range(0, 6, 3)
    )
    assert reasons[0] is None, reasons
    assert replace.calls
    assert len(replace.calls[0]["heat_pump_electricity_heating"]) == 40


async def test_a_beta6_store_with_a_price_per_gas_unit_waits_for_the_unit() -> None:
    """With a gas price per unit of the selected gas unit, the update still
    waits for the unit (at most a day), so no gas cost is priced per kWh
    that the controller prices per m³."""
    items = history(40, gCh=2.0)
    source = Source(items, page=50, gas_unit="m3")
    source.unit_error = ServiceUnavailable(500)
    state = beta6_store(items, gas=False)
    result = await cycle(
        state, source, Sink(), firmware=NEW_FIRMWARE, prices=priced_per_unit
    )
    assert result.reason == "gas_unit_open"
    source.unit_error = None
    replace, _reasons = await cycles_until_rewritten(
        state, source, priced_per_unit, range(3, 30, 3)
    )
    cost = replace.calls[0]["gas_heating_cost"]
    assert cost[-1][1] == pytest.approx(
        2.0 * 40 * 1.20 * rrc_energy.NATURAL_GAS_M3_PER_KWH
    )


async def test_a_beta6_store_with_kwh_confirmed_keeps_its_gas_cost() -> None:
    """beta.6 stored a confirmed kWh only when the unit read kWh: that unit
    is kept with the time of its check, so a server error on the first read
    after the update neither holds the import nor drops the gas costs of the
    second reading."""
    items = history(40, gCh=2.0)
    source = Source(items, page=50, gas_unit="kWh")
    source.unit_error = ServiceUnavailable(503)
    state = beta6_store(items, gas=True)
    assert state.gas_unit == "kwh" and state.gas_checked_at is not None
    replace, reasons = await cycles_until_rewritten(
        state, source, priced_per_unit, range(0, 40, 3)
    )
    assert "gas_unit_open" not in reasons
    cost = replace.calls[0]["gas_heating_cost"]
    assert cost[-1][1] == pytest.approx(2.0 * 40 * 1.20)


@pytest.mark.parametrize(
    ("confirmed", "unit", "checked"),
    [(True, "kwh", True), (False, None, False), (None, None, False)],
)
def test_a_beta6_store_keeps_only_a_confirmed_kwh(confirmed, unit, checked) -> None:
    """Without the unit itself, only beta.6's confirmed kWh is certain (it
    was set only for an answer reading kWh); any other state reads the unit
    again."""
    stored = HistoryState(gas_unit_confirmed=confirmed, gas_checked_at=NOW).to_dict()
    del stored["gas_unit"]
    restored = HistoryState.from_dict(json.loads(json.dumps(stored)))
    assert restored.gas_unit == unit
    assert (restored.gas_checked_at == NOW) is checked
    assert (restored.gas_checked_at is None) is not checked


def cooled(days: int, cooled_days: int) -> list[dict[str, object]]:
    """``days`` completed days up to yesterday; the first ``cooled_days``
    of them with 2 kWh of cooling electricity."""
    first = TODAY - timedelta(days=days)
    return [
        day_record(
            first + timedelta(days=n), **({"eCo": 2.0} if n < cooled_days else {})
        )
        for n in range(days)
    ]


async def test_a_recorded_sum_the_history_no_longer_has_goes_on_from_it() -> None:
    """U-32: cooling imported last summer whose days the controller has
    dropped since is not part of the second reading. It is not rewritten and
    goes on from its recorded sum when it has a value again, never from 0."""
    items = cooled(100, 30)
    state = beta6_state(items, gas=True)
    cooling = "heat_pump_electricity_cooling"
    assert rrc_energy._sum_before(state, cooling, TODAY) == pytest.approx(60.0)
    # The controller keeps only its last 60 days now, without cooling.
    kept = items[40:]
    source = Source(kept, page=50)
    replace = Replace({"heat_pump_electricity_heating": 40.0})
    sink = Sink()
    state, _ = await reload(state, source, sink, replace)
    assert cooling not in replace.calls[0]
    assert cooling not in sink.rows
    state = roundtrip(state)
    source.items = [*kept, day_record(TODAY, eCo=1.0)]
    await cycle(
        state,
        source,
        sink,
        firmware=NEW_FIRMWARE,
        replace=replace,
        today=TODAY + timedelta(days=1),
        now=NOW + timedelta(days=1),
    )
    assert sink.rows[cooling][TODAY] == pytest.approx(61.0)
    assert sink.rows["heat_pump_electricity_heating"][TODAY] == pytest.approx(101.0)
    assert len(replace.calls) == 1


async def test_a_new_factor_keeps_a_recorded_cost_the_history_no_longer_has() -> None:
    """U-35 with P14.8: the second reading after a new correction factor
    keeps the sum and the costs of cooling whose days the controller has
    dropped; both go on from their recorded values."""
    items = cooled(60, 10)
    price = {"electricity": 0.5}
    state = HistoryState(mode="date", firmware=NEW_FIRMWARE, statistics_checked=True)
    merge(state, parse_records(items, "electricity")[0], TODAY, price)
    state.cursor = state.last_day
    state.reloaded = True
    cooling = "heat_pump_electricity_cooling"
    assert rrc_energy._cost_before(state, cooling, TODAY) == pytest.approx(10.0)
    source = Source(items[20:], page=50)
    replace, sink = Replace(), Sink()
    for _ in range(6):
        await cycle(
            state,
            source,
            sink,
            firmware=NEW_FIRMWARE,
            offset=(90, None, None),
            prices=price,
            replace=replace,
        )
        state = roundtrip(state)
        if replace.calls:
            break
    assert replace.calls and state.rebuild is None
    assert rrc_energy.cost_slug(cooling) not in replace.calls[0]
    source.items = [*items[20:], day_record(TODAY, eCo=1.0)]
    await cycle(
        state,
        source,
        sink,
        firmware=NEW_FIRMWARE,
        offset=(90, None, None),
        prices=price,
        replace=replace,
        today=TODAY + timedelta(days=1),
        now=NOW + timedelta(days=1),
    )
    assert sink.rows[cooling][TODAY] == pytest.approx(21.0)
    assert sink.rows[rrc_energy.cost_slug(cooling)][TODAY] == pytest.approx(10.5)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (RateLimited(retry_after=600), "rate_limited"),
        (ServiceUnavailable(503), "reload_http_503"),
        (RequestTimeout("timeout"), "request_timeout"),
    ],
)
async def test_a_failure_in_the_second_reading_rewrites_nothing_and_goes_on(
    error, reason
) -> None:
    """U-32: an answer that fails in the second reading ends the cycle
    without a half rewritten sum; the next cycle, also after a restart, goes
    on at its cursor, and the result is that of an undisturbed reading."""
    items = history(200, gCh=1.0)
    undisturbed = Replace()
    await reload(
        beta6_state(items, gas=False), Source(items, page=10), Sink(), undisturbed
    )
    state = beta6_state(items, gas=False)
    source = Source(items, page=10)
    replace = Replace()
    # The gas unit, the known day, the first page of the second reading.
    source.errors[4] = error
    result = await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == reason
    # Only the second reading failed: the running import keeps its form.
    assert state.mode == "date" and not state.switched and state.server_errors == 0
    assert replace.calls == []
    assert not state.reloaded
    assert state.rebuild is not None
    cursor = state.rebuild.cursor
    assert cursor == parse_day(items[9]["d"])
    state = roundtrip(state)
    source.errors.clear()
    state, queries = await reload(state, source, Sink(), replace)
    assert {} not in queries
    assert queries[1] == {"date": cursor.isoformat()}
    assert replace.calls == undisturbed.calls
    assert state.reloaded and state.rebuilds == 1


class PlainRefused(Source):
    """Answers by date and by entry; the query without a date (the start of
    a second reading by date) fails with ``plain_error``, and the entry
    query ``refused_entry`` is refused (HTTP 400)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.plain_error: Exception | None = HistoryRefused("HTTP 400")
        self.refused_entry: int | None = None

    async def page(self, query: Mapping[str, str | int]) -> list[object]:
        if not query and self.plain_error is not None:
            self._call("page", {})
            raise self.plain_error
        if self.refused_entry is not None and query.get("entry") == self.refused_entry:
            self._call("page", dict(query))
            raise HistoryRefused("HTTP 400")
        return await super().page(query)


async def test_a_refused_second_reading_switches_its_own_form_only() -> None:
    """A refusal of the second reading's first query switches the second
    reading to the other form; the running import keeps reading by date,
    from its own day, and the second reading is written once."""
    items = history(60)
    state = beta6_state(items, gas=True)
    source = PlainRefused(items, page=50)
    replace, sink = Replace(), Sink()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == "reload_form_switched"
    assert state.mode == "date" and not state.switched and state.server_errors == 0
    assert state.rebuild is not None and state.rebuild.mode == "entry"
    assert result.defer is None
    state = roundtrip(state)
    state, queries = await reload(state, source, sink, replace)
    assert {} not in queries and {"entry": 0} in queries
    (rows,) = replace.calls
    assert [value for _, value in rows["heat_pump_electricity_heating"]] == (
        pytest.approx([float(n + 1) for n in range(60)])
    )
    assert state.mode == "date" and not state.switched and state.reloaded
    source.items = [*items, day_record(TODAY)]
    source.calls.clear()
    await cycle(
        state,
        source,
        sink,
        firmware=NEW_FIRMWARE,
        replace=replace,
        today=TODAY + timedelta(days=1),
        now=NOW + timedelta(days=1),
    )
    assert source.queries()[0] == {"date": YESTERDAY.isoformat()}
    assert {} not in source.queries()
    assert sink.rows["heat_pump_electricity_heating"][TODAY] == pytest.approx(61.0)


async def test_a_second_reading_by_date_leaves_the_entry_import_its_place() -> None:
    """An import by entry whose second reading had to switch to the dates
    goes on at its own entry afterwards, never from the first one again."""
    items = history(60)
    state = HistoryState(mode="entry", firmware=OLD_FIRMWARE, statistics_checked=True)
    merge(state, parse_records(items, "electricity")[0], TODAY)
    state.position = state.entries = 60
    state = roundtrip(state)
    source = PlainRefused(items, page=50)
    source.plain_error = None
    source.refused_entry = 0
    replace, sink = Replace(), Sink()
    result = await cycle(state, source, sink, firmware=OLD_FIRMWARE, replace=replace)
    assert result.reason == "reload_form_switched"
    assert state.rebuild is not None and state.rebuild.mode == "date"
    state, _ = await reload(state, source, sink, replace, firmware=OLD_FIRMWARE)
    assert state.reloaded and state.mode == "entry" and state.position == 60
    source.items = [*items, day_record(TODAY)]
    source.calls.clear()
    result = await cycle(
        state,
        source,
        sink,
        firmware=OLD_FIRMWARE,
        replace=replace,
        today=TODAY + timedelta(days=1),
        now=NOW + timedelta(days=1),
    )
    assert result.reason is None
    assert source.queries() == [{"entry": 59}]
    assert state.mode == "entry" and not state.switched
    assert sink.rows["heat_pump_electricity_heating"][TODAY] == pytest.approx(61.0)


async def test_server_errors_of_the_second_reading_never_switch_the_import() -> None:
    """Server errors of the second reading in three cycles count against the
    second reading only: it switches its form, then waits for another
    firmware when that is refused too. The running import goes on by date,
    without a pause, and a firmware update reads the history again."""
    items = history(30)
    state = beta6_state(items, gas=True)
    source = PlainRefused(items, page=50)
    source.plain_error = ServiceUnavailable(503)
    replace, sink = Replace(), Sink()
    reasons = []
    for _ in range(3):
        result = await cycle(
            state, source, sink, firmware=NEW_FIRMWARE, replace=replace
        )
        reasons.append(result.reason)
        assert result.defer is None
        assert state.mode == "date" and not state.switched
        assert state.server_errors == 0
        state = roundtrip(state)
    assert reasons == ["reload_http_503", "reload_http_503", "reload_form_switched"]
    assert state.rebuild is not None and state.rebuild.mode == "entry"
    # The other form is refused as well: the second reading waits.
    source.refused_entry = 0
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == "reload_unsupported" and result.defer is None
    source.calls.clear()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == "reload_unsupported"
    assert source.queries() == [{"date": YESTERDAY.isoformat()}]
    assert replace.calls == [] and not state.reloaded
    assert state.mode == "date" and not state.switched and not state.unsupported
    # Another firmware: the second reading starts again and is written.
    source.plain_error = None
    source.refused_entry = None
    state, queries = await reload(state, source, sink, replace, firmware="05.05.00")
    assert {} in queries and state.reloaded and len(replace.calls) == 1


async def test_a_second_reading_without_a_form_tries_again_after_a_week() -> None:
    """Both forms failed only for a while (server errors): a week later the
    second reading runs once more, also across a restart, and is written."""
    items = history(400)
    state = beta6_state(items, gas=True)
    source = PlainRefused(items, page=50)
    source.plain_error = ServiceUnavailable(503)
    replace, sink = Replace(), Sink()
    for _ in range(3):
        await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
        state = roundtrip(state)
    source.refused_entry = 0
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == "reload_unsupported"
    state = roundtrip(state)
    assert state.rebuild is not None and state.rebuild.unsupported_since == NOW
    # The outage is over; within the week the second reading still waits.
    source.plain_error = None
    source.refused_entry = None
    later = NOW + timedelta(days=6, hours=23)
    source.calls.clear()
    result = await cycle(
        state, source, sink, firmware=NEW_FIRMWARE, replace=replace, now=later
    )
    assert result.reason == "reload_unsupported"
    assert source.queries() == [{"date": YESTERDAY.isoformat()}]
    state = roundtrip(state)
    week = NOW + timedelta(days=7)
    await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace, now=week)
    state = roundtrip(state)
    # The second reading runs again over several cycles, no longer waiting.
    assert state.rebuild is not None and not state.rebuild.unsupported
    assert state.rebuild.unsupported_since is None
    for _ in range(10):
        await cycle(
            state, source, sink, firmware=NEW_FIRMWARE, replace=replace, now=week
        )
        state = roundtrip(state)
        if state.reloaded:
            break
    assert state.reloaded and len(replace.calls) == 1


async def test_a_second_reading_after_a_week_starts_again_in_its_first_form() -> None:
    """Server errors switched the second reading to the other form, which
    this firmware refuses for good: a week later the second reading starts
    again in its first form, which answers again, and is written."""
    items = history(400)
    state = beta6_state(items, gas=True)
    source = PlainRefused(items, page=50)
    source.plain_error = ServiceUnavailable(503)
    replace, sink = Replace(), Sink()
    for _ in range(3):
        await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
        state = roundtrip(state)
    assert state.rebuild is not None and state.rebuild.mode == "entry"
    source.refused_entry = 0
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE, replace=replace)
    assert result.reason == "reload_unsupported"
    state = roundtrip(state)
    # The outage of the first form is over; the other form stays refused.
    source.plain_error = None
    week = NOW + timedelta(days=7)
    source.calls.clear()
    result = await cycle(
        state, source, sink, firmware=NEW_FIRMWARE, replace=replace, now=week
    )
    state = roundtrip(state)
    assert result.reason != "reload_unsupported"
    assert {} in source.queries() and {"entry": 0} not in source.queries()
    assert state.rebuild is None or (
        state.rebuild.mode == "date" and not state.rebuild.switched
    )
    for _ in range(10):
        if state.reloaded:
            break
        await cycle(
            state, source, sink, firmware=NEW_FIRMWARE, replace=replace, now=week
        )
        state = roundtrip(state)
    assert state.reloaded and len(replace.calls) == 1
    assert state.mode == "date" and not state.switched


async def test_server_errors_of_the_second_reading_count_in_cycles_in_a_row() -> None:
    """A cycle in which the second reading goes on until the request budget
    ends starts its count of server errors anew."""
    items = history(600)
    state = beta6_state(items, gas=True)
    source = PlainRefused(items, page=50)
    source.plain_error = ServiceUnavailable(503)
    replace, sink = Replace(), Sink()
    reasons = []
    for round_ in range(4):
        source.calls.clear()
        source.errors.clear()
        if round_ == 1:
            source.plain_error = None
        if round_ >= 2:
            # The known day of the import, then the second reading's page.
            source.errors[2] = ServiceUnavailable(503)
        result = await cycle(
            state, source, sink, firmware=NEW_FIRMWARE, replace=replace
        )
        reasons.append(result.reason)
        state = roundtrip(state)
    assert reasons == [
        "reload_http_503",
        "request_budget_reached",
        "reload_http_503",
        "reload_http_503",
    ]
    assert state.rebuild is not None and state.rebuild.mode == "date"
    assert state.rebuild.server_errors == 2


class EntryCountAnswers(Source):
    """Answers the number of entries in turn: the import asks first in each
    cycle, the second reading by entry asks second. ``invalid`` holds the
    calls (1-based) that answer null instead."""

    def __init__(self, *args, invalid: object = (), **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.invalid = invalid
        self.entry_calls = 0

    async def entries(self) -> int | None:
        self.entry_calls += 1
        value = await super().entries()
        invalid = self.invalid
        if callable(invalid):
            return None if invalid(self.entry_calls) else value
        return None if self.entry_calls in invalid else value  # type: ignore[operator]


def entry_import(days: int) -> tuple[HistoryState, list[dict[str, object]]]:
    """An import by entry that has every day up to yesterday and still has
    to read the whole history a second time."""
    items = history(days)
    state = HistoryState(mode="entry", firmware=OLD_FIRMWARE, statistics_checked=True)
    merge(state, parse_records(items, "electricity")[0], TODAY)
    state.position = state.entries = days
    return roundtrip(state), items


async def test_one_unusable_entry_count_holds_the_second_reading_back_once() -> None:
    """U-32: the number of entries answers null once, in the second reading's
    own call. That cycle gives its reason and rewrites nothing; the next
    one, after a restart, reads the history again and rewrites the sums."""
    state, items = entry_import(60)
    assert not state.reloaded
    source = EntryCountAnswers(items, page=50, invalid={2})
    replace, sink = Replace(), Sink()
    reasons = []
    for _ in range(12):
        result = await cycle(state, source, sink, replace=replace)
        reasons.append(result.reason)
        stored = json.loads(json.dumps(state.to_dict()))
        state = HistoryState.from_dict(stored)
        if state.reloaded:
            break
    assert state.reloaded and state.rebuild is None, reasons
    assert reasons[0] == "reload_entries_invalid"
    assert reasons[-1] is None and len(reasons) == 2
    assert len(replace.calls) == 1 and state.rebuilds == 1
    # The running import kept its form and place meanwhile.
    assert state.mode == "entry" and not state.switched and state.server_errors == 0


async def test_a_stored_reason_of_the_second_reading_never_holds_it_back() -> None:
    """A reason the second reading stored before a restart (an unusable
    number of entries in its last cycle) is that cycle's only: the first
    cycle after the restart reads on and rewrites the sums."""
    state, items = entry_import(30)
    shadow = rrc_energy.start_rebuild(state, "history")
    shadow.reason = "history_entries_invalid"
    stored = json.loads(json.dumps(state.to_dict()))
    assert stored["rebuild"]["reason"] == "history_entries_invalid"
    state = HistoryState.from_dict(stored)
    assert state.rebuild is not None
    assert state.rebuild.reason == "history_entries_invalid"
    replace = Replace()
    result = await cycle(state, Source(items, page=50), Sink(), replace=replace)
    assert result.reason is None
    assert state.reloaded and state.rebuild is None and len(replace.calls) == 1


async def test_an_unusable_entry_count_keeps_the_second_reading_waiting() -> None:
    """While the second reading's number of entries stays unusable, every
    cycle names it and nothing is rewritten; the running import goes on.
    The first usable answer finishes the second reading."""
    state, items = entry_import(30)
    source = EntryCountAnswers(items, page=50, invalid=lambda call: call % 2 == 0)
    replace, sink = Replace(), Sink()
    for _ in range(5):
        result = await cycle(state, source, sink, replace=replace)
        assert result.reason == "reload_entries_invalid"
        assert result.defer is None
        state = roundtrip(state)
    assert replace.calls == [] and not state.reloaded
    assert state.rebuild is not None and state.rebuild.imported_days == 0
    assert state.mode == "entry" and not state.switched and not state.unsupported
    source.invalid = ()
    result = await cycle(state, source, sink, replace=replace)
    assert result.reason is None
    assert state.reloaded and len(replace.calls) == 1


async def test_an_unusable_entry_count_of_the_import_keeps_its_own_reason() -> None:
    """When the import's own number of entries is unusable too, the cycle
    names the import's reason, not the second reading's."""
    state, items = entry_import(30)
    source = EntryCountAnswers(items, page=50, invalid=lambda call: True)
    replace = Replace()
    result = await cycle(state, source, Sink(), replace=replace)
    assert result.reason == "history_entries_invalid"
    assert source.entry_calls == 2
    assert replace.calls == [] and not state.reloaded


async def test_the_second_reading_keeps_its_rows_only_until_they_are_written() -> None:
    """P14.2: while the second reading runs the store holds one value per
    day and statistic it has read; once written they are gone, and the
    digests never reach back more than ``DIGEST_DAYS``."""
    items = history(1000)
    state = beta6_state(items, gas=True)
    source = Source(items, page=50)
    replace = Replace()
    await cycle(state, source, Sink(), firmware=NEW_FIRMWARE, replace=replace)
    assert state.rebuild is not None
    read = state.rebuild.imported_days
    assert 0 < read < 1000
    assert state.rebuild_rows
    assert all(len(rows) <= read for rows in state.rebuild_rows.values())
    assert len(state.rebuild.digests) <= DIGEST_DAYS
    during = len(json.dumps(state.to_dict()))
    state, _ = await reload(state, source, Sink(), replace)
    stored = state.to_dict()
    assert stored["rebuild"] is None and stored["rebuild_rows"] == {}
    assert len(state.digests) <= DIGEST_DAYS
    assert len(state.recent) <= rrc_energy.RECOMPUTE_DAYS
    assert len(json.dumps(stored)) < during


@pytest.mark.parametrize("firmware", [OLD_FIRMWARE, NEW_FIRMWARE])
async def test_five_years_fill_over_several_cycles_and_a_restart_goes_on(
    firmware,
) -> None:
    """P14.2: a first filling of five years over at least three cycles,
    restarted after each; the store stays bounded, no second reading."""
    days = 5 * 365 + 1
    items = history(days, gCh=1.0)
    source = Source(items, page=100)
    state, sink = HistoryState(), Sink()
    sizes: list[int] = []
    cycles = 0
    while not state.caught_up:
        cycles += 1
        assert cycles < 8
        source.calls.clear()
        result = await cycle(state, source, sink, firmware=firmware)
        assert result.requests <= MAX_REQUESTS
        if cycles > 1:
            # The restart went on where the last cycle stopped.
            assert {} not in source.queries()
            assert {"entry": 0} not in source.queries()
        state = roundtrip(state)
        sizes.append(len(json.dumps(state.to_dict())))
        assert len(state.digests) <= DIGEST_DAYS
        assert len(state.recent) <= rrc_energy.RECOMPUTE_DAYS
    assert cycles >= 3
    assert state.reloaded and state.rebuild is None and state.rebuilds == 0
    heating = sink.rows["heat_pump_electricity_heating"]
    assert len(heating) == days
    assert heating[YESTERDAY] == pytest.approx(days)
    assert sink.rows["gas_heating"][YESTERDAY] == pytest.approx(days)
    assert ascending(heating)
    assert max(sizes) < 40_000


def test_the_new_fields_survive_a_restart_and_damaged_ones_are_dropped() -> None:
    state = HistoryState(
        gas_unit="m3",
        offset_percent=90.0,
        offset_invalid=True,
        caught_up=True,
        rebuilds=2,
        hourly_refused="05.03.00",
        hourly_pages=2,
        hourly_mismatches=1,
    )
    merge(state, parsed(), TODAY, {"electricity": 0.3, "fuel": 0.1})
    shadow = rrc_energy.start_rebuild(state, "offset")
    merge(shadow, parsed()[:3], TODAY, {"electricity": 0.3})
    state.rebuild_rows = {
        "heat_pump_electricity_heating": {date(2026, 10, 1): 3.0},
        "gas_heating_cost": {date(2026, 10, 1): 0.4},
    }
    state.hourly = {date(2026, 10, 10): {"heat_pump_electricity_heating": {0: 1.0}}}
    state.hourly_days = {date(2026, 10, 10)}
    assert state.first_day == date(2026, 10, 1) and state.prices and state.cost_active
    assert roundtrip(state) == state
    stored = json.loads(json.dumps(state.to_dict()))
    stored.update(
        {
            "gas_unit": "gallons",
            "offset_percent": -5,
            "rebuild_reason": "other",
            "rebuild_rows": {"unknown": {"2026-10-01": 1.0}},
            "prices": {"2026-10-01": {"electricity": -1, "fuel": "x"}},
            "hourly": {"2026-10-10": {"heat_pump_electricity_heating": {"24": 1}}},
            "hourly_days": "x",
            "hourly_refused": 5,
        }
    )
    restored = HistoryState.from_dict(stored)
    assert restored.gas_unit is None
    assert restored.offset_percent == 100.0
    assert restored.rebuild_reason is None
    assert restored.rebuild_rows == {}
    assert restored.prices == {date(2026, 10, 1): {}}
    assert restored.hourly == {date(2026, 10, 10): {}}
    assert restored.hourly_days == set()
    assert restored.hourly_refused is None
    # A second reading stored inside a second reading is not read.
    nested = {**stored, "rebuild": {**stored["rebuild"], "rebuild": stored["rebuild"]}}
    assert HistoryState.from_dict(nested).rebuild.rebuild is None  # type: ignore[union-attr]


# ------------------------------------------------ P14.7: correction factor
@pytest.mark.parametrize(
    ("offset", "percent", "reason"),
    [
        ((90, None, None), 90.0, None),
        (("90", None, None), 90.0, None),
        ((110, 50.0, 120.0), 110.0, None),
        ((0, None, None), 100.0, None),
        ((None, None, None), 100.0, None),
        (None, 100.0, None),
        ((-10, None, None), 100.0, "offset_invalid"),
        ((150, 50.0, 120.0), 100.0, "offset_invalid"),
        ((math.nan, None, None), 100.0, "offset_invalid"),
        (("x", None, None), 100.0, "offset_invalid"),
    ],
)
async def test_the_correction_factor_applies_to_boiler_heat_and_gas_only(
    offset, percent, reason
) -> None:
    """P14.7: the factor in percent multiplies the boiler heat and the gas;
    0 or no value is 100; a negative one or one outside the reported limits
    is not applied. Heat pump, solar and auxiliary values stay as read."""
    state, sink = HistoryState(), Sink()
    source = Source([boiler_record(YESTERDAY)], heat_source="Hybrid")
    result = await cycle(state, source, sink, offset=offset)
    assert result.reason == reason
    assert state.offset_percent == percent
    assert state.offset_invalid is (reason is not None)
    factor = percent / 100.0
    for slug, value in (
        ("boiler_heat_heating", 10.0),
        ("boiler_heat_hot_water", 5.0),
        ("gas_heating", 20.0),
        ("gas_hot_water", 10.0),
    ):
        assert sink.rows[slug][YESTERDAY] == pytest.approx(value * factor), slug
    for slug, value in (
        ("boiler_electricity_heating", 1.0),
        ("boiler_electricity_hot_water", 0.5),
        ("solar_electricity_produced", 2.0),
        ("heat_pump_electricity_heating", 3.0),
        ("heat_pump_heat_heating", 9.0),
    ):
        assert sink.rows[slug][YESTERDAY] == value, slug


async def test_a_new_factor_reads_every_day_again_once_with_its_costs() -> None:
    """U-35: a change of the applied factor reads the whole history again
    and rewrites every sum, the costs of the gas included; a day of the
    recalculation window keeps the price of its import, an older day costs
    the price now. The same factor, also after a restart, reads nothing
    again, and a factor that cannot be applied changes nothing."""
    items = [boiler_record(TODAY - timedelta(days=60 - n)) for n in range(60)]
    source = Source(items, page=100, heat_source="Boiler")
    state, sink, replace = HistoryState(), Sink(), Replace()
    prices = {"electricity": 0.3, "fuel": 0.1}

    async def run(offset):
        return await cycle(
            state, source, sink, offset=offset, prices=prices, replace=replace
        )

    await run((100, None, None))
    assert state.reloaded and replace.calls == []
    assert sink.rows["gas_heating"][YESTERDAY] == pytest.approx(1200.0)
    assert sink.rows["gas_heating_cost"][YESTERDAY] == pytest.approx(120.0)
    prices = {"electricity": 0.6, "fuel": 0.2}
    await run((90, None, None))
    (rows,) = replace.calls
    expected = {
        "gas_heating": 1080.0,
        "gas_hot_water": 540.0,
        "boiler_heat_heating": 540.0,
        "boiler_heat_hot_water": 270.0,
        "heat_pump_electricity_heating": 180.0,
        "boiler_electricity_heating": 60.0,
        "solar_electricity_produced": 120.0,
        # 29 older days at the price now, the 31 of the window at theirs.
        "gas_heating_cost": 29 * 18 * 0.2 + 31 * 18 * 0.1,
        "heat_pump_electricity_heating_cost": 29 * 3 * 0.6 + 31 * 3 * 0.3,
    }
    for slug, total in expected.items():
        assert len(rows[slug]) == 60, slug
        assert dict(rows[slug])[YESTERDAY] == pytest.approx(total), slug
    first_day = parse_day(items[0]["d"])
    assert dict(rows["gas_heating"])[first_day] == pytest.approx(18.0)
    assert state.rebuilds == 1 and state.offset_percent == 90.0
    assert state.rebuild is None and state.rebuild_reason is None
    state = roundtrip(state)
    for offset in ((90, None, None), None, (-10, None, None), (300, 0.0, 200.0)):
        source.calls.clear()
        await run(offset)
        assert len(replace.calls) == 1, offset
        assert state.offset_percent == 90.0 and state.rebuild is None
        assert source.names().count("entries") == 1, offset
    # 0 is 100 again: one more reading.
    await run((0, None, None))
    assert len(replace.calls) == 2
    assert dict(replace.calls[1]["gas_heating"])[YESTERDAY] == pytest.approx(1200.0)


async def test_a_factor_change_while_the_second_reading_runs_starts_it_again() -> None:
    """U-35: what was read with the earlier factor is dropped; the reading
    starts again from the first day and is written once, with the new one."""
    items = [boiler_record(TODAY - timedelta(days=120 - n)) for n in range(120)]
    state = beta6_state(items, gas=True)
    source = Source(items, page=10, heat_source="Boiler")
    replace = Replace()
    await cycle(
        state,
        source,
        Sink(),
        firmware=NEW_FIRMWARE,
        offset=(100, None, None),
        replace=replace,
    )
    assert state.rebuild is not None and state.rebuild.cursor is not None
    source.calls.clear()
    await cycle(
        state,
        source,
        Sink(),
        firmware=NEW_FIRMWARE,
        offset=(90, None, None),
        replace=replace,
    )
    assert source.queries()[1] == {}
    assert state.rebuild_reason == "history"
    state, _ = await reload(state, source, Sink(), replace, offset=(90, None, None))
    (rows,) = replace.calls
    assert len(rows["gas_heating"]) == 120
    assert dict(rows["gas_heating"])[YESTERDAY] == pytest.approx(120 * 18.0)
    assert dict(rows["heat_pump_electricity_heating"])[YESTERDAY] == 360.0
    assert state.rebuilds == 1


# ------------------------------------------------------------ P14.8: costs
async def test_costs_are_the_value_times_the_price_of_its_import_day() -> None:
    """P14.8: 10 kWh at 0.30 cost 3.00; a new price counts from the next new
    day on, a day already imported keeps its price, also when it is
    recalculated. The prices are asked once the gas unit is known."""
    day = TODAY - timedelta(days=2)
    source = Source([day_record(day, eCh=10.0)], gas_unit="m3")
    seen: list[str | None] = []

    def prices(unit: str | None) -> dict[str, float]:
        seen.append(unit)
        return {"electricity": 0.30}

    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, prices=prices)
    assert seen == ["m3"]
    assert sink.rows["heat_pump_electricity_heating_cost"] == {day: pytest.approx(3.0)}
    assert "gas_heating_cost" not in sink.rows
    source.items.append(day_record(YESTERDAY, eCh=10.0))
    await cycle(state, source, sink, prices={"electricity": 0.40})
    costs = sink.rows["heat_pump_electricity_heating_cost"]
    assert costs[day] == pytest.approx(3.0)
    assert costs[YESTERDAY] == pytest.approx(7.0)
    rows = merge(
        state, parse_records([day_record(day, eCh=20.0)])[0], TODAY, {"electricity": 1}
    )
    assert dict(rows["heat_pump_electricity_heating_cost"]) == {
        day: pytest.approx(6.0),
        YESTERDAY: pytest.approx(10.0),
    }


@pytest.mark.parametrize("prices", [None, {}])
async def test_without_a_price_there_are_no_costs(prices) -> None:
    sink = Sink()
    await cycle(HistoryState(), Source(records()), sink, prices=prices)
    assert "heat_pump_electricity_heating" in sink.rows
    assert not [slug for slug in sink.rows if slug.endswith("_cost")]


@pytest.mark.parametrize(
    ("unit", "gas_type", "fuel", "per_kwh"),
    [
        ("kwh", None, "gas", 1.0),
        (None, None, "gas", 1.0),
        ("m3", "natural", "gas", 0.12307692),
        ("m3", "Natural", "gas", 0.12307692),
        ("m3", "lpg", "gas", 0.040742416),
        ("m3", "LPG", "gas", 0.040742416),
        ("m3", None, "gas", None),
        ("m3", "biogas", "gas", None),
        ("mbtu", None, "gas", 3.4121463),
        ("l", None, "gas", 0.094339624),
        ("other", None, "gas", None),
        ("kwh", None, "oil", 0.094339624),
        ("m3", "natural", "oil", 0.094339624),
    ],
)
def test_one_kwh_of_fuel_in_the_unit_of_its_price(unit, gas_type, fuel, per_kwh):
    assert rrc_energy.fuel_per_kwh(unit, gas_type, fuel) == per_kwh


def test_litres_are_priced_per_litre_and_converted_once() -> None:
    """U-36: 1000 kWh at 1.10 per litre are 94.34 l and cost 103.77, not
    1100 (kWh times the litre price) and not 9.79 (converted twice)."""
    per_kwh = 1.10 * rrc_energy.fuel_per_kwh("l", None, "gas")  # type: ignore[operator]
    record = {"d": YESTERDAY.strftime("%d-%m-%Y"), "gCh": 1000.0}
    rows = merge(HistoryState(), parse_records([record])[0], TODAY, {"fuel": per_kwh})
    assert dict(rows["gas_heating_cost"])[YESTERDAY] == pytest.approx(103.77, abs=0.005)
    assert dict(rows["gas_heating"])[YESTERDAY] == 1000.0


@pytest.mark.parametrize("price", [0, -0.3, math.nan, math.inf, "x", True, 1001])
def test_a_price_that_is_no_plausible_price_is_none(price) -> None:
    assert rrc_energy.valid_price(price) is None


# ------------------------------------------ P14.3: environmental energy
def test_environmental_energy_takes_cooling_and_may_go_down() -> None:
    """U-33: the heat pump's heat less its electricity, cooling included;
    a day below zero stays below zero and the sum goes down."""
    cooling_day = TODAY - timedelta(days=2)
    items = [
        {"d": cooling_day.strftime("%d-%m-%Y"), "pCo": 10.0, "eCo": 4.0},
        {"d": YESTERDAY.strftime("%d-%m-%Y"), "pChH": 3.0, "eCh": 5.0},
    ]
    state = HistoryState()
    rows = merge(state, parse_records(items)[0], TODAY)
    assert dict(rows["environmental_energy_total"]) == {
        cooling_day: 6.0,
        YESTERDAY: 4.0,
    }
    assert dict(rows["environmental_energy_cooling"]) == {cooling_day: 6.0}
    assert dict(rows["environmental_energy_heating"]) == {YESTERDAY: -2.0}
    assert "environmental_energy_hot_water" not in rows
    # Stored and read again, a negative day stays negative.
    assert roundtrip(state).recent[YESTERDAY]["environmental_energy_heating"] == -2.0
    # Heat without electricity gives none.
    (record,), _ = parse_records([{"d": "01-10-2026", "pChH": 3.0}])
    assert set(rrc_energy.day_values(record.values, 100.0)) == {
        "heat_pump_heat_heating"
    }


# ---------------------------------------------------- P14.6: hourly values
HOURLY = rrc_energy.HOURLY_PATH


def hour_record(day: date, hour: int, **values: object) -> dict[str, object]:
    """One hour of a day; the hour comes as text."""
    return {"d": day.strftime("%d-%m-%Y"), "h": str(hour), **values}


def hours_of(day: date, per_hour: float, hours: range = range(24)) -> list[object]:
    return [hour_record(day, hour, eCh=per_hour, T=float(hour)) for hour in hours]


async def test_a_completed_day_with_its_hours_is_written_hour_by_hour() -> None:
    """P14.6: the pages follow ``next``; a missing hour adds nothing; the
    last hour carries the day's sum; today's hours wait."""
    first, second = TODAY - timedelta(days=2), YESTERDAY
    source = Source([day_record(first, eCh=6.0), day_record(second, eCh=6.0)], page=10)
    source.hourly_answers = {
        None: (hours_of(first, 0.25), 7),
        7: (hours_of(second, 0.5, range(12)) + hours_of(TODAY, 9.0), None),
    }
    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert result.reason is None
    assert [detail for name, detail in source.calls if name == "hourly"] == [None, 7]
    heating = sink.rows["heat_pump_electricity_heating"]
    at = rrc_energy._hour_start
    assert [heating[at(first, hour)] for hour in range(24)] == pytest.approx(
        [0.25 * (hour + 1) for hour in range(24)]
    )
    assert [heating[at(second, hour)] for hour in range(24)] == pytest.approx(
        [6.0 + 0.5 * (min(hour, 11) + 1) for hour in range(24)]
    )
    assert at(TODAY, 0) not in heating
    temperature = sink.rows["outdoor_temperature"]
    assert temperature[at(first, 13)] == 13.0
    assert state.hourly_days == {first, second}
    assert state.hourly_pages == 2 and state.hourly_mismatches == 0
    # The same hours again write nothing more.
    writes = sink.writes
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert sink.writes == writes


@pytest.mark.parametrize(
    ("delta", "taken"), [(0.04, True), (-0.04, True), (0.06, False), (-0.06, False)]
)
async def test_hours_count_only_when_they_add_up_to_the_day(delta, taken) -> None:
    """P14.6: hours that miss the daily value by more than 0.05 kWh leave the
    value one row for the day (its sum at every hour, no jump)."""
    source = Source([day_record(YESTERDAY, eCh=6.0)], page=10)
    hours = hours_of(YESTERDAY, 0.25)
    hours[5] = hour_record(YESTERDAY, 5, eCh=0.25 + delta, T=5.0)
    source.hourly_answers = {None: (hours, None)}
    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    heating = sink.rows["heat_pump_electricity_heating"]
    at = rrc_energy._hour_start
    values = [heating[at(YESTERDAY, hour)] for hour in range(24)]
    assert values[-1] == 6.0
    if taken:
        assert values[0] == 0.25 and values == sorted(values)
        assert state.hourly_mismatches == 0
    else:
        assert values == [6.0] * 24
        assert state.hourly_mismatches == 1
    # The temperature is taken hour by hour either way.
    assert sink.rows["outdoor_temperature"][at(YESTERDAY, 5)] == 5.0


async def test_hourly_pages_stay_within_the_budget_and_keep_whole_days() -> None:
    """P14.6: the hourly pages share the eight requests; when the budget
    ends between two pages the days read so far count except the last."""
    days = [TODAY - timedelta(days=n) for n in (3, 2, 1)]
    source = Source([day_record(day, eCh=6.0) for day in days], page=10)
    pages: list[list[object]] = []
    for day in days:
        hours = hours_of(day, 0.25)
        pages += [hours[:12], hours[12:]]
    source.hourly_answers = {
        (None if n == 0 else n): (page, n + 1 if n + 1 < len(pages) else None)
        for n, page in enumerate(pages)
    }
    state, sink = HistoryState(), Sink()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    # The gas unit, two pages of days, five hourly pages.
    assert result.requests == MAX_REQUESTS
    assert result.reason == "request_budget_reached"
    assert source.names().count("hourly") == 5
    assert state.hourly_days == set(days[:2])
    source.calls.clear()
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert result.requests <= MAX_REQUESTS and result.reason is None
    assert state.hourly_days == set(days)


async def test_hourly_pages_go_on_where_the_budget_ended() -> None:
    """X96: with more hourly pages than one cycle can read, each cycle goes on
    at the page of the unfinished day instead of the first page, so the days
    on the later pages get their hours too; afterwards the pages start again
    at the first."""
    days = [TODAY - timedelta(days=n) for n in range(8, 0, -1)]
    source = Source([day_record(day, eCh=6.0) for day in days], page=10)
    pages: list[list[object]] = []
    for day in days:
        hours = hours_of(day, 0.25)
        pages += [hours[:12], hours[12:]]
    source.hourly_answers = {
        (None if n == 0 else n): (page, n + 1 if n + 1 < len(pages) else None)
        for n, page in enumerate(pages)
    }
    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert state.hourly_resume is not None
    resume_page, resume_day = state.hourly_resume
    assert resume_day == min(set(days) - state.hourly_days)
    for _ in range(3):
        source.calls.clear()
        await cycle(state, source, sink, firmware=NEW_FIRMWARE)
        asked = [detail for name, detail in source.calls if name == "hourly"]
        if state.hourly_days == set(days):
            break
        assert asked[0] is not None  # never the first page again in between
    assert state.hourly_days == set(days)
    assert state.hourly_resume is None
    heating = sink.rows["heat_pump_electricity_heating"]
    at = rrc_energy._hour_start
    assert heating[at(days[-1], 0)] == pytest.approx(7 * 6.0 + 0.25)
    # The resume point survives a restart.
    state.hourly_resume = (resume_page, resume_day)
    restored = HistoryState.from_dict(state.to_dict())
    assert restored.hourly_resume == (resume_page, resume_day)
    for broken in ({"page": 0, "day": "2026-10-10"}, {"page": 3}, "x", None):
        data = {**state.to_dict(), "hourly_resume": broken}
        assert HistoryState.from_dict(data).hourly_resume is None
    # The next cycle starts at the first page once the last one was reached.
    state.hourly_resume = None
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert next(detail for name, detail in source.calls if name == "hourly") is None


async def test_a_resumed_page_never_takes_part_of_an_earlier_day() -> None:
    """X96: a resumed page that still holds the end of an earlier day leaves
    that day's hours as they were."""
    first, second = TODAY - timedelta(days=2), YESTERDAY
    source = Source([day_record(first, eCh=6.0), day_record(second, eCh=6.0)], page=10)
    state, sink = HistoryState(), Sink()
    source.hourly_answers = {None: (hours_of(first, 0.25), None)}
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    kept = dict(state.hourly[first])
    # The page of the second day also ends the first day (its last hour).
    state.hourly_resume = (5, second)
    source.hourly_answers = {
        5: (hours_of(first, 9.0, range(23, 24)) + hours_of(second, 0.25), None)
    }
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert [detail for name, detail in source.calls if name == "hourly"] == [5]
    assert state.hourly[first] == kept
    assert second in state.hourly_days and state.hourly_resume is None


async def test_older_firmware_never_asks_for_hourly_values() -> None:
    source = Source([day_record(YESTERDAY)], page=10)
    source.hourly_answers = {None: (hours_of(YESTERDAY, 1 / 24), None)}
    for firmware in (OLD_FIRMWARE, "05.02.99", None):
        await cycle(HistoryState(), source, Sink(), firmware=firmware)
    assert "hourly" not in source.names()


async def test_refused_hourly_values_are_not_asked_until_the_firmware_changes() -> None:
    """P14.6: HTTP 400/404 stop the hourly reads until another firmware;
    a server error only for this cycle; neither touches the history."""
    source = Source([day_record(YESTERDAY)], page=10)
    state, sink = HistoryState(), Sink()
    source.hourly_error = ServiceUnavailable(503)
    result = await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert result.reason is None and state.hourly_refused is None
    assert state.server_errors == 0
    source.hourly_error = None  # now HTTP 404
    for _ in range(2):
        await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.names().count("hourly") == 2
    assert state.hourly_refused == NEW_FIRMWARE
    await cycle(state, source, sink, firmware="05.05.00")
    assert source.names().count("hourly") == 3
    # A rate limit there ends the cycle like everywhere else.
    source.hourly_error = RateLimited(retry_after=60)
    result = await cycle(state, source, sink, firmware="05.06.00")
    assert result.reason == "rate_limited"


@pytest.mark.parametrize(
    ("payload", "count", "following"),
    [
        ({"values": [{"d": "01-10-2026", "h": "0"}], "next": 24}, 1, 24),
        ({"value": [{"d": "01-10-2026", "h": "0"}], "next": "24"}, 1, 24),
        ({"values": [{"d": "01-10-2026"}], "next": 0}, 1, None),
        ({"values": [{"d": "01-10-2026"}], "next": True}, 1, None),
        ({"values": [{"d": "01-10-2026"}], "next": -1}, 1, None),
        ({"values": [{"d": "01-10-2026"}], "next": 10**9}, 1, None),
        ({"values": [{"d": "01-10-2026"}], "next": "x"}, 1, None),
        ({"values": [{"d": "01-10-2026"}]}, 1, None),
        ([], 0, None),
        ("x", 0, None),
    ],
)
def test_an_hourly_page_gives_its_records_and_the_next_page(
    payload, count, following
) -> None:
    items, after = rrc_energy.hourly_page(payload)
    assert len(items) == count
    assert after == following


@pytest.mark.parametrize(
    ("text", "hour"),
    [
        ("0", 0),
        ("07", 7),
        (" 23 ", 23),
        (5, 5),
        ("24", None),
        (-1, None),
        (True, None),
        ("x", None),
        (None, None),
        (1.5, None),
    ],
)
def test_the_hour_of_an_hourly_record(text, hour) -> None:
    assert rrc_energy._hour(text) == hour
