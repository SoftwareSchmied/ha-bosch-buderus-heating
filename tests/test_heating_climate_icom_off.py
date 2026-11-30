"""Switching an iCom heating circuit off with the setpoint 0 (P10.3, U-26).

An iCom circuit whose operating mode offers no "off" is switched off with the
setpoint 0 of its current mode: the temporary setpoint in the mode auto, the
manual setpoint in the mode manual. One request, read back as exactly 0.
Switched on again: -1 ends the temporary setpoint, the last manual setpoint
other than 0 is written back. Every value is synthetic; the writes run
through the real coordinator and write service.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.circuit_controls import (
    MANUAL_SETPOINT_POLICY,
)
from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.heating_climate import (
    OFF_MANUAL_POLICY,
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt import WriteValidationError
from tests.helpers.write_contract import (
    DEVIATING,
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import scalar

ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"
TEMPORARY = ROOT + "/temporaryRoomSetpoint"
CURRENT = ROOT + "/currentRoomSetpoint"
FEATURE = ClimateEntityFeature


def circuit(
    mode: str = "auto",
    *,
    options: tuple[str, ...] = ("auto", "manual"),
    manual: float | None = None,
    temporary: float | None = -1,
):
    """An iCom circuit: in the mode auto with a writable temporary setpoint
    (the iCom fixture), or in the mode manual with a manual setpoint and no
    temporary one (the shape of #467)."""
    items = [
        scalar(MODE, mode, options=options),
        scalar(CURRENT, 21, writable=False),
        scalar(ROOT + "/roomtemperature", 20.5, writable=False),
        scalar(
            ROOT + "/currentSuWiMode",
            "forced",
            writable=False,
            options=("off", "forced", "cooling"),
        ),
    ]
    if manual is not None:
        items.append(scalar(MANUAL, manual))
    if temporary is not None:
        items.append(scalar(TEMPORARY, temporary))
    return items


def climate(hass, *items, device_type: str | None = "icom"):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


def sent(gateway):
    return [(item.path, item.value) for item in gateway.sent]


async def test_an_icom_circuit_without_off_offers_off(hass):
    _, _, entity = climate(hass, *circuit())
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    # X94: on again as well.
    assert entity.supported_features == (
        FEATURE.TARGET_TEMPERATURE | FEATURE.TURN_OFF | FEATURE.TURN_ON
    )
    assert int(entity.supported_features) == 385


async def test_off_writes_zero_to_the_temporary_setpoint_once(hass):
    gateway, coordinator, entity = climate(hass, *circuit())
    await entity.async_turn_off()
    assert sent(gateway) == [(TEMPORARY, 0.0)]
    assert coordinator.data[TEMPORARY].resource.value == 0
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.native_target_temperature is None
    attributes = entity.extra_state_attributes
    assert attributes["target_state"] == "off"
    assert attributes["temporary_override"] is False
    # Still offered: the modes to switch on again.
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]


async def test_a_deviating_read_back_is_no_off(hass):
    gateway, _, entity = climate(hass, *circuit())
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert entity.hvac_mode == HVACMode.AUTO


async def test_off_in_the_mode_manual_writes_the_manual_setpoint(hass):
    gateway, _, entity = climate(hass, *circuit("manual", manual=21, temporary=None))
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(MANUAL, 0.0)]
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.extra_state_attributes["target_state"] == "off"


async def test_no_off_without_a_writable_setpoint_of_the_mode(hass):
    # The shape of #467 in the mode auto: no temporary setpoint.
    gateway, _, entity = climate(hass, *circuit("auto", manual=21, temporary=None))
    assert entity.hvac_modes == [HVACMode.HEAT, HVACMode.AUTO]
    assert not entity.supported_features & FEATURE.TURN_OFF
    with pytest.raises(ServiceValidationError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_a_gateway_that_is_no_icom_gateway_never_writes_zero(hass):
    gateway, _, entity = climate(hass, *circuit(), device_type=None)
    assert entity.hvac_modes == [HVACMode.HEAT, HVACMode.AUTO]
    with pytest.raises(ServiceValidationError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_an_icom_circuit_with_the_mode_off_uses_it(hass):
    gateway, _, entity = climate(hass, *circuit(options=("off", "auto", "manual")))
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(MODE, "off")]


async def test_a_mode_offering_off_since_it_was_shown_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit())
    gateway.state[MODE] = scalar(MODE, "auto", options=("off", "auto", "manual"))
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_the_manual_setpoint_control_never_sends_zero(hass):
    gateway, coordinator, _ = climate(
        hass, *circuit("manual", manual=21, temporary=None)
    )
    with pytest.raises((WriteValidationError, ServiceValidationError)):
        await async_set_control(coordinator, MANUAL, 0.0, MANUAL_SETPOINT_POLICY)
    # The off command writes only 0, nothing else past the limits.
    with pytest.raises((WriteValidationError, ServiceValidationError)):
        await async_set_control(coordinator, MANUAL, 2.0, OFF_MANUAL_POLICY)
    assert gateway.sent == []


async def test_an_off_command_writes_its_one_value_only(hass):
    """The write service itself refuses any other value of an off command,
    whatever its own rule says."""
    gateway, coordinator, _ = climate(
        hass, *circuit("manual", manual=21, temporary=None)
    )
    lenient = replace(OFF_MANUAL_POLICY, value_check=lambda *_args: None)
    with pytest.raises((WriteValidationError, ServiceValidationError)):
        await async_set_control(coordinator, MANUAL, 2.0, lenient)
    assert gateway.sent == []


@pytest.mark.parametrize(
    "mode,options",
    [
        ("manual", ("off", "auto", "manual")),  # the mode offers off
        ("auto", ("auto", "manual")),  # not the setpoint of the current mode
    ],
)
async def test_the_off_command_checks_its_rule_on_the_fresh_reading(
    hass, mode, options
):
    gateway, coordinator, _ = climate(
        hass, *circuit(mode, options=options, manual=21, temporary=None)
    )
    with pytest.raises((WriteValidationError, ServiceValidationError)):
        await async_set_control(coordinator, MANUAL, 0.0, OFF_MANUAL_POLICY)
    assert gateway.sent == []
    # The rule holds: exactly one request.
    gateway.state[MODE] = scalar(MODE, "manual", options=("auto", "manual"))
    coordinator.data[MODE] = type(coordinator.data[MODE])(
        gateway.state[MODE], True, coordinator.data[MODE].last_success
    )
    await async_set_control(coordinator, MANUAL, 0.0, OFF_MANUAL_POLICY)
    assert sent(gateway) == [(MANUAL, 0.0)]


async def test_auto_after_off_ends_the_temporary_setpoint(hass):
    gateway, _, entity = climate(hass, *circuit(temporary=0))
    assert entity.hvac_mode == HVACMode.OFF
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(TEMPORARY, -1)]
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.native_target_temperature == 21


async def test_a_target_switches_an_off_circuit_on(hass):
    gateway, _, entity = climate(hass, *circuit(temporary=0))
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
    await entity.async_set_temperature(temperature=22)
    assert sent(gateway) == [(TEMPORARY, 22)]
    assert entity.hvac_mode == HVACMode.AUTO


async def test_another_mode_after_off_writes_the_mode_only(hass):
    gateway, _, entity = climate(hass, *circuit(temporary=0))
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]


async def test_heat_after_off_writes_the_last_manual_setpoint(hass):
    gateway, _, entity = climate(hass, *circuit("manual", manual=21, temporary=None))
    await entity.async_set_hvac_mode(HVACMode.OFF)
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MANUAL, 0.0), (MANUAL, 21)]
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.native_target_temperature == 21


async def test_heat_after_off_without_a_known_setpoint_is_refused(hass):
    gateway, _, entity = climate(hass, *circuit("manual", manual=0, temporary=None))
    assert entity.hvac_mode == HVACMode.OFF
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert raised.value.translation_key == "hc_climate_off_needs_target"
    assert gateway.sent == []


async def test_a_kept_setpoint_outside_the_limits_now_is_refused(hass):
    gateway, _, entity = climate(hass, *circuit("manual", manual=0, temporary=None))
    entity._last_manual = 35.0
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert raised.value.translation_key == "hc_climate_off_needs_target"
    assert gateway.sent == []


async def test_a_deviating_read_back_switches_nothing_on(hass):
    gateway, coordinator, entity = climate(
        hass, *circuit("manual", manual=0, temporary=None)
    )
    entity._last_manual = 21.0
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert gateway.write_count() == 1
    # Not confirmed: no target of 21 is shown.
    assert coordinator.data[MANUAL].resource.value != 21
    assert entity.native_target_temperature is None


async def test_a_program_off_phase_shows_no_target_in_auto(hass):
    items = circuit()
    items[1] = scalar(CURRENT, 0, writable=False, minimum=None, maximum=None)
    _, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.native_target_temperature is None
    assert entity.extra_state_attributes["target_state"] == "off"
