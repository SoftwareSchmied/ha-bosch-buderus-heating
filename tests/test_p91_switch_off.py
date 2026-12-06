"""P91: a heating circuit switched off with its summer/winter switching.

A circuit whose operating mode offers only ``auto`` and ``manual`` but whose
summer/winter switching (``suWiSwitchMode``) is writable with ``off`` gets
"off" on its climate: it writes the switching to ``off``; heat and auto write
its previous value back. The state comes from the setting, not from
``currentSuWiMode``. Every value is synthetic; the writes run through the
real coordinator and write service on a fake gateway
(``tests/helpers/write_contract``).
"""

from __future__ import annotations

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import circuit_switch_off
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.write_follow_up import after_write_paths
from tests.ha_test_helpers import mock_restore_cache_with_extra_data
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import scalar
from tests.test_x60_value_shapes import add_climate

ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"
TEMPORARY = ROOT + "/temporaryRoomSetpoint"
SWITCH = ROOT + "/suWiSwitchMode"
STATUS = ROOT + "/currentSuWiMode"
CONTROL = ROOT + "/controlType"
CENTRAL = "/system/seasonOptimizer/mode"
SWITCH_OPTIONS = ("automatic", "forced", "off")
FEATURE = ClimateEntityFeature


def circuit(
    mode: str = "auto",
    *,
    switch: str | None = "automatic",
    switch_options: tuple[str, ...] = SWITCH_OPTIONS,
    switch_writable: bool = True,
    status: str = "forced",
    mode_options: tuple[str, ...] = ("auto", "manual"),
    extra=(),
):
    """A circuit of the shape seen on K30/K40 gateways: the modes auto and
    manual, the switching with automatic, forced and off."""
    items = [
        scalar(MODE, mode, options=mode_options),
        scalar(MANUAL, 20),
        scalar(ROOT + "/roomtemperature", 20.5, writable=False),
        scalar(ROOT + "/currentRoomSetpoint", 21, writable=False),
        scalar(STATUS, status, writable=False, options=("off", "forced", "cooling")),
        *extra,
    ]
    if switch is not None:
        items.append(
            scalar(SWITCH, switch, options=switch_options, writable=switch_writable)
        )
    return items


def climate(hass, *items, device_type: str | None = None):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


def sent(gateway):
    return [(item.path, item.value) for item in gateway.sent]


def poll(coordinator, resource):
    """A successful reading of ``resource`` as a poll stores it."""
    shown = coordinator.data[resource.path]
    coordinator.data[resource.path] = type(shown)(resource, True, shown.last_success)
    coordinator.resources[resource.path] = resource


# --- the pure rules ------------------------------------------------------------


@pytest.mark.parametrize(
    "options,result",
    [
        (("automatic", "forced", "off"), True),
        (("forced", "off"), True),
        (("automatic", "off"), True),
        (("automatic", "forced"), False),
        (("cooling", "off"), False),
        ((), False),
    ],
)
def test_offered_needs_off_and_a_value_to_switch_on(options, result):
    assert circuit_switch_off.offered(options) is result


@pytest.mark.parametrize(
    "last,options,value",
    [
        ("forced", SWITCH_OPTIONS, "forced"),
        ("automatic", SWITCH_OPTIONS, "automatic"),
        (None, SWITCH_OPTIONS, "automatic"),
        ("forced", ("automatic", "off"), "automatic"),
        (None, ("forced", "off"), "forced"),
        ("cooling", ("automatic", "cooling", "off"), "automatic"),
        ("off", SWITCH_OPTIONS, "automatic"),
        (7, SWITCH_OPTIONS, "automatic"),
        (None, ("cooling", "off"), None),
    ],
)
def test_the_value_to_switch_on(last, options, value):
    assert circuit_switch_off.restore_value(last, options) == value


# --- shown and offered ---------------------------------------------------------


async def test_off_is_offered_by_the_switching(hass):
    _, _, entity = climate(hass, *circuit())
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    assert entity.supported_features & FEATURE.TURN_OFF
    assert entity.supported_features & FEATURE.TURN_ON
    # The switching is read for the climate also with its select disabled.
    assert SWITCH in entity.extra_resource_paths


async def test_the_entity_identity_stays_the_same(hass):
    _, _, entity = climate(hass, *circuit())
    assert entity.unique_id == "synthetic-gateway:heatingCircuits:hc1:climate"


@pytest.mark.parametrize(
    "switch,status,shown",
    [
        ("off", "forced", HVACMode.OFF),
        ("off", "off", HVACMode.OFF),
        ("automatic", "off", HVACMode.AUTO),
        ("forced", "off", HVACMode.AUTO),
    ],
)
async def test_the_state_comes_from_the_setting(hass, switch, status, shown):
    _, _, entity = climate(hass, *circuit(switch=switch, status=status))
    assert entity.hvac_mode == shown
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]


async def test_off_shows_no_target(hass):
    _, _, entity = climate(hass, *circuit("manual", switch="off"))
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.native_target_temperature is None


@pytest.mark.parametrize(
    "items,device_type",
    [
        (circuit(switch=None), None),
        (circuit(switch_writable=False), None),
        (circuit(switch_options=("automatic", "forced")), None),
        (circuit(switch_options=("cooling", "off")), None),
        (circuit(switch="summer", switch_options=("automatic", "off", "summer")), None),
        (circuit(extra=(scalar(CENTRAL, "automatic", options=("off", "on")),)), None),
        (circuit(extra=(scalar(CONTROL, "ISRC", writable=False),)), None),
        (circuit(extra=(scalar(CONTROL, "constants", writable=False),)), None),
        (circuit(), "icom"),
    ],
    ids=[
        "no_switching",
        "read_only",
        "off_not_offered",
        "nothing_to_switch_on",
        "unknown_value",
        "central_season_switching",
        "room_controller",
        "constant_values",
        "icom_gateway",
    ],
)
async def test_no_off_by_the_switching(hass, items, device_type):
    gateway, _, entity = climate(hass, *items, device_type=device_type)
    assert HVACMode.OFF not in entity.hvac_modes
    assert not entity.supported_features & FEATURE.TURN_OFF
    with pytest.raises((ServiceValidationError, HomeAssistantError)):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_a_switching_off_without_the_rule_is_not_shown_as_off(hass):
    # Read-only: the climate keeps its mode, as before.
    _, _, entity = climate(hass, *circuit(switch="off", switch_writable=False))
    assert entity.hvac_mode == HVACMode.AUTO


async def test_a_mode_offering_off_keeps_its_own_off(hass):
    gateway, _, entity = climate(hass, *circuit(mode_options=("off", "auto", "manual")))
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(MODE, "off")]
    # A switching set to off is no "off" of such a circuit.
    _, _, other = climate(
        hass, *circuit(switch="off", mode_options=("off", "auto", "manual"))
    )
    assert other.hvac_mode == HVACMode.AUTO


# --- switching off and on --------------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", "manual"])
async def test_off_writes_the_switching_once_and_reads_it_back(hass, mode):
    gateway, coordinator, entity = climate(hass, *circuit(mode, switch="forced"))
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(SWITCH, "off")]
    assert gateway.read_back_count(SWITCH) >= 1
    assert coordinator.data[SWITCH].resource.value == "off"
    assert entity.hvac_mode == HVACMode.OFF
    # The previous value is kept to switch on again.
    assert entity.extra_restore_state_data.as_dict()["last_switch_mode"] == "forced"


async def test_on_again_restores_the_previous_value(hass):
    gateway, _, entity = climate(hass, *circuit(switch="forced"))
    await entity.async_set_hvac_mode(HVACMode.OFF)
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(SWITCH, "off"), (SWITCH, "forced")]
    assert entity.hvac_mode == HVACMode.AUTO


async def test_another_mode_is_written_first_then_the_switching(hass):
    gateway, coordinator, entity = climate(hass, *circuit("auto", switch="off"))
    entity._last_switch = "forced"
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual"), (SWITCH, "forced")]
    assert coordinator.data[MODE].resource.value == "manual"
    assert entity.hvac_mode == HVACMode.HEAT


@pytest.mark.parametrize(
    "options,value",
    [(SWITCH_OPTIONS, "automatic"), (("forced", "off"), "forced")],
)
async def test_without_a_kept_value_the_fallback_is_written(hass, options, value):
    gateway, _, entity = climate(hass, *circuit(switch="off", switch_options=options))
    assert entity.hvac_mode == HVACMode.OFF
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(SWITCH, value)]


async def test_a_kept_value_no_longer_offered_takes_the_fallback(hass):
    gateway, _, entity = climate(
        hass, *circuit(switch="off", switch_options=("automatic", "off"))
    )
    entity._last_switch = "forced"
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(SWITCH, "automatic")]


async def test_turn_on_keeps_the_current_mode(hass):
    gateway, _, entity = climate(hass, *circuit("manual", switch="off"))
    entity._last_switch = "forced"
    assert entity.supported_features & FEATURE.TURN_ON
    await entity.async_turn_on()
    assert sent(gateway) == [(SWITCH, "forced")]
    assert entity.hvac_mode == HVACMode.HEAT
    # On already: nothing more is sent.
    await entity.async_turn_on()
    assert gateway.write_count() == 1


async def test_a_value_set_elsewhere_is_kept_for_the_next_on(hass):
    gateway, coordinator, entity = climate(hass, *circuit(switch="automatic"))
    # The select or the app changed the switching since.
    gateway.state[SWITCH] = scalar(SWITCH, "forced", options=SWITCH_OPTIONS)
    poll(coordinator, gateway.state[SWITCH])
    # What every coordinator update does.
    entity._remember_switch()
    assert entity._last_switch == "forced"
    await entity.async_set_hvac_mode(HVACMode.OFF)
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(SWITCH, "off"), (SWITCH, "forced")]


async def test_the_kept_value_survives_a_restart(hass):
    mock_restore_cache_with_extra_data(
        hass,
        ((State("climate.hc1", "off"), {"last_switch_mode": "forced"}),),
    )
    gateway = ContractGateway(*circuit(switch="off"))
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.entity_id = "climate.hc1"
    await add_climate(hass, entity)
    assert entity.hvac_mode == HVACMode.OFF
    await entity.async_turn_on()
    assert sent(gateway) == [(SWITCH, "forced")]


@pytest.mark.parametrize("stored", ["off", "cooling", "nonsense", 3, None])
async def test_a_stored_value_that_switches_nothing_on_is_left_out(hass, stored):
    mock_restore_cache_with_extra_data(
        hass,
        ((State("climate.hc1", "off"), {"last_switch_mode": stored}),),
    )
    gateway = ContractGateway(*circuit(switch="off"))
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.entity_id = "climate.hc1"
    await add_climate(hass, entity)
    assert entity._last_switch is None
    await entity.async_turn_on()
    assert sent(gateway) == [(SWITCH, "automatic")]


async def test_through_the_services_of_home_assistant(hass):
    gateway, _, entity = climate(hass, *circuit(switch="forced"))
    entity_id = await add_climate(hass, entity)
    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == "off"
    await hass.services.async_call(
        "climate",
        "set_hvac_mode",
        {"entity_id": entity_id, "hvac_mode": "auto"},
        blocking=True,
    )
    assert hass.states.get(entity_id).state == "auto"
    assert sent(gateway) == [(SWITCH, "off"), (SWITCH, "forced")]


async def test_a_target_while_off_changes_only_the_setpoint(hass):
    gateway, _, entity = climate(hass, *circuit("manual", switch="off"))
    await entity.async_set_temperature(temperature=21.5)
    assert sent(gateway) == [(MANUAL, 21.5)]
    assert entity.hvac_mode == HVACMode.OFF


async def test_the_season_is_read_again_after_a_change_of_the_switching():
    assert STATUS in after_write_paths(SWITCH)


# --- failure paths ----------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 403, 409])
async def test_a_refused_off_is_sent_once_and_not_read_back(hass, status):
    gateway, _, entity = climate(hass, *circuit())
    gateway.fail_next_write(status)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(SWITCH, "off")]
    assert gateway.read_back_count(SWITCH) == 0
    assert entity.hvac_mode == HVACMode.AUTO


async def test_an_off_without_an_answer_is_decided_by_the_read_back(hass):
    gateway, _, entity = climate(hass, *circuit())
    gateway.fail_next_write(TIMEOUT)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert gateway.read_back_count(SWITCH) >= 1
    # Not confirmed: neither off nor on is claimed.
    assert entity.hvac_mode is None


async def test_an_off_taken_although_the_answer_was_lost_is_confirmed(hass):
    gateway, _, entity = climate(hass, *circuit())
    gateway.fail_next_write(TIMEOUT, applied=True)
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert entity.hvac_mode == HVACMode.OFF


async def test_a_deviating_read_back_is_no_off(hass):
    gateway, coordinator, entity = climate(hass, *circuit())
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert entity.hvac_mode is None
    # The next reading of the switching settles it again.
    poll(coordinator, scalar(SWITCH, "automatic", options=SWITCH_OPTIONS))
    assert entity.hvac_mode == HVACMode.AUTO


async def test_an_unreadable_read_back_claims_nothing(hass):
    gateway, _, entity = climate(hass, *circuit())
    gateway.read_back(MISSING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert entity.hvac_mode is None


async def test_a_rate_limit_sends_once_and_then_nothing(hass):
    gateway, coordinator, entity = climate(hass, *circuit())
    gateway.fail_next_write(429)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.write_count() == 1
    assert gateway.read_back_count(SWITCH) == 0
    # While the cloud pauses, the next command is refused unsent.
    coordinator.control_status = lambda: ("rate_limited", None)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=21)
    assert gateway.write_count() == 1


async def test_a_switching_changed_since_it_was_shown_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit(switch="automatic"))
    gateway.state[SWITCH] = scalar(SWITCH, "forced", options=SWITCH_OPTIONS)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_a_switching_no_longer_offering_off_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit(switch="automatic"))
    gateway.state[SWITCH] = scalar(SWITCH, "automatic", options=("automatic", "forced"))
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


async def test_a_refused_on_leaves_the_circuit_off(hass):
    gateway, _, entity = climate(hass, *circuit(switch="off"))
    gateway.fail_next_write(409)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert sent(gateway) == [(SWITCH, "automatic")]
    assert entity.hvac_mode == HVACMode.OFF


async def test_a_refused_mode_sends_no_switching(hass):
    gateway, coordinator, entity = climate(hass, *circuit("auto", switch="off"))
    gateway.fail_next_write(409, path=MODE)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]
    assert coordinator.data[MODE].resource.value == "auto"
    assert entity.hvac_mode == HVACMode.OFF


async def test_a_mode_written_and_a_refused_switching_stay_off(hass):
    gateway, coordinator, entity = climate(hass, *circuit("auto", switch="off"))
    gateway.fail_next_write(409, path=SWITCH)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual"), (SWITCH, "automatic")]
    # The new mode is confirmed; the circuit stays off and shows it.
    assert coordinator.data[MODE].resource.value == "manual"
    assert entity.hvac_mode == HVACMode.OFF


async def test_a_switching_changed_before_on_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit("auto", switch="off"))
    # Switched on elsewhere since it was shown.
    gateway.state[SWITCH] = scalar(SWITCH, "automatic", options=SWITCH_OPTIONS)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert gateway.sent == []


async def test_an_unconfirmed_on_is_not_sent_again(hass):
    gateway, _, entity = climate(hass, *circuit(switch="off"))
    gateway.fail_next_write(TIMEOUT)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on()
    assert sent(gateway) == [(SWITCH, "automatic")]
    # Not known whether it is on: no mode, and nothing more is sent.
    assert entity.hvac_mode is None
    assert entity.available
    for command in (HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF):
        with pytest.raises(ServiceValidationError):
            await entity.async_set_hvac_mode(command)
    await entity.async_turn_on()
    assert gateway.write_count() == 1
