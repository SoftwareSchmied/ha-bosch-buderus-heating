"""Tests for dynamically generated Home Assistant sensors."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.gateway_part_number import (
    GatewayPartNumberSensor,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.models import JsonValue
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusActiveFaultsSensor,
    BoschBuderusActiveNotificationsSensor,
    BoschBuderusNextHolidaySensor,
    BoschBuderusRequestMetricSensor,
    BoschBuderusSensor,
    _energy_values,
    _measurement_attributes,
    _native_scalar,
    async_setup_entry,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry, device_info_dict
from tests.helpers.rrc_cloud import load_tree


def _sensor(
    hass: HomeAssistant,
    resource: Resource,
    *,
    value_key: str | None = None,
    available: bool = True,
) -> BoschBuderusSensor:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="MX300", firmware_version="1.2.3"),
        entry,
    )
    coordinator.resources = {resource.path: resource}
    coordinator.update_interval = None
    coordinator.data = {
        resource.path: ResourceSnapshot(resource, available, datetime.now(UTC))
    }
    coordinator.last_update_success = True
    descriptions = build_sensor_descriptions(coordinator.resources)
    description = next(item for item in descriptions if item.value_key == value_key)
    return BoschBuderusSensor(coordinator, description)


def _pressure_sensors(
    hass: HomeAssistant,
    *,
    pressure_value: float = 2.0,
    range_values: dict[str, float] | None = None,
    range_available: bool = True,
) -> tuple[BoschBuderusSensor, BoschBuderusSensor | None]:
    limits = range_values or {
        "highSystemPressure": 2.5,
        "absoluteHighPressure": 3.3,
        "lowSystemPressure": 0.0,
        "shutOfPressureThreshold": 0.6,
        "highPressureThreshold": 2.7,
        "lowPressureThreshold": 0.6,
    }
    pressure = Resource(
        path="/heatSources/systemPressure",
        value=pressure_value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="bar"),
    )
    pressure_range = Resource(
        path="/heatSources/systemPressureRange",
        values=(limits,),
        metadata=ResourceMetadata(unit="bar"),
    )
    resources = {pressure.path: pressure, pressure_range.path: pressure_range}
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="MX300"),
        entry,
    )
    coordinator.resources = resources
    now = datetime.now(UTC)
    coordinator.data = {
        pressure.path: ResourceSnapshot(pressure, True, now),
        pressure_range.path: ResourceSnapshot(pressure_range, range_available, now),
    }
    coordinator.last_update_success = True
    descriptions = build_sensor_descriptions(resources)
    pressure_sensor = BoschBuderusSensor(
        coordinator,
        next(item for item in descriptions if item.unique_key == "system_pressure"),
    )
    status_description = next(
        (item for item in descriptions if item.unique_key == "system_pressure_status"),
        None,
    )
    status_sensor = (
        BoschBuderusSensor(coordinator, status_description)
        if status_description is not None
        else None
    )
    return pressure_sensor, status_sensor


def _dew_point_sensor(
    hass: HomeAssistant,
    *,
    circuit: str = "hc1",
    room_temperature: object = 25.0,
    humidity: object = 65.0,
    temperature_available: bool = True,
    humidity_available: bool = True,
) -> BoschBuderusSensor:
    temperature = Resource(
        path=f"/heatingCircuits/{circuit}/roomtemperature",
        value=room_temperature,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    humidity_resource = Resource(
        path=f"/heatingCircuits/{circuit}/actualHumidity",
        value=humidity,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )
    resources = {
        temperature.path: temperature,
        humidity_resource.path: humidity_resource,
    }
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="MX300"),
        entry,
    )
    coordinator.resources = resources
    now = datetime.now(UTC)
    coordinator.data = {
        temperature.path: ResourceSnapshot(temperature, temperature_available, now),
        humidity_resource.path: ResourceSnapshot(
            humidity_resource, humidity_available, now
        ),
    }
    coordinator.last_update_success = True
    description = next(
        item
        for item in build_sensor_descriptions(resources)
        if item.value_kind == "dew_point"
    )
    return BoschBuderusSensor(coordinator, description)


def test_temperature_sensor_value_identity_and_device(hass: HomeAssistant) -> None:
    resource = Resource(
        path="/heatSources/actualSupplyTemperature",
        value=32.5,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    sensor = _sensor(hass, resource)

    assert sensor.available
    assert sensor.native_value == 32.5
    assert sensor.unique_id == "gateway-one:gateway:supply_temperature"
    assert (
        device_info_dict(sensor.device_info)["manufacturer"] == "Bosch Thermotechnology"
    )
    assert device_info_dict(sensor.device_info)["model"] == "MX300"


def test_optional_heat_source_power_has_safe_measurement_metadata(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/hs7/actualPower",
        value=4.2,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="kW"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == 4.2
    assert sensor.entity_description.native_unit_of_measurement == UnitOfPower.KILO_WATT
    assert sensor.entity_description.device_class is SensorDeviceClass.POWER
    assert sensor.entity_description.entity_registry_enabled_default

    watts = _sensor(
        hass,
        Resource(
            path="/heatSources/hs8/actualPower",
            value=4200.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="W"),
        ),
    )
    assert watts.entity_description.native_unit_of_measurement == UnitOfPower.WATT


@pytest.mark.parametrize(
    ("path", "unit", "expected_unit", "device_class"),
    (
        (
            "/solarCircuits/sc1/solarYield",
            "kWh",
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorDeviceClass.ENERGY,
        ),
        (
            "/dhwCircuits/dhw1/waterTotalConsumption",
            "L",
            UnitOfVolume.LITERS,
            SensorDeviceClass.WATER,
        ),
        (
            "/dhwCircuits/dhw1/volumeFlow",
            "L/min",
            UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
            SensorDeviceClass.VOLUME_FLOW_RATE,
        ),
    ),
)
def test_optional_measurements_use_home_assistant_units(
    hass: HomeAssistant,
    path: str,
    unit: str,
    expected_unit: str,
    device_class: SensorDeviceClass,
) -> None:
    sensor = _sensor(
        hass,
        Resource(
            path=path,
            value=1.5,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
        ),
    )

    assert sensor.entity_description.native_unit_of_measurement == expected_unit
    assert sensor.entity_description.device_class is device_class


@pytest.mark.parametrize(
    ("path", "unit", "expected_unit", "device_class", "state_class"),
    (
        (
            "/dhwCircuits/dhw1/sensor/atmosphericPressure",
            "hPa",
            UnitOfPressure.HPA,
            SensorDeviceClass.PRESSURE,
            SensorStateClass.MEASUREMENT,
        ),
        (
            "/heatSources/electricityTotalConsumption",
            "Wh",
            UnitOfEnergy.WATT_HOUR,
            SensorDeviceClass.ENERGY,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            "/dhwCircuits/dhw1/volumeFlow",
            "L",
            UnitOfVolume.LITERS,
            SensorDeviceClass.WATER,
            SensorStateClass.MEASUREMENT,
        ),
        (
            "/heatSources/gasTotalConsumption",
            "m³",
            UnitOfVolume.CUBIC_METERS,
            SensorDeviceClass.GAS,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            "/dhwCircuits/dhw1/waterTotalConsumption",
            "m3",
            UnitOfVolume.CUBIC_METERS,
            SensorDeviceClass.WATER,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            "/ventilation/zone1/filter/remainingTime",
            "min",
            UnitOfTime.MINUTES,
            SensorDeviceClass.DURATION,
            SensorStateClass.MEASUREMENT,
        ),
        (
            "/ventilation/zone1/filter/maxRunTime",
            "hours",
            UnitOfTime.HOURS,
            SensorDeviceClass.DURATION,
            SensorStateClass.MEASUREMENT,
        ),
        (
            "/devices/device1/rfTimeofConnectionLost",
            "seconds",
            UnitOfTime.SECONDS,
            SensorDeviceClass.DURATION,
            SensorStateClass.MEASUREMENT,
        ),
        (
            "/system/lowNoise/duration",
            "days",
            UnitOfTime.DAYS,
            SensorDeviceClass.DURATION,
            SensorStateClass.MEASUREMENT,
        ),
    ),
)
def test_extended_measurement_unit_mapping(
    path: str,
    unit: str,
    expected_unit: str,
    device_class: SensorDeviceClass,
    state_class: SensorStateClass,
) -> None:
    resource = Resource(
        path=path,
        value=1.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )

    actual_unit, actual_class, actual_state_class, scale = _measurement_attributes(
        resource, None
    )

    assert (actual_unit, actual_class, actual_state_class, scale) == (
        expected_unit,
        device_class,
        state_class,
        1.0,
    )


@pytest.mark.parametrize(
    ("path", "device_class"),
    (
        (
            "/heatingCircuits/hc1/actualHumidity",
            SensorDeviceClass.HUMIDITY,
        ),
        (
            "/zones/zone1/averageActualHumidity",
            SensorDeviceClass.HUMIDITY,
        ),
        ("/devices/device1/actualHumidity", SensorDeviceClass.HUMIDITY),
        (
            "/ventilation/zone1/maxRelativeHumidity",
            SensorDeviceClass.HUMIDITY,
        ),
        ("/devices/device1/battery", SensorDeviceClass.BATTERY),
    ),
)
def test_known_percentage_semantics_use_specific_device_class(
    path: str,
    device_class: SensorDeviceClass,
) -> None:
    resource = Resource(
        path=path,
        value=50.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )

    assert _measurement_attributes(resource, None) == (
        PERCENTAGE,
        device_class,
        SensorStateClass.MEASUREMENT,
        1.0,
    )


@pytest.mark.parametrize(
    "path",
    (
        "/heatingCircuits/hc1/pumpModulation",
        "/system/silentMode/powerReduction",
        "/devices/device1/signal",
        "/unknown/actualHumidity",
    ),
)
def test_other_percentage_resources_remain_generic(path: str) -> None:
    resource = Resource(
        path=path,
        value=50.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )

    assert _measurement_attributes(resource, None) == (
        PERCENTAGE,
        None,
        SensorStateClass.MEASUREMENT,
        1.0,
    )


def test_semantic_percentage_class_requires_percentage_unit() -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/actualHumidity",
        value=20.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )

    assert _measurement_attributes(resource, None) == (
        UnitOfTemperature.CELSIUS,
        SensorDeviceClass.TEMPERATURE,
        SensorStateClass.MEASUREMENT,
        1.0,
    )


def test_optional_string_boolean_uses_translated_on_off_enum(
    hass: HomeAssistant,
) -> None:
    sensor = _sensor(
        hass,
        Resource(
            path="/system/powerLimitation/active",
            value="on",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )

    assert sensor.entity_description.translation_key == "on_off_state"
    assert sensor.native_value == "on"


def test_optional_auxiliary_heater_mode_uses_translation(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/additionalHeater/operationMode",
        value="manual",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "manual"
    assert sensor.entity_description.translation_key == (
        "auxiliary_heater_operation_mode"
    )
    assert sensor.entity_description.options == ["off", "manual", "auto"]
    assert sensor.entity_description.entity_category is EntityCategory.DIAGNOSTIC
    assert not sensor.entity_description.entity_registry_enabled_default


def test_optional_text_defrost_state_uses_on_off_translation(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/hs3/defrostActive",
        value="on",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "on"
    assert sensor.entity_description.translation_key == "on_off_state"


def test_dynamic_circuit_uses_configured_name_and_stable_device(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc2/operationMode",
        value="auto",
        has_value=True,
    )
    sensor = _sensor(hass, resource)
    name_resource = Resource(
        path="/heatingCircuits/hc2/name", value="Obergeschoss", has_value=True
    )
    sensor.coordinator.data[name_resource.path] = ResourceSnapshot(
        name_resource, True, datetime.now(UTC)
    )
    sensor = BoschBuderusSensor(sensor.coordinator, sensor.entity_description)

    assert sensor.native_value == "auto"
    assert sensor.entity_description.device_class is SensorDeviceClass.ENUM
    assert sensor.entity_description.translation_key == "heating_circuit_operation_mode"
    assert sensor.entity_description.options == ["off", "manual", "auto"]
    assert device_info_dict(sensor.device_info)["name"] == "MX300"  # C8: no brand
    assert device_info_dict(sensor.device_info)["identifiers"] == {
        (DOMAIN, "gateway-one")
    }
    assert sensor.name == "Obergeschoss \N{EN DASH} Operation mode"


def test_unavailable_resource_retains_value_but_marks_entity_unavailable(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/overallStatus",
        value="summer_idle",
        has_value=True,
    )
    sensor = _sensor(hass, resource, available=False)

    assert not sensor.available
    assert sensor.native_value == "summer_idle"
    assert sensor.entity_description.device_class is SensorDeviceClass.ENUM
    assert sensor.entity_description.translation_key == "heating_circuit_overall_status"


def test_enum_includes_pointt_advertised_and_current_unknown_values(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/switchProgramMode",
        value="vendor_extension",
        has_value=True,
        metadata=ResourceMetadata(allowed_values=("level", "clock")),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "vendor_extension"
    assert sensor.entity_description.translation_key == (
        "heating_circuit_switch_program_mode"
    )
    assert sensor.entity_description.options == [
        "level",
        "levels",
        "absolute",
        "clock",
        "vendor_extension",
    ]


def test_absolute_switch_program_mode_is_a_known_value(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/switchProgramMode",
        value="absolute",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "absolute"
    assert sensor.entity_description.translation_key == (
        "heating_circuit_switch_program_mode"
    )
    assert sensor.entity_description.options == ["level", "levels", "absolute"]


def test_temperature_levels_switch_program_mode_is_a_known_value(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/switchProgramMode",
        value="levels",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "levels"
    assert "levels" in (sensor.entity_description.options or ())


@pytest.mark.parametrize(
    ("path", "raw_value", "expected_value"),
    [
        ("/gateway/dataProcessing/status", "IN_PROGRESS", "in_progress"),
        ("/gateway/dataProcessing/status", "COMPLETE", "completed"),
        ("/dhwCircuits/dhw1/operationMode", "HCprogram", "follow_heating_program"),
        ("/heatSources/pvContactState", "on", "active"),
        ("/heatSources/pvContactState", "off", "inactive"),
        ("/heatSources/emStatus", "activeCh", "active_ch"),
        ("/heatSources/emStatus", "activeDhw", "active_dhw"),
        ("/heatSources/emStatus", "activeEm", "active_em"),
        ("/heatSources/hs1/heatPumpType", "liquid_water", "brine_water"),
        ("/heatSources/hs1/heatPumpType", "exhaustAir_water", "exhaust_air_water"),
        ("/heatSources/hs1/heatPumpType", "water_water", "water_water"),
        ("/heatSources/hs1/type", "No_Appliance", "no_appliance"),
        ("/heatSources/hs1/type", "OilBoiler", "boiler_oil"),
        ("/heatSources/hs1/type", "GasBoiler", "boiler_gas"),
        ("/heatSources/hs1/type", "unknownBoiler", "boiler_unknown"),
        ("/heatSources/type", "GasBoiler", "boiler_gas"),
        ("/heatSources/type", "Hybrid_Gas", "hybrid_gas"),
        ("/heatSources/type", "Hybrid_Oil", "hybrid_oil"),
        ("/heatSources/type", "No_Applicance", "no_appliance"),
        ("/heatSources/type", "Hybrid", "hybrid"),
        ("/system/type", "heatpump_cascade", "heatpump_cascade"),
        ("/system/type", "eHybrid", "ehybrid"),
        ("/system/type", "hybman", "hybrid"),
        ("/system/type", "hybridBoiler", "hybrid"),
        ("/system/type", "boiler", "boiler_single"),
        (
            "/heatingCircuits/hc1/controlType",
            "roomflowtemp",
            "room_flow_temperature",
        ),
        ("/heatingCircuits/hc1/controlType", "wdcsimplified", "wdcsimplified"),
        ("/heatingCircuits/hc1/controlType", "mpc", "mpc"),
        ("/heatingCircuits/hc1/controlType", "roompower", "room_power"),
        ("/heatingCircuits/hc1/controlType", "constants", "constant"),
        (
            "/heatingCircuits/hc1/controlType",
            "valvefbcntrl",
            "valve_feedback_control",
        ),
        ("/heatingCircuits/hc1/controlType", "ISRC", "isrc"),
        ("/heatingCircuits/hc1/controlType", "vbh", "vbh"),
        ("/heatingCircuits/hc1/controlType", "external", "external"),
        (
            "/heatingCircuits/hc1/cooling/controlType",
            "rtcc_with_dewpoint",
            "rtcc_with_dewpoint",
        ),
        (
            "/heatingCircuits/hc1/cooling/controlType",
            "rtcc_no_dewpoint",
            "rtcc_no_dewpoint",
        ),
    ],
)
def test_known_pointt_enum_values_are_normalized(
    hass: HomeAssistant,
    path: str,
    raw_value: str,
    expected_value: str,
) -> None:
    resource = Resource(
        path=path,
        value=raw_value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == expected_value
    assert expected_value in (sensor.entity_description.options or ())


def test_enum_changed_after_setup_becomes_unknown_without_log_spam(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/overallStatus",
        value="summer_idle",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )
    sensor = _sensor(hass, resource)
    caplog.set_level(
        logging.WARNING,
        logger="custom_components.bosch_buderus_heating.sensor",
    )

    first_unknown = Resource(
        path=resource.path,
        value="private_vendor_state_one",
        has_value=True,
        metadata=resource.metadata,
    )
    sensor.coordinator.data = {
        resource.path: ResourceSnapshot(first_unknown, True, datetime.now(UTC))
    }

    assert sensor.native_value is None
    assert sensor.native_value is None
    assert sensor.coordinator.unknown_enum_value_count(resource.path) == 1

    second_unknown = Resource(
        path=resource.path,
        value="private_vendor_state_two",
        has_value=True,
        metadata=resource.metadata,
    )
    sensor.coordinator.data = {
        resource.path: ResourceSnapshot(second_unknown, True, datetime.now(UTC))
    }

    assert sensor.native_value is None
    assert sensor.coordinator.unknown_enum_value_count(resource.path) == 2
    assert caplog.text.count("reported an undeclared enum value") == 1
    assert "/heatingCircuits/{hc}/overallStatus" in caplog.text
    assert "private_vendor_state" not in caplog.text
    assert "gateway-one" not in caplog.text


def test_gas_boiler_heat_source_type_uses_canonical_boiler_state(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/hs1/type",
        value="gas_boiler",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )

    sensor = _sensor(hass, resource)

    assert sensor.native_value == "boiler"
    assert sensor.entity_description.options == [
        "no_appliance",
        "heatpump",
        "boiler",
        "boiler_oil",
        "boiler_gas",
        "boiler_unknown",
        "hybrid",
        "hybrid_gas",
        "hybrid_oil",
    ]


def test_enum_translates_single_value_list_resource(hass: HomeAssistant) -> None:
    resource = Resource(
        path="/system/variableTariff/supportStatus",
        values=("not_supported",),
    )

    sensor = _sensor(hass, resource, value_key="values")

    assert sensor.native_value == "not_supported"
    assert sensor.entity_description.device_class is SensorDeviceClass.ENUM
    assert sensor.entity_description.translation_key == "support_status"
    # L-45: the states of the apps first, the earlier ones kept.
    assert sensor.entity_description.options == [
        "not_supported",
        "supported",
        "active",
        "vta_gateway",
        "blocked",
        "in_evaluation",
    ]


_DEMAND_ALLOWED = ("", "ch", "dhw", "frost")
_DEMAND_ALLOWED_WIDE = (
    *_DEMAND_ALLOWED,
    "ch_heat",
    "ch_cool",
    "dhw_exclusive",
    "dhw_nonexclusive",
    "pool",
)


@pytest.mark.parametrize(
    ("values", "allowed", "expected"),
    [
        # A heat pump in the frost range reports only ``frost``.
        (("frost",), _DEMAND_ALLOWED, "frost"),
        (("",), _DEMAND_ALLOWED, "none"),
        (("dhw", "", "ch"), _DEMAND_ALLOWED, "ch_dhw"),
        (("ch_heat",), _DEMAND_ALLOWED_WIDE, "ch"),
        (("dhw_exclusive",), _DEMAND_ALLOWED_WIDE, "dhw"),
        (("dhw_nonexclusive", "ch_heat"), _DEMAND_ALLOWED_WIDE, "ch_dhw"),
        # Declared entries without a state of their own show as reported.
        (("pool",), _DEMAND_ALLOWED_WIDE, "pool"),
        (("ch_cool",), _DEMAND_ALLOWED_WIDE, "ch_cool"),
        # An active demand never shows as none: undeclared or mixed with a
        # known part, the state is unknown.
        (("pool",), _DEMAND_ALLOWED, None),
        (("ch", "pool"), _DEMAND_ALLOWED_WIDE, None),
    ],
)
def test_heat_demand_shows_every_reported_demand(
    hass: HomeAssistant,
    values: tuple[str, ...],
    allowed: tuple[str, ...],
    expected: str | None,
) -> None:
    metadata = ResourceMetadata(resource_type="arrayData", allowed_values=allowed)
    resource = Resource(
        path="/heatSources/actualHeatDemand",
        values=(),
        has_values=True,
        metadata=metadata,
    )
    sensor = _sensor(hass, resource, value_key="values")
    reported = Resource(
        path=resource.path, values=values, has_values=True, metadata=metadata
    )
    sensor.coordinator.data = {
        resource.path: ResourceSnapshot(reported, True, datetime.now(UTC))
    }

    assert sensor.native_value == expected
    assert sensor.coordinator.unknown_enum_value_count(resource.path) == (
        1 if expected is None else 0
    )


def test_heat_demand_reported_as_a_number_is_a_measurement(
    hass: HomeAssistant,
) -> None:
    """A heat demand reported as a number (here 30 %, as in the zone climate
    fixture of the ConnectKey) is a measurement with its unit, never a state of
    the demand list: Home Assistant does not add a sensor with a unit and the
    device class enum. The unique ID stays the one of the list."""
    resource = Resource(
        path="/heatSources/actualHeatDemand",
        value=30.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )
    sensor = _sensor(hass, resource, value_key="values")
    description = sensor.entity_description

    assert description.unique_key == "heatSources:actualHeatDemand:values"
    assert description.value_kind == "value"
    assert description.device_class is None
    assert description.native_unit_of_measurement == PERCENTAGE
    assert description.state_class is SensorStateClass.MEASUREMENT
    assert description.options is None
    assert description.translation_key is None
    assert sensor.native_value == 30.0


@pytest.mark.parametrize("empty", ["", " "])
def test_an_empty_text_is_no_heat_demand_option(
    hass: HomeAssistant, empty: str
) -> None:
    """X44: a device that lists an empty text among the allowed values and
    the current demands offers no empty option; the demand stays none."""
    metadata = ResourceMetadata(
        resource_type="arrayData", allowed_values=(*_DEMAND_ALLOWED, empty)
    )
    resource = Resource(
        path="/heatSources/actualHeatDemand",
        values=(empty,),
        has_values=True,
        metadata=metadata,
    )
    sensor = _sensor(hass, resource, value_key="values")
    options = sensor.entity_description.options or ()

    assert empty not in options
    assert all(option.strip() for option in options)
    assert sensor.native_value == "none"


def test_heat_demand_list_stays_a_state_without_a_unit(hass: HomeAssistant) -> None:
    """The list of demands stays the enum state, also when the device names a
    unit for it."""
    metadata = ResourceMetadata(
        resource_type="arrayData", unit="%", allowed_values=_DEMAND_ALLOWED
    )
    resource = Resource(
        path="/heatSources/actualHeatDemand",
        values=("frost",),
        has_values=True,
        metadata=metadata,
    )
    sensor = _sensor(hass, resource, value_key="values")
    description = sensor.entity_description

    assert description.unique_key == "heatSources:actualHeatDemand:values"
    assert description.value_kind == "heat_demand"
    assert description.device_class is SensorDeviceClass.ENUM
    assert description.native_unit_of_measurement is None
    assert description.state_class is None
    assert description.translation_key == "heat_demand"
    assert sensor.native_value == "frost"


@pytest.mark.parametrize(
    "raw",
    [
        {
            "id": "/heatSources/actualHeatDemand",
            "type": "stringArray",
            "values": ["ch"],
            "unitOfMeasure": "%",
        },
        {
            "id": "/system/variableTariff/supportStatus",
            "type": "stringArray",
            "values": ["supported"],
            "unitOfMeasure": "kWh",
        },
        {
            "id": "/heatingCircuits/hc1/operationMode",
            "type": "stringValue",
            "value": "auto",
            "unitOfMeasure": "C",
        },
        {
            "id": "/dhwCircuits/dhw1/operationMode",
            "type": "stringValue",
            "value": "high",
            "unitOfMeasure": "%",
        },
    ],
)
def test_a_state_from_a_list_of_options_never_has_a_unit(raw: dict[str, Any]) -> None:
    """A unit the device names for a textual reading is dropped: a sensor
    with a unit and the device class enum is one Home Assistant refuses."""
    resource = parse_resource(raw)
    descriptions = build_sensor_descriptions({resource.path: resource})

    enum = [
        item for item in descriptions if item.device_class is SensorDeviceClass.ENUM
    ]
    assert enum
    assert all(item.native_unit_of_measurement is None for item in enum)
    assert all(item.state_class is None for item in enum)


_CONTRACTS = Path(__file__).parent / "fixtures" / "contracts"


def _wire_tree(rows: object) -> dict[str, Resource] | None:
    if not isinstance(rows, list) or not rows:
        return None
    if not all(isinstance(row, dict) and "id" in row for row in rows):
        return None
    return {row["id"]: parse_resource(row) for row in rows}


def _contract_trees(relative: str) -> list[dict[str, Resource]]:
    """The resource trees of a contract fixture: its wire resources (a list,
    keyed by path, or a base of variants), each payload of its cases, or its
    stored inventory; none for another shape (devices of other protocols)."""
    data = json.loads((_CONTRACTS / relative).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return []
    items = data.get("resources")
    rows = list(items.values()) if isinstance(items, dict) else items
    if (tree := _wire_tree(rows) or _wire_tree(data.get("base"))) is not None:
        return [tree]
    if isinstance(cases := data.get("cases"), list):
        payloads = [case.get("payload") for case in cases if isinstance(case, dict)]
        return [tree for item in payloads if (tree := _wire_tree([item]))]
    if isinstance(items, dict):
        try:
            return [load_tree(relative)]
        except Exception:
            return []  # another shape (component lists)
    return []


_CONTRACT_FIXTURES = [
    relative
    for path in sorted(_CONTRACTS.rglob("*.json"))
    if _contract_trees(relative := path.relative_to(_CONTRACTS).as_posix())
]


def test_the_fixture_sweep_covers_the_contract_fixtures() -> None:
    assert len(_CONTRACT_FIXTURES) >= 35
    assert {
        "connectkey/zone-climate.json",
        "connectkey/readings.json",
        "captures/k40-cloud-2026-11-05.json",
        "icom/tbso.json",
        "rrc/ct200-shapes.json",
    } <= set(_CONTRACT_FIXTURES)


@pytest.mark.parametrize("relative", _CONTRACT_FIXTURES)
@pytest.mark.parametrize("rrc_plant", [False, True])
def test_no_sensor_of_a_fixture_has_a_unit_and_the_device_class_enum(
    relative: str, rrc_plant: bool
) -> None:
    """Every sensor built from the contract fixtures is one Home Assistant
    adds: a state from a list of options never has a unit."""
    for resources in _contract_trees(relative):
        descriptions = build_sensor_descriptions(resources, rrc_plant=rrc_plant)

        assert not [
            (item.key, item.native_unit_of_measurement)
            for item in descriptions
            if item.device_class is SensorDeviceClass.ENUM
            and item.native_unit_of_measurement is not None
        ]


def test_known_array_entities_exist_when_empty_at_startup(
    hass: HomeAssistant,
) -> None:
    demand = Resource(
        path="/heatSources/actualHeatDemand",
        metadata=ResourceMetadata(resource_type="arrayData"),
    )
    demand_sensor = _sensor(hass, demand, value_key="values")

    assert demand_sensor.native_value == "none"
    assert demand_sensor.entity_description.translation_key == "heat_demand"
    assert demand_sensor.entity_description.options == [
        "none",
        "ch",
        "dhw",
        "frost",
        "ch_dhw",
        "ch_frost",
        "dhw_frost",
        "ch_dhw_frost",
    ]

    active = Resource(
        path=demand.path,
        values=("ch", "dhw"),
        metadata=demand.metadata,
    )
    demand_sensor.coordinator.data[demand.path] = ResourceSnapshot(
        active, True, datetime.now(UTC)
    )
    assert demand_sensor.native_value == "ch_dhw"

    support = Resource(
        path="/system/variableTariff/supportStatus",
        metadata=ResourceMetadata(resource_type="arrayData"),
    )
    support_sensor = _sensor(hass, support, value_key="values")
    assert support_sensor.native_value is None
    assert support_sensor.entity_description.translation_key == "support_status"


@pytest.mark.parametrize(
    ("path", "value", "translation_key", "options"),
    [
        (
            "/heatSources/compressor/status",
            "dhw",
            "compressor_status",
            [
                "off",
                "heating",
                "cooling",
                "dhw",
                "pool",
                "pool_heat",
                "defrost",
                "alarm",
            ],
        ),
        (
            "/heatSources/Source/eHeater/status",
            "off",
            "electric_auxiliary_heater_status",
            ["off", "heating", "dhw", "pool", "pool_heat", "defrost", "alarm"],
        ),
        (
            "/system/globalSeasonOptimizer/currentMode",
            "automatic",
            "season_optimizer_mode",
            ["off", "heating", "cooling", "automatic", "forced_heat", "forced_cool"],
        ),
        (
            "/heatingCircuits/hc1/currentSuWiMode",
            "cooling",
            "heating_circuit_summer_winter_mode",
            ["off", "forced", "cooling"],
        ),
        (
            "/heatingCircuits/hc1/suWiSwitchMode",
            "cooling",
            "heating_circuit_summer_winter_switch_mode",
            ["off", "automatic", "forced", "cooling"],
        ),
        (
            "/heatingCircuits/hc1/heatCoolMode",
            "cool",
            "heating_circuit_heat_cool_mode",
            ["heat", "cool", "heat_cool"],
        ),
    ],
)
def test_hidden_status_resources_are_translated_enums(
    hass: HomeAssistant,
    path: str,
    value: str,
    translation_key: str,
    options: list[str],
) -> None:
    sensor = _sensor(
        hass,
        Resource(
            path=path,
            value=value,
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )

    assert sensor.native_value == value
    assert sensor.entity_description.translation_key == translation_key
    assert sensor.entity_description.options == options


def test_hidden_status_pointt_camel_case_is_normalized(
    hass: HomeAssistant,
) -> None:
    data_processing = _sensor(
        hass,
        Resource(
            path="/gateway/dataProcessing/status",
            value="inProgress",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )
    isrc = _sensor(
        hass,
        Resource(
            path="/system/iSRC/supportStatus",
            value="notSupportedIncompatibleController",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )
    season_optimizer = _sensor(
        hass,
        Resource(
            path="/system/globalSeasonOptimizer/currentMode",
            value="forcedCool",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )
    heat_cool_support = _sensor(
        hass,
        Resource(
            path="/heatingCircuits/hc1/heatCoolMode",
            value="heatCool",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
    )

    assert data_processing.native_value == "in_progress"
    assert "inProgress" not in data_processing.entity_description.options
    assert isrc.native_value == "not_supported_incompatible_controller"
    assert "notSupportedIncompatibleController" not in isrc.entity_description.options
    assert season_optimizer.native_value == "forced_cool"
    assert "forcedCool" not in season_optimizer.entity_description.options
    assert heat_cool_support.native_value == "heat_cool"
    assert "heatCool" not in heat_cool_support.entity_description.options


@pytest.mark.parametrize(
    ("path", "value", "expected_options"),
    [
        (
            "/heatingCircuits/hc1/overallStatus",
            "ch_enabled",
            {
                "ch_enabled",
                "ch_disabled",
                "emergency_mode",
                "floor_drying",
                "summer_idle",
                "boost",
                "away",
                "holiday",
                "cooling_manual_on",
                "cooling_manual_off",
                "heating_manual_on",
                "heating_manual_off",
                "heating_auto",
            },
        ),
        (
            "/dhwCircuits/dhw1/overallStatus",
            "manual_on_eco",
            {
                "dhw_enabled",
                "dhw_disabled",
                "auto",
                "manual_off",
                "manual_on_low",
                "manual_on_eco",
                "manual_on_high",
                "extra",
                "away",
                "holiday",
                "floor_drying",
                "td",
            },
        ),
    ],
)
def test_overall_status_values_are_complete(
    hass: HomeAssistant,
    path: str,
    value: str,
    expected_options: set[str],
) -> None:
    sensor = _sensor(hass, Resource(path=path, value=value, has_value=True))

    assert sensor.native_value == value
    assert set(sensor.entity_description.options or ()) == expected_options


def test_known_multipart_entities_survive_empty_or_partial_startup() -> None:
    working_time = Resource(
        path="/heatSources/hs1/workingTime",
        values=({"total": 3600},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    descriptions = build_sensor_descriptions({working_time.path: working_time})

    assert {item.value_key for item in descriptions} == {
        "total",
        "ch",
        "cooling",
        "dhw",
    }


@pytest.mark.parametrize("heat_source", ["hs1", "hs2", "hs3"])
@pytest.mark.parametrize("partial", [False, True])
def test_pool_start_sensor_survives_partial_startup(
    hass: HomeAssistant, heat_source: str, partial: bool
) -> None:
    path = f"/heatSources/{heat_source}/numberOfStarts"
    resource = Resource(
        path=path,
        values=({"total": 42},) if partial else (),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    sensor = _sensor(hass, resource, value_key="pool")
    unique_id = sensor.unique_id

    assert sensor.native_value is None
    assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
    assert sensor.native_unit_of_measurement is None
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC
    # C4 (revised): always created, but disabled by default.
    assert not sensor.entity_description.entity_registry_enabled_default

    updated = Resource(
        path=path,
        values=({"total": 43, "pool": 1},),
        metadata=resource.metadata,
    )
    sensor.coordinator.data[path] = ResourceSnapshot(updated, True, datetime.now(UTC))

    assert sensor.native_value == 1
    assert sensor.unique_id == unique_id
    descriptions = build_sensor_descriptions({path: updated})
    assert [item.value_key for item in descriptions].count("pool") == 1


@pytest.mark.parametrize("pool_value", [None, {}, [], 0, 17])
@pytest.mark.parametrize("available", [False, True])
def test_pool_start_values(
    hass: HomeAssistant, pool_value: JsonValue, available: bool
) -> None:
    resource = Resource(
        path="/heatSources/hs1/numberOfStarts",
        values=({"pool": pool_value},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    sensor = _sensor(hass, resource, value_key="pool", available=available)

    assert sensor.available is available
    assert sensor.native_value == (
        pool_value if available and isinstance(pool_value, int) else None
    )


def test_pointt_enum_spelling_is_normalized_only_at_ha_boundary(
    hass: HomeAssistant,
) -> None:
    resource = Resource(path="/heatSources/hs1/type", value="Heatpump", has_value=True)

    sensor = _sensor(hass, resource)

    assert resource.value == "Heatpump"
    assert sensor.native_value == "heatpump"
    assert sensor.entity_description.options == [
        "no_appliance",
        "heatpump",
        "boiler",
        "boiler_oil",
        "boiler_gas",
        "boiler_unknown",
        "hybrid",
        "hybrid_gas",
        "hybrid_oil",
    ]


def test_energy_resources_expand_and_validate_totals(hass: HomeAssistant) -> None:
    resource = Resource(
        path="/heatSources/emon/totalConsumption",
        values=(
            {"compressor": 42.58},
            {"eheater": 0},
            {"outputProduced": 98.15},
        ),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    descriptions = build_sensor_descriptions({resource.path: resource})

    assert {item.value_key for item in descriptions} == {
        "compressor",
        "eheater",
        "environmental_energy",
        "outputProduced",
        "total_electricity",
    }
    total = _sensor(hass, resource, value_key="total_electricity")
    assert total.native_value == 42.58
    assert total.extra_state_attributes == {
        "value_source": "calculated",
        "calculation": "compressor + auxiliary_heater",
    }
    assert _sensor(hass, resource, value_key="outputProduced").native_value == 98.15
    assert _sensor(
        hass, resource, value_key="environmental_energy"
    ).native_value == pytest.approx(55.57)


def test_energy_resources_prefer_direct_total_without_duplicate(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatSources/emon/totalConsumption",
        values=(
            {"electricity": 48.5},
            {"compressor": 42.58},
            {"eheater": 1.2},
            {"outputProduced": 98.15},
        ),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    descriptions = build_sensor_descriptions({resource.path: resource})

    assert [item.value_key for item in descriptions].count("total_electricity") == 1
    assert not any(item.value_key == "electricity" for item in descriptions)
    total = _sensor(hass, resource, value_key="total_electricity")
    assert total.native_value == 48.5
    assert total.extra_state_attributes == {"value_source": "direct"}


def test_environmental_energy_uses_net_total_without_false_meter_reset(
    hass: HomeAssistant,
) -> None:
    path = "/heatSources/emon/totalConsumption"
    resource = Resource(
        path=path,
        values=({"compressor": 10, "eheater": 0, "outputProduced": 20},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    sensor = _sensor(hass, resource, value_key="environmental_energy")
    assert sensor.state_class is SensorStateClass.TOTAL
    assert sensor.native_value == 10
    changed = Resource(
        path=path,
        values=({"compressor": 12, "eheater": 0, "outputProduced": 20},),
        metadata=resource.metadata,
    )
    sensor.coordinator.data[path] = ResourceSnapshot(changed, True, datetime.now(UTC))
    assert sensor.native_value == 8
    assert (
        _sensor(hass, resource, value_key="compressor").state_class
        is SensorStateClass.TOTAL_INCREASING
    )


@pytest.mark.parametrize(
    "path",
    [
        "/heatSources/emon/totalConsumption",
        "/heatSources/emon/chConsumption",
        "/heatSources/emon/dhwConsumption",
        "/heatSources/emon/coolingConsumption",
        "/heatSources/hs1/emon/totalConsumption",
    ],
)
def test_produced_heat_is_a_net_total_that_may_fall_while_defrosting(
    hass: HomeAssistant, path: str
) -> None:
    """Defrosting takes heat back from the heating water: the device's produced
    heat falls briefly (observed: 788.51 -> 787.47 kWh within 11 minutes).
    Electricity counters keep strictly increasing."""
    resource = Resource(
        path=path,
        values=({"compressor": 195.06, "eheater": 0, "outputProduced": 788.51},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    by_key = {
        item.value_key: item for item in build_sensor_descriptions({path: resource})
    }

    assert by_key["outputProduced"].state_class is SensorStateClass.TOTAL
    assert by_key["outputProduced"].device_class is SensorDeviceClass.ENERGY
    assert by_key["compressor"].state_class is SensorStateClass.TOTAL_INCREASING
    assert by_key["eheater"].state_class is SensorStateClass.TOTAL_INCREASING
    assert by_key["total_electricity"].state_class is (
        SensorStateClass.TOTAL_INCREASING
    )
    sensor = _sensor(hass, resource, value_key="outputProduced")
    assert sensor.state_class is SensorStateClass.TOTAL
    assert sensor.native_value == 788.51
    defrosted = Resource(
        path=path,
        values=({"compressor": 195.06, "eheater": 0, "outputProduced": 787.47},),
        metadata=resource.metadata,
    )
    sensor.coordinator.data[path] = ResourceSnapshot(defrosted, True, datetime.now(UTC))
    assert sensor.native_value == 787.47


def test_environmental_energy_requires_complete_non_negative_balance(
    hass: HomeAssistant,
) -> None:
    incomplete = Resource(
        path="/heatSources/emon/totalConsumption",
        values=({"compressor": 12.0}, {"outputProduced": 30.0}),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert not any(
        item.value_key == "environmental_energy"
        for item in build_sensor_descriptions({incomplete.path: incomplete})
    )

    inconsistent = Resource(
        path="/heatSources/emon/totalConsumption",
        values=(
            {"compressor": 20.0},
            {"eheater": 2.0},
            {"outputProduced": 10.0},
        ),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert (
        _sensor(hass, inconsistent, value_key="environmental_energy").native_value
        is None
    )

    rounding_edge = Resource(
        path="/heatSources/emon/totalConsumption",
        values=(
            {"compressor": 0.1},
            {"eheater": 0.2},
            {"outputProduced": 0.3},
        ),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert (
        _sensor(hass, rounding_edge, value_key="environmental_energy").native_value == 0
    )


def test_energy_resources_accept_typed_pointt_items_and_empty_startup_shape(
    hass: HomeAssistant,
) -> None:
    typed = Resource(
        path="/heatSources/emon/chConsumption",
        values=(
            {"type": "compressor", "value": 12.5},
            {"type": "eheater", "value": 1.5},
            {"type": "outputProduced", "value": 42.0},
        ),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert _sensor(hass, typed, value_key="total_electricity").native_value == 14
    assert _sensor(hass, typed, value_key="compressor").native_value == 12.5
    assert _sensor(hass, typed, value_key="eheater").native_value == 1.5
    assert _sensor(hass, typed, value_key="outputProduced").native_value == 42.0

    empty = Resource(
        path="/heatSources/emon/dhwConsumption",
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    descriptions = build_sensor_descriptions({empty.path: empty})
    assert {item.value_key for item in descriptions} == {
        "compressor",
        "eheater",
        "environmental_energy",
        "outputProduced",
        "total_electricity",
    }


def test_nested_values_and_runtime_scaling(hass: HomeAssistant) -> None:
    pressure = Resource(
        path="/heatSources/systemPressureRange",
        values=(
            {
                "highSystemPressure": 2.5,
                "absoluteHighPressure": 3.3,
                "lowSystemPressure": 0.0,
                "shutOfPressureThreshold": 0.6,
                "highPressureThreshold": 2.7,
                "lowPressureThreshold": 0.6,
            },
        ),
        metadata=ResourceMetadata(unit="bar"),
    )
    descriptions = build_sensor_descriptions({pressure.path: pressure})
    assert {item.value_key for item in descriptions} == {
        "highSystemPressure",
        "absoluteHighPressure",
        "lowSystemPressure",
        "shutOfPressureThreshold",
        "highPressureThreshold",
        "lowPressureThreshold",
    }
    assert all(
        item.entity_category is EntityCategory.DIAGNOSTIC for item in descriptions
    )
    assert _sensor(hass, pressure, value_key="lowPressureThreshold").native_value == 0.6

    runtime = Resource(
        path="/heatSources/hs1/workingTime",
        values=({"total": 3600},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert all(
        item.entity_category is EntityCategory.DIAGNOSTIC
        for item in build_sensor_descriptions({runtime.path: runtime})
    )
    assert _sensor(hass, runtime, value_key="total").native_value == 1.0


def test_system_pressure_exposes_validated_limits_and_derived_status(
    hass: HomeAssistant,
) -> None:
    pressure_sensor, status_sensor = _pressure_sensors(hass)

    assert pressure_sensor.extra_state_attributes == {
        "technical_minimum_bar": 0.0,
        "shutdown_pressure_bar": 0.6,
        "normal_minimum_bar": 0.6,
        "normal_maximum_bar": 2.5,
        "upper_pressure_limit_bar": 2.7,
        "absolute_maximum_bar": 3.3,
    }
    assert status_sensor is not None
    assert status_sensor.available
    assert status_sensor.native_value == "normal"
    assert status_sensor.name == (
        "Heat generator \N{EN DASH} System pressure status (calculated)"
    )
    assert status_sensor.entity_description.translation_key == "pressure_status"

    now = datetime.now(UTC)
    for pressure, expected in (
        (0.6, "critical_low"),
        (0.7, "normal"),
        (2.5, "high"),
        (2.69, "high"),
        (2.7, "critical_high"),
        (3.4, "critical_high"),
    ):
        resource = Resource(
            path="/heatSources/systemPressure", value=pressure, has_value=True
        )
        status_sensor.coordinator.data[resource.path] = ResourceSnapshot(
            resource, True, now
        )
        assert status_sensor.native_value == expected

    low_range = {
        "highSystemPressure": 2.5,
        "absoluteHighPressure": 3.3,
        "lowSystemPressure": 0.0,
        "shutOfPressureThreshold": 0.4,
        "highPressureThreshold": 2.7,
        "lowPressureThreshold": 0.6,
    }
    _, low_status_sensor = _pressure_sensors(
        hass, pressure_value=0.5, range_values=low_range
    )
    assert low_status_sensor is not None
    assert low_status_sensor.native_value == "low"


def test_pressure_status_requires_complete_plausible_limits(
    hass: HomeAssistant,
) -> None:
    incomplete = {
        "highSystemPressure": 2.5,
        "absoluteHighPressure": 3.3,
        "lowSystemPressure": 0.0,
        "shutOfPressureThreshold": 0.6,
        "highPressureThreshold": 2.7,
    }
    pressure_sensor, status_sensor = _pressure_sensors(hass, range_values=incomplete)
    assert pressure_sensor.extra_state_attributes is None
    assert status_sensor is None

    implausible = {**incomplete, "lowPressureThreshold": 2.8}
    pressure_sensor, status_sensor = _pressure_sensors(hass, range_values=implausible)
    assert pressure_sensor.extra_state_attributes is None
    assert status_sensor is None


def test_pressure_status_becomes_unavailable_with_range_resource(
    hass: HomeAssistant,
) -> None:
    pressure_sensor, status_sensor = _pressure_sensors(hass, range_available=False)

    assert pressure_sensor.extra_state_attributes is None
    assert status_sensor is not None
    assert not status_sensor.available
    assert status_sensor.native_value is None


def test_calculated_dew_point_uses_same_circuit_measurements(
    hass: HomeAssistant,
) -> None:
    sensor = _dew_point_sensor(hass)

    assert sensor.available
    assert sensor.native_value == pytest.approx(17.96)
    assert sensor.name == "Heating circuit 1 \N{EN DASH} Dew point (calculated)"
    assert sensor.unique_id == ("gateway-one:heatingCircuits:hc1:calculated_dew_point")
    assert sensor.entity_description.device_class is SensorDeviceClass.TEMPERATURE
    assert sensor.entity_description.state_class is SensorStateClass.MEASUREMENT
    assert (
        sensor.entity_description.native_unit_of_measurement
        is UnitOfTemperature.CELSIUS
    )
    assert sensor.entity_description.suggested_display_precision == 1
    assert sensor.extra_state_attributes == {
        "source_room_temperature_c": 25.0,
        "source_relative_humidity_percent": 65.0,
        "calculation_method": "magnus",
        "magnus_a": 17.62,
        "magnus_b_c": 243.12,
    }


def test_calculated_dew_point_uses_localized_german_name(
    hass: HomeAssistant,
) -> None:
    hass.config.language = "de"

    sensor = _dew_point_sensor(hass)

    assert sensor.name == "Heizkreis 1 \N{EN DASH} Taupunkt (berechnet)"


def test_calculated_dew_point_is_created_for_each_complete_circuit() -> None:
    resources: dict[str, Resource] = {}
    for circuit in ("hc1", "hc2"):
        temperature = Resource(
            path=f"/heatingCircuits/{circuit}/roomtemperature",
            value=21.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
        )
        humidity = Resource(
            path=f"/heatingCircuits/{circuit}/actualHumidity",
            value=50.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
        )
        resources[temperature.path] = temperature
        resources[humidity.path] = humidity

    descriptions = tuple(
        item
        for item in build_sensor_descriptions(resources)
        if item.value_kind == "dew_point"
    )

    assert [item.unique_key for item in descriptions] == [
        "heatingCircuits:hc1:calculated_dew_point",
        "heatingCircuits:hc2:calculated_dew_point",
    ]
    assert [item.secondary_resource_path for item in descriptions] == [
        "/heatingCircuits/hc1/actualHumidity",
        "/heatingCircuits/hc2/actualHumidity",
    ]


def test_calculated_dew_point_requires_both_valid_capabilities() -> None:
    temperature = Resource(
        path="/heatingCircuits/hc1/roomtemperature",
        value=25.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    humidity = Resource(
        path="/heatingCircuits/hc1/actualHumidity",
        value=65.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )
    other_circuit_humidity = Resource(
        path="/heatingCircuits/hc2/actualHumidity",
        value=55.0,
        has_value=True,
        metadata=humidity.metadata,
    )
    wrong_unit = Resource(
        path=humidity.path,
        value=65.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )

    for resources in (
        {temperature.path: temperature},
        {
            temperature.path: temperature,
            other_circuit_humidity.path: other_circuit_humidity,
        },
        {temperature.path: temperature, wrong_unit.path: wrong_unit},
    ):
        assert not any(
            item.value_kind == "dew_point"
            for item in build_sensor_descriptions(resources)
        )


def test_calculated_dew_point_follows_input_availability(
    hass: HomeAssistant,
) -> None:
    sensor = _dew_point_sensor(hass, humidity_available=False)

    assert not sensor.available
    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None


def test_calculated_dew_point_rejects_invalid_runtime_value(
    hass: HomeAssistant,
) -> None:
    sensor = _dew_point_sensor(hass, humidity=0.0)

    assert sensor.available
    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None


def test_entity_categories_follow_home_assistant_sections() -> None:
    resources = {
        item.path: item
        for item in (
            Resource(
                path="/system/sensors/temperatures/outdoor_t1",
                value=12.3,
                has_value=True,
            ),
            Resource(path="/system/awayMode/enabled", value="off", has_value=True),
            Resource(
                path="/heatingCircuits/hc1/maxFlowTemp",
                value=40,
                has_value=True,
            ),
            Resource(
                path="/heatSources/hs1/supplyFlowCondenserTemp",
                value=28.3,
                has_value=True,
            ),
        )
    }

    descriptions = {
        item.resource_path: item for item in build_sensor_descriptions(resources)
    }
    assert (
        descriptions["/system/sensors/temperatures/outdoor_t1"].entity_category is None
    )
    assert (
        descriptions["/system/awayMode/enabled"].entity_category
        is EntityCategory.DIAGNOSTIC
    )
    assert not descriptions["/system/awayMode/enabled"].entity_registry_enabled_default
    assert (
        descriptions["/heatingCircuits/hc1/maxFlowTemp"].entity_category
        is EntityCategory.DIAGNOSTIC
    )
    assert (
        descriptions["/heatSources/hs1/supplyFlowCondenserTemp"].entity_category
        is EntityCategory.DIAGNOSTIC
    )


def test_configured_names_are_decoded_and_empty_resources_are_skipped(
    hass: HomeAssistant,
) -> None:
    encoded_name = Resource(
        path="/dhwCircuits/dhw1/name",
        value="AFcAYQByAG0AdwBhAHMAcwBlAHI=",
        has_value=True,
    )
    assert _sensor(hass, encoded_name).native_value == "Warmwasser"

    empty_program = Resource(
        path="/heatingCircuits/hc1/switchPrograms/A",
        metadata=ResourceMetadata(resource_type="switchProgram", writable=True),
    )
    assert build_sensor_descriptions({empty_program.path: empty_program}) == ()

    empty_name = Resource(path="/heatingCircuits/hc1/name", has_value=True)
    assert build_sensor_descriptions({empty_name.path: empty_name}) == ()


def test_value_helpers_reject_unsafe_or_non_scalar_values() -> None:
    resource = Resource(
        path="/heatSources/emon/totalConsumption",
        metadata=ResourceMetadata(resource_type="emonValue"),
        values=(
            "ignored",
            {"boolean": True, "text": "4", "negative": -1, "nan": float("nan")},
            {"valid": 4},
        ),
    )

    assert _energy_values(resource) == {"valid": 4.0}
    assert _native_scalar(True) is None
    assert _native_scalar([1]) is None
    assert _native_scalar(32767.0) is None
    assert _native_scalar(float("inf")) is None
    assert _native_scalar("heating") == "heating"


def test_boolean_values_are_reserved_for_binary_sensors() -> None:
    resource = Resource(
        path="/system/awayMode/enabled",
        value=False,
        has_value=True,
        metadata=ResourceMetadata(resource_type="booleanValue"),
    )

    assert build_sensor_descriptions({resource.path: resource}) == ()


def test_structured_values_do_not_raise_while_rendering_labels(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path="/heatingCircuits/hc1/temperatureLevels",
        values=({"periods": ["06:00", "22:00"]},),
    )

    assert _sensor(hass, resource, value_key="values").native_value == (
        "{'periods': ['06:00', '22:00']}"
    )


def test_system_info_is_sanitized_opt_in_diagnostic(hass: HomeAssistant) -> None:
    resource = Resource(
        path="/system/info",
        values=(
            {
                "ProductName": "Controller",
                "Ver": "1.2.3",
                "ModuleSerialNumber": "module-123",
                "Tok": "must-never-be-exposed",
                "Unknown": "ignored",
            },
            "ignored",
        ),
        metadata=ResourceMetadata(resource_type="systeminfo"),
    )
    sensor = _sensor(hass, resource)

    assert sensor.native_value == "Controller · Version 1.2.3"
    assert sensor.entity_description.entity_category is EntityCategory.DIAGNOSTIC
    assert not sensor.entity_description.entity_registry_enabled_default
    assert sensor.extra_state_attributes == {
        "modul_1_produktname": "Controller",
        "modul_1_modul_seriennummer": "module-123",
        "modul_1_version": "1.2.3",
    }


def test_system_info_text_is_bounded_and_has_a_fallback(
    hass: HomeAssistant,
) -> None:
    long_modules = Resource(
        path="/system/info",
        values=tuple(
            {"ProductName": f"Module {index} " + "x" * 100, "Ver": "1.0"}
            for index in range(5)
        ),
        metadata=ResourceMetadata(resource_type="systeminfo"),
    )
    state = _sensor(hass, long_modules).native_value
    assert isinstance(state, str)
    assert len(state) <= 255
    assert "weitere" in state

    empty = Resource(
        path="/system/info",
        values=("ignored",),
        metadata=ResourceMetadata(resource_type="systeminfo"),
    )
    assert _sensor(hass, empty).native_value == "Keine Module erkannt"


def test_identity_values_are_available_as_disabled_diagnostics() -> None:
    resources = {
        path: Resource(path=path, value=value, has_value=True)
        for path, value in (
            ("/gateway/serialId", "serial"),
            ("/gateway/uuid", "uuid"),
            ("/system/country", "DE"),
        )
    }

    descriptions = build_sensor_descriptions(resources)

    assert {item.resource_path for item in descriptions} == set(resources)
    assert all(
        item.entity_category is EntityCategory.DIAGNOSTIC
        and not item.entity_registry_enabled_default
        for item in descriptions
    )


async def test_platform_adds_every_discovered_safe_scalar(
    hass: HomeAssistant,
) -> None:
    safe = Resource(path="/system/brand", value="Buderus", has_value=True)
    private = Resource(path="/gateway/wifi/ssid", value="secret", has_value=True)
    sensor = _sensor(hass, safe)
    sensor.coordinator.resources = {safe.path: safe, private.path: private}
    entry = SimpleNamespace(
        entry_id="entry-one",
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(
            bacon=None,
            client=SimpleNamespace(metrics=RequestMetrics()),
            coordinators=(sensor.coordinator,),
        ),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    # B-08: the part number of the gateway joins them (disabled, read once).
    assert len(added) == 7
    assert sum(isinstance(entity, GatewayPartNumberSensor) for entity in added) == 1
    metric_sensors = [
        entity
        for entity in added
        if isinstance(entity, BoschBuderusRequestMetricSensor)
    ]
    assert len(metric_sensors) == 3
    assert all(
        not entity.entity_description.entity_registry_enabled_default
        and entity.entity_description.entity_category is EntityCategory.DIAGNOSTIC
        and entity.device_info is None
        for entity in metric_sensors
    )
    metrics_by_key = {
        entity.entity_description.key: entity for entity in metric_sensors
    }
    assert metrics_by_key["pointt_api_requests_total"].native_value == 0
    assert metrics_by_key["pointt_api_requests_last_hour"].native_value == 0
    assert metrics_by_key["pointt_api_response_time_last_hour"].native_value is None
    assert (
        metrics_by_key["pointt_api_requests_total"].extra_state_attributes[
            "requests_successful"
        ]
        == 0
    )
    assert (
        metrics_by_key["pointt_api_requests_last_hour"].extra_state_attributes[
            "requests_by_type"
        ]
        == {}
    )
    assert (
        metrics_by_key["pointt_api_response_time_last_hour"].extra_state_attributes[
            "successful_response_time_samples"
        ]
        == 0
    )
    assert any(isinstance(entity, BoschBuderusActiveFaultsSensor) for entity in added)
    assert any(
        isinstance(entity, BoschBuderusActiveNotificationsSensor) for entity in added
    )
    dynamic = next(entity for entity in added if isinstance(entity, BoschBuderusSensor))
    assert dynamic.entity_description.resource_path == safe.path


async def test_next_holiday_sensor_exposes_upcoming_period(
    hass: HomeAssistant,
) -> None:
    holiday = Resource(
        path="/holidayMode/list",
        value=[
            {
                "start": "2099-08-25T01:45:00+02:00",
                "end": "2099-09-01T01:45:00+02:00",
            }
        ],
        has_value=True,
    )
    coordinator = _sensor(
        hass, Resource(path="/system/brand", value="Buderus", has_value=True)
    ).coordinator
    coordinator.resources = {holiday.path: holiday}
    coordinator.data = {
        holiday.path: ResourceSnapshot(holiday, True, datetime.now(UTC))
    }
    entry = SimpleNamespace(
        entry_id="entry-one",
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(
            bacon=None,
            client=SimpleNamespace(metrics=RequestMetrics()),
            coordinators=(coordinator,),
        ),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    next_holiday = next(
        entity for entity in added if isinstance(entity, BoschBuderusNextHolidaySensor)
    )
    assert next_holiday.available
    assert next_holiday.native_value == datetime.fromisoformat(
        "2099-08-25T01:45:00+02:00"
    )
    assert next_holiday.extra_state_attributes == {
        "end": "2099-09-01T01:45:00+02:00",
        "active": False,
        "all_day": False,
    }
    assert next_holiday.unique_id == "gateway-one:next_holiday"
    assert device_info_dict(next_holiday.device_info)["model"] == "MX300"


def test_unknown_scalar_capability_remains_diagnostics_only() -> None:
    unknown = Resource(
        path="/heatSources/vendorSpecificEfficiency",
        value=98.5,
        has_value=True,
    )

    assert build_sensor_descriptions({unknown.path: unknown}) == ()


def test_fault_count_sensors_expose_bounded_details(hass: HomeAssistant) -> None:
    resource = Resource(
        path="/notifications",
        values=(
            {"ccd": 6249, "fc": "12"},
            {"ccd": "W1", "fc": "WARNING"},
        ),
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.last_update_success = True
    coordinator.faults.process_resources({resource.path: resource})

    faults = BoschBuderusActiveFaultsSensor(coordinator)
    notifications = BoschBuderusActiveNotificationsSensor(coordinator)

    assert faults.available
    assert faults.native_value == 1
    assert faults.extra_state_attributes["faults"][0]["code"] == "6249"
    assert notifications.native_value == 2
    assert notifications.extra_state_attributes["severity_counts"] == {
        "fault": 1,
        "warning": 1,
    }
    assert device_info_dict(notifications.device_info)["model"] == "Heating system"


def test_default_policy_enables_user_values_and_keeps_technical_values_opt_in() -> None:
    resources = {
        item.path: item
        for item in (
            Resource(
                path="/heatSources/actualSupplyTemperature",
                value=35.0,
                has_value=True,
            ),
            Resource(
                path="/heatSources/hs1/workingTime",
                values=({"total": 3600},),
            ),
            Resource(
                path="/gateway/versionFirmware",
                value="1.2.3",
                has_value=True,
            ),
            Resource(
                path="/heatingCircuits/hc1/manualRoomSetpoint",
                value=20.0,
                has_value=True,
                metadata=ResourceMetadata(writable=True),
            ),
        )
    }

    descriptions = {
        item.resource_path: item for item in build_sensor_descriptions(resources)
    }
    assert descriptions[
        "/heatSources/actualSupplyTemperature"
    ].entity_registry_enabled_default
    assert descriptions["/heatSources/hs1/workingTime"].entity_registry_enabled_default
    assert not descriptions["/gateway/versionFirmware"].entity_registry_enabled_default
    assert not descriptions[
        "/heatingCircuits/hc1/manualRoomSetpoint"
    ].entity_registry_enabled_default


@pytest.mark.parametrize("value", [0, 1234, 1234.0])
def test_global_start_counter_sensor_on_gateway_without_hs_starts(
    hass: HomeAssistant, value: int | float
) -> None:
    path = "/heatSources/numberOfStarts"
    global_counter = Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
    )
    descriptions = build_sensor_descriptions({path: global_counter})
    assert len(descriptions) == 1
    description = descriptions[0]
    assert description.resource_path == path
    assert description.value_key is None
    assert description.state_class == SensorStateClass.TOTAL_INCREASING
    assert description.entity_category == EntityCategory.DIAGNOSTIC
    assert description.entity_registry_enabled_default
    sensor = _sensor(hass, global_counter)
    assert sensor.native_value == value


def test_global_start_counter_retained_when_per_source_starts_exist() -> None:
    global_counter = Resource(
        path="/heatSources/numberOfStarts",
        value=1234,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
    )
    source_counter = Resource(
        path="/heatSources/hs1/numberOfStarts",
        values=({"total": 1234},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    descriptions = build_sensor_descriptions(
        {global_counter.path: global_counter, source_counter.path: source_counter}
    )
    assert any(item.resource_path == global_counter.path for item in descriptions)
    assert any(
        item.resource_path == source_counter.path and item.value_key == "total"
        for item in descriptions
    )


def test_global_start_counter_retained_for_non_emon_per_source_starts() -> None:
    global_counter = Resource(
        path="/heatSources/numberOfStarts",
        value=1234,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
    )
    source_counter = Resource(
        path="/heatSources/hs1/numberOfStarts",
        value=1234,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
    )
    descriptions = build_sensor_descriptions(
        {global_counter.path: global_counter, source_counter.path: source_counter}
    )
    assert any(item.resource_path == global_counter.path for item in descriptions)
    assert any(
        item.resource_path == source_counter.path and item.value_key is None
        for item in descriptions
    )
    assert len({item.unique_key for item in descriptions}) == 2


def test_a_partial_energy_collection_shows_only_its_parts(
    hass: HomeAssistant,
) -> None:
    """Registered from a complete collection, read later without the
    consumption parts: derived values show nothing, without an error."""
    complete = Resource(
        path="/heatSources/emon/totalConsumption",
        values=({"compressor": 12.0}, {"eheater": 1.0}, {"outputProduced": 40.0}),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    partial = Resource(
        path="/heatSources/emon/totalConsumption",
        values=({"outputProduced": 41.0},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    assert {
        item.value_key for item in build_sensor_descriptions({partial.path: partial})
    } == {"outputProduced"}
    values = {}
    for key in (
        "outputProduced",
        "compressor",
        "total_electricity",
        "environmental_energy",
    ):
        sensor = _sensor(hass, complete, value_key=key)
        sensor.coordinator.data = {
            partial.path: ResourceSnapshot(partial, True, datetime.now(UTC))
        }
        values[key] = sensor.native_value
    assert values == {
        "outputProduced": 41.0,
        "compressor": None,
        "total_electricity": None,
        "environmental_energy": None,
    }


# ------------------------------------------------------------- P02 (0.9.3)

OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
AIR_QUALITY = "/ventilation/zone1/maxIndoorAirQuality"
VENTILATION_HUMIDITY = "/ventilation/zone1/maxRelativeHumidity"


def _reading(path: str, value: object, unit: str | None = "C") -> Resource:
    raw: dict[str, Any] = {"id": path, "type": "floatValue", "value": value}
    if unit is not None:
        raw["unitOfMeasure"] = unit
    return parse_resource(raw)


def _family_sensor(
    hass: HomeAssistant, resource: Resource, device_type: str
) -> BoschBuderusSensor:
    """A sensor of a gateway of the given device type ("icom" or a K40)."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type=device_type), entry
    )
    coordinator.resources = {resource.path: resource}
    coordinator.update_interval = None
    coordinator.data = {
        resource.path: ResourceSnapshot(resource, True, datetime.now(UTC))
    }
    coordinator.last_update_success = True
    (description,) = (
        item
        for item in build_sensor_descriptions(
            coordinator.resources, icom=device_type == "icom"
        )
        if item.resource_path == resource.path
    )
    return BoschBuderusSensor(coordinator, description)


@pytest.mark.parametrize("device_type", ["MX400", "icom", "rrc2"])
@pytest.mark.parametrize(
    "path",
    [OUTDOOR, "/heatingCircuits/hc1/roomtemperature", "/dhwCircuits/dhw1/actualTemp"],
)
@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (-3276.8, None),
        (3276.7, None),
        (-32768, None),
        (32767, None),
        (-3276.6, -3276.6),
        (-50, -50),
        (85, 85),
    ],
)
def test_temperature_placeholders_are_unknown(
    hass: HomeAssistant, device_type: str, path: str, value: float, shown
) -> None:
    """F-02: on every gateway; the entity stays available, its state unknown."""
    if device_type == "icom" and shown is not None and not -100 <= shown <= 200:
        shown = None  # L-28: outside the plausible range of an iCom gateway
    sensor = _family_sensor(hass, _reading(path, value), device_type)
    assert sensor.available
    assert sensor.native_value == shown
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS


@pytest.mark.parametrize(
    ("path", "value", "shown"),
    [
        (AIR_QUALITY, -1, None),
        (AIR_QUALITY, 65535, None),
        (AIR_QUALITY, 0, 0),
        (AIR_QUALITY, 1100, 1100),
        (AIR_QUALITY, 65534, 65534),
        (VENTILATION_HUMIDITY, 255, None),
        (VENTILATION_HUMIDITY, -1, None),
        (VENTILATION_HUMIDITY, 100.5, None),
        (VENTILATION_HUMIDITY, 0, 0),
        (VENTILATION_HUMIDITY, 100, 100),
    ],
)
def test_ventilation_placeholders_are_unknown(
    hass: HomeAssistant, path: str, value: float, shown
) -> None:
    """F-02: the air quality and the humidity of a ventilation zone; the
    entity, its name and its default activation stay as before."""
    unit = "ppm" if path == AIR_QUALITY else "%"
    sensor = _family_sensor(hass, _reading(path, value, unit), "MX400")
    plain = _family_sensor(hass, _reading(path, 50, unit), "MX400")
    assert sensor.available
    assert sensor.native_value == shown
    assert sensor.entity_description == plain.entity_description


@pytest.mark.parametrize(
    ("value", "shown"), [(32767, 32767), (-32768, -32768), (32767.0, None)]
)
def test_a_power_of_32767_is_no_temperature_placeholder(
    hass: HomeAssistant, value: float, shown
) -> None:
    """F-02: a reading that is no temperature keeps its earlier rule (a
    decimal 32767 was no reading before and stays so)."""
    resource = _reading("/heatSources/hs1/actualPower", value, "W")
    assert _family_sensor(hass, resource, "MX400").native_value == shown


def test_an_unknown_temperature_placeholder_is_unknown(hass: HomeAssistant) -> None:
    resource = _reading("/heatSources/hs1/newSensorTemperature", -3276.8)
    sensor = _family_sensor(hass, resource, "MX400")
    assert sensor.entity_description.value_kind == "unknown_number"
    assert sensor.native_value is None
    sensor.coordinator.data[resource.path] = ResourceSnapshot(
        _reading(resource.path, 21.5), True, datetime.now(UTC)
    )
    assert sensor.native_value == 21.5


def test_a_dew_point_from_a_placeholder_is_unknown(hass: HomeAssistant) -> None:
    # The calculation takes room temperatures from -45 to 60 °C only.
    assert _dew_point_sensor(hass, room_temperature=-3276.8).native_value is None
    assert _dew_point_sensor(hass, room_temperature=25.0).native_value is not None


@pytest.mark.parametrize("unit", ["Watt", "w", "W"])
def test_power_unit_spellings(hass: HomeAssistant, unit: str) -> None:
    """S-10: "w" and "Watt" are watts."""
    path = "/heatSources/compressor/powerElecActual"
    sensor = _family_sensor(hass, _reading(path, 1250, unit), "MX400")
    watts = _family_sensor(hass, _reading(path, 1250, "W"), "MX400")
    assert sensor.native_unit_of_measurement == UnitOfPower.WATT
    assert sensor.device_class is SensorDeviceClass.POWER
    assert sensor.entity_description == watts.entity_description
    assert sensor.native_value == 1250
    assert _measurement_attributes(_reading(path, 1, unit), None)[:3] == (
        UnitOfPower.WATT,
        SensorDeviceClass.POWER,
        SensorStateClass.MEASUREMENT,
    )


@pytest.mark.parametrize(("unit", "native"), [("Celsius", "°C"), ("Fahrenheit", "°F")])
def test_temperature_unit_spellings(hass: HomeAssistant, unit: str, native) -> None:
    """S-10: "Celsius" and "Fahrenheit"."""
    sensor = _family_sensor(hass, _reading(OUTDOOR, 12.5, unit), "MX400")
    assert sensor.native_unit_of_measurement == native
    assert sensor.device_class is SensorDeviceClass.TEMPERATURE
    assert sensor.state_class is SensorStateClass.MEASUREMENT
    assert sensor.native_value == 12.5


@pytest.mark.parametrize(
    ("path", "unit", "value", "icom", "other"),
    [
        (OUTDOOR, "C", 250, None, 250),
        (OUTDOOR, "C", -101, None, -101),
        (OUTDOOR, "C", 200, 200, 200),
        (OUTDOOR, "C", -100, -100, -100),
        (OUTDOOR, "F", 400, None, 400),
        (OUTDOOR, "F", 390, 390, 390),
        ("/dhwCircuits/dhw1/sensor/exhaustFlueGasTemperature", "C", 250, 250, 250),
        ("/system/sensors/temperatures/chimney", "C", 250, 250, 250),
        ("/solarCircuits/sc1/collectorTemperature", "C", 250, 250, 250),
        ("/solarCircuits/sc1/collectorTemperature", "C", -101, None, -101),
        ("/heatSources/systemPressure", "bar", 25, None, 25),
        ("/heatSources/systemPressure", "bar", -0.5, None, -0.5),
        ("/heatSources/systemPressure", "bar", 2, 2, 2),
        ("/heatSources/systemPressure", "mbar", 2000, 2000, 2000),
        ("/heatSources/actualModulation", "%", -1, None, -1),
        ("/heatSources/actualModulation", "%", 0, 0, 0),
    ],
)
def test_the_plausible_range_applies_only_to_icom_gateways(
    hass: HomeAssistant, path: str, unit: str, value: float, icom, other
) -> None:
    """L-28: an iCom gateway shows a reading outside its range as unknown;
    a K40 (cloud) shows it as before."""
    icom_sensor = _family_sensor(hass, _reading(path, value, unit), "icom")
    k40_sensor = _family_sensor(hass, _reading(path, value, unit), "MX400")
    assert icom_sensor.available and k40_sensor.available
    assert icom_sensor.native_value == icom
    assert k40_sensor.native_value == other
    assert icom_sensor.entity_description == k40_sensor.entity_description


@pytest.mark.parametrize(
    "path",
    [
        OUTDOOR,
        "/heatingCircuits/hc1/roomtemperature",
        "/heatingCircuits/hc1/actualSupplyTemperature",
        "/system/sensors/temperatures/supply_t1",
        "/dhwCircuits/dhw1/actualTemp",
        "/heatSources/returnTemperature",
    ],
)
def test_icom_temperatures_without_a_unit_are_celsius(
    hass: HomeAssistant, path: str
) -> None:
    """S-10: an iCom gateway's temperature without a unit is °C, with the
    device class and the state class of a temperature."""
    sensor = _family_sensor(hass, _reading(path, 21.5, None), "icom")
    description = sensor.entity_description
    assert description.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert description.device_class is SensorDeviceClass.TEMPERATURE
    assert description.state_class is SensorStateClass.MEASUREMENT
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert sensor.native_value == 21.5
    # The placeholder and the range use the implied unit as well.
    for value in (-3276.8, 250):
        sensor.coordinator.data[path] = ResourceSnapshot(
            _reading(path, value, None), True, datetime.now(UTC)
        )
        assert sensor.native_value is None, value


def test_an_icom_chimney_placeholder_without_a_unit_is_unknown(
    hass: HomeAssistant,
) -> None:
    """F-02, S-10: the chimney is exempt from the range, not from the
    placeholders, also without a unit."""
    path = "/system/sensors/temperatures/chimney"
    sensor = _family_sensor(hass, _reading(path, 250, None), "icom")
    assert sensor.native_value == 250
    sensor.coordinator.data[path] = ResourceSnapshot(
        _reading(path, -3276.8, None), True, datetime.now(UTC)
    )
    assert sensor.native_value is None


@pytest.mark.parametrize(
    ("path", "device_type"),
    [
        ("/solarCircuits/sc1/collectorTemperature", "icom"),
        (OUTDOOR, "MX400"),
        ("/heatSources/actualSupplyTemperature", "MX400"),
    ],
)
def test_other_temperatures_without_a_unit_keep_none(
    hass: HomeAssistant, path: str, device_type: str
) -> None:
    """S-10: outside the iCom list, and on every other gateway, a missing unit
    stays missing."""
    resource = _reading(path, 21.5, None)
    descriptions = build_sensor_descriptions(
        {path: resource}, icom=device_type == "icom"
    )
    assert all(item.native_unit_of_measurement is None for item in descriptions)
    assert all(
        item.device_class is not SensorDeviceClass.TEMPERATURE for item in descriptions
    )


async def test_platform_reads_icom_temperatures_without_a_unit_in_celsius(
    hass: HomeAssistant,
) -> None:
    """S-10: the platform passes the gateway's family on, at start and for a
    reading recovered later."""
    outdoor = _reading(OUTDOOR, 4.5, None)
    sensor = _family_sensor(hass, outdoor, "icom")
    coordinator = sensor.coordinator
    entry = SimpleNamespace(
        entry_id="entry-one",
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(
            bacon=None,
            client=SimpleNamespace(metrics=RequestMetrics()),
            coordinators=(coordinator,),
        ),
    )
    added: list[object] = []

    await async_setup_entry(hass, entry, added.extend)

    def unit_of(path: str) -> str | None:
        (found,) = (
            entity
            for entity in added
            if isinstance(entity, BoschBuderusSensor)
            and entity.entity_description.resource_path == path
        )
        return found.entity_description.native_unit_of_measurement

    assert unit_of(OUTDOOR) == UnitOfTemperature.CELSIUS
    supply = _reading("/heatSources/actualSupplyTemperature", 35.0, None)
    coordinator.data = {
        **coordinator.data,
        supply.path: ResourceSnapshot(supply, True, datetime.now(UTC)),
    }
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert unit_of(supply.path) == UnitOfTemperature.CELSIUS


def test_the_notification_list_marks_history_and_display_levels(
    hass: HomeAssistant,
) -> None:
    """P01.2: history entries are listed after the current ones, marked, and
    counted apart; the state counts the current ones only."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.last_update_success = True
    resource = Resource(
        path="/notifications",
        values=(
            {"ccd": "4712", "fc": "3", "dlv": "4", "act": "H"},
            {"ccd": "5100", "fc": "15", "dlv": "8", "act": "X"},
        ),
    )
    coordinator.faults.process_resources({resource.path: resource})
    notifications = BoschBuderusActiveNotificationsSensor(coordinator)
    faults = BoschBuderusActiveFaultsSensor(coordinator)
    assert notifications.native_value == 1
    assert faults.native_value == 0
    attributes = notifications.extra_state_attributes
    assert attributes["history_count"] == 1
    assert attributes["severity_counts"] == {"warning": 1}
    current, history = attributes["faults"]
    assert (current["code"], current["state"], current["display_level"]) == (
        "5100",
        "active",
        "user",
    )
    assert current["unknown_act"] == "X"
    assert (history["code"], history["state"], history["display_level"]) == (
        "4712",
        "history",
        "installer",
    )
    assert "unknown_act" not in history
    assert attributes["status"] == "Warning (code 5100)"
    # Only history: no current notification is named.
    only_history = Resource(
        path="/notifications",
        values=({"ccd": "4712", "fc": "3", "dlv": "4", "act": "H"},),
    )
    coordinator.faults.process_resources({only_history.path: only_history})
    coordinator.faults.process_resources({only_history.path: only_history})
    attributes = notifications.extra_state_attributes
    assert notifications.native_value == 0
    assert attributes["status"] == "No active faults"
    assert [item["state"] for item in attributes["faults"]] == ["history"]


@pytest.mark.parametrize(("value", "shown"), [(48.5, 48.5), (-3276.8, None)])
def test_solar_tank_temperature_is_a_temperature_sensor(
    hass: HomeAssistant, value: float, shown
) -> None:
    """The tank temperature of a solar circuit: a named, enabled temperature
    sensor; a placeholder is unknown (the shared placeholder rule)."""
    path = "/solarCircuits/sc1/dhwTankTemperature"
    sensor = _family_sensor(hass, _reading(path, value), "MX400")
    description = sensor.entity_description
    assert description.device_class is SensorDeviceClass.TEMPERATURE
    assert description.entity_registry_enabled_default
    assert sensor.native_unit_of_measurement == UnitOfTemperature.CELSIUS
    assert sensor.unique_id == "gateway-one:solarCircuits:sc1:dhwTankTemperature"
    assert sensor.available
    assert sensor.native_value == shown


def _text(path: str, value: object, allowed: tuple[str, ...] = ()) -> Resource:
    raw: dict[str, Any] = {"id": path, "type": "stringValue", "value": value}
    if allowed:
        raw["allowedValues"] = list(allowed)
    return parse_resource(raw)


ACTIVE_HEAT_SOURCE = "/heatSources/hybrid/activeHeatSource"
_TRANSLATED_ENUMS = (
    "hybrid_active_heat_source",
    "ventilation_fan_level",
    "low_noise_mode",
)


@pytest.mark.parametrize(
    ("value", "state"),
    [
        ("heatpump_only", "heatpump_only"),
        ("appliance_only", "appliance_only"),
        ("both", "both"),
        ("none", "none"),
        ("unknown", "unknown"),
        # Home Assistant state keys are lower case: these two are renamed.
        ("additionalHeater_only", "additional_heater_only"),
        ("heatpump_and_additionalHeater", "heatpump_and_additional_heater"),
        # A value without a translation stays as reported.
        ("foo", "foo"),
    ],
)
def test_active_heat_source_has_translated_states(
    hass: HomeAssistant, value: str, state: str
) -> None:
    sensor = _family_sensor(hass, _text(ACTIVE_HEAT_SOURCE, value), "MX400")
    description = sensor.entity_description
    assert description.translation_key == "hybrid_active_heat_source"
    assert description.device_class is SensorDeviceClass.ENUM
    assert description.entity_registry_enabled_default
    assert sensor.native_value == state
    assert state in sensor.options


@pytest.mark.parametrize("value", [1, 2.5, ["heatpump_only"]])
def test_active_heat_source_that_is_no_text_has_no_states(
    hass: HomeAssistant, value: object
) -> None:
    raw: dict[str, Any] = {"id": ACTIVE_HEAT_SOURCE, "type": "floatValue"}
    if isinstance(value, list):
        raw = {"id": ACTIVE_HEAT_SOURCE, "type": "arrayData", "values": value}
    else:
        raw["value"] = value
    resource = parse_resource(raw)
    descriptions = [
        item
        for item in build_sensor_descriptions({resource.path: resource})
        if item.resource_path == ACTIVE_HEAT_SOURCE
    ]
    assert all(item.translation_key is None for item in descriptions)


@pytest.mark.parametrize("zone", ["zone1", "zone2"])
@pytest.mark.parametrize("value", ["off", "min", "red", "nom", "max", "dem"])
def test_cloud_fan_level_has_the_states_of_the_local_fan_level(
    hass: HomeAssistant, zone: str, value: str
) -> None:
    path = f"/ventilation/{zone}/exhaustFanLevel"
    sensor = _family_sensor(hass, _text(path, value), "MX400")
    assert sensor.entity_description.translation_key == "ventilation_fan_level"
    assert sensor.entity_description.device_class is SensorDeviceClass.ENUM
    assert sensor.native_value == value
    assert sensor.options == ["off", "min", "red", "nom", "max", "dem"]


@pytest.mark.parametrize("value", ["inactive", "active_off", "active_low"])
def test_low_noise_mode_sensor_has_translated_states(
    hass: HomeAssistant, value: str
) -> None:
    resource = _text(
        "/system/lowNoise/mode", value, ("inactive", "active_off", "active_low")
    )
    sensor = _family_sensor(hass, resource, "MX400")
    assert sensor.entity_description.translation_key == "low_noise_mode"
    assert sensor.native_value == value
    assert sensor.options == ["inactive", "active_off", "active_low"]


def test_translated_enum_states_have_texts() -> None:
    from custom_components.bosch_buderus_heating import sensor as sensor_module

    root = Path(sensor_module.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        texts = json.loads((root / name).read_text(encoding="utf-8"))
        for key in _TRANSLATED_ENUMS:
            states = texts["entity"]["sensor"][key]["state"]
            for option in sensor_module._ENUM_OPTIONS[key]:
                assert states[option], (name, key, option)
    english = json.loads((root / "strings.json").read_text(encoding="utf-8"))
    assert english["entity"]["sensor"]["ventilation_fan_level"]["state"]["nom"] == (
        "Fan level 3"
    )


# P11.10: the energy price reminder date only while the reminder is on --------

REMINDER_DATE = "/heatSources/hybrid/reminderDate"
REMINDER_ENABLE = "/heatSources/hybrid/reminderEnable"


@pytest.mark.parametrize(
    ("enable", "date", "shown"),
    [
        ("on", "2026-12-01", "2026-12-01"),
        ("ON", "2026-12-01", "2026-12-01"),
        ("true", "11-4-2025", "11-4-2025"),
        ("True", "2026-12-01", "2026-12-01"),
        ("off", "2026-12-01", None),
        ("false", "2026-12-01", None),
        (" on", "2026-12-01", None),
        ("on", "0000-00-00", None),
        ("on", "", None),
        (None, "2026-12-01", None),
        ("stale", "2026-12-01", None),
    ],
)
def test_the_reminder_date_counts_only_while_the_reminder_is_on(
    hass: HomeAssistant, enable: str | None, date: str, shown: str | None
) -> None:
    sensor = _sensor(hass, _text(REMINDER_DATE, date))
    coordinator = sensor.coordinator
    assert not sensor.entity_description.entity_registry_enabled_default
    if enable is not None:
        reading = _text(REMINDER_ENABLE, "on" if enable == "stale" else enable)
        coordinator.resources[REMINDER_ENABLE] = reading
        coordinator.data[REMINDER_ENABLE] = ResourceSnapshot(
            reading,
            True,
            datetime.now(UTC),
            freshness=Freshness.STALE if enable == "stale" else Freshness.FRESH,
        )
    assert sensor.native_value == shown
