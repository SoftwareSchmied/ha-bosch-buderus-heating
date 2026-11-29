"""X94: small items of the heating circuit climate and the hot water.

Switching on again (climate and water heater), a target sent with the current
mode, the comfort level of a combination boiler with hot water off, the
readings read after a change of the cooling targets and the value of the
scalding notice. Every value is synthetic; writes run through the real
coordinator and write service on a fake gateway.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from homeassistant.components import persistent_notification as pn
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.components.water_heater import WaterHeaterEntityFeature
from homeassistant.core import State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.dhw_notices import scald_notification_id
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
)
from custom_components.bosch_buderus_heating.write_follow_up import (
    after_write_paths,
    second_pass_candidate,
)
from custom_components.bosch_buderus_heating.writes import DHW_LEVEL_POLICY
from tests.ha_test_helpers import mock_restore_cache_with_extra_data
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_dhw_notices import HIGH, SINGLE, number
from tests.test_heating_climate_cooling import (
    COOLING_LEVEL,
    COOLING_SETPOINT,
    MANUAL,
    MODE,
    ROOT,
    TEMPORARY,
    climate,
    readings,
)
from tests.test_heating_controls import scalar
from tests.test_pointt_water_heater import LEVEL, TARGET, bounded, typed_setup
from tests.test_pointt_water_heater import MODE as DHW_MODE
from tests.test_pointt_water_heater import ROOT as DHW_ROOT
from tests.test_pointt_water_heater import resource as dhw_resource
from tests.test_x60_value_shapes import add_climate

FEATURE = ClimateEntityFeature
HEATING = {"su_wi": "forced", "heat_cool": "heat", "cooling": None}
DHW_MODES = ("Off", "low", "high", "ownprogram", "eco")


def sent(gateway):
    return [(item.path, item.value) for item in gateway.sent]


# --- climate: switching on again ---------------------------------------------


async def test_turn_on_goes_back_to_the_mode_before_the_off(hass):
    gateway, _coordinator, entity = climate(hass, *readings(mode="manual", **HEATING))
    entity_id = await add_climate(hass, entity)
    assert entity.supported_features & FEATURE.TURN_ON
    await hass.services.async_call(
        "climate", "turn_off", {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == "off"
    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": entity_id}, blocking=True
    )
    assert sent(gateway) == [(MODE, "off"), (MODE, "manual")]
    assert hass.states.get(entity_id).state == "heat"
    # Already on: nothing is sent.
    await hass.services.async_call(
        "climate", "turn_on", {"entity_id": entity_id}, blocking=True
    )
    assert gateway.write_count() == 2


async def test_turn_on_without_a_known_mode_takes_auto(hass):
    gateway, _coordinator, entity = climate(hass, *readings(mode="off", **HEATING))
    await add_climate(hass, entity)
    await entity.async_turn_on()
    assert sent(gateway) == [(MODE, "auto")]


async def test_turn_on_takes_the_restored_mode(hass):
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State("climate.hc1", "off"),
                {"last_on_modes": {"heating": "heat", "cooling": "nonsense"}},
            ),
        ),
    )
    gateway = ContractGateway(*readings(mode="off", **HEATING))
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.entity_id = "climate.hc1"
    await add_climate(hass, entity)
    await entity.async_turn_on()
    assert sent(gateway) == [(MODE, "manual")]
    assert entity.extra_restore_state_data.as_dict()["last_on_modes"] == {
        "heating": "heat"
    }


async def test_a_refused_turn_on_sends_once(hass):
    gateway, _coordinator, entity = climate(hass, *readings(mode="off", **HEATING))
    await add_climate(hass, entity)
    gateway.fail_next_write(409)
    with pytest.raises(HomeAssistantError):
        await entity.async_turn_on()
    assert gateway.write_count() == 1


async def test_turn_on_of_an_icom_circuit_off_with_zero(hass):
    items = [
        scalar(MODE, "manual", options=("auto", "manual")),
        scalar(MANUAL, 0, minimum=0),
        scalar(TEMPORARY, -1, minimum=-1, maximum=30),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
    ]
    gateway, _coordinator, entity = climate(hass, *items, device_type="icom")
    entity._last_manual = 21.0
    assert entity.hvac_mode == HVACMode.OFF
    assert entity.supported_features & FEATURE.TURN_ON
    await entity.async_turn_on()
    assert sent(gateway) == [(MANUAL, 21.0)]


async def test_a_locked_climate_offers_no_turn_on(hass):
    _, _, entity = climate(
        hass, *readings(su_wi="cooling", heat_cool="heat", cooling=None, mode="off")
    )
    assert not entity.supported_features & FEATURE.TURN_ON


# --- climate: a target with the current mode ---------------------------------


async def test_a_target_with_the_current_mode_is_written(hass):
    gateway, _coordinator, entity = climate(hass, *readings(mode="manual", **HEATING))
    entity_id = await add_climate(hass, entity)
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": entity_id, "temperature": 21.5, "hvac_mode": "heat"},
        blocking=True,
    )
    assert sent(gateway) == [(MANUAL, 21.5)]


@pytest.mark.parametrize("requested", ["auto", "off", "nonsense"])
async def test_a_target_with_another_mode_is_refused_unsent(hass, requested):
    gateway, _coordinator, entity = climate(hass, *readings(mode="manual", **HEATING))
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_temperature(temperature=21.5, hvac_mode=requested)
    assert raised.value.translation_key == "heating_climate_command"
    assert gateway.sent == []


async def test_a_target_with_the_current_cooling_mode_is_written(hass):
    gateway, _coordinator, entity = climate(hass, *readings(cooling="manual"))
    await entity.async_set_temperature(temperature=22.5, hvac_mode=HVACMode.COOL)
    assert sent(gateway) == [(COOLING_SETPOINT, 22.5)]


# --- water heater: off and on ------------------------------------------------


def water_heater(hass, mode="high", *extra):
    items = [
        dhw_resource(DHW_MODE, mode, writable=True, options=DHW_MODES),
        dhw_resource(DHW_ROOT + "/actualTemp", 48.5),
        dhw_resource(TARGET, 52),
        *extra,
    ]
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway)
    heater = PointTWaterHeater(coordinator, DHW_ROOT)
    heater.hass = hass
    return gateway, coordinator, heater


async def test_the_water_heater_switches_off_and_on_again(hass):
    gateway, _coordinator, heater = water_heater(hass, "high")
    heater._handle_coordinator_update = lambda: heater._remember_on()
    heater._remember_on()
    assert heater.supported_features & WaterHeaterEntityFeature.ON_OFF
    await heater.async_turn_off()
    assert sent(gateway) == [(DHW_MODE, "Off")]
    assert heater.current_operation == "off"
    await heater.async_turn_on()
    assert sent(gateway) == [(DHW_MODE, "Off"), (DHW_MODE, "high")]
    # Already on: nothing is sent.
    await heater.async_turn_on()
    assert gateway.write_count() == 2


async def test_the_water_heater_without_a_known_operation_takes_auto(hass):
    gateway, _coordinator, heater = water_heater(hass, "Off")
    await heater.async_turn_on()
    assert sent(gateway) == [(DHW_MODE, "ownprogram")]


async def test_a_refused_turn_on_of_the_water_heater_sends_once(hass):
    gateway, _coordinator, heater = water_heater(hass, "Off")
    gateway.fail_next_write(409)
    with pytest.raises(HomeAssistantError):
        await heater.async_turn_on()
    assert gateway.write_count() == 1


async def test_a_water_heater_without_off_offers_no_on_off(hass):
    items = [
        dhw_resource(DHW_MODE, "high", writable=True, options=("low", "high")),
        dhw_resource(DHW_ROOT + "/actualTemp", 48.5),
    ]
    gateway = ContractGateway(*items)
    heater = PointTWaterHeater(contract_coordinator(hass, gateway), DHW_ROOT)
    assert not heater.supported_features & WaterHeaterEntityFeature.ON_OFF


# --- combination boiler with hot water off -----------------------------------


@pytest.mark.parametrize(("mode", "shown"), [("high", 55), ("Off", 52), ("off", 52)])
def test_a_combination_boiler_shows_comfort_only_while_hot_water_heats(
    hass, mode, shown
):
    _, heater = typed_setup(
        hass,
        DHW_ROOT,
        dhw_resource(DHW_ROOT + "/dhwType", "combi"),
        bounded(LEVEL + "high", 55, writable=False),
    )
    heater.coordinator.data[DHW_MODE] = type(heater.coordinator.data[DHW_MODE])(
        dhw_resource(DHW_MODE, mode, writable=True, options=DHW_MODES),
        True,
        datetime.now(UTC),
    )
    assert heater.native_target_temperature == shown


# --- the readings read after a change of a cooling target --------------------


@pytest.mark.parametrize("path", [COOLING_SETPOINT, COOLING_LEVEL])
def test_the_cooling_targets_read_the_following_readings(path):
    assert ROOT + "/currentRoomSetpoint" in after_write_paths(path)
    # A target is no mode: no second reading.
    assert not second_pass_candidate(path, 24.0)


async def test_a_cooling_target_written_by_the_climate_reads_them_after(hass):
    gateway, coordinator, entity = climate(hass, *readings(cooling="manual"))
    timers = []

    def later(_hass, delay, action):
        timers.append((delay, action))
        return lambda: None

    with (
        patch.object(coordinator_module, "async_call_later", side_effect=later),
        patch.object(coordinator, "_request_switch_read"),
    ):
        await entity.async_set_temperature(temperature=22.5)
        assert [delay for delay, _ in timers] == [5.0]
        before = len(gateway.reads)
        timers[0][1](datetime.now(UTC))
        coordinator._next_update = {}
        await coordinator.async_refresh()
    assert ROOT + "/currentRoomSetpoint" in gateway.reads[before:]


# --- the value of the scalding notice ----------------------------------------


def scald_text(hass, coordinator) -> str:
    notices = pn._async_get_or_create_notifications(hass)  # type: ignore[attr-defined]
    notice = notices[scald_notification_id(coordinator.config_entry.entry_id, "dhw1")]
    return notice["message"]


async def test_the_notice_names_a_fahrenheit_value_rounded_in_celsius(hass):
    gateway = ContractGateway(number(SINGLE, 140, "F", 122, 158))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, SINGLE, 145, DHW_LEVEL_POLICY)
    # 145 °F is 62.78 °C: shown as 63 °C (half degrees), not 62.7778.
    assert "63 °C" in scald_text(hass, coordinator)
    assert "62.7" not in scald_text(hass, coordinator)


async def test_the_notice_follows_the_unit_of_the_installation(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    gateway = ContractGateway(number(HIGH, 55))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, HIGH, 62, DHW_LEVEL_POLICY)
    # 62 °C is 143.6 °F: shown as 144 °F.
    assert "144 °F" in scald_text(hass, coordinator)


async def test_a_half_degree_stays_a_half_degree(hass):
    gateway = ContractGateway(number(SINGLE, 140, "F", 122, 158))
    coordinator = contract_coordinator(hass, gateway)
    await async_set_control(coordinator, SINGLE, 146, DHW_LEVEL_POLICY)
    # 146 °F is 63.33 °C: shown as 63.5 °C.
    assert "63.5 °C" in scald_text(hass, coordinator)
