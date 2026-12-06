"""P88 in Home Assistant's recorder: the month correction of the defrost hours.

Real runs of the manager (a fake local source answering the numbers of a
real heat pump, ``fixtures/p77_defrost_days.json``) over the end of
November into the recorder (``async_add_external_statistics``, ranges
cleared with ``async_clear_statistics``): the last hour of November waits
for the confirmed month value, then November's hot water is 119 kWh in the
statistics, not 128.72. A save lost after the correction writes it again in
the same hour, never twice.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.recordings.ledger import Ledger
from custom_components.bosch_buderus_heating.recordings.manager import (
    OPTION_IMPORT,
    statistic_id,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY, BY_PATH
from tests.ha_test_helpers import MockConfigEntry
from tests.test_p88_month_fix import LAST_HOUR, _plant
from tests.test_recordings_core import local, recording
from tests.test_recordings_manager import Clock, Driver, manager
from tests.test_recordings_recorder import _rows
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

SERIES = ("total_heat", "ch_heat", "dhw_heat", "total_compressor")
NETTED = local(2026, 12, 1) + timedelta(minutes=50)


class DefrostPlant(Driver):
    """The plant's answers: the whole history with its November value, or
    its hours (``test_p88_month_fix._plant``)."""

    async def read_explicit(self, request):
        self.requests.append((request.path, dict(request.query)))
        series = BY_PATH[request.path]
        if series.key not in SERIES:
            return ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND)
        groups = _plant(series.key, self.clock(), netted_from=NETTED)
        if dict(request.query).get("sampleRate") != "all":
            groups = groups[1:2]
        return ReadResult(
            request,
            ReadState.SUCCESS,
            200,
            observation=SimpleNamespace(data=recording(*groups, unit="kWh")),
        )


async def _november(hass, wanted: str) -> tuple[float, dict[float, float]]:
    rows = (await _rows(hass, wanted))[wanted]
    sums = {row["start"]: row["sum"] for row in rows}
    end = local(2026, 12, 1).astimezone(UTC).timestamp()
    return sums[max(start for start in sums if start < end)], sums


async def test_the_month_correction_reaches_the_recorder_once(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
) -> None:
    clock = Clock(local(2026, 12, 1) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={OPTION_IMPORT: True})
    rec = await manager(hass, clock, [DefrostPlant(clock)], entry=entry)
    await rec.async_run("start")
    dhw = statistic_id(rec.digest, BY_KEY["dhw_heat"])
    heating = statistic_id(rec.digest, BY_KEY["ch_heat"])
    total = statistic_id(rec.digest, BY_KEY["total_heat"])
    for hour in range(1, 6):
        clock.now = (local(2026, 12, 1, hour) + timedelta(minutes=20)).astimezone(UTC)
        snapshot = rec.ledgers["dhw_heat"].to_dict() if hour == 2 else None
        await rec.async_run("hourly")
        assert not rec.runs[-1].get("import_failed_series")
        _, sums = await _november(hass, dhw)
        if hour == 1:
            # The last hour is final, the month value not yet: it waits.
            assert rec.ledgers["dhw_heat"].hours[str(LAST_HOUR)][4]
            assert max(sums) < LAST_HOUR
        if hour == 2:
            assert LAST_HOUR in sums
            # Home Assistant ends before the record of this run is saved.
            rec.ledgers["dhw_heat"] = Ledger(
                BY_KEY["dhw_heat"],
                {**snapshot, "stats": {}},  # type: ignore[dict-item]
            )
            rec._positions_checked.discard("dhw_heat")
    november, sums = await _november(hass, dhw)
    assert november == pytest.approx(119.0)
    before = max(start for start in sums if start < LAST_HOUR)
    assert sums[LAST_HOUR] - sums[before] == pytest.approx(0.0 - 9.72, abs=0.01)
    assert max(sums) > LAST_HOUR  # December goes on
    heat = (await _november(hass, heating))[0]
    whole = (await _november(hass, total))[0]
    assert heat == pytest.approx(1786.0)
    assert heat + november == pytest.approx(whole, abs=0.1)
    ledger = rec.ledgers["dhw_heat"]
    assert len(ledger.imp["fixes"]) == 1  # type: ignore[index]
    events = rec.diagnostics()["series"]["dhw_heat"]["events"]  # type: ignore[index]
    assert events["import_month_corrections"] == 1
    assert events["import_rows_unknown"] >= 1
    assert "-9.72" not in str(rec.diagnostics())
    rec.stop()


async def test_behind_an_icom_gateway_no_month_is_corrected(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    monkeypatch,
) -> None:
    """Behind an iCom gateway the month comes from samples of the mean, no
    value of the plant: nothing is corrected, nothing waits."""
    seen: list[bool] = []
    real = Ledger.plan

    def plan(self, *args, **kwargs):
        seen.append(kwargs.get("month_fix", True))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Ledger, "plan", plan)
    monkeypatch.setattr(
        "custom_components.bosch_buderus_heating.recordings.manager.icom_gateway",
        lambda _coordinator: True,
    )
    clock = Clock(datetime(2026, 12, 7, 9, 20, tzinfo=UTC))
    entry = MockConfigEntry(domain=DOMAIN, data={}, options={OPTION_IMPORT: True})
    rec = await manager(hass, clock, [DefrostPlant(clock)], entry=entry)
    await rec.async_run("start")
    assert seen and not any(seen)
    # Without its coordinator the plant is not known to be no iCom: no
    # correction either.
    monkeypatch.undo()
    monkeypatch.setattr(Ledger, "plan", plan)
    monkeypatch.setattr(rec, "coordinator", lambda: None)
    seen.clear()
    clock.now += timedelta(hours=1)
    await rec.async_run("hourly")
    assert seen and not any(seen)
    assert not any(
        ledger.imp and ledger.imp.get("fixes") for ledger in rec.ledgers.values()
    )
    rec.stop()


async def test_a_month_not_reported_yet_is_read_again(hass: HomeAssistant) -> None:
    """P77's reads of the month just ended also cover a month the plant has
    not reported yet, when its month before is confirmed."""
    clock = Clock(local(2026, 12, 2, 10))
    rec = await manager(hass, clock)
    ledger = Ledger(BY_KEY["dhw_heat"])
    ledger.months["2026-10-01"] = [100.0, 1.0, "local", 2, True]
    ledger.days["2026-11-05"] = [3.0, 24.0, "local", 2, True]
    rec.ledgers["dhw_heat"] = ledger
    assert rec._month_open(BY_KEY["dhw_heat"], date(2026, 12, 2))
    assert not rec._month_open(BY_KEY["dhw_heat"], date(2026, 12, 4))
    del ledger.months["2026-10-01"]
    assert not rec._month_open(BY_KEY["dhw_heat"], date(2026, 12, 2))
    rec.stop()
