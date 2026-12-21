"""Air conditioners: reported setpoint limits, solar commissioning state and
the Wi-Fi module fault.

Synthetic data only: a fake unit answers the bulk request of each cycle.
These tests show the rules for the expected shapes, not that a real unit
behaves like this.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.aircon_entity import _aircon_entry
from custom_components.bosch_buderus_heating.aircon_policies import (
    PLAUSIBLE_SETPOINT_C,
    POLL_PATHS,
    PV_COMMISSIONING_ENABLE,
    PV_COMMISSIONING_STATE,
    TEMPERATURE_SETPOINT,
    setpoint_check,
    setpoint_range,
)
from custom_components.bosch_buderus_heating.aircon_pv_commissioning import (
    AirconPvCommissioning,
    commissioning_text,
    track_aircon_pv_commissioning_sensors,
)
from custom_components.bosch_buderus_heating.fault_texts import WIFI_MODULE
from custom_components.bosch_buderus_heating.faults import (
    FaultFamily,
    FaultSeverity,
    fault_summary,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import (
    is_private_resource,
)
from tests.aircon_helpers import (  # noqa: F401
    GATEWAY,
    FakeUnit,
    aircon_cleanup,
    make_coordinator,
)

NOTIFICATIONS = "/notifications"


def _setpoint(minimum, maximum):
    return Resource(
        path=TEMPERATURE_SETPOINT,
        value=22.0,
        has_value=True,
        metadata=ResourceMetadata(minimum=minimum, maximum=maximum, writable=True),
    )


# S-40: the reported limits ----------------------------------------------------


@pytest.mark.parametrize(
    ("minimum", "maximum", "expected"),
    [
        (None, None, PLAUSIBLE_SETPOINT_C),
        (16.0, 30.0, (16.0, 30.0)),
        (8.0, 45.0, (8.0, 45.0)),
        (0.0, 60.0, (0.0, 60.0)),
        (17.0, None, (17.0, 40.0)),
        (None, 32.0, (10.0, 32.0)),
        (float("nan"), float("inf"), PLAUSIBLE_SETPOINT_C),
    ],
)
def test_the_fixed_range_only_fills_in_for_an_unreported_end(
    minimum, maximum, expected
):
    assert setpoint_range(_setpoint(minimum, maximum)) == expected


@pytest.mark.parametrize(
    ("minimum", "maximum", "value", "allowed"),
    [
        (8.0, 45.0, 8, True),
        (8.0, 45.0, 45, True),
        (8.0, 45.0, 46, False),
        (8.0, 45.0, 7, False),
        (8.0, 45.0, 22.5, False),
        (None, None, 9, False),
        (None, None, 41, False),
        (None, None, 40, True),
        (None, None, True, False),
    ],
)
def test_the_setpoint_check_uses_the_reported_range(minimum, maximum, value, allowed):
    result = setpoint_check(_setpoint(minimum, maximum), value, {})
    assert (result is None) is allowed


# R-25: the solar commissioning state -------------------------------------------


def _scope(coordinator):
    unloads: list = []
    return SimpleNamespace(
        aircons=(coordinator,), current=lambda: True, async_on_unload=unloads.append
    )


def _with_commissioning(unit, state="commissioned", enable=None):
    unit.resources[PV_COMMISSIONING_STATE] = {
        "id": PV_COMMISSIONING_STATE,
        "type": "stringValue",
        "writeable": 1,
        "value": state,
    }
    if enable is not None:
        unit.resources[PV_COMMISSIONING_ENABLE] = {
            "id": PV_COMMISSIONING_ENABLE,
            "type": "stringValue",
            "writeable": 1,
            "value": enable,
        }
    return unit


def test_only_state_and_switch_are_polled_never_the_settings():
    assert PV_COMMISSIONING_STATE in POLL_PATHS
    assert PV_COMMISSIONING_ENABLE in POLL_PATHS
    assert not [path for path in POLL_PATHS if "params" in path]
    assert not [path for path in POLL_PATHS if "inverterInfo" in path]
    assert is_private_resource("/pv/commissioning/params")
    assert is_private_resource("/pv/commissioning/params/port")
    assert is_private_resource("/pv/commissioning/inverterInfo/serial")
    assert not is_private_resource(PV_COMMISSIONING_STATE)


async def test_the_state_becomes_a_disabled_diagnostic_sensor(hass):
    unit = _with_commissioning(FakeUnit(), enable="on")
    coordinator, unit, _ = await make_coordinator(hass, unit)
    added: list = []
    track_aircon_pv_commissioning_sensors(_scope(coordinator), added.extend)
    assert sorted(sensor.unique_id for sensor in added) == [
        f"{GATEWAY}:pv:commissioning:enable",
        f"{GATEWAY}:pv:commissioning:state",
    ]
    for sensor in added:
        sensor.hass = hass
        assert isinstance(sensor, AirconPvCommissioning)
        assert sensor.entity_registry_enabled_default is False
        assert sensor.entity_category.value == "diagnostic"
        assert sensor.available
    values = {sensor.translation_key: sensor.native_value for sensor in added}
    assert values == {
        "aircon_pv_commissioning_state": "commissioned",
        "aircon_pv_commissioning_enable": "on",
    }
    # Read along in the bulk request; never on its own, never written.
    assert any(PV_COMMISSIONING_STATE in paths for paths in unit.bulk_calls)
    assert PV_COMMISSIONING_STATE not in unit.gets
    assert unit.puts == []
    # The clean-up of heating leftovers keeps both.
    assert _aircon_entry("sensor", "pv:commissioning:state")
    assert _aircon_entry("sensor", "pv:commissioning:enable")
    assert not _aircon_entry("binary_sensor", "pv:commissioning:state")
    assert not _aircon_entry("sensor", "pv:commissioning:params")


@pytest.mark.parametrize("status", [403, 404, 500])
async def test_a_unit_without_the_state_gets_no_sensor(hass, status):
    unit = _with_commissioning(FakeUnit())
    unit.status[PV_COMMISSIONING_STATE] = status
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator.last_update_success
    added: list = []
    track_aircon_pv_commissioning_sensors(_scope(coordinator), added.extend)
    assert added == []
    assert PV_COMMISSIONING_STATE not in unit.gets


async def test_a_state_that_goes_away_makes_the_sensor_unavailable(hass):
    unit = _with_commissioning(FakeUnit())
    coordinator, unit, _ = await make_coordinator(hass, unit)
    added: list = []
    track_aircon_pv_commissioning_sensors(_scope(coordinator), added.extend)
    (sensor,) = added
    sensor.hass = hass
    assert sensor.available
    unit.status[PV_COMMISSIONING_STATE] = 404
    await coordinator.async_refresh()
    assert not sensor.available


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("commissioned", "commissioned"),
        ("  pending ", "pending"),
        (True, "on"),
        (False, "off"),
        ("", None),
        ("x" * 33, None),
        ("bad\ntext", None),
        (3, None),
        (None, None),
    ],
)
def test_the_reported_value_is_a_short_text(value, shown):
    assert commissioning_text(value) == shown


# L-37: the Wi-Fi module fault --------------------------------------------------


def _fault(item, family=FaultFamily.AIR_CONDITIONER):
    (fault,) = parse_fault_resource(
        Resource(path=NOTIFICATIONS, values=(item,)), family=family
    ).faults
    return fault


@pytest.mark.parametrize("fc", ["19", "20", 19])
def test_classes_19_and_20_name_the_wifi_module(fc):
    fault = _fault({"ccd": "1", "fc": fc})
    assert fault.severity is FaultSeverity.FAULT
    assert fault_summary(fault, "en") == WIFI_MODULE["en"]
    assert fault_summary(fault, "de") == WIFI_MODULE["de"]
    assert "AUX" in fault_summary(fault, "en")
    czech = fault_summary(fault, "cs")
    assert "AUX" in czech
    assert czech != WIFI_MODULE["en"]


@pytest.mark.parametrize("fc", ["18", "21", "25"])
def test_other_classes_keep_their_text(fc):
    fault = _fault({"ccd": "1", "fc": fc})
    assert WIFI_MODULE["en"] not in fault_summary(fault, "en")


def test_a_refrigerant_leak_comes_first():
    fault = _fault({"ccd": "1", "dcd": "EHC1", "fc": "19"})
    assert fault.severity is FaultSeverity.CRITICAL
    summary = fault_summary(fault, "en")
    assert "Refrigerant leak" in summary
    assert WIFI_MODULE["en"] not in summary


def test_the_wifi_module_text_is_only_for_air_conditioners():
    fault = _fault({"ccd": "1", "fc": "19"}, family=FaultFamily.HOMECOM)
    assert WIFI_MODULE["en"] not in fault_summary(fault, "en")
