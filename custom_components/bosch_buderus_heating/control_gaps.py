"""Shared timing logic for conditionally missing controls."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime


def gaps_from(
    gaps: Mapping[str, datetime],
    explained: Mapping[str, datetime],
) -> dict[str, datetime]:
    """Count gaps from the last time their absence was explained."""
    return {
        path: max(since, explained.get(path, since)) for path, since in gaps.items()
    }
