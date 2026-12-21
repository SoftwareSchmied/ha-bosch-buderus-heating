"""Notice circuits added while running and search the system again (L-26).

Discovery runs once per load. A heating circuit, hot water circuit or solar
circuit fitted later (a new module on the bus) shows up in the circuit lists
without a firmware change, so it would stay unnoticed until the next restart
or a requested search. The three lists are read with the hourly group; a new
entry plans the bounded search of the system that a requested search uses
(A6): it waits for every pause and keeps the readings it does not report, so
no entity is removed. A removed entry plans nothing. The searches this
watch plans are at least ``MINIMUM_SPACING`` seconds apart.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from .pointt import Resource
from .pointt.redaction import resource_path_template

_LOGGER = logging.getLogger(__name__)

CIRCUIT_LIST_PATHS = ("/heatingCircuits", "/dhwCircuits", "/solarCircuits")
# Six hours between two searches this watch plans.
MINIMUM_SPACING = 6 * 3600.0
# More entries than this in one list are not a circuit list.
_MAX_ENTRIES = 64


def circuit_entries(resources: Mapping[str, Resource]) -> dict[str, frozenset[str]]:
    """The entries of the circuit lists read now (only plain lists)."""
    entries: dict[str, frozenset[str]] = {}
    for path in CIRCUIT_LIST_PATHS:
        resource = resources.get(path)
        if resource is None or len(resource.references) > _MAX_ENTRIES:
            continue
        prefix = f"{path}/"
        entries[path] = frozenset(
            reference.path
            for reference in resource.references
            if reference.path.startswith(prefix)
            and "/" not in reference.path[len(prefix) :]
        )
    return entries


@dataclass(slots=True)
class CircuitWatch:
    """Last seen circuit entries and the search a new one plans."""

    seen: dict[str, frozenset[str]] = field(default_factory=dict)
    pending: bool = False
    changes: int = 0
    planned_at: float | None = None

    def remember(self, current: Mapping[str, frozenset[str]]) -> None:
        """A discovery read the lists itself: its entries are known."""
        self.seen.update(current)

    def observe(self, current: Mapping[str, frozenset[str]]) -> bool:
        """Remember the entries; True when a list known before has a new one."""
        added = sorted(
            entry
            for path, entries in current.items()
            if path in self.seen
            for entry in entries - self.seen[path]
        )
        self.seen.update(current)
        if not added:
            return False
        self.changes += 1
        self.pending = True
        _LOGGER.info(
            "New circuits reported while running (%s); searching the system again",
            ", ".join(sorted({resource_path_template(entry) for entry in added})),
        )
        return True

    def may_plan(self, now: float) -> bool:
        """Whether a search is wanted and the spacing allows it now."""
        return self.pending and (
            self.planned_at is None or now - self.planned_at >= MINIMUM_SPACING
        )

    def planned(self, now: float) -> None:
        self.pending = False
        self.planned_at = now
