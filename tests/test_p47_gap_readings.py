"""X123: names, units and defaults for the cloud readings of the gap analysis.

Discovery asks these readings since 0.9.3-beta.8, also below a directory
the cloud refuses. Before, a reading that answered became a disabled
diagnostic sensor without a name ("Target Supply Temp"). Each now has a
reviewed name in every language, the shape its value must have and its
default enablement; a reading in another shape gives no entity at all, as
for every reviewed reading. The unique ID stays the one the reading had, so
a registered entity keeps its settings and history.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.bosch_buderus_heating import i18n
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    APP_READ_PLAN_CLOUD_FRIENDLY,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    GAP_READINGS,
    CapabilityMaturity,
    PollGroup,
    capability_maturity,
    entity_enabled_by_default,
    poll_group,
    resource_name,
    supports_entity,
    unknown_entity_kind,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions

MODULATION = "/heatSources/additionalHeater/powerElecActualModulation"
FALLBACK = "/heatSources/fallbackOperation/status"
CONTROL_TYPE = "/heatSources/hybrid/controlType"
HEADER = "/heatSources/hybrid/llhTemperature"
ODU_PRESSURE = "/heatSources/hybrid/oduSystemPressure"
TARGET = "/heatingCircuits/hc1/targetSupplyTemp"
FLOW_SETPOINT = "/heatingCircuits/hc2/heatingFlowSetpoint"
# P69 (#157): the pump at the heat source of an iCom heat pump.
PRIMARY_PUMP = "/heatSources/CHpumpModulation"
PATHS = (
    MODULATION,
    FALLBACK,
    CONTROL_TYPE,
    HEADER,
    ODU_PRESSURE,
    TARGET,
    FLOW_SETPOINT,
    PRIMARY_PUMP,
)
# The default of each (P47 recommendation: what a plant shows as operating
# value is enabled, the setting of the hybrid control is not).
ENABLED = {
    MODULATION: True,
    FALLBACK: True,
    CONTROL_TYPE: False,
    HEADER: True,
    ODU_PRESSURE: True,
    TARGET: True,
    FLOW_SETPOINT: True,
    PRIMARY_PUMP: True,
}


def _number(
    path: str, value: float = 35.5, unit: str | None = "C", kind: str = "floatValue"
) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=kind, unit=unit),
    )


def _text(path: str, value: str = "off") -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def _reading(path: str):
    (reading,) = (item for item in GAP_READINGS if _matches(item, path))
    return reading


def _matches(reading, path: str) -> bool:
    return re.fullmatch(reading.pattern, path) is not None


def _only(resource: Resource):
    (description,) = build_sensor_descriptions({resource.path: resource})
    return description


# ------------------------------------------------------------ the catalog


def test_every_reading_of_the_gap_list_is_reviewed() -> None:
    assert len(GAP_READINGS) == len(PATHS)
    for path in PATHS:
        reading = _reading(path)
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
        assert entity_enabled_by_default(path) is reading.enabled is ENABLED[path]
    # The pattern of a circuit reading takes exactly one circuit.
    assert not _matches(_reading(TARGET), "/heatingCircuits/hc1/x/targetSupplyTemp")
    assert not _matches(_reading(TARGET), "/heatingCircuits//targetSupplyTemp")


@pytest.mark.parametrize("path", PATHS)
def test_a_reading_has_its_name_in_every_language(path: str) -> None:
    german, english = _reading(path).names
    assert resource_name(path, language="de") == german
    assert resource_name(path, language="en") == english
    for language in i18n.CATALOGS:
        assert english in i18n.CATALOGS[language], (language, english)
        assert resource_name(path, language=language) == localize(
            language, german, english
        )
    # Not the name made from the path any more.
    assert resource_name(path, language="en") != path.rsplit("/", 1)[-1]


def test_the_names_are_their_own() -> None:
    """No reading shares its name with another one of the list or with the
    readings next to it (supply temperature, system pressure, modulation)."""
    names = [reading.names for reading in GAP_READINGS]
    assert len({english for _, english in names}) == len(names)
    assert len({german for german, _ in names}) == len(names)
    neighbours = (
        "/heatingCircuits/hc1/actualSupplyTemperature",
        "/heatingCircuits/hc1/maxFlowTemp",
        "/heatSources/systemPressure",
        "/heatSources/actualModulation",
        "/heatSources/eHeater/powerElecActual",
        "/heatSources/currentEmergencyMode",
        "/heatSources/hybrid/controlStrategy",
    )
    for language in i18n.LANGUAGES:
        own = {resource_name(path, language=language) for path in PATHS}
        assert len(own) == len(PATHS), language
        assert not own & {resource_name(p, language=language) for p in neighbours}


# ------------------------------------------------------------ the entities


@pytest.mark.parametrize(
    ("resource", "unit", "device_class"),
    [
        (_number(MODULATION, 40, "%", "integerValue"), "%", None),
        (_number(MODULATION, 40.0, "%"), "%", None),
        (_number(HEADER, 41.5, "°C"), "°C", "temperature"),
        (_number(HEADER, 41.5, "C"), "°C", "temperature"),
        (_number(ODU_PRESSURE, 1.6, "bar"), "bar", "pressure"),
        (_number(ODU_PRESSURE, 1.6, "Bar"), "bar", "pressure"),
        (_number(TARGET, 34.0, "C"), "°C", "temperature"),
        (_number(TARGET, 34, "°C", "integerValue"), "°C", "temperature"),
        (_number(FLOW_SETPOINT, 38.0, "C"), "°C", "temperature"),
    ],
    ids=lambda item: item.path if isinstance(item, Resource) else str(item),
)
def test_a_number_becomes_a_named_measurement(resource, unit, device_class) -> None:
    description = _only(resource)
    assert not description.value_kind.startswith("unknown_")
    assert description.name == _reading(resource.path).names[0]
    assert description.native_unit_of_measurement == unit
    assert description.device_class == device_class
    assert description.state_class == "measurement"
    assert description.entity_category == "diagnostic"
    assert description.entity_registry_enabled_default is ENABLED[resource.path]


@pytest.mark.parametrize("path", [FALLBACK, CONTROL_TYPE])
def test_a_text_shows_as_reported(path: str) -> None:
    """The values are not known: the text as reported, also without a list
    of allowed values (before such a text gave no entity at all)."""
    resource = _text(path, "inactive")
    assert unknown_entity_kind(resource) is None
    description = _only(resource)
    assert description.value_kind == "value"
    assert description.device_class is None and description.options is None
    assert description.name == _reading(path).names[0]
    assert description.entity_registry_enabled_default is ENABLED[path]


def test_the_unique_id_stays_the_one_of_the_unnamed_reading() -> None:
    """A registered entity of the unnamed reading continues as the named one
    (same unique ID); Home Assistant keeps its settings and history."""
    assert _only(_number(TARGET)).unique_key == "heatingCircuits:hc1:targetSupplyTemp"
    assert _only(_number(HEADER)).unique_key == "heatSources:hybrid:llhTemperature"
    assert _only(_text(FALLBACK)).unique_key == "heatSources:fallbackOperation:status"


def test_the_poll_groups() -> None:
    """Operating values and the two supply targets of a circuit with the fast
    group (P47B, decision 38 B), the setting of the hybrid control with the
    slow one."""
    assert poll_group(_number(MODULATION, 40, "%")) is PollGroup.FAST
    assert poll_group(_text(FALLBACK)) is PollGroup.FAST
    assert poll_group(_number(HEADER)) is PollGroup.FAST
    assert poll_group(_number(ODU_PRESSURE, 1.6, "bar")) is PollGroup.FAST
    assert poll_group(_number(FLOW_SETPOINT)) is PollGroup.FAST
    assert poll_group(_number(TARGET)) is PollGroup.FAST
    assert poll_group(_text(CONTROL_TYPE)) is PollGroup.SLOW


def _writable(resource: Resource) -> Resource:
    return replace(resource, metadata=replace(resource.metadata, writable=True))


@pytest.mark.parametrize("circuit", ["hc1", "hc2", "hc4"])
@pytest.mark.parametrize("writable", [False, True])
@pytest.mark.parametrize(
    "context",
    [{}, {"rrc_plant": True}, {"icom": True}],
    ids=["heat_pump", "rrc", "icom"],
)
def test_the_supply_target_is_read_with_the_heating_supply_setpoint(
    circuit: str, writable: bool, context: dict[str, bool]
) -> None:
    """P47B: the target supply temperature of a circuit is polled in the
    group of its heating supply setpoint (every minute; with the controls
    where both are reported writable), not with the slow readings."""
    target = _number(f"/heatingCircuits/{circuit}/targetSupplyTemp", 34.0)
    setpoint = _number(f"/heatingCircuits/{circuit}/heatingFlowSetpoint", 34.0)
    if writable:
        target, setpoint = _writable(target), _writable(setpoint)
    group = poll_group(setpoint, **context)
    assert group is (PollGroup.CONTROL if writable else PollGroup.FAST)
    assert poll_group(target, **context) is group


def test_the_supply_target_is_read_every_minute() -> None:
    """The fast group reads every 60 s (120 s with the cloud-friendly
    profile): 56 (28) more reads an hour per circuit than the slow group."""
    target = poll_group(_number(TARGET))
    assert APP_READ_PLAN.intervals[target] == timedelta(seconds=60)
    assert APP_READ_PLAN_CLOUD_FRIENDLY.intervals[target] == timedelta(minutes=2)


# ------------------------------------------------- another shape: no entity


@pytest.mark.parametrize(
    "resource",
    [
        # A modulation in watts would show a power as a percentage.
        _number(MODULATION, 1500.0, "W"),
        _number(MODULATION, 40.0, None),
        _number(HEADER, 41.5, "%"),
        _number(HEADER, 41.5, None),
        _number(ODU_PRESSURE, 1.6, "C"),
        _number(TARGET, 34.0, "K"),
        _number(FLOW_SETPOINT, 38.0, None),
        _text(TARGET, "34"),
        _number(FALLBACK, 1.0, None),
        _number(CONTROL_TYPE, 2.0, None),
    ],
    ids=lambda item: f"{item.path}-{item.metadata.resource_type}-{item.metadata.unit}",
)
def test_a_reading_in_another_shape_gives_no_entity(resource: Resource) -> None:
    """The schema guard: no entity, not even the unnamed one, and the path is
    read once an hour so a corrected answer of a later firmware is seen."""
    assert not supports_entity(resource)
    assert unknown_entity_kind(resource) is None
    assert build_sensor_descriptions({resource.path: resource}) == ()
    assert poll_group(resource) is PollGroup.HOURLY


def test_a_fahrenheit_temperature_is_accepted() -> None:
    """A temperature schema in °C takes °F as well (shown converted)."""
    assert supports_entity(_number(TARGET, 95.0, "F"))
    assert supports_entity(_number(HEADER, 105.0, "°F"))
