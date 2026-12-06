"""P17.3: a WDDW2 electric water heater can be operated like in the app.

Only on a gateway whose reported device type is wddw2; every new control
appears where the device reports the path as writable with matching values or
limits, is created disabled and is read fresh, sent once and read back.
Expected, untested on a real device. Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util.unit_conversion import TemperatureConverter
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating.discovery_containers import (
    _KNOWN_CHILDREN,
)
from custom_components.bosch_buderus_heating.family_controls import (
    owns,
    select_spec,
    switch_spec,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.wddw2_controls import (
    WDDW2_APPLIANCE_POWER_POLICY,
    WDDW2_BOOST_POLICY,
    WDDW2_MANUAL_SETPOINT_POLICY,
    WDDW2_OPERATION_MODE_POLICY,
    WDDW2_RECIRCULATION_POLICY,
    WDDW2_RECIRCULATION_READ_BACK,
    WDDW2_SAFETY_TEMPERATURE_POLICY,
    WDDW2_SYSTEM_OF_UNITS_POLICY,
)
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import (
    DHW_OPERATION_MODE_POLICY,
    WriteRefused,
    assess_control,
)
from tests.helpers.write_contract import (
    DEVIATING,
    ContractGateway,
    contract_coordinator,
)

ROOT = "/dhwCircuits/dhw1"
MODE = ROOT + "/operationMode"
SETPOINT = ROOT + "/manualsetpoint"
CHARGE = ROOT + "/charge"
POWER = "/system/appliance/enabled"
RECIRCULATION = ROOT + "/recirculation/enabled"
SAFETY = ROOT + "/safetyTemperature"
UNITS = "/system/systemOfUnits"
WDDW2 = ControlContext(family="wddw2")
OTHERS = [None, ControlContext(), ControlContext(family="icom", icom=True)]


def text(path, value, options=(), *, writable=True):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=writable, allowed_values=options
        ),
    )


def number(path, value, *, minimum=30.0, maximum=75.0, step=None, writable=True):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=minimum,
            maximum=maximum,
            step_size=step,
            writable=writable,
        ),
    )


def mode(value="eco", options=("eco", "manual", "smart", "scheduling")):
    return text(MODE, value, options)


def plant(**changes):
    items = {
        MODE: mode(),
        SETPOINT: number(SETPOINT, 50.0, step=0.5),
        CHARGE: text(CHARGE, "stop", ("stop", "boost1", "boost2")),
        POWER: text(POWER, "on", ("on", "off")),
        RECIRCULATION: text(RECIRCULATION, "off", ("on", "off")),
        SAFETY: text(SAFETY, "on", ("on", "off")),
        UNITS: text(UNITS, "metric", ("metric", "imperial")),
        ROOT + "/actualTemp": number(ROOT + "/actualTemp", 47.0, writable=False),
    }
    items.update(changes)
    return {path: item for path, item in items.items() if item is not None}


def by_path(descriptions):
    return {item.resource_path: item for item in descriptions}


def test_the_policies_belong_to_the_family():
    for policy in (
        WDDW2_OPERATION_MODE_POLICY,
        WDDW2_MANUAL_SETPOINT_POLICY,
        WDDW2_BOOST_POLICY,
        WDDW2_APPLIANCE_POWER_POLICY,
        WDDW2_RECIRCULATION_POLICY,
        WDDW2_SAFETY_TEMPERATURE_POLICY,
        WDDW2_SYSTEM_OF_UNITS_POLICY,
    ):
        assert owns(policy)
        # X67: mode, setpoint, boost and recirculation are enabled.
        assert policy.enabled_by_default is (
            policy
            in (
                WDDW2_OPERATION_MODE_POLICY,
                WDDW2_MANUAL_SETPOINT_POLICY,
                WDDW2_BOOST_POLICY,
                WDDW2_RECIRCULATION_POLICY,
            )
        )


def test_the_selections():
    selects = by_path(build_select_descriptions(plant(), WDDW2))
    operation = selects[MODE]
    assert operation.write_policy is WDDW2_OPERATION_MODE_POLICY
    assert operation.translation_key == "wddw2_operation_mode"
    assert operation.options == ["eco", "manual", "smart", "scheduling"]
    assert operation.entity_registry_enabled_default is True
    boost = selects[CHARGE]
    assert boost.write_policy is WDDW2_BOOST_POLICY
    assert boost.translation_key == "wddw2_boost"
    assert set(boost.options) == {"stop", "boost1", "boost2"}
    assert boost.entity_registry_enabled_default is True
    units = selects[UNITS]
    assert units.translation_key == "wddw2_system_of_units"
    assert units.entity_category is EntityCategory.CONFIG
    assert units.entity_registry_enabled_default is False
    assert select_spec(WDDW2_SYSTEM_OF_UNITS_POLICY).config


def test_unknown_modes_are_never_offered():
    selects = by_path(
        build_select_descriptions(
            plant(**{MODE: mode("eco", ("eco", "manual", "vacation"))}), WDDW2
        )
    )
    assert selects[MODE].options == ["eco", "manual"]
    assert assess_control(mode("eco", ("vacation", "holiday")), WDDW2).policy is (
        WDDW2_OPERATION_MODE_POLICY
    )
    assert not assess_control(mode("eco", ("vacation", "holiday")), WDDW2).eligible


@pytest.mark.parametrize(
    "resource",
    [
        text(CHARGE, "stop", ("stop",)),
        text(CHARGE, "boost9", ("stop", "boost1")),
        text(CHARGE, "stop", ("stop", "boost1"), writable=False),
    ],
    ids=["one_value", "current_not_listed", "read_only"],
)
def test_no_boost_without_two_values_and_the_current_one(resource):
    assert CHARGE not in by_path(build_select_descriptions({CHARGE: resource}, WDDW2))


def test_start_and_stop_keep_the_extra_hot_water_switch():
    resources = {CHARGE: text(CHARGE, "stop", ("start", "stop"))}
    assert CHARGE not in by_path(build_select_descriptions(resources, WDDW2))
    (switch,) = build_switch_descriptions(resources, WDDW2)
    assert switch.translation_key == "extra_hot_water"


def test_the_number():
    numbers = by_path(build_number_descriptions(plant(), WDDW2))
    setpoint = numbers[SETPOINT]
    assert setpoint.write_policy is WDDW2_MANUAL_SETPOINT_POLICY
    assert setpoint.translation_key == "wddw2_manual_setpoint"
    assert (setpoint.native_min_value, setpoint.native_max_value) == (30.0, 75.0)
    assert setpoint.native_step == 0.5
    assert setpoint.entity_registry_enabled_default is True
    other = "/dhwCircuits/dhw1/manualSetpoint"
    numbers = by_path(build_number_descriptions({other: number(other, 45.0)}, WDDW2))
    assert numbers[other].native_step == 1.0


def test_the_switches():
    switches = by_path(build_switch_descriptions(plant(), WDDW2))
    assert switches[POWER].translation_key == "wddw2_appliance_power"
    assert switches[POWER].entity_category is EntityCategory.CONFIG
    assert switches[RECIRCULATION].translation_key == "wddw2_recirculation"
    assert switches[RECIRCULATION].entity_category is None
    assert switches[SAFETY].translation_key == "wddw2_safety_temperature"
    assert switches[SAFETY].entity_category is EntityCategory.CONFIG
    for path in (POWER, RECIRCULATION, SAFETY):
        assert switches[path].entity_registry_enabled_default is (path == RECIRCULATION)
        assert switch_spec(switches[path].write_policy) is not None


@pytest.mark.parametrize("path", [POWER, RECIRCULATION, SAFETY])
@pytest.mark.parametrize(
    "options", [("on",), ("on", "off", "auto"), ("true", "false")], ids=str
)
def test_no_switch_without_exactly_on_and_off(path, options):
    resources = {path: text(path, options[0], options)}
    assert path not in by_path(build_switch_descriptions(resources, WDDW2))


@pytest.mark.parametrize("context", OTHERS)
def test_other_gateways_are_unchanged(context):
    resources = plant(**{MODE: mode("eco", ("Off", "eco", "high"))})
    assert assess_control(resources[MODE], context).policy is DHW_OPERATION_MODE_POLICY
    for path in (SETPOINT, POWER, RECIRCULATION, SAFETY, UNITS):
        assert not owns(assess_control(resources[path], context).policy)
    switches = by_path(build_switch_descriptions(resources, context))
    assert POWER not in switches and SAFETY not in switches
    assert UNITS not in by_path(build_select_descriptions(resources, context))


# --- writes over the real coordinator ------------------------------------------


async def test_a_mode_is_sent_once_and_read_back(hass):
    gateway = ContractGateway(*plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    await coordinator.async_write_control(MODE, "manual", WDDW2_OPERATION_MODE_POLICY)
    assert gateway.write_count("PUT", MODE) == 1
    assert gateway.sent[0].value == "manual"


async def test_a_refused_change_is_not_sent_again(hass):
    gateway = ContractGateway(*plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    gateway.fail_next_write(409)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(
            UNITS, "imperial", WDDW2_SYSTEM_OF_UNITS_POLICY
        )
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


async def test_recirculation_waits_longer_for_its_read_back(hass):
    gateway = ContractGateway(*plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    gateway.read_back(DEVIATING)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            RECIRCULATION, "on", WDDW2_RECIRCULATION_POLICY
        )
    assert gateway.write_count() == 1
    assert tuple(gateway.sleeps) == WDDW2_RECIRCULATION_READ_BACK


async def test_a_value_outside_the_limits_is_not_sent(hass):
    gateway = ContractGateway(*plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            SETPOINT, 80.0, WDDW2_MANUAL_SETPOINT_POLICY
        )
    await coordinator.async_write_control(SETPOINT, 55.5, WDDW2_MANUAL_SETPOINT_POLICY)
    assert [item.value for item in gateway.sent] == [55.5]


async def test_another_gateway_cannot_write_them(hass):
    gateway = ContractGateway(*plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    for path, value, policy in (
        (POWER, "off", WDDW2_APPLIANCE_POWER_POLICY),
        (UNITS, "imperial", WDDW2_SYSTEM_OF_UNITS_POLICY),
    ):
        with pytest.raises(WriteValidationError):
            await coordinator.async_write_control(path, value, policy)
    assert gateway.write_count() == 0


# --- the water heater -------------------------------------------------------------


def heater(hass, device_type="wddw2", **changes):
    gateway = ContractGateway(*plant(**changes).values())
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = PointTWaterHeater(coordinator, ROOT)
    entity.hass = hass
    return entity, gateway


@pytest.mark.parametrize(
    ("code", "operation"),
    [
        ("eco", "wddw2_eco"),
        ("manual", "wddw2_manual"),
        ("smart", "wddw2_smart"),
        ("scheduling", "wddw2_scheduling"),
    ],
)
async def test_the_water_heater_names_each_mode(hass, code, operation):
    entity, _ = heater(hass, **{MODE: mode(code)})
    assert entity.current_operation == operation
    assert entity.operation_list == [
        "wddw2_eco",
        "wddw2_manual",
        "wddw2_smart",
        "wddw2_scheduling",
    ]


async def test_eco_is_never_eco_plus_on_a_wddw2(hass):
    entity, _ = heater(hass)
    assert entity.current_operation == "wddw2_eco"
    other, _ = heater(hass, device_type="K40", **{MODE: mode("eco", ("Off", "eco"))})
    assert other.current_operation == "eco"


async def test_the_water_heater_writes_a_mode_once(hass):
    entity, gateway = heater(hass)
    await entity.async_set_operation_mode("wddw2_smart")
    assert [(item.path, item.value) for item in gateway.sent] == [(MODE, "smart")]
    with pytest.raises(ServiceValidationError):
        await entity.async_set_operation_mode("eco")


async def test_the_target_temperature_in_the_manual_mode(hass):
    entity, gateway = heater(hass, **{MODE: mode("manual")})
    assert entity.native_target_temperature == 50.0
    assert (entity.min_temp, entity.max_temp) == (30.0, 75.0)
    await entity.async_set_temperature(temperature=52.0)
    assert [(item.path, item.value) for item in gateway.sent] == [(SETPOINT, 52.0)]


@pytest.mark.parametrize(
    ("minimum", "step", "fahrenheit", "written"),
    [
        # The advertised step counts from the minimum: 125 °F is 51.67 °C.
        (30.25, 0.5, 125, 51.75),
        (30.0, 0.5, 125, 51.5),
        # Without an advertised step: whole degrees from the minimum.
        (30.0, None, 125, 52.0),
    ],
)
async def test_a_fahrenheit_target_takes_the_nearest_step_of_the_device(
    hass, minimum, step, fahrenheit, written
):
    hass.config.units = US_CUSTOMARY_SYSTEM
    entity, gateway = heater(
        hass,
        **{
            MODE: mode("manual"),
            SETPOINT: number(SETPOINT, 50.25, minimum=minimum, step=step),
        },
    )
    celsius = TemperatureConverter.convert(
        fahrenheit, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.CELSIUS
    )
    await entity.async_set_temperature(temperature=celsius)
    assert [(item.path, item.value) for item in gateway.sent] == [(SETPOINT, written)]


@pytest.mark.parametrize(
    ("step", "shown", "fahrenheit"),
    [(0.5, 0.5, 0.9), (2.0, 2.0, 3.6), (None, 1.0, 1.8)],
)
async def test_the_water_heater_offers_the_step_of_the_device(
    hass, step, shown, fahrenheit
):
    """The temperature control offers the step the device reports (whole
    degrees without one), the one a change is sent in."""
    entity, gateway = heater(
        hass, **{MODE: mode("manual"), SETPOINT: number(SETPOINT, 50.0, step=step)}
    )
    assert entity.target_temperature_step == shown
    assert entity._live_capabilities()["target_temp_step"] == shown
    # One step up from the current target is accepted and sent once.
    await entity.async_set_temperature(temperature=50.0 + shown)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (SETPOINT, 50.0 + shown)
    ]
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert entity._live_capabilities()["target_temp_step"] == fahrenheit


async def test_no_target_temperature_outside_the_manual_mode(hass):
    entity, gateway = heater(hass)
    assert entity.target_temperature_step is None
    with pytest.raises(ServiceValidationError):
        await entity.async_set_temperature(temperature=52.0)
    assert gateway.write_count() == 0


# --- U-40: a unit switch keeps the statistics ------------------------------------


def test_a_unit_switch_keeps_the_statistics_of_a_temperature():
    # The device reports its temperatures in the chosen unit; the sensor keeps
    # its identity, device class and state class, and Home Assistant converts
    # the reading into the unit of the statistics (no new series).
    path = ROOT + "/inletTemperature"
    celsius = number(path, 20.0, writable=False)
    fahrenheit = replace(
        celsius, value=68.0, metadata=replace(celsius.metadata, unit="F")
    )
    (before,) = build_sensor_descriptions({path: celsius})
    (after,) = build_sensor_descriptions({path: fahrenheit})
    assert before.key == after.key
    assert before.device_class is after.device_class is SensorDeviceClass.TEMPERATURE
    assert before.state_class == after.state_class
    assert (before.native_unit_of_measurement, after.native_unit_of_measurement) == (
        "°C",
        "°F",
    )


# --- P17.3 addendum: modes and level temperatures that are shown only ----------------


def shown_only_mode(value):
    # As a Tronic TR4001 reports it: not writable, without a list of values.
    return Resource(
        MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=False),
    )


@pytest.mark.parametrize(
    ("code", "operation"), [("bath", "wddw2_bath"), ("manual", "wddw2_manual")]
)
async def test_a_read_only_mode_is_shown_without_a_change(hass, code, operation):
    entity, gateway = heater(hass, **{MODE: shown_only_mode(code)})
    assert entity.available
    assert entity.current_operation == operation
    assert entity.operation_list == []
    with pytest.raises(ServiceValidationError):
        await entity.async_set_operation_mode("wddw2_eco")
    assert gateway.write_count() == 0
    assert MODE not in by_path(
        build_select_descriptions({MODE: shown_only_mode(code)}, WDDW2)
    )


async def test_bath_is_offered_where_the_device_lists_it(hass):
    # P92: bath is a use of a Tronic control panel (test_wddw2_presets).
    listed = mode("manual", ("manual", "bath", "eco"))
    entity, _ = heater(hass, **{MODE: listed})
    assert "wddw2_bath" in entity.operation_list
    (select,) = [
        item
        for item in build_select_descriptions({MODE: listed}, WDDW2)
        if item.resource_path == MODE
    ]
    assert select.options == ["eco", "manual", "bath"]
    assert assess_control(mode("bath", ("bath",)), WDDW2).eligible


@pytest.mark.parametrize("name", ["manual", "bath"])
def test_the_level_temperatures_are_readings_only(name):
    path = f"{ROOT}/temperatureLevels/{name}"
    reading = number(path, 57.0, writable=False)
    assert [item.resource_path for item in build_sensor_descriptions({path: reading})]
    writable = number(path, 57.0)
    for context in (WDDW2, None):
        assert not by_path(build_number_descriptions({path: writable}, context))
    assert f"/temperatureLevels/{name}" in _KNOWN_CHILDREN["dhwCircuits"]
