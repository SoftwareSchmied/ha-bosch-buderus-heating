"""FX2: the free-text sensors of the cloud (K30/K40 and every other cloud
gateway except iCom), the room controllers and the local access.

- One rule for every free text (m1): at most 255 characters, line breaks and
  tabs as spaces, control characters and lone surrogates removed; the other
  texts of the iCom gateway accesses as well.
- Stricter rules of the path for a free text (m2): compound, lower-case and
  plural names of secrets, identifiers, people, contact and network data
  never become a text sensor, in the cloud and locally alike. Numbers and
  states keep their rules.
- The rule holds on every cloud gateway except iCom (m3); a text whose name
  another reading of its group has is named with the part of its path, so no
  entity ID gets "_2".
- On and off show translated (m13), every other text as reported (also
  start, stop, active and inactive); the part of the room controller's text
  check that only depends on the path is worked out once (m22).
- Review RV095B: codes and identifiers in every spelling stay out (F1), the
  unique name counts every path of the plant, not only the readings
  available now (F3), and a state, mode, type or version keeps its sensor,
  whatever the words before it (F4).
- The removed generic sensor of the tariff switch has no name or entity ID
  protection left.

Every value is synthetic.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating import (
    entity_id_names,
    rrc_contracts,
    sensor,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.local_only import (
    MAX_TEXT,
    TEXT,
    shown_text,
)
from custom_components.bosch_buderus_heating.local_plant_view import local_sensor
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    UNKNOWN_NUMBER,
    UNKNOWN_TEXT,
    private_free_text,
    qualified_text_name,
    resource_name,
    unknown_entity_kind,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
    gateway_access_state,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_c7_signals import answer, shown, signal
from tests.test_sensor import _sensor

LONE_SURROGATE = "\ud800"


INTEGRATION = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


def _text(path: str, value: object = "abc", **meta: object) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", **meta),
    )


def _texts(resources: list[Resource], *, rrc_plant: bool = False):
    return {
        item.resource_path: item
        for item in build_sensor_descriptions(
            {resource.path: resource for resource in resources}, rrc_plant=rrc_plant
        )
        if item.value_kind == "unknown_text"
    }


def _entities(hass, resources: list[Resource]) -> dict[str, BoschBuderusSensor]:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="MX300", firmware_version="1.2.3"),
        entry,
    )
    coordinator.resources = {item.path: item for item in resources}
    coordinator.update_interval = None
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, datetime.now(UTC)) for item in resources
    }
    coordinator.last_update_success = True
    return {
        item.resource_path: BoschBuderusSensor(coordinator, item)
        for item in build_sensor_descriptions(coordinator.resources)
    }


# ------------------------------------------------------- m1: one text rule


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("x" * 300, "x" * MAX_TEXT),
        ("  padded  ", "padded"),
        ("line\nbreak\ttab", "line break tab"),
        ("nul\x00here", "nulhere"),
        ("bell\x07", "bell"),
        ("lone" + LONE_SURROGATE + "surrogate", "lonesurrogate"),
        ("Umlaute äöü ß", "Umlaute äöü ß"),
        ("\x00\x01", None),
        ("", None),
        ("   ", None),
        (" " + "y" * 254 + "\n z", "y" * 254),
    ],
)
def test_one_rule_for_every_free_text(value: str, expected: str | None) -> None:
    assert shown_text(value) == expected
    # The cloud and the room controller (G1, G3) and the other texts of the
    # iCom gateway accesses follow the same rule.
    assert sensor._text_reading(value) == expected
    assert gateway_access_state(value) == expected


def test_a_cloud_text_is_bounded_and_printable(hass) -> None:
    resource = _text(
        "/heatSources/hs1/futureText", "a\x00b" + LONE_SURROGATE + "c" + "d" * 300
    )
    entity = _sensor(hass, resource)
    assert entity.entity_description.value_kind == "unknown_text"
    value = entity.native_value
    assert value == ("abc" + "d" * 300)[:MAX_TEXT]
    assert value.isprintable()


def test_a_local_text_is_cleaned_the_same_way() -> None:
    _, value = shown(signal("SRC.Some.Text", "a\x07b\nc"))
    assert value == "ab c"


# ------------------------------------------------------- m2: private paths


PRIVATE_TEXT_PATHS = (
    "/gateway/userpassword",
    "/gateway/UserPassword",
    "/gateway/passcode",
    "/gateway/passphrase",
    "/gateway/pwd",
    "/gateway/psk",
    "/gateway/wpa",
    "/gateway/credentials",
    "/gateway/apikey",
    "/gateway/accessTokens",
    "/gateway/authTokens",
    "/gateway/keys",
    "/gateway/login",
    "/gateway/session",
    "/gateway/jwt",
    "/gateway/otp",
    "/gateway/userid",
    "/gateway/deviceid",
    "/gateway/gwid",
    "/gateway/sn",
    "/system/appliance/sno",
    "/gateway/iccid",
    "/gateway/sim",
    "/gateway/simNumber",
    "/gateway/eMail",
    "/gateway/EMail",
    "/gateway/contact/mail",
    "/gateway/telephone",
    "/gateway/contact/telephone",
    "/gateway/tel",
    "/gateway/mobile",
    "/gateway/street",
    "/gateway/city",
    "/gateway/userName",
    "/system/ownerName",
    "/system/installerName",
    "/gateway/contactName",
    "/gateway/companyName",
    "/gateway/company",
    "/gateway/dealer",
    "/gateway/servicePartner",
    "/gateway/displayName",
    "/gateway/deviceName",
    "/gateway/hmip/networkName",
    "/gateway/hmip/authCode",
    "/gateway/pairing/code",
    "/gateway/activationCode",
    "/gateway/registrationCode",
    "/gateway/zigbee/eui64",
    "/gateway/remoteAccess/url",
    "/gateway/remote/serverUrl",
    "/gateway/dns",
    "/gateway/router",
    "/gateway/network/gateway",
    "/system/autoAway/users/us1/present",
    "/heatingCircuits/hc1/label",
    # RV095B F1: codes and identifiers as one lower-case word, codes that
    # install or set something up, network addresses.
    "/gateway/remote/pincode",
    "/gateway/remote/pairingcode",
    "/gateway/remote/activationcode",
    "/gateway/remote/otpcode",
    "/gateway/installer/accesscode",
    "/gateway/zigbee/installCode",
    "/gateway/zigbee/installcode",
    "/gateway/matter/setupCode",
    "/gateway/matter/setupcode",
    "/gateway/matter/onboardingPayload",
    "/gateway/hmip/accesspointid",
    "/gateway/hmip/accessPointId",
    "/gateway/zigbee/extendedpanid",
    "/gateway/zigbee/panId",
    "/devices/device1/guid",
    "/devices/device1/deviceGuid",
    "/devices/device1/udid",
    "/gateway/cloud/endpoint",
    "/gateway/cloud/server",
    "/gateway/cloud/mqttServer",
    "/gateway/thread/meshLocalPrefix",
    "/system/geo/position",
    # A name someone gave stays out, also next to the names of a type.
    "/zones/zn1/zoneName",
    "/system/program/programName",
)


# Test ids name these paths without the words of the API fields.
_PATH_IDS = {
    "/gateway/userpassword": "/gateway/userpass",
    "/gateway/UserPassword": "/gateway/UserPass",
    "/gateway/credentials": "/gateway/access_data",
    "/gateway/apikey": "/gateway/api_access",
    "/gateway/accessTokens": "/gateway/accessKeys",
    "/gateway/authTokens": "/gateway/authKeys",
    "/gateway/tokenState": "/gateway/keyState",
    "/gateway/tokenVersion": "/gateway/keyVersion",
}


def _path_id(path: str) -> str:
    return _PATH_IDS.get(path, path)


@pytest.mark.parametrize("path", PRIVATE_TEXT_PATHS, ids=_path_id)
def test_a_private_path_gets_no_free_text_sensor(path: str) -> None:
    resource = _text(path)
    assert private_free_text(path)
    assert unknown_entity_kind(resource, text=True) is None
    assert unknown_entity_kind(resource, rrc_plant=True) is None
    assert not _texts([resource])
    assert not _texts([resource], rrc_plant=True)


@pytest.mark.parametrize(
    "name",
    [
        "SC.HC1.Name",
        pytest.param("GWEEBUS.UserPassword", id="GWEEBUS.UserPass"),
        pytest.param("GWEEBUS.AccessTokens", id="GWEEBUS.AccessKeys"),
        "GWEEBUS.NetworkName",
        "GWEEBUS.Contact.Mail",
        "SRC.OwnerName",
        "SRC.eui64",
    ],
)
def test_a_private_local_text_gets_no_entity(name: str) -> None:
    sensor_, reason = local_sensor(signal(name, "abc"))
    assert sensor_ is None and reason == "private"


def test_a_local_number_of_such_a_name_keeps_its_entity() -> None:
    """Only a text is checked more strictly."""
    assert local_sensor(signal("GWEEBUS.NetworkName", 5))[0] is not None


# The free texts seen in diagnostics and fixtures: they keep their sensor.
SHOWN_TEXT_PATHS = (
    "/dhwCircuits/dhw1/extraDhw",
    "/dhwCircuits/dhw1/state",
    "/dhwCircuits/dhw1/thermalDisinfect/lastResult",
    "/gateway/displayType",
    "/gateway/housingType",
    "/gateway/localisation",
    "/gateway/operatingMode",
    "/gateway/region",
    "/gateway/time/clockType",
    "/gateway/time/connected",
    "/gateway/time/startup",
    "/gateway/ui/splashScreen",
    "/gateway/versionFirmwareBuild",
    "/gateway/versionServicePack",
    "/gateway/zigbee/versionFirmware",
    "/heatingCircuits/hc1/control",
    "/heatingCircuits/hc1/typeRoomControl",
    "/system/appliance",
    "/system/appliance/blockingError",
    "/system/appliance/displayCode",
    "/system/interfaces/ems/connectionType",
    "/zones/zn1/heatingType",
    "/zones/zn1/icon",
    "/heatSources/hs1/safetyBoard/status",
    "/devices/device1/protocol",
    "/devices/device1/etrv/valveState",
    "/system/appliance/errorCode",
)


@pytest.mark.parametrize("path", SHOWN_TEXT_PATHS)
def test_the_texts_seen_so_far_keep_their_sensor(path: str) -> None:
    assert not private_free_text(path)
    assert unknown_entity_kind(_text(path), text=True) == UNKNOWN_TEXT


# RV095B F4: a state, mode, type or version, and the name of a product, model,
# type or time zone, name no one: they keep their sensor.
STATE_TEXT_PATHS = (
    "/gateway/authState",
    "/gateway/authorizationState",
    "/gateway/tokenState",
    "/gateway/remote/pincodeStatus",
    "/gateway/timeZoneName",
    "/gateway/timezoneName",
    "/heatSources/hs1/productName",
    "/heatSources/hs1/modelName",
    "/heatSources/hs1/brandName",
    "/devices/device1/deviceTypeName",
    "/system/dealerMode",
    "/gateway/partnerMode",
    "/gateway/simMode",
    "/gateway/session/type",
    "/gateway/tokenVersion",
)


@pytest.mark.parametrize("path", STATE_TEXT_PATHS, ids=_path_id)
def test_a_state_or_type_text_keeps_its_sensor(path: str) -> None:
    assert not private_free_text(path)
    assert unknown_entity_kind(_text(path), text=True) == UNKNOWN_TEXT
    assert unknown_entity_kind(_text(path), rrc_plant=True) == UNKNOWN_TEXT


@pytest.mark.parametrize(
    "name",
    ["GWEEBUS.PinCode", "GWEEBUS.pincode", "GWEEBUS.SetupCode", "SRC.DeviceGuid"],
)
def test_a_local_code_or_identifier_text_gets_no_entity(name: str) -> None:
    sensor_, reason = local_sensor(signal(name, "abc"))
    assert sensor_ is None and reason == "private"


@pytest.mark.parametrize("name", ["GWEEBUS.AuthState", "SRC.ProductName"])
def test_a_local_state_or_type_text_keeps_its_entity(name: str) -> None:
    sensor_, _ = shown(signal(name, "something"))
    assert sensor_.definition.kind == TEXT


@pytest.mark.parametrize(
    "name", ["SRC.Some.Text", "GWEEBUS.Status", "HYBMAN.SmartGridMode"]
)
def test_the_local_texts_seen_so_far_keep_their_entity(name: str) -> None:
    sensor_, _ = shown(signal(name, "something"))
    assert sensor_.definition.kind == TEXT


@pytest.mark.parametrize(
    "path",
    [
        "/heatSources/fallbackOperation/status",
        "/devices/device1/rfTimeofConnectionLost",
        "/devices/device1/versionFirmware",
    ],
)
def test_the_reviewed_local_texts_keep_their_entity(path: str) -> None:
    assert not private_free_text(path)
    sensor_, _ = shown(answer(path, "something"))
    assert sensor_.definition.kind == TEXT


def test_a_number_of_such_a_path_keeps_its_entity() -> None:
    """Only a free text is checked more strictly: numbers and states keep
    their rules, so no entity of 0.9.4 is lost."""
    path = "/heatSources/hs1/sessionCount"
    assert private_free_text(path)
    number = Resource(
        path,
        value=3,
        has_value=True,
        metadata=ResourceMetadata(resource_type="integerValue"),
    )
    assert unknown_entity_kind(number, text=True) == UNKNOWN_NUMBER


# ------------------------------------------- m3: every gateway, unique names


def test_every_cloud_gateway_except_icom_shows_free_text() -> None:
    """The rule holds on every cloud gateway except iCom (the descriptions do
    not depend on the device type); a room controller has its own rules."""
    resource = _text("/gateway/versionServicePack", "SP2")
    assert _texts([resource])
    assert not [
        item
        for item in build_sensor_descriptions({resource.path: resource}, icom=True)
        if item.value_kind == "unknown_text"
    ]


async def test_free_text_of_another_cloud_gateway_reaches_an_entity(hass) -> None:
    """The entity helper sets up an MX300 gateway, no K30/K40."""
    entity = _sensor(hass, _text("/gateway/versionServicePack", "SP2"))
    assert entity.entity_description.value_kind == "unknown_text"
    assert entity.native_value == "SP2"


def test_a_text_named_like_another_reading_of_its_group_names_its_part() -> None:
    state = _text("/dhwCircuits/dhw1/state", "on")
    disinfection = _text("/dhwCircuits/dhw1/thermalDisinfect/state", "idle")
    texts = _texts([state, disinfection])
    assert texts[state.path].qualified_name is False
    assert texts[disinfection.path].qualified_name is True
    english = qualified_text_name(disinfection.path, language="en")
    german = qualified_text_name(disinfection.path, language="de")
    assert english == "Thermal Disinfect \N{EN DASH} " + resource_name(
        disinfection.path, language="en"
    )
    assert german.endswith(resource_name(disinfection.path, language="de"))
    assert english != resource_name(state.path, language="en")
    # Alone it keeps the name of its last word.
    assert _texts([disinfection])[disinfection.path].qualified_name is False


def test_a_text_named_like_a_known_reading_names_its_part() -> None:
    flag = _text("/system/fireplace/enabled", "true")
    text = _text("/system/autoAway/enabled", "partly")
    texts = _texts([flag, text])
    assert texts[text.path].qualified_name is True
    assert texts[text.path].name.startswith("Auto Away \N{EN DASH} ")


def test_texts_of_other_groups_keep_their_names() -> None:
    first = _text("/devices/device1/etrv/valveState", "adapted")
    second = _text("/devices/device2/etrv/valveState", "adapted")
    texts = _texts([first, second], rrc_plant=True)
    assert not any(item.qualified_name for item in texts.values())


def test_the_unique_name_counts_every_path_of_the_plant() -> None:
    """RV095B F3: a text found while its namesake cannot be read (only the
    readings available now, the plant's paths as context) gets the name it
    gets at the next start, with every reading."""
    sibling = _text("/dhwCircuits/dhw1/state", "on")
    deep = _text("/dhwCircuits/dhw1/thermalDisinfect/state", "idle")
    at_start = _texts([sibling, deep])[deep.path]
    (found,) = (
        item
        for item in build_sensor_descriptions(
            {deep.path: deep}, context={deep.path: deep, sibling.path: sibling}
        )
        if item.resource_path == deep.path
    )
    assert at_start.qualified_name is found.qualified_name is True
    assert found.name == at_start.name
    # A path of another group does not count.
    other_group = _text("/dhwCircuits/dhw2/state", "on")
    (other,) = (
        item
        for item in build_sensor_descriptions(
            {deep.path: deep},
            context={deep.path: deep, other_group.path: other_group},
        )
        if item.resource_path == deep.path
    )
    assert other.qualified_name is False


async def test_the_entity_takes_the_qualified_name(hass) -> None:
    hass.config.language = "en"
    entities = _entities(
        hass,
        [
            _text("/dhwCircuits/dhw1/state", "on"),
            _text("/dhwCircuits/dhw1/thermalDisinfect/state", "idle"),
        ],
    )
    plain = entities["/dhwCircuits/dhw1/state"].name
    qualified = entities["/dhwCircuits/dhw1/thermalDisinfect/state"].name
    assert plain != qualified
    assert "Thermal Disinfect \N{EN DASH} " in qualified


# --------------------------------------------------------- m13: on and off


@pytest.mark.parametrize(
    ("value", "state"),
    [("on", "on"), ("OFF", "off"), (" On ", "on"), ("true", "on"), ("idle", "idle")],
)
def test_on_and_off_show_translated(hass, value: str, state: str) -> None:
    for rrc_plant in (False, True):
        (description,) = _texts(
            [_text("/dhwCircuits/dhw1/state", "something")], rrc_plant=rrc_plant
        ).values()
        assert description.translation_key == sensor.ON_OFF_TEXT_KEY
        assert description.options is None and description.device_class is None
    entity = _sensor(hass, _text("/heatSources/hs1/futureText", value))
    assert entity.native_value == state


@pytest.mark.parametrize(
    "filename",
    [
        "strings.json",
        *sorted(
            f"translations/{item.name}"
            for item in (INTEGRATION / "translations").iterdir()
        ),
    ],
)
def test_only_on_and_off_of_a_text_are_translated(filename: str) -> None:
    """RV095B F2: start, stop, active and inactive of a free text show as
    sent, never as on or off; in every language."""
    strings = json.loads((INTEGRATION / filename).read_text(encoding="utf-8"))
    states = strings["entity"]["sensor"][sensor.ON_OFF_TEXT_KEY]["state"]
    assert set(states) == {"on", "off"}


@pytest.mark.parametrize("value", ["stop", "start", "active", "inactive"])
def test_other_words_of_a_text_show_as_sent(hass, value: str) -> None:
    entity = _sensor(hass, _text("/heatSources/hs1/futureText", value))
    assert entity.entity_description.translation_key == sensor.ON_OFF_TEXT_KEY
    assert entity.native_value == value
    # The other texts of an iCom gateway access as well.
    assert gateway_access_state(value) == value
    (access,) = (
        item
        for item in build_sensor_descriptions(
            {"/gateway/instAccess": _text("/gateway/instAccess", value)}
        )
        if item.resource_path == "/gateway/instAccess"
    )
    assert access.translation_key == sensor.ON_OFF_TEXT_KEY


# ------------------------------------------------------- m22: once per path


def test_the_path_check_of_a_room_controller_text_is_cached() -> None:
    sensor._rrc_path_shown_elsewhere.cache_clear()
    resources = [
        _text("/gateway/displayType", "LCD"),
        _text("/gateway/housingType", "x"),
    ]
    _texts(resources, rrc_plant=True)
    misses = sensor._rrc_path_shown_elsewhere.cache_info().misses
    _texts(resources, rrc_plant=True)
    info = sensor._rrc_path_shown_elsewhere.cache_info()
    assert info.misses == misses and info.hits >= 2


def test_the_contract_tables_answer_once_per_path() -> None:
    """The first match of a path in a contract table is remembered: the same
    answer, without matching the table again."""
    registry = rrc_contracts._registry
    path = "/gateway/housingType"
    assert registry.is_mirror(path) is False
    key = (id(registry._mirrors), path)
    assert key in registry._found
    registry._found[key] = "remembered"
    try:
        assert registry.is_mirror(path) is True  # the remembered answer
    finally:
        del registry._found[key]
    assert registry.is_mirror(path) is False


def test_a_setting_without_a_control_still_keeps_its_text() -> None:
    """The cached part leaves the check of the reading itself."""
    path = "/dhwCircuits/dhw1/thermalDisinfect/weekDay"
    assert path in _texts([_text(path, "Mo")], rrc_plant=True)
    writable = _text(
        path,
        "Mo",
        writable=True,
        allowed_values=("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su", "Ed"),
    )
    assert path not in _texts([writable], rrc_plant=True)


# ------------------------------------------- the removed tariff switch sensor


def test_the_removed_generic_tariff_sensor_has_no_name_or_protection() -> None:
    path = "/application/tbso/enable"
    assert resource_name(path, language="en") != "Tariff optimization active"
    assert not entity_id_names._named_reading(
        SimpleNamespace(domain="sensor", unique_id="gw:application:tbso:enable")
    )
    # The binary sensor keeps its entity ID, the tariff number its own.
    assert entity_id_names._named_reading(
        SimpleNamespace(domain="binary_sensor", unique_id="gw:application:tbso:enable")
    )
    assert entity_id_names._named_reading(
        SimpleNamespace(
            domain="sensor", unique_id="gw:application:tbso:electricity:tariffID"
        )
    )
