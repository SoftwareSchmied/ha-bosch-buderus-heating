"""p9-rrcwrite: the write rules of the new room controller controls.

Pure checks of the policies (S-19, S-25, S-27, L-02, L-21, R-16) and of the
installer settings of the dialog (R-11, L-18). Synthetic readings only.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from custom_components.bosch_buderus_heating import (
    rrc_contract_settings,
    rrc_installer,
    time_zone_names,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.rrc_device_settings import (
    resource_sensitivity_options,
)
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    assess_control,
    validate_control_value,
)


def wire(path: str, **fields: Any) -> Resource:
    return parse_resource({"id": path, "writeable": 1, **fields})


def text(path: str, value: str, **fields: Any) -> Resource:
    return wire(path, type="stringValue", value=value, **fields)


# ------------------------------------------------------------------ S-19
SENSITIVITY = "/devices/device2/etrv/openWindowDetection/sensitivity"


@pytest.mark.parametrize(
    ("limits", "levels"),
    [
        ({}, ("high", "medium", "low")),
        ({"minValue": 0.5}, ("high", "medium", "low")),
        ({"maxValue": 2.5}, ("high", "medium", "low")),
        # Reported limits keep priority over those of the app.
        ({"minValue": 1.0, "maxValue": 2.5}, ("medium", "low")),
        ({"minValue": 0.5, "maxValue": 1.5}, ("high", "medium")),
    ],
)
def test_a_sensitivity_without_limits_offers_the_three_levels(
    limits: dict[str, float], levels: tuple[str, ...]
) -> None:
    resource = wire(
        SENSITIVITY,
        type="floatValue",
        unitOfMeasure="K",
        stepSize=0.5,
        value=1.5,
        **limits,
    )
    assert resource_sensitivity_options(resource) == levels


def test_a_sensitivity_without_limits_writes_only_the_level_values() -> None:
    resource = wire(
        SENSITIVITY, type="floatValue", unitOfMeasure="K", stepSize=0.5, value=1.5
    )
    for value in (0.5, 1.5, 2.5):
        validate_control_value(resource, value, RRC_CONTEXT)
    for value in (1.0, 2.0, 3.0, 0.0):
        with pytest.raises(Exception):  # noqa: B017 - refused before sending
            validate_control_value(resource, value, RRC_CONTEXT)


# ------------------------------------------------------------------ S-25
HIGH = "/dhwCircuits/dhw1/temperatureLevels/high"


def test_the_hot_water_level_high_accepts_the_grid_from_its_maximum() -> None:
    resource = wire(
        HIGH,
        type="floatValue",
        unitOfMeasure="C",
        minValue=30.2,
        maxValue=60.0,
        stepSize=0.5,
        value=55.0,
    )
    # From the maximum (the app's picker) and from the minimum.
    for value in (60.0, 59.5, 45.0, 30.7, 30.2):
        validate_control_value(resource, value, RRC_CONTEXT)
    for value in (45.3, 59.9, 60.5, 29.7):
        with pytest.raises(Exception):  # noqa: B017 - refused before sending
            validate_control_value(resource, value, RRC_CONTEXT)


# ------------------------------------------------------------------ S-27
MANUAL = "/zones/zn1/manualTemperatureHeating"


@pytest.mark.parametrize("limits", [{}, {"minValue": 5.0}, {"maxValue": 30.0}])
def test_a_zone_setpoint_without_limits_uses_5_to_30(limits: dict) -> None:
    resource = wire(MANUAL, type="floatValue", unitOfMeasure="C", value=21.0, **limits)
    assessment = assess_control(resource, RRC_CONTEXT)
    assert assessment.eligible, assessment.rejection_reason
    assert (assessment.minimum, assessment.maximum) == (5.0, 30.0)
    validate_control_value(resource, 30.0, RRC_CONTEXT)
    for value in (4.5, 30.5, 21.2):
        with pytest.raises(Exception):  # noqa: B017 - refused before sending
            validate_control_value(resource, value, RRC_CONTEXT)


def test_a_zone_setpoint_in_fahrenheit_stays_refused() -> None:
    resource = wire(MANUAL, type="floatValue", unitOfMeasure="F", value=70.0)
    assert not assess_control(resource, RRC_CONTEXT).eligible


# ------------------------------------------------------------------- L-02
OFFSET = "/energy/offset"


def offset(**fields: Any) -> Resource:
    return wire(
        OFFSET,
        **{
            "type": "floatValue",
            "unitOfMeasure": "%",
            "minValue": 50.0,
            "maxValue": 150.0,
            "stepSize": 1.0,
            "value": 100.0,
            **fields,
        },
    )


def test_the_correction_factor_is_a_disabled_number_within_its_limits() -> None:
    assessment = assess_control(offset(), RRC_CONTEXT)
    assert assessment.eligible
    assert assessment.policy is not None
    assert assessment.policy.enabled_by_default is False
    assert (assessment.minimum, assessment.maximum) == (50.0, 150.0)
    validate_control_value(offset(), 120, RRC_CONTEXT)
    for value in (49, 151, 100.5):
        with pytest.raises(Exception):  # noqa: B017 - refused before sending
            validate_control_value(offset(), value, RRC_CONTEXT)
    # Only a writable value on a room controller, never 0 rewritten.
    assert not assess_control(offset(writeable=0), RRC_CONTEXT).eligible
    assert assess_control(offset(), GENERIC_CONTEXT).policy is None
    assert not assess_control(offset(unitOfMeasure="kWh"), RRC_CONTEXT).eligible
    zero = assess_control(offset(value=0.0), RRC_CONTEXT)
    assert zero.eligible


# ------------------------------------------------------------------- L-21
SPLASH = "/gateway/ui/splashScreen"
ZONE = "/gateway/time/timeZone"


@pytest.mark.parametrize(
    ("listed", "options"),
    [
        (None, {"off", "weather", "clock"}),
        (["off", "clock", "weather", "screensaver"], {"off", "clock", "weather"}),
        (["clock", "weather"], {"clock", "weather"}),
    ],
)
def test_the_splash_screen_offers_the_known_values(listed, options) -> None:
    fields = {} if listed is None else {"allowedValues": listed}
    assessment = assess_control(text(SPLASH, "clock", **fields), RRC_CONTEXT)
    assert assessment.eligible
    assert set(assessment.options) == options
    assert assessment.policy.enabled_by_default is False


def test_the_splash_screen_never_writes_an_unknown_value() -> None:
    resource = text(SPLASH, "clock", allowedValues=["clock", "screensaver"])
    assert not assess_control(resource, RRC_CONTEXT).eligible
    with pytest.raises(Exception):  # noqa: B017 - refused before sending
        validate_control_value(text(SPLASH, "clock"), "screensaver", RRC_CONTEXT)


def test_the_time_zone_offers_iana_zones_only() -> None:
    resource = text(ZONE, "Europe/Berlin")
    assessment = assess_control(resource, RRC_CONTEXT)
    assert assessment.eligible
    assert "Europe/Vienna" in assessment.options
    assert "Europe/Berlin" in assessment.options
    assert assessment.policy is rrc_contract_settings.TIME_ZONE_POLICY
    assert assessment.policy.enabled_by_default is False
    validate_control_value(resource, "Europe/Vienna", RRC_CONTEXT)
    for value in ("Mitteleuropa", "UTC+1", "", "Europe/Nowhere"):
        with pytest.raises(Exception):  # noqa: B017 - no free text
            validate_control_value(resource, value, RRC_CONTEXT)
    assert assess_control(resource, GENERIC_CONTEXT).policy is None


def test_the_time_zones_are_the_names_loaded_outside_the_loop() -> None:
    """The names come from the loader of the gateway's time zone; the
    contract reads nothing on import and offers none before the loading."""
    resource = text(ZONE, "Europe/Berlin")
    policy = rrc_contract_settings.TIME_ZONE_POLICY
    assert "zoneinfo" not in vars(rrc_contract_settings)
    assert policy.known_source is time_zone_names.loaded_zone_name_set
    assert policy.fallback_source is time_zone_names.loaded_zone_names
    with patch.object(time_zone_names, "_ZONE_NAMES", []):
        assert not assess_control(resource, RRC_CONTEXT).eligible
        with pytest.raises(Exception):  # noqa: B017 - refused before sending
            validate_control_value(resource, "Europe/Vienna", RRC_CONTEXT)
    with patch.object(time_zone_names, "_ZONE_NAMES", [("UTC", "Europe/Vienna")]):
        assessment = assess_control(resource, RRC_CONTEXT)
        assert assessment.eligible
        assert set(assessment.options) == {"UTC", "Europe/Vienna"}
        validate_control_value(resource, "Europe/Vienna", RRC_CONTEXT)
        with pytest.raises(Exception):  # noqa: B017 - not a loaded name
            validate_control_value(resource, "Europe/Berlin", RRC_CONTEXT)


# ------------------------------------------------------------------- R-16
ICON = "/zones/zn1/icon"


def test_the_room_icon_offers_the_reported_values_or_the_app_values() -> None:
    reported = text(ICON, "kitchen", allowedValues=["kitchen", "bathroom", ""])
    assert set(assess_control(reported, RRC_CONTEXT).options) == {"kitchen", "bathroom"}
    bare = assess_control(text(ICON, "kitchen"), RRC_CONTEXT)
    assert set(bare.options) == set(rrc_contract_settings.ROOM_ICONS)
    assert len(rrc_contract_settings.ROOM_ICONS) == 14
    # An unknown current icon keeps the selection; it is never written.
    unknown = text(ICON, "garage")
    assert assess_control(unknown, RRC_CONTEXT).eligible
    with pytest.raises(Exception):  # noqa: B017 - refused before sending
        validate_control_value(unknown, "garage", RRC_CONTEXT)
    validate_control_value(unknown, "kitchen", RRC_CONTEXT)


# ----------------------------------------------------- R-11, L-18 (pure)
TYPE = rrc_installer.HEATING_TYPE_PATH
EMS = rrc_installer.EMS_PATH
FIRMWARE = rrc_installer.FIRMWARE_PATH


@pytest.mark.parametrize(
    ("fields", "options"),
    [
        ({}, ("radiator", "floor", "convector")),
        ({"allowedValues": ["radiator", "floor"]}, ("radiator", "floor")),
        ({"allowedValues": ["radiator", "floor", "other"]}, ("radiator", "floor")),
        ({"allowedValues": ["radiator"]}, None),
        ({"writeable": 0}, None),
        ({"used": "false"}, None),
        ({"available": "false"}, None),
        ({"value": "other"}, None),
        ({"type": "floatValue", "value": 1.0}, None),
    ],
)
def test_the_heating_type_is_offered_only_writable_and_known(fields, options) -> None:
    resource = wire(TYPE, **{"type": "stringValue", "value": "radiator", **fields})
    setting = rrc_installer.heating_type(resource)
    assert (setting.options if setting else None) == options
    # Never a control of an entity or the controls dialog.
    assert assess_control(resource, RRC_CONTEXT).policy is None


def test_only_the_first_heating_circuit_has_the_heating_type() -> None:
    other = text("/heatingCircuits/hc2/type", "radiator")
    assert rrc_installer.heating_type(other) is None


@pytest.mark.parametrize(
    ("version", "offered"),
    [
        ("01.07.01", True),
        ("1.7.1", True),
        ("05.04.00", True),
        ("01.07.00", False),
        ("01.06.09", False),
        ("unknown", False),
        (None, False),
    ],
)
def test_the_ems_interface_needs_firmware_1_7_1(version, offered) -> None:
    resource = text(EMS, "true")
    firmware = None if version is None else text(FIRMWARE, version, writeable=0)
    setting = rrc_installer.ems_interface(resource, firmware)
    assert (setting is not None) is offered
    if setting is not None:
        assert setting.options == ("true", "false")
    assert assess_control(resource, RRC_CONTEXT).policy is None


def test_the_settings_and_curve_paths_of_a_tree() -> None:
    tree = {
        TYPE: text(TYPE, "floor"),
        EMS: text(EMS, "false"),
        FIRMWARE: text(FIRMWARE, "01.08.00", writeable=0),
        "/heatingCircuits/hc1/heatCurveMax": wire(
            "/heatingCircuits/hc1/heatCurveMax", type="floatValue", value=45.0
        ),
    }
    keys = [item.key for item in rrc_installer.settings(tree)]
    assert keys == [rrc_installer.HEATING_TYPE, rrc_installer.EMS_INTERFACE]
    assert rrc_installer.curve_paths(tree) == ("/heatingCircuits/hc1/heatCurveMax",)
