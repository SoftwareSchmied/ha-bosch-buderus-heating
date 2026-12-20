"""P72 (#157, #467): the readings an iCom gateway answers locally, from the
gateway's answer to the entity, for every reading of the list.

Each answer goes the way of the local access: the gateway's document is
parsed (``parse_resource``, as ``icom_source`` does), kept by the schedule
(``SupplementReadings``), handed to the coordinator as the local view does
(``icom_supplement_resources``), described (``build_sensor_descriptions``)
and shown by the sensor. Type, unit and write flag of each reading are those
two iCom heat pumps reported in their survey of the tree (identical on both;
the operating times in ``mins``). The values are made up: 0, null, negative
values, values outside the range and the markers of a state list.

Beside the value, the code the diagnostics give (``display``, P72) must say
"shown" exactly when the sensor shows a value.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.icom_supplements import (
    PRIMARY_PUMP,
    SupplementReadings,
    display,
    expand,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import (
    entity_enabled_by_default,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_p69_icom_supplements import _Selection

NOW = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
PERIOD = 300.0
FAST = "/heatingCircuits/hc1/fastHeatupFactor"

# path: (type, unit as reported, writable, a typical value). Type, unit and
# write flag as the gateways reported them; the values are made up.
READINGS: dict[str, tuple[str, str | None, bool, Any]] = {
    "/heatingCircuits/hc1/pumpModulation": ("floatValue", "%", False, 35.0),
    "/heatSources/applianceSupplyTemperature": ("floatValue", "C", False, 33.5),
    "/heatSources/supplyTemperatureSetpoint": ("floatValue", "C", False, 32.0),
    "/system/sensors/temperatures/switch": ("floatValue", "C", False, 31.5),
    "/heatingCircuits/hc1/status": ("stringValue", None, False, "ACTIVE"),
    "/dhwCircuits/dhw1/status": ("stringValue", None, False, "ACTIVE"),
    "/dhwCircuits/dhw1/workingTime": ("floatValue", "mins", False, 1500),
    "/dhwCircuits/dhw1/waterFlow": ("floatValue", "l/min", False, 6.5),
    "/heatSources/workingTime/centralHeating": ("floatValue", "mins", False, 4200),
    "/heatSources/workingTime/secondBurner": ("floatValue", "mins", False, 60),
    "/system/appliance/actualSupplyTemperature": ("floatValue", "C", False, 33.0),
    "/heatSources/burnerModulationSetpoint": ("floatValue", "%", False, 40.0),
    "/heatSources/powerSetpoint": ("floatValue", "%", False, 40.0),
    "/heatSources/fanSpeed_setpoint": ("floatValue", "rpm", False, 900),
    "/heatSources/nominalCHPower": ("floatValue", "kW", False, 9.0),
    "/heatSources/nominalDHWPower": ("floatValue", "kW", False, 9.0),
    "/heatSources/ChimneySweeper": ("stringValue", None, False, "off"),
    "/heatSources/hs1/actualModulation": ("floatValue", "%", False, 55.0),
    "/heatSources/hs1/flameStatus": ("stringValue", None, False, "off"),
    FAST: ("floatValue", "%", True, 20.0),
    "/heatingCircuits/hc1/temperatureRoomSetpoint": ("floatValue", "C", True, 21.0),
    "/system/minOutdoorTemp": ("floatValue", "C", True, -10.0),
    "/system/systemType": ("stringValue", None, False, "generic"),
    "/heatSources/energyMonitoring/consumption": ("floatValue", "kWh", True, 100.0),
    # P98 (#166): readings the cloud of two boilers and four iCom systems
    # offered without a name (type, unit and write flag as reported).
    "/heatingCircuits/hc1/supplyTemperatureSetpoint": ("floatValue", "C", False, 41.0),
    "/heatSources/actualPower": ("floatValue", "kW", False, 9.5),
    "/heatSources/actualCHPower": ("floatValue", "kW", False, 9.5),
    "/heatSources/actualDHWPower": ("floatValue", "kW", False, 0.0),
    "/heatSources/chimneyTemperature": ("floatValue", "C", False, 85.0),
    "/system/sensors/temperatures/hotWater_t2": ("floatValue", "C", False, 48.5),
    "/heatSources/burnerPowerSetpoint": ("floatValue", "kW", False, 12.0),
    "/heatSources/gasAirPressure": ("floatValue", "Pascal", False, 250.0),
    "/heatSources/energyMonitoring/tankLevel": ("floatValue", "kWh", True, 8000.0),
    "/heatSources/energyMonitoring/minTankLevel": ("floatValue", "kWh", True, 1000.0),
    "/heatSources/energyMonitoring/maxTankLevel": ("floatValue", "kWh", True, 15000.0),
    "/heatSources/energyMonitoring/correctionFactor": ("floatValue", " ", True, 1.0),
    "/heatSources/energyMonitoring/startDateTime": (
        "stringValue",
        None,
        True,
        "2026-01-01T00:00:00",
    ),
    # GA96 (Q2): the installer access and logging of the gateway, shown as
    # they are reported (the values are made up).
    "/gateway/instAccess": ("stringValue", None, False, "off"),
    "/gateway/instWriteAccess": ("stringValue", None, False, "off"),
    "/gateway/logging/userAcceptance": ("stringValue", None, False, "on"),
}
# The holiday state each circuit reports: a binary sensor of its own, not a
# sensor of this list.
HOLIDAY = {
    "/heatingCircuits/hc1/holidayMode/activated",
    "/dhwCircuits/dhw1/holidayMode/activated",
}
NUMBERS = [path for path, row in READINGS.items() if row[0] == "floatValue"]
TEXTS = [path for path, row in READINGS.items() if row[0] == "stringValue"]
RUNTIMES = [path for path in NUMBERS if READINGS[path][1] == "mins"]
# The unit, device class and state class of each unit as reported.
SHAPES = {
    "%": ("%", None, "measurement"),
    "C": ("°C", "temperature", "measurement"),
    "mins": ("h", "duration", "total_increasing"),
    "min": ("h", "duration", "total_increasing"),
    "l/min": ("L/min", "volume_flow_rate", "measurement"),
    "rpm": ("rpm", None, "measurement"),
    "kW": ("kW", "power", "measurement"),
    "kWh": ("kWh", "energy", None),
    "Pascal": ("Pa", "pressure", "measurement"),
    # No unit (a blank one): a number without a unit.
    " ": (None, None, "measurement"),
    None: (None, None, None),
}


def _document(path: str, value: Any, *, unit: Any = ..., **extra: Any) -> dict:
    kind, reported, writable, _ = READINGS[path]
    document: dict[str, Any] = {
        "id": path,
        "type": kind,
        "writeable": int(writable),
        "recordable": 0,
        "value": value,
    }
    unit = reported if unit is ... else unit
    if unit is not None:
        document["unitOfMeasure"] = unit
    document.update(extra)
    return document


def _shown(hass, document: dict) -> tuple[Any, ...]:
    """The way of one answer: parser, schedule, local view, description,
    sensor. Returns the descriptions, availability, value, attributes and
    the code of the diagnostics."""
    path = document["id"]
    resource = parse_resource(document, path=path)
    readings = SupplementReadings()
    readings.plan({path: PERIOD}, 0.0)
    readings.answered(path, resource, 0.0, NOW)
    current = readings.current(PERIOD)
    (diagnostics,) = readings.diagnostics(PERIOD)
    item = current[path]
    snapshot = ResourceSnapshot(
        item.resource,
        True,
        item.observed_at,
        item.observed_at,
        source=SnapshotSource.LOCAL,
        freshness=Freshness.FRESH,
    )
    coordinator = contract_coordinator(hass, ContractGateway(), device_type="icom")
    coordinator.local_selection = _Selection({path: snapshot})
    assert coordinator.icom_supplement_resources() == {path: item.resource}
    descriptions = build_sensor_descriptions(
        coordinator.icom_supplement_resources(), icom=True
    )
    code = display(item.resource)
    assert diagnostics["display"] == code
    if len(descriptions) != 1:
        return descriptions, None, None, None, code
    sensor = BoschBuderusSensor(coordinator, descriptions[0])
    sensor.hass = hass
    return (
        descriptions,
        sensor.available,
        sensor.native_value,
        sensor.extra_state_attributes,
        code,
    )


def test_the_list_holds_the_40_readings() -> None:
    paths = set(expand({"hc": ("hc1",), "dhw": ("dhw1",), "hs": ("hs1",)}))
    assert paths - {PRIMARY_PUMP} - HOLIDAY == set(READINGS)
    assert paths >= HOLIDAY
    assert len(READINGS) == 40


@pytest.mark.parametrize("path", list(READINGS))
async def test_each_reading_gives_one_entity_with_its_value(hass, path) -> None:
    kind, unit, _, value = READINGS[path]
    descriptions, available, shown, _, code = _shown(hass, _document(path, value))
    (description,) = descriptions
    assert available is True
    assert code == "shown"
    assert (
        description.native_unit_of_measurement,
        description.device_class,
        description.state_class,
    ) == SHAPES[unit]
    assert not description.value_kind.startswith("unknown_")
    assert description.entity_registry_enabled_default is entity_enabled_by_default(
        path
    )
    if kind == "stringValue":
        assert shown == value
    elif unit == "mins":
        assert shown == pytest.approx(value / 60)
    else:
        assert shown == pytest.approx(value)


@pytest.mark.parametrize("unit", ["mins", "min"])
@pytest.mark.parametrize("value", [0, 0.0, 1, 59, 60, 600_000])
@pytest.mark.parametrize("path", RUNTIMES)
async def test_an_operating_time_is_shown_in_hours(hass, path, value, unit) -> None:
    """0 stays 0 h: the integration shows what the gateway reports."""
    _, available, shown, _, code = _shown(hass, _document(path, value, unit=unit))
    assert available is True and code == "shown"
    assert shown == pytest.approx(value / 60)


def _expected(path: str, value: Any) -> str:
    """The code a made-up number gives by the rules of its unit."""
    unit = READINGS[path][1]
    if value is None:
        return "null"
    if unit in ("%", "mins") and value < 0:
        return "negative"
    # A flue gas temperature has no plausible range (reading_placeholders).
    if unit == "C" and "chimney" not in path and not -100 <= value <= 200:
        return "out_of_range"
    return "shown"


@pytest.mark.parametrize(
    "value", [-1, -0.5, 0, 0.0, 1, 50, 100, 101, 255, 65535, -150, None]
)
@pytest.mark.parametrize("path", NUMBERS)
async def test_a_number_is_shown_or_unknown_with_its_code(hass, path, value) -> None:
    _, available, shown, _, code = _shown(hass, _document(path, value))
    assert available is True
    assert code == _expected(path, value)
    assert (shown is not None) is (code == "shown")


@pytest.mark.parametrize("path", NUMBERS)
async def test_the_markers_of_the_state_list_are_no_reading(hass, path) -> None:
    off = _shown(hass, _document(path, 7, state=[{"off": 7}]))
    assert off[2] is None and off[4] == "off_marker"
    assert off[3] == {"reported_state": "off"}
    for marker in ("invalid", "short", "open", "overflow", "underflow"):
        error = _shown(hass, _document(path, 9, state=[{marker: 9}]))
        assert error[2] is None and error[4] == "error_marker", marker
    # Another value than the marker stays a reading.
    other = _shown(hass, _document(path, 8, state=[{"invalid": 9}, {"off": 7}]))
    assert other[2] is not None and other[4] == "shown"


@pytest.mark.parametrize("path", TEXTS)
async def test_a_text_without_a_value_is_unknown(hass, path) -> None:
    _, available, shown, _, code = _shown(hass, _document(path, None))
    assert available is True and shown is None and code == "null"


@pytest.mark.parametrize(
    ("label", "value", "state", "code"),
    [
        ("plain 0", 0, None, "shown"),
        ("plain 50", 50, None, "shown"),
        ("plain 255", 255, None, "shown"),
        ("negative", -1, None, "negative"),
        ("null", None, None, "null"),
        ("off marker", -1, [{"off": -1}], "off_marker"),
        ("error marker", 255, [{"invalid": 255}], "error_marker"),
        ("not available, not the pressure", 0, [{"na": 0}], "shown"),
    ],
)
async def test_the_fast_heatup_factor(hass, label, value, state, code) -> None:
    """#157: the reading showed unknown; one of these codes tells why."""
    extra = {} if state is None else {"state": state}
    _, available, shown, _, found = _shown(hass, _document(FAST, value, **extra))
    assert available is True, label
    assert found == code, label
    assert (shown is not None) is (code == "shown"), label


@pytest.mark.parametrize(
    ("path", "kind", "unit", "value", "code"),
    [
        (FAST, "floatValue", "kW", 50, "unit_mismatch"),
        (FAST, "stringValue", None, "50", "type_mismatch"),
        (
            "/heatSources/workingTime/centralHeating",
            "floatValue",
            "kWh",
            10,
            "unit_mismatch",
        ),
        ("/heatingCircuits/hc1/status", "floatValue", None, 1, "type_mismatch"),
        ("/system/minOutdoorTemp", "floatValue", None, -10, "unit_mismatch"),
    ],
)
async def test_another_shape_gives_no_entity(
    hass, path, kind, unit, value, code
) -> None:
    document = _document(path, value, unit=unit)
    document["type"] = kind
    descriptions, *_, found = _shown(hass, document)
    assert descriptions == ()
    assert found == code


async def test_the_diagnostics_never_hold_a_value(hass) -> None:
    readings = SupplementReadings()
    readings.plan(dict.fromkeys(READINGS, PERIOD), 0.0)
    for number, path in enumerate(READINGS):
        kind = READINGS[path][0]
        value = f"T{number}X" if kind == "stringValue" else 20.375 + number
        resource = parse_resource(_document(path, value), path=path)
        readings.answered(path, resource, 0.0, NOW)
    found = readings.diagnostics(1.0)
    assert {item["display"] for item in found} == {"shown"}
    text = repr(found)
    for number in range(len(READINGS)):
        assert f"T{number}X" not in text
        assert str(20.375 + number) not in text
