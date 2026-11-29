"""X117: the maintenance state of the appliance and the power constraints.

(a) The maintenance request, the first maintenance request and the locking
fault of the appliance (a heating system without a room controller) have
curated names and are enabled by default; the two that read "true" or
"false" show on or off. A room controller keeps its own entities for them.
(b) Every other local power constraint state is a curated, disabled sensor
with the states active and inactive, like the silent mode. (c) No numeric
power limit: no plant reports one.
"""

from __future__ import annotations

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.local_only import (
    CATALOG,
    STATE,
    definition_for,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.test_local_only import by_path, coordinator_with, text, track

MAINTENANCE = "/system/appliance/maintenanceRequest"
FIRST_MAINTENANCE = "/system/appliance/firstMaintenanceRequest"
LOCKING = "/system/appliance/lockingError"
ROOT = "/system/powerConstraints"
STATES = (
    (
        "dhwReduceTempOnAlarm/status",
        "power_constraint_dhw_reduce_on_alarm",
        "Hot water reduction on alarm",
    ),
    (
        "externalInputs/additionalHeaterBlock/status",
        "external_input_auxiliary_heater_block",
        "External input: auxiliary heater block",
    ),
    (
        "externalInputs/appliancePowerLimit/status",
        "external_input_power_limit",
        "External input: power limit",
    ),
    (
        "externalInputs/coolingBlock/status",
        "external_input_cooling_block",
        "External input: cooling block",
    ),
    (
        "externalInputs/dhwBlock/status",
        "external_input_dhw_block",
        "External input: hot water block",
    ),
    (
        "externalInputs/heatingBlock/status",
        "external_input_heating_block",
        "External input: heating block",
    ),
    ("externalInputs/pv/status", "external_input_pv", "External input: photovoltaics"),
    (
        "highSourceTempStopCooling/status",
        "high_source_temperature_stop_cooling",
        "Cooling stop: source temperature too high",
    ),
    (
        "highSourceTempStopHeating/status",
        "high_source_temperature_stop_heating",
        "Heating stop: source temperature too high",
    ),
    (
        "lowSourceTempStopCooling/status",
        "low_source_temperature_stop_cooling",
        "Cooling stop: source temperature too low",
    ),
    (
        "lowSourceTempStopHeating/status",
        "low_source_temperature_stop_heating",
        "Heating stop: source temperature too low",
    ),
    ("maintenanceMode/status", "maintenance_mode", "Maintenance mode"),
    ("powerElecDesired/status", "power_elec_desired", "Electrical power target"),
    (
        "powerElecLimitation/status",
        "power_elec_limitation_status",
        "Electrical power limitation",
    ),
    ("powerGuard/status", "power_guard_status", "Power guard (status)"),
    (
        "userAdditionalHeaterBlock/status",
        "user_auxiliary_heater_block",
        "Auxiliary heater blocked by the user",
    ),
)


def _resources() -> dict[str, Resource]:
    flag = ResourceMetadata(resource_type="stringValue")
    return {
        MAINTENANCE: Resource(
            MAINTENANCE, value="false", has_value=True, metadata=flag
        ),
        LOCKING: Resource(LOCKING, value="true", has_value=True, metadata=flag),
        FIRST_MAINTENANCE: Resource(
            FIRST_MAINTENANCE,
            value=0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue"),
        ),
    }


@pytest.mark.parametrize(
    ("path", "english", "german"),
    [
        (MAINTENANCE, "Maintenance request", "Wartungsanforderung"),
        (FIRST_MAINTENANCE, "First maintenance request", "Erste Wartungsanforderung"),
        (LOCKING, "Locking fault", "Verriegelnde Störung"),
    ],
)
def test_the_maintenance_readings_have_curated_names(
    path: str, english: str, german: str
) -> None:
    assert resource_name(path, language="en") == english
    assert resource_name(path, language="de") == german


def test_the_maintenance_readings_are_enabled_and_show_on_or_off() -> None:
    descriptions = {
        item.resource_path: item for item in build_sensor_descriptions(_resources())
    }
    assert set(descriptions) == {MAINTENANCE, FIRST_MAINTENANCE, LOCKING}
    for description in descriptions.values():
        assert description.entity_registry_enabled_default, description.resource_path
    for path in (MAINTENANCE, LOCKING):
        flag = descriptions[path]
        assert flag.value_kind == "unknown_flag"
        assert flag.device_class is SensorDeviceClass.ENUM
        assert flag.options == ["on", "off"]
        assert flag.translation_key == "on_off_state"
    assert descriptions[FIRST_MAINTENANCE].value_kind == "value"


def test_a_room_controller_keeps_its_own_maintenance_entities() -> None:
    """The generic readings of a room controller stay disabled and as they
    were: its own entities show the maintenance and the locking fault."""
    descriptions = {
        item.resource_path: item
        for item in build_sensor_descriptions(_resources(), rrc_plant=True)
    }
    for description in descriptions.values():
        assert not description.entity_registry_enabled_default
        assert description.value_kind != "unknown_flag"


@pytest.mark.parametrize(("path", "key", "english"), STATES)
def test_a_power_constraint_state_is_defined(path: str, key: str, english: str) -> None:
    definition = definition_for(f"{ROOT}/{path}")
    assert definition is not None
    assert definition.key == key
    assert definition.kind == STATE
    assert definition.enabled is False
    assert definition.translation_key == "pv_contact_state"
    assert definition.options == ("active", "inactive")
    assert definition.names[1] == english


def test_every_power_constraint_state_has_a_definition() -> None:
    """Every status path below /system/powerConstraints the controller
    documents is curated now (the silent mode and the utility block were
    before); the keys are unique."""
    from custom_components.bosch_buderus_heating.local_api.catalog import (
        request_for_path,
    )

    paths = [f"{ROOT}/{path}" for path, _, _ in STATES]
    assert all(request_for_path(path) is not None for path in paths)
    assert all(definition_for(path) is not None for path in paths)
    keys = [definition.key for definition in CATALOG]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize(
    ("value", "state"), [("active", "active"), ("inactive", "inactive")]
)
async def test_a_power_constraint_state_shows_active_or_inactive(
    hass: HomeAssistant, value: str, state: str
) -> None:
    readings = [
        text(f"{ROOT}/{path}", value, ["active", "inactive"]) for path, _, _ in STATES
    ]
    coordinator = coordinator_with(hass, readings)
    entities = by_path(track(coordinator))
    for path, _, _ in STATES:
        entity = entities[f"{ROOT}/{path}"]
        assert not entity.entity_registry_enabled_default
        assert entity.device_class is SensorDeviceClass.ENUM
        assert entity.translation_key == "pv_contact_state"
        assert entity.native_value == state
    await coordinator.async_shutdown()
