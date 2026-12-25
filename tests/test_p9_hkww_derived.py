"""Phase 9, package p9-hkww: readings and calculated values of heating
circuit, hot water and heat generator (S-03, S-04, L-01, L-05, L-06, L-10,
L-11).

The calculated entities follow real coordinator cycles; the climate runs on
the real coordinator and write service of ``tests/helpers/write_contract.py``.
Every value is synthetic; expected, untested on a real installation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    cooling_gateway_update,
    dhw_heat_pump_state,
    power_limitation_total,
)
from custom_components.bosch_buderus_heating.circuit_off_rules import (
    circuit_off,
    point_off,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    KNOWN_READING_PAUSE,
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.derived_activity import (
    circuit_activity,
)
from custom_components.bosch_buderus_heating.derived_inputs import Trace
from custom_components.bosch_buderus_heating.dhw_heat_pump_state import (
    COMPRESSOR_PATH,
    EHEATER_PATH,
    DhwHeatPumpStateSensor,
    state,
    track_dhw_state_sensor,
)
from custom_components.bosch_buderus_heating.discovery import (
    DiscoveryPathDiagnostic,
    DiscoveryPathSource,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.power_limitation_total import (
    DOMAIN_PATHS,
    GUARD_PATH,
    LIMITATION_PATH,
    PowerLimitationTotalBinarySensor,
    limited,
    track_power_limitation_sensor,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.write_contract import (
    ContractGateway,
    contract_coordinator,
    write_error,
)
from tests.test_heating_climate_cooling import (
    COOLING_MODE,
    COOLING_SETPOINT,
    readings,
)
from tests.test_holiday_off import _cycle, _polling

ROOT = "/heatingCircuits/hc1"
DHW = "/dhwCircuits/dhw1"
SYSTEM_INFO = "/system/info"
FEATURE = ClimateEntityFeature


def _text(path: str, value: object, *, writable: bool = False) -> Resource:
    return parse_resource(
        {
            "id": path,
            "type": "stringValue",
            "writeable": 1 if writable else 0,
            "value": value,
        },
        path=path,
    )


def _float(path: str, value: object, unit: str = "C", **fields: Any) -> Resource:
    item = {"id": path, "type": "floatValue", "writeable": 0, "value": value}
    if unit is not None:
        item["unitOfMeasure"] = unit
    item.update(fields)
    return parse_resource(item, path=path)


def _system_info(*component_ids: int) -> Resource:
    return parse_resource(
        {
            "id": SYSTEM_INFO,
            "type": "systeminfo",
            "values": [{"Id": item} for item in component_ids],
        }
    )


def _reader(*resources: Resource):
    found = {item.path: item for item in resources}
    return found.get


# ------------------------------------------------------------------ S-03

PRESSURE = "/heatSources/systemPressure"
PRESSURE_RANGE = "/heatSources/systemPressureRange"
LOWER = {
    "lowSystemPressure": 0.0,
    "shutOfPressureThreshold": 0.6,
    "lowPressureThreshold": 1.0,
}
UPPER = {
    "highSystemPressure": 2.5,
    "highPressureThreshold": 2.7,
    "absoluteHighPressure": 3.3,
}


def _pressure_status(
    hass,
    value: float,
    limits: dict[str, float],
    *,
    unit: str | None = "bar",
    range_unit: str | None = "bar",
) -> BoschBuderusSensor | None:
    pressure = Resource(
        path=PRESSURE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )
    pressure_range = Resource(
        path=PRESSURE_RANGE,
        values=(limits,),
        metadata=ResourceMetadata(unit=range_unit),
    )
    resources = {PRESSURE: pressure, PRESSURE_RANGE: pressure_range}
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="MX300"), entry
    )
    coordinator.resources = resources
    now = datetime.now(UTC)
    coordinator.data = {
        path: ResourceSnapshot(item, True, now) for path, item in resources.items()
    }
    coordinator.last_update_success = True
    description = next(
        (
            item
            for item in build_sensor_descriptions(resources)
            if item.unique_key == "system_pressure_status"
        ),
        None,
    )
    return (
        BoschBuderusSensor(coordinator, description)
        if description is not None
        else None
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.3, "critical_low"),
        (0.6, "critical_low"),
        (0.8, "low"),
        # The lower normal limit itself is low, like the app.
        (1.0, "low"),
        (1.5, "normal"),
        # Without upper limits nothing is high.
        (4.0, "normal"),
    ],
)
async def test_s03_the_three_lower_limits_give_a_status(hass, value, expected):
    sensor = _pressure_status(hass, value, LOWER)
    assert sensor is not None
    assert sensor.native_value == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1.0, "low"), (2.0, "normal"), (2.6, "high"), (2.7, "critical_high")],
)
async def test_s03_all_upper_limits_add_the_upper_levels(hass, value, expected):
    sensor = _pressure_status(hass, value, {**LOWER, **UPPER})
    assert sensor is not None and sensor.native_value == expected


async def test_s03_an_incomplete_upper_set_counts_as_none(hass):
    sensor = _pressure_status(hass, 2.6, {**LOWER, "highSystemPressure": 2.5})
    assert sensor is not None and sensor.native_value == "normal"


@pytest.mark.parametrize(
    "limits",
    [
        {"lowSystemPressure": 0.0, "lowPressureThreshold": 1.0},
        {**LOWER, "shutOfPressureThreshold": 1.2},
        # All three upper limits out of order: no limits at all.
        {**LOWER, **UPPER, "highPressureThreshold": 2.0},
    ],
)
async def test_s03_no_status_without_ordered_limits(hass, limits):
    assert _pressure_status(hass, 1.5, limits) is None


@pytest.mark.parametrize(
    ("unit", "range_unit", "shown"),
    [
        ("bar", "bar", True),
        ("bar", "BAR", True),
        ("bar", None, True),
        (None, "bar", True),
        ("bar", "", True),
        ("bar", "psi", False),
        ("kPa", "bar", False),
    ],
)
async def test_s03_contradicting_units_give_no_status(hass, unit, range_unit, shown):
    sensor = _pressure_status(hass, 1.5, LOWER, unit=unit, range_unit=range_unit)
    assert (sensor is not None) is shown
    if sensor is not None:
        assert sensor.native_value == "normal"


# ------------------------------------------------------------------ S-04


@pytest.mark.parametrize("control", ["Constant", "CONSTANT", " constant "])
async def test_s04_constant_cooling_in_any_letter_case_has_no_target(hass, control):
    gateway = ContractGateway(*readings(cooling="manual", control=control))
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.native_target_temperature is None
    assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE


async def test_s04_another_control_type_keeps_the_target(hass):
    gateway = ContractGateway(*readings(cooling="manual", control="constantly"))
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    assert entity.native_target_temperature == 24


# ------------------------------------------------------------------ L-01


@pytest.mark.parametrize(
    ("values", "hybrid", "expected"),
    [
        ({LIMITATION_PATH: "on"}, False, True),
        ({LIMITATION_PATH: "ON"}, True, True),
        ({LIMITATION_PATH: "off"}, False, False),
        ({LIMITATION_PATH: "off", GUARD_PATH: "on"}, False, True),
        # A hybrid system follows the power limitation alone.
        ({LIMITATION_PATH: "off", GUARD_PATH: "on"}, True, False),
        ({GUARD_PATH: "on"}, True, None),
        ({DOMAIN_PATHS[0]: "powerElecLimitation"}, False, True),
        ({DOMAIN_PATHS[1]: "POWER_GUARD"}, False, True),
        ({DOMAIN_PATHS[2]: "powerPeakShaving"}, False, True),
        ({DOMAIN_PATHS[3]: "powerGuard"}, False, True),
        ({DOMAIN_PATHS[3]: "none"}, False, False),
        # The heating, cooling, hot water and pool domains do not count.
        (
            {
                "/system/powerConstraints/affectedDomain/ch": "powerGuard",
                LIMITATION_PATH: "off",
            },
            False,
            False,
        ),
        ({}, False, None),
        ({LIMITATION_PATH: ""}, False, False),
    ],
)
def test_l01_the_total_limitation(values, hybrid, expected):
    read = _reader(*(_text(path, value) for path, value in values.items()))
    assert limited(read, hybrid=hybrid) is expected


def test_l01_a_value_that_is_no_text_counts_as_missing():
    number = _float(LIMITATION_PATH, 1.0, unit=None)
    assert limited(_reader(number), hybrid=False) is None
    assert power_limitation_total.offered([GUARD_PATH])
    assert not power_limitation_total.offered(["/system/other"])


async def test_l01_the_sensor_over_cycles(hass):
    coordinator, client = _polling(
        hass, _text(LIMITATION_PATH, "off"), _text(GUARD_PATH, "off")
    )
    added: list = []
    unloads: list = []
    track_power_limitation_sensor(
        SimpleNamespace(async_on_unload=unloads.append), coordinator, added.extend
    )
    (entity,) = added
    entity.hass = hass
    assert isinstance(entity, PowerLimitationTotalBinarySensor)
    assert entity.unique_id == "gateway-one:system:power_limitation_total"
    assert entity.entity_registry_enabled_default is False
    assert entity.name.endswith("Power limitation total (calculated)")
    assert entity.extra_state_attributes == {"value_source": "calculated"}
    assert entity.resource_path == LIMITATION_PATH
    assert entity.device_info is not None
    assert entity.available and entity.is_on is False
    await _cycle(
        coordinator, client, _text(LIMITATION_PATH, "off"), _text(GUARD_PATH, "on")
    )
    assert entity.is_on is True
    await _cycle(
        coordinator, client, _text(LIMITATION_PATH, "off"), _text(GUARD_PATH, "off")
    )
    assert entity.is_on is False
    coordinator.async_update_listeners()
    assert len(added) == 1
    # Without any current reading: unavailable.
    coordinator.data.clear()
    assert not entity.available
    for unload in unloads:
        unload()
    await coordinator.async_shutdown()


async def test_l01_no_sensor_without_the_readings(hass):
    coordinator, _client = _polling(hass, _text("/system/other", "on"))
    added: list = []
    track_power_limitation_sensor(
        SimpleNamespace(async_on_unload=lambda _item: None), coordinator, added.extend
    )
    assert added == []
    await coordinator.async_shutdown()


async def test_l01_the_german_name(hass):
    hass.config.language = "de"
    coordinator, _client = _polling(hass, _text(LIMITATION_PATH, "off"))
    entity = PowerLimitationTotalBinarySensor(coordinator)
    assert entity.name.endswith("Leistungsbegrenzung gesamt (berechnet)")
    await coordinator.async_shutdown()


# ------------------------------------------------------------------ L-05


def _circuit(*items: Resource, device_type: str | None = None):
    gateway = ContractGateway(*items)
    return contract_coordinator(hass_holder.hass, gateway, device_type=device_type)


@dataclass
class _Holder:
    hass: Any = None


hass_holder = _Holder()


@pytest.fixture(autouse=True)
def _keep_hass(hass):
    hass_holder.hass = hass
    yield
    hass_holder.hass = None


def _mode(value: str, options=("off", "manual", "auto")) -> Resource:
    return parse_resource(
        {
            "id": ROOT + "/operationMode",
            "type": "stringValue",
            "writeable": 1,
            "value": value,
            "allowedValues": list(options),
        }
    )


def _setpoint(name: str, value: float, *, off: float | None = 0.0) -> Resource:
    item: dict[str, Any] = {
        "id": f"{ROOT}/{name}",
        "type": "floatValue",
        "writeable": 1,
        "value": value,
        "unitOfMeasure": "C",
        "minValue": 5,
        "maxValue": 30,
    }
    if off is not None:
        item["state"] = [{"off": off}]
    return parse_resource(item)


def _program(level: str) -> list[Resource]:
    days = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
    return [
        parse_resource(
            {
                "id": ROOT + "/activeSwitchProgram",
                "type": "stringValue",
                "writeable": 1,
                "value": "A",
                "allowedValues": ["A", "B"],
            }
        ),
        parse_resource(
            {
                "id": ROOT + "/switchPrograms/A",
                "type": "switchProgram",
                "setpointProperty": {"id": ROOT + "/temperatureLevels"},
                "writeable": 1,
                "maxNbOfSwitchPoints": 42,
                "maxNbOfSwitchPointsPerDay": 6,
                "switchPointTimeRaster": 15,
                "switchPoints": [
                    {"dayOfWeek": day, "time": 0, "setpoint": level} for day in days
                ],
            }
        ),
    ]


@pytest.mark.parametrize(
    ("mode", "items", "off"),
    [
        # The manual setpoint on the "off" entry of its state list.
        ("manual", [_setpoint("manualRoomSetpoint", 0.0)], True),
        ("manual", [_setpoint("manualRoomSetpoint", 20.0)], False),
        ("manual", [_setpoint("manualRoomSetpoint", 0.0, off=None)], False),
        # The program point in effect now switches off.
        ("auto", _program("off"), True),
        ("auto", _program("comfort2"), False),
        # The program counts in the mode auto only.
        ("manual", _program("off"), False),
        # A holiday slot that switches the heating off.
        (
            "manual",
            [
                _text(ROOT + "/holidayMode/activated", "hm2"),
                _text("/system/holidayModes/hm2/hcMode", "OFF"),
            ],
            True,
        ),
        (
            "manual",
            [
                _text(ROOT + "/holidayMode/activated", "hm2"),
                _text("/system/holidayModes/hm2/hcMode", "fix"),
            ],
            False,
        ),
        ("manual", [], False),
    ],
)
def test_l05_the_further_off_cases(mode, items, off):
    coordinator = _circuit(_mode(mode), *items)
    trace = Trace()
    assert circuit_off(coordinator, ROOT, mode, "heating", trace) is off
    assert circuit_off(coordinator, ROOT, mode, None, Trace()) is off


def test_l05_never_while_idle_and_only_the_holiday_while_cooling():
    setpoint = _setpoint("manualRoomSetpoint", 0.0)
    coordinator = _circuit(_mode("manual"), setpoint)
    assert circuit_off(coordinator, ROOT, "manual", "idle", Trace()) is False
    assert circuit_off(coordinator, ROOT, "manual", "cooling", Trace()) is False
    holiday = _circuit(
        _mode("manual"),
        _text(ROOT + "/holidayMode/activated", "hm2"),
        _text("/system/holidayModes/hm2/hcMode", "off"),
    )
    assert circuit_off(holiday, ROOT, "manual", "cooling", Trace()) is True
    assert circuit_off(holiday, ROOT, "manual", "idle", Trace()) is False


def test_l05_the_temporary_setpoint_in_the_mode_auto():
    coordinator = _circuit(_mode("auto"), _setpoint("temporaryRoomSetpoint", 0.0))
    assert circuit_off(coordinator, ROOT, "auto", "heating", Trace()) is True


def test_l05_the_activity_shows_off():
    coordinator = _circuit(_mode("manual"), _setpoint("manualRoomSetpoint", 0.0))
    derivation = circuit_activity(coordinator, ROOT)
    assert derivation.value == "off"
    other = _circuit(_mode("manual"), _setpoint("manualRoomSetpoint", 20.0))
    assert circuit_activity(other, ROOT).value != "off"


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("off", True),
        (" OFF ", True),
        ("0.0", True),
        ("0", True),
        ("20.5", False),
        ("comfort2", False),
        ("eco", False),
        ("nonsense", False),
        (None, False),
        (0, False),
    ],
)
def test_l05_what_a_switched_off_program_point_is(level, expected):
    assert point_off(level) is expected


# ------------------------------------------------------------------ L-06

ROOTS = (DHW,)


@pytest.mark.parametrize(
    ("values", "mid", "expected"),
    [
        ({COMPRESSOR_PATH: "dhw"}, False, "heating_up"),
        ({COMPRESSOR_PATH: "DHW", f"{DHW}/charge": "stop"}, False, "heating_up"),
        ({EHEATER_PATH: "dhw"}, False, "heating_up"),
        ({COMPRESSOR_PATH: "ch"}, False, "unknown"),
        ({f"{DHW}/charge": "stop"}, False, "unknown"),
        (
            {f"{DHW}/charge": "stop", f"{DHW}/currentTemperatureLevel": "off"},
            False,
            "off",
        ),
        (
            {f"{DHW}/charge": "STOP", f"{DHW}/currentTemperatureLevel": "Off"},
            False,
            "off",
        ),
        (
            {f"{DHW}/charge": "start", f"{DHW}/currentTemperatureLevel": "off"},
            False,
            "on",
        ),
        (
            {f"{DHW}/charge": "stop", f"{DHW}/currentTemperatureLevel": "high"},
            False,
            "on",
        ),
    ],
)
def test_l06_the_hot_water_state(values, mid, expected):
    read = _reader(*(_text(path, value) for path, value in values.items()))
    assert state(read, ROOTS, mid=mid) == expected


@pytest.mark.parametrize(
    ("setpoint", "unit", "expected"),
    [(25.0, "C", "off"), (30.0, "C", "on"), (77.0, "F", "off"), (95.0, "F", "on")],
)
def test_l06_a_mid_system_compares_the_current_setpoint(setpoint, unit, expected):
    read = _reader(
        _text(f"{DHW}/charge", "stop"),
        _float(f"{DHW}/currentSetpoint", setpoint, unit=unit),
        _text(f"{DHW}/currentTemperatureLevel", "high"),
    )
    assert state(read, ROOTS, mid=True) == expected


def test_l06_a_mid_system_without_a_setpoint_is_unknown():
    read = _reader(
        _text(f"{DHW}/charge", "stop"), _text(f"{DHW}/currentTemperatureLevel", "off")
    )
    assert state(read, ROOTS, mid=True) == "unknown"


def test_l06_every_circuit_must_be_off():
    second = "/dhwCircuits/dhw2"
    read = _reader(
        _text(f"{DHW}/charge", "stop"),
        _text(f"{DHW}/currentTemperatureLevel", "off"),
        _text(f"{second}/charge", "stop"),
        _text(f"{second}/currentTemperatureLevel", "eco"),
    )
    assert state(read, (DHW, second)) == "on"
    assert dhw_heat_pump_state.circuits(
        [f"{DHW}/charge", f"{second}/x", "/heatingCircuits/hc1/x"]
    ) == (DHW, second)


async def test_l06_the_sensor_over_cycles(hass):
    coordinator, client = _polling(
        hass,
        _text(COMPRESSOR_PATH, "off"),
        _text(f"{DHW}/charge", "stop"),
        _text(f"{DHW}/currentTemperatureLevel", "off"),
    )
    added: list = []
    track_dhw_state_sensor(
        SimpleNamespace(async_on_unload=lambda _item: None), coordinator, added.extend
    )
    (entity,) = added
    entity.hass = hass
    assert isinstance(entity, DhwHeatPumpStateSensor)
    assert entity.unique_id == "gateway-one:heatSources:hot_water_state_calculated"
    assert entity.entity_category is EntityCategory.DIAGNOSTIC
    assert entity.entity_registry_enabled_default is False
    assert entity.translation_key == "hot_water_state_calculated"
    assert entity.options == ["heating_up", "on", "off", "unknown"]
    assert entity.extra_state_attributes == {"value_source": "calculated"}
    assert entity.device_info is not None
    assert entity.native_value == "off"
    await _cycle(
        coordinator,
        client,
        _text(COMPRESSOR_PATH, "dhw"),
        _text(f"{DHW}/charge", "stop"),
        _text(f"{DHW}/currentTemperatureLevel", "off"),
    )
    assert entity.native_value == "heating_up"
    await _cycle(
        coordinator,
        client,
        _text(COMPRESSOR_PATH, "off"),
        _text(f"{DHW}/charge", "start"),
        _text(f"{DHW}/currentTemperatureLevel", "off"),
    )
    assert entity.native_value == "on"
    coordinator.async_update_listeners()
    assert len(added) == 1
    await coordinator.async_shutdown()


async def test_l06_the_sensor_of_a_mid_system(hass):
    coordinator, _client = _polling(
        hass,
        _text(COMPRESSOR_PATH, "off"),
        _text(f"{DHW}/charge", "stop"),
        _text(f"{DHW}/currentTemperatureLevel", "high"),
        _float(f"{DHW}/currentSetpoint", 25.0),
        _system_info(158),
    )
    entity = DhwHeatPumpStateSensor(coordinator)
    entity.hass = hass
    # Below 30 °C counts as off on a MID system, whatever the level says.
    assert entity.native_value == "off"
    coordinator.data.pop(SYSTEM_INFO)
    assert entity.native_value == "on"
    await coordinator.async_shutdown()


async def test_l06_no_sensor_without_a_heat_pump_or_hot_water(hass):
    for items in (
        (_text(f"{DHW}/charge", "stop"),),
        (_text(COMPRESSOR_PATH, "off"),),
    ):
        coordinator, _client = _polling(hass, *items)
        added: list = []
        track_dhw_state_sensor(
            SimpleNamespace(async_on_unload=lambda _item: None),
            coordinator,
            added.extend,
        )
        assert added == []
        await coordinator.async_shutdown()


# ------------------------------------------------------------------ L-10


def _result(bulk: str, fallback: str | None = None, *, discovered: bool = False):
    return DiscoveryPathDiagnostic(
        DiscoveryPathSource.OPTIONAL,
        bulk_result=bulk,
        fallback_result=fallback,
        discovered=discovered,
    )


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (
            {
                f"{ROOT}/cooling/controlType": _result("http_404"),
                f"{ROOT}/cooling/operationMode": _result("http_500"),
            },
            ("hc1",),
        ),
        (
            {
                f"{ROOT}/cooling/controlType": _result("http_500", "http_404"),
                f"{ROOT}/cooling/operationMode": _result("timeout", "http_500"),
                "/heatingCircuits/hc10/cooling/controlType": _result("http_404"),
                "/heatingCircuits/hc10/cooling/operationMode": _result("http_500"),
                "/heatingCircuits/hc2/cooling/controlType": _result("http_404"),
                "/heatingCircuits/hc2/cooling/operationMode": _result("http_500"),
            },
            ("hc1", "hc2", "hc10"),
        ),
        # A 404 of the control type alone: an older cooling, no notice.
        ({f"{ROOT}/cooling/controlType": _result("http_404")}, ()),
        (
            {
                f"{ROOT}/cooling/controlType": _result("http_404"),
                f"{ROOT}/cooling/operationMode": _result("ok", discovered=True),
            },
            (),
        ),
        (
            {
                f"{ROOT}/cooling/controlType": _result("http_500"),
                f"{ROOT}/cooling/operationMode": _result("http_500"),
            },
            (),
        ),
        (
            {
                f"{ROOT}/cooling/controlType": _result("ok", discovered=True),
                f"{ROOT}/cooling/operationMode": _result("http_500"),
            },
            (),
        ),
        ({}, ()),
    ],
)
def test_l10_the_answer_pattern(paths, expected):
    assert cooling_gateway_update.circuits_needing_update(paths) == expected
    assert cooling_gateway_update.diagnostics(paths) == {
        "update_required": bool(expected),
        "circuits": list(expected),
    }


def _issues(hass) -> list:
    registry = ir.async_get(hass)
    return [
        issue
        for (domain, key), issue in registry.issues.items()
        if domain == DOMAIN and key.startswith(cooling_gateway_update.ISSUE_KEY)
    ]


async def test_l10_the_repair_notice_comes_and_goes(hass):
    from custom_components.bosch_buderus_heating.diagnostics import (
        _gateway_diagnostics,
    )

    coordinator, _client = _polling(hass, _text(f"{ROOT}/operationMode", "auto"))
    coordinator.discovery_diagnostics.paths.update(
        {
            f"{ROOT}/cooling/controlType": _result("http_404"),
            f"{ROOT}/cooling/operationMode": _result("http_500"),
        }
    )
    coordinator._update_cooling_update_notice()
    (issue,) = _issues(hass)
    assert issue.translation_key == cooling_gateway_update.ISSUE_KEY
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_placeholders == {"circuits": "hc1"}
    assert "gateway-one" not in str(issue.translation_placeholders)
    report = _gateway_diagnostics(1, coordinator)
    assert report["cooling_gateway_update"] == {
        "update_required": True,
        "circuits": ["hc1"],
    }
    # Unchanged: nothing new.
    coordinator._update_cooling_update_notice()
    assert len(_issues(hass)) == 1
    # A later discovery without the pattern removes it.
    coordinator.discovery_diagnostics.paths[f"{ROOT}/cooling/operationMode"] = _result(
        "ok", discovered=True
    )
    coordinator._update_cooling_update_notice()
    assert _issues(hass) == []
    await coordinator.async_shutdown()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_l10_the_notice_through_a_real_discovery(
    hass, freezer: FrozenDateTimeFactory
):
    """A K40 entry set up through Home Assistant: the discovery itself
    records the 404 of the cooling control type and the server error of the
    cooling mode, the notice comes; a later discovery that reads the mode
    removes it."""
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.bosch_buderus_heating.diagnostics import (
        _gateway_diagnostics,
    )
    from tests.helpers.managed_runtime import wait_for_sources
    from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
    from tests.test_x40_golden import (
        GATEWAY_ID,
        k40_tree,
        managed_entry,
        source_of,
    )

    control, mode = f"{ROOT}/cooling/controlType", f"{ROOT}/cooling/operationMode"
    tree = k40_tree()
    assert control not in tree and mode not in tree
    cloud = RrcCloud(tree, forbidden=set(), missing_as_500=False)
    cloud.down[mode] = 500
    clock = Clock()
    gateway = Gateway(GATEWAY_ID, device_type="k40")
    entry = managed_entry(hass, gateway)
    with cloud_patches(cloud, clock, gateway):
        try:
            assert await hass.config_entries.async_setup(entry.entry_id)
            await wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            coordinator = source_of(entry)
            report = coordinator.discovery_diagnostics
            assert report.completed
            assert report.paths[control].bulk_result == "http_404"
            assert "http_500" in (
                report.paths[mode].bulk_result,
                report.paths[mode].fallback_result,
            )
            (issue,) = _issues(hass)
            assert issue.translation_placeholders == {"circuits": "hc1"}
            assert GATEWAY_ID not in repr(issue.translation_placeholders)
            assert _gateway_diagnostics(1, coordinator)["cooling_gateway_update"] == {
                "update_required": True,
                "circuits": ["hc1"],
            }
            # The gateway answers the mode again; the next discovery reads it.
            del cloud.down[mode]
            cloud.tree[mode] = _text(mode, "off", writable=True)
            assert coordinator.request_rescan() == "planned"
            for _ in range(2):
                clock.now += 60
                freezer.tick(timedelta(seconds=60))
                await coordinator.async_refresh()
                await hass.async_block_till_done()
            assert coordinator.discovery_diagnostics.paths[mode].discovered
            assert _issues(hass) == []
        finally:
            if entry.state is ConfigEntryState.LOADED:
                assert await hass.config_entries.async_unload(entry.entry_id)
                await hass.async_block_till_done()


# ------------------------------------------------------------------ L-11


def _mid_climate(hass, *items: Resource):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


async def test_l11_a_mid_controller_without_a_cooling_mode_cools_manually(hass):
    gateway, coordinator, entity = _mid_climate(
        hass, *readings(cooling=None), _system_info(158)
    )
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.hvac_modes == [HVACMode.COOL]
    assert entity.native_target_temperature == 24
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
    await entity.async_set_temperature(temperature=22.5)
    # The cooling setpoint alone, once; the mode is never written.
    assert [(item.path, item.value) for item in gateway.sent] == [
        (COOLING_SETPOINT, 22.5)
    ]
    assert gateway.write_count(path=COOLING_MODE) == 0
    assert coordinator.data[COOLING_SETPOINT].resource.value == 22.5


async def test_l11_without_a_mid_controller_the_heating_side_stays(hass):
    _gateway, _coordinator, entity = _mid_climate(
        hass, *readings(cooling=None), _system_info(240)
    )
    assert entity.hvac_mode != HVACMode.COOL


async def test_l11_a_reported_cooling_mode_wins_on_a_mid_system(hass):
    _gateway, _coordinator, entity = _mid_climate(
        hass, *readings(cooling="auto"), _system_info(158)
    )
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.native_target_temperature == 25


async def test_l11_an_invalid_cooling_mode_counts_as_manual(hass):
    gateway, _coordinator, entity = _mid_climate(
        hass,
        *readings(cooling="nonsense", cooling_options=("nonsense",)),
        _system_info(158),
    )
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.native_target_temperature == 24
    await entity.async_set_temperature(temperature=22.5)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (COOLING_SETPOINT, 22.5)
    ]


@pytest.mark.parametrize("category", ["write_not_confirmed", "http_403"])
async def test_l11_a_reported_cooling_mode_that_is_not_current_keeps_the_lock(
    hass, category
):
    """A cooling mode the gateway reports, only not current now, is no
    missing mode: no cooling target, nothing is written."""
    gateway, coordinator, entity = _mid_climate(
        hass, *readings(cooling="auto"), _system_info(158)
    )
    assert entity.native_target_temperature == 25
    snapshot = coordinator.data[COOLING_MODE]
    coordinator.data[COOLING_MODE] = replace(
        snapshot,
        available=False,
        freshness=Freshness.STALE,
        last_error_category=category,
        ended=True,
    )
    assert entity.native_target_temperature is None
    assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE
    assert entity.extra_state_attributes.get("circuit_side") == "cooling"
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=22.5)
    assert gateway.sent == []


@pytest.mark.parametrize(
    ("heat_cool", "cools"), [("cool", True), ("heat", False), ("heatCool", False)]
)
async def test_l11_an_idle_mid_circuit_that_only_cools(hass, heat_cool, cools):
    _gateway, _coordinator, entity = _mid_climate(
        hass,
        *readings(su_wi="off", heat_cool=heat_cool, cooling=None),
        _system_info(158),
    )
    assert (entity.extra_state_attributes.get("circuit_side") == "cooling") is cools


# ------------------------------------------------------------------ edges


def test_l05_a_program_point_that_is_no_number_and_a_missing_program():
    assert point_off("1,5") is False
    assert point_off("-") is False
    active, _program_item = _program("off")
    coordinator = _circuit(_mode("auto"), active)
    assert circuit_off(coordinator, ROOT, "auto", "heating", Trace()) is False


def test_l06_a_setpoint_in_another_unit_counts_as_missing():
    read = _reader(
        _text(f"{DHW}/charge", "stop"),
        _float(f"{DHW}/currentSetpoint", 25.0, unit="%"),
    )
    assert state(read, ROOTS, mid=True) == "unknown"
    read = _reader(
        _text(f"{DHW}/charge", "stop"), _text(f"{DHW}/currentSetpoint", "warm")
    )
    assert state(read, ROOTS, mid=True) == "unknown"


async def test_l01_without_a_plant_kind_the_heat_pump_rule(hass, monkeypatch):
    from custom_components.bosch_buderus_heating import burner_share

    def broken(_coordinator):
        raise ValueError("no plant kind")

    monkeypatch.setattr(burner_share, "hybrid_plant", broken)
    coordinator, _client = _polling(
        hass, _text(LIMITATION_PATH, "off"), _text(GUARD_PATH, "on")
    )
    entity = PowerLimitationTotalBinarySensor(coordinator)
    entity.hass = hass
    assert entity.is_on is True
    await coordinator.async_shutdown()


# ------------------------------------------- outages through real cycles


async def _real_cycle(coordinator: Any, freezer: FrozenDateTimeFactory) -> None:
    """One coordinator cycle a minute later, every reading due."""
    freezer.tick(timedelta(minutes=1))
    coordinator._next_update = {}
    await coordinator.async_refresh()


def _items_fail(gateway: ContractGateway, *paths: str) -> None:
    """These readings answer with a server error from now on (in the bulk
    request and alone); every other reading answers as usual."""
    bulk, single = gateway._bulk, gateway._single
    failing = set(paths)

    async def bulk_read(gateway_id: str, requested, **kwargs: Any):
        results = await bulk(gateway_id, requested, **kwargs)
        return tuple(
            BatchItemResult(
                gateway_id, item.path, 500, error=write_error(500, item.path)
            )
            if item.path in failing
            else item
            for item in results
        )

    async def single_read(gateway_id: str, path: str, **kwargs: Any):
        if path in failing:
            raise write_error(500, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resources_bulk.side_effect = bulk_read
    gateway.client.get_resource.side_effect = single_read


async def _cycles_for(
    coordinator: Any, freezer: FrozenDateTimeFactory, span: timedelta
) -> None:
    """Cycles every five minutes over ``span``."""
    end = dt_util.utcnow() + span
    while dt_util.utcnow() < end:
        freezer.tick(timedelta(minutes=4))
        await _real_cycle(coordinator, freezer)


async def _until_expired(
    coordinator: Any, freezer: FrozenDateTimeFactory, *paths: str
) -> None:
    """Cycles until the last good readings of ``paths``, held over their
    failures, are past their validity limit."""
    for path in paths:
        snapshot = coordinator.data[path]
        while True:
            limit = coordinator.validity_limit(snapshot)
            assert limit is not None
            if dt_util.utcnow() - snapshot.last_success > limit:
                break
            await _cycles_for(coordinator, freezer, timedelta(minutes=5))


async def _answers_again(
    coordinator: Any, gateway: ContractGateway, freezer: FrozenDateTimeFactory
) -> None:
    """The failed readings answer again; a reading paused after its server
    errors is read again after its pause."""
    gateway.client.get_resources_bulk.side_effect = gateway._bulk
    gateway.client.get_resource.side_effect = gateway._single
    await _cycles_for(coordinator, freezer, KNOWN_READING_PAUSE + timedelta(minutes=10))


async def _cloud_down(coordinator: Any, gateway: ContractGateway, freezer) -> None:
    """The cloud stops answering for half an hour of cycles."""
    gateway.client.get_resources_bulk.side_effect = TimeoutError("no answer")
    gateway.client.get_resource.side_effect = TimeoutError("no answer")
    await _cycles_for(coordinator, freezer, timedelta(minutes=30))


def _cycling(hass, *items: Resource):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    coordinator._rebuild_poll_groups()
    return gateway, coordinator


async def test_l01_through_real_coordinator_cycles(
    hass, freezer: FrozenDateTimeFactory
):
    gateway, coordinator = _cycling(
        hass,
        _text(LIMITATION_PATH, "off"),
        _text(GUARD_PATH, "off"),
        _text(DOMAIN_PATHS[3], "none"),
    )
    entity = PowerLimitationTotalBinarySensor(coordinator)
    entity.hass = hass
    await _real_cycle(coordinator, freezer)
    assert entity.available and entity.is_on is False
    gateway.state[GUARD_PATH] = _text(GUARD_PATH, "on")
    await _real_cycle(coordinator, freezer)
    assert entity.is_on is True
    # Only the power guard fails while the cycles succeed: its last "on"
    # stays shown within its validity, then it is no current reading any
    # more and the other readings decide.
    _items_fail(gateway, GUARD_PATH)
    await _real_cycle(coordinator, freezer)
    assert entity.is_on is True
    await _until_expired(coordinator, freezer, GUARD_PATH)
    assert coordinator.last_update_success
    assert entity.available and entity.is_on is False
    # The other readings fail as well: no current reading, unavailable.
    _items_fail(gateway, GUARD_PATH, LIMITATION_PATH, DOMAIN_PATHS[3])
    await _until_expired(coordinator, freezer, LIMITATION_PATH, DOMAIN_PATHS[3])
    assert not entity.available and entity.is_on is None
    # The readings answer again.
    await _answers_again(coordinator, gateway, freezer)
    assert entity.available and entity.is_on is True
    # The cloud stops answering: unavailable.
    await _cloud_down(coordinator, gateway, freezer)
    assert not entity.available
    await coordinator.async_shutdown()


async def test_l06_through_real_coordinator_cycles(
    hass, freezer: FrozenDateTimeFactory
):
    gateway, coordinator = _cycling(
        hass,
        _text(COMPRESSOR_PATH, "dhw"),
        _text(f"{DHW}/charge", "stop"),
        _text(f"{DHW}/currentTemperatureLevel", "off"),
    )
    entity = DhwHeatPumpStateSensor(coordinator)
    entity.hass = hass
    await _real_cycle(coordinator, freezer)
    assert entity.native_value == "heating_up"
    # Only the compressor status fails while the cycles succeed: its last
    # "dhw" stays shown within its validity, then the circuit decides.
    _items_fail(gateway, COMPRESSOR_PATH)
    await _real_cycle(coordinator, freezer)
    assert entity.native_value == "heating_up"
    await _until_expired(coordinator, freezer, COMPRESSOR_PATH)
    assert coordinator.last_update_success
    assert entity.native_value == "off"
    # The level fails as well: unknown.
    _items_fail(gateway, COMPRESSOR_PATH, f"{DHW}/currentTemperatureLevel")
    await _until_expired(coordinator, freezer, f"{DHW}/currentTemperatureLevel")
    assert coordinator.last_update_success
    assert entity.native_value == "unknown"
    await _answers_again(coordinator, gateway, freezer)
    assert entity.native_value == "heating_up"
    # The cloud stops answering: unavailable.
    await _cloud_down(coordinator, gateway, freezer)
    assert not entity.available
    await coordinator.async_shutdown()


# ------------------------------------------- inputs of the calculated values


@pytest.mark.parametrize("kind", ["l01", "l06"])
async def test_the_inputs_stay_read_while_the_calculated_value_is_shown(hass, kind):
    """O51: a reading only disabled entities show is read less often; the
    inputs of an enabled calculated value are not."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating import entity_use as use_module
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.test_entity_use import later

    if kind == "l01":
        items = (_text(LIMITATION_PATH, "off"), _text(GUARD_PATH, "off"))
        single, domain = GUARD_PATH, "binary_sensor"
    else:
        items = (
            _text(COMPRESSOR_PATH, "off"),
            _text(f"{DHW}/charge", "stop"),
            _text(f"{DHW}/currentTemperatureLevel", "off"),
        )
        single, domain = f"{DHW}/charge", "sensor"
    coordinator, _client = _polling(hass, *items)
    entry = coordinator.config_entry
    calculated = (
        PowerLimitationTotalBinarySensor(coordinator)
        if kind == "l01"
        else DhwHeatPumpStateSensor(coordinator)
    )
    assert single in use_module.entity_paths(calculated)
    reading = SimpleNamespace(
        unique_id=f"gateway-one:single:{kind}",
        coordinator=coordinator,
        entity_description=None,
        resource_path=single,
    )
    use = entity_use(hass, entry)
    use.note(domain, calculated)
    use.note("sensor", reading)
    registry = er.async_get(hass)
    shown = registry.async_get_or_create(
        domain, DOMAIN, calculated.unique_id, config_entry=entry
    )
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        reading.unique_id,
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    await later(hass)
    assert single not in use.disabled_paths("gateway-one")
    # Disabled like by default: its inputs count as unused again.
    registry.async_update_entity(
        shown.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
    )
    await later(hass)
    assert single in use.disabled_paths("gateway-one")
    await coordinator.async_shutdown()
