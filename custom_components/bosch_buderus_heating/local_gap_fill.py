"""Readings only the local access has, under a cloud (AENDERUNGEN 0f no. 26).

The local access and a cloud stand in for each other (plan 3.9). A reading
the local access reads that the active cloud of the plant (the app or the
Open Web API) does not deliver is shown by the cloud's view with the local
value: its entity gets the cloud's form and unique ID, as the local plant
view gives it (``local_plant_view``), so its history continues, and it
names the local access as its source. It is never asked from the cloud.

Once the cloud delivers the path itself, the rule of paired readings
applies again (the local value first while it is valid, the cloud as its
substitute); the entity stays the same. Without a current local reading
the entity is unavailable. Like the readings the cloud refuses on an iCom
gateway (P69, ``icom_supplements``), the values are shown independently of
the option "local values": the cloud has none of them.

Only paired readings that are no counters take part (the counter rule needs
the cloud's count as its baseline). The cloud's paths must be known: before
its first discovery (or its stored inventory) nothing fills a gap.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import TYPE_CHECKING, Any

from .coordinator import Freshness, ResourceSnapshot, SnapshotSource
from .local_plant_view import cloud_form, from_template, template_compatible
from .observations import pair_for_path
from .resource_catalog import cloud_named_reading, is_refused_container_leaf

if TYPE_CHECKING:
    from .local_api.models import LocalObservation
    from .pointt.models import Resource

# Per path: the local reading last turned into a snapshot, and the snapshot.
type GapMemo = dict[str, tuple[object, ResourceSnapshot | None]]


def fills_gap(path: str) -> bool:
    """A paired reading that is no counter and gets the cloud's entity in the
    local plant view (not a reading the local single entities keep)."""
    pair = pair_for_path(path)
    return (
        pair is not None
        and not pair.counter
        and not is_refused_container_leaf(path)
        and cloud_named_reading(path) is None
    )


def lost_gap_source(coordinator: Any, path: str | None) -> bool:
    """ON-2-T5 (plan 3.16): whether the cloud entity of ``path`` in the view
    of ``coordinator`` showed a reading only the local access has
    (``showed_local_gap``) and no source of the plant delivers it any more:
    no local access of the plant is configured and the cloud does not
    deliver the path. Such an entity is without a source at once, as the
    stand-in a reload or new start builds for its registry entry (rule of
    existence; a local single entity alike, ``LocalOnlySensor.sourceless``).
    An entity this view never filled from the local access keeps its rule
    (Nr. 31: lost, unavailable)."""
    selection = getattr(coordinator, "local_selection", None)
    showed = getattr(coordinator, "showed_local_gap", None)
    if (
        path is None
        or selection is None
        or not callable(showed)
        or selection.has_configured_local_access
    ):
        return False
    return (
        showed(path) is True
        and path not in coordinator.resources
        and path not in (coordinator.data or {})
    )


def gap_snapshots(coordinator: Any, memo: GapMemo) -> dict[str, ResourceSnapshot]:
    """The current local readings of paths the cloud of ``coordinator`` does
    not deliver, as snapshots of their cloud entities (source local)."""
    selection = getattr(coordinator, "local_selection", None)
    resources = getattr(coordinator, "resources", None)
    if (
        selection is None
        or getattr(coordinator, "read_only_view", False) is True
        or not resources
    ):
        return {}
    delivered = coordinator.data or {}
    withholds = getattr(coordinator, "withholds", None)
    # DEV-NAME: a path the cloud found and holds back until the facts of its
    # name are known is delivered by it; its entity waits as well.
    held: Collection[str] = getattr(coordinator, "held_for_names", ())
    observations: Mapping[str, LocalObservation] = selection.local_observations()
    found: dict[str, ResourceSnapshot] = {}
    templates: Mapping[str, Resource] | None = None
    for path, observation in observations.items():
        if path in delivered or path in held or not fills_gap(path):
            continue
        # A stored path the cloud withholds (refused, or outside the positive
        # list of the Open Web API) stays in its resources only for the object
        # of its entity (0f no. 31, P10): the cloud does not deliver it, so the
        # local reading fills the gap (ON-3).
        if path in resources and not (callable(withholds) and withholds(path)):
            continue
        cached = memo.get(path)
        if cached is not None and cached[0] is observation:
            snapshot = cached[1]
        else:
            if templates is None:
                templates = _templates(coordinator)
            snapshot = _snapshot(observation, templates.get(path))
            memo[path] = (observation, snapshot)
        if snapshot is not None:
            found[path] = snapshot
    for path in memo.keys() - observations.keys():
        del memo[path]
    return found


def _templates(coordinator: Any) -> Mapping[str, Resource]:
    """The stored descriptions of the plant (also those of another cloud),
    used only where they fit a reading (D1/1A, as the local plant view)."""
    inventory = getattr(coordinator, "inventory", None)
    if inventory is None:
        return {}
    gateway_id = coordinator.gateway.gateway_id
    return {**inventory.templates(gateway_id), **inventory.resources(gateway_id)}


def _snapshot(
    observation: LocalObservation, template: Resource | None
) -> ResourceSnapshot | None:
    resource, _reason = cloud_form(observation)
    if resource is None:
        return None
    if template is not None and template_compatible(resource, template):
        resource = from_template(resource, template)
    return ResourceSnapshot(
        resource,
        True,
        observation.observed_at,
        observation.observed_at,
        source=SnapshotSource.LOCAL,
        freshness=Freshness.FRESH,
    )
