"""The entity IDs of the delete markers of the holiday slots.

The older holiday format reports a delete marker per slot
(``/system/holidayModes/hmN/delete``). Up to 0.9.3-beta.6 every one of
them was named "Delete", so Home Assistant gave them one entity ID, the
further ones with "_2", "_3" ... Each is named with the number of its slot
now; an installation from before takes the entity IDs of these names once.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.core import split_entity_id
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from .const import DOMAIN
from .device import grouped_entity_name
from .legacy_holidays import icom_delete_slot
from .log_helpers import log_failure
from .resource_catalog import earlier_holiday_delete_name, resource_name

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)
# The number Home Assistant puts after a taken entity ID ("_2", "_3" ...).
_NUMBERED = re.compile(r"(.+)_([2-9]|[1-9][0-9]+)")


def give_holiday_delete_markers_their_ids(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> None:
    """Move the entity IDs Home Assistant gave to the delete markers to the
    ones of their names now, as a new installation gives them.

    Only an entity ID that is still the one Home Assistant gave moves: the
    old name in the language of Home Assistant, or that one with "_2", "_3"
    ... while a delete marker of this gateway has it without the number. It
    moves only to an entity ID that is free; an entity ID set in Home
    Assistant stays. The registry entry stays the same, so the settings and
    the history go with it. What Home Assistant put in front of the name (the
    device name, on some versions also the area) stays.
    """
    hass = coordinator.hass
    registry = er.async_get(hass)
    language = hass.config.language
    owner = f"{coordinator.gateway.gateway_id}:"
    markers: dict[str, str] = {}  # entity ID -> path
    for item in list(registry.entities.values()):
        if item.domain != Platform.SENSOR or item.platform != DOMAIN:
            continue
        # The unique ID of another gateway keeps its gateway ID in front: no
        # path of a delete marker.
        path = "/" + item.unique_id.removeprefix(owner).replace(":", "/")
        if icom_delete_slot(path) is not None:
            markers[item.entity_id] = path
    # The entity IDs of the old name (without a number), with what is in
    # front of the name.
    fronts: dict[str, str] = {}
    for entity_id, path in markers.items():
        earlier = earlier_holiday_delete_name(path)
        object_id = split_entity_id(entity_id)[1]
        given = slugify(grouped_entity_name(coordinator, path, earlier or ""))
        if object_id == given or object_id.endswith(f"_{given}"):
            fronts[object_id] = object_id[: -len(given)]
    for entity_id, path in markers.items():
        object_id = split_entity_id(entity_id)[1]
        front = fronts.get(object_id)
        if front is None and (numbered := _NUMBERED.fullmatch(object_id)):
            front = fronts.get(numbered.group(1))
        if front is None:
            continue
        own = slugify(
            grouped_entity_name(
                coordinator, path, resource_name(path, language=language)
            )
        )
        target = f"{Platform.SENSOR}.{front}{own}"
        if registry.async_is_registered(target) or not hass.states.async_available(
            target
        ):
            continue
        try:
            registry.async_update_entity(entity_id, new_entity_id=target)
        except ValueError as err:
            log_failure(
                _LOGGER, logging.WARNING, "An entity ID could not be changed", error=err
            )
