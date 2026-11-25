"""Compare names that a gateway or the cloud reports with known names.

Product names, hardware types and device types come in many spellings: with
or without spaces, dots, hyphens or underscores, in upper or lower case. A
name is split into words at every character that is not a letter A-Z or
a-z or a digit 0-9; the case of the words and their order do not matter.
Two names are the same when they have exactly the same words, each as
often: every word must be there (a number too), none may be left over, and
part of a name never matches.

Only for recognising and assigning. A value that is written to a device is
always sent exactly as the device lists it.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

_SEPARATOR: Final = re.compile(r"[^A-Za-z0-9]+")

type NameKey = tuple[str, ...]


def tokens(text: object) -> NameKey:
    """The words of a name in lower case and in their order; empty for no
    text or a text without any letter or digit."""
    if not isinstance(text, str):
        return ()
    return tuple(word.lower() for word in _SEPARATOR.split(text) if word)


def name_key(text: object) -> NameKey:
    """The words of a name as a sorted list: the same for every spelling of
    the same name, and different for different words or counts."""
    return tuple(sorted(tokens(text)))


def same_name(
    reported: object, known: object, *, optional_prefix: str | None = None
) -> bool:
    """Whether a reported name is a known name.

    ``optional_prefix``: words that may stand in front of the known name
    or be left out (for example a product line name such as "Logatherm").
    A name without any letter or digit never matches.
    """
    key = name_key(reported)
    if not key:
        return False
    if key == name_key(known):
        return True
    return (
        optional_prefix is not None
        and isinstance(known, str)
        and key == name_key(f"{optional_prefix} {known}")
    )


def same_as_any(reported: object, known: Iterable[str]) -> bool:
    """Whether a reported name is one of several known names."""
    return any(same_name(reported, name) for name in known)


def keyed[V](mapping: Mapping[str, V]) -> dict[NameKey, V]:
    """A table of known names, looked up with ``lookup``."""
    found: dict[NameKey, V] = {}
    for name, value in mapping.items():
        key = name_key(name)
        if not key or key in found:
            raise ValueError("invalid_name_table")
        found[key] = value
    return found


def lookup[V](table: Mapping[NameKey, V], reported: object) -> V | None:
    """The value of a reported name in a table made by ``keyed``."""
    key = name_key(reported)
    return table.get(key) if key else None


def module_key(text: str | None) -> NameKey | None:
    """A key to tell modules apart: the words of the name, or for a name
    without any letter or digit the name itself (two such names are never
    taken for the same)."""
    if text is None:
        return None
    return name_key(text) or ("", text)
