"""X73: what a heating circuit climate shows while it is only shown, and its
calculated action in the cooling season and after an iCom off with 0.

Checked on the state Home Assistant writes (``hass.states``). Every value is
synthetic; the readings come from the real coordinator on a fake gateway.
"""

from __future__ import annotations

import pytest
from homeassistant.components.climate.const import HVACAction

from custom_components.bosch_buderus_heating.derived_activity import (
    circuit_activity,
    circuit_input_paths,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_climate_cooling import HEAT_COOL, MANUAL, ROOT, readings
from tests.test_heating_controls import scalar
from tests.test_x60_value_shapes import add_climate

COMPRESSOR = "/heatSources/compressor/status"
PUMP = ROOT + "/pumpModulation"
TEMPORARY = ROOT + "/temporaryRoomSetpoint"


def running(*, status: str = "heating", pump: float = 40.0):
    """A heat pump that runs for the circuit, with the circuit pump on."""
    return [
        scalar(COMPRESSOR, status, writable=False),
        scalar(PUMP, pump, writable=False, unit="%", minimum=0, maximum=100),
    ]


async def shown(hass, items, *, device_type=None):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity_id = await add_climate(hass, entity)
    return coordinator, hass.states.get(entity_id)


# --- the target of a climate that is only shown ------------------------------


async def test_an_icom_circuit_that_cools_shows_its_cooling_target(hass):
    _, state = await shown(
        hass, readings(heat_cool=None, cooling="manual"), device_type="icom"
    )
    assert state.state == "cool"
    assert state.attributes["write_lock"] == "season"
    assert state.attributes["supported_features"] == 0
    assert state.attributes["temperature"] == 24


async def test_an_unclear_season_shows_the_heating_target(hass):
    _, state = await shown(
        hass, readings(su_wi="cooling", heat_cool="heat", cooling=None, mode="manual")
    )
    assert state.state == "heat"
    assert state.attributes["write_lock"] == "season"
    assert state.attributes["temperature"] == 20


async def test_a_cooling_mode_that_cannot_be_changed_shows_its_target(hass):
    _, state = await shown(
        hass, readings(cooling="manual", cooling_writable=False)
    )
    assert state.state == "cool"
    assert state.attributes["write_lock"] == "mode"
    assert state.attributes["temperature"] == 24


async def test_a_read_only_control_type_shows_the_manual_target(hass):
    items = [
        *readings(su_wi="forced", heat_cool="heat", cooling=None, mode="manual"),
        scalar(ROOT + "/controlType", "constants", writable=False),
    ]
    _, state = await shown(hass, items)
    assert state.state == "heat"
    assert state.attributes["supported_features"] & 1 == 0
    assert state.attributes["temperature"] == 20


async def test_a_writable_target_is_published_by_home_assistant_as_before(hass):
    _, state = await shown(
        hass, readings(su_wi="forced", heat_cool="heat", cooling=None, mode="manual")
    )
    assert state.attributes["supported_features"] & 1
    assert state.attributes["temperature"] == 20
    assert "write_lock" not in state.attributes


async def test_off_shows_no_target(hass):
    _, state = await shown(
        hass, readings(su_wi="forced", heat_cool="heat", cooling=None, mode="off")
    )
    assert state.state == "off"
    assert state.attributes.get("temperature") is None


# --- the calculated action ---------------------------------------------------


@pytest.mark.parametrize(
    ("su_wi", "heat_cool", "action"),
    [
        # The season the climate shows: forced with cool is cooling.
        ("forced", "cool", HVACAction.COOLING),
        ("cooling", "cool", HVACAction.COOLING),
        ("cooling", None, HVACAction.COOLING),
        ("forced", "heat", HVACAction.HEATING),
        # An unclear season is no cooling season.
        ("cooling", "heat", HVACAction.HEATING),
    ],
)
async def test_the_action_follows_the_season_of_the_climate(
    hass, su_wi, heat_cool, action
):
    items = [*readings(su_wi=su_wi, heat_cool=heat_cool, cooling=None), *running()]
    coordinator, state = await shown(hass, items)
    assert state.attributes["hvac_action"] == action
    derivation = circuit_activity(coordinator, ROOT)
    assert derivation.value == action
    if action == HVACAction.COOLING and heat_cool is not None:
        assert derivation.derived_from[HEAT_COOL] == "cloud"


def test_the_season_pair_is_an_input_of_the_activity(hass):
    gateway = ContractGateway(*readings())
    coordinator = contract_coordinator(hass, gateway)
    assert HEAT_COOL in circuit_input_paths(coordinator, ROOT)
    assert MANUAL not in circuit_input_paths(coordinator, ROOT)
    icom = contract_coordinator(hass, ContractGateway(*readings()), device_type="icom")
    assert {MANUAL, TEMPORARY} <= set(circuit_input_paths(icom, ROOT))


@pytest.mark.parametrize(
    ("mode", "setpoint"), [("manual", MANUAL), ("auto", TEMPORARY)]
)
async def test_an_icom_circuit_switched_off_with_zero_is_off(hass, mode, setpoint):
    items = [
        scalar(ROOT + "/operationMode", mode, options=("auto", "manual")),
        scalar(MANUAL, 20, minimum=0),
        scalar(TEMPORARY, -1, minimum=-1, maximum=30),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
        scalar(ROOT + "/currentRoomSetpoint", 0, writable=False, minimum=0),
        *running(),
    ]
    items = [
        item if item.path != setpoint else scalar(setpoint, 0, minimum=-1, maximum=30)
        for item in items
    ]
    coordinator, state = await shown(hass, items, device_type="icom")
    assert state.state == "off"
    assert state.attributes["hvac_action"] == HVACAction.OFF
    derivation = circuit_activity(coordinator, ROOT)
    assert derivation.value == "off"
    assert derivation.derived_from[setpoint] == "cloud"


async def test_zero_on_a_circuit_with_the_mode_off_is_no_off(hass):
    items = [
        scalar(ROOT + "/operationMode", "manual", options=("off", "auto", "manual")),
        scalar(MANUAL, 0, minimum=0),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
        *running(),
    ]
    coordinator, _state = await shown(hass, items, device_type="icom")
    assert circuit_activity(coordinator, ROOT).value == "heating"


async def test_zero_on_a_k40_circuit_is_no_off(hass):
    items = [
        scalar(ROOT + "/operationMode", "manual", options=("auto", "manual")),
        scalar(MANUAL, 0, minimum=0),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
        *running(),
    ]
    coordinator, _state = await shown(hass, items)
    assert circuit_activity(coordinator, ROOT).value == "heating"
