"""R-10: the room and the name entities of the radio devices of an RRC room
controller (``rrc_device_room``).

A selection of the room and a text of the name per listed radio device whose
leaf the controller reports as writable; both disabled by default,
configuration entities of the radio device.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.components.text import TextMode
from homeassistant.const import EntityCategory, Platform
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import rrc
from .const import DOMAIN
from .control import cloud_down_error, track_rrc_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .held_readings import cloud_usable, held_snapshot
from .i18n import localize
from .platform_scope import DiscoveryLifecycle
from .pointt import Resource
from .rrc_contract_device_room import (
    DEVICE_NAME,
    DEVICE_ZONE,
    NAME_KEY,
    ROOM_KEY,
    ROOM_LABEL,
)
from .rrc_device_room import (
    NAME_CHANGED,
    NAME_INVALID,
    current_room,
    listed_radio_device,
    movable,
    room_offered,
    room_options,
    room_refusal,
)
from .rrc_events import MAX_NAME_BYTES
from .rrc_platforms import Tracker
from .rrc_zone_name_entities import RoomNameDescription, RrcRoomName
from .rrc_zone_names import writable_name
from .single_value_write import async_write_single_value
from .write_policies import ControlContext


@dataclass(frozen=True, kw_only=True)
class DeviceRoomDescription(SelectEntityDescription):
    resource_path: str


def build_rooms(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[DeviceRoomDescription, ...]:
    """A selection per writable room of a movable radio device, while the
    controller lists its rooms."""
    if not room_options(resources):
        return ()
    return tuple(
        DeviceRoomDescription(
            key=f"{path.strip('/').replace('/', ':')}:control",
            resource_path=path,
            translation_key=ROOM_KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
            icon="mdi:floor-plan",
        )
        for path, resource in sorted(resources.items())
        if DEVICE_ZONE.fullmatch(path)
        and room_offered(resource)
        and movable(resources, path)
    )


def build_names(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[RoomNameDescription, ...]:
    """A text entity per device name the controller reports writable."""
    return tuple(
        RoomNameDescription(
            key=f"{path.strip('/').replace('/', ':')}:text",
            resource_path=path,
            translation_key=NAME_KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
            mode=TextMode.TEXT,
            native_min=1,
            native_max=MAX_NAME_BYTES,
            icon="mdi:form-textbox",
        )
        for path, resource in sorted(resources.items())
        if DEVICE_NAME.fullmatch(path)
        and writable_name(resource)
        and listed_radio_device(resources, path)
    )


class RrcDeviceName(RrcRoomName):
    """The name of one radio device; one confirmed write per change, written
    like a room name."""

    _invalid_key = NAME_INVALID
    _changed_key = NAME_CHANGED

    @staticmethod
    def _label(language: str) -> str:
        return localize(language, "Gerätename", "Device name")


class RrcDeviceRoom(CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SelectEntity):
    """The room of one radio device; one confirmed write per change."""

    _attr_has_entity_name = True
    entity_description: DeviceRoomDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: DeviceRoomDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{description.key}"
        self._attr_name = grouped_entity_name(
            coordinator,
            description.resource_path,
            localize(coordinator.hass.config.language, *ROOM_LABEL),
        )

    def _readings(self) -> dict[str, Resource]:
        """The room and device lists, held over a short cloud blip."""
        readings: dict[str, Resource] = {}
        for path in (rrc.ZONE_LIST, rrc.DEVICE_LIST):
            snapshot = held_snapshot(self.coordinator, path)
            if snapshot is not None and snapshot.available:
                readings[path] = snapshot.resource
        return readings

    def _reading(self) -> Resource | None:
        # X12: a reading held over a short cloud blip stays current.
        snapshot = held_snapshot(
            self.coordinator, self.entity_description.resource_path
        )
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    def _options_map(self) -> dict[str, int]:
        return room_options(self._readings())

    @property
    def available(self) -> bool:
        # X12: kept over a short cloud blip (a change during it is refused
        # unsent); unavailable once the hold ends.
        return (
            cloud_usable(self.coordinator)
            and room_offered(self._reading())
            and movable(self._readings(), self.entity_description.resource_path)
            and bool(self._options_map())
        )

    @property
    def options(self) -> list[str]:
        return list(self._options_map())

    @property
    def current_option(self) -> str | None:
        room = current_room(self._reading())
        return next(
            (label for label, number in self._options_map().items() if number == room),
            None,
        )

    async def async_select_option(self, option: str) -> None:
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        number = self._options_map().get(option)
        resource = self._reading()
        if (
            number is None
            or not room_offered(resource)
            or not movable(self._readings(), self.entity_description.resource_path)
        ):
            raise _invalid("select_option_unavailable")
        assert resource is not None
        if (reason := room_refusal(resource, number)) is not None:
            raise _invalid(reason)
        if current_room(resource) == number:
            return  # already in that room: nothing is sent
        follow_up = tuple(
            path for path in (rrc.DEVICE_LIST,) if path in self.coordinator.resources
        )
        await async_write_single_value(
            self.coordinator,
            resource,
            number,
            lambda reading: current_room(reading) == number,
            follow_up=follow_up,
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )


def _invalid(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _track_rooms(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, async_add_entities, build_rooms, RrcDeviceRoom
    )


def _track_names(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(
        entry, coordinator, async_add_entities, build_names, RrcDeviceName
    )


TRACKERS: Mapping[Platform, Tracker] = MappingProxyType(
    {Platform.SELECT: _track_rooms, Platform.TEXT: _track_names}
)
