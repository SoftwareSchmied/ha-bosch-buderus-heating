"""iCom temperatures reported without a unit keep their cadence (X68).

An iCom gateway may report its temperatures without ``unitOfMeasure``; its
sensors read them in °C. The polling group, the validity and the targets of
the climate and the hot water entity use the same reading: a room or supply
temperature stays in the 60-second group (never the hourly one of an
unexpected schema), and the setpoints show. On a K30/K40 nothing changes.
Every value is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate.const import HVACMode

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
    with_icom_unit,
)
from tests.ha_test_helpers import MockConfigEntry

UNITLESS_LIVE = (
    "/heatingCircuits/hc1/roomtemperature",
    "/heatingCircuits/hc1/actualSupplyTemperature",
    "/system/sensors/temperatures/supply_t1",
    "/system/sensors/temperatures/return",
    "/system/sensors/temperatures/chimney",
    "/system/sensors/temperatures/supply_t1_setpoint",
    "/system/sensors/outdoorTemperatures/t1",
)


def unitless(path: str, value: float = 21.5, *, writable: bool = False) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", writable=writable),
    )


def with_unit(resource: Resource, unit: str = "C") -> Resource:
    from dataclasses import replace

    return replace(resource, metadata=replace(resource.metadata, unit=unit))


@pytest.mark.parametrize("path", UNITLESS_LIVE)
def test_an_icom_reading_without_a_unit_is_polled_like_one_in_celsius(path) -> None:
    reading = unitless(path)
    expected = poll_group(with_unit(reading))
    assert expected is not PollGroup.HOURLY
    assert poll_group(reading, icom=True) is expected
    # Other gateways: a temperature without a unit is an unexpected schema.
    assert poll_group(reading) is PollGroup.HOURLY


def test_the_implied_unit_keeps_a_reported_one() -> None:
    reading = with_unit(unitless("/system/sensors/temperatures/return"), "F")
    assert with_icom_unit(reading) is reading
    other = unitless("/heatingCircuits/hc1/someOtherValue")
    assert with_icom_unit(other) is other


def _coordinator(hass, device_type: str | None, *readings: Resource):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": ["gateway"]}
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway", device_type=device_type), entry
    )
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in readings}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    coordinator.last_update_success = True

    async def bulk(gateway, paths):
        return tuple(
            BatchItemResult(gateway, path, 200, coordinator.resources[path])
            for path in paths
        )

    client.get_resources_bulk.side_effect = bulk
    return coordinator, client


@pytest.mark.parametrize(
    ("device_type", "group"), [("icom", PollGroup.FAST), ("k40", PollGroup.HOURLY)]
)
async def test_the_polling_plan_and_validity_follow_the_implied_unit(
    hass, device_type, group
) -> None:
    """A real cycle reads the unitless room temperature in its group; its
    validity follows that group's interval."""
    room = unitless("/heatingCircuits/hc1/roomtemperature")
    coordinator, client = _coordinator(hass, device_type, room)
    coordinator._rebuild_poll_groups()
    assert room.path in coordinator._paths_by_group.get(group, ())
    assert coordinator.polling_group(room) is group
    assert coordinator.scheduled_interval(room.path) == (
        True,
        coordinator._poll_intervals[group],
    )
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    requested = {
        path
        for call in client.get_resources_bulk.await_args_list
        for path in call[0][1]
    }
    assert room.path in requested
    await coordinator.async_shutdown()


def _climate(hass, device_type: str | None):
    from custom_components.bosch_buderus_heating.heating_climate import (
        HeatingCircuitClimate,
    )
    from tests.test_heating_controls import scalar

    root = "/heatingCircuits/hc1"
    readings = (
        scalar(root + "/operationMode", "auto", options=("manual", "auto")),
        scalar(root + "/manualRoomSetpoint", 19),
        unitless(root + "/roomtemperature", 20.5),
        unitless(root + "/currentRoomSetpoint", 21.0),
    )
    coordinator, _ = _coordinator(hass, device_type, *readings)
    entity = HeatingCircuitClimate(coordinator, root)
    entity.hass = hass
    return coordinator, entity


@pytest.mark.parametrize(("device_type", "shown"), [("icom", 21.0), ("k40", None)])
async def test_the_auto_target_of_an_icom_climate_shows_without_a_unit(
    hass, device_type, shown
) -> None:
    coordinator, entity = _climate(hass, device_type)
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.native_target_temperature == shown
    assert entity.native_current_temperature == (20.5 if shown else None)
    await coordinator.async_shutdown()


async def test_an_icom_auto_target_outside_the_plausible_range_is_none(hass) -> None:
    coordinator, entity = _climate(hass, "icom")
    path = "/heatingCircuits/hc1/currentRoomSetpoint"
    hot = unitless(path, 250.0)
    coordinator.data[path] = ResourceSnapshot(hot, True, datetime.now(UTC))
    assert entity.native_target_temperature is None
    await coordinator.async_shutdown()


@pytest.mark.parametrize(("device_type", "shown"), [("icom", 52.0), ("k40", None)])
async def test_the_hot_water_target_of_an_icom_gateway_shows_without_a_unit(
    hass, device_type, shown
) -> None:
    from custom_components.bosch_buderus_heating.pointt_water_heater import (
        PointTWaterHeater,
    )

    root = "/dhwCircuits/dhw1"
    mode = Resource(
        root + "/operationMode",
        value="high",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=True,
            allowed_values=("off", "high", "low"),
        ),
    )
    coordinator, _ = _coordinator(
        hass,
        device_type,
        mode,
        unitless(root + "/actualTemp", 48.5),
        unitless(root + "/currentSetpoint", 52.0),
    )
    heater = PointTWaterHeater(coordinator, root)
    heater.hass = hass
    assert heater.native_target_temperature == shown
    assert heater.native_current_temperature == (48.5 if shown else None)
    await coordinator.async_shutdown()
