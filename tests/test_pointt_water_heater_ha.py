"""Native HA services, translations and registry continuity for PointT hot water."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from homeassistant.components.water_heater import (
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.const import EntityCategory, Platform
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    HotWaterSetpointResetButton,
    setpoint_reset_descriptions,
)
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
)
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    MISSING,
    REFUSED_STATUSES,
    ContractGateway,
    contract_coordinator,
)
from tests.test_pointt_water_heater import (
    LEVEL,
    MODE,
    ROOT,
    TARGET,
    bounded,
    resource,
    setup,
    with_readings,
)


@pytest.mark.parametrize("fahrenheit", [False, True])
@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.usefixtures("legacy_platform_runtime")
async def test_native_water_heater_services_and_preserved_controls(
    hass, enable_custom_integrations, fahrenheit, language
):
    hass.config.language = language
    if fahrenheit:
        hass.config.units = US_CUSTOMARY_SYSTEM
    entry, coordinator, expected, _ = setup(hass)
    runtime = entry.runtime_data
    registry = er.async_get(hass)
    original = registry.async_get_or_create(
        "select",
        DOMAIN,
        "gateway:dhwCircuits:dhw2:operationMode:control",
        suggested_object_id="existing_hot_water_mode",
        config_entry=entry,
    )
    registry.async_update_entity(
        original.entity_id, name="Meine Betriebsart", icon="mdi:star"
    )
    platforms = [Platform.WATER_HEATER, Platform.SELECT]

    async def start(hass, config):
        config.runtime_data = runtime
        await hass.config_entries.async_forward_entry_setups(config, platforms)
        return True

    async def stop(hass, config):
        result = await hass.config_entries.async_unload_platforms(config, platforms)
        await coordinator.async_shutdown()
        return result

    with (
        patch(
            "custom_components.bosch_buderus_heating.async_setup_entry",
            side_effect=start,
        ),
        patch(
            "custom_components.bosch_buderus_heating.async_unload_entry",
            side_effect=stop,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        heater_id = registry.async_get_entity_id(
            "water_heater", DOMAIN, expected.unique_id
        )
        assert heater_id
        state = hass.states.get(heater_id)
        assert state.state == "ownprogram"
        assert state.attributes["current_temperature"] == (
            119.3 if fahrenheit else 48.5
        )
        assert state.attributes["temperature"] == (125.6 if fahrenheit else 52)
        # X94: off and on as well.
        assert state.attributes["supported_features"] == (
            WaterHeaterEntityFeature.OPERATION_MODE | WaterHeaterEntityFeature.ON_OFF
        )
        assert state.attributes["operation_list"] == [
            "off",
            "low",
            "high",
            "ownprogram",
            "eco",
        ]
        assert (
            not {"min_temp", "max_temp", "target_temp_step"} & state.attributes.keys()
        )
        current = registry.async_get(original.entity_id)
        assert current.name == "Meine Betriebsart" and current.icon == "mdi:star"
        assert current.entity_category == EntityCategory.CONFIG
        assert registry.async_get(heater_id).device_id == current.device_id
        translations = await async_get_translations(hass, language, "entity", {DOMAIN})
        prefix = f"component.{DOMAIN}.entity.water_heater.pointt_dhw"
        assert translations[prefix + ".state.high"] == (
            "Komfort" if language == "de" else "Comfort"
        )
        assert translations[prefix + ".state.eco"] == "Eco+"
        assert (
            translations[prefix + ".state_attributes.operation_mode.state.low"] == "Eco"
        )
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "water_heater",
                "set_temperature",
                {"entity_id": heater_id, "temperature": 45},
                blocking=True,
            )
        coordinator.client.put_resource_value.assert_not_awaited()
        await hass.services.async_call(
            "water_heater",
            "set_operation_mode",
            {"entity_id": heater_id, "operation_mode": "high"},
            blocking=True,
        )
        coordinator.client.put_resource_value.assert_awaited_once_with(
            "gateway", MODE, "high"
        )
        assert hass.states.get(heater_id).state == "high"
        assert hass.states.get(heater_id).attributes["temperature"] is None
        await coordinator.async_refresh()
        assert hass.states.get(heater_id).attributes["temperature"] == (
            125.6 if fahrenheit else 52
        )
        registry.async_update_entity(heater_id, name="Mein Warmwasser")
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert registry.async_get(original.entity_id).id == original.id
        assert registry.async_get(heater_id).name == "Mein Warmwasser"
        assert hass.states.get(heater_id).state == "high"
        await hass.services.async_call(
            "water_heater",
            "set_operation_mode",
            {"device_id": current.device_id, "operation_mode": "off"},
            blocking=True,
        )
        assert coordinator.data[MODE].resource.value == "Off"
        assert await hass.config_entries.async_unload(entry.entry_id)
        registry.async_update_entity(
            heater_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert (
            registry.async_get(heater_id).disabled_by is er.RegistryEntryDisabler.USER
        )
        disabled_state = hass.states.get(heater_id)
        if hasattr(WaterHeaterEntity, "native_temperature_unit"):
            # Home Assistant 2026.11 shows no state for a disabled entity.
            assert disabled_state is None
        else:  # older releases keep a restored placeholder
            assert disabled_state.state == "unavailable"
            assert disabled_state.attributes["restored"] is True
        assert registry.async_get(original.entity_id).disabled_by is None
        assert await hass.config_entries.async_unload(entry.entry_id)


def _platform_patches(runtime, coordinator, platforms):
    async def start(hass, config):
        config.runtime_data = runtime
        await hass.config_entries.async_forward_entry_setups(config, platforms)
        return True

    async def stop(hass, config):
        result = await hass.config_entries.async_unload_platforms(config, platforms)
        await coordinator.async_shutdown()
        return result

    return (
        patch(
            "custom_components.bosch_buderus_heating.async_setup_entry",
            side_effect=start,
        ),
        patch(
            "custom_components.bosch_buderus_heating.async_unload_entry",
            side_effect=stop,
        ),
    )


@pytest.mark.parametrize("fahrenheit", [False, True])
@pytest.mark.usefixtures("legacy_platform_runtime")
async def test_the_temperature_control_through_the_services(
    hass, enable_custom_integrations, fahrenheit
):
    """P09.1: the service sets the active level once; its limits and step
    are capabilities, which follow the mode (none while hot water is off)."""
    if fahrenheit:
        hass.config.units = US_CUSTOMARY_SYSTEM
    entry, coordinator, expected, plant = setup(hass, mode="high")
    with_readings(coordinator, plant, bounded(LEVEL + "high", 48))
    registry = er.async_get(hass)
    first, second = _platform_patches(
        entry.runtime_data, coordinator, [Platform.WATER_HEATER]
    )
    with first, second:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        heater_id = registry.async_get_entity_id(
            "water_heater", DOMAIN, expected.unique_id
        )
        state = hass.states.get(heater_id)
        assert state.attributes["supported_features"] == (
            WaterHeaterEntityFeature.OPERATION_MODE
            | WaterHeaterEntityFeature.TARGET_TEMPERATURE
            | WaterHeaterEntityFeature.ON_OFF
        )
        assert (state.attributes["min_temp"], state.attributes["max_temp"]) == (
            (104, 131) if fahrenheit else (40, 55)
        )
        # The step of whole degrees Celsius, shown in the unit of the system.
        step = 1.8 if fahrenheit else 1.0
        assert state.attributes["target_temp_step"] == step
        capabilities = registry.async_get(heater_id).capabilities
        assert capabilities["target_temp_step"] == step
        await hass.services.async_call(
            "water_heater",
            "set_temperature",
            {"entity_id": heater_id, "temperature": 122 if fahrenheit else 50},
            blocking=True,
        )
        coordinator.client.put_resource_value.assert_awaited_once_with(
            "gateway", LEVEL + "high", 50.0
        )
        # X71: the confirmed level is shown at once.
        assert hass.states.get(heater_id).attributes["temperature"] == (
            122 if fahrenheit else 50
        )
        await hass.services.async_call(
            "water_heater",
            "set_operation_mode",
            {"entity_id": heater_id, "operation_mode": "off"},
            blocking=True,
        )
        state = hass.states.get(heater_id)
        assert state.attributes["supported_features"] == (
            WaterHeaterEntityFeature.OPERATION_MODE | WaterHeaterEntityFeature.ON_OFF
        )
        assert not {"min_temp", "max_temp", "target_temp_step"} & set(state.attributes)
        assert "target_temp_step" not in registry.async_get(heater_id).capabilities
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                "water_heater",
                "set_temperature",
                {"entity_id": heater_id, "temperature": 122 if fahrenheit else 50},
                blocking=True,
            )
        assert coordinator.client.put_resource_value.await_count == 2
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("fahrenheit", "written"),
    [(120, 49.0), (122, 50.0), (125, 52.0), (126, 52.0), (130, 54.0), (131, 55.0)],
)
@pytest.mark.usefixtures("legacy_platform_runtime")
async def test_a_fahrenheit_target_writes_the_nearest_whole_degree(
    hass, enable_custom_integrations, fahrenheit, written
):
    """Home Assistant converts a target set in °F into °C (125 °F is
    51.67 °C): the nearest whole degree is written once, never refused for
    lying between two degrees."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    entry, coordinator, expected, plant = setup(hass, mode="high")
    with_readings(coordinator, plant, bounded(LEVEL + "high", 48))
    registry = er.async_get(hass)
    first, second = _platform_patches(
        entry.runtime_data, coordinator, [Platform.WATER_HEATER]
    )
    with first, second:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        heater_id = registry.async_get_entity_id(
            "water_heater", DOMAIN, expected.unique_id
        )
        await hass.services.async_call(
            "water_heater",
            "set_temperature",
            {"entity_id": heater_id, "temperature": fahrenheit},
            blocking=True,
        )
        coordinator.client.put_resource_value.assert_awaited_once_with(
            "gateway", LEVEL + "high", written
        )
        assert await hass.config_entries.async_unload(entry.entry_id)


# P09.1 (U-24 q1): the reset button of a writable current setpoint.
SETPOINT = Resource(
    TARGET,
    value=52,
    has_value=True,
    metadata=ResourceMetadata(
        resource_type="floatValue", unit="C", minimum=30, maximum=60, writable=True
    ),
)


def test_a_reset_button_only_for_a_writable_current_setpoint():
    mode = resource(MODE, "high", writable=True, options=("high",))
    (description,) = setpoint_reset_descriptions(
        {MODE: mode, TARGET: SETPOINT}, GENERIC_CONTEXT
    )
    assert description.key == ROOT
    assert description.translation_key == "dhw_setpoint_reset"
    assert description.entity_category == EntityCategory.CONFIG
    assert description.entity_registry_enabled_default is False
    not_writable = replace(
        SETPOINT, metadata=replace(SETPOINT.metadata, writable=False)
    )
    assert not setpoint_reset_descriptions(
        {MODE: mode, TARGET: not_writable}, GENERIC_CONTEXT
    )
    no_limits = replace(SETPOINT, metadata=replace(SETPOINT.metadata, minimum=None))
    assert not setpoint_reset_descriptions(
        {MODE: mode, TARGET: no_limits}, GENERIC_CONTEXT
    )
    # Never on a room controller, never without the circuit's mode.
    assert not setpoint_reset_descriptions({MODE: mode, TARGET: SETPOINT}, RRC_CONTEXT)
    assert not setpoint_reset_descriptions({TARGET: SETPOINT}, GENERIC_CONTEXT)


def _button(hass, gateway):
    coordinator = contract_coordinator(hass, gateway)
    button = HotWaterSetpointResetButton(
        coordinator,
        ROOT,
        setpoint_reset_descriptions(gateway.state, GENERIC_CONTEXT)[0],
    )
    button.hass = hass
    return coordinator, button


def _gateway():
    return ContractGateway(
        resource(MODE, "high", writable=True, options=("high",)), SETPOINT
    )


async def test_the_reset_writes_minus_one_once_and_a_valid_setpoint_confirms(hass):
    gateway = _gateway()
    # The gateway shows the setpoint of the active level again.
    gateway.read_back(DEVIATING, value=48)
    coordinator, button = _button(hass, gateway)
    assert (
        button.unique_id == "synthetic-gateway:dhwCircuits:dhw2:currentSetpoint:clear"
    )
    assert button.available
    await button.async_press()
    assert [(item.method, item.path, item.value) for item in gateway.sent] == [
        ("PUT", TARGET, -1.0)
    ]
    assert gateway.read_back_count(TARGET) == 1
    assert coordinator.data[TARGET].resource.value == 48


async def test_a_reset_is_sent_also_while_the_setpoint_reads_minus_one(hass):
    """A current reading never stands for the reset: it is sent once."""
    gateway = ContractGateway(
        resource(MODE, "high", writable=True, options=("high",)),
        replace(SETPOINT, value=-1),
    )
    gateway.read_back(DEVIATING, value=50)
    _coordinator, button = _button(hass, gateway)
    await button.async_press()
    assert gateway.write_count("PUT", TARGET) == 1


@pytest.mark.parametrize(
    ("mode", "value"),
    [
        # The reading still shows -1, lies outside the limits or is missing.
        (CONFIRMED, None),
        (DEVIATING, 75),
        (DEVIATING, 20),
        (DEVIATING, "52"),
        (MISSING, None),
    ],
)
async def test_a_reset_without_a_valid_setpoint_is_not_confirmed(hass, mode, value):
    gateway = _gateway()
    if value is None:
        gateway.read_back(mode)
    else:
        gateway.read_back(mode, value=value)
    coordinator, button = _button(hass, gateway)
    with pytest.raises(HomeAssistantError) as failure:
        await button.async_press()
    assert failure.value.translation_key == "write_not_confirmed"
    # Sent once, never again; read back on the regular schedule.
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARGET) == len(gateway.sleeps) == 3
    assert not coordinator.data[TARGET].available


@pytest.mark.parametrize("status", REFUSED_STATUSES)
async def test_a_refused_reset_reads_nothing_back(hass, status):
    gateway = _gateway()
    gateway.fail_next_write(status)
    coordinator, button = _button(hass, gateway)
    with pytest.raises(HomeAssistantError):
        await button.async_press()
    assert gateway.write_count() == 1
    assert gateway.read_back_count(TARGET) == 0
    assert coordinator.data[TARGET].resource.value == 52


async def test_a_reset_button_needs_a_writable_setpoint_when_pressed(hass):
    gateway = _gateway()
    coordinator, button = _button(hass, gateway)
    with_readings(
        coordinator,
        gateway.state,
        replace(SETPOINT, metadata=replace(SETPOINT.metadata, writable=False)),
    )
    assert not button.available
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert gateway.write_count() == 0
