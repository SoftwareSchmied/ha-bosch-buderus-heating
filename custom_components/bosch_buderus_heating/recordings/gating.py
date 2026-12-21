"""Which plants the series without a local path are read for.

A series of ``series.CLOUD_ONLY`` is asked for only when the plant shows
what it belongs to, so that no other plant collects refusals for it:

- the water-softener series for a plant with a softener circuit
  (``/swCircuits/sw1/...``);
- the electricity, gas and water consumption of a WDDW2 water heater for a
  plant that shows its electricity or gas consumption;
- the boiler series (energy of older firmware and boilers) for a plant the
  recordings are read for at all (``anchor``) but without the energy
  monitoring (``/heatSources/emon``) a heat pump has, except a heat pump
  behind an iCom gateway;
- the series of a heat pump behind an iCom gateway and the consumed energy
  of the energy monitoring (``icom_heat_pump_too``) for an iCom gateway whose
  plant kind (``plant_inputs.current_plant``) is ``heat_pump``; without a
  plant kind the boiler series are read as before;
- the outdoor temperature of an iCom system on the CAN bus for an iCom
  gateway that shows its CAN reading (``/system/sensors/outdoorTemperatures/
  t1``, L-09);
- the solar yield of the first solar circuit for every iCom gateway. The
  series of the heat pump itself are read as well for an iCom hybrid system
  whose heat pump is reported (a heat pump type next to a boiler type,
  ``icom_heat_pump_present``); its boiler series stay.

The heat pump's own series of a hybrid system (``series.HEAT_SOURCE_SERIES``)
are read, locally or from the cloud, for a plant with a burner share
(``burner_share``) whose heat pump reports counters of its own under its heat
source (``performance.heat_pump_root``), and only for that heat source; and
for a hybrid system (plant kind ``hybrid``) without such counters for ``hs2``,
the heat source of a hybrid system's heat pump. Never for an iCom gateway.

A path that does not answer there (404, 403, an unknown unit) yields no
entity. See ``docs/recordings.md``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Final

from .anchor import _ANCHOR, _known
from .series import (
    CAN_OUTDOOR_SERIES,
    CIRCUIT_SERIES,
    CLOUD_ONLY,
    HEAT_SOURCE_IDS,
    HEAT_SOURCE_SERIES,
    REQUIRES_BOILER,
    REQUIRES_ICOM,
    REQUIRES_ICOM_CAN,
    REQUIRES_ICOM_HEAT_PUMP,
    REQUIRES_SOFTENER,
    REQUIRES_WDDW2,
    Series,
    reading_path,
)

if TYPE_CHECKING:
    from ..coordinator import BoschBuderusDataUpdateCoordinator

SOFTENER_CIRCUIT: Final = "/swCircuits/sw1/"
_HEAT_SOURCE: Final = "/heatSources"
_EMON: Final = "/heatSources/emon"
_HEAT_SOURCE_TOTAL: Final = re.compile(r"/heatSources/hs\d+/emon/totalConsumption")
# The heat source of a hybrid system's heat pump.
HYBRID_HEAT_SOURCE: Final = "hs2"


def has_softener_circuit(paths: Iterable[str]) -> bool:
    return any(path.startswith(SOFTENER_CIRCUIT) for path in paths)


# The consumption readings of a WDDW2 water heater.
WDDW2_READINGS: Final = frozenset(
    {"/heatSources/hs1/sensor/electricity", "/heatSources/hs1/sensor/gas"}
)


def has_wddw2_readings(paths: Iterable[str]) -> bool:
    """A WDDW2 water heater: it shows its electricity or gas consumption."""
    return any(path in WDDW2_READINGS for path in paths)


def wddw2_plant(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    return coordinator is not None and has_wddw2_readings(_known(coordinator))


def has_boiler_shape(paths: Iterable[str]) -> bool:
    """A heat source without the energy monitoring of a heat pump."""
    heat_source = False
    for path in paths:
        if path == _EMON or path.startswith(_EMON + "/"):
            return False
        if path == _HEAT_SOURCE or path.startswith(_HEAT_SOURCE + "/"):
            heat_source = True
    return heat_source


def allowed(
    series: Series,
    paths: Iterable[str],
    *,
    icom_heat_pump: bool = False,
    icom_heat_pump_present: bool | None = None,
    icom: bool = False,
) -> bool:
    """Whether a plant with these resources is asked for the series (a
    boiler or a heat pump needs a reading a recording belongs to, as for any
    read). ``icom_heat_pump``: a heat pump behind an iCom gateway.
    ``icom_heat_pump_present``: a heat pump there, also next to a boiler
    (the heat pump's series); without it, ``icom_heat_pump``. ``icom``: any
    iCom gateway (the solar yield)."""
    if series.requires is None:
        return True
    found = tuple(paths)
    if series.requires == REQUIRES_SOFTENER:
        return has_softener_circuit(found)
    if series.requires == REQUIRES_WDDW2:
        return has_wddw2_readings(found)
    anchored = any(_ANCHOR.fullmatch(p) for p in found)
    if series.requires == REQUIRES_BOILER:
        if icom_heat_pump:
            # Only the consumed energy (``icom_heat_pump_too``).
            return series.icom_heat_pump_too and anchored
        return has_boiler_shape(found) and anchored
    if series.requires == REQUIRES_ICOM_HEAT_PUMP:
        present = (
            icom_heat_pump if icom_heat_pump_present is None else icom_heat_pump_present
        )
        return present and anchored
    if series.requires == REQUIRES_ICOM:
        return (icom or icom_heat_pump) and anchored
    if series.requires == REQUIRES_ICOM_CAN:
        # L-09: the reading the recording belongs to is its anchor.
        return (icom or icom_heat_pump) and reading_path(series) in found
    return False


def icom_can_outdoor(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    """L-09: an iCom gateway that shows the outdoor temperature of a CAN
    system; its recording is read also without another reading a
    recording belongs to."""
    if coordinator is None or not _icom(coordinator):
        return False
    return reading_path(CAN_OUTDOOR_SERIES) in frozenset(_known(coordinator))


def icom_gateway(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    """The plant is behind an iCom gateway."""
    if coordinator is None:
        return False
    return _icom(coordinator)


def gap_value_gateway(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    """R-18: a K30 or K40 gateway by its reported device type (any
    spelling), whose slots without a count may still hold a sum
    (``parse.gap_count``); every other gateway keeps its gaps."""
    if coordinator is None:
        return False
    from ..program_names import k30_k40_gateway

    gateway = getattr(coordinator, "gateway", None)
    return k30_k40_gateway(getattr(gateway, "device_type", None))


def _icom(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    from ..icom_profile import is_icom_device_type

    gateway = getattr(coordinator, "gateway", None)
    return is_icom_device_type(getattr(gateway, "device_type", None))


def icom_heat_pump(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    """An iCom gateway whose plant kind is ``heat_pump``."""
    if coordinator is None:
        return False
    from ..plant_inputs import current_plant

    if not _icom(coordinator):
        return False
    plant = current_plant(coordinator)
    return plant is not None and plant.plant_kind == "heat_pump"


# The evidence of a hybrid system that shows its heat pump.
_HEAT_PUMP_EVIDENCE: Final = frozenset(
    {"heat_source_types_combined", "reported_heat_pump_type"}
)


def icom_heat_pump_present(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> bool:
    """An iCom gateway with a heat pump: the plant kind ``heat_pump``, or a
    hybrid system whose heat pump is reported (a heat pump type next to a
    boiler type). A hybrid system known from names only is none."""
    if coordinator is None or not _icom(coordinator):
        return False
    from ..plant_inputs import current_plant

    plant = current_plant(coordinator)
    if plant is None:
        return False
    if plant.plant_kind == "heat_pump":
        return True
    return plant.plant_kind == "hybrid" and bool(
        _HEAT_PUMP_EVIDENCE.intersection(plant.evidence)
    )


def allowed_keys(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> frozenset[str]:
    """The keys of the series without a local path this plant is asked for."""
    if coordinator is None:
        return frozenset()
    paths = tuple(_known(coordinator))
    pump = icom_heat_pump(coordinator)
    present = icom_heat_pump_present(coordinator)
    icom = _icom(coordinator)
    return frozenset(
        item.key
        for item in CLOUD_ONLY
        if allowed(
            item,
            paths,
            icom_heat_pump=pump,
            icom_heat_pump_present=present,
            icom=icom,
        )
    )


def heat_pump_source(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> str | None:
    """The heat source (``hs2``) of a hybrid system's heat pump whose own
    recordings are read: the plant shows a burner share, and the heat pump
    reports counters of its own (heat and electricity, no burner part) under
    that heat source; else ``hs2`` for a hybrid system without such counters
    (``heat_pump_source_basis``). ``None`` for any other plant."""
    if coordinator is None:
        return None
    source = _counted_source(coordinator)
    if source is not None:
        return source
    return HYBRID_HEAT_SOURCE if hybrid_plant(coordinator) else None


def heat_pump_source_basis(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> str | None:
    """Why ``heat_pump_source`` names a heat source: ``counters`` (its own
    counters with a burner share) or ``plant_kind`` (a hybrid system)."""
    if coordinator is None:
        return None
    if _counted_source(coordinator) is not None:
        return "counters"
    return "plant_kind" if hybrid_plant(coordinator) else None


def hybrid_plant(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A hybrid system (plant kind ``hybrid``) on another gateway than iCom."""
    from ..plant_inputs import current_plant

    if _icom(coordinator):
        return False
    plant = current_plant(coordinator)
    return plant is not None and plant.hybrid


def _counted_source(coordinator: BoschBuderusDataUpdateCoordinator) -> str | None:
    """The heat source whose own counters show a hybrid system's heat pump."""
    if not any(_HEAT_SOURCE_TOTAL.fullmatch(path) for path in _known(coordinator)):
        return None
    from ..burner_share import burner_share
    from ..performance import COLLECTIONS, heat_pump_root

    root = heat_pump_root(coordinator, current=False) or heat_pump_root(coordinator)
    if root is None:
        return None
    source = root.rpartition("/")[2]
    if source not in HEAT_SOURCE_IDS:
        return None
    if not any(burner_share(coordinator, path) for path in COLLECTIONS.values()):
        return None
    return source


def heat_pump_keys(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> frozenset[str]:
    """The keys of the heat pump's own series this plant is asked for."""
    source = heat_pump_source(coordinator)
    if source is None:
        return frozenset()
    return frozenset(
        item.key for item in HEAT_SOURCE_SERIES if item.heat_source == source
    )


# The burner and the boiler's own electricity per total, heating and hot
# water: asked from the cloud for a plant with a boiler (``burner_plant``).
BURNER_KEYS: Final = frozenset(
    f"{mode}_{kind}"
    for mode in ("total", "ch", "dhw")
    for kind in ("burner", "electricity")
)
_SOLAR: Final = "/solarCircuits/"
_VENTILATION: Final = "/ventilation"
_COOLING: Final = "/heatSources/emon/coolingConsumption"
_POOL: Final = "/heatSources/emon/poolConsumption"
# Further series of the local catalogue the cloud is asked for, each when
# the plant shows the reading it belongs to.
_EXTRA: Final[tuple[tuple[frozenset[str], str, bool], ...]] = (
    # (keys, the reading, a prefix of readings rather than one reading)
    (frozenset({"cooling_compressor", "cooling_heat"}), _COOLING, False),
    (frozenset({"pool_compressor", "pool_heat", "pool_eheater"}), _POOL, False),
    (frozenset({"solar"}), _SOLAR, True),
    (frozenset({"ventilation", "ventilation_heat_recovered"}), _VENTILATION, True),
    (
        frozenset({"outdoor_temperature"}),
        "/system/sensors/temperatures/outdoor_t1",
        False,
    ),
    (frozenset({"supply_temperature"}), "/heatSources/actualSupplyTemperature", False),
)


def _shows(paths: frozenset[str], reading: str, prefix: bool) -> bool:
    if not prefix:
        return reading in paths
    return any(path.startswith(reading) for path in paths)


def burner_plant(
    coordinator: BoschBuderusDataUpdateCoordinator, paths: frozenset[str]
) -> bool:
    """A plant with the energy monitoring (``/heatSources/emon``) and a
    boiler: a collection reports a burner part, a hybrid system is detected,
    or the plant kind is ``boiler`` or hybrid. Never an iCom gateway."""
    if _icom(coordinator) or not any(
        path == _EMON or path.startswith(_EMON + "/") for path in paths
    ):
        return False
    from ..burner_share import BURNER_PART, boiler_plant
    from ..derived_inputs import energy_part, read
    from ..performance import COLLECTIONS

    try:
        if any(
            energy_part(read(coordinator, path), BURNER_PART) is not None
            for path in COLLECTIONS.values()
        ):
            return True
        return boiler_plant(coordinator)
    except Exception:  # a plant whose readings cannot be judged: none
        return False


def extra_cloud_keys(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
) -> frozenset[str]:
    """The series of the local catalogue (and the circuits') the cloud is
    asked for besides the heat pump's energy paths, when there is no
    working local access: the burner and the boiler's own electricity of a
    plant with a boiler (``burner_plant``), cooling, pool, solar,
    ventilation and the outdoor and supply temperature where the plant shows
    the matching reading, and the circuits' temperatures (``circuit_keys``).
    Never for an iCom gateway, whose recordings are kept elsewhere."""
    if coordinator is None or _icom(coordinator):
        return frozenset()
    paths = frozenset(_known(coordinator))
    if not any(_ANCHOR.fullmatch(path) for path in paths):
        return frozenset()
    keys: set[str] = set()
    if burner_plant(coordinator, paths):
        keys.update(BURNER_KEYS)
    for found, reading, prefix in _EXTRA:
        if _shows(paths, reading, prefix):
            keys.update(found)
    keys.update(circuit_keys(coordinator, paths))
    return frozenset(keys)


def circuit_keys(
    coordinator: BoschBuderusDataUpdateCoordinator | None,
    paths: frozenset[str] | None = None,
) -> frozenset[str]:
    """The circuits' temperature series of a plant that shows the reading
    of that circuit (a circuit without a room sensor is not asked), locally
    and from the cloud. Never for an iCom gateway."""
    if coordinator is None or _icom(coordinator):
        return frozenset()
    known = paths if paths is not None else frozenset(_known(coordinator))
    return frozenset(item.key for item in CIRCUIT_SERIES if reading_path(item) in known)


def softener_plant(coordinator: BoschBuderusDataUpdateCoordinator | None) -> bool:
    return coordinator is not None and has_softener_circuit(_known(coordinator))
