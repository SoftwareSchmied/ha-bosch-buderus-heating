"""Wallbox coordinator within a managed PointT source."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .coordinator import SourceOwnedCoordinator
from .managed_updates import SourceUpdates
from .pointt import Gateway, PointTClient
from .wallbox import SECTIONS, Section, SectionSnapshot, WallboxCoordinator

if TYPE_CHECKING:
    from .managed_pointt import PointTSource


class ManagedWallboxCoordinator(
    WallboxCoordinator, SourceOwnedCoordinator[dict[Section, SectionSnapshot]]
):
    """Keep wallbox parsing and polling separate from source ownership.

    B04: the source stops it (``async_stop_source``), not the entry's unload.
    """

    def __init__(
        self, source: PointTSource, client: PointTClient, gateway: Gateway
    ) -> None:
        self.source = source
        self._updates = SourceUpdates(source, self)
        connection = source.connection
        super().__init__(
            connection.hass,
            client,
            gateway,
            connection.entry,
            connection_id=connection.connection_id,
        )

    def _hold_blocked(self) -> bool:
        return not self.source.current()

    def section_fresh(self, section: Section) -> bool:
        return self.source.current() and super().section_fresh(section)

    def leaf_fresh(self, path: str) -> bool:
        return self.source.current() and super().leaf_fresh(path)

    def control_status(self) -> tuple[str | None, datetime | None]:
        if not self.source.current():
            return "cloud_stopped", None
        return super().control_status()

    async def _async_update_data(self) -> dict[Section, SectionSnapshot]:
        return await self._updates.run(super()._async_update_data)

    @callback
    def async_set_updated_data(self, data: dict[Section, SectionSnapshot]) -> None:
        if self.source.current():
            super().async_set_updated_data(data)

    @callback
    def async_update_listeners(self) -> None:
        if self.source.current():
            super().async_update_listeners()

    async def async_stop_source(self) -> None:
        await self.async_shutdown()
        await self._updates.stop()
        self.data = {
            section: SectionSnapshot(error="source_stopped") for section in SECTIONS
        }
        self.last_update_success = False
        self.last_exception = UpdateFailed("Wallbox source is unavailable")
        DataUpdateCoordinator.async_update_listeners(self)
