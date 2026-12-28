"""G2: local readings of further circuits and heat pumps, names and texts.

- The signals of heating circuit 1, hot water circuit 1 and heat pump 1 have
  the same definitions for further circuits and heat pumps (HC2 to HC4, DHW2,
  HP2 and more): same form and default activation, named in their group.
  Those of circuit 1, hot water 1 and heat pump 1 stay as they were.
- Eight signals and the documented readings with a meaning in the
  specification have names instead of their signal ID or path.
- Free text becomes a disabled diagnostic text entity (decision 3 B);
  identifiers and private paths never do.
- Renamed readings keep their entity IDs (N15).
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    _enable_promoted_local_only,
    entity_id_names,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_only import (
    CONTROLLER_SIGNALS,
    FLAG,
    FLOW,
    GENERIC,
    HUMIDITY,
    NUMBERED_SIGNALS,
    PERCENT,
    PRESSURE,
    STATE,
    TEMPERATURE,
    TEXT,
    definition_for,
    diagnostic,
    entity_name,
    group_path_for,
    named_after_094,
    named_spec,
    native_value,
    state_class,
)
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
    local_only_unique_id,
)
from custom_components.bosch_buderus_heating.local_plant_view import (
    build_local_plant_view,
    local_reading,
    local_sensor,
)
from custom_components.bosch_buderus_heating.pointt.models import Resource
from tests.ha_test_helpers import MockConfigEntry
from tests.test_c7_signals import answer, entity, shown, signal
from tests.test_device import _coordinator

DASH = " \N{EN DASH} "
_FAMILIES = (
    ("HC1", "HC", "/heatingCircuits/hc{}"),
    ("DHW1", "DHW", "/dhwCircuits/dhw{}"),
    ("HP1", "HP", "/heatSources/hs{}"),
)


def _signal_id(definition) -> str:
    """The signal path of a definition without groups (its escaped ID)."""
    return re.sub(r"\\(.)", r"\1", definition.pattern.pattern)


def _first_ones():
    """Definitions of heating circuit 1, hot water 1 and heat pump 1."""
    for definition in CONTROLLER_SIGNALS:
        if definition.pattern.groups:
            continue
        path = _signal_id(definition)
        for token, numbered, group in _FAMILIES:
            if token in path:
                yield definition, path, token, numbered, group
                break


FIRST = list(_first_ones())


def test_all_signals_of_the_first_circuit_and_heat_pump_are_numbered() -> None:
    # Heating circuit 1: the nine of GA095 and the seven named in G2; hot
    # water 1: two; heat pump 1: the 43 of GA095 without the definition of the
    # two permitted limits named by their whole ID (numbered in place).
    tokens = [token for _, _, token, _, _ in FIRST]
    counts = (tokens.count("HC1"), tokens.count("DHW1"), tokens.count("HP1"))
    assert counts == (16, 2, 42)
    assert len(NUMBERED_SIGNALS) == len(FIRST)


@pytest.mark.parametrize("number", [2, 3, 4, 12])
@pytest.mark.parametrize(
    ("definition", "path", "token", "numbered", "group"),
    FIRST,
    ids=[path for _, path, _, _, _ in FIRST],
)
def test_a_further_circuit_or_heat_pump_has_the_same_definition(
    definition, path, token, numbered, group, number
) -> None:
    other = path.replace(token, f"{numbered}{number}", 1)
    found = definition_for(other)
    assert found is not None and found.key != "signal", other
    assert found is not definition
    assert found.key != definition.key
    assert found.key.endswith("_signal") == definition.key.endswith("_signal")
    for field in (
        "kind",
        "enabled",
        "translation_key",
        "options",
        "default_unit",
        "suggested_unit",
        "counter",
        "on_states",
        "flag_only",
        "reported_states",
    ):
        assert getattr(found, field) == getattr(definition, field), (other, field)
    assert diagnostic(found) == diagnostic(definition)
    assert group_path_for(found, other) == group.format(number)
    # The first one keeps its definition, group and key.
    assert definition_for(path) is definition
    assert group_path_for(definition, path) == definition.group_path
    # The unique ID comes from the path, as for every local-only reading.
    assert local_only_unique_id("gw", other) == (
        "gw:local_only:" + other.strip("/").replace("/", ":")
    )


@pytest.mark.parametrize(
    "path",
    [
        "/signals/SC.HC0.FlowTempSetp",
        "/signals/SC.HC01.FlowTempSetp",
        "/signals/SC.HCX.FlowTempSetp",
        "/signals/SRC.CUHP.HP0.CompressorStatus",
        "/signals/SC.DHW0.HolidayModeNew",
    ],
)
def test_no_number_zero_or_leading_zero(path) -> None:
    assert definition_for(path).key == "signal"


def test_the_first_ones_keep_their_keys() -> None:
    expected = {
        "/signals/SC.HC1.FlowTempSetp": "circuit_1_supply_setpoint_signal",
        "/signals/SRC.HC1.FlowCtrl.PumpVolumeFlow": "circuit_1_volume_flow",
        "/signals/SRC.CUHP.CH.HC1PumpRelay": "circuit_1_pump_relay",
        "/signals/SC.DHW1.HolidayModeNew": "dhw_holiday_mode_signal",
        "/signals/SRC.CUHP.HP1.CompressorStatus": "compressor_status",
        "/signals/SRC.CUHP.HP1.Stats.CompressorCH": "compressor_run_time_heating",
        "/signals/SRC.CUHP.HP1.DHWValve": "dhw_valve",
    }
    for path, key in expected.items():
        assert definition_for(path).key == key, path
    assert definition_for("/signals/SC.HC2.FlowTempSetp").key == (
        "circuit_n_supply_setpoint_signal"
    )
    assert definition_for("/signals/SC.DHW2.HolidayModeNew").key == (
        "dhw_n_holiday_mode_signal"
    )
    assert definition_for("/signals/SRC.CUHP.HP2.CompressorStatus").key == (
        "heat_pump_n_compressor_status"
    )
    permitted = "/signals/SRC.CUHP.HP2.HighestPermittedTemp"
    assert definition_for(permitted).key == "permitted_limit_signal"


@pytest.mark.parametrize(
    ("path", "german", "english"),
    [
        ("/signals/SRC.HC2.FlowCtrl.PumpVolumeFlow", "Volumenstrom", "Flow rate"),
        (
            "/signals/SRC.CUHP.CH.HC3PumpRelay",
            "Heizkreispumpe (Relais)",
            "Heating circuit pump (relay)",
        ),
        ("/signals/SRC.HC4.FlowCtrl.PumpRequest", "Pumpenanforderung", "Pump request"),
        (
            "/signals/SRC.CUHP.CH.HC2PumpSpeed",
            "Drehzahl Heizkreispumpe",
            "Heating circuit pump speed",
        ),
        (
            "/signals/SC.HC2.FlowTempSetp",
            "Vorlauf-Sollwert (Signal)",
            "Supply setpoint (signal)",
        ),
        ("/signals/SC.DHW2.HolidayModeNew", "Urlaubsmodus", "Holiday mode"),
        (
            "/signals/SC.DHW2.SD.ExtraActive",
            "Extra aktiv (Sollwertbildung)",
            "Extra active (setpoint logic)",
        ),
        (
            "/signals/SRC.CUHP.HP2.CompressorStatus",
            "Kompressor läuft (Wärmepumpensignal)",
            "Compressor running (heat pump signal)",
        ),
        (
            "/signals/SC.HC2.DewPointTemperature",
            "Taupunkttemperatur",
            "Dew point temperature",
        ),
    ],
)
def test_names_of_further_circuits_and_heat_pumps(path, german, english) -> None:
    definition = definition_for(path)
    assert entity_name(definition, path, "de") == german
    assert entity_name(definition, path, "en") == english
    # Another language has a text of its own.
    assert entity_name(definition, path, "cs") not in ("", english, german)


@pytest.mark.parametrize(
    ("language", "path", "name"),
    [
        (
            "de",
            "/signals/SC.HC2.FlowTempSetp",
            f"Heizkreis 2{DASH}Vorlauf-Sollwert (Signal)",
        ),
        (
            "en",
            "/signals/SRC.HC3.FlowCtrl.PumpVolumeFlow",
            f"Heating circuit 3{DASH}Flow rate",
        ),
        ("de", "/signals/SC.DHW2.HolidayModeNew", f"Warmwasser 2{DASH}Urlaubsmodus"),
        (
            "de",
            "/signals/SC.HC1.DewPointTemperature",
            f"Heizkreis 1{DASH}Taupunkttemperatur",
        ),
    ],
)
def test_entities_are_named_in_the_group_of_their_number(
    hass: HomeAssistant, language, path, name
) -> None:
    hass.config.language = language
    coordinator = _coordinator(hass)
    sensor = BoschBuderusLocalOnlySensor(coordinator, path, definition_for(path))
    assert sensor.name == name
    assert sensor.unique_id == "gateway-one:local_only:" + path.strip("/").replace(
        "/", ":"
    )


_HEAT_SOURCES = {
    "nothing read yet": (),
    "only heat source 1 known": (
        Resource("/heatSources/hs1/heatPumpType", "air_water", True),
    ),
    "both heat pumps known": (
        Resource("/heatSources/hs1/heatPumpType", "air_water", True),
        Resource("/heatSources/hs2/heatPumpType", "air_water", True),
    ),
    "type of heat source 2 known": (
        Resource("/heatSources/hs1/type", "heatpump", True),
        Resource("/heatSources/hs2/type", "heatpump", True),
    ),
}


@pytest.mark.parametrize("known", list(_HEAT_SOURCES), ids=list(_HEAT_SOURCES))
@pytest.mark.parametrize(
    ("language", "path", "name"),
    [
        (
            "en",
            "/signals/SRC.CUHP.HP2.DripPanTemp",
            f"Heat pump 2{DASH}Drip pan temperature (TA4)",
        ),
        (
            "de",
            "/signals/SRC.CUHP.HP2.DripPanTemp",
            f"Wärmepumpe 2{DASH}Kondensatwannentemperatur (TA4)",
        ),
        (
            "en",
            "/signals/SRC.CUHP.HP3.CompressorStatus",
            f"Heat pump 3{DASH}Compressor running (heat pump signal)",
        ),
    ],
)
def test_a_further_heat_pump_is_named_whatever_was_read_before(
    hass: HomeAssistant, known, language, path, name
) -> None:
    # m20: the name, and so the entity ID Home Assistant forms when it first
    # registers the entity, never depends on whether the heat source's type
    # had been read by then.
    hass.config.language = language
    coordinator = _coordinator(hass, resources=_HEAT_SOURCES[known])
    sensor = BoschBuderusLocalOnlySensor(coordinator, path, definition_for(path))
    assert sensor.name == name


def test_a_second_heat_pump_is_named_after_its_heat_source(
    hass: HomeAssistant,
) -> None:
    hass.config.language = "en"
    coordinator = _coordinator(hass)
    first = "/signals/SRC.CUHP.HP1.DripPanTemp"
    second = "/signals/SRC.CUHP.HP2.DripPanTemp"
    one = BoschBuderusLocalOnlySensor(coordinator, first, definition_for(first))
    two = BoschBuderusLocalOnlySensor(coordinator, second, definition_for(second))
    name = "Drip pan temperature (TA4)"
    assert one.name == f"System{DASH}{name}"  # as before
    assert two.name == f"Heat pump 2{DASH}{name}"
    assert two.name != one.name
    assert two.entity_registry_enabled_default is True


# B2: the readings of heat source 2 or a further one named in the group of
# their path: documented ones, a reviewed one and a generic one.
FURTHER_HEAT_SOURCE_READINGS = [
    ("/heatSources/hs2/brineCircuit/pressure", "2"),
    ("/heatSources/hs2/safetyBoard/status", "2"),
    ("/heatSources/hs2/returnFlowTemp", "2"),
    ("/heatSources/hs2/pumpVolumeFlow", "2"),
    ("/heatSources/hs2/brineCircuit/collectorInflowTemp", "2"),
    ("/heatSources/hs6/brineCircuit/pressure", "6"),
]


def _reading_sensor(coordinator, path: str) -> BoschBuderusLocalOnlySensor:
    """The local-only sensor of a reading: reviewed, documented or generic."""
    definition = definition_for(path) or named_spec(path)
    if definition is None:
        sensor, reason = local_sensor(answer(path, 1.5, unit="C"))
        assert sensor is not None, reason
        assert sensor.definition.key == "spec"
        definition = sensor.definition
    return BoschBuderusLocalOnlySensor(coordinator, path, definition)


@pytest.mark.parametrize("known", list(_HEAT_SOURCES), ids=list(_HEAT_SOURCES))
@pytest.mark.parametrize(
    ("language", "label"), [("en", "Heat pump"), ("de", "Wärmepumpe")]
)
@pytest.mark.parametrize(("path", "number"), FURTHER_HEAT_SOURCE_READINGS)
def test_a_reading_of_a_further_heat_pump_is_named_whatever_was_read_before(
    hass: HomeAssistant, known, language, label, path, number
) -> None:
    # B2: like its signals (m20), never "Heat generator 2" while the type of
    # the heat source is not read yet: the entity ID of a new installation
    # does not depend on the order of the reads.
    hass.config.language = language
    coordinator = _coordinator(hass, resources=_HEAT_SOURCES[known])
    sensor = _reading_sensor(coordinator, path)
    name = entity_name(sensor._definition, path, language)
    assert sensor.name == f"{label} {number}{DASH}{name}"
    if number == "2":
        signal_path = "/signals/SRC.CUHP.HP2.DripPanTemp"
        signal_sensor = BoschBuderusLocalOnlySensor(
            coordinator, signal_path, definition_for(signal_path)
        )
        assert sensor.name.split(DASH)[0] == signal_sensor.name.split(DASH)[0]


@pytest.mark.parametrize(
    ("known", "group"),
    [
        ("nothing read yet", "Heat generator 1"),
        ("only heat source 1 known", "Heat pump"),
    ],
)
def test_a_reading_of_heat_source_1_is_named_as_before(
    hass: HomeAssistant, known, group
) -> None:
    # Heat source 1 may be the boiler of a hybrid system: its readings keep
    # the group of their heat source as before.
    hass.config.language = "en"
    coordinator = _coordinator(hass, resources=_HEAT_SOURCES[known])
    sensor = _reading_sensor(coordinator, "/heatSources/hs1/brineCircuit/pressure")
    assert sensor.name == f"{group}{DASH}Brine pressure"


def test_the_hot_water_holiday_mode_of_circuit_2_has_state_texts() -> None:
    states = {
        "OFF": 2,
        "ON_LOW": 4,
        "NONE": 0,
        "ON_ECO": 3,
        "ON_HIGH": 5,
        "AUTO_SAT": 1,
    }
    sensor, value = shown(signal("SC.DHW2.HolidayModeNew", 0, state=states))
    assert sensor.definition.kind == STATE
    assert sensor.definition.translation_key == "signal_dhw_holiday_mode"
    assert value == "none"


# ------------------------------------------------------------ named signals

NAMED_SIGNALS = [
    ("SC.HC1.DewPointTemperature", 12.4, "C", TEMPERATURE, True, 12.4),
    ("HC1ROOMREMOTESECOND.IntRoomTemp", 21.5, "C", TEMPERATURE, True, 21.5),
    ("HC1ROOMREMOTESECOND.RelativeHumidity", 48, "%", HUMIDITY, True, 48),
    ("HC1ROOMREMOTESECOND.DewPointTemperature", 10.1, "C", TEMPERATURE, True, 10.1),
    ("HC1MOD.FlowTemp", 35.0, "C", TEMPERATURE, True, 35.0),
    ("HC1MOD.FlowCtrl.MixerPosition", 40, "%", GENERIC, False, 40),
    ("HC1MOD.FlowCtrl.PumpRequest", "true", None, FLAG, False, "on"),
    ("SRC.SiphonFillModeActive", "false", None, FLAG, False, "off"),
]
NAMED_SIGNAL_NAMES = {
    "SC.HC1.DewPointTemperature": "Dew point temperature",
    "HC1ROOMREMOTESECOND.IntRoomTemp": "Room temperature (second remote)",
    "HC1ROOMREMOTESECOND.RelativeHumidity": "Humidity (second remote)",
    "HC1ROOMREMOTESECOND.DewPointTemperature": "Dew point temperature (second remote)",
    "HC1MOD.FlowTemp": "Supply temperature (mixing module)",
    "HC1MOD.FlowCtrl.MixerPosition": "Mixer position (signal)",
    "HC1MOD.FlowCtrl.PumpRequest": "Pump request (mixing module)",
    "SRC.SiphonFillModeActive": "Siphon fill program active",
}


@pytest.mark.parametrize(
    ("name", "value", "unit", "kind", "enabled", "shown_value"), NAMED_SIGNALS
)
def test_the_eight_named_signals(name, value, unit, kind, enabled, shown_value) -> None:
    sensor, current = shown(signal(name, value, unit=unit))
    assert sensor.definition.kind == kind
    assert sensor.enabled is enabled
    assert current == shown_value
    path = f"/signals/{name}"
    assert entity_name(sensor.definition, path, "en") == NAMED_SIGNAL_NAMES[name]
    in_circuit = name.startswith(("SC.HC1", "HC1"))
    assert group_path_for(sensor.definition, path) == (
        "/heatingCircuits/hc1" if in_circuit else None
    )
    assert diagnostic(sensor.definition) is (not enabled)
    assert named_after_094(path)


def test_a_dew_point_marker_shows_no_value() -> None:
    observation = signal("SC.HC1.DewPointTemperature", -3276.8, unit="C")
    sensor, value = shown(observation)
    assert sensor.definition.kind == TEMPERATURE and value is None
    assert sensor.device_class is SensorDeviceClass.TEMPERATURE
    assert state_class(sensor.definition) is SensorStateClass.MEASUREMENT


def test_the_dew_point_in_another_unit_has_no_value() -> None:
    sensor, _ = local_sensor(signal("SC.HC1.DewPointTemperature", 12, unit="%"))
    assert sensor is not None and sensor.unit is None and sensor.device_class is None


# ------------------------------------------------- documented readings

RADIO_ERRORS = [
    "INVALID_CONFIGURATION",
    "MAX_DEVICES_REACHED",
    "NO_ERROR",
    "PAIRING_TIMEOUT",
]
SAFETY_BOARD = ["initialization", "normal", "information", "alarm", "critical"]
DOCUMENTED = [
    # path, value, answer, kind, enabled, category, English name
    ("/heatingCircuits/hc1/mixerPosition", 60, {"unit": "%"}, PERCENT, True, None),
    ("/heatSources/numberOfRefrigerantCircuitsOnline", 1, {}, GENERIC, False, "d"),
    # Named and generic since 0.9.2 (unchanged).
    ("/heatSources/hs1/brineCircuit/pumpSpeed", 60, {"unit": "%"}, GENERIC, False, "d"),
    (
        "/devices/device1/rfConnectionStatus",
        "ONLINE",
        {"allowed": ["OFFLINE", "ONLINE"]},
        STATE,
        True,
        "d",
    ),
    (
        "/devices/device1/rfErrorCause",
        "NO_ERROR",
        {"allowed": RADIO_ERRORS},
        STATE,
        False,
        "d",
    ),
    (
        "/devices/device1/rfPairedStatus",
        "PAIRED",
        {"allowed": ["NOT_PAIRED", "IN_PAIRING", "PAIRED", "EXCLUDED"]},
        STATE,
        False,
        "d",
    ),
    (
        "/devices/device1/signalIcon",
        "GOOD",
        {"allowed": ["NO_CONNECTION", "POOR", "GOOD", "VERY_GOOD"]},
        STATE,
        False,
        "d",
    ),
    (
        "/devices/rhc/assignedTo",
        "hc1",
        {"allowed": ["unassigned", "hc1", "hc2", "hc3", "hc4"]},
        STATE,
        False,
        "d",
    ),
    (
        "/heatSources/sensors/evaporatorTemp_tl1",
        4.5,
        {"unit": "C"},
        TEMPERATURE,
        True,
        None,
    ),
    # C3 (m19): very likely the hot water and return temperatures again.
    (
        "/heatSources/dhw/cylinderUpperTemp",
        55.0,
        {"unit": "C"},
        TEMPERATURE,
        False,
        None,
    ),
    ("/heatSources/hs1/returnFlowTemp", 30.5, {"unit": "C"}, TEMPERATURE, False, None),
    (
        "/heatSources/hs1/safetyBoard/status",
        "normal",
        {"allowed": SAFETY_BOARD},
        STATE,
        True,
        None,
    ),
    (
        "/heatSources/hs1/brineCircuit/pressure",
        1.8,
        {"unit": "bar"},
        PRESSURE,
        True,
        None,
    ),
    (
        "/heatSources/hs1/brineCircuit/volumeFlow",
        1200,
        {"unit": "l/h"},
        FLOW,
        True,
        None,
    ),
    ("/devices/device1/actuatorModulation", 20.0, {"unit": "%"}, PERCENT, False, None),
    ("/devices/device1/actuatorPower", 20.0, {"unit": "%"}, PERCENT, False, None),
    (
        "/heatSources/externalInputs/status/coolingBlock",
        "yes",
        {"allowed": ["no", "yes"]},
        STATE,
        False,
        "d",
    ),
    (
        "/heatSources/smartFunction/active",
        "off",
        {"allowed": ["off", "on"]},
        STATE,
        True,
        "d",
    ),
    ("/system/powerGuard/active", "on", {"allowed": ["on", "off"]}, STATE, True, "d"),
    (
        "/devices/device1/rfTimeofConnectionLost",
        "2022-2-15T16:15",
        {},
        TEXT,
        False,
        "d",
    ),
    ("/devices/device1/versionFirmware", "18.00.00", {}, TEXT, False, "d"),
    (
        "/heatSources/fallbackOperation/status",
        "normal",
        {"allowed": []},
        TEXT,
        True,
        None,
    ),
]
DOCUMENTED_NAMES = {
    "/heatingCircuits/hc1/mixerPosition": "Mixer position",
    "/heatSources/numberOfRefrigerantCircuitsOnline": "Refrigerant circuits online",
    "/heatSources/hs1/brineCircuit/pumpSpeed": "Brine pump speed",
    "/devices/device1/rfConnectionStatus": "Radio connection",
    "/devices/device1/rfErrorCause": "Radio error",
    "/devices/device1/rfPairedStatus": "Radio pairing",
    "/devices/device1/signalIcon": "Radio signal level",
    "/devices/rhc/assignedTo": "Room controller assignment (RHC)",
    "/heatSources/sensors/evaporatorTemp_tl1": "Evaporator air temperature (TL1)",
    "/heatSources/dhw/cylinderUpperTemp": "Cylinder temperature top",
    "/heatSources/hs1/returnFlowTemp": "Heat source return temperature",
    "/heatSources/hs1/safetyBoard/status": "Safety board status",
    "/heatSources/hs1/brineCircuit/pressure": "Brine pressure",
    "/heatSources/hs1/brineCircuit/volumeFlow": "Brine flow rate",
    "/devices/device1/actuatorModulation": "Valve opening",
    "/devices/device1/actuatorPower": "Actuator power",
    "/heatSources/externalInputs/status/coolingBlock": "Cooling block (input status)",
    # FX6: named like the cloud names the same path.
    "/heatSources/smartFunction/active": "Smart Function active",
    "/system/powerGuard/active": "Power Guard active",
    "/devices/device1/rfTimeofConnectionLost": "RF connection lost since",
    "/devices/device1/versionFirmware": "Firmware version",
    "/heatSources/fallbackOperation/status": "Fallback operation",
}


@pytest.mark.parametrize(
    ("path", "value", "extra", "kind", "enabled", "category"), DOCUMENTED
)
async def test_documented_readings_are_named(
    hass: HomeAssistant, path, value, extra, kind, enabled, category
) -> None:
    hass.config.language = "en"
    observation = answer(path, value, **extra)
    sensor, reason = local_sensor(observation)
    assert sensor is not None, reason
    assert sensor.definition.kind == kind
    assert sensor.enabled is enabled
    english = DOCUMENTED_NAMES[path]
    assert entity_name(sensor.definition, path, "en") == english
    assert entity_name(sensor.definition, path, "de") != english
    if not english.startswith(("Smart Function", "Power Guard")):  # product names
        assert entity_name(sensor.definition, path, "fr") != english
    created = entity(hass, path, [observation])
    shown_category = created.entity_category
    assert (shown_category is EntityCategory.DIAGNOSTIC) is (category == "d")
    assert created.entity_registry_enabled_default is enabled
    current = native_value(sensor.definition, local_reading(observation))
    assert current is not None
    renamed = path != "/heatSources/hs1/brineCircuit/pumpSpeed"
    assert named_after_094(path) is renamed


def test_brine_pressure_and_flow_markers_show_no_value() -> None:
    pressure = answer(
        "/heatSources/hs1/brineCircuit/pressure",
        255.0,
        unit="bar",
        state=[{"invalid": 255}],
    )
    sensor, value = shown(pressure)
    assert sensor.device_class is SensorDeviceClass.PRESSURE and value is None
    flow = answer(
        "/heatSources/hs1/brineCircuit/volumeFlow",
        65535,
        unit="l/h",
        state=[{"lowflow": 65535}],
    )
    sensor, value = shown(flow)
    assert sensor.definition.kind == FLOW and value is None


def test_the_plant_view_uses_the_names() -> None:
    view = build_local_plant_view(
        [
            answer("/heatingCircuits/hc1/mixerPosition", 60, unit="%"),
            answer("/devices/device1/rfTimeofConnectionLost", "2022-2-15T16:15"),
        ]
    )
    keys = {sensor.definition.key for sensor in view.local_sensors}
    assert keys == {"mixer_position", "radio_connection_lost"}
    assert not view.skipped


# ------------------------------------------------------------------- text


def test_free_text_is_a_disabled_diagnostic_text_entity() -> None:
    sensor, value = shown(signal("SRC.Some.Text", "abc"))
    assert sensor.definition.kind == TEXT
    assert sensor.enabled is False
    assert diagnostic(sensor.definition)
    assert sensor.unit is None and sensor.device_class is None
    assert state_class(sensor.definition) is None
    assert value == "abc"
    # A named generic signal as well, keeping its name.
    named, value = shown(signal("GWEEBUS.Status", "connected"))
    assert named.definition.kind == TEXT and value == "connected"
    assert named.definition.key == "eebus_status_signal"


def test_text_is_bounded_and_printable() -> None:
    _, value = shown(signal("SRC.Some.Text", "x" * 400))
    assert value == "x" * 255
    _, value = shown(signal("SRC.Some.Text", "  padded  "))
    assert value == "padded"
    # FX2: control characters are removed, a line break shows as a space.
    _, value = shown(signal("SRC.Some.Text", "a\x07b\nc"))
    assert value == "ab c"


def test_identifiers_and_private_paths_stay_without_entity() -> None:
    assert local_sensor(signal("GWEEBUS.CEM.ID", "abc"))[0] is None
    assert local_sensor(signal("GWEEBUS.CEM.SKI", "abc"))[0] is None
    assert local_sensor(answer("/gateway/eth/ip/ipv4", "192.0.2.10"))[1] == "private"
    assert local_sensor(answer("/devices/device1/name", "Kitchen"))[1] == "private"


async def test_a_text_entity(hass: HomeAssistant) -> None:
    observation = signal("SRC.Some.Text", "abc")
    sensor = entity(hass, "/signals/SRC.Some.Text", [observation])
    assert sensor.entity_registry_enabled_default is False
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.state_class is None
    assert sensor.device_class is None
    assert sensor.native_value == "abc"
    assert sensor.native_unit_of_measurement is None


def test_free_text_of_an_enabled_reading_is_disabled() -> None:
    # Without its declared states the safety board status is free text: shown,
    # but disabled like any other text (decision 3 B).
    sensor, value = shown(answer("/heatSources/hs1/safetyBoard/status", "normal"))
    assert (sensor.definition.kind, sensor.enabled, value) == (TEXT, False, "normal")
    assert diagnostic(sensor.definition)


def test_an_undecided_hybrid_text_is_a_text() -> None:
    sensor, value = shown(signal("HYBMAN.SmartGridMode", "something"))
    assert sensor.definition.kind == TEXT and value == "something"


# -------------------------------------------------------------------- N15


@pytest.mark.parametrize(
    ("unique_id", "named"),
    [
        ("gw:local_only:signals:SC.HC2.FlowTempSetp", True),
        ("gw:local_only:signals:SRC.CUHP.HP2.CompressorStatus", True),
        ("gw:local_only:signals:SC.HC1.DewPointTemperature", True),
        ("gw:local_only:heatingCircuits:hc1:mixerPosition", True),
        ("gw:local_only:devices:device3:rfErrorCause", True),
        ("gw:local_only:signals:SC.HC1.FlowTempSetp", False),
        ("gw:local_only:signals:SRC.CUHP.HP1.CompressorStatus", False),
        ("gw:local_only:signals:SC.HC1.FPD.Active", False),
        ("gw:local_only:heatSources:hs1:refrigerant:status", False),
        ("gw:heatingCircuits:hc1:mixerPosition", False),
        # B2: always in the group "Heat pump N" now.
        ("gw:local_only:heatSources:hs2:refrigerant:status", True),
        ("gw:local_only:heatSources:hs2:supplyFlowCondenserTemp", True),
        ("gw:local_only:heatSources:hs12:pumpVolumeFlow", True),
        ("gw:heatSources:hs2:supplyFlowCondenserTemp", False),
    ],
)
def test_renamed_local_readings_keep_their_entity_ids(unique_id, named) -> None:
    assert entity_id_names._local_only_named(unique_id) is named


# ------------------------------------------ activation after the update (M1)


def _second_of(definition) -> str:
    """The signal path of a numbered definition for number 2."""
    path = re.sub(r"\(\?P<n>[^)]*\)", "2", definition.pattern.pattern)
    return re.sub(r"\\(.)", r"\1", path)


# Readings of a further circuit or heat pump and the new signals of heating
# circuit 1, enabled by default: 0.9.4 registered them disabled (generic).
NAMED_LATER = [
    *(_second_of(item) for item in NUMBERED_SIGNALS if item.enabled),
    "/signals/SC.HC1.DewPointTemperature",
    "/signals/HC1ROOMREMOTESECOND.IntRoomTemp",
    "/signals/HC1ROOMREMOTESECOND.RelativeHumidity",
    "/signals/HC1ROOMREMOTESECOND.DewPointTemperature",
    "/signals/HC1MOD.FlowTemp",
]
# A reviewed signal enabled by default before 0.9.5: still enabled at the
# start like every other newly promoted default (LOE-1).
PROMOTED_EARLIER = next(
    _signal_id(item)
    for item in CONTROLLER_SIGNALS
    if item.enabled
    and not item.pattern.groups
    and item.alternate is None
    and not named_after_094(_signal_id(item))
)


def test_the_signals_named_later_are_enabled_by_default() -> None:
    assert len(NAMED_LATER) > 20
    for path in NAMED_LATER:
        definition = definition_for(path)
        assert definition is not None and definition.enabled, path
        assert named_after_094(path), path


async def test_an_update_keeps_the_activation_of_existing_signals(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=4, data={})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    entity_ids = {
        path: registry.async_get_or_create(
            "sensor",
            DOMAIN,
            local_only_unique_id("gateway-one", path),
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        ).entity_id
        for path in (*NAMED_LATER, PROMOTED_EARLIER)
    }
    coordinator = SimpleNamespace(gateway=SimpleNamespace(gateway_id="gateway-one"))

    _enable_promoted_local_only(hass, entry.entry_id, coordinator)

    for path in NAMED_LATER:
        found = registry.async_get(entity_ids[path])
        assert found.disabled_by is er.RegistryEntryDisabler.INTEGRATION, path
    assert registry.async_get(entity_ids[PROMOTED_EARLIER]).disabled_by is None


@pytest.mark.parametrize(
    "path",
    [
        "/signals/SRC.HC2.FlowCtrl.PumpVolumeFlow",
        "/signals/SRC.CUHP.HP2.DripPanTemp",
        "/signals/SC.HC1.DewPointTemperature",
        "/signals/HC1MOD.FlowTemp",
    ],
)
def test_a_new_signal_gets_its_default_activation(hass: HomeAssistant, path) -> None:
    sensor = BoschBuderusLocalOnlySensor(_coordinator(hass), path, definition_for(path))
    assert sensor.entity_registry_enabled_default is True


# ---------------------------------------- units of named readings (m18)


@pytest.mark.parametrize(
    ("path", "value", "unit", "shown_unit"),
    [
        ("/heatingCircuits/hc1/mixerPosition", 60, None, None),
        ("/heatingCircuits/hc1/mixerPosition", 60, "C", "°C"),
        ("/heatingCircuits/hc1/mixerPosition", 60, "unknown-unit", None),
        ("/heatSources/hs1/brineCircuit/pressure", 1.8, None, None),
        ("/heatSources/hs1/brineCircuit/pressure", 1.8, "%", "%"),
        ("/heatSources/sensors/evaporatorTemp_tl1", 4.5, None, None),
        ("/heatSources/hs1/brineCircuit/volumeFlow", 1200, "bar", "bar"),
        ("/devices/device1/actuatorModulation", 20.0, None, None),
    ],
)
async def test_a_named_reading_in_another_unit_shows_its_number(
    hass: HomeAssistant, path, value, unit, shown_unit
) -> None:
    # Not stricter than the generic form before: the number without a device
    # class, with the unit as reported (none for an unknown one).
    observation = answer(path, value, unit=unit)
    sensor, current = shown(observation)
    assert current == value
    assert sensor.device_class is None
    created = entity(hass, path, [observation])
    assert created.native_value == value
    assert created.native_unit_of_measurement == shown_unit
    assert created.device_class is None


def test_a_named_reading_in_its_unit_keeps_its_class() -> None:
    sensor, value = shown(answer("/heatingCircuits/hc1/mixerPosition", 60, unit="%"))
    assert (sensor.unit, value) == ("%", 60)
    sensor, value = shown(
        answer("/heatSources/hs1/brineCircuit/pressure", 1.8, unit="bar")
    )
    assert sensor.device_class is SensorDeviceClass.PRESSURE and value == 1.8
