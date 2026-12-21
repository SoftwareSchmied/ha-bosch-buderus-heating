"""L-25: the country of an iCom heat pump, a private value read on request.

An iCom gateway with a heat pump answers a bus request
(``/system/busReq?emsData=0804840401``) with the country the heat pump is
set to. Like ``/system/country`` of a K30/K40 gateway the value is
private: it is one disabled diagnostic sensor, shown only when the user
enables it, and never part of the diagnostics. The request is sent only
while that sensor is enabled, on an iCom gateway whose plant has a heat
pump, when it is added and then once a day, never while the cloud is
paused; an error or an answer without a usable value is passed over
silently (the sensor stays unknown). Expected, untested on a real
installation.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from datetime import timedelta
from typing import Final

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .control import track_entity_once
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import device_info_for_resource, grouped_entity_name
from .i18n import localize
from .icom_profile import is_icom_device_type
from .platform_scope import DiscoveryLifecycle

_LOGGER = logging.getLogger(__name__)

BUS_REQUEST_PATH: Final = "/system/busReq"
COUNTRY_QUERY: Final[Mapping[str, str]] = {"emsData": "0804840401"}
KEY_SUFFIX: Final = "system:busReq:country"
INTERVAL: Final = timedelta(days=1)
# A country as a short code or name: letters, digits, spaces, "-" and "_".
_COUNTRY: Final = re.compile(r"[0-9A-Za-z][0-9A-Za-z _-]{0,31}")


def country_value(payload: object) -> str | None:
    """The country of an answer (its ``value``, a text or a whole
    number), else None. Anything longer or with other characters is no
    country."""
    if not isinstance(payload, Mapping):
        return None
    value = payload.get("value")
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text if _COUNTRY.fullmatch(text) else None


def offered(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """An iCom gateway whose plant has a heat pump (alone or next to a
    boiler)."""
    if not is_icom_device_type(getattr(coordinator.gateway, "device_type", None)):
        return False
    from .recordings.gating import icom_heat_pump_present

    return icom_heat_pump_present(coordinator)


async def async_read_country(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> str | None:
    """Ask the gateway once; None for any failure, never an exception."""
    if not offered(coordinator) or coordinator.cloud_down_reason() is not None:
        return None
    read = getattr(coordinator.client, "get_resource_payload", None)
    if read is None:
        return None
    try:
        payload = await read(
            coordinator.gateway.gateway_id, BUS_REQUEST_PATH, dict(COUNTRY_QUERY)
        )
    except Exception:  # passed over silently, like the app does
        _LOGGER.debug("The heat pump country could not be read")
        return None
    return country_value(payload)


def track_icom_country_sensor(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """The sensor, once the plant shows a heat pump behind an iCom gateway."""
    track_entity_once(
        entry,
        coordinator,
        async_add_entities,
        lambda: offered(coordinator),
        lambda: IcomCountrySensor(coordinator),
    )


class IcomCountrySensor(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SensorEntity
):
    """The country of an iCom heat pump; disabled by default, private."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:earth"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._country: str | None = None
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{KEY_SUFFIX}"
        self._attr_name = grouped_entity_name(
            coordinator,
            BUS_REQUEST_PATH,
            localize(
                coordinator.hass.config.language,
                "Land der Wärmepumpe",
                "Heat pump country",
            ),
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_interval(self.hass, self._scheduled, INTERVAL)
        )
        self.hass.async_create_task(self.async_refresh_country())

    @callback
    def _scheduled(self, _now: object) -> None:
        self.hass.async_create_task(self.async_refresh_country())

    async def async_refresh_country(self) -> None:
        """Read the country once; a failure keeps the last value."""
        found = await async_read_country(self.coordinator)
        if found is not None and found != self._country:
            self._country = found
            if self.hass is not None:
                self.async_write_ha_state()

    @property
    def native_value(self) -> str | None:
        return self._country

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, BUS_REQUEST_PATH)
