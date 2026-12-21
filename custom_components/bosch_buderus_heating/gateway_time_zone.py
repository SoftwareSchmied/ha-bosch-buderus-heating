"""The time zone of a cloud gateway as a selection (R-34).

Where the gateway reports ``/gateway/tzInfo/timeZone`` as a writable text,
it becomes a selection: a configuration entity, disabled by default. Its
options are the values the gateway lists (``allowedValues``); without such
a list, the IANA time zone names Python knows (read once, outside the event
loop). One choice writes the name once as a text, like the app does, and
reads it back; nothing is ever repeated. The holidays, the time programs
and the water softener log of the gateway then read their times in the new
zone at once (the zone is resolved again). The reading of the time zone
stays as it is. Only through the cloud: a local access never writes below
``/gateway``.

Expected, untested on a real installation.
"""

from __future__ import annotations

import zoneinfo
from collections.abc import Mapping
from typing import Final

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .holiday_timezones import async_resolve_holiday_timezones
from .holidays import HOLIDAY_TIMEZONE_PATH
from .pointt import Resource
from .single_value_write import async_write_single_value
from .writes import ControlContext

PATH: Final = HOLIDAY_TIMEZONE_PATH
KEY: Final = "gateway_time_zone"
_MAX_NAME_LENGTH: Final = 64

# The IANA names, read once in the executor (``async_load_zone_names``).
_ZONE_NAMES: list[tuple[str, ...]] = []


def _valid_name(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= _MAX_NAME_LENGTH
        and value.isprintable()
        and value == value.strip()
    )


def _read_zone_names() -> tuple[str, ...]:
    """Every IANA name of the time zone database, sorted (disk access)."""
    try:
        names = zoneinfo.available_timezones()
    except OSError:
        return ()
    return tuple(sorted(name for name in names if _valid_name(name)))


async def async_load_zone_names(hass: HomeAssistant) -> tuple[str, ...]:
    """The IANA names; read once in the executor, then kept."""
    if not _ZONE_NAMES:
        _ZONE_NAMES.append(await hass.async_add_executor_job(_read_zone_names))
    return _ZONE_NAMES[0]


def loaded_zone_names() -> tuple[str, ...]:
    """The IANA names once loaded, else none."""
    return _ZONE_NAMES[0] if _ZONE_NAMES else ()


def writable(resource: Resource | None) -> bool:
    """A writable text: the gateway's time zone can be chosen."""
    return (
        resource is not None
        and resource.path == PATH
        and resource.metadata.writable
        and resource.metadata.resource_type == "stringValue"
    )


def offered_options(resource: Resource, zone_names: tuple[str, ...]) -> list[str]:
    """The listed values (texts only), else the IANA names."""
    listed = [value for value in resource.metadata.allowed_values if _valid_name(value)]
    options = list(dict.fromkeys(listed)) if listed else list(zone_names)
    return [value for value in options if isinstance(value, str)]


def descriptions(
    resources: Mapping[str, Resource], context: ControlContext | None = None
) -> tuple[SelectEntityDescription, ...]:
    """The selection where the gateway reports its time zone writable."""
    if not writable(resources.get(PATH)):
        return ()
    return (
        SelectEntityDescription(
            key="gateway:tzInfo:timeZone:control",
            translation_key=KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        ),
    )


class GatewayTimeZoneSelect(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SelectEntity
):
    """Choose the gateway's time zone; one write per choice, read back."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: SelectEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{description.key}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not loaded_zone_names():
            await async_load_zone_names(self.hass)
            self.async_write_ha_state()

    def _reading(self) -> Resource | None:
        snapshot = held_snapshot(self.coordinator, PATH)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and writable(self._reading())

    @property
    def options(self) -> list[str]:
        resource = self._reading()
        if resource is None:
            return []
        return offered_options(resource, loaded_zone_names())

    @property
    def current_option(self) -> str | None:
        resource = self._reading()
        if resource is None or not isinstance(resource.value, str):
            return None
        return resource.value if resource.value in self.options else None

    async def async_select_option(self, option: str) -> None:
        resource = self._reading()
        if not writable(resource) or option not in self.options:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        assert resource is not None
        if resource.value == option:
            return  # already the gateway's zone: nothing is sent
        await async_write_single_value(
            self.coordinator,
            resource,
            option,
            lambda reading: reading.path == PATH and reading.value == option,
        )
        # The holidays and programs read their times in the new zone at once.
        coordinator = self.coordinator
        coordinator.holiday_timezones = await async_resolve_holiday_timezones(
            coordinator.resources, coordinator.holiday_timezones
        )
        coordinator.async_update_listeners()

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, PATH)
