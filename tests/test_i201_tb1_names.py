"""I201 (TB-1): readings named as the apps name them.

Only the shown name changes: the cooling frost protection temperature
(``/heatSources/passiveCooling/inflowTemp``, the apps' "Cooling frost
protection temperature"), the total operating time of the heat source
(``/heatSources/workingTime/totalSystem``, "Compressor operating hours total"
on a heat pump), the current heating/cooling status of a heating circuit
(``currentSuWiMode``, the name its translation already had) and the air
temperature at the evaporator of the local access (TL1, "collector" before).
An installation from before keeps its entity IDs (no migration, unlike the
brine temperatures); a new installation gets the entity IDs of the new names.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating import entity_id_names, local_only
from custom_components.bosch_buderus_heating.i18n import LANGUAGES, localize
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from tests.test_i201_brine_names import HOLIDAYS, _entry

PASSIVE = "/heatSources/passiveCooling/inflowTemp"
TOTAL = "/heatSources/workingTime/totalSystem"
SEASON = "/heatingCircuits/hc1/currentSuWiMode"
TL1 = "/heatSources/sensors/evaporatorTemp_tl1"
# Path: (German, English) now, (German, English) before.
RENAMED = {
    PASSIVE: (
        ("Frostschutztemperatur Kühlung", "Cooling frost protection temperature"),
        ("Eintrittstemperatur passive Kühlung", "Passive cooling inlet temperature"),
    ),
    TOTAL: (
        ("Betriebszeit Wärmeerzeuger gesamt", "Heat source total operating time"),
        ("Gesamtlaufzeit Anlage", "Total system runtime"),
    ),
    SEASON: (
        ("Aktueller Heiz-/Kühlstatus", "Current heating/cooling status"),
        ("Sommer-/Winterbetrieb", "Summer/winter mode"),
    ),
}
TL1_NAMES = ("Lufttemperatur Verdampfer (TL1)", "Evaporator air temperature (TL1)")


def test_the_readings_are_named_as_the_apps_in_every_language():
    """I201-20: German and English as the apps, every other language the
    translation of the English name; the names of before are gone."""
    for path, (now, before) in RENAMED.items():
        assert resource_name(path, language="de") == now[0], path
        assert resource_name(path, language="en") == now[1], path
        for language in LANGUAGES:
            name = resource_name(path, language=language)
            assert name == localize(language, *now), (path, language)
            assert name not in (*before, localize(language, *before)), (path, language)
    definition = local_only.named_spec(TL1)
    assert definition is not None
    for language in LANGUAGES:
        name = local_only.entity_name(definition, TL1, language)
        assert name == localize(language, *TL1_NAMES), language
        assert "ollector" not in name and "Kollektor" not in name, language


def test_the_round_of_0_9_3_leaves_the_renamed_readings():
    """I201-21: the round of the names of 0.9.3 (X114) never moves the entity
    IDs of the renamed readings: cloud, each source of a pair, local-only."""
    for unique_id in (
        "gateway-one:heatSources:passiveCooling:inflowTemp",
        "gateway-one:heatSources:workingTime:totalSystem",
        "gateway-one:heatingCircuits:hc1:currentSuWiMode",
        "gateway-one:heatingCircuits:hc2:currentSuWiMode:source_local",
        "gateway-one:local_only:heatSources:sensors:evaporatorTemp_tl1",
    ):
        item = SimpleNamespace(domain="sensor", unique_id=unique_id)
        assert entity_id_names._named_reading(item, "en"), unique_id  # type: ignore[arg-type]


def _cloud():
    """A plant of the golden master with the two heat source readings added."""
    from tests import test_x40_golden as golden

    tree = golden.load_tree("connectkey/zone-climate.json")
    for path in (PASSIVE, TOTAL):
        tree.pop(path, None)
    tree.pop("/heatSources", None)
    tree.pop("/heatSources/passiveCooling", None)
    tree.pop("/heatSources/workingTime", None)
    tree[PASSIVE] = parse_resource(
        {
            "id": PASSIVE,
            "type": "floatValue",
            "value": 7.0,
            "unitOfMeasure": "C",
            "writeable": 0,
        }
    )
    tree[TOTAL] = parse_resource(
        {
            "id": TOTAL,
            "type": "floatValue",
            "value": 600.0,
            "unitOfMeasure": "mins",
            "writeable": 0,
        }
    )
    return golden.RrcCloud(
        golden.with_containers(tree), forbidden=set(), missing_as_500=False
    )


def _key(path: str) -> str:
    return "gateway-one:" + path.strip("/").replace("/", ":")


async def _start(hass: HomeAssistant, entry: Any) -> dict[str, er.RegistryEntry]:
    from tests import test_x40_golden as golden

    with golden.cloud_patches(
        _cloud(), golden.Clock(), golden.PLANTS[HOLIDAYS].gateway
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await golden.wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        found = {
            path: item
            for path in RENAMED
            if (
                entity_id := registry.async_get_entity_id(
                    "sensor", "bosch_buderus_heating", _key(path)
                )
            )
            and (item := registry.async_get(entity_id)) is not None
        }
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    return found


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_an_installation_from_before_keeps_its_entity_ids(
    hass, freezer, language
):
    """I201-22: a new installation gets the entity IDs of the new names. An
    installation from before (the names and the entity IDs Home Assistant
    gave to the names of before) keeps its entity IDs at the next start and
    shows the new names; nothing else of the entries changes."""
    hass.config.language = language
    index = 0 if language == "de" else 1
    entry = _entry(hass, freezer)
    found = await _start(hass, entry)
    assert set(found) == set(RENAMED)
    registry = er.async_get(hass)
    before: dict[str, tuple[str, str]] = {}
    for path, item in found.items():
        now, old = RENAMED[path][0][index], RENAMED[path][1][index]
        assert item.original_name is not None and item.original_name.endswith(now)
        assert item.entity_id.endswith(slugify(now)), item.entity_id
        old_name = item.original_name.replace(now, old)
        old_id = item.entity_id.replace(slugify(now), slugify(old))
        registry.async_update_entity(item.entity_id, new_entity_id=old_id)
        names: dict[str, Any] = {"original_name": old_name}
        if hasattr(item, "object_id_base"):
            names["object_id_base"] = old_name
        registry.async_get_or_create(
            "sensor", "bosch_buderus_heating", item.unique_id, **names
        )
        before[path] = (old_id, item.id)
    again = await _start(hass, entry)
    assert set(again) == set(RENAMED)
    for path, item in again.items():
        now = RENAMED[path][0][index]
        assert (item.entity_id, item.id) == before[path], path
        assert item.original_name is not None and item.original_name.endswith(now)
        assert item.unique_id == found[path].unique_id
        assert item.capabilities == found[path].capabilities
        assert item.unit_of_measurement == found[path].unit_of_measurement
