"""The published inventory of a local source for a capture without a running
local source (PREMERGE-J1, plan 3.9, B2 of OA-5a-N4).

In operation the local source of an OL plant publishes its inventory shortly
after the start, and the plan of the Open Web API then leaves out the paired
readings it gives (``OpenWebApiSource.local_skipped``, K-1). A capture that
shows the local readings without a running local source has no such
inventory; with this helper the target has the one of the given paths, every
reading answered on time, and ``LocalSelection.offered_paths`` decides with
its own rule (missing answers, late readings, stand-ins, eligible paths)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from custom_components.bosch_buderus_heating.local_selection import LocalSelection

# The interval the published source asked for and measured between the last
# two answers of each reading: it reads every one on time.
PUNCTUAL_SECONDS = 60.0
PUBLISHED_BINDING = "published-local-source"


@contextmanager
def published_local_inventory(paths: Iterable[str]) -> Iterator[None]:
    """While active, a target whose local sources published no inventory
    has the one of ``paths``; a published inventory stays as it is."""
    original = LocalSelection.offered_paths
    state = SimpleNamespace(
        resources=tuple(
            SimpleNamespace(
                request=SimpleNamespace(path=path),
                problem=None,
                actual_interval_seconds=PUNCTUAL_SECONDS,
                target_interval_seconds=PUNCTUAL_SECONDS,
            )
            for path in dict.fromkeys(paths)
        )
    )
    published = cast(
        LocalSelection,
        SimpleNamespace(
            _local_bindings=lambda: [PUBLISHED_BINDING],
            _runtime=SimpleNamespace(local_state=lambda _binding_id: state),
        ),
    )

    def offered_paths(self: LocalSelection) -> frozenset[str] | None:
        offered = original(self)
        return original(published) if offered is None else offered

    with patch.object(LocalSelection, "offered_paths", offered_paths):
        yield
