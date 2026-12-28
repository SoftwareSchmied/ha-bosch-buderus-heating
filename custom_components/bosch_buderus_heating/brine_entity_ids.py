"""Entity IDs of the two brine temperatures, whose names were swapped (#201).

Up to 0.9.6-beta.1 the integration named ``collectorInflowTemp`` "Brine
outlet temperature" and ``collectorOutflowTemp`` "Brine inlet temperature".
The apps name them the other way round, and the readings agree: while the
heat pump heats, the brine that comes back from the ground collector into the
heat pump (``collectorInflowTemp``, the inlet) is the warmer one. Home
Assistant keeps the entity ID it made of the old name, so on an installation
from before ``..._brine_inlet_temperature`` would go on showing the outlet.

Once, before the entities are added, the two entity IDs of each heat source
swap (``swap_brine_entity_ids``), when both entity IDs are exactly the ones
Home Assistant gave to the old names, with the same parts in front (device
name, area) and the same number. The names are looked for in every language
(Home Assistant's first), with the earlier names of a language too, since the
language of Home Assistant may have changed since. This also holds for
entries registered with the names of now: removed under a version from before
and added again, Home Assistant gives them back their entity IDs of before.
A pair registered with names of no version gets the marker ``kept_not_given``,
a pair that is already as now (the names of now and the entity IDs Home
Assistant gave to them) the marker ``current``: at a start, and for a new
installation already while Home Assistant registers its entries
(``_watch_new_entries``), so entity IDs set the other way round by hand are
never swapped back. An entry Home Assistant gives back its entity ID of
before (removed and added again) is not as now and keeps no marker, so the
next start swaps it.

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
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from homeassistant.const import ATTR_RESTORED, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .given_entity_ids import given_full_name, given_parts, numbered_entity_id
from .i18n import LANGUAGES, language_code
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
# Assistant, one of them with the entity ID of its new name already, or
# registered with names of no version).
KEPT_NOT_GIVEN: Final = "kept_not_given"
# The entity ID it would get is taken (another entity, or a state shown).
KEPT_TAKEN: Final = "kept_taken"
# Already as now at the first look: the names of now and the entity IDs Home
# Assistant gave to them (a new installation). Marked too, so that entity IDs
# set the other way round by hand later are never swapped back.
CURRENT: Final = "current"
# A brine temperature after "<gateway>:": local-only or not, the heat
# source, which of the two, the source of a paired reading.
BRINE_KEY: Final = re.compile(
    r"(?P<local>local_only:)?heatSources:(?P<source>hs[^:]+):brineCircuit:"
    rf"(?P<leaf>{INFLOW}|{OUTFLOW})(?P<suffix>:source_[^:]+)?"
)
_SWAP_ID: Final = f"{DOMAIN}_brine_swap"
# The key in hass.data while new brine entries are watched (once per run).
_WATCH: Final = f"{DOMAIN}.brine_names_watch"


@dataclass(frozen=True, slots=True)
class _Names:
    """The names of now in one language (or names a version had before in
    it): inlet and outlet. Before, each brine temperature had the other one's
    name."""

    inlet: str
    outlet: str

    def now(self, leaf: str) -> str:
        return self.inlet if leaf == INFLOW else self.outlet

    def before(self, leaf: str) -> str:
        return self.outlet if leaf == INFLOW else self.inlet


# Names that a language had before, by its names now (data, not a branch
# for a language): Swedish up to 0.9.3-beta.6.
_EARLIER: Final[Mapping[_Names, tuple[_Names, ...]]] = {
    _Names("Inloppstemperatur köldbärare", "Utloppstemperatur köldbärare"): (
        _Names("Köldbärare inloppstemperatur", "Köldbärare utloppstemperatur"),
    ),
}


@dataclass(frozen=True, slots=True)
class _Given:
    """How Home Assistant made an entity ID of an old name: the name it was
    made of (the registered name, ``object_id_base`` or ``original_name``,
    with the old name in it), the parts in front, its number and the names it
    was made with."""

    name: str
    words: tuple[str | None, ...]
    number: int
    names: _Names


def _names(language: str) -> _Names | None:
    """None when the two names cannot be told apart in a name."""
    inlet = resource_name(f"/heatSources/hs1/brineCircuit/{INFLOW}", language=language)
    outlet = resource_name(
        f"/heatSources/hs1/brineCircuit/{OUTFLOW}", language=language
    )
    if not inlet or not outlet or inlet in outlet or outlet in inlet:
        return None
    return _Names(inlet, outlet)


def _languages(language: str) -> list[tuple[_Names, ...]]:
    """The names of every language (Home Assistant's first), each with the
    names it had before; a language whose names cannot be told apart is left
    out."""
    first = language_code(language)
    variants: list[tuple[_Names, ...]] = []
    for code in dict.fromkeys((first, *LANGUAGES)):
        if (names := _names(code)) is not None:
            variants.append((names, *_EARLIER.get(names, ())))
    return variants


def _registered_names(item: er.RegistryEntry) -> list[str]:
    base: str | None = getattr(item, "object_id_base", None)
    return [name for name in dict.fromkeys((base, item.original_name)) if name]


def _named_before(
    item: er.RegistryEntry, leaf: str, variants: tuple[_Names, ...]
) -> bool:
    """Registered with an old name (by a version from before)."""
    return any(
        names.before(leaf) in name and names.now(leaf) not in name
        for name in _registered_names(item)
        for names in variants
    )


def _known(item: er.RegistryEntry, variants: list[tuple[_Names, ...]]) -> bool:
    """Registered with a name of a version, old or now, in any language."""
    return any(
        text in name
        for name in _registered_names(item)
        for names in (names for language in variants for names in language)
        for text in (names.inlet, names.outlet)
    )


def _given_now(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    item: er.RegistryEntry,
    leaf: str,
    variants: list[tuple[_Names, ...]],
) -> bool:
    """Registered with its name of now and with the entity ID Home Assistant
    gave to that name, in some language."""
    return any(
        names.now(leaf) in name
        and names.before(leaf) not in name
        and given_parts(hass, registry, item, name) is not None
        for name in _registered_names(item)
        for language in variants
        for names in language[:1]
    )


def _candidates(
    item: er.RegistryEntry, leaf: str, variants: tuple[_Names, ...]
) -> Iterator[tuple[str, _Names]]:
    """The registered names with an old name of the language in them instead
    of the one they have (old or now), each with the names it is made with."""
    for name in _registered_names(item):
        for found in variants:
            for text in (found.before(leaf), found.now(leaf)):
                if text not in name:
                    continue
                for names in variants:
                    yield name.replace(text, names.before(leaf)), names


def _given_before(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    item: er.RegistryEntry,
    leaf: str,
    variants: tuple[_Names, ...],
) -> _Given | None:
    """How Home Assistant made the entity ID of an old name, else None."""
    for name, names in _candidates(item, leaf, variants):
        if (parts := given_parts(hass, registry, item, name)) is not None:
            return _Given(name, *parts, names)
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
    variants: tuple[_Names, ...],
) -> str | None:
    """Swap or move the entity IDs of one pair by the names of one language;
    the outcome, None when there is nothing to look at (neither registered
    with an old name nor with the entity ID of one)."""
    given = {
        leaf: _given_before(hass, registry, item, leaf, variants)
        for leaf, item in pair.items()
    }
    if not any(
        given[leaf] is not None or _named_before(item, leaf, variants)
        for leaf, item in pair.items()
    ):
        return None
    if len(pair) == 1:
        ((leaf, item),) = pair.items()
        if (found := given[leaf]) is None:
            return KEPT_NOT_GIVEN
        name = found.name.replace(found.names.before(leaf), variants[0].now(leaf))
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
        or inflow.names != outflow.names
        or inflow.name.replace(inflow.names.outlet, inflow.names.inlet) != outflow.name
    ):
        return KEPT_NOT_GIVEN
    first, second = pair[INFLOW].entity_id, pair[OUTFLOW].entity_id
    if not (_vacates(hass, first) and _vacates(hass, second)):
        return KEPT_TAKEN
    _swap(registry, first, second)
    return SWAPPED


def _settle_in_any_language(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    pair: Mapping[str, er.RegistryEntry],
    variants: list[tuple[_Names, ...]],
) -> str | None:
    """The first outcome that changes or finds the pair taken, in the order
    of the languages; else kept_not_given when a language found the pair as
    not given or it was registered with names of no version; else current
    when the pair is as now; else None (the names of now with entity IDs set
    in Home Assistant: nothing to look at)."""
    kept = False
    for language in variants:
        outcome = _settle(hass, registry, pair, language)
        if outcome == KEPT_NOT_GIVEN:
            kept = True
        elif outcome is not None:
            return outcome
    if kept or not all(_known(item, variants) for item in pair.values()):
        return KEPT_NOT_GIVEN
    if all(
        _given_now(hass, registry, item, leaf, variants) for leaf, item in pair.items()
    ):
        return CURRENT
    return None


def swap_for_gateway(hass: HomeAssistant, gateway_id: str) -> dict[str, str]:
    """Look at every pair of the gateway that has no marker yet; the outcome
    per pair that was looked at."""
    variants = _languages(hass.config.language)
    registry = er.async_get(hass)
    outcomes: dict[str, str] = {}
    for label, pair in sorted(_pairs(registry, f"{gateway_id}:").items()):
        if any(MARKER in item.options for item in pair.values()):
            continue  # looked at before: never again
        try:
            outcome = _settle_in_any_language(hass, registry, pair, variants)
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


def mark_current(hass: HomeAssistant, owner: str) -> None:
    """Mark the pairs of the gateway (``owner``: its ID and ":") that are as
    now and have no marker yet (or only ``current`` on the other entry), and
    nothing else: no entity ID changes here."""
    variants = _languages(hass.config.language)
    registry = er.async_get(hass)
    for pair in _pairs(registry, owner).values():
        outcomes = {
            marker.get("outcome")
            for item in pair.values()
            if isinstance(marker := item.options.get(MARKER), Mapping)
        }
        if outcomes - {CURRENT}:
            continue
        # Alone or with both as now; next to a pair marked as now, each one
        # as now on its own (the other one was registered first).
        as_now = {
            leaf: MARKER not in item.options
            and _given_now(hass, registry, item, leaf, variants)
            for leaf, item in pair.items()
        }
        if not outcomes and not all(as_now.values()):
            continue
        for leaf, item in pair.items():
            if as_now[leaf]:
                registry.async_update_entity_options(
                    item.entity_id, MARKER, {"outcome": CURRENT}
                )


def _watch_new_entries(hass: HomeAssistant) -> None:
    """Mark a brine temperature registered as now (a new installation) while
    Home Assistant registers it, once per run of Home Assistant."""
    if hass.data.get(_WATCH):
        return
    hass.data[_WATCH] = True

    @callback
    def created(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        if event.data["action"] != "create":
            return
        item = er.async_get(hass).async_get(event.data["entity_id"])
        if item is None or item.platform != DOMAIN or item.domain != Platform.SENSOR:
            return
        if (found := BRINE_KEY.search(item.unique_id)) is None:
            return
        try:
            mark_current(hass, item.unique_id[: found.start()])
        except Exception as err:  # never in the way of adding entities
            log_failure(
                _LOGGER,
                logging.WARNING,
                "A new brine temperature could not be marked",
                error=err,
            )

    hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, created)


def swap_brine_entity_ids(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """Swap the entity IDs of the brine temperatures of this gateway once,
    before its entities are added, and watch for new ones; an unexpected
    failure is logged and never keeps the entities from being added."""
    try:
        _watch_new_entries(coordinator.hass)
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
