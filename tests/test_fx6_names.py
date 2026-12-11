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
from unittest.mock import patch

import pytest

from custom_components.bosch_buderus_heating import (
    entity_id_names,
    i18n,
    local_only,
    resource_catalog,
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
AUXILIARY_HEATER_MODE = "/heatSources/additionalHeater/operationMode"


def test_every_documented_reading_is_listed() -> None:
    covered = {
        definition.key
        for path in SPEC_PATHS
        if (definition := local_only.named_spec(path)) is not None
    }
    assert covered == {definition.key for definition in local_only.NAMED_SPEC_READINGS}


@pytest.mark.parametrize("language", sorted(i18n.LANGUAGES))
@pytest.mark.parametrize("path", SPEC_PATHS)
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


def _cloud_name_before(path: str, language: str) -> str:
    """The cloud name of a path without the names of the local access."""
    resource_catalog.resource_name.cache_clear()
    try:
        with patch.object(resource_catalog, "_named_spec", return_value=None):
            return resource_name(path, language=language)
    finally:
        resource_catalog.resource_name.cache_clear()


@pytest.mark.parametrize("path", SPEC_PATHS)
def test_the_readings_the_cloud_named_alike_before(path: str) -> None:
    definition = local_only.named_spec(path)
    assert definition is not None
    alike = all(
        _cloud_name_before(path, language)
        == local_only.entity_name(definition, path, language)
        for language in i18n.LANGUAGES
    )
    assert alike is (definition.key in local_only.CLOUD_NAMED_ALIKE_BEFORE)


@pytest.mark.parametrize("path", SPEC_PATHS)
def test_the_cloud_sensor_keeps_its_entity_id(path: str) -> None:
    """N15: named after its path before, an existing installation keeps its
    entity ID; also its local and cloud sensors of a paired reading. A reading
    the cloud named alike before follows its name as every reading."""
    definition = local_only.named_spec(path)
    assert definition is not None
    renamed = definition.key not in local_only.CLOUD_NAMED_ALIKE_BEFORE
    unique_id = "gw:" + path.strip("/").replace("/", ":")
    for suffix in ("", ":source_local", ":source_cloud"):
        named = entity_id_names._named_reading(
            SimpleNamespace(domain="sensor", unique_id=unique_id + suffix)
        )
        # The fallback operation keeps its entity ID as a reading of the gap
        # list (X123) already.
        assert named is (renamed or definition.key == "fallback_operation"), suffix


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
