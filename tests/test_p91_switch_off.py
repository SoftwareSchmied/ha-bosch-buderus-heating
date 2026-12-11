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

from dataclasses import replace
from datetime import timedelta

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import circuit_switch_off
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt import ResourceNotFound
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.write_follow_up import after_write_paths
from tests.ha_test_helpers import mock_restore_cache_with_extra_data
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    SHOWN,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
    write_error,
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


def central(value: str = "forcedHeat"):
    """The central season switching as a K40 reports it."""
    return scalar(CENTRAL, value, options=("off", "automatic", "forcedHeat"))


def climate(hass, *items, device_type: str | None = None, **kwargs):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type, **kwargs)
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
        (circuit(extra=(central(),)), None),
        (circuit(extra=(scalar(CONTROL, "ISRC", writable=False),)), None),
        (circuit(extra=(scalar(CONTROL, "constants", writable=False),)), None),
        (circuit(), "icom"),
        (
            circuit(
                switch="cooling",
                status="cooling",
                switch_options=("automatic", "forced", "cooling", "off"),
            ),
            None,
        ),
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
        "cooling_only",
    ],
)
async def test_no_off_by_the_switching(hass, items, device_type):
    gateway, _, entity = climate(hass, *items, device_type=device_type)
    assert HVACMode.OFF not in entity.hvac_modes
    assert not entity.supported_features & FEATURE.TURN_OFF
    with pytest.raises((ServiceValidationError, HomeAssistantError)):
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent == []


@pytest.mark.parametrize(
    "items",
    [
        circuit(switch="off", switch_writable=False),
        circuit(switch="off", extra=(scalar(CONTROL, "ISRC", writable=False),)),
        circuit(switch="off", extra=(scalar(CONTROL, "constants", writable=False),)),
    ],
    ids=["read_only", "room_controller", "constant_values"],
)
async def test_a_switching_off_without_the_rule_is_not_shown_as_off(hass, items):
    # Read-only, or a control type the rule leaves out (also when it comes
    # after the circuit was switched off) while the plant reports the
    # circuit's status as heating: the climate keeps its mode, as before.
    _, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.AUTO


@pytest.mark.parametrize("control", ["ISRC", "constants"])
@pytest.mark.parametrize("switch", ["off", "automatic", None])
async def test_a_status_off_shows_off_with_isrc_or_constant_values(
    hass, control, switch
):
    """With the control type ISRC or constants the climate shows off, for
    display only, while the plant reports the circuit's status
    (``currentSuWiMode``) as off, as the apps show such a circuit idle,
    whatever its control type; the setting of the switching does not
    decide. Nothing is offered or written for it."""
    items = circuit(
        switch=switch,
        status="off",
        extra=(scalar(CONTROL, control, writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.OFF
    # The state shown is one of the modes listed (HomeKit, cards).
    assert entity.hvac_mode in entity.hvac_modes
    assert entity.native_target_temperature is None
    assert not entity.supported_features & FEATURE.TURN_OFF
    assert not entity.supported_features & FEATURE.TURN_ON
    # ISRC: the note that the plant reports the circuit idle (its mode stays
    # writable); constants: read only, the general message as before.
    key = (
        "heating_climate_command" if control == "constants" else "hc_climate_status_off"
    )
    for call in (
        entity.async_turn_on,
        entity.async_turn_off,
        lambda: entity.async_set_hvac_mode(HVACMode.OFF),
        lambda: entity.async_set_temperature(temperature=22),
    ):
        with pytest.raises(ServiceValidationError) as err:
            await call()
        assert err.value.translation_key == key
    assert gateway.sent == []
    if control == "constants":
        # Read-only as before: no mode either.
        for command in (HVACMode.HEAT, HVACMode.AUTO):
            with pytest.raises((ServiceValidationError, HomeAssistantError)):
                await entity.async_set_hvac_mode(command)
        assert gateway.sent == []
    else:
        # The mode stays writable as before; the switching is never written.
        await entity.async_set_hvac_mode(HVACMode.HEAT)
        assert sent(gateway) == [(MODE, "manual")]
        assert entity.hvac_mode == HVACMode.OFF


@pytest.mark.parametrize("control", ["ISRC", "constants"])
async def test_a_status_off_needs_a_current_known_reading(hass, control):
    """Without a valid reading of the status, or with another value, the
    climate shows its mode as before."""
    extra = (scalar(CONTROL, control, writable=False),)
    _, coordinator, entity = climate(hass, *circuit(status="forced", extra=extra))
    assert entity.hvac_mode == HVACMode.AUTO
    _, coordinator, entity = climate(hass, *circuit(status="off", extra=extra))
    assert entity.hvac_mode == HVACMode.OFF
    shown = coordinator.data[STATUS]
    coordinator.data[STATUS] = replace(shown, freshness=Freshness.STALE)
    assert entity.hvac_mode == HVACMode.AUTO
    del coordinator.data[STATUS]
    assert entity.hvac_mode == HVACMode.AUTO


OPTIONS_WITH_OFF = ("off", "auto", "manual")


async def test_an_isrc_circuit_off_by_its_own_mode_turns_on_as_before(hass):
    """m12: an ISRC circuit whose own mode is off is off by that mode, not
    for display only, while the plant reports its status off as well:
    on and off are offered and ``turn_on`` writes auto, as before."""
    items = circuit(
        "off",
        switch=None,
        status="off",
        mode_options=OPTIONS_WITH_OFF,
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.supported_features & FEATURE.TURN_ON
    assert entity.supported_features & FEATURE.TURN_OFF
    await entity.async_turn_on()
    assert sent(gateway) == [(MODE, "auto")]


@pytest.mark.parametrize("mode", ["auto", "manual"])
async def test_a_status_off_with_a_mode_offering_off_offers_no_on_or_off(hass, mode):
    """m12: off only from the status (its own mode is not off) offers no on
    or off even where the mode offers off; both are refused, and only the
    mode itself stays writable."""
    items = circuit(
        mode,
        switch=None,
        status="off",
        mode_options=OPTIONS_WITH_OFF,
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.OFF
    assert not entity.supported_features & FEATURE.TURN_ON
    assert not entity.supported_features & FEATURE.TURN_OFF
    for call in (entity.async_turn_on, entity.async_turn_off):
        with pytest.raises(ServiceValidationError) as err:
            await call()
        assert err.value.translation_key == "hc_climate_status_off"
    assert gateway.sent == []
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert sent(gateway) == [(MODE, "off")]


@pytest.mark.parametrize("mode", ["auto", "manual"])
@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"hvac_mode": HVACMode.HEAT},
        {"hvac_mode": HVACMode.AUTO},
        {"hvac_mode": HVACMode.OFF},
    ],
)
async def test_a_status_off_offers_and_takes_no_target(hass, mode, extra):
    """While off is shown only from the status, no target is offered or
    shown, and a target command is refused alike with or without a mode
    sent along (the shown off or the circuit's own mode)."""
    items = circuit(
        mode,
        switch=None,
        status="off",
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.OFF
    assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE
    assert entity.native_target_temperature is None
    assert "temperature" not in entity.extra_state_attributes
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_set_temperature(temperature=22, **extra)
    assert err.value.translation_key == "hc_climate_status_off"
    assert gateway.sent == []


async def test_an_isrc_target_is_offered_again_once_the_status_is_on(hass):
    """The same circuit with a status that is not off offers and writes its
    target as before."""
    items = circuit(
        "manual",
        switch=None,
        status="forced",
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.hvac_modes == [HVACMode.HEAT, HVACMode.AUTO]
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
    await entity.async_set_temperature(temperature=22, hvac_mode=HVACMode.HEAT)
    assert sent(gateway) == [(MANUAL, 22.0)]


@pytest.mark.parametrize("mode", ["auto", "manual"])
async def test_a_status_off_lists_off_and_refuses_it_unsent(hass, mode):
    """RVB-FX5: off shown only from the status of an ISRC circuit whose mode
    offers no off is listed among its modes, like the read-only off of
    ``constants`` (HomeKit and cards need the state among the modes). It
    offers no on or off, and choosing off is refused with its own message,
    nothing sent; the other modes stay writable."""
    items = circuit(
        mode,
        switch=None,
        status="off",
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    assert not entity.supported_features & (FEATURE.TURN_ON | FEATURE.TURN_OFF)
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert err.value.translation_key == "hc_climate_status_off"
    assert gateway.sent == []
    other = HVACMode.HEAT if mode == "auto" else HVACMode.AUTO
    await entity.async_set_hvac_mode(other)
    assert sent(gateway) == [(MODE, "manual" if mode == "auto" else "auto")]


async def test_a_status_off_through_the_services_of_home_assistant(hass):
    """RVB-FX5: the state off is among the modes of the state object, and
    ``climate.set_hvac_mode`` off reaches the climate and is refused with
    its own message, nothing sent."""
    items = circuit(
        "auto",
        switch=None,
        status="off",
        extra=(scalar(CONTROL, "ISRC", writable=False),),
    )
    gateway, _, entity = climate(hass, *items)
    entity_id = await add_climate(hass, entity)
    state = hass.states.get(entity_id)
    assert state.state == HVACMode.OFF
    assert HVACMode.OFF in state.attributes["hvac_modes"]
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": entity_id, "hvac_mode": "off"},
            blocking=True,
        )
    assert err.value.translation_key == "hc_climate_status_off"
    assert gateway.sent == []


async def test_an_isrc_circuit_off_by_its_own_mode_turns_on_in_its_mode_before(
    hass,
):
    """X94 also for an ISRC circuit off by its own mode while the status is
    off: on again in the mode it had before the off, not always auto."""
    gateway, coordinator, entity = climate(
        hass,
        *circuit(
            "manual",
            switch=None,
            status="forced",
            mode_options=OPTIONS_WITH_OFF,
            extra=(scalar(CONTROL, "ISRC", writable=False),),
        ),
    )
    entity._remember_on_mode()
    gateway.state[MODE] = scalar(MODE, "off", options=OPTIONS_WITH_OFF)
    poll(coordinator, gateway.state[MODE])
    gateway.state[STATUS] = scalar(
        STATUS, "off", writable=False, options=("off", "forced", "cooling")
    )
    poll(coordinator, gateway.state[STATUS])
    assert entity.hvac_mode == HVACMode.OFF
    await entity.async_turn_on()
    assert sent(gateway) == [(MODE, "manual")]


async def test_a_status_off_alone_does_not_show_off(hass):
    """Another control type keeps the rule of the switching (P91): the
    status alone never shows off."""
    _, _, entity = climate(hass, *circuit(switch="automatic", status="off"))
    assert entity.hvac_mode == HVACMode.AUTO
    _, _, entity = climate(
        hass,
        *circuit(
            switch=None,
            status="off",
            extra=(scalar(CONTROL, "weather", writable=False),),
        ),
    )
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
    # The next regular reading of the switching settles it again.
    gateway.read_back(SHOWN)
    gateway.state[SWITCH] = scalar(SWITCH, "automatic", options=SWITCH_OPTIONS)
    coordinator._paths_by_group = {PollGroup.CONTROL: (SWITCH,)}
    reads = gateway.reads.count(SWITCH)
    await coordinator.async_refresh()
    assert gateway.reads.count(SWITCH) > reads
    assert coordinator.last_update_success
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


# --- review follow-ups -----------------------------------------------------------


async def test_a_central_season_switching_keeps_the_mode_shown(hass):
    gateway, _, entity = climate(hass, *circuit(switch="off", extra=(central(),)))
    assert entity.hvac_mode == HVACMode.AUTO
    assert HVACMode.OFF not in entity.hvac_modes
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]


async def test_a_central_season_switching_known_only_from_the_inventory(hass):
    _, coordinator, entity = climate(hass, *circuit())
    coordinator.resources[CENTRAL] = central()
    assert HVACMode.OFF not in entity.hvac_modes


async def test_a_switching_reported_as_not_used_decides_nothing(hass):
    items = circuit(switch="off")
    items[-1] = replace(items[-1], metadata=replace(items[-1].metadata, used=False))
    gateway, _, entity = climate(hass, *items)
    # As before: the mode is shown and can be changed.
    assert entity.hvac_mode == HVACMode.AUTO
    assert HVACMode.OFF not in entity.hvac_modes
    await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]


async def test_a_failing_reading_holds_the_off_only_within_its_validity(hass):
    gateway, coordinator, entity = climate(hass, *circuit(switch="off"))
    assert entity.hvac_mode == HVACMode.OFF
    # A regular cycle in which the gateway answers the switching with 500.
    del gateway.state[SWITCH]
    original = gateway._shown

    def shown(path):
        if path == SWITCH:
            raise write_error(500, path)
        return original(path)

    gateway._shown = shown
    coordinator._paths_by_group = {PollGroup.CONTROL: (SWITCH,)}
    await coordinator.async_refresh()
    assert SWITCH in gateway.reads
    snapshot = coordinator.data[SWITCH]
    assert snapshot.freshness is Freshness.STALE
    # Within the validity limit the last good reading is shown (as the
    # sensors do), but without a current one nothing is sent.
    assert entity.hvac_mode == HVACMode.OFF
    for command in (HVACMode.HEAT, HVACMode.AUTO, HVACMode.OFF):
        with pytest.raises(HomeAssistantError):
            await entity.async_set_hvac_mode(command)
    # Past it: the switching decides nothing, the mode is shown again.
    limit = coordinator.validity_limit(snapshot)
    assert limit is not None
    coordinator.data[SWITCH] = replace(
        snapshot, last_success=snapshot.last_success - limit - timedelta(minutes=1)
    )
    assert entity.hvac_mode == HVACMode.AUTO
    assert gateway.sent == []


@pytest.mark.parametrize(
    "failure,shown",
    [(500, HVACMode.AUTO), (404, None)],
    ids=["for_now", "refused"],
)
async def test_a_failing_reading_of_a_switching_on(hass, failure, shown):
    """A reading of the switching that fails for now (a server error) keeps
    the last value shown within its validity limit, as the sensors do; one
    the gateway refuses (not found) leaves it unknown whether the circuit is
    off, so no mode is shown. Without a current reading nothing is sent."""
    gateway, coordinator, entity = climate(hass, *circuit(switch="automatic"))
    assert entity.hvac_mode == HVACMode.AUTO
    del gateway.state[SWITCH]
    original = gateway._shown

    def answer(path):
        if path == SWITCH:
            if failure == 404:
                raise ResourceNotFound(path, 404)
            raise write_error(failure, path)
        return original(path)

    gateway._shown = answer
    coordinator._paths_by_group = {PollGroup.CONTROL: (SWITCH,)}
    await coordinator.async_refresh()
    assert SWITCH in gateway.reads
    assert entity.hvac_mode == shown
    for command in (HVACMode.HEAT, HVACMode.OFF):
        with pytest.raises(HomeAssistantError):
            await entity.async_set_hvac_mode(command)
    assert gateway.sent == []


async def test_an_unconfirmed_mode_sends_no_switching(hass):
    gateway, coordinator, entity = climate(hass, *circuit("auto", switch="off"))
    gateway.fail_next_write(TIMEOUT, path=MODE)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]
    assert coordinator.data[SWITCH].resource.value == "off"


async def test_a_cycle_failing_between_mode_and_switching_sends_no_switching(hass):
    gateway, coordinator, entity = climate(hass, *circuit("auto", switch="off"))
    apply = gateway.apply

    def apply_then_fail(method, path, value):
        apply(method, path, value)
        if path == MODE:
            # A regular reading of the switching failed in the meantime.
            shown = coordinator.data[SWITCH]
            coordinator.data[SWITCH] = replace(shown, freshness=Freshness.STALE)

    gateway.apply = apply_then_fail
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert sent(gateway) == [(MODE, "manual")]
    # The new mode is confirmed; the circuit is not claimed on.
    assert coordinator.data[MODE].resource.value == "manual"
    assert entity.hvac_mode != HVACMode.HEAT


async def test_turn_off_while_off_sends_nothing(hass):
    gateway, _, entity = climate(hass, *circuit(switch="off"))
    await entity.async_turn_off()
    assert gateway.sent == []
    assert entity.hvac_mode == HVACMode.OFF


async def test_before_the_room_controller_check_the_mode_is_shown(hass):
    # Known limit: the switching is no control before that check finished.
    _, _, entity = climate(hass, *circuit(switch="off"), room_controller_checked=False)
    assert entity.hvac_mode == HVACMode.AUTO
    assert HVACMode.OFF not in entity.hvac_modes


async def test_no_switching_path_is_read_for_an_icom_climate(hass):
    _, _, entity = climate(hass, *circuit(), device_type="icom")
    assert SWITCH not in entity.extra_resource_paths


async def test_a_switching_shown_off_without_a_current_reading_sends_nothing(hass):
    gateway, coordinator, entity = climate(hass, *circuit(switch="off"))
    shown = coordinator.data[SWITCH]
    # Its own reading failed in the last cycle; the cycle itself succeeded.
    coordinator.data[SWITCH] = replace(shown, freshness=Freshness.STALE)
    assert entity.hvac_mode is None
    for command in (HVACMode.HEAT, HVACMode.AUTO):
        with pytest.raises(ServiceValidationError):
            await entity.async_set_hvac_mode(command)
    # Shown from another current reading (such as a local one): off, but a
    # change needs the cloud's current reading, so nothing is sent either.
    display = coordinator.display_snapshot
    coordinator.display_snapshot = lambda path: (
        shown if path == SWITCH else display(path)
    )
    assert entity.hvac_mode == HVACMode.OFF
    for command in (HVACMode.HEAT, HVACMode.AUTO):
        with pytest.raises(ServiceValidationError):
            await entity.async_set_hvac_mode(command)
    assert gateway.sent == []
