"""X106: the lookups of the setting modules that keep a table per path pattern.

The modules of extra controls (heating circuits, system) each keep tables of
path patterns with a translation key, a German name or an icon; the lookups
are the same for all of them.

Pure logic: no Home Assistant import.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from .pointt import Resource


def number_identity(
    numbers: Iterable[tuple[str, str, str]], path: str
) -> tuple[str, str] | None:
    """The translation key and the German name of the first pattern that
    matches the whole path, else None."""
    for pattern, key, name in numbers:
        if re.fullmatch(pattern, path):
            return key, name
    return None


def icon(icons: Iterable[tuple[str, str]], path: str) -> str | None:
    """The icon of the first pattern that matches the whole path, else None."""
    return next((icon for pattern, icon in icons if re.fullmatch(pattern, path)), None)


def diagnostics(
    functions: Iterable[tuple[str, str]], resources: Mapping[str, Resource]
) -> dict[str, dict[str, int]]:
    """Counts only, per function: how many paths the gateway reports, how many
    are writable, and how many advertise a list or limits. No paths, no
    values."""
    result: dict[str, dict[str, int]] = {}
    for name, pattern in functions:
        counts = {"present": 0, "writable": 0, "with_options": 0, "with_limits": 0}
        for path, resource in resources.items():
            if re.fullmatch(pattern, path) is None:
                continue
            metadata = resource.metadata
            counts["present"] += 1
            counts["writable"] += bool(metadata.writable)
            counts["with_options"] += bool(metadata.allowed_values)
            counts["with_limits"] += (
                metadata.minimum is not None and metadata.maximum is not None
            )
        result[name] = counts
    return result
