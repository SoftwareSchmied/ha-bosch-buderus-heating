"""L-32: further reported fields of the Bacon water heaters, read only.

The reported state of a water heater may carry the start and end of a
holiday (``vacationOnTimestamp``, ``vacationOffTimestamp``, seconds since
1970; 0 is none), whether boost runs (``boostFunction``), whether a manual
thermal disinfection is switched on (``manualThermalDisinfectionEnabled``)
and the disinfection temperature (``thermalDisinfectionTemp``). Each gets an
entity once the unit declares it in its state metadata; the manual
disinfection and its temperature start disabled. None of them is written: no
complete command for them is established.
Expected, untested on a real device.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..numbers import finite
from ..platform_scope import DiscoveryLifecycle
from . import dhw
from .access import BaconAccess
from .entity import BaconEntity
from .metadata import is_celsius, metadata
from .models import Device

TIMESTAMPS: Final = {
    "vacation_start": "vacationOnTimestamp",
    "vacation_end": "vacationOffTimestamp",
}
FLAGS: Final = {
    "boost": "boostFunction",
    "manual_disinfection": "manualThermalDisinfectionEnabled",
}
TEMPERATURES: Final = {"disinfection_temperature": "thermalDisinfectionTemp"}
SENSORS: Final = {**TIMESTAMPS, **TEMPERATURES}
# Disabled by default: rarely needed details.
DISABLED: Final = frozenset({"manual_disinfection", "disinfection_temperature"})
# Seconds since 1970 of a plausible time (2000 up to 2100).
_TIMESTAMP_RANGE: Final = (946_684_800, 4_102_444_800)
_FLAG_TEXT: Final = {"true": True, "false": False, "on": True, "off": False}


def reported(device: Device, field: str) -> Any:
    return device.state.reported.get(field) if device.state else None


def declared(device: Device, field: str) -> bool:
    return metadata(device, "state", field) is not None


def timestamp(device: Device, field: str) -> datetime | None:
    """The time; 0, a time in milliseconds or any other value is none."""
    value = reported(device, field)
    low, high = _TIMESTAMP_RANGE
    if not finite(value) or not low <= value <= high:
        return None
    return datetime.fromtimestamp(value, UTC)


def flag(device: Device, field: str) -> bool | None:
    """On or off: a boolean, 0 or 1, or the texts true/false, on/off."""
    value = reported(device, field)
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return value == 1
    if isinstance(value, str):
        return _FLAG_TEXT.get(value.strip().casefold())
    return None


def temperature(device: Device, field: str) -> float | None:
    """Degrees Celsius; a missing unit counts as Celsius, another unit is
    no value (see ``dhw.temperature`` for the limits)."""
    meta = metadata(device, "state", field)
    if meta is None:
        return None
    unit = meta.get("unit")
    if unit in (None, ""):
        meta = {**meta, "unit": "C"}
    elif not is_celsius(unit):
        return None
    return dhw.temperature(reported(device, field), meta)


class DhwStateEntity(BaconEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, "dhw_" + key)
        self.key = key
        self._attr_translation_key = "bacon_dhw_" + key
        if key in DISABLED:
            self._attr_entity_registry_enabled_default = False
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return (
            dhw.family(self.device) is not None
            and self.metadata_current
            and self.state_current
        )


class BaconDhwStateSensor(DhwStateEntity, SensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        if key in TIMESTAMPS:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        else:
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> datetime | float | None:
        if not self.available:
            return None
        if self.key in TIMESTAMPS:
            return timestamp(self.device, TIMESTAMPS[self.key])
        return temperature(self.device, TEMPERATURES[self.key])


class BaconDhwStateFlag(DhwStateEntity, BinarySensorEntity):
    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        if key == "boost":
            self._attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        return flag(self.device, FLAGS[self.key]) if self.available else None


def track_state(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: str,
) -> None:
    """Add an entity once its water heater declares the field."""
    seen: set[tuple[str, str]] = set()
    fields = SENSORS if platform == "sensor" else FLAGS
    entity_type: type[DhwStateEntity] = (
        BaconDhwStateSensor if platform == "sensor" else BaconDhwStateFlag
    )

    @callback
    def discover() -> None:
        additions = []
        for serial, device in account.devices.items():
            if dhw.family(device) is None:
                continue
            for key, field in fields.items():
                if (serial, key) not in seen and declared(device, field):
                    seen.add((serial, key))
                    additions.append(entity_type(account, serial, key))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
