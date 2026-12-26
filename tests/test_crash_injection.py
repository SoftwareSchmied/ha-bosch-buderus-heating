"""Self-tests of the crash-injection frame (tests/helpers/crash_injection.py;
package OA-T1c, frame of OA-M-22)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from tests.helpers.crash_injection import (
    ATOMIC_WRITERS,
    CrashInjection,
    crash_points,
    disk,
)

KEYS = ("bosch_buderus_heating.synthetic_a", "bosch_buderus_heating.synthetic_b")


async def _scenario(hass: HomeAssistant) -> None:
    """Two stores written, the first written again, the second removed."""
    first: Store[dict[str, Any]] = Store(hass, 1, KEYS[0])
    second: Store[dict[str, Any]] = Store(hass, 1, KEYS[1])
    await first.async_save({"step": 1})
    await second.async_save({"step": 2})
    await first.async_save({"step": 3})
    await second.async_remove()


async def test_the_frame_records_every_write_in_order(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """OA-T1c-S16: without a crash every write and the removal reach the
    disk, in the order of the scenario."""
    with CrashInjection().active() as run:
        await _scenario(hass)
    assert run.keys() == [KEYS[0], KEYS[1], KEYS[0], KEYS[1]]
    assert [item.removal for item in run.writes] == [False, False, False, True]
    assert run.keys(reached=False) == []
    assert hass_storage[KEYS[0]]["data"] == {"step": 3}
    assert KEYS[1] not in hass_storage
    assert crash_points(run) == [0, 1, 2, 3]
    assert not run.crashed


@pytest.mark.parametrize("crash_at", [0, 1, 2, 3])
async def test_a_stop_leaves_exactly_the_writes_before_it(
    hass: HomeAssistant, hass_storage: dict[str, Any], crash_at: int
) -> None:
    """OA-T1c-S17: a stop before write n leaves the files of the writes
    before n on the disk and none of the writes from n on."""
    with CrashInjection(crash_at).active() as run:
        await _scenario(hass)
    files = disk(hass_storage)
    expected = {
        0: {},
        1: {KEYS[0]: {"step": 1}},
        2: {KEYS[0]: {"step": 1}, KEYS[1]: {"step": 2}},
        3: {KEYS[0]: {"step": 3}, KEYS[1]: {"step": 2}},
    }[crash_at]
    assert {key: files[key]["data"] for key in KEYS if key in files} == expected
    assert run.crashed
    assert len(run.keys(reached=True)) == crash_at


async def test_the_frame_restores_the_store(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """OA-T1c-S18: after the scenario (also after a crash) Store writes as
    before; a run with a crash gives no crash points."""
    write, remove = Store._async_write_data, Store.async_remove
    with CrashInjection(0).active() as run:
        await _scenario(hass)
    assert (Store._async_write_data, Store.async_remove) == (write, remove)
    with pytest.raises(ValueError):
        crash_points(run)
    store: Store[dict[str, Any]] = Store(hass, 1, KEYS[0])
    await store.async_save({"step": 4})
    assert hass_storage[KEYS[0]]["data"] == {"step": 4}


def test_the_frame_also_stops_the_atomic_file_writers(tmp_path: Path) -> None:
    """OA-T1c-S27 (RV-OA-T1c K2): the three modules that write their files
    with write_utf8_file_atomic (local budget, enrollment journal, stored
    schedules) are recorded in the same order as the stores; from the crash
    on their files do not reach the folder; afterwards they write again."""
    real = [module.write_utf8_file_atomic for module in ATOMIC_WRITERS]
    names = [f"{index}.json" for index in range(len(ATOMIC_WRITERS))]
    with CrashInjection(1).active() as run:
        for module, name in zip(ATOMIC_WRITERS, names, strict=True):
            module.write_utf8_file_atomic(str(tmp_path / name), b"{}", True, mode="wb")
    assert run.keys() == [f"file:{name}" for name in names]
    assert run.keys(reached=True) == [f"file:{names[0]}"]
    assert sorted(path.name for path in tmp_path.iterdir()) == [names[0]]
    assert [module.write_utf8_file_atomic for module in ATOMIC_WRITERS] == real
