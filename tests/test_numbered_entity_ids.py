"""No entity ID with Home Assistant's number ("_2", "_3" ...).

Home Assistant numbers the entity ID of a new entity when the one of its
name is taken, for example by another entity of the same name on the same
device. Every plant of the golden master is set up as a new installation in
each of the 19 languages, and once more as an update of the installation of
0.9.3-beta.6 in each language (``fixtures/beta6-entity-ids.json``: the whole
entity registry of 0.9.3-beta.6 per plant and language, with the devices). No
entity gets a numbered entity ID, also not next to an entity ID of
0.9.3-beta.6. After the update the entities that had a numbered entity ID
there, and the ones they were numbered after, have the entity ID of the new
installation; every other entity keeps its entity ID of 0.9.3-beta.6 or has
the one of the new installation. ``NUMBERED`` names the exceptions and why.

``numbered_entity_ids(hass, plant, language)`` and ``updated_entity_ids`` are the
helpers to reuse: real setups through the runners of the golden master,
with every numbered entity ID Home Assistant gave recorded where it gives
it (``EntityRegistry.async_get_available_entity_id``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from tests import test_x40_golden as golden

BETA6 = Path(__file__).parent / "fixtures" / "beta6-entity-ids.json"


@dataclass(frozen=True, slots=True)
class Numbered:
    """Entities that keep a numbered entity ID, and why.

    ``pattern``: the unique ID after the gateway ID (``re.fullmatch``);
    ``languages``: where (all when empty)."""

    plants: frozenset[str]
    pattern: str
    why: str
    languages: frozenset[str] = frozenset()


NUMBERED: tuple[Numbered, ...] = (
    Numbered(
        frozenset(
            {"connectkey_programs_ab", "k40_cloud", "k40_cloud_local", "k40_own_cloud"}
        ),
        r"dhwCircuits:dhw\d+:temperatureLevels:low(?::control)?",
        'The hot water level "Eco" next to "Eco+": Home Assistant drops the "+" '
        "from an entity ID, so both had the same entity ID since 0.9.0, and the "
        "level eco (Eco+) has the one without the number. Giving one of them "
        "another entity ID would change an entity ID of 0.9.0.",
    ),
    Numbered(
        frozenset({"connectkey_zone_climate"}),
        r"heatingCircuits:hc2:.+",
        "Both heating circuits of this plant have the same name, set on the "
        "controller; the entities of a circuit are named after it.",
    ),
    Numbered(
        frozenset({"rrc_extras"}),
        r"system:hydraulicBalancing:enabled",
        "Only a plant without the readings that show a room controller names "
        "this reading by its last word; a room controller names it by its "
        "settings (Hydraulic balancing).",
    ),
    Numbered(
        frozenset({"rrc_extras"}),
        r"system:autoAway:comingHome:active",
        'As above; in French "Activé" (enabled) and "Active" (active) give one '
        "entity ID.",
        frozenset({"fr"}),
    ),
)


def allowed(plant: str, language: str, unique_id: str) -> bool:
    """A numbered entity ID that ``NUMBERED`` names."""
    key = unique_id.partition(":")[2]
    return any(
        plant in item.plants
        and (not item.languages or language in item.languages)
        and re.fullmatch(item.pattern, key) is not None
        for item in NUMBERED
    )


@contextmanager
def recorded() -> Iterator[list[tuple[str, str]]]:
    """Every entity ID Home Assistant gives with its number while it runs, with
    the one it would have given without (as Home Assistant itself makes it)."""
    found: list[tuple[str, str]] = []
    original = er.EntityRegistry.async_get_available_entity_id

    def available(
        self: er.EntityRegistry, domain: str, suggested_object_id: str, **kwargs: Any
    ) -> str:
        entity_id = original(self, domain, suggested_object_id, **kwargs)
        # The entity ID Home Assistant tries first.
        wanted = f"{domain}.{slugify(suggested_object_id)}"[:255].rstrip("_")
        if entity_id != wanted:
            found.append((entity_id, wanted))
        return entity_id

    with patch.object(er.EntityRegistry, "async_get_available_entity_id", available):
        yield found


async def _forget(hass: HomeAssistant) -> None:
    """Remove every entry of the integration with its devices and entities,
    and what Home Assistant keeps of removed ones, as before an installation."""
    devices = dr.async_get(hass)
    registry = er.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            devices.async_remove_device(device.id)
        await hass.config_entries.async_remove(entry.entry_id)
    for item in list(registry.entities.values()):
        if item.platform == DOMAIN:
            registry.async_remove(item.entity_id)
    # A removed entity would get its entity ID back.
    registry.deleted_entities.clear()
    await hass.async_block_till_done()


def _entity_ids(hass: HomeAssistant) -> dict[str, str]:
    """Platform and unique ID -> entity ID of every entity of the integration;
    the ID of the config entry in a unique ID as ``<entry>``, as in
    ``fixtures/beta6-entity-ids.json``."""
    result: dict[str, str] = {}
    for item in er.async_get(hass).entities.values():
        if item.platform != DOMAIN:
            continue
        unique_id = item.unique_id
        if item.config_entry_id and unique_id.startswith(f"{item.config_entry_id}:"):
            unique_id = "<entry>" + unique_id.removeprefix(item.config_entry_id)
        result[f"{item.domain} {unique_id}"] = item.entity_id
    return result


@contextmanager
def _translated_local_view() -> Iterator[None]:
    """The local view of the golden master with the translations of Home
    Assistant, as a real platform has them (its golden files are made
    without them)."""
    with patch.object(
        golden, "_add_platforms", partial(golden._add_platforms, translations=True)
    ):
        yield


async def numbered_entity_ids(
    hass: HomeAssistant, plant: golden.Plant, language: str
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """A new installation of the plant in the language: its entity IDs and
    every entity ID Home Assistant gave with its number (with the one it
    wanted)."""
    await _forget(hass)
    hass.config.language = language
    with recorded() as found, _translated_local_view():
        await golden.build_snapshot(hass, plant)
    return _entity_ids(hass), list(found)


def _beta6(name: str) -> dict[str, Any] | None:
    data = json.loads(BETA6.read_text(encoding="utf-8"))["plants"]
    return data.get(name)


async def updated_entity_ids(
    hass: HomeAssistant, plant: golden.Plant, language: str, before: dict[str, Any]
) -> tuple[dict[str, str], list[tuple[str, str]]]:
    """An update of the installation of 0.9.3-beta.6 in the language: the
    entities of ``before`` with their devices and entity IDs of then, then
    a real start. Its entity IDs and the numbered ones Home Assistant gave."""
    from tests import test_bacon_ha

    await _forget(hass)
    hass.config.language = language
    made: list[Any] = []

    def with_beta6(original: Any, hass_: HomeAssistant, *args: Any) -> Any:
        entry = original(hass_, *args)
        made.append(entry)
        devices = dr.async_get(hass_)
        registry = er.async_get(hass_)
        device_ids: dict[str, str] = {}
        for device in before["devices"]:
            identifiers = {tuple(pair) for pair in device["identifiers"]}
            device_ids[json.dumps(sorted(device["identifiers"]))] = (
                devices.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers=identifiers,
                    name=device["names"].get(language),
                ).id
            )
        for row in before["entities"]:
            if (entity_id := row["entity_ids"].get(language)) is None:
                continue
            registry.async_get_or_create(
                row["platform"],
                DOMAIN,
                # The entities of the config entry itself carry its ID.
                row["unique_id"].replace("<entry>", entry.entry_id),
                suggested_object_id=entity_id.split(".", 1)[1],
                config_entry=entry,
                device_id=device_ids.get(json.dumps(sorted(row["device"] or []))),
                disabled_by=(
                    er.RegistryEntryDisabler(row["disabled_by"])
                    if row["disabled_by"]
                    else None
                ),
                has_entity_name=True,
            )
            assert registry.async_get(entity_id) is not None
        return entry

    with (
        recorded() as found,
        _translated_local_view(),
        patch.object(
            golden, "managed_entry", partial(with_beta6, golden.managed_entry)
        ),
        patch.object(test_bacon_ha, "entry", partial(with_beta6, test_bacon_ha.entry)),
    ):
        await golden.build_snapshot(hass, plant)
    # The entities of 0.9.3-beta.6 were there before the start.
    assert len(made) == 1
    return _entity_ids(hass), list(found)


def _unique_id(key: str) -> str:
    return key.split(" ", 1)[1]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", sorted(golden.PLANTS))
async def test_no_entity_gets_a_numbered_entity_id(
    hass: HomeAssistant, freezer: Any, name: str
) -> None:
    """A new installation in every language and the update of the
    installation of 0.9.3-beta.6 in every language: no numbered entity ID
    but the named ones, and after the update the entity IDs of a new
    installation."""
    freezer.move_to(golden.FROZEN)
    plant = golden.PLANTS[name]
    before = _beta6(name)
    problems: list[str] = []
    for language in LANGUAGES:
        fresh, found = await numbered_entity_ids(hass, plant, language)
        given = {entity_id: key for key, entity_id in fresh.items()}
        for entity_id, wanted in found:
            key = given.get(entity_id, "? ?")
            if not allowed(name, language, _unique_id(key)):
                problems.append(f"{language} new: {entity_id} ({wanted} taken)")
        if before is None:
            continue
        updated, found = await updated_entity_ids(hass, plant, language, before)
        for row in before["entities"]:
            old = row["entity_ids"].get(language)
            key = f"{row['platform']} {row['unique_id']}"
            if old is None or key not in fresh:
                continue
            # A numbered one and the one it was numbered after get the entity
            # ID of a new installation; any other keeps its own or gets that.
            wanted = {fresh[key]} if row.get("numbered") else {old, fresh[key]}
            if updated.get(key) not in wanted:
                problems.append(
                    f"{language} update: {old} -> "
                    f"{updated.get(key)}, new installation {fresh[key]}"
                )
        given = {entity_id: key for key, entity_id in updated.items()}
        for entity_id, wanted in found:
            key = given.get(entity_id, "? ?")
            if not allowed(name, language, _unique_id(key)):
                problems.append(f"{language} update: {entity_id} ({wanted} taken)")
    assert problems == []


def test_the_named_numbered_entity_ids_cover_only_their_cases():
    """Each named case covers its plants, its entities and its languages
    only."""
    assert allowed(
        "k40_cloud", "de", "gateway-one:dhwCircuits:dhw1:temperatureLevels:low"
    )
    assert allowed(
        "k40_cloud", "en", "gateway-one:dhwCircuits:dhw1:temperatureLevels:low:control"
    )
    assert not allowed(
        "k40_cloud", "en", "gateway-one:dhwCircuits:dhw1:temperatureLevels:eco"
    )
    assert not allowed(
        "icom_gateway", "en", "gateway-one:dhwCircuits:dhw1:temperatureLevels:low"
    )
    assert allowed(
        "connectkey_zone_climate", "sk", "gateway-one:heatingCircuits:hc2:name"
    )
    assert not allowed(
        "connectkey_zone_climate", "sk", "gateway-one:heatingCircuits:hc1:name"
    )
    assert allowed("rrc_extras", "fr", "gateway-one:system:autoAway:comingHome:active")
    assert not allowed(
        "rrc_extras", "de", "gateway-one:system:autoAway:comingHome:active"
    )
    assert not allowed("rrc_dhw", "en", "gateway-one:system:hydraulicBalancing:enabled")
    assert not allowed(
        "holidays_legacy", "en", "gateway-one:system:holidayModes:hm4:hcMode"
    )


# Plants of the golden master without entity IDs of 0.9.3-beta.6: the local
# view is made without the translations of Home Assistant (its entity IDs
# there are no real ones), the water softeners came after 0.9.3-beta.6.
WITHOUT_BETA6 = frozenset(
    {"k40_local_view", "bacon_softener_aq_4000i", "bacon_softener_we_800i"}
)


def test_the_entity_ids_of_beta6_are_of_plants_of_the_golden_master():
    """X63: the whole registry of every plant of 0.9.3-beta.6 in every
    language, not only the numbered entities."""
    data = json.loads(BETA6.read_text(encoding="utf-8"))["plants"]
    assert set(data) == set(golden.PLANTS) - WITHOUT_BETA6
    for name, plant in data.items():
        assert any(row["disabled_by"] is None for row in plant["entities"]), name
        devices = {json.dumps(sorted(item["identifiers"])) for item in plant["devices"]}
        for row in plant["entities"]:
            assert set(row["entity_ids"]) == set(LANGUAGES), row["unique_id"]
            assert row["unique_id"].startswith(
                (f"{golden.GATEWAY_ID}:", "<entry>:", "bacon:")
            )
            assert row["device"] is None or json.dumps(sorted(row["device"])) in devices
    # Disabled entities of then are there too.
    assert sum(
        row["disabled_by"] == "integration"
        for plant in data.values()
        for row in plant["entities"]
    ) > 1000
    # Every entity with a number of then is there, with the one before it.
    assert sum(
        bool(row.get("numbered"))
        for plant in data.values()
        for row in plant["entities"]
    ) == 81
