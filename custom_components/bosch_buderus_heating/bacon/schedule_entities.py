"""L-35: the schedule of an air purifier as a binary sensor (``schedule``)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from ..platform_scope import DiscoveryLifecycle
from .access import BaconAccess
from .entity import BaconEntity
from .schedule import active_index, offered, schedules, switched_on


class BaconPurifierSchedule(BaconEntity, BinarySensorEntity):
    """On while the schedule is switched on; disabled by default."""

    _attr_translation_key = "bacon_purifier_schedule"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _unrecorded_attributes = frozenset({"schedules"})

    def __init__(self, account: BaconAccess, serial: str) -> None:
        super().__init__(account, serial, "purifier_schedule")

    @property
    def _config(self) -> dict[str, Any] | None:
        device = self.device
        if (
            not offered(device)
            or not self.live
            or device.schedule_generation != self.account.generation
        ):
            return None
        return device.schedule

    @property
    def available(self) -> bool:
        return switched_on(self._config) is not None

    @property
    def is_on(self) -> bool | None:
        return switched_on(self._config)

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        config = self._config
        if switched_on(config) is None:
            return None
        assert config is not None
        return {
            "active_schedule": active_index(config),
            "schedules": schedules(config),
        }


def track_schedules(
    entry: DiscoveryLifecycle,
    account: BaconAccess,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the schedule once an air purifier answered it."""
    seen: set[str] = set()

    @callback
    def discover() -> None:
        additions = [
            BaconPurifierSchedule(account, serial)
            for serial, device in account.devices.items()
            if serial not in seen
            and offered(device)
            and device.schedule_generation == account.generation
            and device.schedule is not None
        ]
        seen.update(entity.serial for entity in additions)
        if additions:
            async_add_entities(additions)

    entry.async_on_unload(account.add_listener(discover))
    discover()
