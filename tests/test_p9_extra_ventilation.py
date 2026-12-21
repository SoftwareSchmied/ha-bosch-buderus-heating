"""P9 extra (R-28, L-40): the level air flows and demand values of a
ventilation unit as controls, and its air quality as a calculated level.

R-28: each level air flow (``ventilationLevels/<level>``) the gateway reports
writable with both limits is a number, within those limits and in their
step; the demand values (``demand/indoorAirQuality``,
``demand/relativeHumidity``) a selection over the advertised values. All of
them are disabled by default, read fresh, sent once and read back. A unit on
an iCom gateway or a ModBus bus stays read only.

L-40: the carbon dioxide of a ventilation zone as good (up to 1100 ppm),
moderate (up to 1700 ppm) or poor, disabled by default. Every value is
synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import derived_air_solar
from custom_components.bosch_buderus_heating.derived_air_solar import (
    AirQualityLevelSensor,
    air_quality_level,
)
from custom_components.bosch_buderus_heating.derived_sensors import (
    track_calculated_sensors,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    PointTError,
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.ventilation_controls import (
    DEMAND_AIR_QUALITY_POLICY,
    DEMAND_HUMIDITY_POLICY,
    VENTILATION_LEVEL_POLICY,
    VENTILATION_READ_ONLY,
    level_unit,
)
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import WriteRefused, assess_control
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    MISSING,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    SERVER_ERROR_STATUSES,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
    reads_back_after,
)
from tests.test_derived_values import Plant, _entry

ZONE = "/ventilation/zone1"
LEVEL = f"{ZONE}/ventilationLevels/"
AIR = f"{ZONE}/demand/indoorAirQuality"
HUMIDITY = f"{ZONE}/demand/relativeHumidity"
CO2 = f"{ZONE}/maxIndoorAirQuality"
LOCKED = (ControlContext(family="icom", icom=True), ControlContext(bus="MODBUS"))


def level(
    name: str,
    value: float = 50.0,
    *,
    writable: bool = True,
    minimum: float | None = 30.0,
    maximum: float | None = 100.0,
    unit: str | None = "%",
    step: float | None = None,
    kind: str = "floatValue",
) -> Resource:
    return Resource(
        f"{LEVEL}{name}",
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=kind,
            writable=writable,
            minimum=minimum,
            maximum=maximum,
            unit=unit,
            step_size=step,
        ),
    )


def demand(
    path: str = AIR,
    value: str = "medium",
    options: tuple[str, ...] = ("low", "medium", "high"),
    *,
    writable: bool = True,
    missing: bool = False,
) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=writable,
            allowed_values=options,
            allowed_values_missing=missing,
        ),
    )


def unit_shape() -> dict[str, Resource]:
    """A unit like the one real diagnostics show: max, min and red writable
    with limits, nom, dem and off read only."""
    items = (
        level("max", 90.0, minimum=60.0, maximum=100.0),
        level("min", 20.0, minimum=10.0, maximum=40.0),
        level("red", 40.0, minimum=25.0, maximum=60.0),
        level("nom", 60.0, writable=False, minimum=None, maximum=None),
        level("dem", 55.0, writable=False, minimum=None, maximum=None),
        level("off", 0.0, writable=False, minimum=None, maximum=None),
        demand(AIR),
        demand(HUMIDITY, "low"),
    )
    return {item.path: item for item in items}


def numbers(resources: dict[str, Resource], context: ControlContext | None = None):
    return {
        item.resource_path: item
        for item in build_number_descriptions(resources, context)
    }


def selects(resources: dict[str, Resource], context: ControlContext | None = None):
    return {
        item.resource_path: item
        for item in build_select_descriptions(resources, context)
    }


# ------------------------------------------------------------ R-28 numbers


def test_the_writable_levels_are_disabled_numbers_within_their_limits() -> None:
    found = numbers(unit_shape())
    assert set(found) == {f"{LEVEL}max", f"{LEVEL}min", f"{LEVEL}red"}
    maximum = found[f"{LEVEL}max"]
    assert maximum.write_policy is VENTILATION_LEVEL_POLICY
    assert maximum.translation_key == "ventilation_level_air_flow"
    assert maximum.entity_registry_enabled_default is False
    assert maximum.entity_category is EntityCategory.CONFIG
    assert (maximum.native_min_value, maximum.native_max_value) == (60.0, 100.0)
    # Without a reported step: whole steps.
    assert maximum.native_step == 1.0
    assert maximum.native_unit_of_measurement == "%"
    assert maximum.device_class is None
    assert maximum.key == "ventilation:zone1:ventilationLevels:max"
    assert maximum.name == "Lüftungsstufe"


def test_a_reported_step_and_other_units_are_kept() -> None:
    resource = level("max", 150.0, minimum=50.0, maximum=300.0, unit="m3/h", step=5.0)
    (number,) = numbers({resource.path: resource}).values()
    assert number.native_step == 5.0
    assert number.native_unit_of_measurement == "m³/h"
    plain = level("red", unit=None, kind="integerValue", value=40)
    (number,) = numbers({plain.path: plain}).values()
    assert number.native_unit_of_measurement is None
    assert level_unit(" % ") == "%"
    assert level_unit("m³/h") == "m³/h"
    assert level_unit("") is None


@pytest.mark.parametrize(
    "resource",
    [
        level("max", writable=False),
        level("max", minimum=None),
        level("max", maximum=None),
        level("max", unit="ppm"),
        level("max", kind="stringValue"),
        level("max", minimum=80.0, maximum=20.0),
    ],
    ids=["read_only", "no_minimum", "no_maximum", "other_unit", "text", "inverted"],
)
def test_no_number_without_a_writable_bounded_level(resource: Resource) -> None:
    assert numbers({resource.path: resource}) == {}
    assert not assess_control(resource).eligible


# ------------------------------------------------------------ R-28 selects


def test_the_demand_values_are_disabled_selections_over_the_advertised_values():
    found = selects(unit_shape())
    assert set(found) == {AIR, HUMIDITY}
    air = found[AIR]
    assert air.write_policy is DEMAND_AIR_QUALITY_POLICY
    assert found[HUMIDITY].write_policy is DEMAND_HUMIDITY_POLICY
    assert air.translation_key == "ventilation_demand_air_quality"
    assert found[HUMIDITY].translation_key == "ventilation_demand_humidity"
    assert air.options == ["low", "medium", "high"]
    assert air.entity_registry_enabled_default is False
    assert air.entity_category is EntityCategory.CONFIG
    assert air.icon is None  # from icons.json


@pytest.mark.parametrize(
    "resource",
    [
        demand(writable=False),
        demand(options=(), missing=True),
        demand(options=()),
        demand(options=("medium",)),
        demand(value="extreme"),
    ],
    ids=["read_only", "no_list", "empty_list", "one_value", "current_unknown"],
)
def test_no_selection_without_a_usable_list(resource: Resource) -> None:
    assert selects({resource.path: resource}) == {}


def test_the_readings_stay_disabled_sensors() -> None:
    resources = unit_shape()
    sensors = {
        item.resource_path: item
        for item in build_sensor_descriptions(resources)
        if item.resource_path in resources
    }
    assert set(sensors) == set(resources)
    assert not any(item.entity_registry_enabled_default for item in sensors.values())


@pytest.mark.parametrize("context", LOCKED, ids=["icom", "modbus"])
def test_an_icom_or_modbus_unit_stays_read_only(context: ControlContext) -> None:
    for resource in unit_shape().values():
        assessment = assess_control(resource, context)
        assert not assessment.eligible
        if resource.metadata.writable:
            assert assessment.rejection_reason == VENTILATION_READ_ONLY
    assert numbers(unit_shape(), context) == {}
    assert selects(unit_shape(), context) == {}


# ------------------------------------------------------------- R-28 writes


async def test_a_level_is_read_fresh_sent_once_and_read_back(hass) -> None:
    gateway = ContractGateway(*unit_shape().values())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        f"{LEVEL}max", 85.0, VENTILATION_LEVEL_POLICY
    )
    assert confirmed.value == 85.0
    assert [(item.path, item.value) for item in gateway.sent] == [(f"{LEVEL}max", 85.0)]
    assert gateway.read_back_count(f"{LEVEL}max") >= 1


@pytest.mark.parametrize(
    ("value", "step"),
    [(55.0, None), (101.0, None), (62.0, 5.0)],
    ids=["below", "above", "off_the_step"],
)
async def test_a_level_off_its_limits_or_step_is_not_sent(hass, value, step) -> None:
    resource = level("max", 90.0, minimum=60.0, maximum=100.0, step=step)
    gateway = ContractGateway(resource)
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            resource.path, value, VENTILATION_LEVEL_POLICY
        )
    assert gateway.write_count() == 0


async def test_a_level_the_unit_made_read_only_is_not_sent(hass) -> None:
    resource = level("max", 90.0, minimum=60.0)
    gateway = ContractGateway(resource)
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    # The fresh reading right before the request says read only.
    gateway.state[resource.path] = replace(
        resource, metadata=replace(resource.metadata, writable=False)
    )
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            resource.path, 80.0, VENTILATION_LEVEL_POLICY
        )
    assert gateway.write_count() == 0


async def test_a_demand_value_is_sent_once_and_read_back(hass) -> None:
    gateway = ContractGateway(demand())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        AIR, "high", DEMAND_AIR_QUALITY_POLICY
    )
    assert confirmed.value == "high"
    assert gateway.write_count("PUT", AIR) == 1
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(AIR, "extreme", DEMAND_AIR_QUALITY_POLICY)
    assert gateway.write_count() == 1


@pytest.mark.parametrize(
    "failure",
    [*REFUSED_STATUSES[:3], RATE_LIMIT_STATUS, *SERVER_ERROR_STATUSES, TIMEOUT],
)
async def test_a_failed_level_write_is_never_sent_again(hass, failure) -> None:
    gateway = ContractGateway(level("red", 40.0, minimum=25.0, maximum=60.0))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(failure)
    with pytest.raises(PointTError):
        await coordinator.async_write_control(
            f"{LEVEL}red", 45.0, VENTILATION_LEVEL_POLICY
        )
    assert gateway.write_count() == 1
    assert (gateway.read_back_count() > 0) is reads_back_after(failure)


async def test_a_refused_demand_value_is_not_read_back(hass) -> None:
    gateway = ContractGateway(demand(HUMIDITY, "low"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(HUMIDITY, "high", DEMAND_HUMIDITY_POLICY)
    assert gateway.read_back_count() == 0


@pytest.mark.parametrize("mode", [DEVIATING, MISSING])
async def test_a_level_that_does_not_show_is_not_confirmed(hass, mode) -> None:
    gateway = ContractGateway(level("min", 20.0, minimum=10.0, maximum=40.0))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    gateway.read_back(mode)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            f"{LEVEL}min", 30.0, VENTILATION_LEVEL_POLICY
        )
    assert gateway.write_count() == 1


async def test_an_icom_gateway_cannot_write_them(hass) -> None:
    for resource, value, policy in (
        (level("max", 90.0, minimum=60.0), 80.0, VENTILATION_LEVEL_POLICY),
        (demand(), "high", DEMAND_AIR_QUALITY_POLICY),
    ):
        gateway = ContractGateway(resource)
        coordinator = contract_coordinator(hass, gateway, device_type="icom")
        with pytest.raises(WriteValidationError):
            await coordinator.async_write_control(resource.path, value, policy)
        assert gateway.write_count() == 0


# -------------------------------------------------------- L-40 air quality


@pytest.mark.parametrize(
    ("ppm", "expected"),
    [
        (0.0, "good"),
        (650.0, "good"),
        (1100.0, "good"),
        (1100.5, "moderate"),
        (1700.0, "moderate"),
        (1701.0, "poor"),
        (5000.0, "poor"),
        (65535.0, None),
        (-1.0, None),
        (None, None),
    ],
)
def test_the_level_follows_the_limits_of_1100_and_1700_ppm(ppm, expected) -> None:
    assert air_quality_level(ppm, CO2) == expected


def _plant(hass: HomeAssistant, freezer: FrozenDateTimeFactory, ppm: Any) -> Plant:
    plant = Plant(hass, freezer)
    plant.cloud(CO2, ppm, unit="ppm")
    return plant


async def test_the_level_is_a_disabled_calculated_enum_sensor(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = _plant(hass, freezer, 900.0)
    added: list[Any] = []
    entry = _entry()
    track_calculated_sensors(entry, plant.coordinator, added.extend)
    plant.coordinator.async_update_listeners()
    (sensor,) = [e for e in added if isinstance(e, AirQualityLevelSensor)]
    assert sensor.unique_id == (
        "gateway-one:ventilation:zone1:maxIndoorAirQuality:calculated_air_quality_level"
    )
    assert sensor.translation_key == "calculated_air_quality_level"
    assert sensor.device_class is SensorDeviceClass.ENUM
    assert sensor.options == ["good", "moderate", "poor"]
    assert sensor.entity_registry_enabled_default is False
    assert (
        sensor.name == "Ventilation zone 1 \N{EN DASH} Air quality level (calculated)"
    )
    sensor._refresh()
    assert sensor.native_value == "good"
    assert sensor.extra_state_attributes == {"derived_from": {CO2: "cloud"}}
    # Added once, also after further updates.
    track_count = len(added)
    plant.coordinator.async_update_listeners()
    assert len(added) == track_count
    for unsubscribe in entry.listeners:  # no refresh timer is left behind
        unsubscribe()


async def test_the_level_follows_each_cycle_and_the_outage(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = _plant(hass, freezer, 1500.0)
    sensor = AirQualityLevelSensor(plant.coordinator, CO2)
    sensor._refresh()
    assert (sensor.available, sensor.native_value) == (True, "moderate")
    plant.later(1).cloud(CO2, 1800.0, unit="ppm")
    sensor._refresh()
    assert sensor.native_value == "poor"
    # The placeholder of a missing measurement: no level.
    plant.later(1).cloud(CO2, 65535, unit="ppm")
    sensor._refresh()
    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None
    # No current reading: unavailable.
    plant.later(1).cloud(CO2, 700.0, unit="ppm").stale_cloud(CO2)
    sensor._refresh()
    assert sensor.available is False
    assert sensor.native_value is None


async def test_no_level_without_the_carbon_dioxide_or_with_text(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = Plant(hass, freezer)
    plant.cloud(f"{ZONE}/sensors/supplyTemp", 18.0, unit="C")
    assert [key for key, _ in derived_air_solar.candidates(plant.coordinator)] == []
    plant.cloud(CO2, "high")
    sensor = AirQualityLevelSensor(plant.coordinator, CO2)
    sensor._refresh()
    assert sensor.native_value is None


async def _cycle(coordinator: Any) -> None:
    coordinator._next_update = {}
    await coordinator.async_refresh()


async def test_the_level_through_real_coordinator_cycles(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    reading = Resource(
        CO2,
        value=800.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="ppm"),
    )
    gateway = ContractGateway(reading)
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    coordinator._rebuild_poll_groups()
    sensor = AirQualityLevelSensor(coordinator, CO2)
    await _cycle(coordinator)
    sensor._refresh()
    assert sensor.native_value == "good"
    gateway.state[CO2] = replace(reading, value=1250.0)
    freezer.tick(timedelta(minutes=1))
    await _cycle(coordinator)
    sensor._refresh()
    assert sensor.native_value == "moderate"
    # The cloud stops answering: the last level stays while the reading is
    # valid, then the sensor goes unavailable.
    gateway.client.get_resources_bulk.side_effect = TimeoutError("no answer")
    gateway.client.get_resource.side_effect = TimeoutError("no answer")
    freezer.tick(timedelta(minutes=1))
    await _cycle(coordinator)
    sensor._refresh()
    assert sensor.native_value == "moderate"
    for _ in range(6):
        freezer.tick(timedelta(minutes=5))
        await _cycle(coordinator)
    sensor._refresh()
    assert sensor.available is False
    assert sensor.native_value is None
