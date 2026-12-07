"""Tests for dynamically generated PointT binary sensors."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusBinarySensor,
    BoschBuderusCloudControlBinarySensor,
    BoschBuderusHolidayActiveBinarySensor,
    BoschBuderusSystemFaultBinarySensor,
    async_setup_entry,
    build_binary_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.gateway_reachable import (
    GatewayReachableBinarySensor,
)
from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_ACTIVE_MODES_PATH,
    HOLIDAY_LIST_PATH,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from tests.ha_test_helpers import MockConfigEntry, device_info_dict


def _binary_sensor(
    hass: HomeAssistant,
    resource: Resource,
    *,
    value_key: str | None = None,
    available: bool = True,
) -> BoschBuderusBinarySensor:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="MX300"),
        entry,
    )
    coordinator.resources = {resource.path: resource}
    coordinator.data = {
        resource.path: ResourceSnapshot(resource, available, datetime.now(UTC))
    }
    coordinator.last_update_success = True
    description = next(
        item
        for item in build_binary_sensor_descriptions(coordinator.resources)
        if item.value_key == value_key
    )
    return BoschBuderusBinarySensor(coordinator, description)


def test_boolean_resource_is_binary_sensor_not_regular_sensor(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/system/awayMode/enabled",
        value=False,
        has_value=True,
        metadata=ResourceMetadata(resource_type="booleanValue", writable=True),
    )
    sensor = _binary_sensor(hass, resource)

    assert sensor.available
    assert sensor.is_on is False
    assert not sensor.entity_description.entity_registry_enabled_default
    assert sensor.unique_id == "gateway-one:system:awayMode:enabled"
    assert device_info_dict(sensor.device_info)["model"] == "MX300"


def test_optional_defrost_state_is_enabled_for_reported_heat_source(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/hs2/defrostActive",
        value=True,
        has_value=True,
        metadata=ResourceMetadata(resource_type="booleanValue"),
    )

    sensor = _binary_sensor(hass, resource)

    assert sensor.is_on is True
    assert sensor.entity_description.entity_registry_enabled_default
    assert sensor.unique_id == "gateway-one:heatSources:hs2:defrostActive"


def test_nested_booleans_are_split_and_follow_logical_device(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/actualHeatDemand",
        value={"active": True, "details": {"blocked": False}, "level": 2},
        has_value=True,
    )

    descriptions = build_binary_sensor_descriptions({resource.path: resource})

    assert {item.value_key for item in descriptions} == {
        "active",
        "details.blocked",
    }
    sensor = _binary_sensor(hass, resource, value_key="details.blocked")
    assert sensor.is_on is False
    assert sensor.entity_description.entity_registry_enabled_default
    assert device_info_dict(sensor.device_info)["identifiers"] == {
        (DOMAIN, "gateway-one")
    }
    assert (
        sensor.name == "Heat generator \N{EN DASH} Current heat demand Details blocked"
    )


def test_unknown_boolean_capability_remains_diagnostics_only() -> None:
    resource = Resource(
        path="/heatingCircuits/hc3/vendorStatus",
        value=True,
        has_value=True,
    )

    assert build_binary_sensor_descriptions({resource.path: resource}) == ()


async def test_platform_adds_safe_booleans_only(hass: HomeAssistant) -> None:
    safe = Resource(path="/dhwCircuits/dhw1/charge", value=True, has_value=True)
    private = Resource(path="/gateway/wifi/enabled", value=True, has_value=True)
    sensor = _binary_sensor(hass, safe)
    sensor.coordinator.resources = {safe.path: safe, private.path: private}
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(coordinators=(sensor.coordinator,), bacon=None),
        async_on_unload=Mock(),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    assert len(added) == 4
    assert isinstance(added[0], BoschBuderusSystemFaultBinarySensor)
    assert isinstance(added[1], BoschBuderusCloudControlBinarySensor)
    assert isinstance(added[2], GatewayReachableBinarySensor)
    assert isinstance(added[3], BoschBuderusBinarySensor)
    assert added[3].entity_description.resource_path == safe.path
    await sensor.coordinator.async_shutdown()


def test_unavailable_or_non_boolean_value_has_no_binary_state(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/system/awayMode/enabled",
        value=None,
        metadata=ResourceMetadata(resource_type="booleanValue"),
    )
    sensor = _binary_sensor(hass, resource, available=False)

    assert not sensor.available
    assert sensor.is_on is None


def test_malformed_initial_fault_data_never_advertises_a_healthy_state(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one"), entry
    )
    sensor = BoschBuderusSystemFaultBinarySensor(coordinator)
    path = "/notifications"
    coordinator.faults.process_resources({path: Resource(path=path)})
    assert not sensor.available
    warning = Resource(path=path, values=({"ccd": "W1", "fc": "WARNING"},))
    coordinator.faults.process_resources({path: warning})
    assert sensor.available
    assert not sensor.is_on
    coordinator.faults.process_resources({path: Resource(path=path)})
    assert not sensor.available
    coordinator.faults.process_resources({path: Resource(path=path, has_values=True)})
    assert sensor.available
    assert not sensor.is_on
    coordinator.faults.process_resources({path: Resource(path=path)})
    assert not sensor.available


def test_system_fault_binary_sensor_uses_fault_tracker(
    hass: HomeAssistant,
) -> None:
    resource = Resource(path="/notifications", values=({"ccd": 6249, "fc": "12"},))
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.last_update_success = True
    coordinator.faults.process_resources({resource.path: resource})
    sensor = BoschBuderusSystemFaultBinarySensor(coordinator)

    assert sensor.available
    assert sensor.is_on
    assert sensor.extra_state_attributes["codes"] == ["6249"]
    assert sensor.extra_state_attributes["active_fault_count"] == 1
    assert device_info_dict(sensor.device_info)["model"] == "Heating system"


async def test_platform_adds_read_only_holiday_status(hass: HomeAssistant) -> None:
    period = Resource(
        path=HOLIDAY_LIST_PATH,
        value={"start": "2026-08-01", "end": "2026-08-31"},
        has_value=True,
    )
    active = Resource(
        path=HOLIDAY_ACTIVE_MODES_PATH,
        values=("hm1",),
    )
    coordinator = _binary_sensor(
        hass, Resource(path="/system/awayMode/enabled", value=False, has_value=True)
    ).coordinator
    coordinator.resources = {item.path: item for item in (period, active)}
    now = datetime.now(UTC)
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in (period, active)
    }
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(coordinators=(coordinator,), bacon=None),
        async_on_unload=Mock(),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    holiday = next(
        item
        for item in added
        if isinstance(item, BoschBuderusHolidayActiveBinarySensor)
    )
    assert holiday.is_on
    assert holiday.extra_state_attributes["period_count"] == 1
    assert holiday.unique_id == "gateway-one:holiday_active"
    await coordinator.async_shutdown()


async def test_each_circuit_gets_its_holiday_sensor_once_known(
    hass: HomeAssistant,
) -> None:
    """P08.6: one sensor per offered heating and hot water circuit that has
    its circuit; a circuit found later gets its sensor then, once."""
    from custom_components.bosch_buderus_heating.binary_sensor import (
        BoschBuderusCircuitHolidayBinarySensor,
    )
    from custom_components.bosch_buderus_heating.holidays import (
        HOLIDAY_CONFIGURATION_PATH,
    )

    row = {
        "id": 1,
        "startDate": "2026-08-01T00:00:00",
        "endDate": "2099-08-31T00:00:00",
        "heatingMode": "OFF",
        "dhwMode": "OFF",
        "assignedTo": ["dhw1"],
        "fixTemperature": 17.0,
    }
    period = Resource(path=HOLIDAY_LIST_PATH, value=[row], has_value=True)
    configuration = Resource(
        path=HOLIDAY_CONFIGURATION_PATH,
        value={"assignedTo": {"allowedValues": ["hc1", "hc2", "dhw1", "vent1"]}},
        has_value=True,
    )
    active = Resource(path=HOLIDAY_ACTIVE_MODES_PATH, values=("hm1",))
    circuits = [
        Resource(path=path, value=1.0, has_value=True)
        for path in (
            "/heatingCircuits/hc1/actualSupplyTemperature",
            "/dhwCircuits/dhw1/actualTemp",
        )
    ]
    coordinator = _binary_sensor(
        hass, Resource(path="/system/awayMode/enabled", value=False, has_value=True)
    ).coordinator
    readings = (period, configuration, active, *circuits)
    coordinator.resources = {item.path: item for item in readings}
    now = datetime.now(UTC)
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(coordinators=(coordinator,), bacon=None),
        async_on_unload=Mock(),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    def sensors() -> dict[str, BoschBuderusCircuitHolidayBinarySensor]:
        return {
            item.circuit: item
            for item in added
            if isinstance(item, BoschBuderusCircuitHolidayBinarySensor)
        }

    # hc2 has no circuit (yet), vent1 is no heating or hot water circuit.
    assert set(sensors()) == {"hc1", "dhw1"}
    hot_water, heating = sensors()["dhw1"], sensors()["hc1"]
    assert hot_water.unique_id == "gateway-one:dhwCircuits:dhw1:holiday_active"
    assert heating.unique_id == "gateway-one:heatingCircuits:hc1:holiday_active"
    assert hot_water.translation_key == "holiday_active"
    assert hot_water.entity_registry_enabled_default
    assert hot_water.entity_category is None
    assert hot_water.is_on is True and heating.is_on is False
    # In the holiday time zone, Home Assistant's here.
    attributes = hot_water.extra_state_attributes
    assert set(attributes) == {"start", "end"}
    assert attributes["start"].startswith("2026-08-01T00:00:00")
    assert attributes["end"].startswith("2099-08-31T00:00:00")
    assert heating.extra_state_attributes == {}
    assert hot_water.available
    # Circuit 2 is found later.
    later = Resource(
        path="/heatingCircuits/hc2/actualSupplyTemperature", value=1.0, has_value=True
    )
    coordinator.resources[later.path] = later
    coordinator.async_update_listeners()
    coordinator.async_update_listeners()
    assert set(sensors()) == {"hc1", "hc2", "dhw1"}
    assert len([item for item in added if isinstance(item, type(heating))]) == 3
    # Without any holiday reading the sensors are unavailable.
    coordinator.data = {}
    assert not hot_water.available
    await coordinator.async_shutdown()


def test_only_a_fault_class_switches_on_the_system_fault(hass: HomeAssistant) -> None:
    """P01.1: a warning, a maintenance message and a notification without a
    usable class stay listed but switch on no fault; 6249 with class 12 at
    display level 4 (a real K40 fault) does."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.last_update_success = True
    sensor = BoschBuderusSystemFaultBinarySensor(coordinator)
    path = "/notifications"
    notices = Resource(
        path=path,
        values=(
            {"ccd": "5100", "fc": "15", "dlv": "8"},
            {"ccd": "5200", "fc": "19", "dlv": "8"},
            {"ccd": "5300", "dlv": "8"},
            {"ccd": "5400", "fc": "-3"},
        ),
    )
    coordinator.faults.process_resources({path: notices})
    assert sensor.available
    assert not sensor.is_on
    assert sensor.extra_state_attributes["active_notification_count"] == 4
    assert sensor.extra_state_attributes["active_fault_count"] == 0
    fault = Resource(
        path=path, values=(*notices.values, {"ccd": 6249, "fc": "12", "dlv": "4"})
    )
    coordinator.faults.process_resources({path: fault})
    assert sensor.is_on
    assert sensor.extra_state_attributes["codes"] == ["6249"]
