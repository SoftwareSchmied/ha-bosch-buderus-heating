"""X60.2: a reading of another shape in a "value in a set" check.

A gateway may report a text reading (``stringValue``) whose value is a list or an
object. Such a value names no mode and no program type: the climate shows the
circuit without that mode, and nothing raises while Home Assistant writes the
state. Every value is synthetic.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.components.climate import DATA_COMPONENT as CLIMATE_COMPONENT
from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.switch_program_edit import (
    program_mode_issue,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_climate_cooling import COOLING_MODE, ROOT, readings

PROGRAM = ROOT + "/switchPrograms/A"
PROGRAM_MODE = ROOT + "/switchProgramMode"


def text_reading(path: str, value: object, options=("off", "manual", "auto")):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=True, allowed_values=options
        ),
    )


async def add_climate(hass, entity) -> str:
    """Add the climate to the climate component of Home Assistant (no device),
    with its services."""
    assert await async_setup_component(hass, CLIMATE_DOMAIN, {})
    with patch.object(type(entity), "device_info", new=None):
        await hass.data[CLIMATE_COMPONENT].async_add_entities([entity])
    await hass.async_block_till_done()
    assert entity.entity_id is not None
    return entity.entity_id


@pytest.mark.parametrize("value", [["manual"], {"value": "manual"}])
async def test_a_cooling_mode_of_another_shape_shows_no_mode(hass, value):
    items = [
        item if item.path != COOLING_MODE else text_reading(COOLING_MODE, value)
        for item in readings(cooling="manual")
    ]
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity_id = await add_climate(hass, entity)
    state = hass.states.get(entity_id)
    assert state is not None
    # The reported cooling mode keeps the cooling side, locked.
    assert state.state == "unknown"
    assert state.attributes["circuit_side"] == "cooling"
    assert state.attributes["write_lock"] == "mode"
    assert gateway.sent == []


@pytest.mark.parametrize("value", [["auto"], {"mode": "auto"}])
async def test_a_heating_mode_of_another_shape_is_no_mode(hass, value):
    items = [
        item
        if item.path != ROOT + "/operationMode"
        else text_reading(ROOT + "/operationMode", value)
        for item in readings(su_wi="forced", heat_cool="heat", cooling=None)
    ]
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    assert entity._checked_mode(strict=False) is None
    assert entity.available is False


@pytest.mark.parametrize("value", [["levels"], {"type": "levels"}, ("levels",)])
@pytest.mark.parametrize("value_type", ["level", "absolute", "mixed"])
def test_a_program_type_of_another_shape_names_no_type(value, value_type):
    mode = text_reading(PROGRAM_MODE, value, options=("levels", "absolute"))
    assert program_mode_issue(PROGRAM, mode, value_type) in (
        "program_mode_unknown",
        "program_mode_not_absolute",
        "not_level_program",
    )
