"""Power constraint states from the cloud, shown like the local readings (P19-F1).

Where the cloud answers a state below ``/system/powerConstraints`` (read
directly when it refuses that directory, ``discovery_containers``), its
sensor takes the reviewed definition of the same local reading (X117): the
name in every language, the states and their texts, the default enablement
and the category. The state is worked out by the same rules as the local
reading, so both sources show the same state for the same answer. A plant
with a local access keeps its local entity; the cloud reading is its second
source there (``local_only_pair``).
"""

from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING

from .local_only import (
    STATE,
    LocalOnlyDefinition,
    definition_for,
    native_value,
    state_options,
)
from .observations import Observation, from_cloud_snapshot

if TYPE_CHECKING:
    from .coordinator import ResourceSnapshot

# The affected domains and the states of the constraints.
_PATTERN = re.compile(r"^/system/powerConstraints/(?:affectedDomain/[^/]+|.+/status)$")


@lru_cache(maxsize=256)
def definition(path: str) -> LocalOnlyDefinition | None:
    """The reviewed local definition of a power constraint state, else None."""
    if _PATTERN.fullmatch(path) is None:
        return None
    found = definition_for(path)
    return found if found is not None and found.kind == STATE else None


def observation(
    snapshot: ResourceSnapshot | None, target_id: str
) -> Observation | None:
    """The cloud reading as the local rules read it, with the states the
    answer declares; None without an available reading."""
    if snapshot is None or not snapshot.available:
        return None
    reading = from_cloud_snapshot(snapshot, connection_id="cloud", target_id=target_id)
    declared = tuple(
        item
        for item in snapshot.resource.metadata.allowed_values
        if isinstance(item, str) and item
    )
    return replace(reading, declared=declared)


def options(found: LocalOnlyDefinition, reading: Observation | None) -> list[str]:
    """The reviewed states, then those the answer declares or shows."""
    return list(state_options(found, reading))


def value(found: LocalOnlyDefinition, reading: Observation | None) -> str | None:
    """The state the same local reading would show; None for anything else."""
    if reading is None:
        return None
    shown = native_value(found, reading)
    return shown if isinstance(shown, str) else None
