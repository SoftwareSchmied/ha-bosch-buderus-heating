"""P88: a correction row for the defrost hours once the plant confirms a month.

The plant leaves an hour with negative energy (a defrost takes heat back
from the hot water) out of its hourly recording but nets it in its month
value, so the imported hours of a month are too high (``test_p77_defrost_days``).
Once the month value is confirmed, the import writes the difference as one
row in the month's last hour; the rows already written stay as they are.
Numbers of a real heat pump (``fixtures/p77_defrost_days.json``, numbers
only): November hot water 128.72 kWh in the hours, 119 kWh in the month.
The statistics are a fake recorder here (rows by start, cleared by range,
as ``RecordingsManager._import`` hands them over); the recorder of Home
Assistant itself is in ``test_p88_month_fix_recorder``.
"""

from __future__ import annotations

import copy
import itertools
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.recordings import ledger as ledger_module
from custom_components.bosch_buderus_heating.recordings.ledger import (
    MONTH_FIX_WAIT_DAYS,
    Ledger,
    Plan,
)
from custom_components.bosch_buderus_heating.recordings.periods import (
    MONTH_CONFIRM_DAYS,
    Period,
    period_value,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY, Quantity
from tests.test_recordings_core import Z, days, hours, local, months, read, utc

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "p77_defrost_days.json").read_text("utf-8")
)
HOURS_FROM = local(2026, 11, 24)
LAST_HOUR = utc(local(2026, 11, 30, 23))
NOVEMBER = (utc(local(2026, 11, 1)), utc(local(2026, 12, 1)))
DHW = BY_KEY["dhw_heat"]


class Statistic:
    """One external statistic: a row per start, a range cleared first."""

    def __init__(self) -> None:
        self.rows: dict[int, float] = {}
        self.written: list[int] = []

    def apply(self, plan: Plan) -> None:
        if plan.clear is not None:
            for start in [s for s in self.rows if plan.clear[0] <= s < plan.clear[1]]:
                del self.rows[start]
        for start, _y, _c, total in plan.rows:
            self.rows[start] = total
            self.written.append(start)

    def change(self, begin: int, end: int) -> float:
        """What the energy dashboard shows for [begin, end): the last sum in
        the range minus the last sum before it."""
        inside = [s for s in self.rows if begin <= s < end]
        before = [s for s in self.rows if s < begin]
        last_before = self.rows[max(before)] if before else 0.0
        return self.rows[max(inside)] - last_before

    def steps(self) -> dict[int, float]:
        ordered = sorted(self.rows)
        return {
            start: self.rows[start] - self.rows[previous]
            for previous, start in itertools.pairwise(ordered)
        }


def _hour_value(name: str, start: int) -> tuple[float, float] | None:
    index = (start - utc(HOURS_FROM)) // 3600
    values = FIXTURE["hours"][name]
    return tuple(values[index]) if 0 <= index < len(values) else None  # type: ignore[return-value]


def _hours_sum(name: str, until: datetime) -> float:
    count = int((until - HOURS_FROM).total_seconds() // 3600)
    return sum(y for y, c in FIXTURE["hours"][name][:count] if c > 0)


def _days_sum(name: str) -> float:
    return sum(y for y, c in FIXTURE["days"][name] if c > 0)


def _plant(name: str, now: datetime, *, netted_from: datetime) -> list:
    """What the plant answers at ``now``: its days of 1 to 23 November,
    its hours from 24 November up to the current hour, and its November
    value: the sum of its days until ``netted_from``, then the netted
    value."""
    current = now.astimezone(Z).replace(minute=0, second=0, microsecond=0)
    count = min(int((current - HOURS_FROM).total_seconds() // 3600) + 1, 240)
    values = [tuple(item) for item in FIXTURE["hours"][name][:count]]
    if now >= netted_from:
        month = tuple(FIXTURE["november"][name])
    else:
        month = (
            _days_sum(name) + _hours_sum(name, min(current, local(2026, 12, 1))),
            1,
        )
    return [
        days(date(2026, 11, 1), [tuple(item) for item in FIXTURE["days"][name]]),
        hours(HOURS_FROM, values),
        months(date(2026, 11, 1), [month]),
    ]


def _run(
    ledger: Ledger,
    statistic: Statistic,
    now: datetime,
    *,
    netted_from: datetime,
    full: bool = False,
) -> Plan:
    """One run as the manager makes it: read, settle, prune, import."""
    read(
        ledger, now, *_plant(ledger.series.key, now, netted_from=netted_from), full=full
    )
    moment = now.astimezone(UTC)
    ledger.settle(moment, Z)
    ledger.prune(moment)
    if not ledger.importing:
        assert ledger.start_import(0.0, Z)
    plan = ledger.plan(moment, Z)
    statistic.apply(plan)
    return plan


def _restarted(ledger: Ledger) -> Ledger:
    """A restart: the stored record, through JSON."""
    return Ledger(ledger.series, json.loads(json.dumps(ledger.to_dict())))


# ------------------------------------------------------------ one import
@pytest.mark.parametrize(
    ("name", "fix"),
    [("dhw_heat", -9.72), ("ch_heat", 2.67), ("total_heat", -0.07)],
)
def test_a_confirmed_month_gets_one_correction_in_its_last_hour(name, fix) -> None:
    """Read a week after the month: everything final at once. Hot water
    119 kWh instead of 128.72, heating 1786 instead of 1783.33, so heating
    plus hot water is the total; the total itself is within the rounding."""
    ledger, statistic = Ledger(BY_KEY[name]), Statistic()
    now = local(2026, 12, 7) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=now, full=True)
    month = FIXTURE["november"][name][0]
    imported = _days_sum(name) + _hours_sum(name, local(2026, 12, 1))
    steps = statistic.steps()
    hour = _hour_value(name, LAST_HOUR)
    assert hour is not None
    assert month - imported == pytest.approx(fix, abs=0.005)
    assert ledger.stats["import_month_corrections"] == 1
    assert statistic.change(*NOVEMBER) == pytest.approx(month)
    # In the last hour of November, with that hour's own energy.
    assert steps[LAST_HOUR] == pytest.approx(hour[0] + fix, abs=0.01)
    # Every other hour as the plant recorded it, December too (the hours
    # kept: older ones came as their day).
    for start, step in steps.items():
        value = _hour_value(name, start)
        if start != LAST_HOUR and value is not None and str(start) in ledger.hours:
            assert step == pytest.approx(value[0]), start
    assert statistic.change(utc(local(2026, 12, 1)), utc(local(2026, 12, 4))) == (
        pytest.approx(
            _hours_sum(name, local(2026, 12, 4)) - _hours_sum(name, local(2026, 12, 1))
        )
    )
    # The next runs write nothing twice and correct nothing again.
    rows = dict(statistic.rows)
    for extra in range(1, 4):
        _run(ledger, statistic, now + timedelta(hours=extra), netted_from=now)
    assert statistic.rows == rows
    assert ledger.stats["import_month_corrections"] == 1


def test_heating_plus_hot_water_is_the_total_in_the_imported_month() -> None:
    found = {}
    now = local(2026, 12, 7) + timedelta(minutes=20)
    for name in ("ch_heat", "dhw_heat", "total_heat"):
        statistic = Statistic()
        _run(Ledger(BY_KEY[name]), statistic, now, netted_from=now, full=True)
        found[name] = statistic.change(*NOVEMBER)
    # 1786 + 119 = 1905, to the hundredth.
    assert found["ch_heat"] + found["dhw_heat"] == pytest.approx(
        found["total_heat"], abs=0.005
    )


# ------------------------------------------------------ hourly real cycles
def test_the_last_hour_waits_for_the_month_value_and_survives_restarts() -> None:
    """Hourly runs over the end of the month. The plant answers its netted
    value from 00:50; it is confirmed by the second read (02:20). The last
    hour of November is final at 01:20 but waits: no row from 23:00 on
    before 02:20, then the hour with the correction and December's hours.
    A restart while it waits and one right after change nothing."""
    ledger, statistic = Ledger(DHW), Statistic()
    netted = local(2026, 12, 1) + timedelta(minutes=50)
    now = local(2026, 11, 30, 18) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=netted, full=True)
    waited = False
    while now < local(2026, 12, 2, 6):
        now += timedelta(hours=1)
        plan = _run(ledger, statistic, now, netted_from=netted)
        if now < local(2026, 12, 1, 2):
            assert max(statistic.rows) < LAST_HOUR, now
            if now >= local(2026, 12, 1, 1):
                # Final, but waiting for the month value.
                assert ledger.hours[str(LAST_HOUR)][4]
                assert not ledger.months["2026-11-01"][4]
                waited = True
                ledger = _restarted(ledger)
        elif now < local(2026, 12, 1, 3):
            assert LAST_HOUR in statistic.rows
            assert any(row[0] == LAST_HOUR for row in plan.rows)
            ledger = _restarted(ledger)
    assert waited
    assert ledger.stats["import_month_corrections"] == 1
    assert statistic.change(*NOVEMBER) == pytest.approx(119.0)
    assert statistic.written.count(LAST_HOUR) == 1
    # December goes on hour by hour from the corrected sum.
    steps = statistic.steps()
    december = [s for s in steps if s >= utc(local(2026, 12, 1))]
    assert december and all(
        steps[s] == pytest.approx(_hour_value("dhw_heat", s)[0])  # type: ignore[index]
        for s in december
    )


def test_a_save_lost_after_the_correction_writes_it_once_more_not_twice() -> None:
    """Home Assistant ended after the correction was written but before its
    record was saved: the rows from the old position on are unknown to the
    import (``unknown_rows``), cleared and written again with the same
    correction; the month stays at the plant's value."""
    ledger, statistic = Ledger(DHW), Statistic()
    netted = local(2026, 12, 1)
    now = local(2026, 11, 30, 18) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=netted, full=True)
    saved = None
    while now < local(2026, 12, 1, 6):
        now += timedelta(hours=1)
        before = json.loads(json.dumps(ledger.to_dict()))
        _run(ledger, statistic, now, netted_from=netted)
        if saved is None and LAST_HOUR in statistic.rows:
            saved = before
            break
    assert saved is not None
    ledger = Ledger(DHW, saved)
    position = ledger.import_position
    assert position is not None
    unknown = ledger.unknown_rows(statistic.rows)
    assert LAST_HOUR in unknown
    for start in unknown:
        del statistic.rows[start]
    for _ in range(3):
        now += timedelta(hours=1)
        _run(ledger, statistic, now, netted_from=netted)
    assert statistic.change(*NOVEMBER) == pytest.approx(119.0)
    assert ledger.stats["import_month_corrections"] == 1
    assert len(ledger.imp["fixes"]) == 1  # type: ignore[index]


def test_a_month_value_never_confirmed_counts_its_days_like_the_entities() -> None:
    """A month value read during the month only (never again after its
    end) is not confirmed: the last hour waits for MONTH_FIX_WAIT_DAYS (as
    long as the month entities, P77). Then the entities show the sum of the
    days, and so do the statistics. Confirmed later, while the last row is
    kept, the month is imported again with the plant's value."""
    assert MONTH_FIX_WAIT_DAYS == MONTH_CONFIRM_DAYS
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 1) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=now, full=True)
    ledger.months["2026-11-01"][3:] = [0, False]
    statistic.apply(ledger.plan(local(2026, 12, 3, 23).astimezone(UTC), Z))
    assert ledger.hours[str(LAST_HOUR)][4]
    assert max(statistic.rows) < LAST_HOUR
    moment = local(2026, 12, 4).astimezone(UTC)
    statistic.apply(ledger.plan(moment, Z))
    assert LAST_HOUR in statistic.rows
    assert ledger.stats["import_month_fix_not_needed"] == 1
    assert "import_month_corrections" not in ledger.stats
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2026, 12, 4))
    assert entity is not None and entity.final
    assert statistic.change(*NOVEMBER) == pytest.approx(entity.y)
    assert entity.y == pytest.approx(128.72, abs=0.005)
    # The plant's value comes after all.
    ledger.months["2026-11-01"][3:] = [2, True]
    plan = ledger.plan(moment + timedelta(hours=1), Z)
    statistic.apply(plan)
    assert plan.clear is not None and plan.clear[0] == LAST_HOUR
    assert statistic.change(*NOVEMBER) == pytest.approx(119.0)
    assert ledger.stats["import_month_corrections"] == 1


# ----------------------------------------------------- month and year change
def test_the_change_of_year_corrects_december_in_its_last_hour() -> None:
    ledger, statistic = Ledger(DHW), Statistic()
    hourly = [(0.5, 1)] * 48
    hourly[5] = hourly[6] = (0.0, 0)  # two defrosts on 31 December
    read(
        ledger,
        local(2027, 1, 4, 12),
        days(date(2026, 12, 1), [(2.0, 24)] * 30),
        hours(local(2026, 12, 31), hourly),
        months(date(2026, 12, 1), [(68.0, 1), (11.0, 1)]),
        full=True,
    )
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(local(2027, 1, 4, 12).astimezone(UTC), Z))
    last = utc(local(2026, 12, 31, 23))
    december = (utc(local(2026, 12, 1)), utc(local(2027, 1, 1)))
    # 60 + 22 x 0.5 = 71 imported, 68 confirmed.
    assert statistic.change(*december) == pytest.approx(68.0)
    assert statistic.steps()[last] == pytest.approx(0.5 - 3.0)
    assert ledger.imp["fixes"][str(last)][0] == "2026-12"  # type: ignore[index]
    january = statistic.change(utc(local(2027, 1, 1)), utc(local(2027, 1, 2)))
    assert january == pytest.approx(12.0)


# ---------------------------------------------------------- import again
@pytest.mark.parametrize("can_clear", [True, False], ids=["2026.11", "older"])
def test_a_new_import_writes_the_correction_once_again_not_on_top(can_clear) -> None:
    """A new import state (a new entry, a lost record) writes the history
    again from its first day on top of the sum before it: the correction
    comes once more in the same hour and replaces the earlier one."""
    now = local(2026, 12, 7) + timedelta(minutes=20)
    ledger, statistic = Ledger(DHW), Statistic()
    _run(ledger, statistic, now, netted_from=now, full=True)
    first_rows = dict(statistic.rows)
    again = Ledger(DHW, {**ledger.to_dict(), "import": None})
    existing = sorted(statistic.rows)
    if can_clear:
        statistic.rows.clear()
        assert again.start_import(0.0, Z)
    else:
        assert again.start_import(0.0, Z, existing)
    plan = again.plan(now.astimezone(UTC), Z, can_clear=can_clear)
    statistic.apply(plan)
    assert statistic.rows == pytest.approx(first_rows)
    assert statistic.change(*NOVEMBER) == pytest.approx(119.0)
    # The counts are kept with the record: one more.
    assert again.stats["import_month_corrections"] == 2


def test_a_corrected_hour_of_the_month_recomputes_the_correction() -> None:
    """An hour of November changed after the correction (a late correction
    of the plant): imported again from there, the correction anew, still
    one, the month still the plant's value."""
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 2) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=local(2026, 12, 1), full=True)
    for extra in range(1, 4):
        _run(ledger, statistic, now + timedelta(hours=extra), netted_from=now)
    assert LAST_HOUR in statistic.rows
    changed = utc(local(2026, 11, 30, 13))
    assert ledger.hours[str(changed)][0] == pytest.approx(8.65)
    ledger.hours[str(changed)] = [9.65, 1.0, "local", 2, True]
    plan = ledger.plan((now + timedelta(hours=4)).astimezone(UTC), Z)
    statistic.apply(plan)
    assert plan.clear is not None and plan.clear[0] == changed
    assert statistic.change(*NOVEMBER) == pytest.approx(119.0)
    assert statistic.steps()[LAST_HOUR] == pytest.approx(-10.72, abs=0.01)
    assert len(ledger.imp["fixes"]) == 1  # type: ignore[index]
    assert ledger.stats["import_month_corrections"] == 2
    # A changed month value: imported again from the correction.
    ledger.months["2026-11-01"][0] = 120.0
    plan = ledger.plan((now + timedelta(hours=5)).astimezone(UTC), Z)
    statistic.apply(plan)
    assert plan.clear is not None and plan.clear[0] == LAST_HOUR
    assert statistic.change(*NOVEMBER) == pytest.approx(120.0)


# ---------------------------------------------------------------- guards
def _final_import(
    name: str = "dhw_heat",
    *,
    month: float | None = None,
    begun: int | None = None,
) -> tuple[Ledger, Statistic]:
    """One import read a week after November (everything final)."""
    now = local(2026, 12, 7) + timedelta(minutes=20)
    ledger, statistic = Ledger(BY_KEY[name]), Statistic()
    read(ledger, now, *_plant(name, now, netted_from=now), full=True)
    if month is not None:
        ledger.months["2026-11-01"][0] = month
    assert ledger.start_import(0.0, Z)
    if begun is not None:
        ledger.imp["from"] = ledger.imp["next"] = begun  # type: ignore[index]
    statistic.apply(ledger.plan(now.astimezone(UTC), Z))
    return ledger, statistic


def test_a_month_the_import_began_in_is_not_corrected() -> None:
    """An import that began within the month (it continues an earlier one,
    or the plant's oldest month) has only part of it: no correction."""
    ledger, _ = _final_import(begun=utc(local(2026, 11, 24)))
    assert ledger.stats["import_month_fix_partial"] == 1
    assert "import_month_corrections" not in ledger.stats


def test_every_difference_above_the_resolution_is_corrected() -> None:
    """The entities show the confirmed month value whatever it is, so the
    statistics take it too; only a difference below half a hundredth (the
    plant's resolution) is left."""
    for month in (128.0, 60.0, 400.0):
        ledger, statistic = _final_import(month=month)
        assert ledger.stats["import_month_corrections"] == 1, month
        assert statistic.change(*NOVEMBER) == pytest.approx(month)
    tiny, statistic = _final_import(month=128.722)
    assert tiny.stats["import_month_fix_not_needed"] == 1
    assert statistic.change(*NOVEMBER) == pytest.approx(128.722, abs=0.005)


def test_temperatures_starts_and_working_time_are_never_corrected() -> None:
    for key in ("outdoor_temperature", "total_starts", "total_working_time"):
        assert not Ledger(BY_KEY[key])._fix_wanted()
    # Energy kept as samples of the mean (iCom, minute sums) is corrected
    # like any other: the entities show its month value too.
    minute = next(item for item in BY_KEY.values() if item.minute_sums)
    assert Ledger(minute)._fix_wanted() is (minute.quantity is Quantity.ENERGY)


def test_an_unreadable_record_of_corrections_keeps_the_import() -> None:
    ledger, _ = _final_import()
    data = json.loads(json.dumps(ledger.to_dict()))
    data["import"]["fixes"] = {
        "x": [1],
        "12": ["2026-11", "a", 1.0],
        "13": "no",
        "14": ["November", 1.0, 1.0],
        "15": ["2026-13", 1.0, None],
        "16": ["2026-11", 0.0, None],
    }
    data["import"]["from"] = "yesterday"
    legacy = copy.deepcopy(data)
    del legacy["import"]["from"]
    kept = Ledger(DHW, data)
    assert kept.importing
    assert kept.imp["fixes"] == {"16": ["2026-11", 0.0, None]}  # type: ignore[index]
    assert "from" not in kept.imp  # type: ignore[operator]
    data["import"]["fixes"] = "broken"
    assert Ledger(DHW, data).imp["fixes"] == {}  # type: ignore[index]
    # A record of an earlier version (no beginning) counts as covering.
    old = Ledger(DHW, legacy)
    assert old.imp is not None and "from" not in old.imp
    assert old._covered(old.imp, date(2026, 11, 1), Z)


def test_an_old_fix_is_dropped_with_its_row_when_rows_are_pruned() -> None:
    ledger, _ = _final_import()
    assert str(LAST_HOUR) in ledger.imp["fixes"]  # type: ignore[index]
    ledger.prune(local(2026, 12, 20).astimezone(UTC))
    assert ledger.imp["fixes"] == {}  # type: ignore[index]
    assert ledger_module.ROW_WINDOW < 20 * 24 * 3600


# ------------------------------------------------- a row of its own, summer time
def _october_2027(last_hour_gap: bool) -> Ledger:
    """October 2027 ends on the day summer time ends (25 hours): days of 1
    to 30 October, the hours of 31 October and 1 November, two defrosts."""
    ledger = Ledger(DHW)
    hourly = [(0.5, 1)] * 49
    hourly[5] = hourly[6] = (0.0, 0)
    if last_hour_gap:
        hourly[24] = (0.0, 0)  # 31 October 23:00 (the 25th hour)
    read(
        ledger,
        local(2027, 11, 4, 12),
        days(date(2027, 10, 1), [(2.0, 24)] * 30),
        hours(local(2027, 10, 31), hourly),
        months(date(2027, 10, 1), [(68.0, 1)]),
        full=True,
    )
    return ledger


@pytest.mark.parametrize("can_clear", [True, False], ids=["2026.11", "older"])
@pytest.mark.parametrize("gap", [False, True], ids=["with_hour", "own_row"])
def test_the_end_of_summer_time_on_the_last_day_and_a_row_of_its_own(
    can_clear, gap
) -> None:
    """31 October 2027 has 25 hours; its last hour starts at 23:00 local
    (22:00 UTC). Without a value in that hour the correction is a row of
    its own; a new import on a recorder that cannot clear a range writes it
    over the earlier one."""
    ledger, statistic = _october_2027(gap), Statistic()
    at = local(2027, 11, 4, 12).astimezone(UTC)
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(at, Z, can_clear=can_clear))
    last = utc(local(2027, 10, 31, 23))
    assert last == utc(datetime(2027, 10, 31, 22, tzinfo=UTC))
    october = (utc(local(2027, 10, 1)), utc(local(2027, 11, 1)))
    assert statistic.change(*october) == pytest.approx(68.0)
    imported = 60.0 + 0.5 * (22 if gap else 23)
    step = statistic.steps()[last]
    assert step == pytest.approx(68.0 - imported + (0.0 if gap else 0.5))
    row = next(item for item in ledger.imp["rows"] if item[0] == last)  # type: ignore[index]
    assert row[9] == ("k" if gap else "h")
    # The next plan imports nothing again (no churn).
    again = ledger.plan(at + timedelta(hours=1), Z, can_clear=can_clear)
    assert again.clear is None and not again.rows
    # A new import over it.
    fresh = Ledger(DHW, {**ledger.to_dict(), "import": None})
    existing = sorted(statistic.rows)
    if can_clear:
        statistic.rows.clear()
        assert fresh.start_import(0.0, Z)
    else:
        assert fresh.start_import(0.0, Z, existing)
    rows = dict(statistic.rows)
    statistic.apply(fresh.plan(at, Z, can_clear=can_clear))
    assert statistic.change(*october) == pytest.approx(68.0)
    if not can_clear:
        assert set(statistic.rows) == set(rows)
    assert statistic.written.count(last) == 2


def test_a_day_rest_in_the_last_hour_takes_the_correction_without_churn() -> None:
    """The last day's hours up to 22:00, its day value with the 23:00 hour:
    the rest of the day is a row at 23:00 (``d``) and takes the
    correction; plans after it import nothing again."""
    ledger, statistic = Ledger(DHW), Statistic()
    read(
        ledger,
        local(2026, 12, 7, 12),
        days(date(2026, 11, 1), [(4.0, 24)] * 30),
        hours(local(2026, 11, 30), [(0.1, 1)] * 23),
        months(date(2026, 11, 1), [(115.0, 1)]),
        full=True,
    )
    assert ledger.start_import(0.0, Z)
    at = local(2026, 12, 7, 12).astimezone(UTC)
    statistic.apply(ledger.plan(at, Z))
    row = next(item for item in ledger.imp["rows"] if item[0] == LAST_HOUR)  # type: ignore[index]
    assert row[9] == "d"
    # 29 x 4 + 23 x 0.1 + the rest 1.7 = 120 imported, 115 confirmed.
    assert statistic.steps()[LAST_HOUR] == pytest.approx(1.7 - 5.0)
    assert statistic.change(*NOVEMBER) == pytest.approx(115.0)
    for extra in range(1, 4):
        plan = ledger.plan(at + timedelta(hours=extra), Z)
        assert plan.clear is None and not plan.rows


# ------------------------------------------------ month value not read yet
def test_a_month_not_reported_yet_waits_when_the_month_before_has_its_value() -> None:
    """The plant keeps month values (October is confirmed), November's has
    not been read yet: the last hour waits as for an open value, then the
    import goes on with the days, as the entities show them."""
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 1, 6)
    read(
        ledger,
        now,
        months(date(2026, 10, 1), [(100.0, 1)]),
        *_plant("dhw_heat", now, netted_from=now)[:2],
        full=True,
    )
    ledger.months["2026-10-01"][4] = True
    assert "2026-11-01" not in ledger.months
    assert ledger.month_awaited(date(2026, 11, 1))
    assert not ledger.month_awaited(date(2026, 10, 1))
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(local(2026, 12, 3, 12).astimezone(UTC), Z))
    assert max(statistic.rows) < LAST_HOUR
    statistic.apply(ledger.plan(local(2026, 12, 4, 1).astimezone(UTC), Z))
    assert LAST_HOUR in statistic.rows
    # October (its rest of the month) and November: nothing to correct.
    assert ledger.stats["import_month_fix_not_needed"] == 2
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2026, 12, 4))
    assert entity is not None
    assert statistic.change(*NOVEMBER) == pytest.approx(entity.y)
    # Without a confirmed month before, nothing waits.
    plain = Ledger(DHW)
    read(plain, now, *_plant("dhw_heat", now, netted_from=now)[:2], full=True)
    assert not plain.month_awaited(date(2026, 11, 1))


@pytest.mark.parametrize("held", [True, False], ids=["in_month", "not_in_month"])
def test_a_month_with_a_value_discarded_as_implausible(held) -> None:
    """Where the plant's month value holds a value discarded as implausible
    (it exceeds the days by half that value or more), the entities and the
    statistics both count the month's days (the same rule); otherwise both
    keep the plant's month value."""
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 7) + timedelta(minutes=20)
    groups = _plant("dhw_heat", now, netted_from=now)
    spike = hours(local(2026, 11, 27, 4), [(5000.0, 1)])
    read(ledger, now, *groups, full=True)
    read(ledger, now, spike)
    if held:
        ledger.months["2026-11-01"][0] = 119.0 + 5000.0
    assert ledger.stats["discarded_implausible"] == 1
    assert ledger.doubtful == {"2026-11": 5000.0}
    again = Ledger(DHW, json.loads(json.dumps(ledger.to_dict())))
    assert again.doubtful == {"2026-11": 5000.0}
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(now.astimezone(UTC), Z))
    assert ledger.stats["import_month_doubtful"] == 1
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2026, 12, 7))
    assert entity is not None and entity.final
    assert statistic.change(*NOVEMBER) == pytest.approx(entity.y)
    if held:
        assert entity.resolution == "daily"
        assert entity.y == pytest.approx(128.72, abs=0.005)
        assert "import_month_corrections" not in ledger.stats
    else:
        assert entity.y == 119.0
        assert ledger.stats["import_month_corrections"] == 1


@pytest.mark.parametrize("answers", ["one", "day_later"])
def test_a_discarded_hour_the_plant_counts_in_its_day_and_month(answers) -> None:
    """A discarded hour (above the bound per hour, below the bound per day)
    that the plant's own day and month values hold: the hour stays a gap in
    the statistics, while the entities show the plant's day and month. The
    month's correction then brings the hour's energy back in the month's
    last hour, once: the month of the statistics is the month of the entity.
    The plant's day comes in the same answer as the hours, or in a later one
    (the local history, the cloud's month by the day)."""
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 7) + timedelta(minutes=20)
    spike_start = local(2026, 11, 27, 4)
    hourly = [(0.25, 1)] * 17 + [(0.0, 1)] * 7
    hourly[4] = (500.0, 1)  # 16 hours of 0.25 kWh besides
    plant_days = [(4.0, 24)] * 30
    plant_days[26] = (504.0, 24)  # 27 November with the discarded hour
    november = months(date(2026, 11, 1), [(617.0, 1)])  # the days net 3 kWh
    if answers == "one":
        read(
            ledger,
            now,
            days(date(2026, 11, 1), plant_days),
            hours(local(2026, 11, 27), hourly),
            november,
            full=True,
        )
    else:
        read(
            ledger,
            local(2026, 11, 28, 1) + timedelta(minutes=20),
            hours(local(2026, 11, 27), hourly),
        )
        assert ledger.day(date(2026, 11, 27))[0] == pytest.approx(4.0)  # type: ignore[index]
        read(ledger, now, days(date(2026, 11, 1), plant_days), november, full=True)
    assert ledger.stats["discarded_implausible"] == 1
    assert ledger.doubtful == {"2026-11": 500.0}
    assert ledger.day(date(2026, 11, 27))[0] == 504.0  # type: ignore[index]
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(now.astimezone(UTC), Z))
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2026, 12, 7))
    assert entity is not None and entity.final
    assert entity.resolution == "monthly" and entity.y == 617.0
    # The hour itself is a gap: no row, and its day without it.
    assert utc(spike_start) not in statistic.rows
    day_start = utc(local(2026, 11, 27))
    assert statistic.change(day_start, day_start + 24 * 3600) == pytest.approx(4.0)
    # The month's correction holds it, once: 617 - 30 days of 4 kWh.
    assert statistic.steps().get(LAST_HOUR) == pytest.approx(497.0)
    assert statistic.change(*NOVEMBER) == pytest.approx(entity.y)
    assert ledger.stats["import_month_doubtful"] == 1
    assert ledger.stats["import_month_corrections"] == 1


def test_a_month_confirmed_after_the_wait_without_a_last_hour_is_redone() -> None:
    """The month's last hour is a gap (a defrost) and the month value is
    confirmed only after the wait: the month counts its days with a row of
    no energy in the last hour that keeps the decision; once the plant's
    value is final, the month is imported again with it."""
    ledger, statistic = _october_2027(True), Statistic()
    ledger.months["2027-10-01"][3:] = [0, False]
    assert ledger.start_import(0.0, Z)
    last = utc(local(2027, 10, 31, 23))
    october = (utc(local(2027, 10, 1)), utc(local(2027, 11, 1)))
    moment = local(2027, 11, 4, 1).astimezone(UTC)
    statistic.apply(ledger.plan(moment, Z))
    assert statistic.steps()[last] == 0.0
    assert ledger.imp["fixes"][str(last)] == ["2027-10", 0.0, 71.0]  # type: ignore[index]
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2027, 11, 4))
    assert entity is not None and statistic.change(*october) == pytest.approx(entity.y)
    ledger = _restarted(ledger)
    ledger.months["2027-10-01"][3:] = [2, True]
    plan = ledger.plan(moment + timedelta(hours=1), Z)
    statistic.apply(plan)
    assert plan.clear is not None and plan.clear[0] == last
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2027, 11, 4))
    assert entity is not None and entity.y == 68.0
    assert statistic.change(*october) == pytest.approx(68.0)
    assert ledger.stats["import_month_corrections"] == 1


@pytest.mark.parametrize("can_clear", [True, False], ids=["2026.11", "older"])
@pytest.mark.parametrize("next_month", [True, False], ids=["rows_after", "none_after"])
def test_a_month_without_a_last_hour_and_nothing_to_correct_follows_a_late_change(
    can_clear, next_month
) -> None:
    """The month's last hour has no value and its days already make the
    confirmed month value: no row and no correction. The decision is kept
    all the same, so when the plant changes the month's value later (within
    the rows kept), the month is imported again with the new value, as the
    entities show it; without a change nothing is imported again."""
    ledger, statistic = _october_2027(True), Statistic()
    ledger.months["2027-10-01"][0] = 71.0  # 60 + 22 x 0.5: nothing to correct
    last = utc(local(2027, 10, 31, 23))
    if not next_month:
        # November not read yet: the import ends with October.
        for key in [key for key in ledger.hours if int(key) > last]:
            del ledger.hours[key]
        del ledger.days["2027-11-01"]
    assert ledger.start_import(0.0, Z)
    october = (utc(local(2027, 10, 1)), utc(local(2027, 11, 1)))
    november_first = (utc(local(2027, 11, 1)), utc(local(2027, 11, 2)))
    moment = local(2027, 11, 4, 12).astimezone(UTC)
    statistic.apply(ledger.plan(moment, Z, can_clear=can_clear))
    assert last not in statistic.rows
    assert statistic.change(*october) == pytest.approx(71.0)
    assert ledger.imp["fixes"] == {str(last): ["2027-10", 0.0, 71.0]}  # type: ignore[index]
    assert "import_month_corrections" not in ledger.stats
    # No change: nothing is imported again, also after a restart.
    ledger = _restarted(ledger)
    again = ledger.plan(moment + timedelta(hours=1), Z, can_clear=can_clear)
    assert again.clear is None and not again.rows
    # The plant changes October later (read three days after its end).
    later = local(2027, 11, 5, 12)
    read(ledger, later, months(date(2027, 10, 1), [(76.0, 1)]))
    assert ledger.months["2027-10-01"][:2] == [76.0, 1.0]
    assert ledger.months["2027-10-01"][4]
    plan = ledger.plan(later.astimezone(UTC), Z, can_clear=can_clear)
    statistic.apply(plan)
    entity = period_value(ledger, Period.PREVIOUS_MONTH, date(2027, 11, 5))
    assert entity is not None and entity.final and entity.y == 76.0
    assert statistic.change(*october) == pytest.approx(entity.y)
    assert statistic.steps()[last] == pytest.approx(5.0)
    if next_month:
        assert statistic.change(*november_first) == pytest.approx(12.0)
    else:
        assert max(statistic.rows) == last
    assert ledger.stats["import_month_corrections"] == 1
    assert ledger.imp["fixes"] == {str(last): ["2027-10", 5.0, 76.0]}  # type: ignore[index]
    # And once more: no churn.
    again = ledger.plan(later.astimezone(UTC) + timedelta(hours=1), Z)
    assert again.clear is None and not again.rows


def test_a_kept_decision_without_a_row_is_dropped_after_the_rows_kept() -> None:
    """A month's decision without a row (nothing to correct, no last hour)
    is dropped like the rows once it is older than the rows kept."""
    ledger = _october_2027(True)
    ledger.months["2027-10-01"][0] = 71.0
    assert ledger.start_import(0.0, Z)
    ledger.plan(local(2027, 11, 4, 12).astimezone(UTC), Z)
    last = str(utc(local(2027, 10, 31, 23)))
    assert last in ledger.imp["fixes"]  # type: ignore[index]
    ledger.prune(local(2027, 11, 8, 12).astimezone(UTC))
    assert last in ledger.imp["fixes"]  # type: ignore[index]
    ledger.prune(local(2027, 11, 9, 12).astimezone(UTC))
    assert ledger.imp["fixes"] == {}  # type: ignore[index]


# ------------------------------------------------------------ the invariant
@pytest.mark.parametrize("name", sorted(FIXTURE["hours"]))
def test_the_statistics_equal_the_entities_for_every_finished_month(name) -> None:
    """Hourly runs over the end of November with a restart: November in the
    statistics is what the recording entity shows for the previous month,
    for every energy recording of the plant. A day of the statistics is the
    entity's day (``yesterday``) except the month's last day, which holds
    the correction of the month."""
    ledger, statistic = Ledger(BY_KEY[name]), Statistic()
    netted = local(2026, 12, 1) + timedelta(minutes=50)
    now = local(2026, 11, 30, 18) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=netted, full=True)
    while now < local(2026, 12, 2, 6):
        now += timedelta(hours=1)
        _run(ledger, statistic, now, netted_from=netted)
        if now == local(2026, 12, 1, 3) + timedelta(minutes=20):
            ledger = _restarted(ledger)
    today = now.astimezone(Z).date()
    entity = period_value(ledger, Period.PREVIOUS_MONTH, today)
    assert entity is not None and entity.final
    assert entity.y == FIXTURE["november"][name][0]
    assert statistic.change(*NOVEMBER) == pytest.approx(entity.y, abs=0.005)
    fix = sum(item[1] for item in ledger.imp["fixes"].values())  # type: ignore[index]
    for offset in range(6):
        day = date(2026, 11, 25) + timedelta(days=offset)
        shown = period_value(ledger, Period.YESTERDAY, day + timedelta(days=1))
        assert shown is not None
        begin = utc(local(day.year, day.month, day.day))
        change = statistic.change(begin, begin + 24 * 3600)
        extra = fix if day == date(2026, 11, 30) else 0.0
        assert change == pytest.approx(shown.y + extra, abs=0.005), day


def test_the_year_of_the_statistics_is_the_year_of_the_entities() -> None:
    """Two corrected months and the change of year: 2026 in the statistics
    is the entity's previous year (the sum of its months)."""
    ledger, statistic = Ledger(DHW), Statistic()
    hourly = [(0.5, 1)] * 48
    hourly[5] = hourly[6] = (0.0, 0)
    read(
        ledger,
        local(2027, 1, 4, 12),
        days(date(2026, 11, 1), [(1.8, 24)] * 30 + [(2.0, 24)] * 30),
        hours(local(2026, 12, 31), hourly),
        months(date(2026, 11, 1), [(52.0, 1), (68.0, 1), (11.0, 1)]),
        full=True,
    )
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(local(2027, 1, 4, 12).astimezone(UTC), Z))
    year = period_value(ledger, Period.PREVIOUS_YEAR, date(2027, 1, 4))
    assert year is not None and year.final and year.y == pytest.approx(120.0)
    span = (utc(local(2026, 1, 1)), utc(local(2027, 1, 1)))
    assert statistic.change(*span) == pytest.approx(year.y)
    assert ledger.stats["import_month_corrections"] == 2
