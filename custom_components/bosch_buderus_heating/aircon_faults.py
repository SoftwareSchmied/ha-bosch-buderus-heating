"""Notifications of an air conditioner on a PointT gateway (P01.7, L-19).

The unit's ``/notifications`` list is read along in its bulk request and goes
through the same fault tracker as a heating system's. Two entities appear
once the list has answered: the binary sensor "System fault" (problem class)
and the event entity "System notifications". A unit that answers 403 or 404
gets neither. Their keys start with ``airConditioning:`` so the clean-up of
heating leftovers keeps them. Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.event import EventEntity
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aircon import AirconCoordinator
from .aircon_entity import AirconEntity, track_aircon_entities
from .faults import (
    MAX_FAULT_ATTRIBUTES,
    FaultEventType,
    FaultLifecycleEvent,
    fault_code_search_url,
    fault_severity_label,
    fault_summary,
    no_active_faults_label,
)
from .platform_scope import PlatformScope

FAULT_KEY = "airConditioning:fault"
EVENT_KEY = "airConditioning:notifications"


class AirconFaultBinarySensor(AirconEntity, BinarySensorEntity):
    """On while the unit reports a fault or a critical fault."""

    _attr_translation_key = "system_fault"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: AirconCoordinator) -> None:
        super().__init__(coordinator, FAULT_KEY)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.faults.has_known_state

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.faults.active_faults)

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        tracker = self.coordinator.faults
        language = self.coordinator.hass.config.language
        faults = tracker.active_faults
        codes = sorted({item.code for item in faults if item.code is not None})
        attributes: dict[str, object] = {
            "active_fault_count": len(faults),
            "active_notification_count": len(tracker.active),
            "highest_severity": (
                tracker.highest_severity.value if tracker.highest_severity else None
            ),
            "codes": codes[:MAX_FAULT_ATTRIBUTES],
            "summary": (
                fault_summary(faults[0], language)
                if faults
                else no_active_faults_label(language)
            ),
        }
        if faults:
            attributes["highest_severity_label"] = fault_severity_label(
                faults[0].severity, language
            )
            url = next(filter(None, map(fault_code_search_url, faults)), None)
            if url is not None:
                attributes["code_search_url"] = url
        return attributes


class AirconNotificationEvent(AirconEntity, EventEntity):
    """Fires when a notification of the unit appears or ends."""

    _attr_translation_key = "system_notifications"

    def __init__(self, coordinator: AirconCoordinator) -> None:
        super().__init__(coordinator, EVENT_KEY)
        self._attr_event_types = [item.value for item in FaultEventType]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.faults.async_add_listener(self._handle_fault_event)
        )

    @property
    def available(self) -> bool:
        # An event has no value that could be outdated.
        return self.coordinator.notifications_read

    def _handle_fault_event(self, event: FaultLifecycleEvent) -> None:
        fault = event.fault
        language = self.coordinator.hass.config.language
        attributes: dict[str, str] = {
            "severity": fault.severity.value,
            "severity_label": fault_severity_label(fault.severity, language),
            "summary": fault_summary(fault, language),
            "observed_at": event.observed_at.isoformat(),
            "time_source": fault.time_source.value,
        }
        for key, value in (
            ("code", fault.code),
            ("subcode", fault.subcode),
            ("code_search_url", fault_code_search_url(fault)),
            (
                "occurred_at",
                fault.occurred_at.isoformat() if fault.occurred_at else None,
            ),
        ):
            if value is not None:
                attributes[key] = value
        self._trigger_event(event.event_type.value, attributes)
        self.async_write_ha_state()


def _entities(
    factory: Callable[[AirconCoordinator], Entity], key: str
) -> Callable[[AirconCoordinator], Iterable[tuple[str, Callable[[], Entity]]]]:
    def build(
        coordinator: AirconCoordinator,
    ) -> Iterable[tuple[str, Callable[[], Entity]]]:
        if coordinator.notifications_read:
            yield key, lambda: factory(coordinator)

    return build


def track_aircon_fault_sensor(
    scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the fault binary sensor once the unit's notifications answered."""
    track_aircon_entities(
        scope, async_add_entities, _entities(AirconFaultBinarySensor, FAULT_KEY)
    )


def track_aircon_notification_event(
    scope: PlatformScope, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the notification event once the unit's notifications answered."""
    track_aircon_entities(
        scope, async_add_entities, _entities(AirconNotificationEvent, EVENT_KEY)
    )
