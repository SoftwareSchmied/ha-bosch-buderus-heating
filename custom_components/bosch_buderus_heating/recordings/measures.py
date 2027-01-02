"""What the period entities show, and their names.

A measure is one recorded series, or the electricity of a mode as the sum
of its compressor and heater series (the plant records no electricity of
its own). Each measure has five periods; the solar yield also has today
(L-42, the day still running, disabled by default). Its value comes from the plant's
recording first (local, then cloud) and from the integration's own counters
when no recording is there; only the heat per mode (heating, hot water)
comes from the counters first: the plant leaves the hours with negative
energy (a defrost that takes heat back from the hot water) out of its
hourly recording, so its hot water (and heating plus hot water against the
total) is too high on a day with defrosts, while the counters net them (P77).
Energy measures with a counter have a second, disabled entity with the other
method to compare.

The heat pump's own series of a hybrid system (``heat_source``) have
measures, with the compressor alone as their electricity, but no entities:
the performance factors use them (``RecordingsView``), and the import
names their statistics.

The series of a heat pump behind an iCom gateway (``monitoring_total_...``)
have the measures of the total (heat, compressor, heater and their sum as
electricity) without a counter of the integration: no *(calculated)*
companion. Their environmental energy (X113) is the heat minus that
electricity, calculated, disabled by default like the parts. The consumed
energy of the energy monitoring is a measure of its own there
(``total_consumed``, disabled by default): it is never a part of the
electricity, so nothing is counted twice. A series read for the diagnostics
only has no measure.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from ..i18n import localize
from .periods import STANDARD_PERIODS, Period
from .series import (
    BY_KEY,
    CAN_OUTDOOR_KEY,
    HOT_WATER_TEMPERATURE,
    ICOM_HEAT_PUMP_SERIES,
    MODES,
    REQUIRES_ICOM_HEAT_PUMP,
    ROOM_TEMPERATURE,
    Quantity,
    Series,
    kind_slug,
    reading_path,
)

RECORDING: Final = "recording"
CALCULATED: Final = "calculated"
# The heat pump's environmental energy: its heat minus its compressor.
ENVIRONMENTAL: Final = "environmental"
_COUNTER_PATH: Final = {
    "total": "totalConsumption",
    "ch": "chConsumption",
    "dhw": "dhwConsumption",
    "cooling": "coolingConsumption",
    "pool": "poolConsumption",
}
_LEGACY: Final = {
    ("total", "heat"): "gateway:total_heat_produced",
    ("ch", "heat"): "gateway:heating_heat_produced",
    ("dhw", "heat"): "gateway:hot_water_heat_produced",
    ("total", "electricity"): "gateway:total_electricity",
    ("ch", "electricity"): "gateway:heating_electricity",
    ("dhw", "electricity"): "gateway:hot_water_electricity",
}
# The device and name group of an entity, as for the matching counter.
ANCHOR_ENERGY: Final = "/heatSources/emon/totalConsumption"
ANCHOR_OUTDOOR: Final = "/system/sensors/temperatures/outdoor_t1"
ANCHOR_SUPPLY: Final = "/heatSources/actualSupplyTemperature"
ANCHOR_STARTS: Final = "/heatSources/numberOfStarts"
ANCHOR_WORKING: Final = "/heatSources/workingTime/totalSystem"
# The consumption of a WDDW2 water heater.
_WDDW2_KINDS: Final = frozenset({"sensor_electricity", "sensor_gas", "sensor_water"})
# The solar yield of the first solar circuit (iCom): the solar circuit's device.
SOLAR_CIRCUIT_YIELD: Final = "sc1_solar_yield"
# The first reading of a softener circuit: its device and name group.
ANCHOR_SOFTENER: Final = "/swCircuits/sw1/sensor/saltLevel"


class Statistic(StrEnum):
    CHANGE = "change"
    MEAN = "mean"


@dataclass(frozen=True, slots=True)
class Counter:
    """The integration's own entity a value can be calculated from:
    unique ID suffixes after ``<gateway>:`` (the first registered one is
    used) and the statistic taken over the period."""

    suffixes: tuple[str, ...]
    statistic: Statistic


@dataclass(frozen=True, slots=True)
class Measure:
    key: str
    mode: str | None
    kind: str
    quantity: Quantity
    parts: tuple[str, ...]
    path_id: str
    counter: Counter | None
    primary: str
    # The heat source of the heat pump's own series (``hs2``), else None.
    heat_source: str | None = None
    # The circuit of a circuit's temperature (``hc1``, ``dhw1``), else None.
    circuit: str | None = None

    @property
    def mean(self) -> bool:
        return self.quantity is Quantity.TEMPERATURE

    @property
    def anchor(self) -> str:
        if (
            self.circuit is not None
            or self.key in (SOLAR_CIRCUIT_YIELD, CAN_OUTDOOR_KEY)
            or self.kind in _WDDW2_KINDS
        ) and self.key in BY_KEY:
            # The circuit's or the water heater's own reading: its device and
            # name group.
            return reading_path(BY_KEY[self.key])
        if self.kind == "outdoor":
            return ANCHOR_OUTDOOR
        if self.kind == "supply":
            return ANCHOR_SUPPLY
        if self.kind == "starts":
            return ANCHOR_STARTS
        if self.kind == "working_time":
            return ANCHOR_WORKING
        if self.kind == "water":
            return ANCHOR_SOFTENER
        if self.kind in ("actual_power", "consumed"):
            # Boilers and older firmware have no energy monitoring.
            return ANCHOR_SUPPLY
        return ANCHOR_ENERGY

    def derived_from(self) -> list[str]:
        return [BY_KEY[part].path for part in self.parts if part in BY_KEY]

    @property
    def methods(self) -> tuple[str, ...]:
        """The primary method first; the comparison one for energy counters."""
        if self.counter is None or self.quantity is not Quantity.ENERGY:
            return (self.primary,)
        other = CALCULATED if self.primary == RECORDING else RECORDING
        return (self.primary, other)


@dataclass(frozen=True, slots=True)
class EntitySpec:
    """One period entity: its measure, period and the method in its name."""

    measure: Measure
    period: Period
    method: str

    @property
    def key(self) -> str:
        suffix = ":calculated" if self.method == CALCULATED else ""
        return f"{self.measure.path_id}:{self.period.value}{suffix}"

    @property
    def primary(self) -> bool:
        return self.method == self.measure.primary

    @property
    def enabled_default(self) -> bool:
        return self.primary and self.measure.key in _ENABLED


# The measures whose primary entities are enabled by default.
_ENABLED: Final = frozenset(
    {
        "total_heat",
        "total_electricity",
        "monitoring_total_heat",
        "monitoring_total_electricity",
        # A hybrid system's heat pump: its own heat and electricity.
        "hs2_total_heat",
        "hs2_total_compressor",
        # X113 (decision B): an iCom heat pump's compressor and heater
        # electricity and its environmental energy (calculated).
        "monitoring_total_compressor",
        "monitoring_total_eheater",
        "monitoring_total_environmental",
    }
)
# The electricity of a heat pump behind an iCom gateway: compressor and heater.
_MONITORING_ELECTRICITY: Final = "monitoring_total_electricity"
# X113: its heat, its compressor and its environmental energy (calculated).
_MONITORING_HEAT: Final = "monitoring_total_heat"
_MONITORING_COMPRESSOR: Final = "monitoring_total_compressor"
_MONITORING_ENVIRONMENTAL: Final = "monitoring_total_environmental"


def _kind_slug(series: Series) -> str:
    if series.requires == REQUIRES_ICOM_HEAT_PUMP:
        return kind_slug(series.kind) or series.kind
    if series.heat_source is not None:
        return series.key.removeprefix(f"{series.heat_source}_{series.mode}_")
    if series.mode:
        return series.key.removeprefix(f"{series.mode}_")
    if series.kind in (
        "outdoor",
        "supply",
        ROOM_TEMPERATURE,
        HOT_WATER_TEMPERATURE,
        *_WDDW2_KINDS,
    ):
        return series.kind
    if series.kind == "solarYield":
        # The solar yield of a solar circuit (iCom).
        return "solar"
    return series.key


def _counter(mode: str | None, kind: str) -> Counter | None:
    if kind == "outdoor":
        return Counter(("gateway:outdoor_temperature",), Statistic.MEAN)
    if kind == "supply":
        return Counter(("gateway:supply_temperature",), Statistic.MEAN)
    if mode is None:
        return None
    if kind == "starts":
        suffixes = [f"heatSources:numberOfStarts:{mode}"]
        if mode == "total":
            suffixes.append("heatSources:numberOfStarts")
        return Counter(tuple(suffixes), Statistic.CHANGE)
    if kind == "working_time":
        if mode != "total":
            return None
        return Counter(("heatSources:workingTime:totalSystem",), Statistic.CHANGE)
    path = _COUNTER_PATH.get(mode)
    if path is None or kind not in ("heat", "compressor", "eheater", "electricity"):
        return None
    legacy = _LEGACY.get((mode, kind))
    if legacy is not None:
        return Counter((legacy,), Statistic.CHANGE)
    part = {"heat": "outputProduced", "electricity": "total_electricity"}.get(
        kind, kind
    )
    return Counter((f"heatSources:emon:{path}:{part}",), Statistic.CHANGE)


# L-09: the outdoor temperature of a CAN system is its own reading's mean.
_CAN_OUTDOOR_COUNTER: Final = Counter(
    ("system:sensors:outdoorTemperatures:t1",), Statistic.MEAN
)


def _path_id(path: str) -> str:
    return path.removeprefix("/recordings/").replace("/", ":")


def _series_path_id(series: Series) -> str:
    """A variant under the same path (gas by volume) has entities of its own."""
    found = _path_id(series.path)
    if series.variant_of is not None:
        return f"{found}:{series.quantity.value}"
    return found


def measures(available: Iterable[str]) -> tuple[Measure, ...]:
    """The measures of the available series keys."""
    keys = set(available)
    found: list[Measure] = []
    for key in sorted(keys):
        series = BY_KEY.get(key)
        if series is None or series.diagnostic:
            continue
        kind = _kind_slug(series)
        if series.heat_source is not None:
            found.append(
                Measure(
                    key,
                    series.mode,
                    kind,
                    series.quantity,
                    (key,),
                    _series_path_id(series),
                    None,
                    RECORDING,
                    series.heat_source,
                )
            )
            continue
        if series.circuit is not None:
            # A circuit's temperature: no counter of the integration.
            found.append(
                Measure(
                    key,
                    None,
                    kind,
                    series.quantity,
                    (key,),
                    _series_path_id(series),
                    None,
                    RECORDING,
                    circuit=series.circuit,
                )
            )
            continue
        primary = (
            CALCULATED if kind == "heat" and series.mode in ("ch", "dhw") else RECORDING
        )
        found.append(
            Measure(
                key,
                series.mode,
                kind,
                series.quantity,
                (key,),
                _series_path_id(series),
                None
                if series.requires == REQUIRES_ICOM_HEAT_PUMP
                else _CAN_OUTDOOR_COUNTER
                if key == CAN_OUTDOOR_KEY
                else _counter(series.mode, kind),
                primary,
            )
        )
    monitoring = tuple(
        item.key
        for item in ICOM_HEAT_PUMP_SERIES
        if item.kind in ("compressor", "eheater") and item.key in keys
    )
    if monitoring:
        found.append(
            Measure(
                _MONITORING_ELECTRICITY,
                "total",
                "electricity",
                Quantity.ENERGY,
                monitoring,
                "heatSources:total:energyMonitoring:electricity",
                None,
                RECORDING,
            )
        )
    if _MONITORING_HEAT in keys and _MONITORING_COMPRESSOR in monitoring:
        # X113: its environmental energy, the heat minus the electricity
        # (compressor and heater, as that measure counts them).
        found.append(
            Measure(
                _MONITORING_ENVIRONMENTAL,
                "total",
                ENVIRONMENTAL,
                Quantity.ENERGY,
                (_MONITORING_HEAT, *monitoring),
                "heatSources:total:energyMonitoring:environmentalEnergy",
                None,
                CALCULATED,
            )
        )
    for mode in MODES:
        if f"{mode}_electricity" in keys:
            continue
        parts = tuple(
            part for part in (f"{mode}_compressor", f"{mode}_eheater") if part in keys
        )
        if not parts:
            continue
        found.append(
            Measure(
                f"{mode}_electricity",
                mode,
                "electricity",
                Quantity.ENERGY,
                parts,
                f"heatSources:emon:{mode}:electricity",
                _counter(mode, "electricity"),
                RECORDING,
            )
        )
    # The heat pump's environmental energy: its heat minus its compressor.
    for key in sorted(keys):
        series = BY_KEY.get(key)
        if (
            series is None
            or series.heat_source is None
            or series.kind != "outputProduced"
            or series.mode is None
        ):
            continue
        source, mode = series.heat_source, series.mode
        compressor = f"{source}_{mode}_compressor"
        if compressor not in keys:
            continue
        found.append(
            Measure(
                f"{source}_{mode}_{ENVIRONMENTAL}",
                mode,
                ENVIRONMENTAL,
                Quantity.ENERGY,
                (key, compressor),
                f"heatSources:{source}:emon:{mode}:environmentalEnergy",
                None,
                CALCULATED,
                source,
            )
        )
    # The heat pump's own electricity: its compressor (it has no heater).
    for key in sorted(keys):
        series = BY_KEY.get(key)
        if (
            series is None
            or series.heat_source is None
            or series.kind != "compressor"
            or series.mode is None
        ):
            continue
        source, mode = series.heat_source, series.mode
        found.append(
            Measure(
                f"{source}_{mode}_electricity",
                mode,
                "electricity",
                Quantity.ENERGY,
                (key,),
                f"heatSources:{source}:emon:{mode}:electricity",
                None,
                RECORDING,
                source,
            )
        )
    return tuple(found)


def direct_electricity(measure: Measure) -> bool:
    """The plant's own electricity series (``emon/<mode>/electricity``), not
    a sum of parts: the boiler's auxiliary electricity (a heat pump answers
    404 there)."""
    series = BY_KEY.get(measure.key)
    return (
        measure.kind == "electricity"
        and measure.parts == (measure.key,)
        and series is not None
        and series.kind == "electricity"
    )


def boiler_measure(measure: Measure) -> bool:
    """A measure that counts the boiler: its burner or its own electricity."""
    return measure.kind == "burner" or direct_electricity(measure)


# P15.10: the heat pump's own values of a hybrid system: its heat, its
# compressor and the environmental energy (calculated), for these periods.
HEAT_PUMP_KINDS: Final = ("heat", "compressor", ENVIRONMENTAL)
HEAT_PUMP_PERIODS: Final = (
    Period.CURRENT_MONTH,
    Period.PREVIOUS_MONTH,
    Period.CURRENT_YEAR,
)


# X112: the modes whose gateway heat is the boiler's on a hybrid system.
BOILER_HEAT_MODES: Final = ("total", "ch", "dhw")
_GATEWAY_EMON: Final = "/recordings/heatSources/emon/"


def boiler_heat(measure: Measure) -> bool:
    """X112: the gateway's heat of total, heating or hot water (its own
    recording or the counter behind it). On a hybrid system it is the
    boiler's heat; the heat pump's own heat is recorded under its heat
    source, and the energy monitoring of an iCom gateway counts the heat
    pump."""
    return (
        measure.kind == "heat"
        and measure.heat_source is None
        and measure.mode in BOILER_HEAT_MODES
        and all(
            part in BY_KEY and BY_KEY[part].path.startswith(_GATEWAY_EMON)
            for part in measure.parts
        )
    )


def _periods(measure: Measure) -> tuple[Period, ...]:
    if measure.heat_source is None:
        if measure.kind == "solar":
            # L-42: the solar yield of the day still running, too.
            return (*STANDARD_PERIODS, Period.TODAY)
        return STANDARD_PERIODS
    if measure.kind not in HEAT_PUMP_KINDS:
        return ()  # its electricity is the compressor: no second entity
    return HEAT_PUMP_PERIODS


def entity_specs(items: Iterable[Measure]) -> tuple[EntitySpec, ...]:
    """The period entities; the heat pump's own series of a hybrid system
    have them for its heat, compressor and environmental energy (P15.10)."""
    return tuple(
        EntitySpec(measure, period, method)
        for measure in items
        for period in _periods(measure)
        for method in measure.methods
    )


# ------------------------------------------------------------------ names
def _mode_name(language: str, mode: str) -> str:
    if mode == "total":
        return localize(language, "Gesamt", "Total")
    if mode == "ch":
        return localize(language, "Heizung", "Heating")
    if mode == "dhw":
        return localize(language, "Warmwasser", "Hot water")
    if mode == "cooling":
        return localize(language, "Kühlung", "Cooling")
    if mode == "pool":
        return localize(language, "Pool", "Pool")
    return localize(language, "Lüftung", "Ventilation")


def _kind_name(language: str, measure: Measure) -> str:
    kind = measure.kind
    if kind == "heat" and measure.mode == "cooling":
        return localize(language, "Erzeugte Kühlenergie", "Cooling energy produced")
    if kind == "heat":
        return localize(language, "Erzeugte Wärme", "Heat produced")
    if kind == "compressor":
        return localize(language, "Strom Verdichter", "Compressor electricity")
    if kind == "eheater":
        return localize(language, "Strom Heizstab", "Electric heater electricity")
    if kind == ENVIRONMENTAL:
        return localize(language, "Umweltenergie", "Environmental energy")
    if kind == "electricity" and direct_electricity(measure):
        return localize(language, "Kessel-Hilfsstrom", "Boiler auxiliary electricity")
    if kind == "electricity":
        return localize(language, "Strom", "Electricity")
    if kind == "burner":
        return localize(language, "Brennerenergie", "Burner energy")
    if kind == "solar":
        return localize(language, "Solarertrag", "Solar yield")
    if kind == "ventilation":
        return localize(language, "Energie Lüftung", "Ventilation energy")
    if kind == "heat_recovered":
        return localize(language, "Rückgewonnene Wärme", "Heat recovered")
    if kind == "actual_power":
        return localize(language, "Energie Kessel", "Boiler energy")
    if kind == "consumed":
        return localize(language, "Verbrauchte Energie", "Energy consumed")
    if kind in ("water", "sensor_water"):
        return localize(language, "Wasserverbrauch", "Water consumption")
    if kind == "sensor_electricity":
        return localize(language, "Stromverbrauch", "Electricity consumption")
    if kind == "sensor_gas":
        return localize(language, "Gasverbrauch", "Gas consumption")
    if kind == "starts":
        return localize(language, "Starts", "Starts")
    if kind == "working_time":
        return localize(language, "Laufzeit", "Working time")
    if kind == "outdoor":
        return localize(
            language, "Außentemperatur (Mittel)", "Outdoor temperature (mean)"
        )
    if kind == ROOM_TEMPERATURE:
        return localize(language, "Raumtemperatur (Mittel)", "Room temperature (mean)")
    if kind == HOT_WATER_TEMPERATURE:
        return localize(language, "Temperatur (Mittel)", "Temperature (mean)")
    return localize(language, "Vorlauftemperatur (Mittel)", "Supply temperature (mean)")


def measure_name(language: str, measure: Measure, *, boiler: bool = False) -> str:
    """The name of a measure; ``boiler``: the gateway's heat of a hybrid
    system (``boiler_heat``), named after the boiler (X112)."""
    kind = _kind_name(language, measure)
    if measure.mode is None or measure.kind in ("solar", "ventilation"):
        return kind
    name = f"{_mode_name(language, measure.mode)} \N{EN DASH} {kind}"
    if measure.heat_source is not None:
        pump = localize(language, "Wärmepumpe", "Heat pump")
        return f"{pump} \N{EN DASH} {name}"
    if boiler and boiler_heat(measure):
        return f"{localize(language, 'Kessel', 'Boiler')} \N{EN DASH} {name}"
    return name


def _recorded(language: str, period: Period) -> str:
    if period is Period.TODAY:
        return localize(
            language,
            "{name} heute (Anlagenaufzeichnung)",
            "{name} today (system recording)",
        )
    if period is Period.YESTERDAY:
        return localize(
            language,
            "{name} gestern (Anlagenaufzeichnung)",
            "{name} yesterday (system recording)",
        )
    if period is Period.PREVIOUS_MONTH:
        return localize(
            language,
            "{name} Vormonat (Anlagenaufzeichnung)",
            "{name} previous month (system recording)",
        )
    if period is Period.PREVIOUS_YEAR:
        return localize(
            language,
            "{name} Vorjahr (Anlagenaufzeichnung)",
            "{name} previous year (system recording)",
        )
    if period is Period.CURRENT_MONTH:
        return localize(
            language,
            "{name} aktueller Monat (Anlagenaufzeichnung)",
            "{name} this month (system recording)",
        )
    return localize(
        language,
        "{name} aktuelles Jahr (Anlagenaufzeichnung)",
        "{name} this year (system recording)",
    )


def _calculated(language: str, period: Period) -> str:
    if period is Period.TODAY:
        return localize(
            language, "{name} heute (berechnet)", "{name} today (calculated)"
        )
    if period is Period.YESTERDAY:
        return localize(
            language, "{name} gestern (berechnet)", "{name} yesterday (calculated)"
        )
    if period is Period.PREVIOUS_MONTH:
        return localize(
            language,
            "{name} Vormonat (berechnet)",
            "{name} previous month (calculated)",
        )
    if period is Period.PREVIOUS_YEAR:
        return localize(
            language, "{name} Vorjahr (berechnet)", "{name} previous year (calculated)"
        )
    if period is Period.CURRENT_MONTH:
        return localize(
            language,
            "{name} aktueller Monat (berechnet)",
            "{name} this month (calculated)",
        )
    return localize(
        language,
        "{name} aktuelles Jahr (berechnet)",
        "{name} this year (calculated)",
    )


def entity_name(language: str, spec: EntitySpec, *, boiler: bool = False) -> str:
    template = (
        _calculated(language, spec.period)
        if spec.method == CALCULATED
        else _recorded(language, spec.period)
    )
    return template.format(name=measure_name(language, spec.measure, boiler=boiler))


def _circuit_name(language: str, measure: Measure) -> str:
    """The circuit of a circuit's temperature (``Heating circuit 1``); the
    entities take it from their device's name group instead."""
    circuit = measure.circuit or ""
    if circuit.startswith("hc"):
        group = localize(language, "Heizkreis", "Heating circuit")
        return f"{group} {circuit.removeprefix('hc')}"
    group = localize(language, "Warmwasser", "Hot water")
    return f"{group} {circuit.removeprefix('dhw')}"


def statistic_name(language: str, series: Series, *, boiler: bool = False) -> str:
    """The name of a series' statistic in the statistics and energy views;
    ``boiler``: as in ``measure_name``."""
    measure = measures((series.key,))[0]
    name = measure_name(language, measure, boiler=boiler)
    if measure.circuit is not None:
        name = f"{_circuit_name(language, measure)} \N{EN DASH} {name}"
    return localize(
        language, "{name} (Anlagenaufzeichnung)", "{name} (system recording)"
    ).format(name=name)
