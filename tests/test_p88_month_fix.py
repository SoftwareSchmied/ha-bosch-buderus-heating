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
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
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
    month_fix: bool = True,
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
    plan = ledger.plan(moment, Z, month_fix=month_fix)
    statistic.apply(plan)
    return plan


def _restarted(ledger: Ledger) -> Ledger:
    """A restart: the stored record, through JSON."""
    return Ledger(ledger.series, json.loads(json.dumps(ledger.to_dict())))


# ------------------------------------------------------------ one import
@pytest.mark.parametrize(
    ("name", "fix"),
    [("dhw_heat", -9.72), ("ch_heat", 2.67), ("total_heat", None)],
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
    if fix is None:
        assert "import_month_corrections" not in ledger.stats
        assert ledger.stats["import_month_fix_not_needed"] == 1
        assert statistic.change(*NOVEMBER) == pytest.approx(imported)
        return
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
    assert found["ch_heat"] + found["dhw_heat"] == pytest.approx(
        found["total_heat"], abs=0.1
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


def test_a_month_value_never_confirmed_lets_the_import_go_on_after_the_wait() -> None:
    """A month value read during the month only (never again after its
    end) is not confirmed: the last hour waits for MONTH_FIX_WAIT_DAYS (as
    long as the month entities, P77), then the import goes on without a
    correction."""
    assert MONTH_FIX_WAIT_DAYS == MONTH_CONFIRM_DAYS
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 1) + timedelta(minutes=20)
    _run(ledger, statistic, now, netted_from=now, full=True)
    ledger.months["2026-11-01"][3:] = [0, False]
    statistic.apply(ledger.plan(local(2026, 12, 3, 23).astimezone(UTC), Z))
    assert ledger.hours[str(LAST_HOUR)][4]
    assert max(statistic.rows) < LAST_HOUR
    statistic.apply(ledger.plan(local(2026, 12, 4).astimezone(UTC), Z))
    assert LAST_HOUR in statistic.rows
    assert ledger.stats["import_month_fix_unconfirmed"] == 1
    assert "import_month_corrections" not in ledger.stats
    assert statistic.change(*NOVEMBER) == pytest.approx(128.72, abs=0.01)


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


def test_a_small_or_implausible_difference_is_not_corrected() -> None:
    small, _ = _final_import(month=128.0)
    assert small.stats["import_month_fix_not_needed"] == 1
    large, statistic = _final_import(month=60.0)
    assert large.stats["import_month_fix_implausible"] == 1
    assert statistic.change(*NOVEMBER) == pytest.approx(128.72, abs=0.01)
    # More energy in the month than in the rows is taken (hours the plant
    # no longer had when they were read).
    more, statistic = _final_import(month=400.0)
    assert more.stats["import_month_corrections"] == 1
    assert statistic.change(*NOVEMBER) == pytest.approx(400.0)


def test_icom_temperatures_and_samples_of_the_mean_are_never_corrected() -> None:
    now = local(2026, 12, 7) + timedelta(minutes=20)
    ledger = Ledger(DHW)
    read(ledger, now, *_plant("dhw_heat", now, netted_from=now), full=True)
    assert ledger.start_import(0.0, Z)
    ledger.plan(now.astimezone(UTC), Z, month_fix=False)
    assert not ledger.imp.get("fixes")  # type: ignore[union-attr]
    assert not any(key.startswith("import_month") for key in ledger.stats)
    # Behind an iCom gateway nothing waits either.
    waiting = Ledger(DHW)
    netted = local(2026, 12, 1, 3)
    statistic = Statistic()
    early = local(2026, 12, 1, 1) + timedelta(minutes=20)
    for moment in (early - timedelta(hours=1), early):
        _run(waiting, statistic, moment, netted_from=netted, full=True, month_fix=False)
    assert max(statistic.rows) == LAST_HOUR
    for key in ("outdoor_temperature", "total_starts"):
        assert not Ledger(BY_KEY[key])._fix_wanted(True)
    minute = next(item for item in BY_KEY.values() if item.minute_sums)
    assert not Ledger(minute)._fix_wanted(True)


def test_an_unreadable_record_of_corrections_keeps_the_import() -> None:
    ledger, _ = _final_import()
    data = json.loads(json.dumps(ledger.to_dict()))
    data["import"]["fixes"] = {"x": [1], "12": ["2026-11", "a", 1.0], "13": "no"}
    data["import"]["from"] = "yesterday"
    legacy = copy.deepcopy(data)
    del legacy["import"]["from"]
    kept = Ledger(DHW, data)
    assert kept.importing and kept.imp["fixes"] == {}  # type: ignore[index]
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
    import goes on, counted as ``import_month_fix_no_value``."""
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
    assert ledger.stats["import_month_fix_no_value"] == 1
    # Without a confirmed month before, nothing waits.
    plain = Ledger(DHW)
    read(plain, now, *_plant("dhw_heat", now, netted_from=now)[:2], full=True)
    assert not plain.month_awaited(date(2026, 11, 1))


def test_a_month_with_a_value_discarded_as_implausible_is_not_corrected() -> None:
    """The plant's month holds what was discarded: a correction would bring
    it back in one hour."""
    ledger, statistic = Ledger(DHW), Statistic()
    now = local(2026, 12, 7) + timedelta(minutes=20)
    groups = _plant("dhw_heat", now, netted_from=now)
    spike = hours(local(2026, 11, 27, 4), [(5000.0, 1)])
    read(ledger, now, *groups, full=True)
    read(ledger, now, spike)
    assert ledger.stats["discarded_implausible"] == 1
    assert ledger.doubtful == {"2026-11"}
    assert Ledger(DHW, json.loads(json.dumps(ledger.to_dict()))).doubtful == {"2026-11"}
    assert ledger.start_import(0.0, Z)
    statistic.apply(ledger.plan(now.astimezone(UTC), Z))
    assert ledger.stats["import_month_fix_implausible"] == 1
    assert "import_month_corrections" not in ledger.stats
