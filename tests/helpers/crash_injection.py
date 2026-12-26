"""Frame of the crash injection (OA-M-22, INV-41; package OA-T1c).

Home Assistant writes every stored file through ``Store``: the entries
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

Only the class attributes of ``Store`` are wrapped (over the patch of
``hass_storage`` too); nothing reaches a real disk.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from homeassistant.helpers.storage import Store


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

        Store._async_write_data = _write  # type: ignore[method-assign]
        Store.async_remove = _remove  # type: ignore[method-assign]
        try:
            yield self
        finally:
            Store._async_write_data = write  # type: ignore[method-assign]
            Store.async_remove = remove  # type: ignore[method-assign]


def crash_points(run: CrashInjection) -> list[int]:
    """Every point of a recorded run without a crash: before each write."""
    if run.crash_at is not None:
        raise ValueError("the points come from a run without a crash")
    return list(range(len(run.writes)))


def disk(hass_storage: dict[str, Any]) -> dict[str, Any]:
    """A copy of what is on the disk now (the start after the stop reads it)."""
    return copy.deepcopy(hass_storage)
