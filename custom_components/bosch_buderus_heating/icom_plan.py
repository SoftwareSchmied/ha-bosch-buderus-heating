"""Which resources a local iCom access reads, and from which circuits.

An iCom gateway offers the same resource tree as the cloud passes on to it.
The local access reads only the readings the cloud pair catalog lists
(observations.PAIR_CATALOG): they replace the cloud's value of the same path
when the type and unit agree and the user chose local values (or the cloud is
not usable). Any other path would become a local-only entity, which an iCom
access never creates, with one exception (P69, #157): a fixed list of
reviewed readings the cloud refuses is read locally for the cloud entity of
the same path (``icom_supplements``). The circuits of the installation come
from the directories of the gateway, so no number is assumed.

The gateway's error list (``/notifications``, P16.4) is read as well. It
becomes no entity: it feeds the fault tracking as a second source, in the
same form as the cloud's list (every field as the gateway sends it).

Pure logic: no Home Assistant import, no clock, no request.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from .local_api.catalog import ReadRequest, request_for_path
from .local_api.errors import LocalResourceError
from .observations import PAIR_CATALOG

UUID_PATH: Final = "/gateway/uuid"
# P16.4: the gateway's error list, read as a second source of the faults.
FAULT_PATH: Final = "/notifications"
# The fields of an entry of the error list; all of them are passed on as the
# gateway sends them (numbers as text, like the cloud's list).
FAULT_FIELDS: Final = frozenset({"cat", "act", "dcd", "ccd", "orig", "t", "dlv", "fc"})
# A defensive bound of the entries kept from one list, not a device limit.
MAX_FAULT_ENTRIES: Final = 256
# The directories that name the circuits, with the leaf name of their members.
DIRECTORIES: Final[Mapping[str, tuple[str, str]]] = {
    "hc": ("/heatingCircuits", "hc"),
    "dhw": ("/dhwCircuits", "dhw"),
    "hs": ("/heatSources", "hs"),
}
# A defensive bound per kind of circuit, not a device limit.
MAX_CIRCUITS: Final = 16
_ID = re.compile(r"[a-z]+[0-9]{1,3}")


def circuit_ids(document: object, directory: str, prefix: str) -> tuple[str, ...]:
    """The circuit IDs a directory lists (for example "hc1", "hc2").

    Only direct members named like the prefix and a number count; every other
    entry (settings of the directory itself, sub-directories) is ignored.
    """
    if not isinstance(document, Mapping):
        return ()
    references = document.get("references")
    if not isinstance(references, list):
        return ()
    found: list[str] = []
    for item in references:
        identifier = item.get("id") if isinstance(item, Mapping) else None
        if not isinstance(identifier, str) or not identifier.startswith(
            directory + "/"
        ):
            continue
        name = identifier[len(directory) + 1 :]
        if (
            "/" in name
            or not _ID.fullmatch(name)
            or not name.startswith(prefix)
            or name in found
        ):
            continue
        found.append(name)
    return tuple(sorted(found, key=_number))[:MAX_CIRCUITS]


def _number(name: str) -> int:
    return int(re.sub(r"[^0-9]", "", name) or 0)


@dataclass(frozen=True, slots=True)
class PathSet:
    """The concrete readings for the circuits found."""

    requests: tuple[ReadRequest, ...]


def readings(
    heating: Iterable[str] = (),
    hot_water: Iterable[str] = (),
    sources: Iterable[str] = (),
) -> PathSet:
    """The requests of all pair paths for the given circuits.

    A path with a circuit placeholder is expanded for each circuit of its
    kind; with no circuit of a kind the placeholder paths are left out. A path
    the request catalog does not know is skipped (it cannot be decoded).
    """
    circuits: dict[str, tuple[str, ...]] = {
        "{hc}": tuple(heating),
        "{dhw}": tuple(hot_water),
        "{hs}": tuple(sources),
    }
    paths: dict[str, None] = {}
    for pair in PAIR_CATALOG:
        variants = [pair.template]
        for placeholder, ids in circuits.items():
            if placeholder in pair.template:
                variants = [
                    template.replace(placeholder, identifier)
                    for template in variants
                    for identifier in ids
                ]
        for path in variants:
            paths.setdefault(path, None)
    paths.setdefault(FAULT_PATH, None)
    requests: list[ReadRequest] = []
    for path in paths:
        try:
            requests.append(request_for_path(path))
        except LocalResourceError:
            continue
    return PathSet(tuple(requests))


@dataclass(frozen=True, slots=True, repr=False)
class IcomFaultList:
    """The entries of the gateway's error list, in the cloud's form (P16.4).

    An entry that is no object or has none of the known fields is kept as an
    empty entry, so the fault tracking sees an incomplete list.
    """

    entries: tuple[Mapping[str, str | int | float], ...]


def fault_list(document: object) -> IcomFaultList | None:
    """The error list of a ``/notifications`` answer; None for another shape.

    Unknown fields and values that are no text or number are left out; an
    entry is never rejected as a whole for them.
    """
    if not isinstance(document, Mapping):
        return None
    values = document.get("values")
    if not isinstance(values, list):
        return None
    entries: list[Mapping[str, str | int | float]] = []
    for item in values[:MAX_FAULT_ENTRIES]:
        entry: dict[str, str | int | float] = {}
        if isinstance(item, Mapping):
            entry = {
                key: value
                for key, value in item.items()
                if key in FAULT_FIELDS
                and isinstance(value, str | int | float)
                and not isinstance(value, bool)
            }
        entries.append(entry)
    return IcomFaultList(tuple(entries))
