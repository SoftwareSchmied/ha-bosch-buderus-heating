"""Entity IDs of the two brine temperatures, whose names were swapped (#201).

Up to 0.9.6-beta.1 the integration named ``collectorInflowTemp`` "Brine
outlet temperature" and ``collectorOutflowTemp`` "Brine inlet temperature".
The apps name them the other way round, and the readings agree: while the
heat pump heats, the brine that comes back from the ground collector into the
heat pump (``collectorInflowTemp``, the inlet) is the warmer one. Home
Assistant keeps the entity ID it made of the old name, so on an installation
from before ``..._brine_inlet_temperature`` would go on showing the outlet.

Once, before the entities are added, the two entity IDs of each heat source
swap (``swap_brine_entity_ids``), when

- both registry entries were registered with the old names (by a version
  from before), and
- both entity IDs are exactly the ones Home Assistant gave to these names,
  with the same parts in front (device name, area) and the same number.

The swap goes over a free entity ID in between, so no entity ID is ever
taken twice. Otherwise nothing changes: an entity ID set in Home Assistant
stays, and so does the other one of the pair. With only one of the two
registered, it moves to the entity ID of its new name while that is free.
The same holds for the sensors of each source of a paired reading
(``:source_local``, ``:source_cloud``) and for the local-only readings.

The registry entries stay the same: unique ID (the path), settings, history
and statistics go with them (Home Assistant's recorder moves a history in its
own queue, in the order of the changes). Every entry looked at gets a marker
in its entity options (``MARKER``, with the outcome) and is never looked at
again, also not after a downgrade to a released version and a new update:
the released versions neither read nor remove it, and the version and minor
version of the config entry stay. The diagnostics show the outcome per pair
(``brine_entity_id_diagnostics``), without entity IDs.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from homeassistant.const import ATTR_RESTORED, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .given_entity_ids import given_full_name, given_parts, numbered_entity_id
from .log_helpers import log_failure
from .resource_catalog import resource_name

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# The brine coming back from the ground collector into the heat pump (inlet)
# and the brine leaving the heat pump for the collector (outlet).
INFLOW: Final = "collectorInflowTemp"
OUTFLOW: Final = "collectorOutflowTemp"
# The entity options of a registry entry that was looked at: {"outcome": ...}.
MARKER: Final = f"{DOMAIN}.brine_names"
SWAPPED: Final = "swapped"
MOVED: Final = "moved"
# Not both as Home Assistant gave them to the old names (set in Home
# Assistant, or one of them registered with its new name already).
KEPT_NOT_GIVEN: Final = "kept_not_given"
# The entity ID it would get is taken (another entity, or a state shown).
KEPT_TAKEN: Final = "kept_taken"
# A brine temperature after "<gateway>:": local-only or not, the heat
# source, which of the two, the source of a paired reading.
BRINE_KEY: Final = re.compile(
    r"(?P<local>local_only:)?heatSources:(?P<source>hs[^:]+):brineCircuit:"
    rf"(?P<leaf>{INFLOW}|{OUTFLOW})(?P<suffix>:source_[^:]+)?"
)
_SWAP_ID: Final = f"{DOMAIN}_brine_swap"


@dataclass(frozen=True, slots=True)
class _Names:
    """The names of now in the language of Home Assistant: inlet and outlet."""

    inlet: str
    outlet: str

    def now(self, leaf: str) -> str:
        return self.inlet if leaf == INFLOW else self.outlet

    def before(self, leaf: str) -> str:
        return self.outlet if leaf == INFLOW else self.inlet


@dataclass(frozen=True, slots=True)
class _Given:
    """How Home Assistant made an entity ID of an old name: the name it was
    made of (``object_id_base`` or ``original_name``), the parts in front
    and its number."""

    name: str
    words: tuple[str | None, ...]
    number: int


def _names(language: str) -> _Names | None:
    """None when the two names cannot be told apart in a name."""
    inlet = resource_name(f"/heatSources/hs1/brineCircuit/{INFLOW}", language=language)
    outlet = resource_name(
        f"/heatSources/hs1/brineCircuit/{OUTFLOW}", language=language
    )
    if not inlet or not outlet or inlet in outlet or outlet in inlet:
        return None
    return _Names(inlet, outlet)


def _registered_names(item: er.RegistryEntry) -> list[str]:
    base: str | None = getattr(item, "object_id_base", None)
    return [name for name in dict.fromkeys((base, item.original_name)) if name]


def _named_before(item: er.RegistryEntry, leaf: str, names: _Names) -> bool:
    """Registered with its old name (by a version from before)."""
    before, now = names.before(leaf), names.now(leaf)
    return any(before in name and now not in name for name in _registered_names(item))


def _given_before(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    item: er.RegistryEntry,
    leaf: str,
    names: _Names,
) -> _Given | None:
    """How Home Assistant made the entity ID of the old name, else None."""
    before, now = names.before(leaf), names.now(leaf)
    for name in _registered_names(item):
        if before not in name or now in name:
            continue
        if (parts := given_parts(hass, registry, item, name)) is not None:
            return _Given(name, *parts)
    return None


def _vacates(hass: HomeAssistant, entity_id: str) -> bool:
    """No entity shows a state there: none at all, or the one Home Assistant
    keeps for a registered entity not added yet (it moves with the entry)."""
    state = hass.states.get(entity_id)
    return state is None or bool(state.attributes.get(ATTR_RESTORED))


def _free(hass: HomeAssistant, registry: er.EntityRegistry, entity_id: str) -> bool:
    return not registry.async_is_registered(entity_id) and hass.states.async_available(
        entity_id
    )


def _pairs(
    registry: er.EntityRegistry, owner: str
) -> dict[str, dict[str, er.RegistryEntry]]:
    """The brine temperatures of a gateway by pair ("hs1",
    "local_only:hs1", "hs1:source_local" ...), each by its leaf."""
    pairs: dict[str, dict[str, er.RegistryEntry]] = {}
    for item in registry.entities.values():
        if (
            item.platform != DOMAIN
            or item.domain != Platform.SENSOR
            or not item.unique_id.startswith(owner)
        ):
            continue
        found = BRINE_KEY.fullmatch(item.unique_id.removeprefix(owner))
        if found is None:
            continue
        label = f"{found['local'] or ''}{found['source']}{found['suffix'] or ''}"
        pairs.setdefault(label, {})[found["leaf"]] = item
    return pairs


def _swap(registry: er.EntityRegistry, first: str, second: str) -> None:
    """Swap two entity IDs over a free one in between; put back on failure."""
    between = registry.async_get_available_entity_id(Platform.SENSOR, _SWAP_ID)
    registry.async_update_entity(first, new_entity_id=between)
    try:
        registry.async_update_entity(second, new_entity_id=first)
    except ValueError:
        registry.async_update_entity(between, new_entity_id=first)
        raise
    try:
        registry.async_update_entity(between, new_entity_id=second)
    except ValueError:
        registry.async_update_entity(first, new_entity_id=second)
        registry.async_update_entity(between, new_entity_id=first)
        raise


def _settle(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    pair: Mapping[str, er.RegistryEntry],
    names: _Names,
) -> str | None:
    """Swap or move the entity IDs of one pair; the outcome, None when there
    is nothing to look at (registered with the names of now)."""
    if not any(_named_before(item, leaf, names) for leaf, item in pair.items()):
        return None
    given = {
        leaf: _given_before(hass, registry, item, leaf, names)
        for leaf, item in pair.items()
    }
    if len(pair) == 1:
        ((leaf, item),) = pair.items()
        if (found := given[leaf]) is None:
            return KEPT_NOT_GIVEN
        name = found.name.replace(names.before(leaf), names.now(leaf))
        target = numbered_entity_id(
            item.domain, given_full_name(found.words, name), found.number
        )
        if not _free(hass, registry, target):
            return KEPT_TAKEN
        registry.async_update_entity(item.entity_id, new_entity_id=target)
        return MOVED
    inflow, outflow = given[INFLOW], given[OUTFLOW]
    if (
        inflow is None
        or outflow is None
        or (inflow.words, inflow.number) != (outflow.words, outflow.number)
        or inflow.name.replace(names.outlet, names.inlet) != outflow.name
    ):
        return KEPT_NOT_GIVEN
    first, second = pair[INFLOW].entity_id, pair[OUTFLOW].entity_id
    if not (_vacates(hass, first) and _vacates(hass, second)):
        return KEPT_TAKEN
    _swap(registry, first, second)
    return SWAPPED


def swap_for_gateway(hass: HomeAssistant, gateway_id: str) -> dict[str, str]:
    """Look at every pair of the gateway that has no marker yet; the outcome
    per pair that was looked at."""
    names = _names(hass.config.language)
    if names is None:
        return {}
    registry = er.async_get(hass)
    outcomes: dict[str, str] = {}
    for label, pair in sorted(_pairs(registry, f"{gateway_id}:").items()):
        if any(MARKER in item.options for item in pair.values()):
            continue  # looked at before: never again
        try:
            outcome = _settle(hass, registry, pair, names)
        except ValueError as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The entity IDs of the brine temperatures could not be changed",
                error=err,
            )
            outcome = KEPT_TAKEN
        if outcome is None:
            continue
        for item in pair.values():
            # By the registry ID: the entity ID may have changed.
            if (current := registry.async_get(item.id)) is not None:
                registry.async_update_entity_options(
                    current.entity_id, MARKER, {"outcome": outcome}
                )
        outcomes[label] = outcome
    return outcomes


def swap_brine_entity_ids(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """Swap the entity IDs of the brine temperatures of this gateway once,
    before its entities are added; an unexpected failure is logged and never
    keeps the entities from being added."""
    try:
        swap_for_gateway(coordinator.hass, coordinator.gateway.gateway_id)
    except Exception as err:
        log_failure(
            _LOGGER,
            logging.ERROR,
            "The entity IDs of the brine temperatures could not be changed",
            error=err,
        )


def brine_entity_id_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, str]:
    """The outcome per pair of this gateway that was looked at (``MARKER``),
    without entity IDs; never fails."""
    try:
        registry = er.async_get(coordinator.hass)
        pairs = _pairs(registry, f"{coordinator.gateway.gateway_id}:")
        report: dict[str, str] = {}
        for label, pair in sorted(pairs.items()):
            outcomes = sorted(
                str(marker.get("outcome"))
                for item in pair.values()
                if isinstance(marker := item.options.get(MARKER), Mapping)
            )
            if outcomes:
                report[label] = outcomes[0]
        return report
    except Exception:  # the report must stay available
        return {"error": "unavailable"}
