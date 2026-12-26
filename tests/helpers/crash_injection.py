"""Frame of the crash injection (OA-M-22, INV-41; package OA-T1c).

Home Assistant writes most stored files through ``Store``: the entries
(``core.config_entries``), the registries and the stores of the
integration (the request gate's store with the access epochs, the fault
store, the schedules). A stop between two of these writes leaves the files
before it on the disk and none after it. ``CrashInjection`` records the
writes and removals of a scenario in their order and, from the write
``crash_at`` on (counted from 0), lets none reach the disk: the test's
storage (``hass_storage``) then holds exactly what a stop at that point
leaves. ``crash_points`` lists the points of a recorded run, so a test runs
the scenario once without a crash and then once per point; the start with
the files of each point is the test's part (the package of OA-M-22 checks
there: the entry loads, the cleanup leaves no access state without its
access, a second start changes nothing).

Not every file goes through ``Store``: the pauses of the local budget
(local_budget), the enrollment journal (local_enrollment) and the stored
schedules (local_polling.storage) are written with
``write_utf8_file_atomic`` into the configuration folder of the test
(RV-OA-T1c K2). The frame wraps that function in these three modules too:
such a write is recorded as ``file:<name>`` and from the crash on does not
happen. Their files are not in ``hass_storage`` but in the folder (the
start reads them from there); the writer's own read-back then finds the
file unconfirmed and raises, where a real stop would have ended the
process.

Only the class attributes of ``Store`` and the module attributes of those
three writers are wrapped (over the patch of ``hass_storage`` too); a
``Store`` reaches no real disk, the three writers only the test folder.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from homeassistant.helpers.storage import Store

from custom_components.bosch_buderus_heating import local_budget, local_enrollment
from custom_components.bosch_buderus_heating.local_polling import storage

# The modules that write with write_utf8_file_atomic instead of Store.
ATOMIC_WRITERS: tuple[ModuleType, ...] = (local_budget, local_enrollment, storage)


@dataclass(frozen=True)
class Write:
    """One write or removal of a stored file, in the order of the run."""

    key: str
    removal: bool = False
    reached_disk: bool = True


@dataclass
class CrashInjection:
    """The writes of a scenario; none from ``crash_at`` on reaches the disk."""

    crash_at: int | None = None
    writes: list[Write] = field(default_factory=list)

    @property
    def crashed(self) -> bool:
        return self.crash_at is not None and len(self.writes) > self.crash_at

    def _allowed(self) -> bool:
        return self.crash_at is None or len(self.writes) < self.crash_at

    def keys(self, *, reached: bool | None = None) -> list[str]:
        return [
            item.key
            for item in self.writes
            if reached is None or item.reached_disk is reached
        ]

    @contextmanager
    def active(self) -> Iterator[CrashInjection]:
        """Wrap the writes and removals of every Store for the scenario."""
        frame = self
        write, remove = Store._async_write_data, Store.async_remove

        async def _write(store: Store, data: dict) -> None:
            allowed = frame._allowed()
            frame.writes.append(Write(store.key, reached_disk=allowed))
            if allowed:
                await write(store, data)

        async def _remove(store: Store) -> None:
            allowed = frame._allowed()
            frame.writes.append(Write(store.key, removal=True, reached_disk=allowed))
            if allowed:
                await remove(store)
            else:
                # The removal does not happen; the data in memory goes all
                # the same (the process stops).
                store._data = None

        def _atomic(real: Callable[..., None]) -> Callable[..., None]:
            def written(filename: str, *args: Any, **kwargs: Any) -> None:
                allowed = frame._allowed()
                frame.writes.append(
                    Write(f"file:{Path(filename).name}", reached_disk=allowed)
                )
                if allowed:
                    real(filename, *args, **kwargs)

            return written

        atomic = {
            module: module.write_utf8_file_atomic  # type: ignore[attr-defined]
            for module in ATOMIC_WRITERS
        }
        Store._async_write_data = _write  # type: ignore[method-assign]
        Store.async_remove = _remove  # type: ignore[method-assign]
        for module, real in atomic.items():
            module.write_utf8_file_atomic = _atomic(real)  # type: ignore[attr-defined]
        try:
            yield self
        finally:
            Store._async_write_data = write  # type: ignore[method-assign]
            Store.async_remove = remove  # type: ignore[method-assign]
            for module, real in atomic.items():
                module.write_utf8_file_atomic = real  # type: ignore[attr-defined]


def crash_points(run: CrashInjection) -> list[int]:
    """Every point of a recorded run without a crash: before each write."""
    if run.crash_at is not None:
        raise ValueError("the points come from a run without a crash")
    return list(range(len(run.writes)))


def disk(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """A copy of what is on the disk now (the start after the stop reads it)."""
    return copy.deepcopy(hass_storage)
