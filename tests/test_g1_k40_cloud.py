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
    plant_repeated_collections,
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
    """A value of another type gets no entity (its schema guard); TC1 in
    another unit stays the unnamed reading of 0.9.4 (see below)."""
    assert not build_sensor_descriptions({SPEED: _text(SPEED, "40")})
    assert not build_sensor_descriptions({TC1: _text(TC1, "31.5")})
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
    # A setting without long-term statistics, as in 0.9.4.
    assert description.state_class is None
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
        _hybrid(
            *(
                _emon(path, {"outputProduced": 100.0, "compressor": 30.0})
                for path in (HS2_CH, HS2_DHW)
            )
        )
    )
    found = {
        item.unique_key: item for item in descriptions if ":emon:" in item.unique_key
    }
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
    keys = _emon_keys(_hybrid(_emon(path, {})))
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


# ------------------------------------------------------------ FX7 (RV095)


GW_CH = "/heatSources/emon/chConsumption"
GW_DHW = "/heatSources/emon/dhwConsumption"
HS1_CH = "/heatSources/hs1/emon/chConsumption"
HS1_DHW = "/heatSources/hs1/emon/dhwConsumption"
HS1_TOTAL = "/heatSources/hs1/emon/totalConsumption"
PARTS = {"outputProduced": 100.0, "compressor": 30.0, "eheater": 1.0}


def _hybrid(*resources: Resource) -> dict[str, Resource]:
    """A hybrid system: a boiler (hs1), the heat pump (hs2) and the manager."""
    plant = (
        _text("/heatSources/hs1/type", "boiler"),
        _text("/heatSources/hs2/heatPumpType", "air"),
        _text("/heatSources/hybrid/activeHeatSource", "hs2"),
        *resources,
    )
    return {item.path: item for item in plant}


def _emon_keys(resources: dict[str, Resource]) -> set[str]:
    return {
        item.unique_key
        for item in build_sensor_descriptions(resources)
        if ":emon:" in item.unique_key
    }


def test_one_heat_pump_shows_its_mode_counters_once() -> None:
    """RV095 m16: with one heat source the heat pump's collections of
    heating and hot water count what the gateway's collections count. They
    give no second, equally named entity (no "_2" entity ID, no duplicate
    counters in the energy dashboard)."""
    plant = {
        item.path: item
        for item in (
            _text("/heatSources/hs1/heatPumpType", "air"),
            _emon(GW_CH, PARTS),
            _emon(GW_DHW, PARTS),
            _emon(HS1_CH, PARTS),
            _emon(HS1_DHW, PARTS),
        )
    }
    descriptions = build_sensor_descriptions(plant)
    assert not [
        item.unique_key
        for item in descriptions
        if item.resource_path in (HS1_CH, HS1_DHW)
    ]
    assert "heating_heat_produced" in {item.unique_key for item in descriptions}
    # Also when only part of the readings is available now (a collection
    # becoming available while the rest of the plant is known).
    assert not build_sensor_descriptions({HS1_CH: _emon(HS1_CH, PARTS)}, context=plant)


def test_a_mode_collection_judged_alone_keeps_its_entities() -> None:
    """Without the gateway's collection of the same mode nothing repeats:
    a collection judged alone (whether the cloud form of a local reading is
    known) and a plant without the gateway's collection keep its counters."""
    from custom_components.bosch_buderus_heating.local_plant_view import (
        _cloud_entity,
    )

    resource = _emon(HS1_CH, PARTS)
    assert build_sensor_descriptions({HS1_CH: resource})
    assert _cloud_entity(resource, offered=False)
    plant = {
        item.path: item
        for item in (
            _text("/heatSources/hs1/heatPumpType", "air"),
            _emon(GW_DHW, PARTS),
            resource,
        )
    }
    assert "heatSources:hs1:emon:chConsumption:outputProduced" in _emon_keys(plant)


def test_one_heat_pump_keeps_its_total_collection() -> None:
    """The heat source's total has its entities since 0.9.3: they stay."""
    plant = {
        item.path: item
        for item in (
            _text("/heatSources/hs1/heatPumpType", "air"),
            _emon(HS1_TOTAL, PARTS),
        )
    }
    assert f"{HS1_TOTAL.strip('/').replace('/', ':')}:outputProduced" in _emon_keys(
        plant
    )


@pytest.mark.parametrize(
    "plant",
    [
        pytest.param(
            lambda *items: _hybrid(*items),
            id="hybrid",
        ),
        pytest.param(
            lambda *items: {
                item.path: item
                for item in (
                    _text("/heatSources/hs1/heatPumpType", "air"),
                    _text("/heatSources/hs2/heatPumpType", "air"),
                    *items,
                )
            },
            id="two-heat-pumps",
        ),
    ],
)
def test_several_heat_sources_show_the_mode_counters_of_each(hass, plant) -> None:
    resources = plant(
        _emon(GW_CH, PARTS),
        _emon(HS2_CH, {"outputProduced": 100.0, "compressor": 30.0}),
        _emon(HS2_DHW, {"outputProduced": 50.0, "compressor": 15.0}),
    )
    keys = _emon_keys(resources)
    assert {
        "heatSources:hs2:emon:chConsumption:outputProduced",
        "heatSources:hs2:emon:chConsumption:compressor",
        "heatSources:hs2:emon:dhwConsumption:outputProduced",
        "heatSources:hs2:emon:dhwConsumption:compressor",
    } <= keys
    names = [
        name
        for key, name, enabled in _entity_names(hass, resources)
        if enabled and ":emon:" in key
    ]
    assert len(names) == len(set(names)), names


def test_a_hybrid_manager_keeps_the_mode_counters_of_its_heat_pump() -> None:
    """A hybrid system counts the boiler in the gateway's collections: the
    heat pump's own collections are no repetition, also where the gateway
    lists no path of the boiler's heat source."""
    resources = {
        item.path: item
        for item in (
            _text("/heatSources/hs2/heatPumpType", "air"),
            _text("/heatSources/hybrid/activeHeatSource", "hs2"),
            _emon(GW_CH, PARTS),
            _emon(HS2_CH, {"outputProduced": 100.0, "compressor": 30.0}),
        )
    }
    assert {
        "heatSources:hs2:emon:chConsumption:outputProduced",
        "heatSources:hs2:emon:chConsumption:compressor",
    } <= _emon_keys(resources)


@pytest.mark.parametrize(
    "hint",
    [
        pytest.param(_text("/system/type", "hybrid_gas"), id="system-type"),
        pytest.param(_text("/heatSources/hs1/type", "hybrid"), id="heat-source-type"),
        pytest.param(_text("/heatSources/type", "HYBMAN"), id="first-heat-source-type"),
        pytest.param(_text("/signals/HYBMAN.STATUS", "1"), id="hybrid-manager-signal"),
        pytest.param(_emon(GW_CH, {**PARTS, "burner": 40.0}), id="gateway-burner-part"),
        pytest.param(_emon(GW_CH, {**PARTS, "burner": 0.0}), id="gateway-burner-zero"),
        pytest.param(
            _emon(GW_DHW, {**PARTS, "burner": 0.0}), id="other-mode-burner-part"
        ),
    ],
)
def test_a_hint_of_a_hybrid_system_keeps_the_mode_counters(hint) -> None:
    """RV095B DEEP m16: one heat source in the gateway's list, but a hint of a
    hybrid system or of a boiler (a hybrid system or heat source type, a
    hybrid manager's signal, a burner part in a gateway's collection): the
    gateway's collections may count the boiler, so the heat pump's own
    collections keep their counters. In doubt they stay."""
    plant = {
        item.path: item
        for item in (
            _text("/heatSources/hs1/heatPumpType", "air"),
            _emon(GW_CH, PARTS),
            _emon(GW_DHW, PARTS),
            _emon(HS1_CH, PARTS),
            hint,
        )
    }
    keys = _emon_keys(plant)
    assert "heatSources:hs1:emon:chConsumption:outputProduced" in keys
    assert not plant_repeated_collections(plant)
    # Also when the hint is known only from the whole plant (a collection
    # becoming available while the rest is known).
    assert build_sensor_descriptions({HS1_CH: plant[HS1_CH]}, context=plant)


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(_text("/system/type", "heatpump"), id="system-type-heat-pump"),
        pytest.param(_text("/heatSources/hs1/type", "eHybrid"), id="ehybrid"),
        pytest.param(_text("/system/type", None), id="system-type-unknown"),
    ],
)
def test_a_heat_pump_type_is_no_hint_of_a_hybrid_system(other) -> None:
    """A heat pump with an electric heater (eHybrid) or a heat pump system
    stays a plant with one heat pump: its mode collections repeat the
    gateway's."""
    plant = {
        item.path: item
        for item in (
            _text("/heatSources/hs1/heatPumpType", "air"),
            _emon(GW_CH, PARTS),
            _emon(HS1_CH, PARTS),
            other,
        )
    }
    assert plant_repeated_collections(plant) == {HS1_CH}
    assert not {key for key in _emon_keys(plant) if key.startswith("heatSources:hs1:")}


async def test_no_hs1_counters_while_gateway_collection_unavailable(hass) -> None:
    """RV095B FX7 nit 3: while the gateway's collection is unavailable for a
    cycle, the heat pump's collection that becomes available gets no
    counters: the whole plant decides (``recover`` passes the context)."""
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.coordinator import (
        BoschBuderusDataUpdateCoordinator,
        ResourceSnapshot,
    )
    from custom_components.bosch_buderus_heating.pointt import Gateway
    from custom_components.bosch_buderus_heating.sensor import (
        _track_resource_sensors,
    )
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="k40", firmware_version="15.00.01"),
        entry,
    )
    heat_pump_type = _text("/heatSources/hs1/heatPumpType", "air")
    gateway = _emon(GW_CH, PARTS)
    heat_pump = _emon(HS1_CH, PARTS)
    coordinator.resources = {
        item.path: item for item in (heat_pump_type, gateway, heat_pump)
    }
    coordinator.update_interval = None
    now = datetime.now(UTC)
    coordinator.data = {
        heat_pump_type.path: ResourceSnapshot(heat_pump_type, True, now),
        gateway.path: ResourceSnapshot(gateway, True, now),
    }
    coordinator.last_update_success = True
    added: list = []
    _track_resource_sensors(entry, coordinator, added.extend)
    assert any(item.entity_description.resource_path == GW_CH for item in added)
    snapshots = dict(coordinator.data)
    snapshots[GW_CH] = ResourceSnapshot(gateway, False, now)
    snapshots[HS1_CH] = ResourceSnapshot(heat_pump, True, now)
    coordinator.async_set_updated_data(snapshots)
    assert not [
        item.entity_description.unique_key
        for item in added
        if item.entity_description.resource_path == HS1_CH
    ]


def _entity_names(hass, resources: dict[str, Resource]):
    """The unique key, the shown name and the default of each sensor."""
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.coordinator import (
        BoschBuderusDataUpdateCoordinator,
        ResourceSnapshot,
    )
    from custom_components.bosch_buderus_heating.pointt import Gateway
    from custom_components.bosch_buderus_heating.sensor import BoschBuderusSensor
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="k40", firmware_version="15.00.01"),
        entry,
    )
    coordinator.resources = dict(resources)
    coordinator.update_interval = None
    coordinator.data = {
        path: ResourceSnapshot(item, True, datetime.now(UTC))
        for path, item in resources.items()
    }
    coordinator.last_update_success = True
    found = []
    for description in build_sensor_descriptions(resources):
        sensor = BoschBuderusSensor(coordinator, description)
        sensor.hass = hass
        found.append(
            (
                description.unique_key,
                sensor.name,
                description.entity_registry_enabled_default,
            )
        )
    return found


@pytest.mark.parametrize(
    "plant",
    [
        pytest.param(
            (
                _text("/heatSources/hs1/heatPumpType", "air"),
                _text("/system/type", "hybrid_gas"),
            ),
            id="hybrid-system-type",
        ),
        pytest.param(
            (
                _text("/heatSources/hs1/heatPumpType", "air"),
                _text("/heatSources/hybrid/activeHeatSource", "hs1"),
            ),
            id="hybrid-manager-heat-pump-hs1",
        ),
        pytest.param(
            (
                _text("/heatSources/hs2/heatPumpType", "air"),
                _text("/heatSources/hybrid/activeHeatSource", "hs2"),
            ),
            id="hybrid-manager-heat-pump-hs2",
        ),
    ],
)
def test_kept_mode_counters_of_one_heat_pump_have_names_of_their_own(
    hass, plant
) -> None:
    """B2 (FX7): one heat source and a hint of a hybrid system keep the heat
    pump's collections next to the gateway's. The gateway's are named after
    the single heat pump, so the heat pump's own carry its number: no two
    counters with the same name (no entity ID with "_2")."""
    source = plant[0].path.split("/")[2]
    resources = {
        item.path: item
        for item in (
            *plant,
            _emon(GW_CH, PARTS),
            _emon(GW_DHW, PARTS),
            _emon(f"/heatSources/{source}/emon/chConsumption", PARTS),
            _emon(f"/heatSources/{source}/emon/dhwConsumption", PARTS),
            _emon(f"/heatSources/{source}/emon/totalConsumption", PARTS),
        )
    }
    found = [
        (key, name)
        for key, name, enabled in _entity_names(hass, resources)
        if enabled and (":emon:" in key or key.startswith(("heating_", "hot_water_")))
    ]
    names = [name for _, name in found]
    assert len(names) == len(set(names)), names
    own = [
        name
        for key, name in found
        if key.startswith(
            (
                f"heatSources:{source}:emon:chConsumption:",
                f"heatSources:{source}:emon:dhwConsumption:",
            )
        )
    ]
    number = source.removeprefix("hs")
    assert len(own) == 8
    assert all(name.startswith(f"Heat pump {number} \N{EN DASH} ") for name in own)
    # The heat source's total keeps the name of the single heat pump (the
    # gateway reports no total of its own here).
    total = [
        name
        for key, name in found
        if key.startswith(f"heatSources:{source}:emon:totalConsumption:")
    ]
    assert total
    assert all(name.startswith("Heat pump \N{EN DASH} ") for name in total)


async def test_a_gateway_collection_found_later_has_a_name_of_its_own(hass) -> None:
    """B2 (RV095B FX7 nit 4): the heat pump's collection got its counters
    before the gateway's collection of the same mode was found. The
    gateway's counters added then get names (and entity IDs) of their own,
    not the heat pump's with "_2"."""
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.coordinator import (
        BoschBuderusDataUpdateCoordinator,
        ResourceSnapshot,
    )
    from custom_components.bosch_buderus_heating.pointt import Gateway
    from custom_components.bosch_buderus_heating.sensor import (
        _track_resource_sensors,
    )
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="k40", firmware_version="15.00.01"),
        entry,
    )
    heat_pump_type = _text("/heatSources/hs1/heatPumpType", "air")
    heat_pump = _emon(HS1_CH, PARTS)
    coordinator.resources = {item.path: item for item in (heat_pump_type, heat_pump)}
    coordinator.update_interval = None
    now = datetime.now(UTC)
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now)
        for item in (heat_pump_type, heat_pump)
    }
    coordinator.last_update_success = True
    added: list = []
    _track_resource_sensors(entry, coordinator, added.extend)
    gateway = _emon(GW_CH, PARTS)
    coordinator.resources[GW_CH] = gateway
    snapshots = dict(coordinator.data)
    snapshots[GW_CH] = ResourceSnapshot(gateway, True, now)
    coordinator.async_set_updated_data(snapshots)
    counters = [
        item
        for item in added
        if item.entity_description.resource_path in (GW_CH, HS1_CH)
    ]
    for item in counters:
        item.hass = hass
    assert {item.entity_description.resource_path for item in counters} == {
        GW_CH,
        HS1_CH,
    }
    names = [item.name for item in counters]
    assert len(names) == len(set(names)), names


@pytest.mark.parametrize("path", [HS2_CH, HS2_DHW])
def test_a_mode_collection_without_values_gets_no_heater_counters(path) -> None:
    """RV095 STATS 3: before its first values a heat pump's collection of a
    mode gets only the counters a heat pump reports there (the heat and the
    compressor); a heater part and the electricity total follow with the
    values that report them, never as sensors that stay unknown."""
    base = path.strip("/").replace("/", ":")
    keys = _emon_keys(_hybrid(_emon(path, {})))
    assert keys == {f"{base}:outputProduced", f"{base}:compressor"}
    keys = _emon_keys(_hybrid(_emon(path, PARTS)))
    assert {f"{base}:eheater", f"{base}:total_electricity"} <= keys


def test_tc1_from_the_cloud_is_no_diagnostic_entity() -> None:
    """RV095 m17: as the same local reading, TC1 is a primary sensor."""
    description = _only(_number(TC1, 31.5, "C"))
    assert description.entity_registry_enabled_default is True
    assert description.entity_category is None
    # The disabled named readings stay diagnostic.
    assert _only(_number(SPEED, 40, "%", "integerValue")).entity_category is (
        EntityCategory.DIAGNOSTIC
    )


@pytest.mark.parametrize("path", [SILENT_START, SILENT_STOP, TD_TIME])
@pytest.mark.parametrize("unit", ["h", "s", "hours"])
def test_a_start_time_in_another_unit_is_unknown(hass, path, unit) -> None:
    """RV095 G1 nit 4: 22 in hours is no 00:22."""
    resource = _number(path, 22, "mins")
    sensor = _sensor(hass, resource)
    sensor.coordinator.data[path] = replace(
        sensor.coordinator.data[path],
        resource=replace(resource, metadata=replace(resource.metadata, unit=unit)),
    )
    assert sensor.native_value is None
    assert "minutes_after_midnight" not in (sensor.extra_state_attributes or {})


@pytest.mark.parametrize("path", [SILENT_START, TD_TIME])
@pytest.mark.parametrize("unit", [None, "", "min", "minutes"])
def test_a_start_time_in_minutes_or_without_unit_is_shown(hass, path, unit) -> None:
    sensor = _sensor(hass, _number(path, 210, unit))
    assert sensor.native_value == "03:30"
    assert sensor.extra_state_attributes["minutes_after_midnight"] == 210


@pytest.mark.parametrize("path", [SILENT_START, SILENT_STOP, TD_TIME])
@pytest.mark.parametrize("unit", ["m", "Min", "MINUTES", "minute", " mins "])
def test_a_start_time_in_any_spelling_of_minutes_is_shown(hass, path, unit) -> None:
    """RV095B FX7 nit 1: every spelling of minutes is minutes, for each time."""
    resource = _number(path, 210, unit, "integerValue")
    assert _only(resource).value_kind == "time_of_day"
    sensor = _sensor(hass, resource)
    assert sensor.native_value == "03:30"
    assert sensor.extra_state_attributes["minutes_after_midnight"] == 210


@pytest.mark.parametrize("unit", ["h", "s", "hours", "%"])
def test_a_disinfection_start_in_another_unit_keeps_its_entity(hass, unit) -> None:
    """RV095B FX7 nit 1: reported in another unit from the start, the thermal
    disinfection start time keeps its (disabled) entity, as in 0.9.4, and
    shows unknown, never a wrong time of day."""
    resource = _number(TD_TIME, 210, unit, "integerValue")
    description = _only(resource)
    assert description.value_kind == "time_of_day"
    assert description.unique_key == "dhwCircuits:dhw1:tddayTime"
    assert description.entity_registry_enabled_default is False
    sensor = _sensor(hass, resource)
    assert sensor.native_value is None
    assert "minutes_after_midnight" not in (sensor.extra_state_attributes or {})


def test_tc1_without_a_unit_keeps_its_entity(hass) -> None:
    """RV095 G1 nit 5: not stricter than before (a number without a unit)."""
    resource = _number(TC1, 31.5, None)
    description = _only(resource)
    assert not description.value_kind.startswith("unknown_")
    assert description.unique_key == "heatSources:additionalHeater:flowTemp"
    assert description.entity_registry_enabled_default is True
    assert _sensor(hass, resource).native_value == 31.5
    assert poll_group(resource) is PollGroup.FAST


@pytest.mark.parametrize(
    ("unit", "shown"), [("K", "K"), ("%", "%"), ("bar", "bar"), ("xyz", None)]
)
def test_tc1_in_another_unit_keeps_its_entity_as_in_0_9_4(hass, unit, shown) -> None:
    """RV095B UPGRADE F2: TC1 in a unit of another kind is no temperature,
    but its entity stays as in 0.9.4 (an unnamed, disabled diagnostic number
    under the same unique ID, no statistics), never an orphan the round of
    the defaults would enable."""
    resource = _number(TC1, 31.5, unit)
    description = _only(resource)
    assert description.value_kind == "unknown_number"
    assert description.unique_key == "heatSources:additionalHeater:flowTemp"
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.DIAGNOSTIC
    assert description.state_class is None
    assert description.device_class is not SensorDeviceClass.TEMPERATURE
    assert description.native_unit_of_measurement == shown
    assert _sensor(hass, resource).native_value == 31.5


@pytest.mark.parametrize(
    ("unit", "shown", "device_class"),
    [
        ("m3/h", "m³/h", SensorDeviceClass.VOLUME_FLOW_RATE),
        ("m³/h", "m³/h", SensorDeviceClass.VOLUME_FLOW_RATE),
        ("l/min", "L/min", SensorDeviceClass.VOLUME_FLOW_RATE),
        (None, None, None),
    ],
)
def test_a_ventilation_level_in_another_unit_keeps_its_entity(
    hass, unit, shown, device_class
) -> None:
    """RV095B FX7 nit 2: an air flow shows in the unit it is reported in;
    like in 0.9.4 a ventilation level keeps no long-term statistics."""
    path = LEVELS[2]
    for kind, value in (("floatValue", 120.0), ("integerValue", 120)):
        resource = _number(path, value, unit, kind)
        description = _only(resource)
        assert not description.value_kind.startswith("unknown_")
        assert description.entity_registry_enabled_default is False
        assert description.unique_key == path.strip("/").replace("/", ":")
        assert description.native_unit_of_measurement == shown
        assert description.device_class == device_class
        assert description.state_class is None
        sensor = _sensor(hass, resource)
        assert sensor.native_value == value
        assert sensor.native_unit_of_measurement == shown
        assert sensor.device_class == device_class
        assert sensor.state_class is None


@pytest.mark.parametrize("path", [SPEED, STATUS, TC1])
def test_the_named_readings_have_disabled_source_entities(hass, path) -> None:
    """RV095 DEEP 1: with a local access, the named readings get their two
    source entities (local, cloud) like every paired reading: disabled,
    diagnostic and without statistics (kept by the rule "every value")."""
    from custom_components.bosch_buderus_heating.sensor import (
        BoschBuderusSourceSensor,
        source_entity_eligible,
    )

    resource = _resource_of(path)
    description = _only(resource)
    assert source_entity_eligible(description)
    sensor = _sensor(hass, resource)
    source = BoschBuderusSourceSensor(
        sensor.coordinator, sensor.entity_description, "local"
    )
    assert source.unique_id.endswith(":source_local")
    assert source.entity_description.entity_registry_enabled_default is False
    assert source.entity_description.entity_category is EntityCategory.DIAGNOSTIC
    assert source.entity_description.state_class is None
