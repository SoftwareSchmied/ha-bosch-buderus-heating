"""A reload of the entry: the next manager of a gateway goes on from the
state the previous one ended with.

The manager keeps its state (the slots it read and the import position of
the statistics) in a file and saves it ten seconds after a change. An entry
that unloads before that, while an earlier state is in the file already,
must not hand the next manager that earlier state: it would import again
from an older position than the rows already in the statistics. A removed
entry leaves no file behind. Every value is synthetic.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.recordings import manager as module
from custom_components.bosch_buderus_heating.recordings.ledger import Ledger
from custom_components.bosch_buderus_heating.recordings.manager import (
    OPTION_IMPORT,
    RecordingsManager,
    statistic_id,
    store_key,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.test_recordings_core import Z, local
from tests.test_recordings_manager import GW, Clock, Coordinator, Driver
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

START = local(2026, 11, 14, 10) + timedelta(minutes=20)
HEAT = BY_KEY["total_heat"]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The clock of the manager; its timers are left out (each test runs
    the reads itself)."""
    current = Clock(START)
    monkeypatch.setattr(
        module, "RecordingsManager", partial(RecordingsManager, now=current)
    )
    monkeypatch.setattr(RecordingsManager, "_schedule", lambda self: None)
    return current


@pytest.fixture
async def entry(hass: HomeAssistant) -> Any:
    """A loaded entry with the import switched on; at the end it counts as
    not loaded (its unload ran in the test)."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    created = MockConfigEntry(domain=DOMAIN, data={}, options={OPTION_IMPORT: True})
    created.add_to_hass(hass)
    created.mock_state(hass, ConfigEntryState.LOADED)
    yield created
    await created._async_process_on_unload(hass)
    created.mock_state(hass, ConfigEntryState.NOT_LOADED)


async def _start(
    hass: HomeAssistant, entry: MockConfigEntry, driver: Driver
) -> RecordingsManager:
    """A source attempt of the entry asks for the gateway's manager, as the
    recordings' sensors do (``manager_for``)."""
    coordinator = Coordinator(hass, entry, [driver], cloud_down=True)
    manager = module.manager_for(coordinator)  # type: ignore[arg-type]
    assert manager is not None
    manager._test_coordinator = coordinator  # type: ignore[attr-defined]
    await hass.async_block_till_done(wait_background_tasks=True)
    assert manager.loaded
    return manager


async def _unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """What Home Assistant runs when the entry unloads (reload, disable)."""
    await entry._async_process_on_unload(hass)
    await hass.async_block_till_done()


async def _saved_later(manager: RecordingsManager) -> None:
    """The delayed save of a run comes due (ten seconds after it)."""
    store: Any = manager._store
    if store is not None and store._data is not None:
        await store._async_callback_delayed_write()


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value))


def _imports(manager: RecordingsManager) -> dict[str, Any]:
    return _plain({key: ledger.imp for key, ledger in manager.ledgers.items()})


async def _rows(
    hass: HomeAssistant, manager: RecordingsManager
) -> list[dict[str, Any]]:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import (
        statistics_during_period,
    )

    from tests.ha_recorder_helpers import async_wait_recording_done

    wanted = statistic_id(manager.digest, HEAT)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2026, 1, 1, tzinfo=UTC),
        None,
        {wanted},
        "hour",
        None,
        {"sum"},
    )
    return list(found.get(wanted, []))


def _falls(rows: list[dict[str, Any]]) -> list[str]:
    found = []
    for before, row in itertools.pairwise(rows):
        if row["sum"] < before["sum"] - 1e-9:
            begins = datetime.fromtimestamp(row["start"], UTC).astimezone(Z)
            found.append(f"{begins}: {row['sum'] - before['sum']}")
    return found


async def test_a_reload_goes_on_from_the_state_the_manager_ended_with(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
) -> None:
    """The first run's state is in the file; the next run imports more and
    the entry reloads before its save is due. The next manager has the
    import position of the second run."""
    driver = Driver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    saved = _imports(first)
    await _saved_later(first)
    clock.now += timedelta(hours=1)
    await first.async_run("hourly")
    ended = _imports(first)
    assert ended != saved  # the second run imported more

    await _unload(hass, entry)
    second = await _start(hass, entry, driver)

    assert second is not first
    assert _imports(second) == ended


class HeldDriver(Driver):
    """A local source whose answer waits while ``held``."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.held = False
        self.waiting = asyncio.Event()
        self._release = asyncio.Event()

    async def read_explicit(self, request):
        if self.held:
            self.waiting.set()
            await self._release.wait()
        return await super().read_explicit(request)


async def test_a_run_the_unload_ends_hands_its_state_to_the_next_manager(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
) -> None:
    """The hourly run waits for the local access when the entry unloads:
    the run ends with the unload, and the next manager starts from what
    the first one had."""
    driver = HeldDriver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    clock.now += timedelta(hours=1)
    driver.held = True
    first._background("hourly")
    await asyncio.wait_for(driver.waiting.wait(), 5)
    assert first.running

    await _unload(hass, entry)

    ended = _imports(first)
    assert ended  # the start run imported
    driver.held = False
    second = await _start(hass, entry, driver)
    assert _imports(second) == ended


async def test_a_removed_entry_leaves_no_file_of_its_recordings(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    clock: Clock,
) -> None:
    """The entry unloads right after a run and is removed: its file is
    deleted and no save of the stopped manager writes it again."""
    first = await _start(hass, entry, Driver(clock))
    await first.async_run("start")
    stored = store_key(entry.entry_id, first.digest)

    await _unload(hass, entry)
    await module.async_remove_recordings_store(hass, entry.entry_id, GW)
    assert stored not in hass_storage
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done()

    assert stored not in hass_storage


async def test_a_run_the_removal_ends_writes_no_file_afterwards(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The entry unloads while a run works out the entities' values (its
    last step) and is removed: the end of that run saves nothing, so the
    removed entry's file stays deleted."""
    first = await _start(hass, entry, Driver(clock))
    await first.async_run("start")
    waiting = asyncio.Event()
    held = asyncio.Event()
    count = RecordingsManager._count

    async def held_count(self: RecordingsManager, now: datetime, zone: Any) -> None:
        waiting.set()
        await held.wait()
        await count(self, now, zone)

    monkeypatch.setattr(RecordingsManager, "_count", held_count)
    clock.now += timedelta(hours=1)
    first._background("hourly")
    await asyncio.wait_for(waiting.wait(), 5)
    stored = store_key(entry.entry_id, first.digest)

    await _unload(hass, entry)
    await module.async_remove_recordings_store(hass, entry.entry_id, GW)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
    await hass.async_block_till_done()

    assert not first.running
    assert stored not in hass_storage


async def _days_pass(manager: RecordingsManager, clock: Clock, runs: int) -> None:
    """Two days pass between hourly runs, ``runs`` times."""
    for _ in range(runs):
        clock.now += timedelta(hours=49)
        await manager.async_run("hourly")


async def test_the_imported_sum_does_not_fall_after_a_reload(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
) -> None:
    """The file holds the import position of the first run; a week of
    hourly runs imports on, and the entry reloads before the last save is
    due. The next run must not write the week again from the old position
    on top of the rows already there (the hours of that week are no longer
    in the plant's hourly answer, only its days)."""
    driver = Driver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    await _saved_later(first)
    await _days_pass(first, clock, 3)
    assert not _falls(await _rows(hass, first))

    await _unload(hass, entry)
    second = await _start(hass, entry, driver)
    clock.now += timedelta(hours=1)
    await second.async_run("hourly")

    assert not _falls(await _rows(hass, second))


@pytest.mark.parametrize("clears", [True, False], ids=["clear_range", "write_over"])
async def test_a_file_behind_the_imported_rows_does_not_make_the_sum_fall(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    clears: bool,
) -> None:
    """Home Assistant ended without its final save (a power cut): the file
    holds the import position of the first run, the statistics the rows of
    the week after. The next start goes on without a falling sum, whether
    the recorder clears a range of rows or not (``write_over``: rows are
    written over or made neutral)."""
    from homeassistant.components.recorder import get_instance

    if not clears:
        monkeypatch.setattr(module, "clears_ranges", lambda instance: False)
    # Before Home Assistant 2026.11 the recorder clears no range at all.
    clears = module.clears_ranges(get_instance(hass))
    driver = Driver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    await _saved_later(first)
    await _days_pass(first, clock, 3)
    imported = await _rows(hass, first)
    assert not _falls(imported)
    first.stop()  # ended without saving

    second = await _start(hass, entry, driver)
    assert second is not first
    clock.now += timedelta(hours=1)
    await second.async_run("hourly")

    rows = await _rows(hass, second)
    assert not _falls(rows)
    # Nothing imported before is lost: the rows go on to the last hour.
    assert rows[-1]["start"] >= imported[-1]["start"]
    events = second.diagnostics()["series"]["total_heat"]["events"]  # type: ignore[index]
    assert events["import_rows_unknown"] > 0
    # The day whose hours the plant's answer no longer has is one row at the
    # first hour the import did not know; the later rows of that day were
    # cleared, or where the recorder cannot clear a range, made neutral.
    rest = local(2026, 11, 14, 10).timestamp()
    by_start = {row["start"]: row["sum"] for row in rows}
    later = local(2026, 11, 14, 11).timestamp()
    if clears:
        assert later not in by_start
    else:
        assert by_start[later] == by_start[rest]


async def test_the_rows_are_compared_with_the_recorder_once_per_start(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The comparison of the import position with the recorder's rows is
    one read per statistic after a start, not one per run."""
    driver = Driver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    await _unload(hass, entry)
    asked: list[str] = []
    original = module._rows_from

    def counted(hass_: HomeAssistant, wanted: str, start: int) -> list[int]:
        asked.append(wanted)
        return original(hass_, wanted, start)

    monkeypatch.setattr(module, "_rows_from", counted)
    second = await _start(hass, entry, driver)
    for _ in range(3):
        clock.now += timedelta(hours=1)
        await second.async_run("hourly")

    importing = [key for key, ledger in second.ledgers.items() if ledger.importing]
    assert importing
    assert sorted(asked) == sorted(
        statistic_id(second.digest, BY_KEY[key]) for key in importing
    )


async def test_an_unload_before_the_file_was_read_keeps_the_file(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    entry: MockConfigEntry,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The entry unloads while its manager still reads the file: the file
    stays as it was (no empty state saved over it)."""
    driver = Driver(clock)
    first = await _start(hass, entry, driver)
    await first.async_run("start")
    await _unload(hass, entry)
    stored = store_key(entry.entry_id, first.digest)
    before = _plain(hass_storage[stored]["data"])
    assert before["series"]

    loading = asyncio.Event()
    held = asyncio.Event()
    load = Store.async_load

    async def held_load(self: Store[Any]) -> Any:
        if "recordings" in self.key:
            loading.set()
            await held.wait()
        return await load(self)

    monkeypatch.setattr(Store, "async_load", held_load)
    coordinator = Coordinator(hass, entry, [driver], cloud_down=True)
    second = module.manager_for(coordinator)  # type: ignore[arg-type]
    assert second is not None
    await asyncio.wait_for(loading.wait(), 5)  # the start reads the file
    assert second._store is not None
    assert not second.loaded

    await _unload(hass, entry)
    held.set()
    await hass.async_block_till_done()

    assert _plain(hass_storage[stored]["data"]) == before


def _ledger_importing(next_start: int, stale: list[int]) -> Ledger:
    ledger = Ledger(HEAT)
    ledger.imp = {
        "next": next_start,
        "sum": 10.0,
        "day": None,
        "parts": [0.0, 0.0, 0.0, 0.0],
        "rows": [],
        "base": [0.0, None, 0.0, 0.0, 0.0, 0.0],
        "stale": stale,
    }
    return ledger


def test_rows_from_the_position_on_that_the_import_does_not_know() -> None:
    """Rows before the position and the stale ones it keeps are known; the
    row at the position and later ones are not."""
    hour = 3600
    position = 1794474000
    ledger = _ledger_importing(position, [position + 2 * hour])
    found = ledger.unknown_rows(
        [position + hour, position - hour, position, position + 2 * hour]
    )
    assert found == [position, position + hour]
    assert Ledger(HEAT).unknown_rows([position]) == []


def test_rows_kept_as_stale_join_the_known_ones() -> None:
    hour = 3600
    position = 1794474000
    ledger = _ledger_importing(position, [position + 5 * hour])
    ledger.keep_stale([position + hour, position])
    assert ledger.imp is not None
    assert ledger.imp["stale"] == [position, position + hour, position + 5 * hour]
    Ledger(HEAT).keep_stale([position])  # without an import: nothing to keep
