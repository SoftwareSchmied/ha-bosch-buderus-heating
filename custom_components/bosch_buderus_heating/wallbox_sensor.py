"""Wallbox readings with stable IDs and no inferred energy accumulation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_MANUFACTURER, DOMAIN
from .device import registered_device
from .held_readings import cloud_usable
from .wallbox import STATES, Section, WallboxCoordinator


@dataclass(frozen=True, kw_only=True)
class WallboxSensorDescription(SensorEntityDescription):
    """Locate a reading in its independently refreshed section."""

    section: Section = "telemetry"


DESCRIPTIONS = (
    WallboxSensorDescription(
        key="state",
        translation_key="wallbox_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(STATES.values()),
    ),
    WallboxSensorDescription(
        key="power",
        translation_key="wallbox_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    WallboxSensorDescription(
        key="energy",
        translation_key="wallbox_energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # The meter's reset scope has not been established on hardware.
    ),
    WallboxSensorDescription(
        key="energy_total",
        translation_key="wallbox_energy_total",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # The wallbox's own lifetime counter (telemetry.energyTotal), for the
        # Energy dashboard; it matches the total in the wallbox app.
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    WallboxSensorDescription(
        key="duration",
        translation_key="wallbox_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
    ),
    WallboxSensorDescription(
        key="current_limit",
        translation_key="wallbox_current_limit",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    ),
    WallboxSensorDescription(
        key="charging_start",
        translation_key="wallbox_charging_start",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    WallboxSensorDescription(
        key="role",
        section="conf",
        translation_key="wallbox_role",
        device_class=SensorDeviceClass.ENUM,
        options=["standalone", "leader", "follower"],
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    WallboxSensorDescription(
        key="hardware_current_limit",
        section="info",
        translation_key="wallbox_hardware_current_limit",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def wallbox_device_info(coordinator: WallboxCoordinator) -> DeviceInfo:
    """The wallbox device, shared by its readings and its controls."""
    gateway = coordinator.gateway
    product = coordinator.reading("info", "product")
    software = coordinator.reading("info", "software")
    # The fields are collected first and the device info is built once
    # (Home Assistant 2026.12 deprecates setting it like a dictionary).
    fields: dict[str, Any] = {
        "identifiers": {(DOMAIN, gateway.gateway_id)},
        "manufacturer": DEFAULT_MANUFACTURER,
        "model": product if isinstance(product, str) else gateway.model,
        "sw_version": (
            software if isinstance(software, str) else gateway.firmware_version
        ),
    }
    if not registered_device(coordinator.hass, gateway.gateway_id):
        # C8: a new device is named without the brand.
        fields["name"] = "Wallbox"
    return DeviceInfo(**fields)


class WallboxSensor(CoordinatorEntity[WallboxCoordinator], SensorEntity):
    """Expose only a currently valid interpretation of an allowlisted field."""

    _attr_has_entity_name = True
    entity_description: WallboxSensorDescription

    def __init__(
        self, coordinator: WallboxCoordinator, description: WallboxSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:wallbox:cp0:{description.key}"
        )

    @property
    def device_info(self) -> DeviceInfo:
        return wallbox_device_info(self.coordinator)

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and self.coordinator.section_fresh(
            self.entity_description.section
        )

    @property
    def native_value(self) -> str | float | int | datetime | None:
        return self.coordinator.reading(
            self.entity_description.section, self.entity_description.key
        )
