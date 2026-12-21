"""The recorded series a plant may keep, with their kind and unit.

A series is one ``/recordings/...`` path of the local data port and of the
cloud: the plant itself sums its energy, starts and working time per hour,
day and month, and records outdoor and supply temperatures as sums with a
sample count. The candidate paths come from the local read catalogue (only
paths without a placeholder); a series exists on a plant only when its path
answers (``sources``). The heat pump of a hybrid system keeps recordings of
its own under its heat source (``HEAT_SOURCE_SERIES``); the heat pump behind an
iCom gateway under the energy monitoring (``ICOM_HEAT_PUMP_SERIES``).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ..local_api._data import OPERATIONS
from ..unit_contracts import (
    DURATION_UNITS,
    ENERGY_UNITS,
    TEMPERATURE_UNITS,
    energy_kwh_scale,
)

PREFIX: Final = "/recordings"
_EMON: Final = "/recordings/heatSources/emon/"
OUTDOOR_PATH: Final = "/recordings/system/sensors/temperatures/outdoor_t1"
SUPPLY_PATH: Final = "/recordings/heatSources/actualSupplyTemperature"


class Quantity(StrEnum):
    """What the values of a series are; decides unit, sum or mean."""

    ENERGY = "energy"
    COUNT = "count"
    DURATION = "duration"
    TEMPERATURE = "temperature"
    VOLUME = "volume"
    # Gas by its volume (m³), as a water heater may count it.
    GAS = "gas"


# Each kind of value at the end of an energy path: its slug and quantity.
_KINDS: Final[dict[str, tuple[str, Quantity]]] = {
    "outputProduced": ("heat", Quantity.ENERGY),
    "compressor": ("compressor", Quantity.ENERGY),
    "eheater": ("eheater", Quantity.ENERGY),
    "burner": ("burner", Quantity.ENERGY),
    "electricity": ("electricity", Quantity.ENERGY),
    "solar": ("solar", Quantity.ENERGY),
    "ventilation": ("ventilation", Quantity.ENERGY),
    "heatRecovered": ("heat_recovered", Quantity.ENERGY),
    "numberOfStarts": ("starts", Quantity.COUNT),
    "workingTime": ("working_time", Quantity.DURATION),
}
MODES: Final = ("total", "ch", "dhw", "cooling", "pool", "ventilation")
# Cubic metres per cubic foot, litres per US gallon.
_CUBIC_FOOT: Final = 0.028316846592
_US_GALLON: Final = 3.785411784
# The factor of each canonical duration to hours.
_HOURS: Final[dict[str, float]] = {"s": 1 / 3600, "min": 1 / 60, "h": 1.0, "d": 24.0}
# Units each quantity accepts, with the factor to the unit kept here
# (kWh, h, a plain count and °C): the spellings of the shared unit table
# (``unit_contracts``) plus MWh; temperatures in °C only (a recording in °F or
# K is not converted). Any other unit: the series is not kept.
UNITS: Final[dict[Quantity, dict[str | None, float]]] = {
    Quantity.ENERGY: {
        **{
            unit: scale
            for unit in ENERGY_UNITS
            if (scale := energy_kwh_scale(unit)) is not None
        },
        "MWh": 1000.0,
    },
    Quantity.COUNT: {None: 1.0, "": 1.0, "count": 1.0},
    Quantity.DURATION: {unit: _HOURS[name] for unit, name in DURATION_UNITS.items()},
    Quantity.TEMPERATURE: {
        unit: 1.0 for unit, name in TEMPERATURE_UNITS.items() if name == "°C"
    },
    Quantity.VOLUME: {"l": 1.0, "L": 1.0, "m3": 1000.0, "m³": 1000.0},
    Quantity.GAS: {
        "m3": 1.0,
        "m³": 1.0,
        "ft3": _CUBIC_FOOT,
        "ft³": _CUBIC_FOOT,
    },
}
UNIT_OF: Final[dict[Quantity, str | None]] = {
    Quantity.ENERGY: "kWh",
    Quantity.COUNT: None,
    Quantity.DURATION: "h",
    Quantity.TEMPERATURE: "°C",
    Quantity.VOLUME: "L",
    Quantity.GAS: "m³",
}
# The energy paths the cloud answers in its ``interval`` form, read hourly
# only when there is no local access: heat, compressor and heater per total,
# heating and hot water (``emon/<mode>/electricity`` answers 404).
CLOUD_PATHS: Final = tuple(
    f"{_EMON}{mode}/{kind}"
    for mode in ("total", "ch", "dhw")
    for kind in ("outputProduced", "compressor", "eheater")
)


@dataclass(frozen=True, slots=True)
class Series:
    """One recorded path."""

    key: str
    path: str
    mode: str | None
    kind: str
    quantity: Quantity
    # Read from the cloud only (no path of the local data port), and only
    # for a plant that shows ``requires`` (see ``gating``).
    cloud_only: bool = False
    requires: str | None = None
    # The cloud answers this series as samples of the mean power: ``y`` is the
    # sum of ``c`` samples (about 60 per hour, about 1,440 per day, whatever
    # the sample rate), and the energy of a slot is the mean ``y / c`` times
    # the hours of the slot (``parse.mean_form``). A unit of power (kW) is
    # therefore taken as well behind an iCom gateway (``series_unit_factor``).
    minute_sums: bool = False
    # A series of ``requires`` ``boiler`` that is asked on a heat pump behind an
    # iCom gateway as well (``gating``).
    icom_heat_pump_too: bool = False
    # The heat source (``hs2``) whose own recording this is; ``None`` for
    # the gateway's series.
    heat_source: str | None = None
    # Read for the diagnostics only (its state and unit): never a ledger, an
    # entity or a statistic.
    diagnostic: bool = False
    # The circuit (``hc1``, ``dhw1``) whose own recording this is; its path
    # fills a placeholder of the local catalogue (``CIRCUIT_SERIES``).
    circuit: str | None = None
    # Samples of the mean power that may come in W behind an iCom gateway
    # (the solar yield): W is taken as well, as a thousandth of kW.
    watt: bool = False
    # An answer without a unit is not taken (its scale or kind is unknown).
    unit_required: bool = False
    # An iCom answer without a unit is taken as W (the solar yield, as the
    # app reads it); a unit that is named and not known is still refused.
    missing_unit_watt: bool = False
    # The series this one stands in for under the same path, in another
    # kind of unit (the gas of a water heater by volume instead of energy).
    variant_of: str | None = None

    @property
    def mean(self) -> bool:
        """Temperatures are means (y / c); everything else is a sum."""
        return self.quantity is Quantity.TEMPERATURE

    @property
    def unit(self) -> str | None:
        return UNIT_OF[self.quantity]

    @property
    def cloud(self) -> bool:
        return self.path in CLOUD_PATHS


def _series(path: str) -> Series | None:
    if path == OUTDOOR_PATH:
        return Series(
            "outdoor_temperature", path, None, "outdoor", Quantity.TEMPERATURE
        )
    if path == SUPPLY_PATH:
        return Series("supply_temperature", path, None, "supply", Quantity.TEMPERATURE)
    if not path.startswith(_EMON):
        return None
    mode, _, kind = path.removeprefix(_EMON).partition("/")
    if mode not in MODES or kind not in _KINDS:
        return None
    slug, quantity = _KINDS[kind]
    if mode == "total" and kind in ("solar", "ventilation"):
        return Series(slug, path, mode, kind, quantity)
    return Series(f"{mode}_{slug}", path, mode, kind, quantity)


def _catalogue() -> tuple[Series, ...]:
    found = []
    for path, operation in OPERATIONS.items():
        if operation.get("group") != "recordings" or "{" in path:
            continue
        if (item := _series(path)) is not None:
            found.append(item)
    return tuple(sorted(found, key=lambda item: item.path))


SERIES: Final = _catalogue()
LOCAL_PATHS: Final = tuple(item.path for item in SERIES)

# Series the local data port does not have. Each is read from the cloud
# only when the plant shows what it belongs to (``gating``) and the path
# answers there: the daily consumption of a water softener, and the energy
# recordings of boilers and older firmware, which are kept under other paths
# than a heat pump's.
REQUIRES_SOFTENER: Final = "softener"
REQUIRES_BOILER: Final = "boiler"
# The heat pump behind an iCom gateway records its energy under other paths
# than a heat pump of a K30 or K40 gateway: heat produced, compressor and
# electric heater for the total. They are read instead of the boiler series
# for an iCom gateway whose plant kind is ``heat_pump`` (``gating``), from the
# cloud only, as samples of the mean like the energy monitoring's consumed
# energy (``minute_sums``). The consumed energy itself is asked there as well
# (``icom_heat_pump_too``): the electricity of the heat pump as the gateway
# counts it, a measure of its own that is never added to the compressor and
# the heater.
REQUIRES_ICOM_HEAT_PUMP: Final = "icom_heat_pump"
_MONITORING: Final = "/recordings/heatSources/total/energyMonitoring/"
ICOM_HEAT_PUMP_SERIES: Final = tuple(
    Series(
        f"monitoring_total_{_KINDS[kind][0]}",
        f"{_MONITORING}{kind}",
        "total",
        kind,
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_ICOM_HEAT_PUMP,
        minute_sums=True,
    )
    for kind in ("outputProduced", "compressor", "eheater")
)
# L-09: an iCom system on the CAN bus records its outdoor temperature under
# the path of its CAN reading (``/system/sensors/outdoorTemperatures/t1``),
# not under the one of an EMS system; read from the cloud for an iCom
# gateway that shows that reading (``gating``), as sums with a sample count
# like the other outdoor temperature.
REQUIRES_ICOM_CAN: Final = "icom_can"
CAN_OUTDOOR_KEY: Final = "can_outdoor_temperature"
CAN_OUTDOOR_SERIES: Final = Series(
    CAN_OUTDOOR_KEY,
    "/recordings/system/sensors/outdoorTemperatures/t1",
    None,
    "outdoor",
    Quantity.TEMPERATURE,
    cloud_only=True,
    requires=REQUIRES_ICOM_CAN,
)
# Every iCom gateway (heat pump or boiler): the solar yield of the first
# solar circuit, as samples of the mean like the energy monitoring.
REQUIRES_ICOM: Final = "icom"
SOLAR_YIELD: Final = Series(
    "sc1_solar_yield",
    "/recordings/solarCircuits/sc1/solarYield",
    None,
    "solarYield",
    Quantity.ENERGY,
    cloud_only=True,
    requires=REQUIRES_ICOM,
    watt=True,
    missing_unit_watt=True,
)
# A WDDW2 water heater (``gating.wddw2_plant``): its electricity, its gas
# (energy or volume, as the first answer taken names it) and its hot water.
REQUIRES_WDDW2: Final = "wddw2"
WDDW2_GAS: Final = "hs1_sensor_gas"
WDDW2_GAS_VOLUME: Final = "hs1_sensor_gas_volume"
WDDW2_WATER: Final = "dhw1_sensor_water"
_WDDW2_GAS_PATH: Final = "/recordings/heatSources/hs1/sensor/gas"
WDDW2_SERIES: Final = (
    Series(
        "hs1_sensor_electricity",
        "/recordings/heatSources/hs1/sensor/electricity",
        None,
        "sensor_electricity",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_WDDW2,
    ),
    Series(
        WDDW2_GAS,
        _WDDW2_GAS_PATH,
        None,
        "sensor_gas",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_WDDW2,
        unit_required=True,
    ),
    Series(
        WDDW2_GAS_VOLUME,
        _WDDW2_GAS_PATH,
        None,
        "sensor_gas",
        Quantity.GAS,
        cloud_only=True,
        requires=REQUIRES_WDDW2,
        unit_required=True,
        variant_of=WDDW2_GAS,
    ),
    Series(
        WDDW2_WATER,
        "/recordings/dhwCircuits/dhw1/sensor/water",
        None,
        "sensor_water",
        Quantity.VOLUME,
        cloud_only=True,
        requires=REQUIRES_WDDW2,
    ),
)
# Further spellings a series takes besides those of its quantity.
_SERIES_UNITS: Final[dict[str, dict[str, float]]] = {
    WDDW2_WATER: {
        "gal": _US_GALLON,
        "gal (US)": _US_GALLON,
        "US gal": _US_GALLON,
    },
}
CLOUD_ONLY: Final = (
    Series(
        "water",
        "/recordings/swCircuits/sw1/sensor/water",
        None,
        "water",
        Quantity.VOLUME,
        cloud_only=True,
        requires=REQUIRES_SOFTENER,
    ),
    Series(
        "ch_actual_power",
        "/recordings/heatSources/actualCHPower",
        "ch",
        "actual_power",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_BOILER,
    ),
    Series(
        "dhw_actual_power",
        "/recordings/heatSources/actualDHWPower",
        "dhw",
        "actual_power",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_BOILER,
    ),
    # The boiler's total energy (heating and hot water together).
    Series(
        "total_actual_power",
        "/recordings/heatSources/actualPower",
        "total",
        "actual_power",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_BOILER,
    ),
    Series(
        "total_consumed",
        "/recordings/heatSources/total/energyMonitoring/consumedEnergy",
        "total",
        "consumed",
        Quantity.ENERGY,
        cloud_only=True,
        requires=REQUIRES_BOILER,
        minute_sums=True,
        icom_heat_pump_too=True,
    ),
    *ICOM_HEAT_PUMP_SERIES,
    SOLAR_YIELD,
    CAN_OUTDOOR_SERIES,
    *WDDW2_SERIES,
)
# A hybrid system's heat pump keeps recordings of its own under its heat
# source: heat and compressor per total, heating and hot water (it has no
# electric heater). The gateway's energy series then count the boiler. The
# local data port names these paths for the heat sources hs2 to hs6; they
# are read (local, else cloud) only for a hybrid system whose heat pump
# reports counters of its own under that heat source (``gating``).
REQUIRES_HEAT_PUMP: Final = "heat_pump_source"
HEAT_SOURCE_IDS: Final = ("hs2", "hs3", "hs4", "hs5", "hs6")
HEAT_SOURCE_MODES: Final = ("total", "ch", "dhw")
HEAT_SOURCE_KINDS: Final = ("outputProduced", "compressor")


def heat_source_path(source: str, mode: str, kind: str) -> str:
    return f"{PREFIX}/heatSources/{source}/emon/{mode}/{kind}"


def _heat_source_series() -> tuple[Series, ...]:
    found = []
    for source in HEAT_SOURCE_IDS:
        for mode in HEAT_SOURCE_MODES:
            for kind in HEAT_SOURCE_KINDS:
                slug, quantity = _KINDS[kind]
                found.append(
                    Series(
                        f"{source}_{mode}_{slug}",
                        heat_source_path(source, mode, kind),
                        mode,
                        kind,
                        quantity,
                        requires=REQUIRES_HEAT_PUMP,
                        heat_source=source,
                    )
                )
    return tuple(found)


HEAT_SOURCE_SERIES: Final = _heat_source_series()
# The room temperature of each heating circuit and the hot water temperature
# of each hot water circuit, recorded as sums with a sample count like the
# outdoor temperature. Read (local, else cloud) only for a circuit whose
# reading the plant shows (``gating.circuit_keys``).
HEATING_CIRCUIT_IDS: Final = tuple(f"hc{index}" for index in range(1, 9))
DHW_CIRCUIT_IDS: Final = tuple(f"dhw{index}" for index in range(1, 5))
ROOM_TEMPERATURE: Final = "room_temperature"
HOT_WATER_TEMPERATURE: Final = "hot_water_temperature"


def _circuit_series() -> tuple[Series, ...]:
    return (
        *(
            Series(
                f"{circuit}_{ROOM_TEMPERATURE}",
                f"{PREFIX}/heatingCircuits/{circuit}/roomtemperature",
                None,
                ROOM_TEMPERATURE,
                Quantity.TEMPERATURE,
                circuit=circuit,
            )
            for circuit in HEATING_CIRCUIT_IDS
        ),
        *(
            Series(
                f"{circuit}_actual_temperature",
                f"{PREFIX}/dhwCircuits/{circuit}/actualTemp",
                None,
                HOT_WATER_TEMPERATURE,
                Quantity.TEMPERATURE,
                circuit=circuit,
            )
            for circuit in DHW_CIRCUIT_IDS
        ),
    )


CIRCUIT_SERIES: Final = _circuit_series()
ALL_SERIES: Final = (*SERIES, *CLOUD_ONLY, *HEAT_SOURCE_SERIES, *CIRCUIT_SERIES)
# A variant shares its path; the path names the series it stands in for.
BY_PATH: Final = {item.path: item for item in ALL_SERIES if item.variant_of is None}
BY_KEY: Final = {item.key: item for item in ALL_SERIES}


def gas_series(unit: object) -> Series:
    """The variant of a WDDW2's gas series an answer in ``unit`` belongs to:
    by volume for m³ or ft³, else by energy."""
    if isinstance(unit, str) and unit.strip() in UNITS[Quantity.GAS]:
        return BY_KEY[WDDW2_GAS_VOLUME]
    return BY_KEY[WDDW2_GAS]


def reading_path(series: Series) -> str:
    """The reading a series records (its path without ``/recordings``)."""
    return series.path.removeprefix(PREFIX)


def electricity_parts(mode: str) -> tuple[str, str]:
    """The series keys whose sum is the electricity of a mode."""
    return f"{mode}_compressor", f"{mode}_eheater"


def kind_slug(kind: str) -> str | None:
    """The slug of a kind of energy path (``outputProduced`` is ``heat``)."""
    found = _KINDS.get(kind)
    return found[0] if found is not None else None


# kWh in any case (``KWh``, ``kwh``, ``KWH``); every other unit only as the
# unit table writes it (``mWh`` would be a thousandth of a watt-hour).
_ENERGY_ANY_CASE: Final[dict[str, float]] = {"kwh": 1.0}
# The mean of samples of power in kW times hours is energy in kWh: taken only
# for a series kept as samples of the mean (``minute_sums``) behind an iCom
# gateway, whose energy monitoring is read that way whatever its unit.
_MEAN_POWER: Final[dict[str, float]] = {"kw": 1.0}
# The mean of samples in W (a series with ``watt``), any case.
_WATT: Final = frozenset({"w"})


def unit_missing(unit: object) -> bool:
    """An answer without a unit: none at all, empty or blanks only."""
    return unit is None or (isinstance(unit, str) and not unit.strip())


def unit_factor(
    quantity: Quantity, unit: str | None, *, mean_power: bool = False
) -> float | None:
    """The factor to this module's unit, or None for an unknown unit.

    ``mean_power``: the series is kept as samples of the mean power behind an
    iCom gateway, so a unit of power (kW) is taken as well. An energy answer
    without a unit (``unit_missing``) is taken as kWh (as kW for samples of
    the mean power); an explicit unknown unit is not taken.
    """
    table = UNITS[quantity]
    if unit in table:
        return table[unit]
    if quantity is Quantity.TEMPERATURE:
        # Every spelling of degrees Celsius, also in another letter case.
        return 1.0 if TEMPERATURE_UNITS.get(unit or "") == "°C" else None
    if quantity is not Quantity.ENERGY:
        return None
    if unit_missing(unit):
        return 1.0
    if not isinstance(unit, str):
        return None
    text = unit.strip()
    if text in table:
        return table[text]
    folded = text.casefold()
    if folded in _ENERGY_ANY_CASE:
        return _ENERGY_ANY_CASE[folded]
    if mean_power and folded in _MEAN_POWER:
        return _MEAN_POWER[folded]
    return None


def mean_samples(series: Series, *, icom: bool = False) -> bool:
    """Whether a series' answer holds samples of the mean (``parse.mean_form``):
    a series kept that way (``minute_sums``) on every gateway, and every
    energy series behind an iCom gateway, the boiler's as well. A K30, K40 or
    other gateway keeps its energy sums as they are."""
    return series.minute_sums or (icom and series.quantity is Quantity.ENERGY)


def unit_assumed(series: Series, unit: object) -> bool:
    """An energy answer without a unit, taken as kWh (``unit_factor``); never
    a series that needs its unit (``unit_required``)."""
    return (
        series.quantity is Quantity.ENERGY
        and not series.unit_required
        and not series.missing_unit_watt
        and unit_missing(unit)
    )


def series_unit_factor(
    series: Series, unit: str | None, *, icom: bool = False
) -> float | None:
    """The factor of a series' answer in ``unit``, or None for a unit it
    does not take. ``icom``: the answer comes from an iCom gateway, whose
    energy series are samples of the mean power (kW is taken as well); never
    for a K30, K40 or other gateway."""
    if series.missing_unit_watt and unit_missing(unit):
        # S-44: the solar yield of an iCom gateway without a unit is in W;
        # elsewhere its scale is unknown.
        return 0.001 if icom else None
    if series.unit_required and unit_missing(unit):
        # Without a unit the scale (W or kW) or the kind is unknown.
        return None
    if (
        series.watt
        and icom
        and isinstance(unit, str)
        and unit.strip().casefold() in _WATT
    ):
        return 0.001
    extra = _SERIES_UNITS.get(series.key)
    if extra is not None and isinstance(unit, str) and unit.strip() in extra:
        return extra[unit.strip()]
    return unit_factor(
        series.quantity, unit, mean_power=icom and mean_samples(series, icom=icom)
    )
