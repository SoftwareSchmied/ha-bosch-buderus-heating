"""Stateful chaos runs over the import of the plant's recordings.

A Hypothesis state machine drives the real recordings manager of one gateway
(hourly values of a local access, Home Assistant's recorder) through random
sequences of hours and days passing, its runs (at the start, hourly, the
confirming one), a local access that does not answer, days without data
(gaps), the delayed saves of the manager's file coming due and reloads of
the entry (Home Assistant's unload, then the manager a loaded entry gets),
which load what the manager stored. The cloud is not available: the runs
read the local access only. After every run it checks the statistics of the
produced heat in the recorder:

- every row has a start of its own (nothing imported twice);
- the sum never falls;
- a row that starts on a day without data adds nothing (no value made up
  for a gap);
- the sum never exceeds what the plant recorded;
- two days after the last step, with an answering access, the hours are
  imported;
- a run logs no warning (a failed read or import).

``BBH_CHAOS_EXAMPLES`` limits the examples of the profile "chaos".
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, date, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
from custom_components.bosch_buderus_heating.recordings import manager as module
from custom_components.bosch_buderus_heating.recordings.manager import (
    OPTION_IMPORT,
    RecordingsManager,
    statistic_id,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY, BY_PATH
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.chaos_coordinator import LogWatch, LoopBridge, run_machine
from tests.test_recordings_core import Z, days, hours, local, recording
from tests.test_recordings_manager import PLANT, Clock, Coordinator, Driver
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.chaos

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
START = local(2026, 11, 14, 10) + timedelta(minutes=20)
FIRST_DAY = date(2026, 11, 1)
HEAT = BY_KEY["total_heat"]
RECORDINGS = "custom_components.bosch_buderus_heating.recordings"


@pytest.fixture
def runs_by_the_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    """The manager's timers are left out: the machine starts every run (the
    timers follow the wall clock, the machine its own clock)."""
    monkeypatch.setattr(RecordingsManager, "_schedule", lambda self: None)


class Warnings(logging.Handler):
    """Warnings of the recordings while a run goes on."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(f"{record.name}: {record.getMessage()}")


class PlantDriver(Driver):
    """The local access: every hour the plant's value, nothing (c = 0) on a
    day without data."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.gap_days: set[date] = set()

    def sample(self, key: str, hour: datetime, mean: bool) -> tuple[float, int]:
        if hour.astimezone(Z).date() in self.gap_days:
            return 0.0, 0
        return PLANT[key], 60 if mean else 1

    async def read_explicit(self, request):
        series = BY_PATH[request.path]
        if not self.reachable or series.key not in PLANT:
            return await super().read_explicit(request)
        self.requests.append((request.path, dict(request.query)))
        now = self.clock().astimezone(Z)
        current = now.replace(minute=0, second=0, microsecond=0)
        query = dict(request.query)
        groups = []
        if query["sampleRate"] == "all":
            day_rows = []
            day = FIRST_DAY
            while day <= now.date():
                samples = [
                    self.sample(series.key, moment, series.mean)
                    for moment in _hours_of(day)
                    if moment <= current
                ]
                day_rows.append(
                    (sum(y for y, _ in samples), sum(c for _, c in samples))
                )
                day += timedelta(days=1)
            groups.append(days(FIRST_DAY, day_rows))
            start = datetime.combine(
                now.date() - timedelta(days=5), datetime.min.time(), Z
            )
        else:
            start = datetime.combine(
                date.fromisoformat(query["startDate"]), datetime.min.time(), Z
            )
        elapsed = int((current - start).total_seconds() // 3600) + 1
        groups.append(
            hours(
                start,
                [
                    self.sample(series.key, start + timedelta(hours=index), series.mean)
                    for index in range(elapsed)
                ],
                end=current,
            )
        )
        unit = "C" if series.mean else "kWh"
        return ReadResult(
            request,
            ReadState.SUCCESS,
            200,
            observation=SimpleNamespace(data=recording(*groups, unit=unit)),
        )


def _hours_of(day: date) -> list[datetime]:
    first = datetime.combine(day, datetime.min.time(), Z)
    return [
        (first.astimezone(UTC) + timedelta(hours=index)).astimezone(Z)
        for index in range(25)
        if (first.astimezone(UTC) + timedelta(hours=index)).astimezone(Z).date() == day
    ]


class Statistics(RuleBasedStateMachine):
    """The recordings of one gateway imported into the recorder."""

    hass: Any = None
    count = 0

    def __init__(self) -> None:
        super().__init__()
        Statistics.count += 1
        self.gateway = f"gateway-statistics-{Statistics.count}"
        self.bridge = LoopBridge(self.hass)
        self.clock = Clock(START)
        self.driver = PlantDriver(self.clock)
        self.watch = LogWatch()
        self.entry = MockConfigEntry(
            domain=DOMAIN, data={}, options={OPTION_IMPORT: True}
        )
        self.manager: RecordingsManager | None = None
        # The files of every manager of this machine (the earlier ones too).
        self.stores: list[Any] = []
        self.bridge.run(self._start)

    async def _start(self) -> None:
        """The loaded entry's source attempt gets the gateway's manager
        (``manager_for``), on the clock of the machine; the entry's unload
        closes it. The cloud is not available."""
        if self.entry.entry_id not in {
            entry.entry_id for entry in self.hass.config_entries.async_entries(DOMAIN)
        }:
            self.entry.add_to_hass(self.hass)
        self.entry.mock_state(self.hass, ConfigEntryState.LOADED)
        coordinator = Coordinator(self.hass, self.entry, [self.driver], cloud_down=True)
        coordinator.gateway = SimpleNamespace(gateway_id=self.gateway)
        with patch.object(
            module, "RecordingsManager", partial(RecordingsManager, now=self.clock)
        ):
            manager = module.manager_for(coordinator)  # type: ignore[arg-type]
        assert manager is not None
        manager._test_coordinator = coordinator  # type: ignore[attr-defined]
        await self.hass.async_block_till_done(wait_background_tasks=True)
        assert manager.loaded
        self.stores.append(manager._store)
        self.manager = manager

    async def _unload(self) -> None:
        """What Home Assistant runs when the entry unloads."""
        await self.entry._async_process_on_unload(self.hass)
        await self.hass.async_block_till_done()

    async def _rows(self) -> list[dict[str, Any]]:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
        )

        from tests.ha_recorder_helpers import async_wait_recording_done

        assert self.manager is not None
        wanted = statistic_id(self.manager.digest, HEAT)
        await self.hass.async_block_till_done()
        await async_wait_recording_done(self.hass)
        found = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            datetime(2026, 1, 1, tzinfo=UTC),
            None,
            {wanted},
            "hour",
            None,
            {"sum", "state"},
        )
        return list(found.get(wanted, []))

    def _recorded(self, until: datetime) -> float:
        """What the plant recorded from the first day up to ``until``."""
        total, day = 0.0, FIRST_DAY
        while day <= until.astimezone(Z).date():
            total += sum(
                self.driver.sample("total_heat", moment, False)[0]
                for moment in _hours_of(day)
                if moment < until
            )
            day += timedelta(days=1)
        return total

    def _check(self, rows: list[dict[str, Any]]) -> None:
        starts = [row["start"] for row in rows]
        assert len(starts) == len(set(starts)), "A row was imported twice"
        assert starts == sorted(starts)
        previous: float | None = None
        for row in rows:
            begins = datetime.fromtimestamp(row["start"], UTC).astimezone(Z)
            if previous is not None:
                added = row["sum"] - previous
                assert added >= -1e-9, f"The sum fell at {begins}: {added}"
                if begins.date() in self.driver.gap_days:
                    assert abs(added) < 1e-9, f"A day without data adds {added}"
            previous = row["sum"]
        if rows:
            first = rows[0]["sum"]
            # The first row holds its own period; the rest adds no more than
            # the plant recorded since.
            last = datetime.fromtimestamp(rows[-1]["start"], UTC) + timedelta(hours=1)
            begun = datetime.fromtimestamp(rows[0]["start"], UTC)
            assert rows[-1]["sum"] - first <= (
                self._recorded(last) - self._recorded(begun) + 1e-6
            )

    # ------------------------------------------------------------- rules
    @rule(hours_=st.sampled_from((1, 2, 5, 24, 49)))
    def time_passes(self, hours_: int) -> None:
        self.clock.now += timedelta(hours=hours_)

    @precondition(lambda self: self.manager is not None)
    @rule(reason=st.sampled_from(("start", "hourly", "confirm")))
    def run(self, reason: str) -> None:
        self._run(reason)

    def _run(self, reason: str) -> None:
        async def run() -> list[dict[str, Any]]:
            assert self.manager is not None
            await self.manager.async_run(reason)
            return await self._rows()

        warnings = Warnings()
        logging.getLogger(RECORDINGS).addHandler(warnings)
        try:
            with self.watch.watching():
                rows = self.bridge.run(run)
        finally:
            logging.getLogger(RECORDINGS).removeHandler(warnings)
        assert not self.watch.records, self.watch.lines()
        assert not warnings.records, warnings.records
        self._check(rows)

    @rule(reachable=st.booleans())
    def local_access(self, reachable: bool) -> None:
        self.driver.reachable = reachable

    @rule(ahead=st.integers(0, 4))
    def a_day_without_data(self, ahead: int) -> None:
        """A coming day (today included) the plant records nothing on."""
        today = self.clock().astimezone(Z).date()
        if ahead == 0 and self.clock().astimezone(Z).hour > 0:
            return  # today has data already
        self.driver.gap_days.add(today + timedelta(days=ahead))

    @precondition(lambda self: self.manager is not None)
    @rule()
    def restart(self) -> None:
        """The entry reloads (its options changed, for example)."""

        async def run() -> None:
            await self._unload()
            await self._start()

        self.bridge.run(run)

    @rule()
    def saves_come_due(self) -> None:
        """Ten seconds pass: every delayed save still due is written, of
        the running manager and of the ones before a reload."""

        async def run() -> None:
            for store in self.stores:
                if store is not None and store._data is not None:
                    await store._async_callback_delayed_write()
            await self.hass.async_block_till_done()

        self.bridge.run(run)

    def teardown(self) -> None:
        # Two days later with an answering access: the hours are imported.
        self.driver.reachable = True
        self.clock.now += timedelta(hours=49)
        if self.manager is not None:
            self._run("hourly")
            rows = self.bridge.run(self._rows)
            assert rows, "Nothing was imported"

        async def remove() -> None:
            await self._unload()
            self.entry.mock_state(self.hass, ConfigEntryState.NOT_LOADED)
            await self.hass.config_entries.async_remove(self.entry.entry_id)
            await self.hass.async_block_till_done()

        self.bridge.run(remove)


def _settings() -> settings:
    if CHAOS:
        return settings(
            settings.default,
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "1000")),
            stateful_step_count=60,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=6,
        stateful_step_count=12,
        suppress_health_check=(HealthCheck.too_slow,),
    )


async def test_a_day_without_data_adds_nothing_to_the_imported_sum(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass,
    runs_by_the_machine,
) -> None:
    """The fixed case of the state machine: tomorrow the plant records
    nothing; four days later the import went past that day, and nothing it
    wrote for that day adds energy."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    Statistics.hass = hass

    def scenario() -> None:
        machine = Statistics()
        try:
            machine.run("start")
            gap = machine.clock().astimezone(Z).date() + timedelta(days=1)
            machine.a_day_without_data(1)
            machine.time_passes(49)
            machine.time_passes(49)
            machine.run("hourly")
            rows = machine.bridge.run(machine._rows)
            # The import went past that day; its rows (if any) added nothing
            # (checked by the run).
            assert any(
                datetime.fromtimestamp(row["start"], UTC).astimezone(Z).date() > gap
                for row in rows
            )
        finally:
            machine.teardown()

    try:
        await run_machine(hass, scenario)
    finally:
        Statistics.hass = None


async def test_the_imported_statistics_stay_consistent_through_random_sequences(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass,
    runs_by_the_machine,
) -> None:
    await hass.config.async_update(time_zone="Europe/Berlin")
    Statistics.hass = hass
    try:
        await run_machine(
            hass, lambda: run_state_machine_as_test(Statistics, settings=_settings())
        )
    finally:
        Statistics.hass = None
