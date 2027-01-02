"""LAT01 C: the choice "Fast reads (10 s)" of a K40/MX400 local access.

Up to ten live data points are read every 10 seconds instead of with the
usual interval. They are chosen as entities: only an enabled entity that
reads one path and shows its local reading (a reading only the local access
provides, a system shown from its local readings, or a cloud entity of a
paired reading with "Use local values for existing entities" on). Each path
is offered once: by its local entity, by its cloud entity only without an
enabled local one. The access keeps the paths; a path whose entity was
disabled or removed, or that the gateway stopped giving, is read at its usual
pace again without an error. A saved path with such an entity stays chosen in
the dialog until it is removed there, also while the gateway has not given it
since the start or does not give it now. Nothing here sends a request.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .configuration import (
    LOCAL_KIND,
    local_fast_choice,
    local_values_choice_applies,
    local_values_enabled,
)
from .entity_use import PathUse, entity_use
from .entry_runtime import runtime_of
from .icom_access import is_icom_connection
from .local_polling.policy import FAST_LIMIT, fast_eligible
from .observations import pair_for_path

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .local_polling.capacity import FastEstimate
    from .local_polling.inventory import ResourceInventory

# The proposal for a heat pump, in this order: per rank the first form that
# the system has (a numbered heat source: hs1 before hs2), a later form only
# without the first.
_HS = "{hs}"
HEAT_PUMP_PROPOSAL: tuple[tuple[str, ...], ...] = (
    (
        "/heatSources/compressor/powerElecActual",
        "/heatSources/{hs}/refrigerant/compressorElecPowerActual",
    ),
    ("/heatSources/actualModulation",),
    ("/heatSources/{hs}/refrigerant/compressorActualSpeed",),
    ("/heatSources/{hs}/refrigerant/status",),
    (
        "/heatSources/Source/eHeater/status",
        "/heatSources/additionalHeater/primary/status",
    ),
    (
        "/heatSources/eHeater/powerElecActual",
        "/heatSources/eHeater/powerElecActualLowResolution",
    ),
    ("/heatSources/actualSupplyTemperature",),
    ("/heatSources/returnTemperature",),
    ("/heatSources/additionalHeater/flowTemp",),
    ("/heatSources/{hs}/supplyFlowCondenserTemp",),
)
# Without a compressor or refrigerant circuit: a boiler.
BOILER_PROPOSAL: tuple[tuple[str, ...], ...] = (
    ("/heatSources/actualModulation",),
    ("/heatSources/flameStatus",),
    ("/heatSources/actualSupplyTemperature",),
    ("/heatSources/returnTemperature",),
)
# A hybrid system (plant model): the burner status of its boiler right after
# the status of the refrigerant circuit, the two heat sources side by side.
# A heat pump alone reports /heatSources/flameStatus as well (its heat source
# runs), so only the plant kind adds it.
HYBRID_BURNER: tuple[str, ...] = ("/heatSources/flameStatus",)
_HYBRID_AFTER = 4
# Free places of a proposal (fewer than FAST_LIMIT values of its table) are
# filled from this reserve, in this order: the volume flow (with the supply
# and return temperature it gives the heat output), the speed of the primary
# pump (it sets the volume flow), the hot gas temperature (it follows the
# compressor within seconds), the fan speed of the outdoor unit and the air
# inlet temperature (TL2; both mark a defrost). Only candidates are proposed,
# so only live data points with an entity that shows the local value.
RESERVE_PROPOSAL: tuple[tuple[str, ...], ...] = (
    ("/heatSources/{hs}/pumpVolumeFlow",),
    ("/heatSources/{hs}/refrigerant/heatCarrierPumpSpeed",),
    ("/heatSources/{hs}/refrigerant/hotGasTemp",),
    ("/heatSources/{hs}/oduFanSpeed",),
    ("/heatSources/sensors/evaporatorTemp_tl2",),
)
# The resources of a hybrid control: a hybrid system while the plant model
# does not know the kind yet (the evidence "hybrid_resources" of local_only).
_HYBRID_RESOURCES = "/heatSources/hybrid/"
_HEAT_PUMP = re.compile(r"^/heatSources/(compressor/|hs[0-9]{1,2}/refrigerant/)")
# Why a chosen path is not read fast (diagnostics and the dialog).
NOT_ELIGIBLE = "not_eligible"
NO_ENTITY = "no_entity"
DISABLED = "disabled"
NOT_SHOWN = "not_shown"
UNCONFIRMED = "unconfirmed"
REASONS = (NOT_ELIGIBLE, NO_ENTITY, DISABLED, NOT_SHOWN, UNCONFIRMED)


def _pattern(template: str) -> re.Pattern[str]:
    return re.compile(
        "^" + re.escape(template).replace(re.escape(_HS), "(hs([0-9]{1,2}))") + "$"
    )


def proposal_table(
    paths: Iterable[str], hybrid: bool = False
) -> tuple[tuple[str, ...], ...]:
    """The table of a heat pump (with the burner of a hybrid system) or of a
    boiler, followed by the reserve."""
    known = set(paths)
    if not any(_HEAT_PUMP.match(path) for path in known):
        table = BOILER_PROPOSAL
    elif hybrid:
        table = (
            *HEAT_PUMP_PROPOSAL[:_HYBRID_AFTER],
            HYBRID_BURNER,
            *HEAT_PUMP_PROPOSAL[_HYBRID_AFTER:],
        )
    else:
        table = HEAT_PUMP_PROPOSAL
    return (*table, *RESERVE_PROPOSAL)


def propose(paths: Iterable[str], hybrid: bool = False) -> list[str]:
    """The proposed fast paths among ``paths``, at most ``FAST_LIMIT``:
    the table of the plant, free places filled from the reserve."""
    known = set(paths)
    chosen: list[str] = []
    for forms in proposal_table(known, hybrid):
        for template in forms:
            pattern = _pattern(template)
            found = sorted(
                (
                    (int(match.group(2)) if match.lastindex else 0, path)
                    for path in known
                    if (match := pattern.match(path))
                ),
            )
            if found:
                chosen.extend(path for _, path in found)
                break
    return chosen[:FAST_LIMIT]


@lru_cache(maxsize=1024)
def path_eligible(path: str) -> bool:
    """A concrete live data point of the local catalog (``fast_eligible``)."""
    from .local_api.catalog import request_for_path

    try:
        request = request_for_path(path)
    except ValueError:
        return False
    return request.path == path and fast_eligible(request)


def shows_local(path: str, use: PathUse, local_values: bool) -> bool:
    """Whether an enabled entity that reads only ``path`` shows its local
    reading: always for a local entity, for a cloud entity only of a paired
    reading (not a counter) with local values on."""
    if use.enabled_local:
        return True
    pair = pair_for_path(path)
    return use.enabled and local_values and pair is not None and not pair.counter


def path_reason(path: str, use: PathUse | None, local_values: bool) -> str | None:
    """Why ``path`` is not read fast, from the catalog and its entities;
    None: it may be (if the gateway gives it)."""
    if not path_eligible(path):
        return NOT_ELIGIBLE
    if use is None:
        return NO_ENTITY
    if not use.enabled:
        return DISABLED
    if not shows_local(path, use, local_values):
        return NOT_SHOWN
    return None


def confirmed(inventory: ResourceInventory | None, path: str) -> bool:
    """Whether the running access gave a usable value for ``path``."""
    if inventory is None:
        return False
    record = inventory.records.get(path)
    return (
        record is not None
        and record.confirmed
        and record.active
        and not record.invalid
        and fast_eligible(record.request)
    )


def pending(inventory: ResourceInventory | None, path: str) -> bool:
    """Whether the running access has not asked the gateway for ``path`` yet
    (shortly after a start): no value, no failed read, no problem."""
    if inventory is None:
        return False
    record = inventory.records.get(path)
    return (
        record is not None
        and not record.confirmed
        and record.active
        and not record.invalid
        and record.last_attempt is None
        and record.problem is None
        and fast_eligible(record.request)
    )


@dataclass(slots=True)
class FastChoice:
    """What the dialog of one local access shows and offers (LAT01 C)."""

    enabled: bool
    paths: tuple[str, ...]
    # Entity ID -> path of every entity that may be chosen, in path order.
    candidates: dict[str, str] = field(default_factory=dict)
    # The entities chosen now (saved, else the proposal).
    selected: list[str] = field(default_factory=list)
    # Saved paths that are not read fast now: path -> (label, reason).
    ignored: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Whether the access runs (the load can be worked out).
    running: bool = False
    source: Any = None
    saved: bool = False
    # A hybrid system (its proposal adds the burner status).
    hybrid: bool = False
    # Paths with a suitable entity the access has not asked for yet since
    # its start: offered once the gateway answered them (a saved one stays
    # chosen meanwhile).
    pending: set[str] = field(default_factory=set)
    # RV095B2: saved paths offered and chosen although the gateway has not
    # given them since the start or does not give them now; saving keeps them.
    unread: set[str] = field(default_factory=set)
    # Paths that could be chosen with "Use local values for existing
    # entities" on (only while it is off and the system has the choice).
    more_local: set[str] = field(default_factory=set)

    def paths_of(self, entity_ids: Iterable[str]) -> list[str]:
        """The paths of chosen entities, each once, in their order."""
        return list(
            dict.fromkeys(
                self.candidates[item] for item in entity_ids if item in self.candidates
            )
        )

    def estimate(self, paths: Iterable[str]) -> FastEstimate | None:
        reader = getattr(self.source, "fast_estimate", None)
        return reader(frozenset(paths)) if callable(reader) else None


def _entity(registry: Any, path: str, use: PathUse, local_values: bool) -> str | None:
    """The one enabled entity offered for ``path``: its local entity, else a
    cloud entity that shows the local value (paired, not a counter, with
    local values on)."""
    from .const import DOMAIN

    pair = pair_for_path(path)
    cloud_shows_local = local_values and pair is not None and not pair.counter
    fallback: str | None = None
    for domain, unique_id, local in use.entities:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        item = registry.async_get(entity_id) if entity_id else None
        if item is None or item.disabled:
            continue
        if local:
            return str(item.entity_id)
        if cloud_shows_local and fallback is None:
            fallback = str(item.entity_id)
    return fallback


def _label(registry: Any, path: str, use: PathUse | None) -> str:
    """The entity ID a path not read fast is named by: its local entity
    first, the path without a registered one."""
    from .const import DOMAIN

    if use is None:
        return path
    found = [
        (not local, entity_id)
        for domain, unique_id, local in use.entities
        if (entity_id := registry.async_get_entity_id(domain, DOMAIN, unique_id))
    ]
    return min(found)[1] if found else path


def _hybrid(runtime: Any, target_id: str, inventory: Any) -> bool:
    """Whether the system of a target is a hybrid system: its plant model,
    else (kind not known yet) a resource of the hybrid control the access
    has read."""
    from .plant_inputs import current_plant

    sources = [
        runtime.source_data(key)
        for key, binding in runtime.snapshot.bindings.items()
        if binding.target_id == target_id
    ]
    sources.append(runtime.target_views().get(target_id))
    known = False
    for source in sources:
        if source is None:
            continue
        plant = current_plant(source)
        if plant is None or plant.plant_kind is None:
            continue
        if plant.hybrid:
            return True
        known = True
    if known or inventory is None:
        return False
    return any(
        path.startswith(_HYBRID_RESOURCES)
        and record.confirmed
        and record.active
        and not record.invalid
        for path, record in inventory.records.items()
    )


def fast_choice(
    hass: HomeAssistant, entry: ConfigEntry[Any], connection_id: str
) -> FastChoice | None:
    """The fast-read choice of a K40/MX400 local access; None for another."""
    from homeassistant.helpers import entity_registry as er

    from .managed_entry import ManagedEntry

    owner = runtime_of(entry)
    if not isinstance(owner, ManagedEntry):
        return None
    runtime = owner.connections
    snapshot = runtime.snapshot
    connection = snapshot.connections.get(connection_id)
    if (
        connection is None
        or connection.kind != LOCAL_KIND
        or connection.unknown_access is not None
        or is_icom_connection(connection.to_data())
    ):
        return None
    options = snapshot.to_options()
    connections = options.get("connections")
    setting = (
        connections.get(connection_id) if isinstance(connections, Mapping) else None
    )
    if not isinstance(setting, Mapping):
        setting = {}
    saved = "local_fast" in setting
    enabled, paths = local_fast_choice(setting)
    choice = FastChoice(enabled, paths, saved=saved)
    use = entity_use(hass, entry)
    registry = er.async_get(hass)
    has_choice = local_values_choice_applies(snapshot, connection_id)
    for key, binding in snapshot.bindings.items():
        if binding.connection_id != connection_id or binding.adapter != LOCAL_KIND:
            continue
        locator = binding.to_data()["locator"]
        gateway = str(locator["value"]) if isinstance(locator, Mapping) else ""
        local_values = local_values_enabled(snapshot, binding.target_id, options)
        driver = runtime.source_driver(key)
        service = getattr(driver, "service", None)
        inventory = getattr(service, "inventory", None) if driver is not None else None
        if inventory is not None:
            choice.running, choice.source = True, driver
        choice.hybrid = choice.hybrid or _hybrid(runtime, binding.target_id, inventory)
        single = use.single_paths(gateway)
        for path, path_use in single.items():
            reason = path_reason(path, path_use, local_values)
            read = inventory is None or confirmed(inventory, path)
            if reason is None:
                entity_id = _entity(registry, path, path_use, local_values)
                if entity_id is None:
                    continue
                if read or path in paths:
                    # A saved path stays chosen until it is removed in the
                    # dialog: also one not read yet since the start (#150) or
                    # one the gateway does not give now (RV095B2).
                    choice.candidates.setdefault(entity_id, path)
                    if not read:
                        choice.unread.add(path)
                elif pending(inventory, path):
                    choice.pending.add(path)
            elif (
                reason == NOT_SHOWN
                and has_choice
                and not local_values
                and read
                and path_reason(path, path_use, True) is None
                and _entity(registry, path, path_use, True) is not None
            ):
                choice.more_local.add(path)
        offered = set(choice.candidates.values())
        for path in paths:
            if path in offered:
                continue
            known = single.get(path)
            reason = path_reason(path, known, local_values) or UNCONFIRMED
            choice.ignored[path] = (_label(registry, path, known), reason)
    by_path: dict[str, str] = {}
    for entity_id, path in choice.candidates.items():
        by_path.setdefault(path, entity_id)
    choice.pending -= set(by_path)
    choice.more_local -= set(by_path)
    choice.unread &= set(by_path)
    wanted = list(paths) if saved else propose(by_path, choice.hybrid)
    choice.selected = [by_path[path] for path in wanted if path in by_path]
    return choice
