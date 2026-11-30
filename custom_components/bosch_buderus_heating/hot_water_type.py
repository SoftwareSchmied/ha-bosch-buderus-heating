"""The kind of hot water a circuit stands for: cylinder, fresh water station
or combination boiler.

A circuit ``dhw1`` is a fresh water station when the component list
(``/system/info``) has a component at place 42; otherwise the circuit's
``dhwType`` decides: ``COMBI`` is a combination boiler, anything else
(also no type) a cylinder. The water heater shows the outlet temperature
(``outTemp``) of a fresh water station and the comfort level
(``temperatureLevels/high``) as the target of a combination boiler; each
falls back to the usual reading when that one is missing.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from .component_rows import ComponentRow, parse_cloud_rows
from .pointt import Resource

CYLINDER: Final = "cylinder"
FRESH_WATER_STATION: Final = "friwa"
COMBINATION_BOILER: Final = "combi"
# The place of a fresh water station in the component list.
FRESH_WATER_STATION_PLACE: Final = 42
_FRESH_WATER_CIRCUIT: Final = "dhw1"


def hot_water_type(circuit: str, rows: Iterable[ComponentRow], dhw_type: object) -> str:
    """``friwa``, ``combi`` or ``cylinder`` for one hot water circuit.

    ``circuit`` is the circuit ID (``dhw1``) or its path."""
    identifier = circuit.rstrip("/").rsplit("/", 1)[-1].casefold()
    if identifier == _FRESH_WATER_CIRCUIT and any(
        row.tok == FRESH_WATER_STATION_PLACE for row in rows
    ):
        return FRESH_WATER_STATION
    if isinstance(dhw_type, str) and dhw_type.strip().casefold() == "combi":
        return COMBINATION_BOILER
    return CYLINDER


def component_rows(resource: Resource | None) -> tuple[ComponentRow, ...]:
    """The rows of a read ``/system/info``; none without one."""
    if resource is None or not resource.values:
        return ()
    return parse_cloud_rows(resource.values)
