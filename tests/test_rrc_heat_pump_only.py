"""A room controller's heat source type: a heat pump alone or a hybrid plant.

``is_heat_pump_only`` and the coordinator's ``rrc_heat_source_is_heat_pump``
are true only for a heat pump alone, and so is the write context of a room
controller (P09.4); the energy meaning of the older history keys
(``legacy_meaning``) still counts a hybrid plant as a heat pump. Every value
is synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.rrc_energy import (
    HEAT_SOURCE_TYPE_PATH,
    is_heat_pump_only,
    legacy_meaning,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator

SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"


def setpoint() -> Resource:
    return Resource(
        SETPOINT,
        value=20.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit="C", minimum=5, maximum=30, writable=True
        ),
    )


def heat_source(value: object, *, has_value: bool = True) -> Resource:
    return Resource(
        HEAT_SOURCE_TYPE_PATH,
        value=value,
        has_value=has_value,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def coordinator(hass, *resources: Resource, device_type: str | None = None):
    return contract_coordinator(
        hass, ContractGateway(setpoint(), *resources), device_type=device_type
    )


@pytest.mark.parametrize(
    "value", ["heatPump", "heatpump", "HEAT_PUMP", "heat-pump", " Heat Pump "]
)
def test_a_heat_pump_alone(value):
    assert is_heat_pump_only(value)


@pytest.mark.parametrize(
    "value",
    [
        "hybrid",
        "hybridGas",
        "hybrid_oil",
        "boiler",
        "noAppliance",
        "heatPumpHybrid",
        "",
        None,
        1,
        True,
        ["heatPump"],
    ],
)
def test_anything_else_is_no_heat_pump_alone(value):
    assert not is_heat_pump_only(value)


@pytest.mark.parametrize(
    ("value", "meaning"),
    [
        ("heatPump", "electricity"),
        ("hybrid", "electricity"),
        ("hybridGas", "electricity"),
        ("hybridOil", "electricity"),
        ("boiler", "gas"),
        (None, "gas"),
    ],
)
def test_the_energy_meaning_stays_as_it_was(value, meaning):
    assert legacy_meaning(value) == meaning


@pytest.mark.parametrize(
    ("value", "alone"),
    [("heatPump", True), ("hybridGas", False), ("hybrid", False), ("boiler", False)],
)
async def test_the_coordinator_reads_the_heat_source_type(hass, value, alone):
    room = coordinator(hass, heat_source(value), device_type="rrc2")
    assert room.rrc_heat_source_is_heat_pump() is alone
    # P09.4: the write context counts a heat pump alone, never a hybrid plant.
    assert room.control_context().heat_pump is alone


async def test_without_a_heat_source_type_there_is_no_heat_pump_alone(hass):
    room = coordinator(hass, device_type="rrc2")
    assert room.rrc_heat_source_is_heat_pump() is False
    empty = coordinator(hass, heat_source("heatPump", has_value=False))
    assert empty.rrc_heat_source_is_heat_pump() is False


async def test_the_polled_heat_source_type_comes_first(hass):
    room = coordinator(hass, heat_source("hybrid"), device_type="rrc2")
    room.data[HEAT_SOURCE_TYPE_PATH] = ResourceSnapshot(
        heat_source("heatPump"), True, room.data[SETPOINT].last_success
    )
    assert room.rrc_heat_source_is_heat_pump()
    del room.data[HEAT_SOURCE_TYPE_PATH]
    room.resources[HEAT_SOURCE_TYPE_PATH] = heat_source("hybrid")
    assert not room.rrc_heat_source_is_heat_pump()
