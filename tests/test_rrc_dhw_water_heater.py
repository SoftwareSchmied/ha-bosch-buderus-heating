"""W3: the PointT water heater on an RRC 2.0 room controller.

The same entity serves every gateway. A recognised room controller (S11)
uses the hot water contract's mode policy; every gateway reads "off" as off
(P09.8), and other gateways keep the generic policy (the regression tests in
``test_pointt_water_heater*.py`` stay as they are).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.rrc_contract_dhw import (
    OPERATION_MODE_POLICY,
)
from custom_components.bosch_buderus_heating.writes import (
    DHW_OPERATION_MODE_POLICY,
    GENERIC_CONTEXT,
    RRC_CONTEXT,
)
from tests.test_pointt_water_heater import setup

# The controller of test_pointt_water_heater, but named like an RRC circuit.
MODE = "/dhwCircuits/dhw2/operationMode"


def _room_controller(hass, *, mode: str, options=(), missing: bool = True):
    entry, coordinator, heater, plant = setup(hass, mode=mode, options=options)
    resource = plant[MODE]
    plant[MODE] = replace(
        resource,
        metadata=replace(
            resource.metadata,
            allowed_values=tuple(options),
            allowed_values_missing=missing,
        ),
    )
    coordinator.data[MODE] = ResourceSnapshot(plant[MODE], True, datetime.now(UTC))
    coordinator.control_context = lambda: RRC_CONTEXT
    return entry, coordinator, heater, plant


def _refresh(coordinator, plant) -> None:
    coordinator.data[MODE] = ResourceSnapshot(plant[MODE], True, datetime.now(UTC))


def test_room_controller_reads_off_and_offers_the_fallback_modes(hass) -> None:
    _, _coordinator, heater, _ = _room_controller(hass, mode="off")
    assert heater.available
    assert heater.current_operation == "off"
    assert heater.operation_list == ["off", "high", "ownprogram"]


async def test_other_gateways_read_off_as_off_with_their_list(hass) -> None:
    """P09.8: on every gateway a mode read as "off" is Off. With a list of
    modes the water heater offers them and writes Off as listed; a reading
    of "off" confirms it."""
    _, coordinator, heater, plant = _room_controller(
        hass, mode="off", options=("Off", "high", "ownprogram"), missing=False
    )
    coordinator.control_context = lambda: GENERIC_CONTEXT
    calls = []

    async def write(_gateway, path, value):
        calls.append((path, value))
        plant[path] = replace(plant[path], value="off" if value == "Off" else value)

    coordinator.client.put_resource_value.side_effect = write
    assert heater.available
    assert heater.current_operation == "off"
    assert heater.operation_list == ["off", "high", "ownprogram"]
    assert heater.supported_features
    await heater.async_set_operation_mode("high")
    assert calls == [(MODE, "high")]
    _refresh(coordinator, plant)
    await heater.async_set_operation_mode("off")
    assert calls == [(MODE, "high"), (MODE, "Off")]
    _refresh(coordinator, plant)
    assert plant[MODE].value == "off"
    assert heater.current_operation == "off"
    assert heater.operation_list == ["off", "high", "ownprogram"]
    # The reading "off" is Off already: nothing is sent again.
    await heater.async_set_operation_mode("off")
    assert len(calls) == 2


async def test_other_gateways_without_a_list_offer_no_mode(hass) -> None:
    """Regression: without a list of modes, no control on other gateways
    (the generic policy has no fallback); the reading stays shown."""
    _, coordinator, heater, _ = _room_controller(hass, mode="off")
    coordinator.control_context = lambda: GENERIC_CONTEXT
    assert heater.available
    assert heater.current_operation == "off"
    assert heater.operation_list == []
    assert not heater.supported_features
    with pytest.raises(ServiceValidationError):
        await heater.async_set_operation_mode("high")
    coordinator.client.put_resource_value.assert_not_awaited()
    _, coordinator, heater, _ = _room_controller(hass, mode="high")
    coordinator.control_context = lambda: GENERIC_CONTEXT
    assert heater.current_operation == "high"
    assert heater.operation_list == []


async def test_off_is_written_as_off_and_confirmed_by_off(hass) -> None:
    _, coordinator, heater, plant = _room_controller(hass, mode="high")
    calls = []

    async def write(_gateway, path, value):
        calls.append((path, value))
        # The controller stores "Off" and reads it back as "off".
        plant[path] = replace(plant[path], value="off" if value == "Off" else value)

    coordinator.client.put_resource_value.side_effect = write
    policies = []
    original = coordinator.async_write_control

    async def spy(path, value, policy, **kwargs):
        policies.append(policy)
        return await original(path, value, policy, **kwargs)

    coordinator.async_write_control = spy
    await heater.async_set_operation_mode("off")
    assert calls == [(MODE, "Off")]
    assert policies == [OPERATION_MODE_POLICY]
    _refresh(coordinator, plant)
    assert heater.current_operation == "off"
    await heater.async_set_operation_mode("ownprogram")
    assert calls[-1] == (MODE, "ownprogram")
    with pytest.raises(ServiceValidationError):
        await heater.async_set_operation_mode("eco")
    assert len(calls) == 2


async def test_advertised_codes_are_written_as_advertised(hass) -> None:
    """Both spellings advertised: one "off" operation, written as "Off";
    only "off" advertised: written as "off"."""
    _, coordinator, heater, _plant = _room_controller(
        hass, mode="high", options=("high", "off", "Off"), missing=False
    )
    assert heater.operation_list == ["off", "high"]
    await heater.async_set_operation_mode("off")
    assert coordinator.client.put_resource_value.await_args.args[1:] == (MODE, "Off")
    _, coordinator, heater, _plant = _room_controller(
        hass, mode="high", options=("high", "off"), missing=False
    )
    await heater.async_set_operation_mode("off")
    assert coordinator.client.put_resource_value.await_args.args[1:] == (MODE, "off")


async def test_unconfirmed_mode_is_reported_and_not_sent_again(hass) -> None:
    _, coordinator, heater, _plant = _room_controller(hass, mode="high")

    async def ignore(_gateway, _path, _value):
        return None

    coordinator.client.put_resource_value.side_effect = ignore
    with pytest.raises(HomeAssistantError) as unconfirmed:
        await heater.async_set_operation_mode("ownprogram")
    assert unconfirmed.value.translation_key == "rrc_write_pending_confirmation"
    assert coordinator.client.put_resource_value.await_count == 1


def test_low_without_options_offers_the_heat_pump_modes(hass) -> None:
    """CIRCUIT-02: a controller in an eco level keeps its mode control."""
    _, _coordinator, heater, _ = _room_controller(hass, mode="low")
    assert heater.current_operation == "low"
    assert heater.operation_list == ["off", "low", "high", "ownprogram", "eco"]
    assert DHW_OPERATION_MODE_POLICY is not OPERATION_MODE_POLICY


def test_an_empty_list_of_modes_is_shown_but_not_offered(hass) -> None:
    """An advertised empty list is no missing key: the mode stays a reading."""
    _, _coordinator, heater, _ = _room_controller(hass, mode="low", missing=False)
    assert heater.available
    assert heater.current_operation == "low"
    assert heater.operation_list == []


# ------------------------------------- L-50: hot water at the appliance (P05.7)
def _with_info(coordinator, plant, info_text: str | None) -> None:
    plant[MODE] = replace(plant[MODE], info_text=info_text)
    _refresh(coordinator, plant)


def test_the_appliance_state_is_an_attribute_on_a_room_controller(hass) -> None:
    """Case 1 to 3; the mode stays as it is and every mode stays offered."""
    _, coordinator, heater, plant = _room_controller(hass, mode="high")
    # Case 2: no infoText; the kind of hot water (P04.5) stays.
    assert heater.extra_state_attributes == {"hot_water_type": "cylinder"}
    _with_info(coordinator, plant, "off")
    assert heater.extra_state_attributes == {
        "hot_water_type": "cylinder",
        "appliance_hot_water_state": "off",
    }
    assert heater.current_operation == "high"
    assert heater.operation_list == ["off", "high", "ownprogram"]
    for text, state in (
        ("eco", "eco"),
        ("intelli", "intelli"),
        ("Comfort", "comfort"),
        ("abc", "unknown"),
    ):
        _with_info(coordinator, plant, text)
        assert heater.extra_state_attributes == {
            "hot_water_type": "cylinder",
            "appliance_hot_water_state": state,
        }


def test_other_gateways_show_no_appliance_state(hass) -> None:
    """Case 4: the water heater of any other gateway is unchanged."""
    _, coordinator, heater, plant = _room_controller(hass, mode="high")
    coordinator.control_context = lambda: GENERIC_CONTEXT
    _with_info(coordinator, plant, "off")
    assert heater.extra_state_attributes == {"hot_water_type": "cylinder"}
