"""U-07: a polling cycle lets a waiting write go first between two requests.

The polling cycle and every write of a gateway share one lock. A cycle reads
its batches one request after the other; with a read limit of 60 s a cycle
may hold the lock for minutes on a slow cloud. Between two requests (before
each batch, each single read and each repeated attempt) the cycle therefore
hands the lock to the writes waiting for it and goes on reading once they are
done. A write waits for at most the one request that is running.

Readings a write publishes in between are taken into the cycle's result; a
reading the cycle requested before such a write is never published over it.
Pure asyncio, no Home Assistant imports.
"""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
)
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from .pointt.transport import (
    BetweenAttemptsToken,
    reset_between_attempts,
    set_between_attempts,
)


@dataclass(slots=True)
class CycleWrites:
    """What the writes did while one polling cycle gave way to them."""

    # Number of times the cycle gave way to writes.
    turns: int = 0
    # Seconds the cycle waited for writes; not counted against its budget.
    seconds: float = 0.0
    # Path -> (turn, the write's reading, the write's resource or None).
    written: dict[str, tuple[int, Any, Any]] = field(default_factory=dict)
    # Path -> the turn in which the cycle requested it.
    requested: dict[str, int] = field(default_factory=dict)
    # Reads a write asked for (read soon after it) while the cycle ran.
    urgent: set[str] = field(default_factory=set)

    def requesting(self, paths: Iterable[str]) -> None:
        """The cycle requests these paths now."""
        for path in paths:
            self.requested[path] = self.turns

    def keep(self, snapshots: dict[str, Any], resources: dict[str, Any]) -> None:
        """Put back what a write published after the cycle requested the path:
        the cycle's own reading of it may be older than the write."""
        for path, (turn, snapshot, resource) in self.written.items():
            if turn > self.requested.get(path, turn):
                snapshots[path] = snapshot
                if resource is not None:
                    resources[path] = resource


class PollYield:
    """The shared lock of the polling cycle and the writes of one gateway."""

    def __init__(self, lock: asyncio.Lock) -> None:
        self._lock = lock
        # Writes waiting for the lock.
        self.writes_waiting = 0
        self._task: asyncio.Task[Any] | None = None
        self._held = False
        self._open = False
        self._attempts: BetweenAttemptsToken | None = None

    @asynccontextmanager
    async def cycle(self) -> AsyncIterator[None]:
        """Hold the lock for one polling cycle (or discovery)."""
        await self._lock.acquire()
        self._task = asyncio.current_task()
        self._held = True
        try:
            yield
        finally:
            self.close_reading()
            self._task = None
            if self._held:
                self._held = False
                self._lock.release()

    async def acquire_for_write(self, seconds: float) -> None:
        """Wait at most ``seconds`` for the lock as a write; the caller
        releases it. ``TimeoutError`` when it did not come."""
        self.writes_waiting += 1
        try:
            async with asyncio.timeout(seconds):
                await self._lock.acquire()
        finally:
            self.writes_waiting -= 1

    def release_write(self) -> None:
        """Give back the lock taken with ``acquire_for_write``."""
        self._lock.release()

    def open_reading(self, give_way: Callable[[], Awaitable[None]]) -> None:
        """From now on the requests of the running cycle may give way to
        writes; ``give_way`` also runs before each repeated attempt of a
        request. Closed by ``close_reading`` or at the end of the cycle."""
        self.close_reading()
        self._attempts = set_between_attempts(give_way)
        self._open = True

    def close_reading(self) -> None:
        """The cycle no longer gives way (its results are being applied)."""
        self._open = False
        attempts, self._attempts = self._attempts, None
        if attempts is not None:
            reset_between_attempts(attempts)

    def may_give_way(self) -> bool:
        """Whether the running cycle can let a waiting write go first now."""
        return (
            self._open
            and self._held
            and self.writes_waiting > 0
            and self._task is not None
            and asyncio.current_task() is self._task
        )

    async def give_way(self) -> bool:
        """Let the waiting writes go first; True when the cycle gave way.

        The lock is handed on and taken again behind the writes that wait.
        Cancelled while waiting for it again, the cycle no longer holds it
        and does not release it at its end.
        """
        if not self.may_give_way():
            return False
        self._held = False
        self._lock.release()
        await self._lock.acquire()
        self._held = True
        return True


def changed_paths(before: Mapping[str, Any], after: Mapping[str, Any]) -> Iterator[str]:
    """The paths whose reading object is another one now."""
    for path, value in after.items():
        if before.get(path) is not value:
            yield path
