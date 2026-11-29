"""X71: the hot water target shown is the one the control writes, and the
reset of a writable current setpoint is confirmed only by a reading that
shows it.

Every value is synthetic; the writes run through the real coordinator and
write service on a fake gateway (``tests/helpers/write_contract``).
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating.dhw_levels import (
    active_level,
    level_setpoint,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    HotWaterSetpointResetButton,
    PointTWaterHeater,
    setpoint_reset_descriptions,
)
from custom_components.bosch_buderus_heating.writes import (
    DHW_CURRENT_SETPOINT_POLICY,
    GENERIC_CONTEXT,
)
from tests.helpers.write_contract import (
    DEVIATING,
    SHOWN,
    ContractGateway,
    contract_coordinator,
)
from tests.test_pointt_water_heater import (
    CURRENT_LEVEL,
    LEVEL,
    MODE,
    ROOT,
    TARGET,
    bounded,
    control_setup,
    resource,
)

MODES = ("Off", "low", "high", "ownprogram", "eco")


def setpoint(value: float, *, writable: bool = True) -> Resource:
    return Resource(
        TARGET,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=30,
            maximum=70,
            writable=writable,
        ),
    )


# --- the target shown --------------------------------------------------------


async def test_extra_hot_water_shows_the_level_the_control_writes(hass):
    """Extra hot water: the gateway reports 65 °C as its setpoint, comfort is
    52 °C (at most 60): the target shown is 52, and a step down writes 51."""
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(LEVEL + "high", 52, 30, 60), setpoint(65, writable=False)
    )
    assert heater.native_target_temperature == 52
    assert (heater.min_temp, heater.max_temp) == (30, 60)
    await heater.async_set_temperature(temperature=heater.native_target_temperature - 1)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 51.0
    )
    assert plant[LEVEL + "high"].value == 51
    assert heater.native_target_temperature == 51


@pytest.mark.parametrize(
    ("mode", "level", "shown"),
    [
        ("low", None, 41),
        ("eco", None, 38),
        ("ownprogram", "eco", 38),
        ("ownprogram", "high", 55),
    ],
)
async def test_the_level_of_the_mode_or_the_schedule_point_is_shown(
    hass, mode, level, shown
):
    readings = [
        bounded(LEVEL + "high", 55),
        bounded(LEVEL + "low", 41),
        bounded(LEVEL + "eco", 38, 30),
        setpoint(60, writable=False),
    ]
    if level is not None:
        readings.append(resource(CURRENT_LEVEL, level))
    _, _coordinator, heater, _ = control_setup(hass, mode, *readings)
    assert heater.native_target_temperature == shown


async def test_a_writable_current_setpoint_is_shown_itself(hass):
    _, _coordinator, heater, _ = control_setup(
        hass, "high", bounded(LEVEL + "high", 52, 30, 60), setpoint(58)
    )
    assert heater.native_target_temperature == 58


async def test_without_a_control_the_reported_setpoint_is_shown(hass):
    _, _coordinator, heater, _ = control_setup(
        hass,
        "high",
        bounded(LEVEL + "high", 52, 30, 60, writable=False),
        setpoint(65, writable=False),
    )
    assert heater.native_target_temperature == 65


# --- the active level --------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "off", "combi", "current", "level"),
    [
        ("high", False, False, None, "high"),
        ("eco", False, False, None, "eco"),
        ("ownprogram", False, False, "low", "low"),
        ("HCprogram", False, False, "high", "high"),
        ("ownprogram", False, False, "comfort", None),
        ("ownprogram", False, False, ["low"], None),
        ("ownprogram", False, True, None, "high"),
        ("Off", True, True, None, None),
        (["high"], False, False, None, None),
    ],
)
def test_the_active_level(code, off, combi, current, level):
    assert active_level(code, off=off, combi=combi, current_level=current) == level


def test_the_setpoint_of_the_active_level():
    readings = {
        MODE: resource(MODE, "ownprogram", writable=True, options=MODES),
        CURRENT_LEVEL: resource(CURRENT_LEVEL, "low"),
        LEVEL + "low": bounded(LEVEL + "low", 45),
        LEVEL + "high": bounded(LEVEL + "high", 55),
    }
    assert level_setpoint(ROOT, readings) == 45
    readings[MODE] = resource(MODE, "Off", writable=True, options=MODES)
    assert level_setpoint(ROOT, readings) is None
    readings[MODE] = resource(MODE, "high", writable=True, options=MODES)
    assert level_setpoint(ROOT, readings) == 55
    del readings[LEVEL + "high"]
    assert level_setpoint(ROOT, readings) is None
    readings[ROOT + "/dhwType"] = resource(ROOT + "/dhwType", "Combi")
    readings[MODE] = resource(MODE, "low", writable=True, options=MODES)
    readings[LEVEL + "high"] = bounded(LEVEL + "high", "x")
    assert level_setpoint(ROOT, readings) is None


# --- the reset ---------------------------------------------------------------


def reset_gateway(*, value: float = 60, level: float = 52, **extra: Resource):
    items = [
        resource(MODE, "high", writable=True, options=MODES),
        setpoint(value),
        bounded(LEVEL + "high", level, 30, 60),
    ]
    return ContractGateway(*items, *extra.values())


def keeps_value(gateway) -> None:
    """The gateway takes the request but keeps the value it reports."""
    gateway.apply = lambda _method, _path, _value: None
    gateway.read_back(SHOWN)


def reset_button(hass, gateway):
    coordinator = contract_coordinator(hass, gateway)
    button = HotWaterSetpointResetButton(
        coordinator,
        ROOT,
        setpoint_reset_descriptions(gateway.state, GENERIC_CONTEXT)[0],
    )
    button.hass = hass
    return coordinator, button


async def test_a_reset_read_back_with_the_old_value_is_not_confirmed(hass):
    """The setpoint stays 60 (the gateway applies the reset late or not at
    all): not confirmed, sent once, read back on the regular schedule."""
    gateway = reset_gateway(value=60, level=52)
    keeps_value(gateway)
    coordinator, button = reset_button(hass, gateway)
    with pytest.raises(HomeAssistantError) as failure:
        await button.async_press()
    assert failure.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARGET) == len(gateway.sleeps) == 3
    assert not coordinator.data[TARGET].available


async def test_a_reset_read_back_with_the_level_setpoint_is_confirmed(hass):
    gateway = reset_gateway(value=60, level=52)
    gateway.read_back(DEVIATING, value=52)
    coordinator, button = reset_button(hass, gateway)
    await button.async_press()
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARGET) == 1
    assert coordinator.data[TARGET].resource.value == 52


async def test_a_reset_read_back_with_another_new_value_is_confirmed(hass):
    gateway = reset_gateway(value=60, level=52)
    gateway.read_back(DEVIATING, value=55)
    coordinator, button = reset_button(hass, gateway)
    await button.async_press()
    assert coordinator.data[TARGET].resource.value == 55


async def test_a_reset_that_changes_nothing_is_confirmed_by_the_level(hass):
    """The setpoint already equals the comfort level: the reset is sent once
    and the unchanged value, the level's setpoint, confirms it."""
    gateway = reset_gateway(value=52, level=52)
    keeps_value(gateway)
    coordinator, button = reset_button(hass, gateway)
    await button.async_press()
    assert gateway.write_count() == 1
    assert coordinator.data[TARGET].resource.value == 52


async def test_the_level_is_read_in_the_request_of_the_reset(hass):
    """The comfort level changed on the gateway since the last poll (52 ->
    55) and the setpoint already reads 55: the level read with the reset
    confirms it."""
    gateway = reset_gateway(value=55, level=52)
    coordinator, button = reset_button(hass, gateway)
    gateway.state[LEVEL + "high"] = bounded(LEVEL + "high", 55, 30, 60)
    keeps_value(gateway)
    await button.async_press()
    assert gateway.write_count() == 1
    assert coordinator.data[LEVEL + "high"].resource.value == 55


async def test_an_unchanged_value_without_a_known_level_is_not_confirmed(hass):
    gateway = ContractGateway(
        resource(MODE, "ownprogram", writable=True, options=MODES), setpoint(52)
    )
    keeps_value(gateway)
    _coordinator, button = reset_button(hass, gateway)
    with pytest.raises(HomeAssistantError) as failure:
        await button.async_press()
    assert failure.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


def test_the_answer_of_the_request_itself_needs_a_valid_value_only():
    rule = DHW_CURRENT_SETPOINT_POLICY.sentinel_confirms
    assert rule is not None
    assert rule(setpoint(52), None, {})
    assert not rule(setpoint(-1), None, {})
    assert not rule(replace(setpoint(52), value=80), None, {})
    # On a read-back the old value alone confirms nothing.
    assert not rule(setpoint(52), setpoint(52), {})
    assert rule(setpoint(52), setpoint(60), {})


def test_the_water_heater_and_the_button_share_the_level(hass):
    """The same active level decides both (no second rule)."""
    _, coordinator, heater, _ = control_setup(
        hass, "high", bounded(LEVEL + "high", 52, 30, 60), setpoint(65, writable=False)
    )
    assert isinstance(heater, PointTWaterHeater)
    readings = {path: item.resource for path, item in coordinator.data.items()}
    assert level_setpoint(ROOT, readings) == heater.native_target_temperature
