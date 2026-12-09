"""GA96 (Q4): the lists of entries of a heat source, without their contents.

Some gateways answer ``/heatSources/hs<n>/info`` (a list of entries of the
type ``systeminfo``) and ``/heatSources/delayTimer`` (``arrayData``), the
cloud of some systems as well. What the entries mean is not known yet, so
the integration shows only how many entries there are: a diagnostic sensor
per list, disabled by default, without attributes. The diagnostics add the
field names of the entries and how many entries of each kind there are,
never a value.

Pure logic: no Home Assistant import.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from .pointt import Resource

ENTRY_LIST_PATTERN: Final = r"^/heatSources/(?:hs[1-9][0-9]{0,2}/info|delayTimer)$"
_ENTRY_LIST = re.compile(ENTRY_LIST_PATTERN)
_HEAT_SOURCE = re.compile(r"^/heatSources/hs([1-9][0-9]{0,2})/info$")
DELAY_TIMER_PATH: Final = "/heatSources/delayTimer"
# Field names shown at most; the others are only counted.
MAX_FIELD_NAMES: Final = 32
# A field name is shown only as a plain word with few digits: a name that
# could carry a number or an identifier is only counted.
_FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
_MAX_DIGITS: Final = 2
# German, English; the other languages follow the English name (i18n).
INFO_NAMES: Final = ("Wärmeerzeuger-Info (Einträge)", "Heat source info (entries)")
DELAY_TIMER_NAMES: Final = (
    "Verzögerungszeiten Wärmeerzeuger (Einträge)",
    "Heat source delay timers (entries)",
)


def is_entry_list(path: str) -> bool:
    """Whether the path is one of the lists of entries of a heat source."""
    return _ENTRY_LIST.fullmatch(path) is not None


def names(path: str) -> tuple[tuple[str, str], str | None]:
    """The German and English name of the count of a list, and the number
    a heat source other than the first adds to it."""
    if path == DELAY_TIMER_PATH:
        return DELAY_TIMER_NAMES, None
    match = _HEAT_SOURCE.fullmatch(path)
    number = match.group(1) if match is not None else None
    return INFO_NAMES, None if number in (None, "1") else number


def _entries(resource: Resource) -> tuple[object, ...] | None:
    if resource.values or resource.has_values:
        return tuple(resource.values)
    if resource.has_value and isinstance(resource.value, list):
        return tuple(resource.value)
    return None


def entry_count(resource: Resource | None) -> int | None:
    """The number of entries of a list, else None (no list, another shape)."""
    if resource is None or not is_entry_list(resource.path):
        return None
    entries = _entries(resource)
    return None if entries is None else len(entries)


def _kind(item: object) -> str:
    if isinstance(item, Mapping):
        return "object"
    if isinstance(item, bool):
        return "boolean"
    if isinstance(item, int | float):
        return "number"
    if isinstance(item, str):
        return "string"
    if isinstance(item, list):
        return "array"
    return "null" if item is None else "other"


def _shown_field(name: object) -> bool:
    return (
        isinstance(name, str)
        and _FIELD.fullmatch(name) is not None
        and sum(character.isdigit() for character in name) <= _MAX_DIGITS
    )


def structure(entries: Iterable[object]) -> dict[str, object]:
    """The form of a list: the number of entries, their kinds and the field
    names of the entries that are objects; never a value."""
    items = tuple(entries)
    fields: set[str] = set()
    hidden: set[object] = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        for name in item:
            (fields if _shown_field(name) else hidden).add(name)
    shown = sorted(fields)
    return {
        "entries": len(items),
        "entry_kinds": dict(sorted(Counter(_kind(item) for item in items).items())),
        "field_names": shown[:MAX_FIELD_NAMES],
        # Distinct field names not shown: unusual ones and those over the bound.
        "other_field_names": len(hidden) + max(0, len(shown) - MAX_FIELD_NAMES),
    }


def resource_structure(resource: Resource) -> dict[str, object] | None:
    """The form of a list resource (diagnostics), else None."""
    if not is_entry_list(resource.path):
        return None
    entries = _entries(resource)
    return None if entries is None else structure(entries)


def document_structure(
    path: str, document: Mapping[str, object]
) -> dict[str, object] | None:
    """The form of a list in an answer of the local access (its survey)."""
    if not is_entry_list(path):
        return None
    values = document.get("values")
    if isinstance(values, Mapping):
        return structure((values,))
    if isinstance(values, list):
        return structure(values)
    value = document.get("value")
    return structure(value) if isinstance(value, list) else None
