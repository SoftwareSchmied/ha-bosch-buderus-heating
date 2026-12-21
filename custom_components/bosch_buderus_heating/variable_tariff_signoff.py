"""Sign off the variable tariff of a K30/K40 gateway (R-32).

A button, disabled by default, where the gateway reports the tariff
(``/system/variableTariff/tariffId``) as a writable text with a tariff
set. One press writes the empty text once, like the app; an answer with
HTTP 409 counts as taken, and the tariff is read back until it reads empty.
The integration never writes a tariff number; choosing a tariff again is
done in the app. Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import device_info_for_resource
from .held_readings import cloud_usable, held_snapshot
from .pointt import Resource
from .single_value_write import async_write_single_value
from .writes import ControlContext

PATH: Final = "/system/variableTariff/tariffId"
KEY: Final = "variable_tariff_sign_off"


def _empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def signed_off(resource: Resource) -> bool:
    """Whether a reading of the tariff shows no tariff."""
    return resource.path == PATH and _empty(resource.value)


def offered(resource: Resource | None) -> bool:
    """A writable text with a tariff set."""
    return (
        resource is not None
        and resource.path == PATH
        and resource.metadata.writable
        and resource.metadata.resource_type == "stringValue"
        and not _empty(resource.value)
    )


def descriptions(
    resources: Mapping[str, Resource], context: ControlContext | None = None
) -> tuple[ButtonEntityDescription, ...]:
    """The button where the gateway reports the tariff as a writable text."""
    resource = resources.get(PATH)
    if (
        resource is None
        or not resource.metadata.writable
        or resource.metadata.resource_type != "stringValue"
    ):
        return ()
    return (
        ButtonEntityDescription(
            key="system:variableTariff:tariffId:sign_off",
            translation_key=KEY,
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        ),
    )


class VariableTariffSignOff(
    CoordinatorEntity[BoschBuderusDataUpdateCoordinator], ButtonEntity
):
    """Sign off the variable tariff; one write per press, never repeated."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        description: ButtonEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.gateway.gateway_id}:{description.key}"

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
        return cloud_usable(self.coordinator) and offered(self._reading())

    async def async_press(self) -> None:
        resource = self._reading()
        if not offered(resource):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            )
        assert resource is not None
        await async_write_single_value(
            self.coordinator, resource, "", signed_off, accept_conflict=True
        )

    @property
    def device_info(self) -> DeviceInfo:
        return device_info_for_resource(self.coordinator, PATH)
