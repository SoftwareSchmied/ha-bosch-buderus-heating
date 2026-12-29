"""E16: the one cleanup path of local single entities (plan 3.16, OA-11b).

Local single entities (``<gateway>:local_only:<path>``), the derived
installation date and the six load sensors of the local read tracks are
never removed automatically any more when the local access goes (BA-1).
They stay registered: one in use stays an entity object without a source
(LO-3, LO-6); one the integration disabled, nobody touched and no
configured binding of the plant could deliver can be removed with the
button of the repair notice ``entities_without_source`` (rules 1 to 6).

- **In use** (``entity_in_use``, rule 1): enabled, disabled or hidden by
  the user, customised (name, icon, area, labels), disabled by anything but
  the integration, or used by an automation or a script (as far as Home
  Assistant tells; dashboards it does not tell). Never removed, on no path.
- **Active, but untouched** (AENDERUNGEN 0f no. 23): an enabled entry without
  a possible source that nobody customised (no name, icon, area or label,
  not hidden by the user) and that no automation or script uses. It is in
  use by rule 1 and never removed automatically, but the repair offers it
  in a third group, never ticked: Home Assistant cannot tell whether a
  dashboard shows it, so only the user decides.
- **Possible source** (rule 3, static): every configured binding of the
  plant, switched on or off, resting or second in a conflict, whose kind
  can deliver the path: a local access always; the app cloud a path outside
  the static table of local single entities (``entity_scheme.app_local_only``,
  which is what its catalog does not deliver); the Open Web API a path of
  the positive list of its pinned variants (``local_only_under``); a kind
  this version does not know always. An outage, a pause, 404/422 or an
  unknown state never count as "no source": they change no binding.
- **Healthy** (rule 4): the configuration snapshot and the inventory of the
  cloud view are loaded, no sign-in is pending and the cloud is not paused.
- **Over time** (rule 5): the finding has to hold at two healthy checks at
  least 24 h apart (at the start and once a day). The marker of a plant
  (version, ``last_seen``, fingerprint, first finding) lies in the store
  of the request gate under ``<entry_id>:<target_id>`` and exists only
  while there is a candidate (D14). A different version, a ``last_seen``
  older than seven days or in the future, a fingerprint that does not fit
  the registry (an older version removed entries in between, a backup was
  restored) or a missing marker start the count again; nothing is offered
  at that check. Registry changes while this version runs (its own and the
  user's) are judged by the rules above directly and update the
  fingerprint, as do accesses added or removed in its dialogs (the
  bindings count as the entry stores them), so only changes made while it
  did not run reset the count.
- **8C-c** (rule 7, D12, D19, BA-3): the hand-over of a local single entity
  to the cloud's sensor of the same path stays where it applies (one cloud
  sensor, same native unit and state class). An entry the integration
  disabled and nobody touched goes as before (the cloud's sensor shows the
  reading). An entry in use without such a successor stays the entity of
  its reading with the cloud reading as its second source
  (``keeps_local_entity``); only when its unit or state class does not
  fit (or the cloud's sensor is registered already) the cloud's sensor is
  added at once and the old entry stays as an object without a source in
  the group "unit does not fit" of the repair, removed only when the user
  selects it there.

Deleted entries come back with their entity ID and settings when the same
unique ID is registered again (Home Assistant keeps deleted entries for a
limited time).
"""

from __future__ import annotations

import hashlib
import logging
import sys
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryChange,
)
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HassJob, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .access_types import access_type
from .configuration import load_configuration
from .const import DOMAIN
from .entity_scheme import app_local_only, moves_entries
from .entry_runtime import runtime_of
from .local_load_sensors import translation_keys as load_keys
from .local_only_pair import reviewed_definition
from .local_only_sensor import (
    INSTALLATION_DATE_PATHS,
    NATIVE_UNIT,
    OPTIONS_KEY,
    UNIQUE_ID_PART,
    _cloud_sensors,
    _CloudSensor,
    _successor,
    _text,
    _unit,
    installation_date_unique_id,
    local_only_unique_id,
)
from .log_helpers import log_failure
from .open_web_api._spec_catalog import WEB_PROFILES, async_load_web_catalog
from .request_gate_store import MAX_FINDINGS, CleanupMarker, gate_store

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

ISSUE_PREFIX: Final = "entities_without_source_"
TRANSLATION_KEY: Final = "entities_without_source"
# The groups of the repair notice (rule 2, rule 7, AENDERUNGEN 0f no. 23).
NO_SOURCE: Final = "no_source"
UNIT_MISMATCH: Final = "unit_mismatch"
ACTIVE_UNTOUCHED: Final = "active_untouched"
# Rule 5: two healthy checks at least this far apart.
CONFIRM_SECONDS: Final = 24 * 3600.0
# The daily check; a little longer than a day, so the second check is never
# a few seconds short of 24 h on the wall clock.
CHECK_INTERVAL: Final = timedelta(hours=24, minutes=5)
# Rule 4: a marker last seen longer ago, or later than now, starts again.
STALE_SECONDS: Final = 7 * 86400.0
FUTURE_SLACK_SECONDS: Final = 300.0
# Registry changes come in bursts: the fingerprint follows once after them.
FINGERPRINT_DELAY: Final = 1.0

# The verdicts of the hand-over 8C-c for one registered entry.
HAND_OVER: Final = "hand_over"
REMOVE: Final = "remove"
KEEP: Final = "keep"
ASIDE: Final = "aside"

_TRACKERS: HassKey[dict[tuple[str, str], PlantCleanup]] = HassKey(
    f"{DOMAIN}.local_only_cleanup"
)
_COUNTS: HassKey[dict[tuple[str, str], dict[str, int]]] = HassKey(
    f"{DOMAIN}.local_only_cleanup_counts"
)
# W-1: the cloud's sensors of the plant by path, kept by entry and gateway
# with the resources they were built from (KL-R2-2 of RV-OA-11b: dropped when
# the entry unloads).
_SUCCESSORS: HassKey[
    dict[
        tuple[str, str],
        tuple[dict[str, object], dict[str, tuple[_CloudSensor, ...]]],
    ]
] = HassKey(f"{DOMAIN}.local_only_successors")


def _forget_successors(
    caches: dict[tuple[str, str], Any], key: tuple[str, str]
) -> None:
    """KL-R2-2 of RV-OA-11b: the entry unloads; its store goes (None: Home
    Assistant runs no job for it)."""
    caches.pop(key, None)


def _kept_findings(findings: Mapping[str, float]) -> tuple[tuple[str, float], ...]:
    """KL-R2-1 of RV-OA-11b: at most MAX_FINDINGS first findings, the oldest
    (by time, then key); a candidate beyond them has no entry and counts as
    new at the next check, so the marker always stays storable."""
    oldest = sorted(findings.items(), key=lambda item: (item[1], item[0]))
    return tuple(sorted(oldest[:MAX_FINDINGS]))


def candidate_key(unique_id: str) -> str:
    """The name of a candidate in the marker: a hash of its unique ID (the
    unique ID names the gateway, the store never does)."""
    return hashlib.sha256(unique_id.encode()).hexdigest()[:16]


def wall_time() -> float:
    """The wall clock of the marker (Home Assistant's, so tests can move it)."""
    return dt_util.utcnow().timestamp()


def issue_id(entry_id: str, target_id: str) -> str:
    """The repair notice of one plant."""
    return f"{ISSUE_PREFIX}{entry_id}_{target_id}"


# ------------------------------------------------------------- rule 1


def entity_in_use(hass: HomeAssistant, entity: er.RegistryEntry) -> bool:
    """Rule 1: the entry is in use and is never removed automatically.

    Enabled, disabled or hidden by the user, customised (``_user_customised``),
    disabled by anything but the integration, or used by an automation or a
    script as far as Home Assistant tells (it tells nothing about
    dashboards).
    """
    from . import _user_customised

    if entity.disabled_by is not er.RegistryEntryDisabler.INTEGRATION:
        return True
    if _user_customised(entity):
        return True
    return _referenced(hass, entity.entity_id)


def active_untouched(hass: HomeAssistant, entity: er.RegistryEntry) -> bool:
    """AENDERUNGEN 0f no. 23: an enabled entry nobody customised (no name,
    icon, area or label, not hidden by the user) that no automation, script,
    scene or group uses (RV-OA-UX3 round 3 W-1; dashboards, templates and
    helpers Home Assistant does not tell)."""
    from . import _user_customised

    if entity.disabled_by is not None or _user_customised(entity):
        return False
    return not (_referenced(hass, entity.entity_id) or _grouped(hass, entity.entity_id))


def _grouped(hass: HomeAssistant, entity_id: str) -> bool:
    """A scene or a group uses the entity (asked only when their component
    runs; the scenes of Home Assistant are read from their loaded platform
    module, so nothing is imported in the event loop; the group helpers from
    their entries on every release; in doubt in use)."""
    components = hass.config.components
    try:
        if entity_id in _group_members(hass):
            return True
        if "scene" in components:
            scenes = sys.modules.get("homeassistant.components.homeassistant.scene")
            if scenes is None or scenes.scenes_with_entity(hass, entity_id):
                return True
        if "group" in components:
            from homeassistant.components.group import groups_with_entity

            if groups_with_entity(hass, entity_id):
                return True
    except Exception:  # in doubt the entity is in use
        return True
    return False


def _group_members(hass: HomeAssistant) -> set[str]:
    """The members of the group helpers made in the user interface (entries
    of the domain group, option "entities"; RV-OA-UX3 round 4 W-1: older
    releases leave them out of groups_with_entity)."""
    return {
        member
        for entry in hass.config_entries.async_entries("group")
        for member in entry.options.get("entities", ())
        if isinstance(member, str)
    }


def _referenced(hass: HomeAssistant, entity_id: str) -> bool:
    """An automation or a script uses the entity (asked only when their
    component runs: then its module is loaded already, so the imports below
    load nothing in the event loop; a module import would make them
    dependencies of the manifest)."""
    components = hass.config.components
    try:
        if "automation" in components:
            from homeassistant.components.automation import automations_with_entity

            if automations_with_entity(hass, entity_id):
                return True
        if "script" in components:
            from homeassistant.components.script import scripts_with_entity

            if scripts_with_entity(hass, entity_id):
                return True
    except Exception:  # in doubt the entity is in use
        return True
    return False


# ------------------------------------------------------------- B-080

CONNECTION_PART: Final = ":connection:"
METRICS_PART: Final = ":request_metrics:"


def orphaned_connection_entity(
    unique_id: str, entry_id: str, connections: Collection[str], legacy: str
) -> bool:
    """B-080 (plan 3.16): whether ``unique_id`` is an entity of an access
    that is gone: one of the namespace ``<entry_id>:connection:<cid>:`` of a
    removed access, or a request count of the entry's first app access
    (namespace of the entry itself, connection ``legacy``) once that is
    removed."""
    prefix = entry_id + CONNECTION_PART
    if unique_id.startswith(prefix):
        connection = unique_id[len(prefix) :].partition(":")[0]
        return bool(connection) and connection not in connections
    return unique_id.startswith(entry_id + METRICS_PART) and legacy not in connections


@callback
def remove_orphaned_connection_entities(
    hass: HomeAssistant, entry_id: str, connections: Collection[str], legacy: str
) -> int:
    """B-080 (plan 3.16): the entities an access owns (its request counts,
    a named exception from the rule of existence) go with it. At a start the
    entries of a removed access are removed, by the one rule of this module:
    never one in use (``entity_in_use``; enabled, changed by the user, used
    by an automation or a script). Returns how many were removed."""
    registry = er.async_get(hass)
    removed = 0
    for entity in er.async_entries_for_config_entry(registry, entry_id):
        if orphaned_connection_entity(
            entity.unique_id, entry_id, connections, legacy
        ) and not entity_in_use(hass, entity):
            registry.async_remove(entity.entity_id)
            removed += 1
    if removed:
        _LOGGER.debug("Removed %d unused entities of removed accesses", removed)
    return removed


# ------------------------------------------------------------- rule 7


def path_successors(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, list[_CloudSensor]]:
    """The cloud's sensors by path (all of them: the setup and the check)."""
    return _cloud_sensors(coordinator)


def successors_of(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> list[_CloudSensor]:
    """The cloud's sensors of one path: those of the whole plant's build
    (``path_successors``, so the verdict while running is that of the setup
    and the check; KL-R2-2 of RV-OA-11b: built from one resource alone, the
    calculated sensors of several resources were missing), kept per entry
    while every resource object stays the same (W-1 of RV-OA-11b):
    ``keeps_local_entity`` asks for each registered entry at every update,
    and building the whole plant each time cost about 100 ms per call at
    1000 resources. A changed resource builds it again, once for all paths."""
    resources = getattr(coordinator, "resources", None) or {}
    if path not in resources:
        return []
    gateway_id = coordinator.gateway.gateway_id
    entry = getattr(coordinator, "config_entry", None)
    caches = coordinator.hass.data.setdefault(_SUCCESSORS, {})
    key = (getattr(entry, "entry_id", None) or "", gateway_id)
    hit = caches.get(key)
    if hit is None and entry is not None:
        # KL-R2-2: one store per entry, dropped when it unloads.
        entry.async_on_unload(partial(_forget_successors, caches, key))
    if hit is None or not _same_resources(hit[0], resources):
        hit = caches[key] = (
            dict(resources),
            {
                found: tuple(items)
                for found, items in path_successors(coordinator).items()
            },
        )
    return list(hit[1].get(path, ()))


def _same_resources(kept: Mapping[str, object], now: Mapping[str, object]) -> bool:
    """Every resource object of the plant is the one the store was built from
    (a change replaces it; nothing added or gone)."""
    return len(kept) == len(now) and all(
        now.get(path) is resource for path, resource in kept.items()
    )


def hand_over_verdict(
    hass: HomeAssistant,
    registry: er.EntityRegistry,
    entity: er.RegistryEntry,
    successors: Mapping[str, list[_CloudSensor]],
    path: str,
) -> tuple[str, str | None]:
    """What the hand-over 8C-c does with this local single entry of a path
    the cloud offers: continue it as the cloud's sensor (``HAND_OVER`` and
    that sensor's unique ID), remove an entry nobody uses (``REMOVE``, as
    before), keep one in use without a unique successor as the entity of
    its reading (``KEEP``, D19) or, when its unit or state class does not
    fit, leave it standing beside the cloud's sensor (``ASIDE``)."""
    successor = _successor(registry, entity, successors, path)
    if successor is not None:
        return HAND_OVER, successor
    if not entity_in_use(hass, entity):
        # BA-3 "as before" only where a cloud sensor shows the reading now
        # (KL-6 of RV-OA-11b): without any (notifications, a structure the
        # app reads but shows as no sensor) the entry stays; its deletion is
        # E16's button. With several, the cloud's split sensors show it (one
        # kept entry would hide them).
        return (REMOVE if successors.get(path) else KEEP), None
    return (ASIDE if _unit_differs(registry, entity, successors, path) else KEEP), None


def _unit_differs(
    registry: er.EntityRegistry,
    entity: er.RegistryEntry,
    successors: Mapping[str, list[_CloudSensor]],
    path: str,
) -> bool:
    """Exactly one cloud sensor, and it cannot continue this entry because
    it is registered already or its native unit or state class differs."""
    candidates = successors.get(path, [])
    if len(candidates) != 1:
        return False  # none or several: no unique successor, nothing to compare
    cloud = candidates[0]
    if registry.async_get_entity_id("sensor", DOMAIN, cloud.unique_id) is not None:
        return True
    stored: Mapping[str, object] = entity.options.get(OPTIONS_KEY) or {}
    statistics = _text((entity.capabilities or {}).get("state_class"))
    if statistics is not None and statistics != cloud.state_class:
        return True
    return NATIVE_UNIT in stored and _unit(_text(stored[NATIVE_UNIT])) != _unit(
        cloud.native_unit
    )


@callback
def verdict_for(
    coordinator: BoschBuderusDataUpdateCoordinator, path: str
) -> str | None:
    """The verdict of 8C-c for the registered local single entry of a path
    without a reviewed definition the cloud offers; None without one."""
    resources = getattr(coordinator, "resources", None) or {}
    if reviewed_definition(path) is not None or path not in resources:
        return None
    hass = coordinator.hass
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, local_only_unique_id(coordinator.gateway.gateway_id, path)
    )
    entity = registry.async_get(entity_id) if entity_id is not None else None
    if entity is None:
        return None
    return hand_over_verdict(
        hass, registry, entity, {path: successors_of(coordinator, path)}, path
    )[0]


# ------------------------------------------------------------- the plant


def single_unique_ids(gateway_id: str) -> tuple[str, frozenset[str]]:
    """The unique-ID prefix of the local single entities of a gateway and
    the further unique IDs of its local-only entities (LO-6): the
    installation date and the six load sensors."""
    return f"{gateway_id}{UNIQUE_ID_PART}", frozenset(
        {
            installation_date_unique_id(gateway_id),
            *(f"{gateway_id}:{key}" for key in load_keys()),
        }
    )


def single_entries(
    registry: er.EntityRegistry, entry_id: str, gateway_id: str
) -> list[er.RegistryEntry]:
    prefix, others = single_unique_ids(gateway_id)
    return [
        item
        for item in er.async_entries_for_config_entry(registry, entry_id)
        if item.domain == "sensor"
        and item.platform == DOMAIN
        and (item.unique_id.startswith(prefix) or item.unique_id in others)
    ]


def fingerprint(entries: Iterable[er.RegistryEntry], bindings: Iterable[str]) -> str:
    """Rule 4: unique ID and ``disabled_by`` of the local single entries and
    the binding IDs of the plant, as a hash."""
    digest = hashlib.sha256()
    for unique_id, disabled in sorted(
        (item.unique_id, str(item.disabled_by or "")) for item in entries
    ):
        digest.update(f"e\0{unique_id}\0{disabled}\n".encode())
    for binding in sorted(bindings):
        digest.update(f"b\0{binding}\n".encode())
    return digest.hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class Candidates:
    """The entries the repair offers, by group (entity IDs)."""

    no_source: tuple[str, ...] = ()
    unit_mismatch: tuple[str, ...] = ()
    # The key of each entry in the marker (entity ID, candidate_key).
    keys: tuple[tuple[str, str], ...] = ()
    # The third group: enabled, but untouched (never ticked).
    active_untouched: tuple[str, ...] = ()

    @property
    def count(self) -> int:
        return (
            len(self.no_source) + len(self.unit_mismatch) + len(self.active_untouched)
        )

    def only(self, entity_ids: Iterable[str]) -> Candidates:
        """The entries among ``entity_ids``."""
        allowed = set(entity_ids)
        return Candidates(
            tuple(item for item in self.no_source if item in allowed),
            tuple(item for item in self.unit_mismatch if item in allowed),
            tuple(item for item in self.keys if item[0] in allowed),
            tuple(item for item in self.active_untouched if item in allowed),
        )

    def confirmed(self, marker: CleanupMarker | None, now: float) -> Candidates:
        """Rule 5 per entry (W-2 of RV-OA-11b): the entries whose own first
        finding in the marker is at least 24 h old."""
        if marker is None:
            return Candidates()
        first = dict(marker.findings)
        return self.only(
            entity_id
            for entity_id, key in self.keys
            if key in first and now - first[key] >= CONFIRM_SECONDS
        )


@dataclass(slots=True)
class _Plant:
    """What a check needs to know of the plant's configuration."""

    bindings: tuple[str, ...]
    kinds: tuple[str | None, ...]


def _snapshot(coordinator: BoschBuderusDataUpdateCoordinator) -> Any:
    connections = getattr(runtime_of(coordinator.config_entry), "connections", None)
    return getattr(connections, "snapshot", None)


def _plant(
    coordinator: BoschBuderusDataUpdateCoordinator, target_id: str
) -> _Plant | None:
    """The bindings of the running plant and their kinds; None without a
    snapshot."""
    return _plant_of(_snapshot(coordinator), target_id)


def _stored_plant(entry: ConfigEntry[Any], target_id: str) -> _Plant | None:
    """The bindings of the plant as the entry stores them (what the next
    start loads); None when the entry cannot be read."""
    try:
        snapshot = load_configuration(
            entry.entry_id,
            entry.data,
            entry.options,
            version=entry.version,
            minor_version=entry.minor_version,
        )
    except Exception:  # unreadable: the running snapshot decides
        return None
    return _plant_of(snapshot, target_id)


def _plant_of(snapshot: Any, target_id: str) -> _Plant | None:
    bindings = getattr(snapshot, "bindings", None)
    connections = getattr(snapshot, "connections", None)
    if not isinstance(bindings, Mapping) or not isinstance(connections, Mapping):
        return None
    ids: list[str] = []
    kinds: list[str | None] = []
    for binding_id, binding in sorted(bindings.items()):
        if getattr(binding, "target_id", None) != target_id:
            continue
        ids.append(binding_id)
        connection = connections.get(getattr(binding, "connection_id", None))
        kind = getattr(connection, "kind", None)
        kinds.append(kind if isinstance(kind, str) else None)
    return _Plant(tuple(ids), tuple(kinds))


def healthy(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """Rule 4: snapshot and inventory loaded, no pending sign-in, no pause."""
    entry = coordinator.config_entry
    if entry is None or getattr(entry, "version", None) != 4:
        return False
    connections = getattr(runtime_of(entry), "connections", None)
    if getattr(connections, "snapshot", None) is None:
        return False
    if tuple(getattr(connections, "pending_reauthentication", ()) or ()):
        return False
    if any(entry.async_get_active_flows(coordinator.hass, {SOURCE_REAUTH})):
        return False
    if getattr(coordinator, "read_only_view", False) is True:
        # A view from local readings alone has no cloud inventory, and such a
        # view never removes anything (KL-1 of RV-OA-11b).
        return False
    if coordinator.last_update_success is not True:
        return False
    if float(getattr(coordinator, "_cloud_backoff_until", 0.0) or 0.0) > monotonic():
        return False
    return bool(coordinator.resources)


def _delivers(
    kind: str | None, paths: Iterable[str], catalogs: tuple[Any, ...] | None
) -> bool:
    """Rule 3: whether a binding of this kind can deliver one of the paths
    (an empty set of paths: a figure of the local access alone)."""
    access = access_type(kind) if kind is not None else None
    if access is None:
        return True  # a kind this version does not know counts always
    if access.role_in_plant != "cloud":
        return True  # a local access delivers every local reading
    wanted = tuple(paths)
    if access.local_handover is True:
        # The app cloud delivers every known path but the static table of
        # local single entities (local_only_under is empty for it).
        return any(not app_local_only(path) for path in wanted)
    if access.local_handover is False:
        # A cloud with its own positive list (the Open Web API).
        if catalogs is None:
            return True  # its positive list is not known: it counts
        return any(
            path in catalog.read_paths for catalog in catalogs for path in wanted
        )
    return True


def _paths_of(unique_id: str, gateway_id: str) -> tuple[str, ...]:
    prefix, _ = single_unique_ids(gateway_id)
    if unique_id.startswith(prefix):
        return ("/" + unique_id.removeprefix(prefix).replace(":", "/"),)
    if unique_id == installation_date_unique_id(gateway_id):
        return tuple(sorted(INSTALLATION_DATE_PATHS))
    return ()  # a load sensor: only a local access has it


def _own_list(kind: str | None) -> bool:
    access = access_type(kind) if kind is not None else None
    return (
        access is not None
        and access.role_in_plant == "cloud"
        and access.local_handover is False
    )


def candidates(
    coordinator: BoschBuderusDataUpdateCoordinator,
    plant: _Plant,
    catalogs: tuple[Any, ...] | None,
) -> Candidates:
    """The entries of the groups of the repair, right now."""
    entry = coordinator.config_entry
    if entry is None:
        return Candidates()
    hass = coordinator.hass
    registry = er.async_get(hass)
    gateway_id = coordinator.gateway.gateway_id
    prefix, _ = single_unique_ids(gateway_id)
    moves = moves_entries(coordinator)
    no_source: list[str] = []
    aside: list[str] = []
    active: list[str] = []
    keys: list[tuple[str, str]] = []
    successors: dict[str, list[_CloudSensor]] | None = None
    for entity in single_entries(registry, entry.entry_id, gateway_id):
        paths = _paths_of(entity.unique_id, gateway_id)
        if (
            entity.unique_id.startswith(prefix)
            and moves
            and paths[0] in coordinator.resources
            and reviewed_definition(paths[0]) is None
        ):
            # 8C-c decides: handed over, removed unused, kept, or beside the
            # cloud's sensor (the group of rule 7).
            if successors is None:
                successors = path_successors(coordinator)
            verdict, _ = hand_over_verdict(hass, registry, entity, successors, paths[0])
            if verdict == ASIDE:
                aside.append(entity.entity_id)
                keys.append((entity.entity_id, candidate_key(entity.unique_id)))
            continue
        in_use = entity_in_use(hass, entity)
        if in_use and not active_untouched(hass, entity):
            continue
        if any(_delivers(kind, paths, catalogs) for kind in plant.kinds):
            continue
        (active if in_use else no_source).append(entity.entity_id)
        keys.append((entity.entity_id, candidate_key(entity.unique_id)))
    return Candidates(
        tuple(sorted(no_source)),
        tuple(sorted(aside)),
        tuple(sorted(keys)),
        tuple(sorted(active)),
    )


async def _async_catalogs(hass: HomeAssistant, plant: _Plant) -> tuple[Any, ...] | None:
    """The pinned positive lists, when a binding of a cloud that feeds local
    single entities itself exists (LO-2; the Open Web API)."""
    if not any(_own_list(kind) for kind in plant.kinds):
        return ()
    try:
        return tuple(
            [await async_load_web_catalog(hass, profile) for profile in WEB_PROFILES]
        )
    except Exception:  # unknown: the binding counts as a source
        return None


# ------------------------------------------------------------- one plant


@dataclass(slots=True)
class PlantCleanup:
    """The checks of one plant while its cloud view runs."""

    coordinator: BoschBuderusDataUpdateCoordinator
    entry_id: str
    target_id: str
    started: bool = False
    unsubscribe: list[CALLBACK_TYPE] = field(default_factory=list)
    _refresh: CALLBACK_TYPE | None = None
    _retry: CALLBACK_TYPE | None = None
    _offered: int = -1

    @property
    def hass(self) -> HomeAssistant:
        return self.coordinator.hass

    def _counts(self) -> dict[str, int]:
        return self.hass.data.setdefault(_COUNTS, {}).setdefault(
            (self.entry_id, self.target_id),
            {
                "checks": 0,
                "restarted": 0,
                "no_source": 0,
                "unit_mismatch": 0,
                "active_untouched": 0,
                "offered": 0,
                "removed": 0,
            },
        )

    def current_fingerprint(self) -> str | None:
        """Rule 4: the fingerprint of the registry and of the plant's
        bindings as the entry stores them, so an access the integration
        added or removed while running keeps the count."""
        entry = self.coordinator.config_entry
        plant = (
            _stored_plant(entry, self.target_id) if entry is not None else None
        ) or _plant(self.coordinator, self.target_id)
        if plant is None:
            return None
        registry = er.async_get(self.hass)
        return fingerprint(
            single_entries(
                registry, self.entry_id, self.coordinator.gateway.gateway_id
            ),
            plant.bindings,
        )

    async def async_check(self, before: str | None) -> bool:
        """One check (rule 4, 5); False when the plant is not healthy now.

        ``before``: the fingerprint to compare with the marker (the registry
        as the start found it, before the integration's own changes), None
        at the daily check (live changes updated the marker already).
        """
        coordinator = self.coordinator
        store = gate_store(self.hass)
        await store.async_initialize()
        if not healthy(coordinator):
            return False
        plant = _plant(coordinator, self.target_id)
        if plant is None:
            return False
        catalogs = await _async_catalogs(self.hass, plant)
        found = candidates(coordinator, plant, catalogs)
        counts = self._counts()
        counts["checks"] += 1
        counts["no_source"] = len(found.no_source)
        counts["unit_mismatch"] = len(found.unit_mismatch)
        counts["active_untouched"] = len(found.active_untouched)
        marker = store.cleanup_marker(self.entry_id, self.target_id)
        now = wall_time()
        if not found.count:
            # D14: no candidate, no marker (and no file without content).
            if marker is not None:
                store.set_cleanup_marker(self.entry_id, self.target_id, None)
            self._close_issue()
            return True
        version = integration_version(self.hass)
        current = self.current_fingerprint() or ""
        found_keys = [key for _, key in found.keys]
        # KL-3 of RV-OA-11b: the wall clock decides; a clock set forward by
        # one to seven days and a restart can offer earlier than 24 h of real
        # time. Nothing is removed without the button.
        if (
            marker is None
            or marker.integration_version != version
            or not now - STALE_SECONDS <= marker.last_seen <= now + FUTURE_SLACK_SECONDS
            or (before is not None and marker.fingerprint != before)
            or marker.first_finding is None
        ):
            # Rule 4: a first finding, an update, a return of an older
            # version or a restored backup: the count starts again.
            if marker is not None:
                counts["restarted"] += 1
            store.set_cleanup_marker(
                self.entry_id,
                self.target_id,
                CleanupMarker(
                    version,
                    now,
                    current,
                    now,
                    _kept_findings({key: now for key in found_keys}),
                ),
            )
            self._close_issue()
            return True
        # Rule 5 per entry (W-2): a candidate keeps its own first finding; a
        # new one starts its own count, one that is gone leaves the marker.
        known = dict(marker.findings)
        kept = _kept_findings({key: known.get(key, now) for key in found_keys})
        updated = CleanupMarker(
            version,
            now,
            current,
            min(when for _, when in kept),
            kept,
        )
        store.set_cleanup_marker(self.entry_id, self.target_id, updated)
        offered = found.confirmed(updated, now)
        if offered.count:
            self._open_issue(offered)
        else:
            self._close_issue()
        return True

    @callback
    def _open_issue(self, found: Candidates) -> None:
        self._counts()["offered"] = found.count
        if found.count != self._offered:
            self._offered = found.count
            _LOGGER.info(
                "%d entities without a possible source can be removed in the "
                "repair notice (%d of them beside a cloud sensor with another "
                "unit, %d enabled but untouched)",
                found.count,
                len(found.unit_mismatch),
                len(found.active_untouched),
            )
        try:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id(self.entry_id, self.target_id),
                is_fixable=True,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                data={"entry_id": self.entry_id, "target_id": self.target_id},
                translation_key=TRANSLATION_KEY,
                translation_placeholders={"count": str(found.count)},
            )
        except Exception as err:  # a notice never stops the integration
            log_failure(
                _LOGGER,
                logging.WARNING,
                "The notice about entities without a source could not be created",
                error=err,
            )

    @callback
    def _close_issue(self) -> None:
        self._counts()["offered"] = 0
        self._offered = 0
        ir.async_delete_issue(
            self.hass, DOMAIN, issue_id(self.entry_id, self.target_id)
        )

    # ------------------------------------------------ while it runs
    @callback
    def follow(self) -> None:
        """After the start check: the daily check, the fingerprint after
        registry changes and the marker when Home Assistant stops."""
        if self.started:
            return
        self.started = True
        hass = self.hass
        self.unsubscribe.append(
            async_track_time_interval(
                hass,
                self._daily,
                CHECK_INTERVAL,
                name="local entities without source",
                cancel_on_shutdown=True,
            )
        )
        self.unsubscribe.append(
            hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed
            )
        )
        self.unsubscribe.append(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, self._stopping)
        )
        self.unsubscribe.append(
            async_dispatcher_connect(
                hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._entry_changed
            )
        )

    @callback
    def _daily(self, _now: object = None) -> None:
        self.hass.async_create_task(
            self._async_guarded(None),
            "local entities without source",
            eager_start=True,
        )

    async def _async_guarded(self, before: str | None) -> bool:
        try:
            return await self.async_check(before)
        except Exception as err:  # a check never stops the integration
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Entities without a source could not be checked",
                error=err,
            )
            return True

    @callback
    def _registry_changed(
        self, _event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        if self._refresh is not None:
            return
        if gate_store(self.hass).cleanup_marker(self.entry_id, self.target_id) is None:
            return  # no candidate, no marker: nothing to follow
        self._refresh = async_call_later(
            self.hass,
            FINGERPRINT_DELAY,
            HassJob(self._refresh_marker, cancel_on_shutdown=True),
        )

    @callback
    def _entry_changed(
        self, change: ConfigEntryChange, entry: ConfigEntry[Any]
    ) -> None:
        """Rule 4: the integration's own change of the configuration (an
        access added or removed in its dialogs) keeps the count."""
        if change is ConfigEntryChange.UPDATED and entry.entry_id == self.entry_id:
            self.write_marker()

    @callback
    def _refresh_marker(self, _now: object = None) -> None:
        """Rule 4: registry changes while this version runs keep the count."""
        self._refresh = None
        self.write_marker()

    @callback
    def write_marker(self) -> None:
        store = gate_store(self.hass)
        marker = store.cleanup_marker(self.entry_id, self.target_id)
        if marker is None:
            return
        current = self.current_fingerprint()
        if current is None:
            return
        store.set_cleanup_marker(
            self.entry_id,
            self.target_id,
            CleanupMarker(
                marker.integration_version,
                max(marker.last_seen, wall_time()),
                current,
                marker.first_finding,
                marker.findings,
            ),
        )

    @callback
    def _stopping(self, _event: Event) -> None:
        self.write_marker()

    @callback
    def retry_when_healthy(self, before: str | None) -> None:
        """The start found the plant not healthy: the first update that finds
        it healthy checks once (with the fingerprint of the start)."""
        if _stopped(self.coordinator):
            return

        @callback
        def updated() -> None:
            if self._retry is None:
                return
            if _stopped(self.coordinator):
                # B04: its source stopped it; the listener would keep it.
                self._retry()
                self._retry = None
                return
            if not healthy(self.coordinator):
                return
            self._retry()
            self._retry = None
            self.hass.async_create_task(
                self._async_start(before), "local entities without source"
            )

        self._retry = self.coordinator.async_add_listener(updated)

    async def _async_start(self, before: str | None) -> None:
        if await self._async_guarded(before):
            self.follow()
        else:
            self.retry_when_healthy(before)

    @callback
    def close(self) -> None:
        for unsubscribe in self.unsubscribe:
            unsubscribe()
        self.unsubscribe.clear()
        refresh = self._refresh
        for pending in (self._refresh, self._retry):
            if pending is not None:
                pending()
        self._refresh = self._retry = None
        self.started = False
        if refresh is not None:
            # KL-2 of RV-OA-11b: a registry change right before a reload or
            # an unload keeps the count.
            self.write_marker()


def integration_version(hass: HomeAssistant) -> str:
    try:
        from homeassistant.loader import async_get_loaded_integration

        return str(async_get_loaded_integration(hass, DOMAIN).version or "unknown")
    except Exception:
        return "unknown"


def _stopped(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """B04: a coordinator its managed source shut down (a discarded attempt,
    a view kept for local readings) is not checked: no cloud view runs on
    it, and a listener of the check would keep it in memory until the entry
    unloads. Home Assistant has no public flag for it: its own attribute,
    read typed, so a type check notices when Home Assistant renames it."""
    return coordinator._shutdown_requested is True


def _target_id(coordinator: BoschBuderusDataUpdateCoordinator) -> str | None:
    model = getattr(coordinator, "plant_model", None)
    target = getattr(getattr(model, "key", None), "target_id", None)
    return target if isinstance(target, str) and target else None


@dataclass(frozen=True, slots=True)
class StartCheck:
    """A start check begun before the integration's own registry changes."""

    cleanup: PlantCleanup
    before: str | None


@callback
def begin_check(coordinator: BoschBuderusDataUpdateCoordinator) -> StartCheck | None:
    """At setup, before the hand-over and heal change the registry: note the
    fingerprint the start finds (rule 4). None for an entry or a view the
    check does not cover."""
    entry = getattr(coordinator, "config_entry", None)
    target = _target_id(coordinator)
    if entry is None or getattr(entry, "version", None) != 4 or target is None:
        return None
    if _stopped(coordinator):
        return None
    hass = coordinator.hass
    trackers = hass.data.setdefault(_TRACKERS, {})
    key = (entry.entry_id, target)
    if (previous := trackers.get(key)) is not None:
        previous.close()
    cleanup = trackers[key] = PlantCleanup(coordinator, entry.entry_id, target)

    @callback
    def unload() -> None:
        cleanup.close()
        if trackers.get(key) is cleanup:
            del trackers[key]

    entry.async_on_unload(unload)
    return StartCheck(cleanup, cleanup.current_fingerprint())


@callback
def finish_check(check: StartCheck | None) -> None:
    """After the start's own registry changes: check once healthy, then
    follow the plant while it runs."""
    if check is None:
        return
    cleanup = check.cleanup
    cleanup.hass.async_create_task(
        cleanup._async_start(check.before),
        "local entities without source",
        eager_start=True,
    )


# ------------------------------------------------------------- the button


def tracker(hass: HomeAssistant, entry_id: str, target_id: str) -> PlantCleanup | None:
    return hass.data.get(_TRACKERS, {}).get((entry_id, target_id))


async def async_candidates(
    hass: HomeAssistant, entry_id: str, target_id: str
) -> Candidates | None:
    """The candidates right now, confirmed or not (checked again); None when
    the plant does not run or is not healthy."""
    cleanup = tracker(hass, entry_id, target_id)
    if cleanup is None or not healthy(cleanup.coordinator):
        return None
    plant = _plant(cleanup.coordinator, target_id)
    if plant is None:
        return None
    return candidates(cleanup.coordinator, plant, await _async_catalogs(hass, plant))


async def async_offered(
    hass: HomeAssistant, entry_id: str, target_id: str
) -> Candidates | None:
    """The entries the repair offers right now: the candidates whose own
    first finding is at least 24 h old (rule 5 per entry)."""
    found = await async_candidates(hass, entry_id, target_id)
    if found is None:
        return None
    marker = gate_store(hass).cleanup_marker(entry_id, target_id)
    return found.confirmed(marker, wall_time())


async def async_remove_selected(
    hass: HomeAssistant, entry_id: str, target_id: str, selected: Iterable[str]
) -> int:
    """Remove the selected entries that are still offered (rule 6); the
    count of removed entries. Afterwards the notice follows what is left."""
    cleanup = tracker(hass, entry_id, target_id)
    offered = await async_offered(hass, entry_id, target_id)
    if cleanup is None or offered is None:
        return 0
    allowed = {*offered.no_source, *offered.unit_mismatch, *offered.active_untouched}
    registry = er.async_get(hass)
    removed = 0
    for entity_id in sorted(set(selected) & allowed):
        if registry.async_get(entity_id) is None:
            continue
        registry.async_remove(entity_id)
        removed += 1
    if removed:
        cleanup._counts()["removed"] += removed
        _LOGGER.info("%d entities without a source were removed", removed)
        cleanup.write_marker()
    left = await async_offered(hass, entry_id, target_id)
    if left is None or not left.count:
        cleanup._close_issue()
        rest = await async_candidates(hass, entry_id, target_id)
        if rest is not None and not rest.count:
            gate_store(hass).set_cleanup_marker(entry_id, target_id, None)
    else:
        cleanup._open_issue(left)
    return removed


def diagnostics(coordinator: BoschBuderusDataUpdateCoordinator) -> dict[str, int]:
    """The checks of E16 since Home Assistant started: counts only."""
    entry = getattr(coordinator, "config_entry", None)
    target = _target_id(coordinator)
    counts = (
        coordinator.hass.data.get(_COUNTS, {}).get((entry.entry_id, target), {})
        if entry is not None and target is not None
        else {}
    )
    return {
        name: int(counts.get(name, 0))
        for name in (
            "checks",
            "restarted",
            "no_source",
            "unit_mismatch",
            "active_untouched",
            "offered",
            "removed",
        )
    }
