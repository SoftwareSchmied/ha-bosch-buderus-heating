"""Tests for repository metadata and the Phase 0 package."""

from __future__ import annotations

import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.sensor import _ENUM_OPTIONS

ROOT = Path(__file__).parents[1]
INTEGRATION = ROOT / "custom_components" / "bosch_buderus_heating"


def load_json(path: Path) -> dict[str, object]:
    """Load a JSON object from the repository."""
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def test_stable_project_identity() -> None:
    """The public identifiers must remain aligned."""
    manifest = load_json(INTEGRATION / "manifest.json")
    hacs = load_json(ROOT / "hacs.json")
    strings = load_json(INTEGRATION / "strings.json")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert manifest["domain"] == "bosch_buderus_heating"
    assert manifest["name"] == "Bosch/Buderus Home Comfort"
    assert manifest["version"] == "0.9.5-beta.3"
    assert project["project"]["version"] == manifest["version"]
    assert manifest["requirements"] == ["aiomqtt>=2.5.1,<3"]
    assert set(manifest["requirements"]).issubset(project["project"]["dependencies"])
    assert manifest["config_flow"] is True
    assert hacs["name"] == manifest["name"]
    assert hacs["homeassistant"] == "2026.5.0"
    assert hacs["zip_release"] is True
    assert hacs["filename"] == "bosch_buderus_heating.zip"
    assert strings["title"] == manifest["name"]


@pytest.mark.parametrize("language", ["de", "en"])
def test_translation_title(language: str) -> None:
    """German and English translation catalogs expose the stable title."""
    translation = load_json(INTEGRATION / "translations" / f"{language}.json")
    assert translation["title"] == "Bosch/Buderus Home Comfort"
    assert (
        "{holiday}" not in translation["options"]["step"]["new_holiday"]["description"]
    )
    for reason in ("holiday_time_nonexistent", "holiday_time_ambiguous"):
        assert translation["options"]["error"][reason]
        assert translation["exceptions"][reason]["message"]


def test_brand_icon() -> None:
    """HACS receives an original square PNG brand icon."""
    icon = (INTEGRATION / "brand" / "icon.png").read_bytes()
    source = ET.parse(ROOT / "docs" / "assets" / "icon.svg")

    assert icon.startswith(b"\x89PNG\r\n\x1a\n")
    assert int.from_bytes(icon[16:20], "big") == 256
    assert int.from_bytes(icon[20:24], "big") == 256
    assert source.getroot().tag.endswith("svg")


@pytest.mark.parametrize(
    "path",
    [
        INTEGRATION / "strings.json",
        INTEGRATION / "translations" / "de.json",
        INTEGRATION / "translations" / "en.json",
    ],
)
def test_state_translation_keys_are_home_assistant_safe(path: Path) -> None:
    """State translation keys must satisfy hassfest's identifier grammar."""
    invalid: list[str] = []

    def visit(value: object, keys: tuple[str, ...] = ()) -> None:
        if isinstance(value, dict):
            if keys and keys[-1] == "state":
                invalid.extend(
                    key
                    for key in value
                    if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", key) is None
                )
            for key, child in value.items():
                visit(child, (*keys, key))
        elif isinstance(value, list):
            for child in value:
                visit(child, keys)

    visit(load_json(path))

    assert invalid == []


def test_all_known_sensor_enum_options_have_translations() -> None:
    """Every declared enum option must have an English and German label."""
    for filename in ("strings.json", "translations/en.json", "translations/de.json"):
        sensors = load_json(INTEGRATION / filename)["entity"]["sensor"]
        for translation_key, options in _ENUM_OPTIONS.items():
            expected = set(options)
            if translation_key == "on_off_state":
                # The zone child lock reads active/inactive; those options come
                # from the device's advertised values, not from the fixed list.
                expected |= {"active", "inactive"}
            if translation_key == "heating_circuit_summer_winter_mode":
                # P10.4: only an iCom gateway adds the summer state idle; the
                # sensor appends it to its options, not to the fixed list.
                expected |= {"idle"}
            if translation_key == "update_status":
                # P19-F4: the report of the system's software update shares
                # these labels and adds cancelled; the gateway status never
                # reports it, so it is not in the fixed list.
                expected |= {"cancelled"}
            assert set(sensors[translation_key]["state"]) == expected


def test_heat_source_status_translations_are_consistent() -> None:
    """Operational status labels use consistent, clear terminology."""
    german = load_json(INTEGRATION / "translations" / "de.json")
    sensor = german["entity"]["sensor"]

    assert sensor["compressor_status"]["name"] == "Status Kompressor"
    assert sensor["compressor_status"]["state"]["alarm"] == "Blockiert"
    assert sensor["compressor_status"]["state"]["cooling"] == "Kühlung Zuhause"
    assert sensor["electric_auxiliary_heater_status"]["state"]["defrost"] == ("Abtauen")


def test_heat_source_type_translations_are_complete() -> None:
    """Canonical heat-source types remain explicit in both UI languages."""
    source = load_json(INTEGRATION / "strings.json")["entity"]["sensor"]
    german = load_json(INTEGRATION / "translations" / "de.json")["entity"]["sensor"]
    english = load_json(INTEGRATION / "translations" / "en.json")["entity"]["sensor"]

    assert source["heat_source_type"]["state"] == {
        "no_appliance": "No appliance",
        "heatpump": "Heat pump",
        "boiler": "Boiler",
        "boiler_oil": "Oil boiler",
        "boiler_gas": "Gas boiler",
        "boiler_unknown": "Unknown boiler",
        "hybrid": "Hybrid system",
        "hybrid_gas": "Hybrid system (gas)",
        "hybrid_oil": "Hybrid system (oil)",
    }
    assert english["heat_source_type"]["state"] == source["heat_source_type"]["state"]
    assert german["heat_source_type"]["state"] == {
        "no_appliance": "Kein Wärmeerzeuger",
        "heatpump": "Wärmepumpe",
        "boiler": "Heizkessel",
        "boiler_oil": "Öl-Heizkessel",
        "boiler_gas": "Gas-Heizkessel",
        "boiler_unknown": "Unbekannter Heizkessel",
        "hybrid": "Hybridsystem",
        "hybrid_gas": "Hybridsystem (Gas)",
        "hybrid_oil": "Hybridsystem (Öl)",
    }


def test_schedule_type_translations_are_consistent() -> None:
    """Schedule types use consistent terms in both UI languages."""
    source = load_json(INTEGRATION / "strings.json")["entity"]["sensor"]
    german = load_json(INTEGRATION / "translations" / "de.json")["entity"]["sensor"]
    english = load_json(INTEGRATION / "translations" / "en.json")["entity"]["sensor"]

    assert source["heating_circuit_switch_program_mode"]["state"] == {
        "level": "Temperature level",
        "levels": "Temperature Levels",
        "absolute": "Freely Adjustable Temperatures",
    }
    assert (
        english["heating_circuit_switch_program_mode"]["state"]
        == source["heating_circuit_switch_program_mode"]["state"]
    )
    assert german["heating_circuit_switch_program_mode"]["state"] == {
        "level": "Temperaturniveau",
        "levels": "Temperaturniveaus",
        "absolute": "Frei einstellbare Temperaturen",
    }


@pytest.mark.parametrize(
    "translation_key",
    [
        "data_processing_status",
        "energy_management_status",
        "heating_circuit_cooling_control_type",
        "heating_circuit_control_type",
        "heat_pump_type",
        "hot_water_operation_mode",
        "pv_contact_state",
        "system_type",
    ],
)
def test_enum_translations_are_complete(translation_key: str) -> None:
    """Expanded enum groups remain aligned in both UI languages."""
    source = load_json(INTEGRATION / "strings.json")["entity"]["sensor"]
    german = load_json(INTEGRATION / "translations" / "de.json")["entity"]["sensor"]
    english = load_json(INTEGRATION / "translations" / "en.json")["entity"]["sensor"]

    assert english[translation_key]["state"] == source[translation_key]["state"]
    assert (
        german[translation_key]["state"].keys()
        == source[translation_key]["state"].keys()
    )


def test_holiday_translations_are_clear_and_consistent() -> None:
    """Holiday labels stay clear and consistent."""
    german = load_json(INTEGRATION / "translations" / "de.json")["entity"]
    english = load_json(INTEGRATION / "translations" / "en.json")["entity"]

    assert german["binary_sensor"]["holiday_active"]["name"] == ("Urlaubsmodus aktiv")
    assert german["sensor"]["next_holiday"]["name"] == "Nächster Urlaub"
    assert german["calendar"]["holiday_periods"]["name"] == "Urlaubszeiten"
    assert english["binary_sensor"]["holiday_active"]["name"] == ("Holiday mode active")
    assert english["sensor"]["next_holiday"]["name"] == "Next holiday"
    assert english["calendar"]["holiday_periods"]["name"] == "Holiday periods"


def test_holiday_options_are_translated_and_structurally_aligned() -> None:
    """The dynamic holiday dialog remains complete in both supported languages."""
    source = load_json(INTEGRATION / "strings.json")
    german = load_json(INTEGRATION / "translations" / "de.json")
    english = load_json(INTEGRATION / "translations" / "en.json")

    assert source["options"].keys() == german["options"].keys()
    assert source["options"].keys() == english["options"].keys()
    assert german["selector"]["holiday_heating_mode"]["options"] == {
        "saturday": "Wie Samstag",
        "auto_sat": "Wie Samstag",
        "fix_temperature": "Konstante Temperatur",
        "fix_temp": "Konstante Temperatur",
        "off": "Aus",
        "eco": "Absenken",
    }
    assert german["selector"]["holiday_dhw_mode"]["options"]["off_td"] == (
        "Aus bei thermischer Desinfektion"
    )
    assert german["options"]["step"]["holiday"]["data"] == {
        "holiday_name": "Name",
        "holiday_start": "Beginn",
        "holiday_end": "Ende",
        "holiday_assigned_to": "Anwenden auf",
        "holiday_heating_mode": "Heizung",
        "holiday_dhw_mode": "Warmwasser",
        "holiday_ventilation_mode": "Lüftung",
        "holiday_thermal_disinfection": "Thermische Desinfektion",
        "holiday_fix_temperature": "Konstante Temperatur",
        "holiday_delete": "Urlaubszeit vollständig löschen",
        "back": "← Zurück, ohne zu speichern",
    }
    # Whole days end on the last holiday day, a time on the exclusive end.
    assert german["options"]["step"]["holiday"]["data_description"]["holiday_end"] == (
        "Bei ganzen Tagen der letzte Urlaubstag, mit Uhrzeit der Zeitpunkt, "
        "ab dem wieder der normale Betrieb gilt."
    )
    for translations in (source, german, english):
        for selector in translations["selector"].values():
            assert all(
                re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", option)
                for option in selector.get("options", selector.get("fields", {}))
            )


@pytest.mark.parametrize(
    "path",
    [
        INTEGRATION / "strings.json",
        INTEGRATION / "translations" / "de.json",
        INTEGRATION / "translations" / "en.json",
    ],
)
def test_fixable_issue_translations_use_only_fix_flow(path: Path) -> None:
    """Hassfest treats issue descriptions and fix flows as alternatives."""
    issues = load_json(path)["issues"]

    assert isinstance(issues, dict)
    for issue in issues.values():
        assert isinstance(issue, dict)
        assert not ({"description", "fix_flow"} <= issue.keys())


def test_every_test_has_a_time_limit(request: pytest.FixtureRequest) -> None:
    """D49: a hanging test is stopped and named, not the whole CI job."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["pytest"]["ini_options"]["timeout"] == 120
    test_extras = project["project"]["optional-dependencies"]["test"]
    assert "pytest-timeout==2.4.0" in test_extras
    # Where the plugin is installed (every CI job), the option is applied.
    if request.config.pluginmanager.hasplugin("timeout"):
        assert request.config.getini("timeout") == "120"


def test_the_mqtt_requirement_is_a_range_that_fits_home_assistant() -> None:
    """An exact pin would break the whole installation when Home Assistant
    raises its minimum of the library; a range must overlap its constraint."""
    from importlib.metadata import version
    from pathlib import Path

    import homeassistant
    from packaging.requirements import Requirement

    manifest = load_json(INTEGRATION / "manifest.json")
    ours = Requirement(manifest["requirements"][0])
    assert ours.name == "aiomqtt"
    assert "==" not in str(ours.specifier)
    constraints = (
        Path(homeassistant.__file__).parent / "package_constraints.txt"
    ).read_text(encoding="utf-8")
    theirs = [
        Requirement(line.strip())
        for line in constraints.splitlines()
        if line.strip().lower().startswith("aiomqtt")
    ]
    assert theirs, "Home Assistant no longer constrains aiomqtt: check this test"
    candidates = ("2.5.0", "2.5.1", "2.6.0", "2.9.0")
    both = [
        item
        for item in candidates
        if ours.specifier.contains(item)
        and all(rule.specifier.contains(item) for rule in theirs)
    ]
    assert "2.5.1" in both
    installed = version("aiomqtt")
    assert ours.specifier.contains(installed)
    assert all(rule.specifier.contains(installed) for rule in theirs)
