"""Read-only entities of the additional-cloud water softeners (P18.2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..platform_scope import DiscoveryLifecycle
from . import softener
from .access import BaconAccess
from .entity import BaconEntity

# Device class of a reading whose unit is a known spelling.
_DEVICE_CLASSES = {
    "available_water": SensorDeviceClass.VOLUME_STORAGE,
    "water_flow": SensorDeviceClass.VOLUME_FLOW_RATE,
    "total_water_consumption": SensorDeviceClass.WATER,
    "days_until_regeneration": SensorDeviceClass.DURATION,
    "single_regeneration_days": SensorDeviceClass.DURATION,
}
# A measurement. X97: the total water use is a total (``total``, as the
# energy totals of the air conditioners): a lower value counts as a correction,
# never as a new start, because how it resets is not known.
_MEASUREMENTS = frozenset(
    {
        "salt_level",
        "available_water",
        "water_flow",
        "days_until_regeneration",
        "regeneration_progress",
    }
)


class SoftenerEntity(BaconEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, "softener_" + key)
        self.key = key
        self._attr_translation_key = "bacon_softener_" + key
        if key in softener.DIAGNOSTIC:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _current(self, section: str) -> bool:
        return (
            softener.family(self.device) is not None
            and self.metadata_current
            and (self.sensor_current if section == "sensor" else self.state_current)
        )


class BaconSoftenerSensor(SoftenerEntity, SensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        self.field = softener.SENSORS[key]
        if key in _MEASUREMENTS:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key == "total_water_consumption":
            self._attr_state_class = SensorStateClass.TOTAL
        if key == "regeneration_enabled":
            # U-43: neutral name, no device class, disabled.
            self._attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return self._current(self.field.section)

    @property
    def _reading(self) -> tuple[Any, str | None] | None:
        return softener.reading(self.device, self.key) if self.available else None

    @property
    def device_class(self) -> SensorDeviceClass | None:
        kind = self.field.kind
        if kind == "phase":
            return SensorDeviceClass.ENUM
        if kind == "timestamp":
            return SensorDeviceClass.TIMESTAMP
        if self.key not in _DEVICE_CLASSES:
            return None
        meta = softener.metadata(self.device, self.field.section, self.field.wire)
        unit = softener.unit_of(meta) if meta is not None else None
        known = softener.known_unit(kind, unit)
        return _DEVICE_CLASSES[self.key] if known is not None else None

    @property
    def options(self) -> list[str] | None:
        if self.field.kind != "phase":
            return None
        return softener.phase_options(self.device)

    @property
    def native_unit_of_measurement(self) -> str | None:
        kind = self.field.kind
        if kind == "percent":
            return "%"
        if kind in ("phase", "timestamp", "raw"):
            return None
        meta = softener.metadata(self.device, self.field.section, self.field.wire)
        unit = softener.unit_of(meta) if meta is not None else None
        return softener.known_unit(kind, unit) or unit

    @property
    def native_value(self) -> str | int | float | datetime | None:
        result = self._reading
        return result[0] if result is not None else None


class BaconSoftenerBinarySensor(SoftenerEntity, BinarySensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        if key == "low_salt":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def available(self) -> bool:
        if self.key == "low_salt":
            # The salt level is measured, the threshold is reported state.
            return self._current("sensor") and self.state_current
        return self._current("state")

    @property
    def is_on(self) -> bool | None:
        if not self.available:
            return None
        if self.key == "low_salt":
            return softener.low_salt(self.device)
        return softener.flag(self.device, self.key)


def track_entities(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """Add an entity once its device declares the field, without a restart."""
    seen: set[tuple[str, str]] = set()
    fields = softener.SENSORS if platform == "sensor" else softener.BINARY_SENSORS
    entity_type: type[SoftenerEntity] = (
        BaconSoftenerSensor if platform == "sensor" else BaconSoftenerBinarySensor
    )

    @callback
    def discover() -> None:
        additions = []
        for serial, device in account.devices.items():
            if (
                softener.family(device) is None
                or not account.available(serial)
                or device.online is not True
                or device.metadata_generation != account.generation
            ):
                continue
            for key, field in fields.items():
                if (serial, key) in seen or not softener.declared(device, field):
                    continue
                seen.add((serial, key))
                additions.append(entity_type(account, serial, key))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
