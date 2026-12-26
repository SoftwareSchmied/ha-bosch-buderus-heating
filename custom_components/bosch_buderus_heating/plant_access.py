"""Which bindings serve a plant and how it is shown (Plan 3.4).

``plant_access(snapshot, options)`` is a pure function of the stored
configuration: per target, at most one active cloud binding and at most one
local binding, the stored bindings that rest (never started), whether two
clouds compete, how the cloud reaches the plant now and how the plant is
shown. ``ConnectionRuntime`` evaluates it in its generation fence and starts
no resting binding; every other answer to "how is this plant reached" is
derived from the result.

No Home Assistant import here (rule R-15): the module runs without Home
Assistant, like the registry it asks.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Final, Literal

from .access_types import access_type, adapter_type, is_heating_cloud
from .configuration import ConfigurationSnapshot, StoredBinding, StoredTarget
from .storage_compat import BINDING_ROLE, released_kind

type CloudState = Literal["on", "off"]
type ViewMode = Literal["cloud", "local_plant", "icom_tree", "none"]
type RestReason = Literal["unknown_role", "conflict"]
type AccessReason = Literal["two_cloud_accesses", "unknown_role"]

# The role of a binding; a missing role is this one (Plan 3.1).
PRIMARY_ROLE: Final = "primary"
# The role of a backup access's binding (OA-RES); not yet in KNOWN_ROLES,
# so until OA-RES such a binding rests.
RESERVE_ROLE: Final = "reserve"


@dataclass(frozen=True, slots=True)
class BindingRole:
    """A role of a binding this version knows (Plan 3.1)."""

    # Whether a binding of this role may be the active cloud of its plant.
    serves: bool


# The roles this version knows, as data (RESERVE.md 13: the backup access
# adds "reserve"). A binding of any other role is kept as stored and rests
# with a note (unknown_access.py).
KNOWN_ROLES: Final[Mapping[str, BindingRole]] = MappingProxyType(
    {PRIMARY_ROLE: BindingRole(serves=True)}
)
# Why a plant is not served as stored (the repair and diagnostic codes).
TWO_CLOUDS: Final = "two_cloud_accesses"
UNKNOWN_ROLE: Final = "unknown_role"
# The view modes of a plant shown from its local readings alone.
SHOWN_ALONE: Final = frozenset({"local_plant", "icom_tree"})
# The option of a target set when its cloud access was removed (R1, P49b).
_REMOVED_CLOUD_MARK: Final = "local_plant"
# Sorts a kind without a rank after every ranked one.
_UNRANKED: Final = 1 << 30


@dataclass(frozen=True, slots=True)
class RestingBinding:
    """A stored binding that does not start and sends no request (INV-32)."""

    binding_id: str
    reason: RestReason


@dataclass(frozen=True, slots=True)
class PlantAccess:
    """How one plant is reached now (Plan 3.4).

    ``active_cloud``: the one cloud binding that serves the plant (binding and
    access switched on, primary role); ``local``: the local binding that
    shows; ``dormant``: stored bindings that rest; ``conflict``: two cloud
    bindings would serve the plant, the one of the kind with the smaller
    seniority does; ``cloud_state``: "on", "off" (each selected cloud binding
    belongs to a switched-off access) or None (no selected cloud binding);
    ``view_mode``: how the plant is shown; ``keep_descriptions``: the gateways
    whose stored descriptions stay; ``reason``: why the plant is not served
    as stored, or None.

    A binding of an unknown role rests, a local one too (INV-32), a cloud
    binding also when its access is switched off; it then gives no cloud
    state ("off" only for a primary binding).
    ``dormant`` here means "stored, never started" (Plan 3.4); the "dormant
    view" of ``ConnectionRuntime`` (P49, a switched-off access shown without
    requests) is another thing.
    """

    active_cloud: str | None = None
    local: str | None = None
    dormant: tuple[RestingBinding, ...] = ()
    conflict: bool = False
    cloud_state: CloudState | None = None
    view_mode: ViewMode = "none"
    keep_descriptions: frozenset[str] = frozenset()
    reason: AccessReason | None = None


NO_ACCESS: Final = PlantAccess()


# Plan 3.13 and 4.2: the state of a binding at gateway errors, independent of
# the phase of its access; owner ``ConnectionRuntime``, never stored. An
# error of one gateway changes only its own binding (INV-35). These facet types
# live here, without Home Assistant, for the request gate and the health of a
# plant (R-15).
type BindingState = Literal[
    "ok", "gateway_offline", "gateway_unsupported", "not_listed", "access_denied"
]
BINDING_STATES: Final[tuple[BindingState, ...]] = (
    "ok",
    "gateway_offline",
    "gateway_unsupported",
    "not_listed",
    "access_denied",
)
# Plan 3.7 and 3.12: the level of the request budget of an access and what
# its key may do. An access keeps them itself (the Open Web API); no access of
# this version has them.
type QuotaLevel = Literal["normal", "low", "critical", "exhausted"]
QUOTA_LEVELS: Final[tuple[QuotaLevel, ...]] = ("normal", "low", "critical", "exhausted")
type Permission = Literal["unknown", "read_only", "read_write"]
PERMISSIONS: Final[tuple[Permission, ...]] = ("unknown", "read_only", "read_write")


def _no_facts() -> Mapping[str, Any]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class PlantHealth:
    """Runtime facts that will decide how a plant is reached (hook R9 for the
    backup access, RESERVE.md 5.2 and 6.1): per access its phase, per binding
    its state, per access the seconds left of an account pause.

    Empty today: ``plant_access`` works from the stored configuration alone
    (health only from static facts). The runtime keeps the generation of the
    health it passed in the key of its cache of plant accesses.
    """

    phases: Mapping[str, str] = field(default_factory=_no_facts)
    binding_states: Mapping[str, BindingState] = field(default_factory=_no_facts)
    pauses: Mapping[str, float] = field(default_factory=_no_facts)


NO_HEALTH: Final = PlantHealth()


def plant_gateway(kind: str, target: Mapping[str, Any]) -> str | None:
    """The gateway ID of a plant: its cloud identity, or for a plant set up
    locally (P49b step 7) its local one, the same string the cloud uses."""
    identities = target.get("identities")
    values = {
        item.get("namespace"): item.get("value")
        for item in (identities if isinstance(identities, list) else ())
        if isinstance(item, dict)
    }
    gateway = values.get("pointt_gateway")
    if gateway is None and kind == "local_installation":
        gateway = values.get("local_system_gateway")
    return gateway if isinstance(gateway, str) else None


def binding_role(setting: Mapping[str, Any]) -> BindingRole | None:
    """The role of a binding from its options (a missing role is primary);
    None for a role this version does not know (written by a later one)."""
    role = setting.get(BINDING_ROLE, PRIMARY_ROLE)
    return KNOWN_ROLES.get(role) if isinstance(role, str) else None


def _section(options: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = options.get(key)
    return value if isinstance(value, Mapping) else {}


def plant_access(
    snapshot: ConfigurationSnapshot,
    options: Mapping[str, Any] | None = None,
    *,
    icom_tree: bool = True,
    health: PlantHealth = NO_HEALTH,
) -> Mapping[str, PlantAccess]:
    """Per target of ``snapshot``, how it is reached now.

    ``options``: the snapshot's decoded options when the caller has them;
    ``icom_tree``: whether a plant with an iCom access and no cloud is read in
    full from its gateway (the switch ``icom_source.LOCAL_PLANT_TREE``);
    ``health``: the runtime facts of the plants (``PlantHealth``), read by no
    rule today (hook R9). Never stores anything; the same input always gives
    the same answer.
    """
    del health  # hook R9: the backup access reads it (RESERVE.md 5.2)
    options = snapshot.to_options() if options is None else options
    linked: dict[str, list[tuple[str, StoredBinding]]] = {
        target_id: [] for target_id in snapshot.targets
    }
    for key, binding in snapshot.bindings.items():
        linked.setdefault(binding.target_id, []).append((key, binding))
    return MappingProxyType(
        {
            target_id: _plant(
                snapshot, options, target_id, target, linked[target_id], icom_tree
            )
            for target_id, target in snapshot.targets.items()
        }
    )


def cloud_state(
    snapshot: ConfigurationSnapshot,
    target_id: str,
    options: Mapping[str, Any] | None = None,
) -> CloudState | None:
    """X152: how the cloud reaches one system now (see ``PlantAccess``)."""
    return plant_access(snapshot, options).get(target_id, NO_ACCESS).cloud_state


def resting_bindings(accesses: Mapping[str, PlantAccess]) -> frozenset[str]:
    """The bindings no plant starts (Plan 3.4, start rule)."""
    return frozenset(
        item.binding_id for access in accesses.values() for item in access.dormant
    )


def _plant(
    snapshot: ConfigurationSnapshot,
    options: Mapping[str, Any],
    target_id: str,
    target: StoredTarget,
    bindings: list[tuple[str, StoredBinding]],
    icom_tree: bool,
) -> PlantAccess:
    connection_settings = _section(options, "connections")
    binding_settings = _section(options, "bindings")
    # Cloud bindings that would serve the plant: (rank, order, key, heating).
    candidates: list[tuple[int, int, str, bool]] = []
    dormant: list[RestingBinding] = []
    keep: set[str] = set()
    heating_binding = switched_off = icom = False
    local: str | None = None
    for order, (key, binding) in enumerate(bindings):
        found = adapter_type(binding.adapter)
        access = None if found is None else access_type(found[0])
        if found is None or access is None:
            continue  # an adapter of a later version: not judged here
        connection = snapshot.connections[binding.connection_id]
        setting = _section(binding_settings, key)
        connection_setting = _section(connection_settings, binding.connection_id)
        enabled = setting.get("enabled") is True
        if access.role_in_plant == "local":
            # P16b.1: an iCom access of the plant, switched on or off.
            icom = icom or connection.icom
            local_role = binding_role(setting)
            if local_role is None:
                # INV-32: a role of a later version never serves, also not
                # a local binding; it rests with a note (unknown_access.py).
                dormant.append(RestingBinding(key, "unknown_role"))
                continue
            if (
                local_role.serves
                and local is None
                and enabled
                # A switched-off access stops its requests; one of a later
                # version is kept unused (X119).
                and connection_setting.get("enabled") is not False
                and connection.unknown_access is None
            ):
                local = key
            continue
        # The cloud of a heating plant (not one of additional devices).
        heating = is_heating_cloud(binding.adapter)
        # A binding of the app cloud, switched on or off, keeps a plant from
        # being shown alone, as in the released versions (INV-20); one of
        # another cloud only while it would serve the plant. RELEASED_KINDS
        # (storage_compat) stays when the rules of the way back are removed
        # (plan 9.4): it is this view's criterion, not only a projection rule.
        heating_binding = heating_binding or (heating and released_kind(found[0]))
        if not enabled:
            continue
        if heating:
            # 1A (P49b): the descriptions of every selected system stay.
            locator = binding.to_data().get("locator")
            value = locator.get("value") if isinstance(locator, dict) else None
            if isinstance(value, str):
                keep.add(value)
        role = binding_role(setting)
        if role is None:
            dormant.append(RestingBinding(key, "unknown_role"))
        elif not role.serves:
            continue  # a known role that never serves (the backup access)
        elif connection_setting.get("enabled"):
            rank = _UNRANKED if access.seniority is None else access.seniority
            candidates.append((rank, order, key, heating))
        elif heating:
            switched_off = True
    candidates.sort()
    active = candidates[0] if candidates else None
    heating_binding = heating_binding or any(item[3] for item in candidates)
    dormant.extend(RestingBinding(item[2], "conflict") for item in candidates[1:])
    state: CloudState | None = (
        "on" if active is not None and active[3] else "off" if switched_off else None
    )
    gateway = plant_gateway(target.kind, target.to_data())
    # R1 (P49b): the cloud access was removed (the mark stays until a cloud
    # access is added again).
    removed = (
        _section(_section(options, "targets"), target_id).get(_REMOVED_CLOUD_MARK)
        is True
        and not heating_binding
    )
    tree = icom_tree and icom and local is not None
    view: ViewMode
    if (
        gateway is not None
        and local is not None
        and (removed or (state == "off" and tree))
    ):
        # Shown from its local readings alone; an iCom system is read in full,
        # also while its cloud access is switched off (X152).
        view = "icom_tree" if tree else "local_plant"
    elif active is not None or state is not None:
        view = "cloud"
    else:
        view = "none"
    if removed and gateway is not None:
        keep.add(gateway)  # 6B-a: kept for the system shown alone
    conflict = len(candidates) > 1
    return PlantAccess(
        active_cloud=None if active is None else active[2],
        local=local,
        dormant=tuple(dormant),
        conflict=conflict,
        cloud_state=state,
        view_mode=view,
        keep_descriptions=frozenset(keep),
        reason=TWO_CLOUDS
        if conflict
        else UNKNOWN_ROLE
        if any(item.reason == "unknown_role" for item in dormant)
        else None,
    )
