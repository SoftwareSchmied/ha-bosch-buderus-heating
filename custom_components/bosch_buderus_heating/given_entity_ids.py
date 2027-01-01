"""Entity IDs Home Assistant gave to the names readings had before.

Some readings had the name of another reading up to 0.9.3-beta.6, so Home
Assistant numbered their entity IDs ("_2", "_3" ...): the hot water readings
of the variable tariff, the fields of the holiday slots of the older format,
the hot water setpoint of a room controller and, in a few languages, the
active heat source of a hybrid system. Since 0.9.3-beta.7 each has a name of
its own, and a new installation gives it the entity ID of that name.

An installation from before gets these entity IDs once, before the entities
are added (``move_given_entity_ids``). Only an entity ID that is exactly one
Home Assistant gave moves: the full name it made the entity ID of (what it
put in front, the device name and on newer versions also the area, and the
old name in the language of Home Assistant), as it is or with Home
Assistant's number ("_2", "_3" ...). It moves to the entity ID of the new name
with the same part in front, and only when that is free. Any other entity ID
was set in Home Assistant and stays. The registry entry stays the same, so
the settings and the history go with it.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.const import MAX_LENGTH_STATE_ENTITY_ID, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import slugify

from .const import DOMAIN
from .device import grouped_entity_name, known_heat_pump
from .hc_controls_extra import plant_has_heat_pump
from .log_helpers import log_failure
from .resource_catalog import (
    EarlierName,
    earlier_reading_name,
    named_by_plant_type,
    resource_name,
)
from .write_policies import context_of, rrc_kwargs

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)
# The number Home Assistant puts after a taken entity ID ("_2", "_3" ...).
_NUMBERED = re.compile(r"(.+)_([2-9]|[1-9][0-9]+)")
# The parts Home Assistant makes the entity ID of a new entity of, in its
# order (None is the name of the entity): the device name and the name; from
# 2026.9 (the versions with entity name parts) also with the area of the
# device in front. A setting of these parts in Home Assistant adds its own
# order (with the floor of the area, for example).
_DEVICE_AND_NAME: tuple[str | None, ...] = ("device", None)
_AREA_DEVICE_AND_NAME: tuple[str | None, ...] = ("area", "device", None)


@dataclass(frozen=True, slots=True)
class Renamed:
    """A reading whose entity ID came from another name up to 0.9.3-beta.6.

    ``earlier``: that name, ``now``: the name the entity ID of a new entity
    is made of; both with the group in front, in the language of Home
    Assistant. ``numbered_only``: only an entity ID with Home Assistant's
    number moves (the reading without it kept its name's entity ID)."""

    earlier: str
    now: str
    numbered_only: bool


def reading_name(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    subkey: str | None = None,
) -> str:
    """The name of the reading of a resource (or of a part of it) with its
    group in front, which its entity ID is made of (a reading next to its
    control shows "(state)" after it, but its entity ID is made of the name
    without it)."""
    name = resource_name(
        path,
        subkey,
        language=coordinator.hass.config.language,
        heat_pump=named_by_plant_type(path)
        and (plant_has_heat_pump(coordinator) or known_heat_pump(coordinator)),
        **rrc_kwargs(context_of(coordinator).rrc_plant),
    )
    return grouped_entity_name(coordinator, path, name)


def renamed_reading(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> Renamed | None:
    """The name before and the name now of a renamed reading, else None."""
    earlier: EarlierName | None = earlier_reading_name(
        path,
        coordinator.hass.config.language,
        rrc_plant=context_of(coordinator).rrc_plant,
    )
    if earlier is None:
        return None
    before = grouped_entity_name(coordinator, path, earlier.name)
    now = reading_name(coordinator, path)
    if before == now:
        return None
    return Renamed(before, now, earlier.numbered_only)


def given_entity_id(domain: str, name: str) -> str:
    """The entity ID Home Assistant gives a new entity of this full name
    while it is free."""
    return f"{domain}.{slugify(name)}"[:MAX_LENGTH_STATE_ENTITY_ID].rstrip("_")


def numbered_entity_id(domain: str, name: str, number: int) -> str:
    """The entity ID Home Assistant gives a new entity of this full name with
    its number ("_2", "_3" ... while the ones before are taken; 1: none)."""
    if number == 1:
        return given_entity_id(domain, name)
    suffix = f"_{number}"
    room = MAX_LENGTH_STATE_ENTITY_ID - len(suffix)
    return f"{domain}.{slugify(name)}"[:room] + suffix


def given_number(domain: str, name: str, entity_id: str) -> int | None:
    """1 when Home Assistant gives a new entity of the full name ``name``
    this entity ID, the number when it gives it with its number ("_2", "_3"
    ... while the ones before are taken), else None."""
    if entity_id == given_entity_id(domain, name):
        return 1
    if (numbered := _NUMBERED.fullmatch(entity_id)) is None:
        return None
    number = numbered.group(2)
    room = MAX_LENGTH_STATE_ENTITY_ID - len(number) - 1
    preferred = f"{domain}.{slugify(name)}"[:room]
    return int(number) if numbered.group(1) == preferred else None


def _layouts(registry: er.EntityRegistry) -> list[tuple[str | None, ...]]:
    layouts = [_DEVICE_AND_NAME]
    if hasattr(er, "EntityNamePart"):
        layouts.append(_AREA_DEVICE_AND_NAME)
    settings = getattr(registry, "settings", None)
    if (parts := getattr(settings, "entity_id_parts", None)) is not None:
        layouts.append(tuple(None if part == "entity" else str(part) for part in parts))
    return layouts


def _full_names(
    hass: HomeAssistant, registry: er.EntityRegistry, entry: er.RegistryEntry
) -> list[tuple[str | None, ...]]:
    """The ways Home Assistant may have made the full name of the entity when
    it registered it, as words (None is the name of the entity): with the
    device name of Home Assistant or of the integration, the device's area
    and its floor now, in each order of parts. (A device of this integration
    is never the child device of another one.)"""
    device = dr.async_get(hass).async_get(entry.device_id) if entry.device_id else None
    if device is None:
        # Without a device Home Assistant takes the name alone.
        return [(None,)]
    area = ar.async_get(hass).async_get_area(device.area_id) if device.area_id else None
    floor = (
        fr.async_get(hass).async_get_floor(area.floor_id)
        if area is not None and area.floor_id
        else None
    )
    full_names: list[tuple[str | None, ...]] = []
    for layout in _layouts(registry):
        for device_name in dict.fromkeys(
            name for name in (device.name_by_user, device.name) if name
        ):
            words = {
                "area": area.name if area is not None else None,
                "device": device_name,
                "floor": floor.name if floor is not None else None,
            }
            full_names.append(
                tuple(
                    part if part is None else words[part]
                    for part in layout
                    if part is None or words.get(part)
                )
            )
    return full_names


def _join(words: tuple[str | None, ...], name: str) -> str:
    return " ".join(name if word is None else word for word in words)


def given_parts(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    entry: er.RegistryEntry,
    name: str,
) -> tuple[tuple[str | None, ...], int] | None:
    """The parts in front of the name (None stands for the name) and Home
    Assistant's number (1: none) when it gave the entity ID of the entry to
    the full name made of ``name``; else None (an entity ID set in Home
    Assistant, or one of another name)."""
    for words in _full_names(hass, registry, entry):
        number = given_number(entry.domain, _join(words, name), entry.entity_id)
        if number is not None:
            return words, number
    return None


def given_full_name(words: tuple[str | None, ...], name: str) -> str:
    """The full name of the parts in front (``given_parts``) and a name."""
    return _join(words, name)


def entity_id_given(
    hass: HomeAssistant, registry: er.EntityRegistry, entry: er.RegistryEntry
) -> bool:
    """Whether the entity ID of an entry is one Home Assistant gave to the
    name the integration last registered for it (``original_name``), as it
    is or with Home Assistant's number. False for an entity ID set in Home
    Assistant, and when it cannot be told (no registered name)."""
    name = entry.original_name
    if not name:
        return False
    return any(
        given_number(entry.domain, _join(words, name), entry.entity_id) is not None
        for words in _full_names(hass, registry, entry)
    )


@dataclass(frozen=True, slots=True)
class _Move:
    target: str
    number: int
    words: tuple[str | None, ...]


def _given_move(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    entry: er.RegistryEntry,
    renamed: Renamed,
) -> _Move | None:
    """Where the entity ID Home Assistant gave to the old name moves, else
    None (an entity ID set in Home Assistant)."""
    for words in _full_names(hass, registry, entry):
        number = given_number(
            entry.domain, _join(words, renamed.earlier), entry.entity_id
        )
        if number is None or (renamed.numbered_only and number == 1):
            continue
        return _Move(
            given_entity_id(entry.domain, _join(words, renamed.now)), number, words
        )
    return None


def _given_before(
    registry: er.EntityRegistry,
    entry: er.RegistryEntry,
    move: _Move,
    renamed: Renamed,
) -> bool:
    """The same resource of another gateway with the same full name has the
    old name's entity ID with a lower number (or none): that one moves."""
    key = entry.unique_id.partition(":")[2]
    earlier = _join(move.words, renamed.earlier)
    for other in registry.entities.values():
        # The entity ID of another platform never is one of this name.
        if (
            other.platform == DOMAIN
            and other.unique_id.partition(":")[2] == key
            and (number := given_number(entry.domain, earlier, other.entity_id))
            is not None
            and number < move.number
        ):
            return True
    return False


def _renamed_entries(
    coordinator: BoschBuderusDataUpdateCoordinator, registry: er.EntityRegistry
) -> Iterator[tuple[er.RegistryEntry, Renamed]]:
    """The registry entries of the renamed readings of this gateway."""
    owner = f"{coordinator.gateway.gateway_id}:"
    for entry in sorted(registry.entities.values(), key=lambda item: item.entity_id):
        if (
            entry.platform != DOMAIN
            or entry.domain != Platform.SENSOR
            or not entry.unique_id.startswith(owner)
        ):
            continue
        # The unique ID of a reading is its path after the gateway ID.
        path = "/" + entry.unique_id.removeprefix(owner).replace(":", "/")
        if (renamed := renamed_reading(coordinator, path)) is not None:
            yield entry, renamed


def move_given_entity_ids(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """Move the entity IDs Home Assistant gave to the old names of renamed
    readings of this gateway to the ones a new installation gives them.

    Before the entities are added, so that no entity changes its entity ID
    while it is shown; once, as afterwards the entity ID is the one of the
    new name. Only to a free entity ID. Where the same resource of another
    gateway with the same device name has the old entity ID with a lower
    number (or none), that one moves and this one stays, whichever gateway
    starts first. An unexpected failure is logged and never keeps the
    entities of the view from being added (X63).
    """
    try:
        _move_given_entity_ids(coordinator)
    except Exception as err:
        log_failure(
            _LOGGER,
            logging.ERROR,
            "Entity IDs of renamed readings could not be changed",
            error=err,
        )


def _move_given_entity_ids(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """The moves of ``move_given_entity_ids``."""
    hass = coordinator.hass
    registry = er.async_get(hass)
    for entry, renamed in list(_renamed_entries(coordinator, registry)):
        move = _given_move(hass, registry, entry, renamed)
        if (
            move is None
            or registry.async_is_registered(move.target)
            or not hass.states.async_available(move.target)
            or _given_before(registry, entry, move, renamed)
        ):
            continue
        try:
            registry.async_update_entity(entry.entity_id, new_entity_id=move.target)
        except ValueError as err:
            log_failure(
                _LOGGER, logging.WARNING, "An entity ID could not be changed", error=err
            )
