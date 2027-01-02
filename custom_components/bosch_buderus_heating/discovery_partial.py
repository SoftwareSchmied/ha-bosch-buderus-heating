"""Show a first discovery step by step while a slow cloud still answers, and
name no entity before the facts its name depends on are known.

A first discovery (no stored inventory) takes one request after the other, 7 to
18 of them. With a cloud that needs ten seconds or more for each request the
entities of a new installation would only appear after minutes. Once the time
limit has passed, the coordinator therefore shows what has been found so far;
the platforms add the entities of later answers through the listeners they
already have for resources found later. The unique IDs do not depend on this:
they come from the path, so the end state is the one of a complete discovery.

The entity IDs come from the names Home Assistant sees when it first
registers an entity, and some names depend on facts of the plant (DEV-NAME,
option 1b): the kind of plant (room controller or not), the heat sources
with their types ("Heat pump" or "Heat generator",
``device.grouped_entity_name``) and the result of the plant model (the
boiler's heat of a hybrid system, X112). ``_EVIDENCE`` lists these facts as
data.
A partial result waits until they are answered (``profile_settled``); an
access that leaves some of them open for a while (the Open Web API after a
wave, the local access before it asked them) holds back the new entities
whose names they decide (``names_waiting``, ``waits_for_names``); so do
the platforms while the plant model reads its stored row. The rule of the
names stays as it is; it is only applied once its facts are known.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from functools import cache
from typing import Final

from .circuit_controls import _evidence_settled
from .pointt import Resource
from .resource_catalog import logical_device_for_path
from .rrc import PRODUCT_TYPE_PATH, ZONE_LIST, profile_evidence

# Seconds after which the first partial result is shown, and the least time
# between two of them. Only a block of reads that has been answered counts, so
# a single slow request can delay it.
PARTIAL_AFTER: Final = 60.0

# The root of every path: a fact of the kind of plant decides every name.
_EVERY_NAME: Final = ""
HEAT_SOURCES: Final = "/heatSources"
# In a fact and its container: each heat source the list before it names
# (the heat source groups of the plant model, ``logical_device_for_path``).
_EACH: Final = "{}"
# No path: the result of the plant model (``plant_inputs``), open while the
# model still reads its stored row (``plant_inputs.plant_result_open``).
PLANT_MODEL: Final = "plant_model"
# The gateway's collections of energy and heat (``performance.COLLECTIONS``
# and the others of the same place, ``burner_share.boiler_electricity``).
_GATEWAY_COLLECTIONS: Final = f"{HEAT_SOURCES}/emon"

# The facts the names of entities depend on: (fact, the container that lists
# it or None for a root, the root of the paths whose names it decides).
# - The evidence of a room controller: until it is answered the plant could
#   still turn out to be one, and its entities carry other names than those
#   of a heating system.
# - The heat sources and the type of each: one heat pump names the group of
#   the heat sources "Heat pump", anything else "Heat generator".
# - The result of the plant model: on a hybrid system the gateway's
#   collections count the boiler's heat and are named after it (X112); the
#   hot water charge event is made of the hot water collection.
_EVIDENCE: Final = (
    (ZONE_LIST, "/zones", _EVERY_NAME),
    (PRODUCT_TYPE_PATH, "/gateway", _EVERY_NAME),
    (HEAT_SOURCES, None, HEAT_SOURCES),
    (f"{HEAT_SOURCES}/{_EACH}/type", f"{HEAT_SOURCES}/{_EACH}", HEAT_SOURCES),
    (f"{HEAT_SOURCES}/{_EACH}/heatPumpType", f"{HEAT_SOURCES}/{_EACH}", HEAT_SOURCES),
    (PLANT_MODEL, None, _GATEWAY_COLLECTIONS),
)


def profile_settled(
    report: object, found: Mapping[str, Resource], device_type: str | None
) -> bool:
    """Whether the facts of the names are already decided: the kind of plant
    (room controller or not) and the heat sources with their types.

    A fact is decided when it was answered definitely or its container was
    answered without listing it; a root this discovery does not ask decides
    nothing. Positive evidence of a room controller decides the kind of
    plant. Entities shown before that could carry other names than at the
    end of the discovery.
    """
    kind_shown = bool(profile_evidence(device_type, found))
    paths = getattr(report, "paths", {})
    for fact, container, names in _facts(found):
        if kind_shown and names == _EVERY_NAME:
            continue
        item = paths.get(fact)
        if item is not None:
            if not _evidence_settled(item):
                return False
            continue
        if container is None:
            continue
        parent = paths.get(container)
        if parent is None or not _evidence_settled(parent):
            return False
    return True


def names_waiting(open_paths: Iterable[str]) -> frozenset[str]:
    """The roots of the paths whose names wait for a fact an access has not
    answered yet (``open_paths``: paths it still asks)."""
    return frozenset(
        names
        for path in open_paths
        for fact, _container, names in _EVIDENCE
        if _pattern(fact).fullmatch(path)
    )


def waits_for_names(path: str, roots: Collection[str]) -> bool:
    """Whether the name of ``path`` waits for a fact (``names_waiting``)."""
    return any(path == root or path.startswith(f"{root}/") for root in roots)


def fact_paths(paths: Iterable[str]) -> frozenset[str]:
    """The paths among ``paths`` that are facts of the names."""
    return frozenset(
        path
        for path in paths
        if any(_pattern(fact).fullmatch(path) for fact, _c, _n in _EVIDENCE)
    )


def partial_time_passed(started: float, now: float) -> bool:
    """Whether the time limit since ``started`` has passed."""
    return now - started >= PARTIAL_AFTER


def _facts(
    found: Mapping[str, Resource],
) -> Iterator[tuple[str, str | None, str]]:
    """The facts with each heat source the found list names in place of
    ``_EACH``."""
    for fact, container, names in _EVIDENCE:
        if _EACH not in fact:
            yield fact, container, names
            continue
        listing = fact.split(f"/{_EACH}", 1)[0]
        for item in _listed(found.get(listing)):
            yield (
                fact.replace(_EACH, item),
                None if container is None else container.replace(_EACH, item),
                names,
            )


def _listed(listing: Resource | None) -> tuple[str, ...]:
    """The groups of the plant model a found list names directly."""
    if listing is None:
        return ()
    return tuple(
        group.logical_id
        for reference in listing.references
        if (group := logical_device_for_path(reference.path)) is not None
        and reference.path == f"{listing.path}/{group.logical_id}"
    )


@cache
def _pattern(fact: str) -> re.Pattern[str]:
    return re.compile("[^/]+".join(re.escape(part) for part in fact.split(_EACH)))
