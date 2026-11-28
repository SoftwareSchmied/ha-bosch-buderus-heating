"""Guard and stop coordinator updates independently of their device data model."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Protocol

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from .pointt.exceptions import SourceStopped

_LOGGER = logging.getLogger(__name__)


class ManagedSource(Protocol):
    """The lifecycle operations needed by a managed coordinator."""

    def current(self) -> bool: ...

    def authentication_failed(self) -> None: ...


class UpdateOwner(Protocol):
    """The coordinator whose updates run here."""

    last_update_success: bool


class SourceUpdates:
    """Track active polls and reject results from a stopped source attempt."""

    def __init__(self, source: ManagedSource, owner: UpdateOwner) -> None:
        self.source = source
        self._owner = owner
        self._active: set[asyncio.Task[Any]] = set()

    def _stopped(self) -> UpdateFailed:
        """The source stopped or was replaced while the update ran (an unload,
        a reload, a new start): no failure of the device. Home Assistant logs
        a failed update as an error only while the coordinator still counts
        as successful, so it is marked here; the stop of the source shows the
        entities as unavailable."""
        self._owner.last_update_success = False
        _LOGGER.debug("An update ended without a result: its source stopped")
        return UpdateFailed("Source is unavailable")

    async def run[T](self, update: Callable[[], Awaitable[T]]) -> T:
        if not self.source.current():
            raise self._stopped()
        task = asyncio.current_task()
        assert task is not None
        self._active.add(task)
        try:
            try:
                result = await update()
            except ConfigEntryAuthFailed as error:
                self.source.authentication_failed()
                raise UpdateFailed("Connection requires sign-in") from error
            except SourceStopped as error:
                raise self._stopped() from error
            if not self.source.current():
                raise self._stopped()
            return result
        finally:
            self._active.discard(task)

    async def stop(self, extra: Iterable[asyncio.Task[Any]] = ()) -> None:
        tasks = (self._active | set(extra)) - {asyncio.current_task()}
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
