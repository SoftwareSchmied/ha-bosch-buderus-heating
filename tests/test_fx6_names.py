"""FX6: the same value has one name, from the cloud and from the local access.

- The documented readings the local access names (G2) have the same name
  from the cloud; where the cloud had a name before, the local access takes
  it ("Power Guard" and "Smart Function" are product names in every
  language, "Ersatzbetrieb" is not "Notbetrieb" of the emergency mode).
- The selection of the auxiliary heater says what it sets, like its reading.
- The state "HCprogram" has one name in the selection, the reading and the
  water heater.
- An existing installation keeps the entity IDs of the renamed entities (N15).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import (
    entity_id_names,
    i18n,
    local_only,
)
from custom_components.bosch_buderus_heating.control_presentation import (
    control_label,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.resource_catalog import resource_name

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
# One path per documented reading of ``local_only.NAMED_SPEC_READINGS``.
SPEC_PATHS = (
    "/heatingCircuits/hc1/mixerPosition",
    "/heatSources/sensors/evaporatorTemp_tl1",
    "/heatSources/dhw/cylinderUpperTemp",
    "/heatSources/hs1/returnFlowTemp",
    "/heatSources/hs1/brineCircuit/pressure",
    "/heatSources/hs1/brineCircuit/volumeFlow",
    "/heatSources/hs1/safetyBoard/status",
    "/heatSources/fallbackOperation/status",
    "/devices/device1/rfConnectionStatus",
    "/heatSources/smartFunction/active",
    "/system/powerGuard/active",
    "/heatSources/numberOfRefrigerantCircuitsOnline",
    "/devices/device1/rfErrorCause",
    "/devices/device1/rfPairedStatus",
    "/devices/device1/signalIcon",
    "/devices/device1/rfTimeofConnectionLost",
    "/devices/device1/versionFirmware",
    "/devices/rhc/assignedTo",
    "/heatSources/externalInputs/status/coolingBlock",
    "/devices/device1/actuatorModulation",
    "/devices/device1/actuatorPower",
)
# Documented readings named after 0.9.4 (v16 of the specification): no names
# of before.
NEW_SPEC_PATHS = ("/gateway/dataProcessing/progress", "/gateway/internetTimeStatus")
AUXILIARY_HEATER_MODE = "/heatSources/additionalHeater/operationMode"
# The cloud names of these paths in 0.9.3 and 0.9.4, per language.
NAMES_BEFORE = json.loads(
    (Path(__file__).parent / "fixtures" / "cloud-spec-names-093-094.json").read_text(
        "utf-8"
    )
)


def test_every_documented_reading_is_listed() -> None:
    covered = {
        definition.key
        for path in (*SPEC_PATHS, *NEW_SPEC_PATHS)
        if (definition := local_only.named_spec(path)) is not None
    }
    assert covered == {definition.key for definition in local_only.NAMED_SPEC_READINGS}


@pytest.mark.parametrize("language", sorted(i18n.LANGUAGES))
@pytest.mark.parametrize("path", (*SPEC_PATHS, *NEW_SPEC_PATHS))
def test_cloud_and_local_access_name_a_reading_alike(path: str, language: str) -> None:
    definition = local_only.named_spec(path)
    assert definition is not None
    local = local_only.entity_name(definition, path, language)
    assert resource_name(path, language=language) == local


@pytest.mark.parametrize(
    ("path", "german", "english"),
    [
        ("/system/powerGuard/active", "Power Guard aktiv", "Power Guard active"),
        (
            "/heatSources/smartFunction/active",
            "Smart Function aktiv",
            "Smart Function active",
        ),
        (
            "/heatSources/fallbackOperation/status",
            "Ersatzbetrieb",
            "Fallback operation",
        ),
        (
            "/devices/device1/rfTimeofConnectionLost",
            "Funkverbindung unterbrochen seit",
            "RF connection lost since",
        ),
        ("/devices/device1/versionFirmware", "Firmwareversion", "Firmware version"),
        ("/heatingCircuits/hc1/mixerPosition", "Mischerstellung", "Mixer position"),
        ("/devices/device1/rfErrorCause", "Funkfehler", "Radio error"),
    ],
)
def test_the_names_of_before_win(path: str, german: str, english: str) -> None:
    """The cloud names of before stay; the paths the cloud named after their
    path get the names of the local access."""
    definition = local_only.named_spec(path)
    assert definition is not None
    assert definition.names == (german, english)
    assert resource_name(path) == german
    assert resource_name(path, language="en") == english


@pytest.mark.parametrize("language", sorted(i18n.LANGUAGES))
def test_product_names_stay_in_every_language(language: str) -> None:
    for path, product in (
        ("/system/powerGuard/active", "Power Guard"),
        ("/heatSources/smartFunction/active", "Smart Function"),
    ):
        assert product in resource_name(path, language=language), language


def test_the_fallback_operation_is_not_the_emergency_mode() -> None:
    fallback = "/heatSources/fallbackOperation/status"
    emergency = "/heatSources/currentEmergencyMode"
    for language in i18n.LANGUAGES:
        assert resource_name(fallback, language=language) != resource_name(
            emergency, language=language
        ), language


@pytest.mark.parametrize("language", sorted(i18n.LANGUAGES))
def test_the_auxiliary_heater_selection_says_operation_mode(language: str) -> None:
    label = control_label(AUXILIARY_HEATER_MODE, "X", language)
    assert label == resource_name(AUXILIARY_HEATER_MODE, language=language)
    assert label == localize(
        language, "Betriebsart des Zuheizers", "Auxiliary heater operation mode"
    )


def _texts(path: Path) -> list[str]:
    data = json.loads(path.read_text("utf-8"))
    entity = data["entity"]
    key = "follow_heating_program"
    return [
        entity["select"]["hot_water_operation_mode"]["state"][key],
        entity["sensor"]["hot_water_operation_mode"]["state"][key],
        entity["water_heater"]["pointt_dhw"]["state"][key],
        entity["water_heater"]["pointt_dhw"]["state_attributes"]["operation_mode"][
            "state"
        ][key],
    ]


@pytest.mark.parametrize(
    "path",
    [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))],
    ids=lambda path: path.name,
)
def test_follow_heating_program_has_one_name(path: Path) -> None:
    texts = _texts(path)
    assert len(set(texts)) == 1, texts


def test_follow_heating_program_in_english_and_german() -> None:
    assert set(_texts(PACKAGE / "strings.json")) == {"Follow heating schedule"}
    assert set(_texts(PACKAGE / "translations" / "de.json")) == {
        "Heizungszeitprogramm folgen"
    }


@pytest.mark.parametrize(
    ("language", "expected"),
    [("cs", "Vratná teplota zdroje tepla"), ("sk", "Vratná teplota zdroja tepla")],
)
def test_return_temperatures_use_one_word(language: str, expected: str) -> None:
    english = "Heat source return temperature"
    assert localize(language, "Rücklauftemperatur Wärmeerzeuger", english) == expected


def _renamed_since_0_9_3(path: str, language: str) -> bool:
    """The cloud name of 0.9.3 or 0.9.4 differs from the one of now."""
    index = NAMES_BEFORE["languages"].index(language)
    now = resource_name(path, language=language)
    return any(names[index] != now for names in NAMES_BEFORE["names"][path].values())


def test_the_names_of_before_cover_every_reading_and_language() -> None:
    assert set(NAMES_BEFORE["names"]) == set(SPEC_PATHS)
    assert NAMES_BEFORE["languages"] == sorted(i18n.LANGUAGES)
    assert all(
        set(versions) == {"0.9.3", "0.9.4"}
        and all(len(names) == len(i18n.LANGUAGES) for names in versions.values())
        for versions in NAMES_BEFORE["names"].values()
    )


@pytest.mark.parametrize("language", sorted(i18n.LANGUAGES))
@pytest.mark.parametrize("path", SPEC_PATHS)
def test_the_cloud_sensor_keeps_its_entity_id(path: str, language: str) -> None:
    """N15: a cloud sensor named otherwise in 0.9.3 or 0.9.4 keeps its entity
    ID in that language; also its local and cloud sensors of a paired reading.
    One the cloud named alike follows its name as every reading. Checked
    against the names of the releases, not against the catalogs of now (the
    fallback operation was "Status" in 0.9.3 and keeps its entity ID as a
    reading of the gap list, X123)."""
    renamed = _renamed_since_0_9_3(path, language)
    unique_id = "gw:" + path.strip("/").replace("/", ":")
    for suffix in ("", ":source_local", ":source_cloud"):
        named = entity_id_names._named_reading(
            SimpleNamespace(domain="sensor", unique_id=unique_id + suffix), language
        )
        assert named is renamed, suffix


def test_croatian_named_power_guard_otherwise_before() -> None:
    """Only Croatian translated the product name in 0.9.3 and 0.9.4
    ("Zaštita od preopterećenja aktivna", "Power Guard aktivan" now)."""
    path = "/system/powerGuard/active"
    assert [
        language
        for language in sorted(i18n.LANGUAGES)
        if _renamed_since_0_9_3(path, language)
    ] == ["hr"]
    unique_id = "gw:system:powerGuard:active"
    for language, named in (
        ("hr", True),
        ("hr-HR", True),
        ("de", False),
        (None, False),
    ):
        assert (
            entity_id_names._named_reading(
                SimpleNamespace(domain="sensor", unique_id=unique_id), language
            )
            is named
        ), language


def test_only_the_documented_cloud_readings_keep_their_entity_id() -> None:
    for unique_id in (
        "gw:heatingCircuits:hc1:actualSupplyTemperature",
        "gw:heatingCircuits:hc1:mixerPosition:subkey",
        "gw:devices:device1:battery",
        "gw:local_only:signals:SRC.Some.Text",
    ):
        assert not entity_id_names._named_reading(
            SimpleNamespace(domain="sensor", unique_id=unique_id)
        ), unique_id


def test_the_auxiliary_heater_selection_keeps_its_entity_id() -> None:
    assert entity_id_names._named_reading(
        SimpleNamespace(
            domain="select",
            unique_id="gw:heatSources:additionalHeater:operationMode:control",
        )
    )
    for unique_id in (
        "gw:heatSources:additionalHeater:operationMode",
        "gw:heatingCircuits:hc1:operationMode:control",
    ):
        assert not entity_id_names._named_reading(
            SimpleNamespace(domain="select", unique_id=unique_id)
        ), unique_id
