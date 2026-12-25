"""Phase 9 cards on the gateway cloud: F-05, S-16, S-42, S-43, L-33, L-34
and L-39. Every value is synthetic; expected, untested on a real device."""

from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating import water_softener
from custom_components.bosch_buderus_heating.binary_sensor import (
    build_binary_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.button import (
    BoschBuderusRegenerationButton,
    build_button_descriptions,
)
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.family_controls import owns, policy_for
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.operation_setpoints import (
    is_operation_setpoints,
    setpoints,
    whole_degrees,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.water_softener import (
    SOFTENER_PLAN_BOUNDS,
)
from custom_components.bosch_buderus_heating.water_softener_capacity import (
    MODEL_PATH,
    SoftenerCapacitySensor,
    capacity,
    track_capacity_sensor,
)
from custom_components.bosch_buderus_heating.wddw2_controls import (
    WDDW2_BOOST_POLICY,
    WDDW2_OPERATION_MODE_POLICY,
    WDDW2_RECIRCULATION_POLICY,
    WDDW2_RECIRCULATION_READ_BACK,
    WDDW2_RECIRCULATION_START_POLICY,
    recirculation_start,
    recirculation_switch,
)
from custom_components.bosch_buderus_heating.write_follow_up import after_write_paths
from custom_components.bosch_buderus_heating.writes import WriteRefused, assess_control
from tests.helpers.write_contract import (
    DEVIATING,
    ContractGateway,
    contract_coordinator,
)
from tests.test_water_softener import coordinator_for, reading
from tests.test_wddw2_controls import (
    CHARGE,
    MODE,
    OTHERS,
    RECIRCULATION,
    ROOT,
    WDDW2,
    by_path,
    plant,
    text,
)

SETPOINTS = ROOT + "/operationSetpoints"
PLAN = "/swCircuits/sw1/regeneration/singleRegAppoint"


# ------------------------------------------------------------ F-05


def setpoint_resource(values):
    return parse_resource(
        {"id": SETPOINTS, "type": "stringMap", "writeable": 0, "values": values}
    )


def test_the_path():
    assert is_operation_setpoints(SETPOINTS)
    assert is_operation_setpoints("/dhwCircuits/dhwA/operationSetpoints")
    assert not is_operation_setpoints(SETPOINTS + "/bath")
    assert not is_operation_setpoints("/heatingCircuits/hc1/operationSetpoints")


@pytest.mark.parametrize(
    "value,expected",
    [
        ("43", 43),
        (" 43.0 ", 43),
        (43, 43),
        (43.0, 43),
        (43.5, None),
        ("43.5", None),
        ("hot", None),
        ("nan", None),
        (True, None),
        (None, None),
    ],
)
def test_whole_degrees(value, expected):
    assert whole_degrees(value) == expected


def test_both_shapes_give_the_same_uses():
    as_object = setpoint_resource({"bath": "43", "shower": "39", "eco": "x"})
    as_list = setpoint_resource(
        [
            {"key": "bath", "value": "43", "validFrom": "2026-01-01"},
            {"key": "shower", "value": 39},
            {"key": "eco", "value": "x"},
            {"key": "bath", "value": "60"},
            {"key": "bad key!", "value": "40"},
            {"key": 5, "value": "40"},
            "not an entry",
        ]
    )
    expected = {"bath": 43, "shower": 39, "eco": None}
    assert setpoints(as_object) == expected
    assert setpoints(as_list) == expected


@pytest.mark.parametrize(
    "values",
    [
        {"bath": "43", "shower": "39"},
        [{"key": "bath", "value": "43"}, {"key": "shower", "value": "39"}],
    ],
    ids=["object", "list"],
)
def test_one_disabled_temperature_sensor_per_use(hass, values):
    resource = setpoint_resource(values)
    coordinator = coordinator_for(hass, {SETPOINTS: resource}, gateway="wddw2-gw")
    descriptions = [
        item
        for item in build_sensor_descriptions({SETPOINTS: resource})
        if item.resource_path == SETPOINTS
    ]
    assert sorted(item.value_key for item in descriptions) == ["bath", "shower"]
    sensors = {
        item.value_key: BoschBuderusSensor(coordinator, item) for item in descriptions
    }
    bath = sensors["bath"]
    assert bath.native_value == 43
    assert bath.native_unit_of_measurement == "°C"
    assert bath.device_class == "temperature"
    assert bath.unique_id == "wddw2-gw:dhwCircuits:dhw1:operationSetpoints:bath"
    assert not bath.entity_registry_enabled_default
    # Never a binary sensor or a control.
    assert not build_binary_sensor_descriptions({SETPOINTS: resource})
    assert not build_number_descriptions({SETPOINTS: resource})


def test_a_use_that_is_no_whole_number_is_unknown(hass):
    resource = setpoint_resource([{"key": "bath", "value": "warm"}])
    coordinator = coordinator_for(hass, {SETPOINTS: resource}, gateway="wddw2-gw")
    (description,) = [
        item
        for item in build_sensor_descriptions({SETPOINTS: resource})
        if item.resource_path == SETPOINTS
    ]
    assert BoschBuderusSensor(coordinator, description).native_value is None


# ------------------------------------------------------------ S-16


def test_the_switch_or_the_start_button_by_the_listed_values():
    exact = text(RECIRCULATION, "off", ("on", "off"))
    assert recirculation_switch(exact) and not recirculation_start(exact)
    for options in ((), ("on",), ("on", "off", "auto"), ("off", "on", "pause")):
        resource = text(RECIRCULATION, "off", options)
        assert recirculation_start(resource), options
        assert not recirculation_switch(resource)
    for options in (("off",), ("true", "false"), ("pause", "off")):
        resource = text(RECIRCULATION, "off", options)
        assert not recirculation_start(resource), options
    assert policy_for(exact, WDDW2) is WDDW2_RECIRCULATION_POLICY
    start = text(RECIRCULATION, "off")
    assert policy_for(start, WDDW2) is WDDW2_RECIRCULATION_START_POLICY
    assert owns(WDDW2_RECIRCULATION_START_POLICY)


@pytest.mark.parametrize("options", [(), ("on",), ("on", "auto")])
def test_a_start_button_and_no_switch(options):
    resources = plant(**{RECIRCULATION: text(RECIRCULATION, "off", options)})
    assert RECIRCULATION not in by_path(build_switch_descriptions(resources, WDDW2))
    (button,) = [
        item
        for item in build_button_descriptions(resources, WDDW2)
        if item.key == RECIRCULATION
    ]
    assert button.translation_key == "wddw2_recirculation_start"
    assert button.entity_registry_enabled_default
    assert button.write_policy is WDDW2_RECIRCULATION_START_POLICY


def test_no_button_where_on_and_off_are_listed_or_on_is_left_out():
    for options in (("on", "off"), ("true", "false")):
        resources = plant(**{RECIRCULATION: text(RECIRCULATION, "off", options)})
        assert RECIRCULATION not in {
            item.key for item in build_button_descriptions(resources, WDDW2)
        }
    # A read-only recirculation is no button either.
    resources = plant(
        **{RECIRCULATION: text(RECIRCULATION, "off", ("on",), writable=False)}
    )
    assert RECIRCULATION not in {
        item.key for item in build_button_descriptions(resources, WDDW2)
    }


@pytest.mark.parametrize("context", OTHERS)
def test_other_gateways_get_no_start_button(context):
    resources = plant(**{RECIRCULATION: text(RECIRCULATION, "off", ("on",))})
    assert RECIRCULATION not in {
        item.key for item in build_button_descriptions(resources, context)
    }


def start_plant(value="off", options=("on",)):
    return plant(**{RECIRCULATION: text(RECIRCULATION, value, options)})


def start_button(hass, gateway, coordinator):
    (description,) = [
        item
        for item in build_button_descriptions(coordinator.resources, WDDW2)
        if item.key == RECIRCULATION
    ]
    button = BoschBuderusRegenerationButton(coordinator, description)
    button.hass = hass
    return button


@pytest.mark.parametrize("value", ["off", "on", "running"])
async def test_the_button_sends_on_once_whatever_is_shown(hass, value):
    gateway = ContractGateway(*start_plant(value).values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    button = start_button(hass, gateway, coordinator)
    assert button.available
    assert button.unique_id.endswith(":dhwCircuits:dhw1:recirculation:enabled:start")
    hass.config.language = "de"
    assert start_button(hass, gateway, coordinator).name.endswith("Zirkulation starten")
    await button.async_press()
    assert gateway.write_count("PUT", RECIRCULATION) == 1
    assert [item.value for item in gateway.sent] == ["on"]


async def test_an_unconfirmed_start_is_not_sent_again(hass):
    gateway = ContractGateway(*start_plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    gateway.read_back(DEVIATING)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(
            RECIRCULATION, "on", WDDW2_RECIRCULATION_START_POLICY
        )
    assert gateway.write_count() == 1
    assert tuple(gateway.sleeps) == WDDW2_RECIRCULATION_READ_BACK


async def test_the_button_is_unavailable_on_stale_or_other_gateways(hass):
    gateway = ContractGateway(*start_plant().values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    button = start_button(hass, gateway, coordinator)
    snapshot = coordinator.data[RECIRCULATION]
    coordinator.data[RECIRCULATION] = replace(snapshot, freshness=Freshness.STALE)
    assert not button.available
    coordinator.data[RECIRCULATION] = snapshot
    other = contract_coordinator(hass, gateway, device_type="K40")
    assert not BoschBuderusRegenerationButton(
        other, button.entity_description
    ).available
    with pytest.raises(HomeAssistantError):
        await BoschBuderusRegenerationButton(
            other, button.entity_description
        ).async_press()
    assert gateway.write_count() == 0


# ------------------------------------------------------------ S-42


def plan_payload(unit=None, **fields):
    payload = {"id": PLAN, "type": "floatValue", "writeable": 1, "value": 3, **fields}
    if unit is not None:
        payload["unitOfMeasure"] = unit
    return payload


@pytest.mark.parametrize("unit", [None, "", "d", "days", "none"])
def test_the_planned_regeneration_gets_the_app_limits(unit):
    """The reading keeps what the softener reports; the control offers the
    app's limits."""
    resource = parse_resource(plan_payload(unit))
    assert (resource.metadata.minimum, resource.metadata.maximum) == (None, None)
    assessment = assess_control(resource)
    assert assessment.eligible
    assert (assessment.minimum, assessment.maximum) == SOFTENER_PLAN_BOUNDS


@pytest.mark.parametrize(
    "payload,expected",
    [
        (plan_payload(unit="d", minValue=0, maxValue=30), (0, 30)),
        (plan_payload(unit="d", minValue=2), (2, 15)),
        (plan_payload(unit="d", maxValue=9), (1, 9)),
    ],
)
def test_only_missing_limits_of_the_plan_are_filled(payload, expected):
    resource = parse_resource(payload)
    reported = (payload.get("minValue"), payload.get("maxValue"))
    assert (resource.metadata.minimum, resource.metadata.maximum) == reported
    assessment = assess_control(resource)
    assert (assessment.minimum, assessment.maximum) == expected


@pytest.mark.parametrize(
    "payload",
    [
        plan_payload(unit="h"),
        plan_payload(unit="Days"),
        {**plan_payload(unit="d"), "id": "/swCircuits/sw1/regeneration/other"},
    ],
    ids=["hours", "other spelling", "other path"],
)
def test_no_plan_limits_for_another_unit_or_path(payload):
    resource = parse_resource(payload)
    assert (resource.metadata.minimum, resource.metadata.maximum) == (None, None)
    assert not assess_control(resource).eligible
    assert not [
        item
        for item in build_number_descriptions({resource.path: resource})
        if item.resource_path == resource.path
    ]


def test_a_plan_write_is_checked_against_the_app_limits():
    from custom_components.bosch_buderus_heating.pointt import WriteValidationError
    from custom_components.bosch_buderus_heating.writes import validate_control_value

    resource = parse_resource(plan_payload(unit="d"))
    for value in (1, 15):
        validate_control_value(resource, value)
    for value in (0, 16):
        with pytest.raises(WriteValidationError):
            validate_control_value(resource, value)


def test_the_diagnostics_show_the_reported_limits_of_the_plan():
    """S-42: the diagnostics keep the softener's own metadata (no limits),
    while the control stays offered."""
    from custom_components.bosch_buderus_heating.diagnostics import (
        _capability_diagnostics,
    )

    resource = parse_resource(plan_payload(unit="d"))
    report = _capability_diagnostics(resource, None, {}, 0)
    assert report["has_minimum"] is False and report["has_maximum"] is False
    control = report["control"]
    assert control["eligible"] is True
    assert control["minimum"] is None and control["maximum"] is None


def test_the_planned_regeneration_becomes_a_number(hass):
    resource = parse_resource(plan_payload(unit="d"))
    coordinator = coordinator_for(hass, {PLAN: resource})
    (description,) = [
        item
        for item in build_number_descriptions({PLAN: resource})
        if item.resource_path == PLAN
    ]
    number = BoschBuderusNumber(coordinator, description)
    assert (number.native_min_value, number.native_max_value) == (1, 15)
    assert number.native_value == 3


# ------------------------------------------------------------ S-43


@pytest.fixture
def fresh_log(monkeypatch):
    monkeypatch.setattr(water_softener, "_LOGGED", set())


def test_an_unknown_unit_is_shown_without_a_unit(hass, fresh_log):
    salt = reading("sensor/saltLevel", 55, "kWh")
    flow = reading("sensor/waterFlow", 4.5, "gal/h")
    resources = {salt.path: salt, flow.path: flow}
    coordinator = coordinator_for(hass, resources)
    sensors = {
        item.resource_path: BoschBuderusSensor(coordinator, item)
        for item in build_sensor_descriptions(resources)
    }
    for resource, value in ((salt, 55), (flow, 4.5)):
        sensor = sensors[resource.path]
        assert sensor.native_value == value
        assert sensor.native_unit_of_measurement is None
        assert sensor.device_class is None


def test_a_value_outside_the_range_is_logged_once(fresh_log, caplog):
    caplog.set_level(logging.INFO, logger=water_softener.__name__)
    salt = reading("sensor/saltLevel", 130, "%")
    assert water_softener.softener_value(salt) == 130
    assert water_softener.softener_value(replace(salt, value=140)) == 140
    lines = [r for r in caplog.records if "shown as sent" in r.getMessage()]
    assert len(lines) == 1
    assert "130" not in lines[0].getMessage()


# ------------------------------------------------------------ L-39


@pytest.mark.parametrize(
    "model,expected",
    [
        ("WE800i 18", 18),
        ("Logawater we800i-24", 24),
        ("8000iS 12 L", 12),
        ("4000S 9", 9),
        ("AquaClean 5000S", None),
        ("WE400", None),
        ("WE500 ١٢", None),
        ("K40", None),
        ("x" * 81 + "WE800i 18", None),
        (18, None),
        (None, None),
    ],
)
def test_capacity_from_the_model(model, expected):
    assert capacity(model) == expected


def model_reading(value):
    return Resource(
        MODEL_PATH,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def test_the_capacity_sensor(hass):
    model = model_reading("WE800i 18")
    salt = reading("sensor/saltLevel", 60, "%")
    resources = {MODEL_PATH: model, salt.path: salt}
    coordinator = coordinator_for(hass, resources)
    added = []
    entry = SimpleNamespace(async_on_unload=lambda item: None)
    track_capacity_sensor(entry, coordinator, added.extend)
    (sensor,) = added
    assert isinstance(sensor, SoftenerCapacitySensor)
    assert sensor.native_value == 18 and sensor.available
    assert sensor.native_unit_of_measurement == "L"
    assert sensor.unique_id == "softener:system:appliance:model:capacity"
    assert not sensor.entity_registry_enabled_default
    assert sensor.entity_category == "diagnostic"
    coordinator.async_update_listeners()
    assert len(added) == 1
    coordinator.data[MODEL_PATH] = replace(
        coordinator.data[MODEL_PATH], resource=model_reading("WE800i")
    )
    assert sensor.native_value is None and not sensor.available
    coordinator.data[MODEL_PATH] = replace(
        coordinator.data[MODEL_PATH], freshness=Freshness.STALE
    )
    assert sensor.native_value is None


def test_no_capacity_sensor_on_other_gateways(hass):
    from custom_components.bosch_buderus_heating.pointt import Gateway

    model = model_reading("Logatherm WLW176i")
    coordinator = coordinator_for(hass, {MODEL_PATH: model})
    coordinator.gateway = Gateway("heat-pump", model="K40")
    added = []
    track_capacity_sensor(
        SimpleNamespace(async_on_unload=lambda item: None), coordinator, added.extend
    )
    assert added == []


# ------------------------------------------------------------ L-33, L-34


def test_follow_up_paths():
    # L-15 adds the readings derived from every hot water change after these.
    assert after_write_paths(CHARGE)[0] == ROOT + "/tdMode"
    assert after_write_paths(MODE)[0] == ROOT + "/learningWeek"
    assert after_write_paths("/dhwCircuits/dhw12/charge")[0] == (
        "/dhwCircuits/dhw12/tdMode"
    )
    assert ROOT + "/tdMode" not in after_write_paths(ROOT + "/chargeDuration")
    assert after_write_paths("/dhwCircuits/dhwA/charge") == ()


@pytest.mark.parametrize(
    "path,value,policy,reading_path",
    [
        (CHARGE, "boost1", WDDW2_BOOST_POLICY, ROOT + "/tdMode"),
        (MODE, "manual", WDDW2_OPERATION_MODE_POLICY, ROOT + "/learningWeek"),
    ],
)
@pytest.mark.parametrize("discovered", [True, False])
async def test_the_follow_up_reads_only_discovered_paths(
    hass, path, value, policy, reading_path, discovered
):
    extra = (
        {reading_path: text(reading_path, "off", writable=False)} if discovered else {}
    )
    gateway = ContractGateway(*plant(**extra).values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    coordinator._follow_up_reads = Mock()
    await coordinator.async_write_control(path, value, policy)
    coordinator._follow_up_reads.assert_called_once_with(
        (reading_path,) if discovered else ()
    )
    assert gateway.write_count() == 1


async def test_a_refused_boost_reads_nothing_again(hass):
    extra = {ROOT + "/tdMode": text(ROOT + "/tdMode", "off", writable=False)}
    gateway = ContractGateway(*plant(**extra).values())
    coordinator = contract_coordinator(hass, gateway, device_type="wddw2")
    coordinator._follow_up_reads = Mock()
    gateway.fail_next_write(409)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(CHARGE, "boost1", WDDW2_BOOST_POLICY)
    coordinator._follow_up_reads.assert_not_called()


def test_the_generic_boost_also_reads_the_disinfection_mode():
    resource = text(CHARGE, "stop", ("start", "stop"))
    assert assess_control(resource, None).eligible
    assert after_write_paths(resource.path)[0] == ROOT + "/tdMode"
