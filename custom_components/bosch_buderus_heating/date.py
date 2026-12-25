"""Date controls: the energy price reminder of a hybrid plant (R-04).

Only where the plant reports ``/heatSources/hybrid/reminderDate`` as a
writable text; disabled by default. A new date is at the earliest tomorrow,
like the apps, written once as ``yyyy-MM-dd`` and read back; then the
reminder switch is read again (``hybrid_settings``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from homeassistant.components.date import DateEntity, DateEntityDescription
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import BoschBuderusConfigEntry
from .const import DOMAIN
from .control import track_control_entities
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .hybrid_controls import REMINDER_DATE_PATH
from .hybrid_settings import (
    FOLLOW_UP,
    REMINDER_DATE_KEY,
    date_offered,
    date_refusal,
    reminder_date,
)
from .platform_scope import PlatformScope, setup_platform
from .pointt import Resource
from .single_value_write import async_write_single_value
from .writes import ControlContext


@dataclass(frozen=True, kw_only=True)
class ReminderDateDescription(DateEntityDescription):
    resource_path: str


# Writes already run one at a time per gateway under the write lock.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BoschBuderusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    setup_platform(entry, Platform.DATE, async_add_entities, _setup_entities)


def _setup_entities(
    entry: PlatformScope,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    for coordinator in entry.coordinators:
        track_control_entities(
            entry, coordinator, async_add_entities, descriptions, ReminderDate
        )


def descriptions(
    resources: Mapping[str, Resource], context: ControlContext | None = None
) -> tuple[ReminderDateDescription, ...]:
    """The reminder date where the plant reports it as a writable text."""
    if not date_offered(resources.get(REMINDER_DATE_PATH)):
        return ()
    return (
        ReminderDateDescription(
            key="heatSources:hybrid:reminderDate",
            resource_path=REMINDER_DATE_PATH,
            translation_key=REMINDER_DATE_KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        ),
    )


class ReminderDate(CoordinatorEntity[BoschBuderusDataUpdateCoordinator], DateEntity):
    """The date of the energy price reminder; one confirmed write per change."""

    _attr_has_entity_name = True
    entity_description: ReminderDateDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: ReminderDateDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = (
            f"{coordinator.gateway.gateway_id}:{description.key}:control"
        )

    def _reading(self) -> Resource | None:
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

    @property
    def available(self) -> bool:
        return cloud_usable(self.coordinator) and date_offered(self._reading())

    @property
    def native_value(self) -> date | None:
        resource = self._reading()
        return reminder_date(resource.value) if resource is not None else None

    async def async_set_value(self, value: date) -> None:
        resource = self._reading()
        if not date_offered(resource):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        assert resource is not None
        if (reason := date_refusal(value, dt_util.now().date())) is not None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=reason
            )
        await async_write_single_value(
            self.coordinator,
            resource,
            value.isoformat(),
            lambda reading: reminder_date(reading.value) == value,
            follow_up=FOLLOW_UP[REMINDER_DATE_PATH],
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )
