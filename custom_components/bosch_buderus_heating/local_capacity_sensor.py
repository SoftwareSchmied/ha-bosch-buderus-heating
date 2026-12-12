"""LAT01: how much of the local read capacity the polling plan uses, as a sensor.

One diagnostic sensor per gateway with a running K30/K40 local access:
the starts per minute the local polling plan needs over the starts a minute
allows with the current spacing between two starts, in percent (see
``local_polling.capacity``). It is a planning figure of the integration, not
a load of the gateway; above 100 % the plan no longer fits into a minute and
local readings fall behind their intervals. The sensor sends no request and
follows the updates of its gateway. Without a running local access it is
unavailable; it is created once a local access runs (or exists in the entity
registry).
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control import track_entity_once
from .device import device_info_for_resource

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .local_polling.capacity import ReadCapacity
    from .platform_scope import DiscoveryLifecycle

TRANSLATION_KEY = "local_read_capacity"


def unique_id(coordinator: BoschBuderusDataUpdateCoordinator) -> str:
    return f"{coordinator.gateway.gateway_id}:{TRANSLATION_KEY}"


def read_capacity(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> ReadCapacity | None:
    """The read capacity of the gateway's running local access, if any."""
    selection = coordinator.local_selection
    return selection.read_capacity() if selection is not None else None


class LocalReadCapacitySensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """Share of the possible local read starts the polling plan needs."""

    _attr_has_entity_name = True
    _attr_translation_key = TRANSLATION_KEY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = unique_id(coordinator)
        self._capacity: ReadCapacity | None = None

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/gateway")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._evaluate()

    async def async_update(self) -> None:
        """Follows the updates of its gateway; never a request of its own."""

    @callback
    def _handle_coordinator_update(self) -> None:
        self._evaluate()
        super()._handle_coordinator_update()

    @callback
    def _evaluate(self) -> None:
        # Worked out once per update, not for each property.
        self._capacity = read_capacity(self.coordinator)

    @property
    def available(self) -> bool:
        # A local figure: it does not depend on the cloud's last refresh.
        return self._capacity is not None

    @property
    def native_value(self) -> int | None:
        return self._capacity.percent if self._capacity is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return self._capacity.attributes() if self._capacity is not None else None


def track_local_read_capacity_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor once a local access of the gateway runs."""
    registry = er.async_get(coordinator.hass)
    key = unique_id(coordinator)

    def ready() -> bool:
        return (
            read_capacity(coordinator) is not None
            or registry.async_get_entity_id("sensor", DOMAIN, key) is not None
        )

    track_entity_once(
        entry,
        coordinator,
        async_add_entities,
        ready,
        partial(LocalReadCapacitySensor, coordinator),
    )
