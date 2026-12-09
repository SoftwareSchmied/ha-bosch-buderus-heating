"""GA96 (Q4): the number of entries of a list of a heat source.

A diagnostic sensor per list (``heat_source_lists``), disabled by default.
It shows only how many entries the list has: no content and no attributes,
since what the entries mean is not known yet. It reads what the regular
cycle read and never sends a request of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import Freshness
from .device import device_info_for_resource
from .heat_source_lists import entry_count, is_entry_list, names
from .i18n import localize

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

# Its own unique ID: a later entity of the list itself keeps the path's ID.
UNIQUE_ID_SUFFIX = "entries"


def unique_id(gateway_id: str, path: str) -> str:
    """The unique ID of the count of one list."""
    return f"{gateway_id}:{path.strip('/').replace('/', ':')}:{UNIQUE_ID_SUFFIX}"


class HeatSourceListCountSensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """How many entries a list of a heat source has; never their content."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:format-list-numbered"

    def __init__(
        self, coordinator: BoschBuderusDataUpdateCoordinator, path: str
    ) -> None:
        super().__init__(coordinator)
        # O51: the path this entity reads, for the entity usage of the polling.
        self.resource_path = path
        self._attr_unique_id = unique_id(coordinator.gateway.gateway_id, path)
        texts, number = names(path)
        name = localize(coordinator.hass.config.language, *texts)
        self._attr_name = name if number is None else f"{name} {number}"

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, self.resource_path)

    async def async_update(self) -> None:
        """Read with the regular cycle; never a request of its own."""

    @property
    def native_value(self) -> int | None:
        snapshot = self.coordinator.display_snapshot(self.resource_path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
            or snapshot.resource.path != self.resource_path
        ):
            return None
        return entry_count(snapshot.resource)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None


def track_heat_source_list_sensors(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the count of each list once the gateway reported it (also from
    the stored resources of the last run)."""
    seen: set[str] = set()

    @callback
    def discover() -> None:
        additions = []
        for resources in (coordinator.resources, coordinator.stored_resources()):
            for path in resources:
                if (
                    path.startswith("/heatSources/")
                    and path not in seen
                    and is_entry_list(path)
                ):
                    seen.add(path)
                    additions.append(HeatSourceListCountSensor(coordinator, path))
        if additions:
            async_add_entities(additions)

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))
