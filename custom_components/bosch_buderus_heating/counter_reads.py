"""FX7R: a heat source's own counters of heating and hot water that nothing
needs are not read.

With one heat pump and no hint of a hybrid system or a boiler, the heat
source's collections of heating and hot water
(``/heatSources/hs1/emon/chConsumption``, ``dhwConsumption``) repeat the
gateway's collections of the same mode and get no entity
(``resource_catalog.plant_repeated_collections``, judged on the same readings
as the sensors: the current ones, the whole plant and the registered paths).
A calculation takes them only

- with a burner share of one of the gateway's collections
  (``burner_share``): the performance factors with their history and
  statistics, the heat pump's recordings and the hot water charges then count
  the heat pump's own counters;
- for the environmental energy of a gateway's collection of the same mode
  that reports no compressor and heater part of its own (X112).

Otherwise the coordinator does not read them. The decision follows the
readings: a collection needed again is read at once. One that may have an
entity (it did not repeat the gateway's) stays read for the rest of the run.
Their copy from the discovery expires like any reading of the counters'
group, so no calculation takes an old copy. The heat source's total
(``totalConsumption``) and every other collection are read as before.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

from .energy_contracts import reports_electricity_parts
from .resource_catalog import plant_repeated_collections
from .startup_data import startup_placeholder

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .pointt import Resource

# A heat source's own collection of heating or hot water, and the gateway's
# collection of the same mode.
_MODE_COLLECTION: Final = re.compile(r"^/heatSources/hs\d+/emon/(ch|dhw)Consumption$")
_GATEWAY_COLLECTION: Final = "/heatSources/emon/{}Consumption"


def collection_needs(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> tuple[frozenset[str], frozenset[str]]:
    """The heat source's collections of heating and hot water that may have
    an entity, and those neither an entity nor a calculation needs now."""
    resources = coordinator.resources
    candidates = frozenset(
        path for path in resources if _MODE_COLLECTION.fullmatch(path)
    )
    if not candidates:
        return frozenset(), frozenset()
    current: dict[str, Resource] = {
        path: snapshot.resource
        for path, snapshot in (coordinator.data or {}).items()
        if snapshot.available
    }
    current.update(coordinator.icom_supplement_resources())
    registered = {
        path: startup_placeholder(path)
        for path in coordinator.startup_data.registered_paths()
        if path not in resources
    }
    repeated = plant_repeated_collections(current, resources, registered)
    shown = candidates - repeated
    unread = candidates & repeated
    if not unread or _burner_share(coordinator):
        return shown, frozenset()
    return shown, frozenset(
        path for path in unread if _own_electricity(path, current, resources)
    )


def _burner_share(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A burner share of one of the gateway's collections: the calculations
    take the heat pump's own counters."""
    from .burner_share import burner_share
    from .performance import COLLECTIONS

    return any(burner_share(coordinator, path) for path in COLLECTIONS.values())


def _own_electricity(
    path: str, current: Mapping[str, Resource], resources: Mapping[str, Resource]
) -> bool:
    """The gateway's collection of the same mode reports its own electricity
    parts: its environmental energy needs no heat pump counters."""
    match = _MODE_COLLECTION.fullmatch(path)
    if match is None:  # pragma: no cover - only candidates come here
        return False
    gateway = _GATEWAY_COLLECTION.format(match.group(1))
    resource = current.get(gateway) or resources.get(gateway)
    return resource is not None and reports_electricity_parts(resource)
