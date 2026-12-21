"""Shared identity and freshness for separately connected cloud devices."""

from __future__ import annotations

from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from ..const import DEFAULT_MANUFACTURER, DOMAIN
from ..device import registered_device
from .access import BaconAccess
from .models import device_key
from .session import SENSOR_STALE_AFTER, STATE_STALE_AFTER

if TYPE_CHECKING:
    from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
else:
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass


class BaconEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, account: BaconAccess, serial: str, suffix: str) -> None:
        self.account, self.serial = account, serial
        self.device = account.devices[serial]
        assert account.client.subject is not None
        self._identity = device_key(account.client.subject, serial)
        self._attr_unique_id = self._identity + ":" + suffix

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.account.add_listener(self.async_write_ha_state))

    @property
    def live(self) -> bool:
        return self.account.available(self.serial) and self.device.online is True

    @property
    def metadata_current(self) -> bool:
        return self.live and self.device.metadata_generation == self.account.generation

    @property
    def state_current(self) -> bool:
        self.account.expire_values(self.device)
        return (
            self.live
            and not self.device.uncertain
            and self.device.state_generation == self.account.generation
            and monotonic() - self.device.state_received_at <= STATE_STALE_AFTER
            and self.device.state is not None
            and bool(self.device.state.reported)
        )

    @property
    def sensor_current(self) -> bool:
        self.account.expire_values(self.device)
        return (
            self.live
            and self.device.sensor_generation == self.account.generation
            and monotonic() - self.device.sensor_received_at <= SENSOR_STALE_AFTER
        )

    @property
    def device_info(self) -> DeviceInfo:
        # The fields are collected first and the device info is built once
        # (Home Assistant 2026.12 deprecates setting it like a dictionary).
        fields: dict[str, Any] = {
            "identifiers": {(DOMAIN, self._identity)},
            "manufacturer": DEFAULT_MANUFACTURER,
        }
        if self.device.model is not None:
            # X97: the appliance type the unit reports (never the user's
            # title), so that several units can be told apart.
            fields["model"] = self.device.model
        # L-36: the unit's firmware and the radio module's hardware version.
        if self.device.firmware_version is not None:
            fields["sw_version"] = self.device.firmware_version
        if self.device.hardware_version is not None:
            fields["hw_version"] = self.device.hardware_version
        if self.hass is None or not registered_device(self.hass, self._identity):
            # C8: a new device is named without the brand.
            fields["name"] = f"Appliance (…{self.serial[-6:]})"
        return DeviceInfo(**fields)


class BaconConnectivity(BaconEntity, BinarySensorEntity):
    _attr_translation_key = "bacon_connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, account: BaconAccess, serial: str) -> None:
        super().__init__(account, serial, "connectivity")

    @property
    def available(self) -> bool:
        return self.account.available(self.serial)

    @property
    def is_on(self) -> bool | None:
        return self.device.online if self.available else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.account.add_listener(self._sync_versions))
        self._sync_versions()

    @callback
    def _sync_versions(self) -> None:
        """L-36: a version the unit reports later updates its device; one it
        no longer sends stays as it was."""
        entry = self.registry_entry
        if self.hass is None or entry is None or entry.device_id is None:
            return
        registry = dr.async_get(self.hass)
        device = registry.async_get(entry.device_id)
        if device is None:
            return
        firmware, hardware = self.device.firmware_version, self.device.hardware_version
        if firmware is not None and getattr(device, "sw_version", None) != firmware:
            registry.async_update_device(device.id, sw_version=firmware)
        if hardware is not None and getattr(device, "hw_version", None) != hardware:
            registry.async_update_device(device.id, hw_version=hardware)
