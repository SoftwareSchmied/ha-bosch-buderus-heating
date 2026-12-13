"""LAT01 C: the choice "Fast reads (10 s)" of a K40/MX400 local access.

Up to ten live data points are read every 10 seconds instead of with the
usual interval. They are chosen as entities: only an enabled entity that
reads one path and shows its local reading (a reading only the local access
provides, a system shown from its local readings, or a cloud entity of a
paired reading with "Use local values for existing entities" on). The access
keeps the paths; a path whose entity was disabled or removed, or that the
gateway stopped giving, is read at its usual pace again without an error.
Nothing here sends a request.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .configuration import LOCAL_KIND, local_fast_choice, local_values_enabled
from .entity_use import PathUse, entity_use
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
_HEAT_PUMP = re.compile(r"^/heatSources/(compressor/|hs[0-9]{1,2}/refrigerant/)")
# Why a chosen path is not read fast (diagnostics and the dialog).
NOT_ELIGIBLE = "not_eligible"
NO_ENTITY = "no_entity"
DISABLED = "disabled"
NOT_SHOWN = "not_shown"
UNCONFIRMED = "unconfirmed"


def _pattern(template: str) -> re.Pattern[str]:
    return re.compile(
        "^" + re.escape(template).replace(re.escape(_HS), "(hs([0-9]{1,2}))") + "$"
    )


def propose(paths: Iterable[str]) -> list[str]:
    """The proposed fast paths among ``paths``, at most ``FAST_LIMIT``."""
    known = set(paths)
    table = (
        HEAT_PUMP_PROPOSAL
        if any(_HEAT_PUMP.match(path) for path in known)
        else BOILER_PROPOSAL
    )
    chosen: list[str] = []
    for forms in table:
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


def fast_choice(
    hass: HomeAssistant, entry: ConfigEntry[Any], connection_id: str
) -> FastChoice | None:
    """The fast-read choice of a K40/MX400 local access; None for another."""
    from homeassistant.helpers import entity_registry as er

    from .const import DOMAIN
    from .managed_entry import ManagedEntry

    owner = getattr(entry, "runtime_data", None)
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
        single = use.single_paths(gateway)
        for path, path_use in single.items():
            if path_reason(path, path_use, local_values) is not None:
                continue
            if inventory is not None and not confirmed(inventory, path):
                continue
            for domain, unique_id, local in path_use.entities:
                entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
                item = registry.async_get(entity_id) if entity_id else None
                if item is None or item.disabled:
                    continue
                pair = pair_for_path(path)
                if local or (local_values and pair is not None and not pair.counter):
                    choice.candidates.setdefault(item.entity_id, path)
        for path in paths:
            if path in choice.candidates.values():
                continue
            known = single.get(path)
            reason = path_reason(path, known, local_values) or UNCONFIRMED
            label = path
            if known is not None:
                for domain, unique_id, _ in known.entities:
                    if entity_id := registry.async_get_entity_id(
                        domain, DOMAIN, unique_id
                    ):
                        label = entity_id
                        break
            choice.ignored[path] = (label, reason)
    by_path: dict[str, str] = {}
    for entity_id, path in choice.candidates.items():
        by_path.setdefault(path, entity_id)
    wanted = list(paths) if saved else propose(by_path)
    choice.selected = [by_path[path] for path in wanted if path in by_path]
    return choice
