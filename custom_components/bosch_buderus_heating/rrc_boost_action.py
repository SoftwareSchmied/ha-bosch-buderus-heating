"""P12.6: the action ``start_room_boost`` of an RRC 2.0 room controller.

The action targets the boost switch of a room controller and starts the boost
for the rooms it names (zone climate entities of the same controller), with an
optional duration in hours and temperature in °C. The switch reads the boost,
the zone list and the limits freshly, checks the rooms against the rooms the
boost may heat, sends the whole structure once and reads it back
(``RrcBoostSwitch.async_start_rooms``). A running boost is never changed.
``validate_only`` checks and answers without sending. Expected, untested on
a real controller.
"""

from __future__ import annotations

import re
from typing import Any, Final

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.typing import VolDictType

from .const import DOMAIN
from .ha_schema import validation as vol
from .rrc_absence_entities import RrcBoostSwitch

SERVICE_START_ROOM_BOOST: Final = "start_room_boost"
SERVICE_SCHEMA: Final[VolDictType] = {
    vol.Required("zones"): cv.entity_ids,
    vol.Optional("duration"): vol.Coerce(float),
    vol.Optional("temperature"): vol.Coerce(float),
    vol.Optional("validate_only", default=False): cv.boolean,
}


def _error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the action once, in ``async_setup``."""
    service.async_register_batched_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_START_ROOM_BOOST,
        entity_domain=Platform.SWITCH,
        schema=SERVICE_SCHEMA,
        func=async_start_room_boost,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _zone_ids(
    hass: HomeAssistant, switch: RrcBoostSwitch, entity_ids: list[str]
) -> dict[int, str]:
    """Zone ID -> entity ID of the chosen zone climate entities; only zones
    of the switch's own controller."""
    registry = er.async_get(hass)
    own = switch.registry_entry
    pattern = re.compile(
        rf"{re.escape(switch.coordinator.gateway.gateway_id)}:zones:zn([0-9]+):climate"
    )
    zones: dict[int, str] = {}
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        match = (
            pattern.fullmatch(entry.unique_id)
            if entry is not None
            and entry.platform == DOMAIN
            and entry.domain == Platform.CLIMATE
            and own is not None
            and entry.config_entry_id == own.config_entry_id
            else None
        )
        if match is None:
            raise _error("rrc_boost_not_a_zone", entity=entity_id)
        zones.setdefault(int(match[1]), entity_id)
    return zones


async def async_start_room_boost(
    entities: list[Any], call: ServiceCall
) -> dict[str, Any] | None:
    """Start the boost of each targeted room controller, one after the
    other; the first failure ends the action."""
    if not entities:
        raise _error("rrc_boost_action_target")
    if not all(isinstance(entity, RrcBoostSwitch) for entity in entities):
        raise _error("rrc_boost_action_target")
    # X101: the rooms of every controller are checked first, so a room that
    # belongs to another controller stops the action before any boost starts.
    rooms = [
        (entity, _zone_ids(entity.hass, entity, call.data["zones"]))
        for entity in entities
    ]
    responses: dict[str, Any] = {}
    for entity, zones in rooms:
        responses[entity.entity_id] = await entity.async_start_rooms(
            zones,
            temperature=call.data.get("temperature"),
            duration=call.data.get("duration"),
            validate_only=call.data["validate_only"],
        )
    return responses
