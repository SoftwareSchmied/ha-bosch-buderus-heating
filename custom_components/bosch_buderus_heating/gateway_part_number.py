"""B-08: the part number of the gateway, read once (disabled diagnostic).

Pairing a new gateway with the account stays in the app: it needs the
device password, and it is done once; afterwards the integration finds the
gateway. The part number the cloud keeps for the gateway
(``GET gateways/<id>/partnumber``) is shown as a diagnostic sensor,
disabled by default like the other identifiers of the gateway. It is read
once per start of the integration, only while the sensor is enabled and the
cloud can be used, and never again after a failed answer (no retry); the
last known value stays over a restart. A system without a cloud account, and
the local plant view of a K40 with its cloud access off, get no such sensor.
Expected, untested on a real installation.
"""

from __future__ import annotations

from typing import Final

from homeassistant.components.sensor import RestoreSensor
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import device_info_for_resource
from .held_readings import cloud_usable
from .platform_scope import DiscoveryLifecycle
from .pointt import PointTError

TRANSLATION_KEY: Final = "gateway_part_number"
_MAX_LENGTH: Final = 64


def part_number_text(value: object) -> str | None:
    """A printable part number of at most 64 characters, else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and text.isprintable() and len(text) <= _MAX_LENGTH else None


class GatewayPartNumberSensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], RestoreSensor
):
    """The part number of the gateway; one request per start at most."""

    _attr_has_entity_name = True
    _attr_translation_key = TRANSLATION_KEY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:barcode"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{TRANSLATION_KEY}"
        self._value: str | None = None
        self._asked = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_sensor_data()) is not None:
            self._value = part_number_text(last.native_value)
        self._ask_once()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._ask_once()
        super()._handle_coordinator_update()

    @callback
    def _ask_once(self) -> None:
        """Start the one read when the cloud can be used."""
        coordinator = self.coordinator
        if (
            self._asked
            or self.hass is None
            or not cloud_usable(coordinator)
            or coordinator.cloud_unavailable()
        ):
            return
        self._asked = True
        self.hass.async_create_task(self._async_read(), eager_start=False)

    async def _async_read(self) -> None:
        coordinator = self.coordinator
        try:
            value = await coordinator.app_client.get_part_number(
                coordinator.gateway.gateway_id
            )
        except PointTError:
            return  # no retry; the last known value stays
        if (text := part_number_text(value)) is not None:
            self._value = text
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._value is not None

    @property
    def native_value(self) -> str | None:
        return self._value

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, "/gateway")


def track_part_number_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """The sensor of a gateway with a cloud account; none for a system
    without one or for the read-only local plant view (cloud access off)."""
    if (
        getattr(coordinator, "without_cloud", False) is True
        or getattr(coordinator, "read_only_view", False) is True
    ):
        return
    async_add_entities([GatewayPartNumberSensor(coordinator)])
