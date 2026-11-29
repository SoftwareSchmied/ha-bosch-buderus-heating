"""Names the integration builds itself, in every language (X107).

An entity named at runtime from its path (a generic reading, selection or
number) shows the name of ``resource_name``; the ``name`` of its translation key
in ``translations/*.json`` is never shown. It stays the same as the shown name,
so that nobody reading the translation files finds a stale or a doubled
name. Two values that English and German tell apart keep two names in every
language.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.i18n import LANGUAGES, localize
from custom_components.bosch_buderus_heating.resource_catalog import resource_name

TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "bosch_buderus_heating"
    / "translations"
)

RUNTIME_NAMED = (
    ("sensor", "low_noise_mode", "/system/lowNoise/mode"),
    ("select", "low_noise_mode", "/system/lowNoise/mode"),
    ("number", "low_noise_duration", "/system/lowNoise/duration"),
    ("sensor", "hybrid_active_heat_source", "/heatSources/hybrid/activeHeatSource"),
)

# German and English of two values each that must not share a name.
DISTINCT = (
    (("Saisonumschaltung", "Season switching"), ("Sommer-/Winterumschaltung", "Summer/winter switching")),
    (("Austrittstemperatur", "Outlet temperature"), ("Ausgangstemperatur", "Output temperature")),
    (("Leiser Betrieb", "Low-noise operation"), ("Flüstermodus", "Silent mode")),
)


def _translations(language: str) -> dict[str, object]:
    return json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(("platform", "key", "path"), RUNTIME_NAMED)
def test_a_runtime_named_entity_keeps_its_translated_name_current(
    language: str, platform: str, key: str, path: str
) -> None:
    entity = _translations(language)["entity"]
    assert entity[platform][key]["name"] == resource_name(path, language=language)  # type: ignore[index]


@pytest.mark.parametrize("language", LANGUAGES)
@pytest.mark.parametrize(("first", "second"), DISTINCT)
def test_two_values_keep_two_names(
    language: str, first: tuple[str, str], second: tuple[str, str]
) -> None:
    assert first[1] != second[1] and first[0] != second[0]
    assert localize(language, *first) != localize(language, *second)
