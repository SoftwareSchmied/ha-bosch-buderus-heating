"""Continuity of a plant's view when its cloud changes (Plan 3.14; OA-7).

The plant owns its view, not the binding: when the active cloud binding of a
plant moves from one binding to another, the view kept for the old binding
goes to the new one at once and shows until that publishes (rank 2 of
``ConnectionRuntime.display_for``). A cloud change removes the old binding
in the same save (Plan 4.5 step 8): its view is kept before the binding is
released, so the plant shows on without a gap (INV-28). Without Home
Assistant (R-15); ``ConnectionRuntime.synchronize`` applies it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from .plant_access import NO_ACCESS, PlantAccess

# The reason of a new read plan when the local access of a plant came or went
# while its cloud stayed (O <-> OL; managed_open_web_api.REBUILD_LOCAL_READINGS,
# which imports the runtime and so cannot be imported by it).
LOCAL_READINGS_CHANGED: Final = "local_readings"


def cloud_moves(
    before: Mapping[str, PlantAccess], after: Mapping[str, PlantAccess]
) -> dict[str, tuple[str, str]]:
    """Per plant whose active cloud moved from one binding to another, the
    old and the new binding (also when the move comes from the runtime
    without a save, OA-I-26)."""
    moves: dict[str, tuple[str, str]] = {}
    for target_id, access in after.items():
        old = before.get(target_id, NO_ACCESS).active_cloud
        new = access.active_cloud
        if old is not None and new is not None and old != new:
            moves[target_id] = (old, new)
    return moves


def local_changes(
    before: Mapping[str, PlantAccess], after: Mapping[str, PlantAccess]
) -> frozenset[str]:
    """The active cloud bindings of the plants whose local access came or
    went while the cloud stayed (O <-> OL): their read plan is computed anew
    (Plan 3.9, OpenWebApiConnection.rebuild_read_plan)."""
    found: set[str] = set()
    for target_id, access in after.items():
        old = before.get(target_id, NO_ACCESS)
        if (
            access.active_cloud is not None
            and old.active_cloud == access.active_cloud
            and (old.local is None) != (access.local is None)
        ):
            found.add(access.active_cloud)
    return frozenset(found)


def removed_handovers(
    moves: Mapping[str, tuple[str, str]], kept: Collection[str]
) -> frozenset[str]:
    """The old bindings of the moves that the change removes (not in
    ``kept``): their view is kept for the plant before they are released."""
    return frozenset(old for old, _new in moves.values() if old not in kept)
