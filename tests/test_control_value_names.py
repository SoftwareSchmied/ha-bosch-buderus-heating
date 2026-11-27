"""Controls that hold a value are named like the value, not "Set ...".

A number or select of a zone or a room controller shows and changes a
setpoint or a mode; it is named like that value ("Manual heating setpoint",
"Heating: Operation mode"), in every language. Only a real command (a
button, an action) says what it does. The reading of the same value next to
it says "(state)" (state_twins). Only the shown name changes: the entity ID
of a new entity stays the one of the earlier name ("..._set_heating_mode"),
and an existing entity keeps its entity ID anyway. The real setups follow
the procedure of tests/test_x40_golden.py (setup and one refresh cycle).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating import i18n, rrc
from custom_components.bosch_buderus_heating.control_presentation import (
    earlier_value_name,
)
from custom_components.bosch_buderus_heating.name_translations import NAMES
from custom_components.bosch_buderus_heating.state_twins import state_suffix
from tests import test_x40_golden as golden

CONTROLS = ("number", "select", "time", "text")
READINGS = ("sensor", "binary_sensor")
PLANTS = (
    "connectkey_zone_climate",
    "connectkey_zone_controls",
    "rrc_ct200",
    "rrc_tc100",
    "rrc_zone_climate",
    "rrc_zones_programs",
)
_DASH = " \N{EN DASH} "


def _recorded(name: str) -> dict[str, Any]:
    return json.loads(golden._path(name).read_text(encoding="utf-8"))


async def _snapshot(hass: HomeAssistant, freezer: Any, name: str) -> dict[str, Any]:
    freezer.move_to(golden.FROZEN)
    return await golden.build_snapshot(hass, golden.PLANTS[name])


def _value_name(name: str) -> str:
    """The name without its device or group ("Raum 1 - Heating mode" and
    "Zone 1 - Heating: Operation mode" -> "Heating mode", "Operation mode")."""
    return name.rsplit(_DASH, 1)[-1].rsplit(": ", 1)[-1]


def _controls(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row["platform"] in CONTROLS and row["unique_id"].endswith(":control")
    ]


def _readings(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["unique_id"]: row for row in rows if row["platform"] in READINGS}


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", PLANTS)
async def test_a_control_is_named_like_its_value(
    hass: HomeAssistant, freezer: Any, name: str
) -> None:
    snapshot = await _snapshot(hass, freezer, name)
    rows = snapshot["entities"]
    readings = _readings(rows)
    recorded = golden.for_this_home_assistant(
        _recorded(name), snapshot.get("areas", {})
    )
    before = {(row["platform"], row["unique_id"]): row for row in recorded["entities"]}
    renamed = 0
    for row in _controls(rows):
        shown = row["original_name"]
        assert not _value_name(shown).startswith(("Set ", "Select ")), shown
        earlier = before.get((row["platform"], row["unique_id"]))
        if earlier is not None and _value_name(earlier["original_name"]).startswith(
            ("Set ", "Select ")
        ):
            renamed += 1
            # The reading of the same value has the name and "(state)".
            reading = readings[row["unique_id"].removesuffix(":control")]
            assert reading["original_name"] == shown + " (state)"
            assert reading["device"] == row["device"]
            # No other entity of the device shows its name.
            assert [
                other["unique_id"]
                for other in rows
                if other["device"] == row["device"] and other["original_name"] == shown
            ] == [row["unique_id"]]
            # Only the name: the entity ID of the earlier name stays.
            assert row["entity_id"] == earlier["entity_id"]
            state = snapshot["states"].get(f"{row['platform']} {row['unique_id']}")
            if state is not None:
                assert state["attributes"]["friendly_name"].endswith(shown)
    assert renamed


# Per language: the plant, the earlier name of a control (its entity ID
# stays the one of this name) and the value it is named like now. The
# earlier names are the ones of 0.9.3-beta.6.
LANGUAGES = [
    (
        "de",
        "rrc_tc100",
        {
            "zn1:manualTemperatureHeating": (
                "Manueller Heizsollwert einstellen",
                "Manueller Heizsollwert",
            ),
            "zn1:userMode": ("Heizungsbetriebsart einstellen", "Heizungsbetriebsart"),
            "zn1:clockProgram": ("Zeitprogramm wählen", "Gewähltes Zeitprogramm"),
        },
    ),
    (
        "hr",
        "rrc_tc100",
        {
            "zn1:manualTemperatureHeating": (
                "Postavi ručnu zadanu vrijednost grijanja",
                "Ručna zadana vrijednost grijanja",
            ),
            "zn1:userMode": ("Postavi način grijanja", "Način grijanja"),
            "zn1:clockProgram": (
                "Odabir vremenskog programa grijanja",
                "Odabrani vremenski program grijanja",
            ),
        },
    ),
    (
        "de",
        "connectkey_zone_controls",
        {
            "zone1:heating:manualRoomSetpoint": (
                "Heizen: Manuellen Sollwert einstellen",
                None,
            ),
            "zone2:cooling:operationMode": ("Kühlen: Betriebsart einstellen", None),
        },
    ),
    (
        "cs",
        "connectkey_zone_controls",
        {
            "zone1:heating:manualRoomSetpoint": (
                "Topení: Nastavit ruční teplotu",
                None,
            ),
            "zone2:cooling:operationMode": ("Chlazení: Nastavit provozní režim", None),
        },
    ),
]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(("language", "name", "controls"), LANGUAGES)
async def test_the_value_name_in_the_language_of_home_assistant(
    hass: HomeAssistant,
    freezer: Any,
    language: str,
    name: str,
    controls: dict[str, tuple[str, str | None]],
) -> None:
    hass.config.language = language
    snapshot = await _snapshot(hass, freezer, name)
    rows = {row["unique_id"]: row for row in snapshot["entities"]}
    suffix = f" ({state_suffix(language)})"
    for leaf, (earlier, value) in controls.items():
        reading = rows[f"gateway-one:zones:{leaf}"]
        control = rows[f"gateway-one:zones:{leaf}:control"]
        shown = control["original_name"]
        if value is not None:
            assert _value_name(shown) == value
        assert reading["original_name"] == shown + suffix
        assert slugify(earlier) not in slugify(shown)
        assert control["entity_id"].endswith("_" + slugify(earlier))


# The verb of the earlier names in each language: at the start, or at the end
# in German and Dutch.
_SET_VERB = {
    "en": "Set",
    "bg": "Задаване на",
    "cs": "Nastavit",
    "da": "Angiv",
    "de": "einstellen",
    "el": "Ρύθμιση",
    "es": "Definir",
    "fi": "Aseta",
    "fr": "Définir",
    "ga": "Socraigh",
    "hr": "Postavi",
    "it": "Imposta",
    "nb": "Angi",
    "nl": "instellen",
    "pl": "Ustaw",
    "pt": "Definir",
    "sk": "Nastaviť",
    "sl": "Nastavi",
    "sv": "Ställ in",
}
_VALUE_PLATFORMS = ("number", "select", "switch", "text", "time")
COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


@pytest.mark.parametrize("language", sorted(_SET_VERB))
def test_no_value_entity_is_named_with_the_verb_set(language: str) -> None:
    """The entity names of the translation files, in every language: a value
    is named like the value; "Set ..." is for actions (services) only."""
    verb = re.escape(_SET_VERB[language])
    pattern = re.compile(
        rf"\s{verb}$" if language in ("de", "nl") else rf"^{verb}(?:\s|$)"
    )
    files = [COMPONENT / "translations" / f"{language}.json"]
    if language == "en":
        files.append(COMPONENT / "strings.json")
    for path in files:
        entities = json.loads(path.read_text(encoding="utf-8"))["entity"]
        named = [
            (platform, key, entry["name"])
            for platform in _VALUE_PLATFORMS
            for key, entry in entities.get(platform, {}).items()
            if isinstance(entry.get("name"), str)
        ]
        assert named
        assert [item for item in named if pattern.search(item[2])] == [], path.name


_RRC_FIELDS = (
    "temperatureActual",
    "temperatureHeatingSetpoint",
    "manualTemperatureHeating",
    "clockOverride/temperatureHeating",
    "userMode",
    "clockProgram",
)


@pytest.mark.parametrize("field", _RRC_FIELDS)
def test_a_room_controller_control_has_the_name_of_its_reading(field: str) -> None:
    """In every language; the earlier name only makes the entity ID."""
    path = f"/zones/zn3/{field}"
    for language in ("en", "de", *i18n.CATALOGS):
        shown = rrc.name(path, language)
        earlier = earlier_value_name(path, language)
        parts = NAMES[language]
        assert shown is not None and earlier is not None, language
        # The name of the value, as its reading has it; the earlier name
        # ("Set ...") is another text of the same language.
        assert shown in parts.values() and earlier in parts.values(), language
        assert earlier != shown, language
        assert slugify(shown) not in {slugify(earlier), ""}, language
    assert earlier_value_name("/zones/zn3/unknown", "sv") is None
    assert earlier_value_name("/zones/zone1/heating/childLock", "sv") is None
