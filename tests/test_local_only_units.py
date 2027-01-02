"""Local single entities keep their unit across sources (OA-11c, plan 3.16)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.local_only_sensor import (
    local_only_unique_id,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from tests.test_local_only import COMPRESSOR, coordinator_with, number, track


def _unitless(path: str, value: float) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue"),
    )


async def _entity(hass: HomeAssistant, reading, stored: str | None):
    coordinator = coordinator_with(hass, [reading])
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", COMPRESSOR),
        config_entry=coordinator.config_entry,
    ).entity_id
    if stored is not None:
        registry.async_update_entity_options(entity_id, DOMAIN, {"native_unit": stored})
    (entity,) = track(coordinator)
    entity.registry_entry = registry.async_get(entity_id)
    return coordinator, entity


@pytest.mark.parametrize(
    ("stored", "unit", "device_class", "state_class"),
    [
        ("W", "W", SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT),
        ("°C", None, None, SensorStateClass.MEASUREMENT),
        (None, None, None, SensorStateClass.MEASUREMENT),
    ],
)
async def test_a_reading_of_the_cloud_without_unit_takes_the_stored_unit(
    hass: HomeAssistant,
    stored: str | None,
    unit: str | None,
    device_class: SensorDeviceClass | None,
    state_class: SensorStateClass | None,
) -> None:
    """OA-11c-S06 (OA-U-24, plan 3.16; M-14): a local single entity the
    local access registered shows a cloud reading without a unit (the Open
    Web API as its second source) with the unit stored with its last
    reading, where that unit fits the quantity: same unit, device class and
    state class. A stored unit of another quantity, or none, is not taken:
    the reading is not shown, as before (the state class of a reviewed
    reading does not depend on the unit)."""
    coordinator, entity = await _entity(
        hass, number(COMPRESSOR, 810.0, unit="W"), stored
    )
    coordinator.local_selection._runtime.observations.clear()
    resource = _unitless(COMPRESSOR, 800.0)
    coordinator.resources[COMPRESSOR] = resource
    coordinator.data[COMPRESSOR] = ResourceSnapshot(resource, True, datetime.now(UTC))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert entity.extra_state_attributes == {"source": "cloud"}
    assert entity.native_value == (800.0 if unit is not None else None)
    assert entity.native_unit_of_measurement == unit
    assert entity.device_class == device_class
    assert entity.state_class == state_class
    await coordinator.async_shutdown()


async def test_a_local_reading_without_unit_does_not_take_the_stored_unit(
    hass: HomeAssistant,
) -> None:
    """OA-11c-S07 (OA-U-24, plan 3.16): the rule is for another source than
    the registering one; a local reading without a unit stays as before
    (another quantity: not shown), also with a stored unit."""
    coordinator, entity = await _entity(hass, number(COMPRESSOR, 810.0, unit=None), "W")
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    # 0f no. 26: under a cloud a reading only the local access has names it.
    assert entity.extra_state_attributes == {"source": "local"}
    assert entity.native_value is None
    assert entity.native_unit_of_measurement is None
    assert entity.device_class is None
    await coordinator.async_shutdown()
