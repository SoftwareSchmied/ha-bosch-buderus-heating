"""L-39: the capacity of a water softener, from its model name.

The model a gateway's water softener reports (``/system/appliance/model``)
names its size after the type: the digits after a known type name are the
capacity in litres (for example "WE800i 18" gives 18 L), as the vendor's app
shows it. Without a known type name or without digits there is no value. The
sensor is a disabled diagnostic and sends no request of its own.
Expected, untested on a real softener.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import Freshness
from .device import device_info_for_resource, grouped_entity_name
from .i18n import localize
from .platform_scope import DiscoveryLifecycle
from .water_softener import is_water_softener

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

KEY: Final = "softener_capacity"
MODEL_PATH: Final = "/system/appliance/model"
# The type names, in the order they are looked for (compared without case).
TYPE_NAMES: Final = ("8000iS", "WE800i", "4000S", "WE400", "5000S", "WE500")
# Longest model name looked at.
_MAX_MODEL: Final = 80


def capacity(model: object) -> int | None:
    """The litres the model name gives, or None."""
    if not isinstance(model, str) or len(model) > _MAX_MODEL:
        return None
    folded = model.casefold()
    for name in TYPE_NAMES:
        index = folded.find(name.casefold())
        if index < 0:
            continue
        digits = "".join(
            char
            for char in model[index + len(name) :]
            if char.isascii() and char.isdigit()
        )
        return int(digits) if digits else None
    return None


class SoftenerCapacitySensor(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SensorEntity
):
    """The capacity in litres; disabled by default."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.VOLUME_STORAGE
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = KEY

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self.resource_path = MODEL_PATH
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:system:appliance:model:capacity"
        )
        self._attr_name = grouped_entity_name(
            coordinator,
            MODEL_PATH,
            localize(coordinator.hass.config.language, "Kapazität", "Capacity"),
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, MODEL_PATH)

    @property
    def native_value(self) -> int | None:
        snapshot = (self.coordinator.data or {}).get(MODEL_PATH)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is Freshness.STALE
            or not snapshot.resource.has_value
        ):
            return None
        return capacity(snapshot.resource.value)

    @property
    def available(self) -> bool:
        return super().available and self.native_value is not None


def track_capacity_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor once a water softener reports its model."""
    added = False

    @callback
    def discover() -> None:
        nonlocal added
        resources = getattr(coordinator, "resources", None) or {}
        if added or MODEL_PATH not in resources:
            return
        if not is_water_softener(coordinator.gateway, resources):
            return
        added = True
        async_add_entities([SoftenerCapacitySensor(coordinator)])

    discover()
    entry.async_on_unload(coordinator.async_add_listener(discover))
