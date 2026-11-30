"""P17.2: iCom systems on an EMS1 or CAN bus use their own controls.

The bus the gateway reports (/system/bus) chooses the paths and codes; EMS2
systems and other gateways are unchanged. Every control appears only where
the gateway reports the path as writable with matching values or limits, is
created disabled and is read fresh, sent once and read back on the iCom
schedule. Expected, untested on a real installation. Every value is
synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import (
    DHW_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    WriteRefused,
    assess_control,
)
from tests.helpers.write_contract import (
    CONFIRMED,
    ContractGateway,
    contract_coordinator,
)

HC_MODE = "/heatingCircuits/hc1/operationMode"
DHW_MODE = "/dhwCircuits/dhw1/operationMode"
ACTIVATED = "/dhwCircuits/dhw1/activatedTemperatureLevel"
EXTRA = "/dhwCircuits/dhw1/extraDhw/time"
EMS1 = ControlContext(icom=True, family="icom", bus="EMS1_0")
CAN = ControlContext(icom=True, family="icom", bus="CAN")
UNCHANGED = [
    None,
    ControlContext(icom=True, family="icom"),
    ControlContext(icom=True, family="icom", bus="EMS2_0"),
    ControlContext(icom=True, family="icom", bus="MODBUS"),
    ControlContext(bus="CAN"),
]


def text(path, value, options, *, writable=True):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=writable, allowed_values=options
        ),
    )


def number(path, value, *, minimum=10.0, maximum=30.0, step=None, unit="C"):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            minimum=minimum,
            maximum=maximum,
            step_size=step,
            writable=True,
        ),
    )


def level(name, value=20.0, **kwargs):
    return number(f"/heatingCircuits/hc1/temperatureLevels/{name}", value, **kwargs)


def bus(value):
    return Resource(
        "/system/bus",
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


CAN_CODES = ("Always_Off", "Always_On", "Automatic")


def by_path(descriptions):
    return {item.resource_path: item for item in descriptions}


# --- the heating circuit ----------------------------------------------------------


def test_ems1_modes():
    resource = text(
        HC_MODE, "auto", ("night", "day", "auto", "heating_off", "permanentlyFrost")
    )
    assessment = assess_control(resource, EMS1)
    assert assessment.policy is legacy.EMS1_HC_MODE_POLICY
    assert assessment.eligible
    # heating_off is shown by the reading, never offered.
    assert assessment.options == ("night", "day", "auto", "permanentlyFrost")
    (select,) = build_select_descriptions({HC_MODE: resource}, EMS1)
    assert select.translation_key == "legacy_bus_hc_operation_mode"
    assert select.options == ["night", "day", "auto", "permanently_frost"]
    # X67: enabled by default.
    assert select.entity_registry_enabled_default is True


def test_can_modes():
    resource = text(HC_MODE, "normal", ("exception", "normal", "automatic", "x"))
    assessment = assess_control(resource, CAN)
    assert assessment.policy is legacy.CAN_HC_MODE_POLICY
    assert assessment.options == ("exception", "normal", "automatic")
    # The EMS1 codes are not CAN codes.
    assert not assess_control(text(HC_MODE, "day", ("day", "night")), CAN).eligible


@pytest.mark.parametrize("context", UNCHANGED)
def test_other_systems_keep_their_controls(context):
    resource = text(HC_MODE, "auto", ("off", "manual", "auto"))
    assert assess_control(resource, context).policy is (
        HEATING_CIRCUIT_OPERATION_MODE_POLICY
    )
    dhw = text(DHW_MODE, "Off", ("Off", "high"))
    assert assess_control(dhw, context).policy is DHW_OPERATION_MODE_POLICY
    levels = {item.path: item for item in (level("day"), level("normal"))}
    assert not build_number_descriptions(levels, context)


def test_the_levels_follow_the_bus():
    levels = {
        item.path: item
        for item in (level("day"), level("night"), level("normal"), level("exception"))
    }
    ems1 = by_path(build_number_descriptions(levels, EMS1))
    assert {path.rsplit("/", 1)[-1] for path in ems1} == {"day", "night"}
    day = ems1["/heatingCircuits/hc1/temperatureLevels/day"]
    assert day.translation_key == "legacy_bus_level_day"
    assert day.entity_registry_enabled_default is True
    can = by_path(build_number_descriptions(levels, CAN))
    assert {path.rsplit("/", 1)[-1] for path in can} == {"normal", "exception"}


def test_a_level_uses_the_reported_step():
    resource = level("normal", step=1.0)
    (description,) = build_number_descriptions({resource.path: resource}, CAN)
    assert description.native_step == 1.0
    (default,) = build_number_descriptions({resource.path: level("normal")}, CAN)
    assert default.native_step == 0.5


# --- hot water ----------------------------------------------------------------------


def test_hot_water_modes_and_levels():
    resources = {
        DHW_MODE: text(DHW_MODE, "Automatic", ("Always_Off", "Always_On", "Automatic")),
        ACTIVATED: text(ACTIVATED, "eco", ("eco", "comfort", "turbo")),
        "/dhwCircuits/dhw1/dhwSpLevels/comfort": number(
            "/dhwCircuits/dhw1/dhwSpLevels/comfort", 55.0, minimum=30.0, maximum=70.0
        ),
    }
    selects = by_path(build_select_descriptions(resources, CAN))
    assert selects[DHW_MODE].translation_key == "legacy_bus_dhw_operation_mode"
    assert selects[DHW_MODE].options == ["always_off", "always_on", "automatic"]
    assert selects[ACTIVATED].translation_key == "legacy_bus_activated_level"
    # Known levels the gateway lists only.
    assert selects[ACTIVATED].options == ["eco", "comfort"]
    numbers = by_path(build_number_descriptions(resources, CAN))
    assert numbers["/dhwCircuits/dhw1/dhwSpLevels/comfort"].translation_key == (
        "legacy_bus_dhw_level"
    )
    ems1 = by_path(
        build_select_descriptions(
            {DHW_MODE: text(DHW_MODE, "on", ("off", "on", "auto"))}, EMS1
        )
    )
    assert ems1[DHW_MODE].options == ["off", "on", "auto"]
    # No CAN levels on EMS1.
    assert not build_number_descriptions(resources, EMS1)


def hours(value=0.0, *, minimum=0.0, maximum=6.0, unit="hours"):
    return number(EXTRA, value, minimum=minimum, maximum=maximum, unit=unit)


def test_extra_hot_water_in_whole_hours():
    (description,) = build_number_descriptions({EXTRA: hours()}, CAN)
    assert description.translation_key == "legacy_bus_extra_dhw_hours"
    assert description.native_step == 1.0
    assert description.native_unit_of_measurement == "h"
    assert (description.native_min_value, description.native_max_value) == (0.0, 6.0)
    assert description.entity_registry_enabled_default is True
    # Whole hours also where the gateway reports a finer step.
    finer = number(EXTRA, 0.0, minimum=0.0, maximum=6.0, step=0.5, unit="hours")
    (whole,) = build_number_descriptions({EXTRA: finer}, CAN)
    assert whole.native_step == 1.0
    # Without a unit too (the app reads hours there).
    assert build_number_descriptions({EXTRA: hours(unit="")}, CAN)
    # Minutes are not hours.
    assert not build_number_descriptions({EXTRA: hours(unit="min")}, CAN)
    assert not build_number_descriptions({EXTRA: hours()}, EMS1)


# --- writes over the real coordinator --------------------------------------------


def coordinator_for(hass, *resources, value="CAN"):
    gateway = ContractGateway(*resources, bus(value))
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    return coordinator, gateway


async def test_a_mode_is_written_once_on_the_icom_schedule(hass):
    coordinator, gateway = coordinator_for(
        hass, text(HC_MODE, "normal", ("exception", "normal", "automatic"))
    )
    gateway.read_back(CONFIRMED)
    await coordinator.async_write_control(
        HC_MODE, "automatic", legacy.CAN_HC_MODE_POLICY
    )
    assert [(item.path, item.value) for item in gateway.sent] == [
        (HC_MODE, "automatic")
    ]
    assert set(gateway.sleeps) <= set(ICOM_READ_BACK_DELAYS)


async def test_heating_off_is_never_written(hass):
    coordinator, gateway = coordinator_for(
        hass, text(HC_MODE, "normal", ("heating_off", "normal", "automatic"))
    )
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            HC_MODE, "heating_off", legacy.CAN_HC_MODE_POLICY
        )
    assert gateway.write_count() == 0


async def test_extra_hot_water_is_sent_as_whole_hours(hass):
    coordinator, gateway = coordinator_for(hass, hours())
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(EXTRA, 1.5, legacy.CAN_EXTRA_DHW_POLICY)
    await coordinator.async_write_control(EXTRA, 2.0, legacy.CAN_EXTRA_DHW_POLICY)
    assert [item.value for item in gateway.sent] == [2]
    assert isinstance(gateway.sent[0].value, int)


async def test_zero_ends_extra_hot_water(hass):
    coordinator, gateway = coordinator_for(hass, hours(3.0))
    await coordinator.async_write_control(EXTRA, 0.0, legacy.CAN_EXTRA_DHW_POLICY)
    assert [item.value for item in gateway.sent] == [0]


async def test_a_refused_level_is_not_sent_again(hass):
    coordinator, gateway = coordinator_for(hass, level("normal"))
    gateway.fail_next_write(403)
    with pytest.raises(WriteRefused):
        await coordinator.async_write_control(
            "/heatingCircuits/hc1/temperatureLevels/normal",
            21.5,
            legacy.HC_LEVEL_POLICIES["normal"],
        )
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


async def test_an_ems2_system_cannot_write_them(hass):
    coordinator, gateway = coordinator_for(hass, hours(), value="EMS2_0")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(EXTRA, 2.0, legacy.CAN_EXTRA_DHW_POLICY)
    assert gateway.write_count() == 0


# --- the water heater ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "options", "code", "operation"),
    [
        ("CAN", CAN_CODES, "Always_On", "legacy_bus_on"),
        ("CAN", CAN_CODES, "Always_Off", "off"),
        (
            "CAN",
            ("Always_Off", "Always_On", "Automatic"),
            "Automatic",
            "legacy_bus_auto",
        ),
        ("EMS1_0", ("off", "on", "auto"), "auto", "legacy_bus_auto"),
        ("EMS1_0", ("off", "on", "auto"), "on", "legacy_bus_on"),
    ],
)
async def test_the_water_heater_shows_the_bus_modes(
    hass, value, options, code, operation
):
    coordinator, gateway = coordinator_for(
        hass, text(DHW_MODE, code, options), value=value
    )
    heater = PointTWaterHeater(coordinator, "/dhwCircuits/dhw1")
    heater.hass = hass
    assert heater.current_operation == operation
    assert heater.operation_list == ["off", "legacy_bus_on", "legacy_bus_auto"]
    target, wire = (
        ("off", options[0])
        if operation != "off"
        else (
            "legacy_bus_on",
            options[1],
        )
    )
    await heater.async_set_operation_mode(target)
    assert [item.value for item in gateway.sent] == [wire]


async def test_an_ems2_water_heater_is_unchanged(hass):
    coordinator, _ = coordinator_for(
        hass, text(DHW_MODE, "high", ("Off", "high", "eco")), value="EMS2_0"
    )
    heater = PointTWaterHeater(coordinator, "/dhwCircuits/dhw1")
    assert heater.current_operation == "high"
    assert "legacy_bus_on" not in heater.operation_list
