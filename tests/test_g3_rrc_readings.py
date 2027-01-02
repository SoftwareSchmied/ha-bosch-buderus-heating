"""G3 (GA095): the readings of a room controller without an entity before.

- Every text a room controller (RRC) sends becomes a read-only, disabled
  diagnostic sensor (owner decision GA095 question 3 = B). Identifiers,
  private data and texts another entity or function shows stay out; other
  gateways keep the rule for free text.
- The start time of the thermal disinfection is a time of day ("03:30") with
  the minutes after midnight as an attribute (question 4 = B), never a
  duration.
- The temperature gradient of a radiator valve (K/s, unit kept) and the radio
  protocol of every listed device are read again (question 7), as disabled
  sensors: the gradient with the slow group, the protocol once.
- Unique names for these readings, the eco values and the EMS interface; the
  operating mode of the gateway is read with the slow group, no longer like a
  measurement.
"""

from __future__ import annotations

import math
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    entity_id_names,
    rrc_contracts,
    time_of_day,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.entity_use import entity_use
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    RequestMetrics,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    UNKNOWN_FLAG,
    UNKNOWN_TEXT,
    PollGroup,
    poll_group,
    resource_name,
    unknown_entity_kind,
)
from custom_components.bosch_buderus_heating.rrc import device_setting_paths
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from tests import test_x40_golden as golden
from tests.ha_test_helpers import MockConfigEntry
from tests.test_entity_use import GATEWAY, later, register
from tests.test_entity_use import entity as use_entity

# Path, a value as a controller sends it, English and German name.
TEXTS = (
    ("/gateway/displayType", "LCD", "Display type", "Displaytyp"),
    ("/gateway/housingType", "standard", "Housing type", "Gehäusetyp"),
    ("/gateway/operatingMode", "normal", "Operating mode", "Betriebsart"),
    ("/gateway/time/clockType", "24h", "Clock type", "Uhrtyp"),
    ("/gateway/time/connected", "yes", "Time source connected", "Zeitquelle verbunden"),
    ("/gateway/time/startup", "2026-12-01T06:00:00", "Start-up time", "Startzeitpunkt"),
    (
        "/gateway/time/startupWifi",
        "2026-12-01T06:01:00",
        "Wi-Fi start-up time",
        "Startzeitpunkt WLAN",
    ),
    ("/gateway/region", "DE", "Region", "Region"),
    ("/gateway/localisation", "de_DE", "Localisation", "Lokalisierung"),
    ("/gateway/versionFirmwareBuild", "0000AA", "Firmware build", "Firmware-Build"),
    ("/gateway/zigbee/versionFirmware", "1.2.3", "Zigbee firmware", "Zigbee-Firmware"),
    ("/gateway/ui/splashScreen", "clock", "Splash screen", "Ruhebildschirm"),
    ("/heatingCircuits/hc1/type", "floor", "Heating system type", "Heizsystem-Typ"),
    (
        "/heatingCircuits/hc1/typeRoomControl",
        "floor",
        "Room control type",
        "Art der Raumregelung",
    ),
    ("/zones/zn1/heatingType", "radiator", "Heating system", "Heizsystem"),
    ("/dhwCircuits/dhw1/state", "on", "State", "Zustand"),
    (
        "/system/interfaces/ems/enabled",
        "yes",
        "EMS interface enabled",
        "EMS-Schnittstelle aktiviert",
    ),
    ("/devices/device2/protocol", "homematicip", "Radio protocol", "Funkprotokoll"),
)
CONTROLLED_TEXTS = frozenset(
    {"/gateway/ui/splashScreen", "/heatingCircuits/hc1/typeRoomControl"}
)
TEXT_PATHS = tuple(path for path, *_ in TEXTS)


def text(path: str, value: object, **meta: Any) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=value is not None,
        metadata=ResourceMetadata(resource_type="stringValue", **meta),
    )


def number(path: str, value: object, unit: str | None, **meta: Any) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=value is not None,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit, **meta),
    )


def rrc_descriptions(*items: Resource) -> dict[str, Any]:
    return {
        item.resource_path: item
        for item in build_sensor_descriptions(
            {resource.path: resource for resource in items}, rrc_plant=True
        )
    }


# ------------------------------------------------------------------ texts


@pytest.mark.parametrize(("path", "value", "english", "german"), TEXTS)
def test_a_text_of_a_room_controller_becomes_a_disabled_text_sensor(
    path: str, value: str, english: str, german: str
) -> None:
    item = text(path, value)
    assert unknown_entity_kind(item, rrc_plant=True) == UNKNOWN_TEXT
    # Without the rule of a gateway free text stays out: it could carry an
    # identifier. An iCom gateway keeps that rule; the cloud of a K30/K40
    # heat pump shows such a text as well (G1, the same decision 3 B).
    assert unknown_entity_kind(item) is None
    assert not build_sensor_descriptions({path: item}, icom=True)
    description = rrc_descriptions(item)[path]
    # L-21, R-08: the splash screen and the room control type have a
    # selection of their own; their reading is its mirror.
    assert description.value_kind == (
        "value" if path in CONTROLLED_TEXTS else "unknown_text"
    )
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.DIAGNOSTIC
    assert description.device_class is None
    assert description.native_unit_of_measurement is None
    assert description.state_class is None
    assert description.options is None
    # A name of its own in every language, never two alike.
    assert resource_name(path, language="en", rrc_plant=True) == english
    assert resource_name(path, language="de", rrc_plant=True) == german


def test_the_names_of_the_new_readings_are_unique_per_group() -> None:
    names = [english for *_, english, _ in TEXTS]
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("value", ["true", "FALSE"])
def test_true_and_false_stay_on_and_off(value: str) -> None:
    item = text("/gateway/displayType", value)
    assert unknown_entity_kind(item, rrc_plant=True) == UNKNOWN_FLAG
    assert rrc_descriptions(item)[item.path].value_kind == "unknown_flag"


@pytest.mark.parametrize(
    "item",
    [
        # Identifiers, private data and names (unchanged rules).
        text("/gateway/serialnumber", "1234-5678"),
        text("/gateway/identificationKey", "abcd"),
        text("/gateway/productID", "x"),
        text("/gateway/user/email", "someone@example.invalid"),
        text("/gateway/installer/phone", "0123"),
        text("/system/location/localization", "somewhere"),
        text("/gateway/uuid", "u-u-i-d"),
        text("/zones/zn1/name", "V29obnppbW1lcg=="),
        # Texts another entity or function shows.
        text("/gateway/DateTime", "2026-12-10T06:30:00+01:00 Th"),
        text("/gateway/time/current", "2026-12-10T06:30:00"),
        text("/gateway/time/timeZone", "Europe/Berlin"),
        text("/gateway/productType", "RRC 2.0"),
        text("/zones/zn1/icon", "living_room"),
        text("/dhwCircuits/dhw1/hotWaterSystem", "storage"),
        text("/gateway/pirSensitivity", "medium"),
        text("/dhwCircuits/dhw1/thermalDisinfect/lastResult", "SUCCESSFUL"),
        text("/heatingCircuits/hc1/operatingSeason", "heating"),
        text("/gateway/update/state", "idle"),
        text("/system/interfaces/ems/connectionType", "wired"),
        text("/system/appliance/displayCode", "-"),
        # A setting with a control of its own.
        text(
            "/dhwCircuits/dhw1/thermalDisinfect/weekDay",
            "Mo",
            writable=True,
            allowed_values=("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su", "Ed"),
        ),
    ],
)
def test_identifiers_and_texts_shown_elsewhere_get_no_text_sensor(
    item: Resource,
) -> None:
    descriptions = build_sensor_descriptions({item.path: item}, rrc_plant=True)
    assert all(item.value_kind != "unknown_text" for item in descriptions)


def test_a_setting_without_a_control_keeps_its_text() -> None:
    """Its reading is the only place it shows (not writable)."""
    item = text("/dhwCircuits/dhw1/thermalDisinfect/weekDay", "Mo")
    description = rrc_descriptions(item)[item.path]
    assert description.value_kind == "unknown_text"


# ------------------------------------------------------- eco values, names


@pytest.mark.parametrize(
    ("path", "english", "german"),
    [
        ("/gateway/eco/factor1", "Eco factor 1", "Eco-Faktor 1"),
        ("/gateway/eco/factor2", "Eco factor 2", "Eco-Faktor 2"),
        ("/gateway/eco/item1", "Eco item 1", "Eco-Element 1"),
        ("/gateway/eco/item2", "Eco item 2", "Eco-Element 2"),
        ("/gateway/ui/eco", "Eco display", "Eco-Anzeige"),
    ],
)
def test_the_eco_values_have_unique_names(path: str, english: str, german: str) -> None:
    item = number(path, 1.0, None)
    description = rrc_descriptions(item)[path]
    assert description.value_kind == "unknown_number"
    assert description.entity_registry_enabled_default is False
    assert resource_name(path, language="en", rrc_plant=True) == english
    assert resource_name(path, language="de", rrc_plant=True) == german
    assert poll_group(item, rrc_plant=True) is PollGroup.SLOW


@pytest.mark.parametrize(
    "path",
    [
        *(item[0] for item in TEXTS),
        "/gateway/eco/factor1",
        "/gateway/eco/factor2",
        "/gateway/eco/item1",
        "/gateway/eco/item2",
        "/gateway/ui/eco",
        "/system/interfaces/ems/enabled",
        "/devices/device2/etrv/temperatureGradient",
        "/devices/device2/protocol",
        "/devices/device9/protocol",
    ],
)
def test_a_renamed_reading_keeps_its_entity_id(path: str) -> None:
    """N15: a reading named now keeps the entity ID of its unnamed sensor."""
    unique_id = "gateway-one:" + path.strip("/").replace("/", ":")
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id)


# ------------------------------------------------------------ poll groups


@pytest.mark.parametrize(
    ("item", "group"),
    [
        (text("/gateway/operatingMode", "normal"), PollGroup.SLOW),
        (text("/gateway/displayType", "LCD"), PollGroup.STATIC),
        (text("/gateway/housingType", "x"), PollGroup.STATIC),
        (text("/gateway/time/clockType", "24h", writable=True), PollGroup.STATIC),
        (text("/gateway/region", "DE"), PollGroup.STATIC),
        (text("/gateway/localisation", "de_DE"), PollGroup.STATIC),
        (text("/gateway/versionFirmwareBuild", "0000AA"), PollGroup.STATIC),
        (text("/heatingCircuits/hc1/type", "floor", writable=True), PollGroup.STATIC),
        (
            text("/heatingCircuits/hc1/typeRoomControl", "floor", writable=True),
            PollGroup.STATIC,
        ),
        (text("/zones/zn1/heatingType", "floor", writable=True), PollGroup.STATIC),
        (text("/gateway/ui/splashScreen", "clock", writable=True), PollGroup.SLOW),
        (text("/dhwCircuits/dhw1/state", "on"), PollGroup.SLOW),
        (text("/gateway/time/connected", "yes"), PollGroup.SLOW),
        (text("/system/interfaces/ems/enabled", "true", writable=True), PollGroup.SLOW),
        (
            number("/devices/device2/etrv/temperatureGradient", 0.01, "K/s"),
            PollGroup.SLOW,
        ),
        (text("/devices/device2/protocol", "homematicip"), PollGroup.STATIC),
    ],
)
def test_poll_groups_of_a_room_controller(item: Resource, group: PollGroup) -> None:
    assert poll_group(item, rrc_plant=True) is group


def test_other_gateways_keep_their_poll_groups() -> None:
    item = text("/gateway/operatingMode", "normal")
    assert poll_group(item) is poll_group(item, rrc_plant=False)
    assert rrc_contracts.poll_group(item.path) is PollGroup.SLOW


# --------------------------------------------------------- device leaves


def _device_list(*types: str) -> Resource:
    return Resource(
        "/devices/list",
        value=[
            {"id": index, "type": kind} for index, kind in enumerate(types, start=1)
        ],
        has_value=True,
        metadata=ResourceMetadata(resource_type="deviceArray"),
    )


def test_every_device_reads_its_protocol_and_a_valve_its_gradient() -> None:
    # R-10: the room and the name of a radio device come last.
    valve = rrc_contracts.device_leaves("thermostat_valve")
    assert valve[-4:] == ("etrv/temperatureGradient", "protocol", "name", "zone")
    for kind in (
        "room_thermostat",
        "device_underfloor_heating",
        "thermostat",
        "repeater",
    ):
        leaves = rrc_contracts.device_leaves(kind)
        assert "protocol" in leaves
        assert leaves[-1] in ("protocol", "zone")
        assert not any(leaf.endswith("temperatureGradient") for leaf in leaves)
    # The controller itself reads neither its room nor its name.
    assert rrc_contracts.device_leaves("thermostat")[-1] == "protocol"


def test_the_new_leaves_come_after_every_other_leaf() -> None:
    """A discovery limit drops them first."""
    paths = device_setting_paths(_device_list("thermostat_valve", "room_thermostat"))
    new = [
        index
        for index, path in enumerate(paths)
        if path.endswith(("/temperatureGradient", "/protocol", "/name", "/zone"))
    ]
    # Gradient and protocol (G3), room and name of both devices (R-10).
    assert len(new) == 7
    assert min(new) > max(index for index in range(len(paths)) if index not in new)


def test_the_gradient_keeps_its_unit() -> None:
    path = "/devices/device2/etrv/temperatureGradient"
    description = rrc_descriptions(number(path, 0.004, "K/s"))[path]
    assert description.value_kind == "unknown_number"
    assert description.native_unit_of_measurement == "K/s"
    assert description.device_class is None
    assert description.entity_registry_enabled_default is False
    assert resource_name(path, language="en", rrc_plant=True) == "Temperature gradient"


# ---------------------------------------------------------- start time


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (210, "mins", 210),
        (210.0, "mins", 210),
        (0, "mins", 0),
        (1439, None, 1439),
        (210.6, "min", 210),
        (1440, "mins", None),
        (-1, "mins", None),
        (True, "mins", None),
        ("210", "mins", None),
        (math.nan, "mins", None),
        (math.inf, "mins", None),
        (210, "s", None),
        (None, "mins", None),
    ],
)
def test_minutes_after_midnight(
    value: object, unit: str | None, expected: int | None
) -> None:
    assert time_of_day.minutes(value, unit) == expected


@pytest.mark.parametrize(
    ("path", "value", "unit", "expected"),
    [
        # A room controller (G3): seconds cut off, no 24:00, minutes only.
        ("/dhwCircuits/dhw1/thermalDisinfect/time", 210.6, "mins", 210),
        ("/dhwCircuits/dhw1/thermalDisinfect/time", 1440, "mins", None),
        ("/dhwCircuits/dhw1/thermalDisinfect/time", 210, "s", None),
        # The cloud of a K30/K40 (G1): whole minutes up to 24:00, in minutes
        # or without a unit (RV095: 22 in hours is no 00:22).
        ("/system/silentMode/stopTime", 1440, "mins", 1440),
        ("/system/silentMode/startTime", 12.5, "mins", None),
        ("/dhwCircuits/dhw1/tddayTime", 210, None, 210),
        ("/dhwCircuits/dhw1/tddayTime", 210, "s", None),
        ("/system/silentMode/startTime", 22, "h", None),
    ],
)
def test_each_source_keeps_its_rule_of_a_time(
    path: str, value: object, unit: str, expected: int | None
) -> None:
    assert time_of_day.reading_minutes(path, value, unit) == expected


@pytest.mark.parametrize(
    ("minutes", "shown"), [(0, "00:00"), (210, "03:30"), (1439, "23:59"), (5, "00:05")]
)
def test_the_time_of_day_text(minutes: int, shown: str) -> None:
    assert time_of_day.text(minutes) == shown


@pytest.mark.parametrize("rrc_plant", [True, False])
def test_the_disinfection_start_time_is_no_duration(rrc_plant: bool) -> None:
    path = "/dhwCircuits/dhw1/thermalDisinfect/time"
    item = number(path, 210.0, "mins", writable=True, minimum=0.0, maximum=1435.0)
    (description,) = (
        item
        for item in build_sensor_descriptions({path: item}, rrc_plant=rrc_plant)
        if item.resource_path == path
    )
    assert description.value_kind == "time_of_day"
    assert description.native_unit_of_measurement is None
    assert description.device_class is None
    assert description.state_class is None
    # The unique ID stays the one of before.
    assert description.unique_key == "dhwCircuits:dhw1:thermalDisinfect:time"


# ------------------------------------------- end to end in Home Assistant


def _wire(path: str, kind: str, value: object, **extra: Any) -> dict[str, Any]:
    return {
        "id": path,
        "type": kind,
        "writeable": 0,
        "recordable": 0,
        "value": value,
        **extra,
    }


def _g3_plant() -> golden.Plant:
    """The TC100.2 plant of the golden master with the readings of G3."""
    extra = golden._wire(
        [
            _wire("/gateway/displayType", "stringValue", "LCD"),
            _wire("/gateway/region", "stringValue", "DE"),
            _wire("/gateway/localisation", "stringValue", "de_DE"),
            _wire("/gateway/operatingMode", "stringValue", "normal"),
            _wire("/gateway/time/timeZone", "stringValue", "Europe/Berlin"),
            _wire("/gateway/eco/factor1", "floatValue", 2.0),
            _wire(
                "/dhwCircuits/dhw1/thermalDisinfect/time",
                "floatValue",
                210.0,
                unitOfMeasure="mins",
            ),
        ]
    )
    base = golden.PLANTS["rrc_tc100"]
    tree = golden.with_containers({**golden._tc100_tree(), **extra})
    return golden.Plant(
        "g3_tc100",
        base.kind,
        base.describe,
        base.source,
        golden._cloud(tree, forbidden=set(), missing_as_500=False),
        base.gateway,
        base.options,
    )


async def _enabled_snapshot(
    hass: HomeAssistant, freezer: Any, monkeypatch: pytest.MonkeyPatch, plant: Any
) -> dict[str, Any]:
    create = er.EntityRegistry.async_get_or_create

    def enabled(self: er.EntityRegistry, *args: Any, **kwargs: Any) -> Any:
        kwargs["disabled_by"] = None
        return create(self, *args, **kwargs)

    monkeypatch.setattr(er.EntityRegistry, "async_get_or_create", enabled)
    freezer.move_to(golden.FROZEN)
    return await golden.build_snapshot(hass, plant)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_texts_and_start_time_reach_home_assistant(
    hass: HomeAssistant, freezer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = await _enabled_snapshot(hass, freezer, monkeypatch, _g3_plant())
    states = snapshot["states"]
    assert states["sensor gateway-one:gateway:displayType"]["state"] == "LCD"
    assert states["sensor gateway-one:gateway:region"]["state"] == "DE"
    assert states["sensor gateway-one:gateway:localisation"]["state"] == "de_DE"
    assert states["sensor gateway-one:gateway:operatingMode"]["state"] == "normal"
    # L-21: the time zone also feeds the calendars; its reading is a
    # diagnostic sensor (disabled by default) beside its selection.
    assert "sensor gateway-one:gateway:time:timeZone" in states
    start = states["sensor gateway-one:dhwCircuits:dhw1:thermalDisinfect:time"]
    assert start["state"] == "03:30"
    assert start["attributes"][time_of_day.ATTRIBUTE] == 210
    assert "unit_of_measurement" not in start["attributes"]
    assert "device_class" not in start["attributes"]
    assert "state_class" not in start["attributes"]
    entities = {
        f"{item['platform']} {item['unique_id']}": item for item in snapshot["entities"]
    }
    zone = entities["sensor gateway-one:gateway:time:timeZone"]
    assert zone["entity_category"] == "diagnostic"
    display = entities["sensor gateway-one:gateway:displayType"]
    assert display["original_name"].endswith("Display type")
    assert entities["sensor gateway-one:gateway:eco:factor1"]["original_name"].endswith(
        "Eco factor 1"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_gradient_and_protocol_of_the_radio_devices_reach_home_assistant(
    hass: HomeAssistant, freezer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = await _enabled_snapshot(
        hass, freezer, monkeypatch, golden.PLANTS["rrc_ct200"]
    )
    states = snapshot["states"]
    gradient = states["sensor gateway-one:devices:device2:etrv:temperatureGradient"]
    assert gradient["attributes"]["unit_of_measurement"] == "K/s"
    float(gradient["state"])
    protocol = states["sensor gateway-one:devices:device1:protocol"]
    assert protocol["state"] == "homematicip"
    # Only the valves read a gradient.
    assert "sensor gateway-one:devices:device9:bwth:temperatureGradient" not in states


# ------------------------------------------------------- unused readings


async def test_unused_readings_of_the_contract_are_read_hourly(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GA095 question 7: while only disabled entities show a reading of this
    contract it is read once an hour instead of every 15 minutes; another
    slow reading keeps its group, and an enabled one is read slowly again."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway(GATEWAY), entry
    )
    monkeypatch.setattr(
        coordinator, "control_context", lambda: ControlContext(rrc_plant=True)
    )
    gradient = "/devices/device2/etrv/temperatureGradient"
    eco = "/gateway/eco/factor1"
    firmware = "/gateway/versionFirmware"
    coordinator.resources = {
        gradient: number(gradient, 0.004, "K/s"),
        eco: number(eco, 2.0, None),
        firmware: text(firmware, "05.04.00"),
    }
    coordinator._rebuild_poll_groups()
    assert set(coordinator._paths_by_group[PollGroup.SLOW]) == {
        gradient,
        eco,
        firmware,
    }
    use = entity_use(hass, entry)
    ids = {}
    for path in (gradient, eco, firmware):
        key = f"{GATEWAY}:{path}"
        use.note("sensor", use_entity(key, path))
        ids[path] = register(hass, entry, "sensor", key)
    await later(hass)
    assert set(coordinator._paths_by_group[PollGroup.HOURLY]) == {gradient, eco}
    assert coordinator._paths_by_group[PollGroup.SLOW] == (firmware,)
    # Enabled: back at the slow pace.
    er.async_get(hass).async_update_entity(ids[gradient], disabled_by=None)
    await later(hass)
    assert gradient in coordinator._paths_by_group[PollGroup.SLOW]
    assert coordinator._paths_by_group[PollGroup.HOURLY] == (eco,)
    # Another gateway keeps the slow group of the same unused reading.
    monkeypatch.setattr(coordinator, "control_context", lambda: ControlContext())
    coordinator._rebuild_poll_groups()
    assert eco in coordinator._paths_by_group[PollGroup.SLOW]
    assert eco not in coordinator._paths_by_group.get(PollGroup.HOURLY, ())
    await coordinator.async_shutdown()
