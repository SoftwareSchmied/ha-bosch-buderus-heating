"""No two active entities of one device with the same name.

Home Assistant shows an entity with its full name: the name of its device
and its own name. Two entities of one device with the same full name cannot
be told apart in a dashboard, a list or a voice assistant. Every plant of
the golden master is set up as a new installation in each of the 19
languages, through the same setup as ``tests/test_numbered_entity_ids.py``
(``numbered_entity_ids``), and the full names are compared between the
active entities of each device, across platforms: those not disabled by the
integration. The full name is made like Home Assistant makes it, from the
registry: the name of the device and the entity's own name. The states are
read after the setup has ended; older Home Assistant versions such as
2026.5 write the state an unloaded entity leaves behind (unavailable,
restored) with the entity's own name only, without the device name. Letter
case and spaces do not tell names apart. Only ``SAME_NAMES`` names a case,
with why.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from tests import test_x40_golden as golden
from tests.test_numbered_entity_ids import numbered_entity_ids


@dataclass(frozen=True, slots=True)
class SameName:
    """Entities that may have the name of another entity of their device,
    and why.

    ``pattern``: the unique ID after the gateway ID (``re.fullmatch``);
    ``languages``: where (all when empty)."""

    plants: frozenset[str]
    pattern: str
    why: str
    languages: frozenset[str] = frozenset()


SAME_NAMES: tuple[SameName, ...] = (
    SameName(
        frozenset({"connectkey_zone_climate"}),
        r"heatingCircuits:hc2:.+",
        "Both heating circuits of this plant have the same name, set on the "
        "controller; the entities of a circuit are named after it.",
    ),
)


def allowed(plant: str, language: str, unique_id: str) -> bool:
    """An entity that ``SAME_NAMES`` lets have the name of another one."""
    key = unique_id.partition(":")[2]
    return any(
        plant in item.plants
        and (not item.languages or language in item.languages)
        and re.fullmatch(item.pattern, key) is not None
        for item in SAME_NAMES
    )


def full_name(item: er.RegistryEntry, devices: dr.DeviceRegistry) -> str:
    """The full name of an entity as Home Assistant makes it: with its own
    name, the name of its device in front; without, the device's name."""
    name = item.name or item.original_name
    device = devices.async_get(item.device_id) if item.device_id else None
    if not item.has_entity_name or device is None:
        return name or ""
    device_name = device.name_by_user or device.name
    if not name:
        return device_name or ""
    return f"{device_name} {name}" if device_name else name


def _shown(name: str) -> str:
    """A name as one reads it: letter case and spaces do not count."""
    return " ".join(name.split()).casefold()


def same_names(hass: HomeAssistant) -> list[list[tuple[str, str, str]]]:
    """The groups of active entities of the integration with one shown name
    on one device (entities without a device count as one device): each
    entity as its entity ID, its unique ID and its full name."""
    groups: dict[tuple[str | None, str], list[tuple[str, str, str]]] = defaultdict(list)
    devices = dr.async_get(hass)
    for item in er.async_get(hass).entities.values():
        if item.platform != DOMAIN or item.disabled_by is not None:
            continue
        name = full_name(item, devices)
        assert name, item.entity_id
        groups[(item.device_id, _shown(name))].append(
            (item.entity_id, item.unique_id, name)
        )
    return [sorted(group) for group in groups.values() if len(group) > 1]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", sorted(golden.PLANTS))
async def test_no_device_has_two_active_entities_with_one_name(
    hass: HomeAssistant, freezer: Any, name: str
) -> None:
    """A new installation in every language: on each device every active
    entity has a name of its own, but the named cases."""
    freezer.move_to(golden.FROZEN)
    plant = golden.PLANTS[name]
    problems: list[str] = []
    for language in LANGUAGES:
        await numbered_entity_ids(hass, plant, language)
        for group in same_names(hass):
            others = [
                entity_id
                for entity_id, unique_id, _name in group
                if not allowed(name, language, unique_id)
            ]
            # One entity keeps the name; each other one needs its case.
            if len(others) > 1:
                problems.append(f"{language}: {group[0][2]!r} {others}")
    assert problems == []


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_air_conditioner_shows_its_device_name_while_loaded(
    hass: HomeAssistant, freezer: Any
) -> None:
    """X61: while the entry is loaded, every state of the air conditioner
    carries its device name in ``friendly_name``, on every supported Home
    Assistant version. Only the state Home Assistant leaves behind after the
    entry is unloaded shows the entity's own name on 2026.5."""
    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(
        hass, golden.PLANTS["pointt_air_conditioner"]
    )
    names = {
        key: state["attributes"].get("friendly_name")
        for key, state in snapshot["states"].items()
    }
    assert names["climate gateway-one:airConditioning:climate"] == "Air conditioner"
    assert len(names) > 1
    assert all(
        isinstance(name, str) and name.startswith("Air conditioner")
        for name in names.values()
    ), names


def test_the_named_same_names_cover_only_their_cases() -> None:
    """Each named case covers its plants, its entities and its languages
    only."""
    assert allowed(
        "connectkey_zone_climate", "en", "gateway-one:heatingCircuits:hc2:climate"
    )
    assert allowed(
        "connectkey_zone_climate",
        "sk",
        "gateway-one:heatingCircuits:hc2:operationMode:control",
    )
    assert not allowed(
        "connectkey_zone_climate", "en", "gateway-one:heatingCircuits:hc1:climate"
    )
    assert not allowed(
        "connectkey_zone_climate", "en", "gateway-one:gateway:heating_status"
    )
    assert not allowed("k40_cloud", "en", "gateway-one:heatingCircuits:hc2:climate")
    assert not allowed(
        "icom_gateway", "de", "gateway-one:heatingCircuits:hc2:suWiThreshold"
    )
