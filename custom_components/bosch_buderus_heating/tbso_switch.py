"""The SmartGrid tariff optimisation (TBSO) of an iCom gateway as a switch (R-29).

A configuration entity of the system, disabled by default, only where the
gateway reports ``/application/tbso/enable`` as writable with an ``on`` and
an ``off`` value (in any case). Off is always possible. On only with a
chosen tariff and while every heating circuit reads exactly ``manual``; the
tariff and every heating circuit mode are read again in the same request as
the switch, and nothing is sent otherwise (``tbso_policy``). The switch
never changes a heating circuit and never writes the tariff number.
Expected, untested on a real installation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .control import async_set_control, track_entity_once
from .coordinator import Freshness
from .device import device_info_for_resource
from .held_readings import controls_usable
from .icom_profile import is_icom_gateway
from .pointt import Resource
from .tbso_policy import (
    CIRCUITS_NOT_MANUAL,
    PATH,
    SWITCH_POLICY,
    circuit_modes,
    switch_on_refusal,
    wire_value,
)
from .variable_tariff import TARIFF_ID_PATH, tariff_enabled
from .writes import assess_control, context_of

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceInfo
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .platform_scope import DiscoveryLifecycle

UNIQUE_SUFFIX = "application:tbso:enable:control"


def _current(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> Resource | None:
    snapshot = coordinator.display_snapshot(path)
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
        or snapshot.resource.path != path
    ):
        return None
    return snapshot.resource


def offered(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """An iCom gateway reports the switch as writable with both values."""
    if not is_icom_gateway(coordinator.gateway):
        return False
    resource = _current(coordinator, PATH)
    if resource is None:
        return False
    assessment = assess_control(resource, context_of(coordinator))
    return (
        assessment.eligible
        and assessment.policy is SWITCH_POLICY
        and wire_value(resource, on=True) is not None
        and wire_value(resource, on=False) is not None
    )


class TariffOptimisationSwitch(
    CoordinatorEntity["BoschBuderusDataUpdateCoordinator"], SwitchEntity
):
    """Switch the SmartGrid tariff optimisation on or off."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "tbso_enable"

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{UNIQUE_SUFFIX}"

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, PATH)

    @property
    def available(self) -> bool:
        return (
            controls_usable(self.coordinator)
            and offered(self.coordinator)
            and self.is_on is not None
        )

    @property
    def is_on(self) -> bool | None:
        return tariff_enabled(_current(self.coordinator, PATH))

    async def async_turn_on(self, **kwargs: Any) -> None:
        del kwargs
        resource = _current(self.coordinator, PATH)
        value = wire_value(resource, on=True)
        if resource is None or value is None:
            raise _refused("write_validation_failed")
        # Every heating circuit the gateway reports, with a current reading.
        circuits = circuit_modes(self.coordinator.resources)
        readings = {
            path: reading
            for path in (TARIFF_ID_PATH, *circuits)
            if (reading := _current(self.coordinator, path)) is not None
        }
        if (reason := switch_on_refusal(readings, circuits)) is not None:
            raise _refused(reason)
        if len(readings) != len(circuits) + 1:
            raise _refused(CIRCUITS_NOT_MANUAL)
        # Read again with the switch; the rule checks the live values.
        await async_set_control(
            self.coordinator,
            PATH,
            value,
            SWITCH_POLICY,
            fresh=tuple(readings.values()),
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        del kwargs
        value = wire_value(_current(self.coordinator, PATH), on=False)
        if value is None:
            raise _refused("write_validation_failed")
        await async_set_control(self.coordinator, PATH, value, SWITCH_POLICY)


def _refused(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def track_tariff_optimisation_switch(
    entry: DiscoveryLifecycle,
    coordinator: BoschBuderusDataUpdateCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switch once an iCom gateway offers it (or it is registered)."""
    registry = er.async_get(coordinator.hass)
    unique_id = f"{coordinator.gateway.gateway_id}:{UNIQUE_SUFFIX}"

    def ready() -> bool:
        return (
            offered(coordinator)
            or registry.async_get_entity_id("switch", DOMAIN, unique_id) is not None
        )

    def create() -> TariffOptimisationSwitch:
        return TariffOptimisationSwitch(coordinator)

    track_entity_once(entry, coordinator, async_add_entities, ready, create)
