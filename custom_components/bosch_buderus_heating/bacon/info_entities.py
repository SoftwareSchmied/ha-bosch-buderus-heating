"""F-06 and L-36: the fault and the details of the information message.

Every identified unit (water heater, air purifier, air conditioner, water
softener) gets a fault binary sensor; the dehumidifiers keep their own
(``dry_entities``, same attributes). Display code, cause code and severity
are attributes while a fault is reported. The firmware of the radio module
and the radio signal are disabled diagnostic sensors once the unit sent them;
the unit's own firmware and the module's hardware version are shown on the
device (``entity.BaconEntity.device_info``).
"""

from __future__ import annotations

from typing import Final

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..platform_scope import DiscoveryLifecycle
from . import dhw, purifier, rac, softener
from .access import BaconAccess
from .entity import BaconEntity
from .models import Device

# The information details shown as sensors (device attribute names).
DETAIL_SENSORS: Final = ("gateway_firmware", "signal_strength", "signal_quality")


def fault_family(device: Device) -> bool:
    """An identified unit that gets the general fault sensor."""
    return (
        dhw.family(device) is not None
        or purifier.family(device) is not None
        or rac.supported(device)
        or softener.family(device) is not None
    )


def fault_attributes(device: Device) -> dict[str, object] | None:
    """The codes and the severity of a reported fault, else None."""
    fault = device.fault
    if device.error_present is not True or fault is None:
        return None
    return {
        "display_code": fault.display_code,
        "cause_code": fault.cause_code,
        "severity": fault.severity,
    }


class BaconFault(BaconEntity, BinarySensorEntity):
    """On while the unit reports a fault; unknown for a malformed report."""

    _attr_translation_key = "bacon_fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, account: BaconAccess, serial: str) -> None:
        super().__init__(account, serial, "fault")

    @property
    def available(self) -> bool:
        return (
            fault_family(self.device)
            and self.live
            and self.device.error_present is not None
        )

    @property
    def is_on(self) -> bool | None:
        return self.device.error_present if self.available else None

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        return fault_attributes(self.device) if self.available else None


class BaconDetailSensor(BaconEntity, SensorEntity):
    """A detail as the unit sends it: no unit and no device class, because
    the scale of the signal values is not established."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, account: BaconAccess, serial: str, key: str) -> None:
        super().__init__(account, serial, key)
        self.key = key
        self._attr_translation_key = "bacon_" + key

    @property
    def native_value(self) -> int | float | str | None:
        value = getattr(self.device, self.key)
        return value if self.live else None

    @property
    def available(self) -> bool:
        return self.native_value is not None


def track_faults(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """The fault sensor of each identified unit, once its type is known."""
    seen: set[str] = set()

    @callback
    def discover() -> None:
        additions = [
            BaconFault(account, serial)
            for serial, device in account.devices.items()
            if serial not in seen and fault_family(device)
        ]
        seen.update(entity.serial for entity in additions)
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()


def track_details(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """A detail sensor once its unit sent the detail."""
    seen: set[tuple[str, str]] = set()

    @callback
    def discover() -> None:
        additions = []
        for serial, device in account.devices.items():
            for key in DETAIL_SENSORS:
                if (serial, key) not in seen and getattr(device, key) is not None:
                    seen.add((serial, key))
                    additions.append(BaconDetailSensor(account, serial, key))
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
