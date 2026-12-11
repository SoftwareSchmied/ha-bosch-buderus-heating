"""G1 (GA095): the cloud readings of a K30/K40 heat pump that had no entity
or only an unnamed one, the start times as a time of day, every free text as
a disabled sensor and the read cadence of settings that rarely change.

Decisions of 2026-12-08: the refrigerant circuit status disabled (question 2
A), every text value an entity (3 B), the thermal disinfection start time
and the silent mode times as "HH:MM" with the minutes as an attribute (4 B).
Every value is synthetic.
"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory

from custom_components.bosch_buderus_heating import (
    default_promotion,
    entity_id_names,
    i18n,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.reading_placeholders import (
    is_placeholder,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CLOUD_NAMED_READINGS,
    CapabilityMaturity,
    PollGroup,
    capability_maturity,
    entity_enabled_by_default,
    poll_group,
    resource_name,
    unknown_entity_kind,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.test_sensor import _sensor

SPEED = "/heatSources/hs1/refrigerant/compressorActualSpeed"
SPEED_HS2 = "/heatSources/hs2/refrigerant/compressorActualSpeed"
STATUS = "/heatSources/hs1/refrigerant/status"
TC1 = "/heatSources/additionalHeater/flowTemp"
TD_TIME = "/dhwCircuits/dhw1/tddayTime"
TD_DAY = "/dhwCircuits/dhw1/tdweekDay"
LED = "/gateway/leds/inactivityTimeout"
LEVELS = tuple(
    f"/ventilation/zone1/ventilationLevels/{level}"
    for level in ("min", "red", "nom", "max", "dem", "off")
)
SILENT_START = "/system/silentMode/startTime"
SILENT_STOP = "/system/silentMode/stopTime"
HS2_CH = "/heatSources/hs2/emon/chConsumption"
HS2_DHW = "/heatSources/hs2/emon/dhwConsumption"
NAMED = (SPEED, SPEED_HS2, STATUS, TC1, TD_TIME, TD_DAY, *LEVELS)
# Only the primary supply temperature (TC1) is enabled: a temperature like
# the same local reading. The speed and the status repeat enabled entities
# (modulation, compressor status), the rest are settings.
ENABLED = {path: path == TC1 for path in NAMED}


def _number(path, value=35.5, unit="C", kind="floatValue", **meta) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=kind, unit=unit, **meta),
    )


def _text(path, value="idle", **meta) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", **meta),
    )


def _emon(path, parts) -> Resource:
    return Resource(
        path,
        values=(parts,),
        has_values=True,
        metadata=ResourceMetadata(resource_type="emonValue"),
    )


def _reading(path: str):
    (reading,) = (
        item for item in CLOUD_NAMED_READINGS if re.fullmatch(item.pattern, path)
    )
    return reading


def _only(resource: Resource):
    (description,) = build_sensor_descriptions({resource.path: resource})
    return description


def _resource_of(path: str) -> Resource:
    if path in (STATUS,):
        return _text(path, "heating", allowed_values=("idle", "heating", "defrost"))
    if path == TD_DAY:
        return _text(path, "Mo", allowed_values=("Mo", "Tu", "Ed"))
    if path == TC1:
        return _number(path, 31.5, "C")
    if path == TD_TIME:
        return _number(path, 120.0, "mins")
    return _number(path, 40, "%", "integerValue")


# ------------------------------------------------------------ the catalog


@pytest.mark.parametrize("path", NAMED)
def test_each_reading_is_reviewed_with_its_default(path: str) -> None:
    assert capability_maturity(path) is not CapabilityMaturity.OBSERVED
    assert entity_enabled_by_default(path) is ENABLED[path]
    assert _reading(path).enabled is ENABLED[path]


@pytest.mark.parametrize("path", NAMED)
def test_each_reading_has_its_name_in_every_language(path: str) -> None:
    german, english = _reading(path).names
    assert resource_name(path, language="de") == german
    assert resource_name(path, language="en") == english
    for language in i18n.CATALOGS:
        assert english in i18n.CATALOGS[language], (language, english)
        assert resource_name(path, language=language) == localize(
            language, german, english
        )


def test_the_names_of_the_local_readings_and_the_room_controller() -> None:
    """The same reading keeps the same name on every gateway: the speed,
    the status and TC1 those of the local definitions, the disinfection
    those of the room controller."""
    assert _reading(SPEED).names == ("Kompressor-Istdrehzahl", "Compressor speed")
    assert _reading(STATUS).names == ("Kältekreis-Status", "Refrigerant circuit status")
    assert _reading(TC1).names == (
        "Vorlauftemperatur primär (TC1)",
        "Primary supply temperature (TC1)",
    )
    assert _reading(TD_TIME).names[1] == "Thermal disinfection start time"
    assert _reading(TD_DAY).names[1] == "Thermal disinfection day"


def test_the_ventilation_levels_have_names_of_their_own() -> None:
    for language in i18n.LANGUAGES:
        names = {resource_name(path, language=language) for path in LEVELS}
        assert len(names) == len(LEVELS), language


def test_a_reading_in_another_shape_gives_no_entity() -> None:
    assert not build_sensor_descriptions({SPEED: _text(SPEED, "40")})
    assert not build_sensor_descriptions({TC1: _number(TC1, 31.5, "%")})
    assert not build_sensor_descriptions({STATUS: _number(STATUS, 3, None)})


# ------------------------------------------------------------ the entities


def test_the_compressor_speed_is_a_disabled_measurement() -> None:
    description = _only(_number(SPEED, 40, "%", "integerValue"))
    assert not description.value_kind.startswith("unknown_")
    assert description.name == "Kompressor-Istdrehzahl"
    assert description.native_unit_of_measurement == "%"
    assert description.state_class == SensorStateClass.MEASUREMENT
    assert description.entity_registry_enabled_default is False
    assert description.unique_key == "heatSources:hs1:refrigerant:compressorActualSpeed"


def test_the_compressor_speed_keeps_its_entity_in_another_unit() -> None:
    """Some gateways report the speed in Hz: the reading keeps its entity
    and shows its number, as before (no stricter than the app); a unit
    without a mapping is not shown."""
    description = _only(_number(SPEED, 38, "Hz", "integerValue"))
    assert description.name == "Kompressor-Istdrehzahl"
    assert description.native_unit_of_measurement is None


def test_the_refrigerant_status_is_a_translated_disabled_state(hass) -> None:
    resource = _text(
        STATUS, "passiveDefrost", allowed_values=("idle", "passiveDefrost", "X9")
    )
    description = _only(resource)
    assert description.device_class is SensorDeviceClass.ENUM
    assert description.translation_key == "refrigerant_status"
    assert description.entity_registry_enabled_default is False
    assert description.unique_key == "heatSources:hs1:refrigerant:status"
    # The reviewed states of the local reading, then the declared ones.
    assert {"idle", "defrost", "passive_defrost", "off", "dhw", "pool_heat"} <= set(
        description.options
    )
    assert "x9" in description.options or "X9" in description.options
    sensor = _sensor(hass, resource)
    assert sensor.native_value == "passive_defrost"


def test_tc1_is_an_enabled_temperature_without_its_markers(hass) -> None:
    resource = _number(TC1, 31.5, "C")
    description = _only(resource)
    assert description.device_class is SensorDeviceClass.TEMPERATURE
    assert description.state_class == SensorStateClass.MEASUREMENT
    assert description.entity_registry_enabled_default is True
    assert description.unique_key == "heatSources:additionalHeater:flowTemp"
    assert _sensor(hass, resource).native_value == 31.5
    # The open and short circuit markers of the sensor are no reading.
    for marker in (-32768.0, 32768.0, 32767.0, -3276.8):
        assert is_placeholder(TC1, "C", marker)
        assert _sensor(hass, _number(TC1, marker, "C")).native_value is None


def test_the_disinfection_weekday_is_a_translated_state(hass) -> None:
    resource = _text(
        TD_DAY,
        "Ed",
        allowed_values=("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su", "Ed"),
    )
    description = _only(resource)
    assert description.translation_key == "thermal_disinfection_weekday"
    assert description.device_class is SensorDeviceClass.ENUM
    assert description.options[:8] == [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "daily",
    ]
    assert description.entity_registry_enabled_default is False
    assert _sensor(hass, resource).native_value == "daily"
    assert _sensor(hass, replace(resource, value="Th")).native_value == "thursday"


@pytest.mark.parametrize("path", LEVELS)
def test_a_ventilation_level_is_a_disabled_percentage(path: str) -> None:
    description = _only(_number(path, 55.0, "%"))
    assert not description.value_kind.startswith("unknown_")
    assert description.native_unit_of_measurement == "%"
    assert description.entity_registry_enabled_default is False
    assert description.unique_key == path.strip("/").replace("/", ":")


# ------------------------------------------------------------ time of day


@pytest.mark.parametrize("path", [TD_TIME, SILENT_START, SILENT_STOP])
@pytest.mark.parametrize(
    ("minutes", "shown"),
    [(0, "00:00"), (150, "02:30"), (1335.0, "22:15"), (1439, "23:59")],
)
def test_a_start_time_shows_as_time_of_day(hass, path, minutes, shown) -> None:
    resource = _number(path, minutes, "mins")
    description = _only(resource)
    assert description.value_kind == "time_of_day"
    assert description.native_unit_of_measurement is None
    assert description.device_class is None
    assert description.state_class is None
    sensor = _sensor(hass, resource)
    assert sensor.native_value == shown
    assert sensor.extra_state_attributes["minutes_after_midnight"] == int(minutes)


@pytest.mark.parametrize("value", [-1, 1441, 12.5, "02:30", None, float("nan"), True])
def test_a_time_outside_one_day_is_unknown(hass, value) -> None:
    resource = _number(SILENT_START, 0, "mins")
    sensor = _sensor(hass, resource)
    sensor.coordinator.data[SILENT_START] = replace(
        sensor.coordinator.data[SILENT_START], resource=replace(resource, value=value)
    )
    assert sensor.native_value is None
    assert "minutes_after_midnight" not in (sensor.extra_state_attributes or {})


def test_the_end_of_the_day_is_24_00(hass) -> None:
    sensor = _sensor(hass, _number(SILENT_STOP, 1440, "mins"))
    assert sensor.native_value == "24:00"
    assert sensor.extra_state_attributes["minutes_after_midnight"] == 1440


def test_the_silent_mode_times_keep_their_names_and_defaults() -> None:
    for path in (SILENT_START, SILENT_STOP):
        description = _only(_number(path, 60, "mins"))
        assert description.name == resource_name(path)
        assert description.entity_registry_enabled_default is False
    assert _only(_number(TD_TIME, 60, "mins")).entity_registry_enabled_default is False


# ------------------------------------------------------------ the counters


def test_the_heat_pump_counters_per_mode_become_entities() -> None:
    """#138, #150: the heat pump's own counters of heating and hot water
    under its heat source (hs2 of a hybrid system), enabled."""
    descriptions = build_sensor_descriptions(
        {
            path: _emon(path, {"outputProduced": 100.0, "compressor": 30.0})
            for path in (HS2_CH, HS2_DHW)
        }
    )
    found = {item.unique_key: item for item in descriptions}
    assert set(found) == {
        "heatSources:hs2:emon:chConsumption:outputProduced",
        "heatSources:hs2:emon:chConsumption:compressor",
        "heatSources:hs2:emon:dhwConsumption:outputProduced",
        "heatSources:hs2:emon:dhwConsumption:compressor",
    }
    for key, item in found.items():
        assert item.entity_registry_enabled_default is True
        assert item.device_class is SensorDeviceClass.ENERGY
        assert item.native_unit_of_measurement == "kWh"
        # The produced heat falls while the heat pump defrosts.
        expected = (
            SensorStateClass.TOTAL
            if key.endswith("outputProduced")
            else SensorStateClass.TOTAL_INCREASING
        )
        assert item.state_class == expected, key
    for path in (HS2_CH, HS2_DHW):
        assert capability_maturity(path) is not CapabilityMaturity.OBSERVED
        assert poll_group(_emon(path, {"compressor": 1.0})) is PollGroup.ENERGY


@pytest.mark.parametrize("path", [HS2_CH, HS2_DHW])
def test_a_counter_collection_without_values_yet_gets_its_counters(path) -> None:
    """Like the total of the heat source: before its first values the
    collection already has the entities of its counters."""
    keys = {
        item.unique_key for item in build_sensor_descriptions({path: _emon(path, {})})
    }
    base = path.strip("/").replace("/", ":")
    assert {f"{base}:outputProduced", f"{base}:compressor"} <= keys


def test_the_counter_names_say_heating_and_hot_water() -> None:
    for language in ("de", "en", "cs"):
        heating = resource_name(HS2_CH, "outputProduced", language=language)
        hot_water = resource_name(HS2_DHW, "outputProduced", language=language)
        assert heating != hot_water
        assert heating == resource_name(
            "/heatSources/emon/chConsumption", "outputProduced", language=language
        )


# ------------------------------------------------------------ free text


def test_free_text_becomes_a_disabled_diagnostic_sensor(hass) -> None:
    resource = _text("/heatSources/hs1/futureText", "Some reported text")
    assert unknown_entity_kind(resource, text=True) == "text"
    description = _only(resource)
    assert description.value_kind == "unknown_text"
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.DIAGNOSTIC
    assert description.device_class is None and description.options is None
    assert description.native_unit_of_measurement is None
    assert description.state_class is None
    assert _sensor(hass, resource).native_value == "Some reported text"


@pytest.mark.parametrize(
    ("value", "shown"), [("", None), ("   ", None), ("x" * 256, "x" * 255)]
)
def test_an_empty_text_is_unknown_a_long_one_cut(hass, value, shown) -> None:
    """FX2: a longer text shows its first 255 characters (the rule of every
    free text, as locally)."""
    resource = _text("/heatSources/hs1/futureText", "shown")
    sensor = _sensor(hass, resource)
    path = resource.path
    sensor.coordinator.data[path] = replace(
        sensor.coordinator.data[path], resource=replace(resource, value=value)
    )
    assert sensor.native_value == shown


@pytest.mark.parametrize(
    "resource",
    [
        _text("/gateway/wifi/ssid", "home"),
        _text("/heatSources/hs1/serialNumber", "123"),
        _text("/heatSources/hs1/macAddress", "aa:bb"),
        _text("/heatSources/hs1/installerPinCode", "1234"),
        _text("/heatingCircuits/hc1/futureName/name", "x"),
    ],
    ids=lambda item: item.path,
)
def test_identifiers_and_names_stay_without_an_entity(resource) -> None:
    assert unknown_entity_kind(resource, text=True) is None
    assert not build_sensor_descriptions({resource.path: resource})


@pytest.mark.parametrize(
    "resource",
    [
        _text("/gateway/DateTime", "2026-12-10T10:00:00"),
        _text("/gateway/dateTime", "2026-12-10T10:00:00"),
        _text("/system/holidayModes/hm2/startStop", "2026-12-24/2027-01-02"),
    ],
    ids=lambda item: item.path,
)
def test_texts_with_a_function_of_their_own_stay_without_a_text_sensor(
    resource,
) -> None:
    """The gateway clock has its clock check, a holiday period its holiday
    entities: no second sensor that changes with every reading."""
    assert unknown_entity_kind(resource, text=True) is None
    assert not [
        item
        for item in build_sensor_descriptions({resource.path: resource})
        if item.value_kind == "unknown_text"
    ]


def test_free_text_of_an_icom_gateway_stays_out() -> None:
    """The cloud of a K30/K40 heat pump (G1) and a room controller (G3, the
    same decision 3 B) show free text; an iCom gateway keeps its rule."""
    resource = _text("/heatSources/hs1/futureText", "Some reported text")
    assert unknown_entity_kind(resource) is None
    assert not build_sensor_descriptions({resource.path: resource}, icom=True)
    (room_controller,) = build_sensor_descriptions(
        {resource.path: resource}, rrc_plant=True
    )
    assert room_controller.value_kind == "unknown_text"
    assert room_controller.entity_registry_enabled_default is False


# ------------------------------------------------------------ cadence


@pytest.mark.parametrize("writable", [False, True])
@pytest.mark.parametrize("path", [TD_TIME, TD_DAY, LED, *LEVELS])
def test_settings_that_rarely_change_are_read_hourly(path, writable) -> None:
    resource = (
        _resource_of(path) if path != LED else _number(LED, 180, None, "integerValue")
    )
    resource = replace(resource, metadata=replace(resource.metadata, writable=writable))
    assert poll_group(resource) is PollGroup.HOURLY


def test_the_live_readings_keep_their_cadence() -> None:
    assert poll_group(_resource_of(SPEED)) is PollGroup.FAST
    assert poll_group(_resource_of(STATUS)) is PollGroup.FAST
    assert poll_group(_resource_of(TC1)) is PollGroup.FAST


def test_the_led_switch_off_time_is_understood_and_disabled() -> None:
    resource = _number(LED, 180, None, "integerValue")
    assert capability_maturity(LED) is CapabilityMaturity.UNDERSTOOD
    description = _only(resource)
    assert not description.value_kind.startswith("unknown_")
    assert description.native_unit_of_measurement is None
    assert description.entity_registry_enabled_default is False


def test_the_states_are_translated_in_every_language() -> None:
    import json
    from pathlib import Path

    folder = Path(i18n.__file__).parent.parent / "translations"
    for path in sorted(folder.glob("*.json")):
        sensors = json.loads(path.read_text(encoding="utf-8"))["entity"]["sensor"]
        states = sensors["thermal_disinfection_weekday"]["state"]
        assert set(states) == {
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
            "daily",
        }, path.name
        assert {"off", "dhw", "pool_heat", "passive_defrost"} <= set(
            sensors["refrigerant_status"]["state"]
        ), path.name


# ------------------------------------------------------------ entity IDs


@pytest.mark.parametrize("path", NAMED)
def test_the_named_readings_keep_their_entity_ids(path: str) -> None:
    """N15: an entity registered unnamed keeps its entity ID."""
    unique_id = "gateway-one:" + path.strip("/").replace("/", ":")
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id)
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id + ":source_local")


def test_tc1_is_enabled_once_on_an_existing_installation() -> None:
    round_ = default_promotion.G1_ROUND
    assert round_ in default_promotion.ROUNDS
    assert default_promotion.promoted(
        "sensor", "gw:heatSources:additionalHeater:flowTemp", round_
    )
    for unique_id in (
        "gw:heatSources:hs1:refrigerant:status",
        "gw:heatSources:hs1:refrigerant:compressorActualSpeed",
        "gw:dhwCircuits:dhw1:tddayTime",
        "gw:heatSources:additionalHeater:flowTemp:source_local",
    ):
        assert not default_promotion.promoted("sensor", unique_id, round_)
