"""Heating circuits controlled elsewhere are only shown (P10.5, P10.6).

A circuit of a heat pump with the control type ``external`` or ``two_zone``
(any letter case) is controlled externally; a circuit on single room control
(``ISRC``) whose zones are listed is controlled through its zones. Their
climate offers no change, and the operating mode select and the manual
setpoint number refuse before any request. Every value is synthetic.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.circuit_controls import (
    external_control,
    zoned_circuits,
)
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.circuit_control_helpers import (
    Cloud,
    coordinator_for,
    number_entity,
    select_entity,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_controls import scalar

ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"
CONTROL_TYPE = ROOT + "/controlType"
HEAT_PUMP_TYPE = "/heatSources/hs1/heatPumpType"
ZONE_LIST = "/zones/list"
FEATURE = ClimateEntityFeature
ZONE_FIXTURE = json.loads(
    (
        Path(__file__).parent / "fixtures/contracts/connectkey/zone-climate.json"
    ).read_text(encoding="utf-8")
)


def circuit(control_type: str, *, heat_pump: bool = True, source="air_water"):
    items = [
        scalar(MODE, "manual", options=("off", "manual", "auto")),
        scalar(MANUAL, 20),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
        scalar(CONTROL_TYPE, control_type, writable=False),
    ]
    if heat_pump:
        items.append(scalar(HEAT_PUMP_TYPE, source, writable=False))
    return items


def climate(hass, *items, device_type: str | None = None):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


async def _refused(entity, key):
    for command in (
        entity.async_set_temperature(temperature=22),
        entity.async_set_hvac_mode(HVACMode.AUTO),
    ):
        with pytest.raises(ServiceValidationError) as raised:
            await command
        assert raised.value.translation_key == key


# --- P10.5: external and two-zone control on a heat pump ---------------------


@pytest.mark.parametrize("control_type", ["external", "two_zone", "TWO_ZONE"])
async def test_an_externally_controlled_heat_pump_circuit_is_only_shown(
    hass, control_type
):
    gateway, _, entity = climate(hass, *circuit(control_type))
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.hvac_modes == [HVACMode.HEAT]
    assert entity.supported_features == FEATURE(0)
    assert entity.native_target_temperature == 20
    await _refused(entity, "hc_climate_external_control")
    assert gateway.sent == []


@pytest.mark.parametrize(
    "control_type,heat_pump,source",
    [
        ("external", False, None),  # a boiler, no heat pump reading
        ("external", True, "none"),  # the heat source reads as no heat pump
        ("externalX", True, "air_water"),  # not a known control type
    ],
)
async def test_other_circuits_stay_controllable(hass, control_type, heat_pump, source):
    gateway, _, entity = climate(
        hass, *circuit(control_type, heat_pump=heat_pump, source=source)
    )
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    await entity.async_set_temperature(temperature=22)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 22)]


async def test_external_control_set_since_it_was_shown_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit("room"))
    gateway.state[CONTROL_TYPE] = scalar(CONTROL_TYPE, "external", writable=False)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=22)
    assert gateway.sent == []


def test_the_rule_needs_a_heat_pump():
    heat_pump = {HEAT_PUMP_TYPE: scalar(HEAT_PUMP_TYPE, "air_water", writable=False)}
    assert external_control(" External ", heat_pump)
    assert not external_control("external", {})
    assert not external_control(None, heat_pump)


def _single(hass, control_type: str, *, heat_pump: bool = True):
    resources = {item.path: item for item in circuit(control_type, heat_pump=heat_pump)}
    coordinator = coordinator_for(hass, resources, device_type="K40")
    return coordinator, Cloud(coordinator)


async def test_the_mode_and_the_manual_setpoint_refuse_external_control(hass):
    coordinator, cloud = _single(hass, "external")
    with pytest.raises(ServiceValidationError) as number_error:
        await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    assert number_error.value.translation_key == "hc_climate_external_control"
    with pytest.raises(ServiceValidationError) as select_error:
        await select_entity(hass, coordinator, MODE).async_select_option("auto")
    assert select_error.value.translation_key == "hc_climate_external_control"
    assert cloud.puts == []


async def test_a_boiler_keeps_the_mode_and_the_manual_setpoint(hass):
    coordinator, cloud = _single(hass, "external", heat_pump=False)
    await number_entity(hass, coordinator, MANUAL).async_set_native_value(22)
    await select_entity(hass, coordinator, MODE).async_select_option("auto")
    assert cloud.puts == [(MANUAL, 22.0), (MODE, "auto")]


# --- P10.6: single room control with listed zones ----------------------------


def zone_plant(*, listed: bool = True):
    resources = [parse_resource(item) for item in ZONE_FIXTURE["resources"]]
    if not listed:
        resources = [item for item in resources if item.path != ZONE_LIST]
    return resources


async def test_a_zoned_room_controller_circuit_is_only_shown(hass):
    gateway, _, entity = climate(hass, *zone_plant())
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.hvac_modes == [HVACMode.AUTO]
    assert entity.supported_features == FEATURE(0)
    await _refused(entity, "circuit_room_controller")
    assert gateway.sent == []
    # Circuit 2 (control type room) stays as it was.
    other = HeatingCircuitClimate(entity.coordinator, "/heatingCircuits/hc2")
    other.hass = hass
    assert other.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]


async def test_without_listed_zones_the_room_controller_keeps_its_rule(hass):
    _, _, entity = climate(hass, *zone_plant(listed=False))
    assert entity.hvac_modes == [HVACMode.HEAT, HVACMode.AUTO]


def test_a_zone_belongs_to_the_circuit_its_devices_name():
    readings = {item.path: item for item in zone_plant()}
    assert zoned_circuits(readings) == frozenset({ROOT})
    del readings[ZONE_LIST]
    assert zoned_circuits(readings) is None


async def test_a_zone_list_that_is_not_valid_keeps_the_last_answer(hass):
    _, coordinator, entity = climate(hass, *zone_plant())
    assert entity.hvac_modes == [HVACMode.AUTO]
    broken = replace(coordinator.data[ZONE_LIST].resource, values=("one",))
    coordinator.data[ZONE_LIST] = ResourceSnapshot(broken, True, datetime.now(UTC))
    coordinator.resources[ZONE_LIST] = broken
    assert entity.hvac_modes == [HVACMode.AUTO]
    # A list read again without a zone of this circuit ends the lock.
    empty = replace(broken, values=(9,))
    coordinator.data[ZONE_LIST] = ResourceSnapshot(empty, True, datetime.now(UTC))
    coordinator.resources[ZONE_LIST] = empty
    assert entity.hvac_modes == [HVACMode.HEAT, HVACMode.AUTO]


async def test_the_mode_select_of_a_zoned_circuit_refuses(hass):
    resources = {item.path: item for item in zone_plant()}
    coordinator = coordinator_for(hass, resources, device_type="K40")
    cloud = Cloud(coordinator)
    with pytest.raises(ServiceValidationError) as raised:
        await select_entity(hass, coordinator, MODE).async_select_option("manual")
    assert raised.value.translation_key == "circuit_room_controller"
    assert cloud.puts == []
