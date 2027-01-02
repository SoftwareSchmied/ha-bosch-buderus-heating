"""R-16: the room name entities of an RRC room controller (``rrc_zone_names``).

One text entity per room whose name the controller reports as writable,
disabled by default, a configuration entity of the room's device.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

from homeassistant.components.text import TextEntity, TextEntityDescription, TextMode
from homeassistant.const import EntityCategory, Platform
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control import cloud_down_error, refused_error, track_rrc_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource, grouped_entity_name
from .held_readings import cloud_usable, held_snapshot
from .i18n import localize
from .platform_scope import DiscoveryLifecycle
from .pointt import (
    AuthenticationError,
    PointTError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from .rrc_events import MAX_NAME_BYTES
from .rrc_platforms import Tracker
from .rrc_zone_names import (
    CHANGED,
    INVALID,
    async_write_name,
    is_name_path,
    shown_name,
    writable_name,
)
from .write_policies import ContractRejected, ControlContext
from .writes import WriteBusy

TRANSLATION_KEY: Final = "rrc_room_name"


@dataclass(frozen=True, kw_only=True)
class RoomNameDescription(TextEntityDescription):
    resource_path: str


def build_names(
    resources: Mapping[str, Resource], _context: ControlContext
) -> tuple[RoomNameDescription, ...]:
    """A text entity per room name the controller reports writable."""
    return tuple(
        RoomNameDescription(
            key=f"{path.strip('/').replace('/', ':')}:text",
            resource_path=path,
            translation_key=TRANSLATION_KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
            mode=TextMode.TEXT,
            native_min=1,
            native_max=MAX_NAME_BYTES,
            icon="mdi:form-textbox",
        )
        for path, resource in sorted(resources.items())
        if is_name_path(path) and writable_name(resource)
    )


class RrcRoomName(CoordinatorEntity[BoschBuderusDataUpdateCoordinator], TextEntity):
    """The name of one room; one confirmed write per change."""

    _attr_has_entity_name = True
    entity_description: RoomNameDescription
    # The refusals of a write.
    _invalid_key: str = INVALID
    _changed_key: str = CHANGED

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: RoomNameDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key.removesuffix(':text')}"
            ":control"
        )
        # Named after its room like the room's other entities, so the rooms'
        # name entities never share one entity ID.
        self._attr_name = grouped_entity_name(
            coordinator,
            description.resource_path,
            self._label(coordinator.hass.config.language),
        )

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

    @staticmethod
    def _label(language: str) -> str:
        """The name of the entity in the user's language."""
        return localize(language, "Raumname", "Room name")

    @property
    def available(self) -> bool:
        # X12: kept over a short cloud blip like every control (a change
        # during it is refused unsent); unavailable once the hold ends.
        return cloud_usable(self.coordinator) and writable_name(self._reading())

    @property
    def native_value(self) -> str | None:
        return shown_name(self._reading())

    async def async_set_value(self, value: str) -> None:
        if (down := cloud_down_error(self.coordinator)) is not None:
            raise down
        resource = self._reading()
        if resource is None:
            raise _invalid(self._changed_key)
        try:
            await async_write_name(
                self.coordinator,
                resource,
                value,
                invalid=self._invalid_key,
                changed=self._changed_key,
            )
        except ContractRejected as err:
            raise _invalid(err.reason) from err
        except WriteValidationError as err:
            raise _invalid(self._changed_key) from err
        except WriteNotConfirmed as err:
            raise _failed("write_not_confirmed") from err
        except WriteBusy as err:
            raise _failed("write_busy") from err
        except WriteRefused as err:
            raise refused_error(err) from err
        except AuthenticationError as err:
            raise _failed("write_authentication_failed") from err
        except RateLimited as err:
            raise _failed("write_rate_limited") from err
        except PointTError as err:
            raise _failed("write_failed") from err

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )


def _invalid(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _failed(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def _track_names(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    track_rrc_entities(entry, coordinator, async_add_entities, build_names, RrcRoomName)


TRACKERS: Mapping[Platform, Tracker] = MappingProxyType({Platform.TEXT: _track_names})
