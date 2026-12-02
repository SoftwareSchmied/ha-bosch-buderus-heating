"""A setpoint reported as "off" (P10.2, K-13).

A value equal to an entry "off" of the state list the gateway reports is the
setpoint "off", not a temperature: sensors and numbers show it as unknown with
``reported_state: off``, the heating circuit climate shows no target. On an
iCom circuit whose modes offer no "off", 0 on its room setpoints means off as
well. There is no general rule that 0 means off. Every value is synthetic.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate.const import HVACMode
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    resource_from_data,
    resource_to_data,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_local_selection import TARGET, FakeRuntime, cloud, local

ROOT = "/heatingCircuits/hc1"
SETPOINT = ROOT + "/currentRoomSetpoint"
MANUAL = ROOT + "/manualRoomSetpoint"
MODE = ROOT + "/operationMode"
DHW_LEVEL = "/dhwCircuits/dhw1/temperatureLevels/high"
OFF = {"reported_state": "off"}


def reading(value, state=None, *, path=SETPOINT, writable=0, **extra):
    payload = {
        "id": path,
        "type": "floatValue",
        "writeable": writable,
        "recordable": 0,
        "value": value,
        "unitOfMeasure": "C",
        **extra,
    }
    if state is not None:
        payload["state"] = state
    return parse_resource(payload)


def mode(value="auto", options=("auto", "manual")):
    return parse_resource(
        {
            "id": MODE,
            "type": "stringValue",
            "writeable": 1,
            "value": value,
            "allowedValues": list(options),
        }
    )


def coordinator_with(hass, *resources, device_type=None):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type=device_type), entry
    )
    coordinator.resources = {item.path: item for item in resources}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, datetime.now(UTC)) for item in resources
    }
    coordinator.last_update_success = True
    return coordinator


def sensor(hass, *resources, device_type=None, path=SETPOINT):
    coordinator = coordinator_with(hass, *resources, device_type=device_type)
    description = next(
        item
        for item in build_sensor_descriptions(coordinator.resources)
        if item.key.endswith(path.lstrip("/").replace("/", ":"))
        or getattr(item, "path", None) == path
    )
    entity = BoschBuderusSensor(coordinator, description)
    entity.hass = hass
    return entity


# --- the parser and the stored inventory -------------------------------------


def test_the_off_entry_is_parsed_apart_from_the_error_values():
    resource = reading(0, [{"off": 0}, {"open": -3276.8}])
    assert resource.metadata.off_values == (0,)
    assert resource.metadata.numeric_error_values == (-3276.8,)


@pytest.mark.parametrize(
    "state",
    [
        [{"on": 0}],
        [{"OFF": 0}],
        [{"off": True}],
        [{"off": "x"}],
        [{"off": "nan"}],
        [{"off": math.nan}],
        {"off": 0},
        "off",
    ],
)
def test_other_or_broken_state_entries_declare_no_off(state):
    assert reading(0, state).metadata.off_values == ()


def test_a_broken_entry_leaves_the_rest_of_the_list():
    resource = reading(0, [{"off": "x"}, {"off": 1.5}])
    assert resource.metadata.off_values == (1.5,)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        # RV1-R7: an entry that is no object no longer voids the list.
        (["off", {"off": 0}], (0,)),
        ([None, 7, [{"off": 1}], {"off": 0}], (0,)),
        # A text that holds a number is a marker, like the error markers.
        ([{"off": "0"}], (0,)),
        ([{"off": " 1.5 "}], (1.5,)),
        (["x", {"off": "0"}, {"open": "-3276.8"}], (0,)),
    ],
)
def test_text_markers_and_broken_entries_like_the_error_markers(state, expected):
    resource = reading(0, state)
    assert resource.metadata.off_values == expected


def test_the_stored_inventory_keeps_the_off_values():
    data = resource_to_data(reading(0, [{"off": 0}]))
    assert data["metadata"]["off_values"] == [0]
    assert resource_from_data(data).metadata.off_values == (0,)
    # Stored before beta.7: without the field.
    del data["metadata"]["off_values"]
    assert resource_from_data(data).metadata.off_values == ()
    data["metadata"]["off_values"] = [True]
    with pytest.raises(ValueError):
        resource_from_data(data)


# --- sensors and numbers -----------------------------------------------------


async def test_a_declared_off_setpoint_is_unknown_and_marked(hass: HomeAssistant):
    entity = sensor(hass, reading(0, [{"off": 0}]))
    assert entity.available
    assert entity.native_value is None
    assert entity.extra_state_attributes == OFF


@pytest.mark.parametrize(
    "state", [["broken", {"off": 0}], [{"off": "0"}], [None, {"off": "0"}]]
)
async def test_an_off_beside_a_broken_entry_or_as_text_is_no_temperature(
    hass: HomeAssistant, state
):
    """RV1-R7: the setpoint "off" never shows as 0 °C because of one broken
    entry or a marker sent as text."""
    entity = sensor(hass, reading(0, state))
    assert entity.native_value is None
    assert entity.extra_state_attributes == OFF


@pytest.mark.parametrize(
    ("value", "state", "shown"),
    [
        (18.5, [{"off": 0}], 18.5),
        (0.0001, [{"off": 0}], 0.0001),
        (0, None, 0),
        (0, [{"on": 0}], 0),
    ],
)
async def test_other_values_stay_temperatures(hass, value, state, shown):
    entity = sensor(hass, reading(value, state))
    assert entity.native_value == shown
    assert not (entity.extra_state_attributes or {}).get("reported_state")


async def test_a_zero_setpoint_of_an_icom_circuit_without_off_is_off(hass):
    entity = sensor(hass, reading(0), mode(), device_type="icom")
    assert entity.native_value is None
    assert entity.extra_state_attributes == OFF
    # With the mode off, or on another gateway in the mode manual, 0 stays a
    # value. X142: in auto, another gateway shows a 0 without a recent value
    # as "off" as well.
    with_off = sensor(
        hass, reading(0), mode(options=("off", "auto", "manual")), device_type="icom"
    )
    assert with_off.native_value == 0
    other = sensor(hass, reading(0), mode("manual"))
    assert other.native_value == 0
    in_auto = sensor(hass, reading(0), mode())
    assert in_auto.native_value is None
    assert in_auto.extra_state_attributes == OFF


async def test_a_number_with_a_declared_off_value(hass: HomeAssistant):
    level = reading(
        0, [{"off": 0}], path=DHW_LEVEL, writable=1, minValue=0, maxValue=80
    )
    coordinator = coordinator_with(hass, level)
    entity = BoschBuderusNumber(
        coordinator, build_number_descriptions(coordinator.resources)[0]
    )
    entity.hass = hass
    assert entity.native_value is None
    assert entity.extra_state_attributes == OFF
    # The limits stay as reported.
    assert entity.native_min_value == 0
    coordinator.data[DHW_LEVEL] = ResourceSnapshot(
        reading(55, [{"off": 0}], path=DHW_LEVEL, writable=1, minValue=0, maxValue=80),
        True,
        datetime.now(UTC),
    )
    assert entity.native_value == 55
    assert entity.extra_state_attributes is None


async def test_the_manual_setpoint_number_of_an_icom_circuit_at_zero(hass):
    manual = reading(0, path=MANUAL, writable=1, minValue=5, maxValue=30)
    coordinator = coordinator_with(hass, manual, mode("manual"), device_type="icom")
    description = next(
        item
        for item in build_number_descriptions(coordinator.resources)
        if "manualRoomSetpoint" in item.key
    )
    entity = BoschBuderusNumber(coordinator, description)
    entity.hass = hass
    assert entity.native_value is None
    assert entity.extra_state_attributes == OFF


# --- the climate -------------------------------------------------------------


async def test_the_climate_shows_no_target_in_an_off_phase(hass: HomeAssistant):
    coordinator = coordinator_with(
        hass, reading(0, [{"off": 0}]), mode(options=("off", "manual", "auto"))
    )
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.native_target_temperature is None
    assert entity.extra_state_attributes["target_state"] == "off"
    coordinator.data[SETPOINT] = ResourceSnapshot(
        reading(18.5, [{"off": 0}]), True, datetime.now(UTC)
    )
    assert entity.native_target_temperature == 18.5
    assert "target_state" not in entity.extra_state_attributes


# --- the local access --------------------------------------------------------


def test_a_local_off_is_shown_like_the_clouds():
    shown = LocalSelection(
        FakeRuntime([local(SETPOINT, 0, state=[{"off": 0}])]), TARGET
    ).select(SETPOINT, cloud(SETPOINT, 21.0))
    assert shown is not None
    assert shown.resource.value == 0
    assert shown.resource.metadata.off_values == (0,)


def test_a_local_value_other_than_its_off_stays_a_value():
    shown = LocalSelection(
        FakeRuntime([local(SETPOINT, 18.5, state=[{"off": 0}])]), TARGET
    ).select(SETPOINT, cloud(SETPOINT, 21.0))
    assert shown is not None
    assert shown.resource.value == 18.5
    assert shown.resource.metadata.off_values == ()
