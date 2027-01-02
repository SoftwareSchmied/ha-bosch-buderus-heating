"""L-19, R-10: the zone of a radio device of a ConnectKey zone controller as
a selection (disabled by default).

Offered for every ``/devices/deviceN/zoneId`` the gateway reports as
writable, on a K30/K40 gateway that lists its zones (``/zones/list``), never
on a room controller. The options are the listed zones with their names
(``zone_settings.zone_options``). A change reads the value fresh first and
is refused, with nothing sent, when the gateway shows another zone by then;
it is sent once and read back, never repeated. The circuit of the device
(``assignedHC``) is read again after it, so the assignment of the zones to
the heating circuits (``circuit_controls.zoned_circuits``) follows at once.
Writes need the cloud access. Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control_presentation import control_name
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .pointt import Resource
from .resource_catalog import resource_name
from .single_value_write import async_write_single_value
from .writes import ControlContext
from .zone_settings import (
    ASSIGNMENT_KEY,
    DEVICE_ZONE,
    assignment_offered,
    assignment_refusal,
    current_zone,
    zone_options,
)


@dataclass(frozen=True, kw_only=True)
class ZoneAssignmentDescription(SelectEntityDescription):
    resource_path: str


def descriptions(
    resources: Mapping[str, Resource],
    context: ControlContext | None = None,
    *,
    k30_k40: bool = True,
) -> tuple[ZoneAssignmentDescription, ...]:
    """A selection per writable zone assignment of a zone controller."""
    if not k30_k40 or (context is not None and context.rrc_plant):
        return ()
    if not zone_options(resources):
        return ()
    return tuple(
        ZoneAssignmentDescription(
            key=f"{path.strip('/').replace('/', ':')}:control",
            resource_path=path,
            translation_key=ASSIGNMENT_KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
            icon="mdi:floor-plan",
        )
        for path, resource in sorted(resources.items())
        if DEVICE_ZONE.fullmatch(path) and assignment_offered(resource)
    )


class ZoneAssignmentSelect(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], SelectEntity
):
    """The zone of one radio device; one confirmed write per change."""

    _attr_has_entity_name = True
    entity_description: ZoneAssignmentDescription

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: ZoneAssignmentDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        path = description.resource_path
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{description.key}"
        self._attr_name = control_name(
            coordinator,
            path,
            resource_name(path, language=coordinator.hass.config.language),
        )

    def _fresh(self, path: str) -> Resource | None:
        snapshot = held_snapshot(self.coordinator, path)
        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return None
        return snapshot.resource

    def _readings(self) -> dict[str, Resource]:
        return {
            path: snapshot.resource
            for path, snapshot in (self.coordinator.data or {}).items()
            if snapshot.available
        }

    @property
    def _options_map(self) -> dict[str, int]:
        return zone_options(self._readings())

    @property
    def available(self) -> bool:
        return (
            cloud_usable(self.coordinator)
            and assignment_offered(self._fresh(self.entity_description.resource_path))
            and bool(self._options_map)
        )

    @property
    def options(self) -> list[str]:
        return list(self._options_map)

    @property
    def current_option(self) -> str | None:
        zone = current_zone(self._fresh(self.entity_description.resource_path))
        return next(
            (label for label, number in self._options_map.items() if number == zone),
            None,
        )

    async def async_select_option(self, option: str) -> None:
        number = self._options_map.get(option)
        resource = self._fresh(self.entity_description.resource_path)
        if number is None or not assignment_offered(resource):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="select_option_unavailable"
            )
        assert resource is not None
        if (reason := assignment_refusal(resource, number)) is not None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=reason
            )
        root = self.entity_description.resource_path.rsplit("/", 1)[0]
        follow_up = tuple(
            path
            for path in (f"{root}/assignedHC",)
            if path in self.coordinator.resources
        )
        await async_write_single_value(
            self.coordinator,
            resource,
            number,
            lambda reading: current_zone(reading) == number,
            follow_up=follow_up,
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(
            self.coordinator, self.entity_description.resource_path
        )
