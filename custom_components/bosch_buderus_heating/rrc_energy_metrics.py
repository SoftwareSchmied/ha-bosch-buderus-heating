"""P14.3: calculated values from the energy history of a room controller.

Pure functions without Home Assistant: the periods, the history values a
calculated value needs and its formula. The history values are expected to
be kWh; a ratio does not depend on the unit as long as all values share it.

- COP of a period and category: the heat pump's heat over its electricity,
  sums over the period. The electric heater and solar do not count. Less
  than ``MIN_ELECTRICITY_KWH`` or a ratio above ``MAX_COP`` gives no value but
  a reason; a missing electricity value is never replaced by 1.
- Boiler efficiency: the boiler's heat over its fuel plus its auxiliary
  electricity, in percent. A family of controllers decides whether solar
  heat counts and whether the value is capped (``EfficiencyFamily``). Less
  than ``MIN_FUEL_KWH`` of fuel gives no value.
- Heat split of a hybrid system: the boiler's heat, the heat pump's
  electricity, the environmental energy (heat pump heat less its
  electricity, also below zero) and solar; the state is the heat pump's
  share (electricity plus environmental energy) of their total.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Literal

type Kind = Literal["cop", "boiler_efficiency", "heat_split"]
# The sum of each history value in a period; None without a recorded row.
type PeriodSums = Mapping[str, float | None]

PERIODS: Final = ("current_month", "previous_month", "current_year", "previous_year")
MIN_ELECTRICITY_KWH: Final = 0.1
MAX_COP: Final = 15.0
MIN_FUEL_KWH: Final = 0.1
MIN_TOTAL_KWH: Final = 0.1

HISTORY_LOADING: Final = "history_loading"
NO_DATA: Final = "no_data"
TOO_LITTLE_ELECTRICITY: Final = "too_little_electricity"
IMPLAUSIBLE: Final = "implausible"
TOO_LITTLE_FUEL: Final = "too_little_fuel"
TOO_LITTLE_HEAT: Final = "too_little_heat"
UNIT_BASIS: Final = "kwh_expected"

HEAT_PUMP_HEAT: Final = (
    "heat_pump_heat_heating",
    "heat_pump_heat_hot_water",
    "heat_pump_cooling_produced",
)
HEAT_PUMP_ELECTRICITY: Final = (
    "heat_pump_electricity_heating",
    "heat_pump_electricity_hot_water",
    "heat_pump_electricity_cooling",
)
ELECTRIC_HEATER: Final = ("electric_heater_heating", "electric_heater_hot_water")
BOILER_HEAT: Final = ("boiler_heat_heating", "boiler_heat_hot_water")
FUEL: Final = ("gas_heating", "gas_hot_water")
BOILER_ELECTRICITY: Final = (
    "boiler_electricity_heating",
    "boiler_electricity_hot_water",
)
SOLAR: Final = ("solar_electricity_produced",)


@dataclass(frozen=True, slots=True)
class Inputs:
    """The history values of one calculated value: what is divided, what it
    is divided by, and what is added to the divisor or only shown."""

    produced: tuple[str, ...]
    used: tuple[str, ...]
    extra: tuple[str, ...] = ()


# COP: heat, electricity, electric heater (shown only).
COP_INPUTS: Final[Mapping[str, Inputs]] = {
    "total": Inputs(HEAT_PUMP_HEAT, HEAT_PUMP_ELECTRICITY, ELECTRIC_HEATER),
    "heating": Inputs(
        ("heat_pump_heat_heating",),
        ("heat_pump_electricity_heating",),
        ("electric_heater_heating",),
    ),
    "hot_water": Inputs(
        ("heat_pump_heat_hot_water",),
        ("heat_pump_electricity_hot_water",),
        ("electric_heater_hot_water",),
    ),
    "cooling": Inputs(
        ("heat_pump_cooling_produced",), ("heat_pump_electricity_cooling",)
    ),
}
# Boiler efficiency: heat, fuel, auxiliary electricity.
EFFICIENCY_INPUTS: Final[Mapping[str, Inputs]] = {
    "total": Inputs(BOILER_HEAT, FUEL, BOILER_ELECTRICITY),
    "heating": Inputs(
        ("boiler_heat_heating",), ("gas_heating",), ("boiler_electricity_heating",)
    ),
    "hot_water": Inputs(
        ("boiler_heat_hot_water",),
        ("gas_hot_water",),
        ("boiler_electricity_hot_water",),
    ),
}
SPLIT_SLUGS: Final = (*BOILER_HEAT, *HEAT_PUMP_HEAT, *HEAT_PUMP_ELECTRICITY, *SOLAR)
# Every history value a calculated value reads.
SLUGS: Final = tuple(
    dict.fromkeys(
        (
            *(
                slug
                for table in (COP_INPUTS, EFFICIENCY_INPUTS)
                for inputs in table.values()
                for slug in (*inputs.produced, *inputs.used, *inputs.extra)
            ),
            *SPLIT_SLUGS,
        )
    )
)


@dataclass(frozen=True, slots=True)
class MetricKey:
    """One calculated value of every period: its kind and category."""

    kind: Kind
    category: str | None = None

    @property
    def role(self) -> str:
        """``rrc_energy_<kind>[_<category>]``, the end of the unique ID
        before the period."""
        suffix = f"_{self.category}" if self.category else ""
        return f"rrc_energy_{self.kind}{suffix}"

    @property
    def enabled_by_default(self) -> bool:
        return self.kind != "heat_split" and self.category == "total"


def available_metrics(active: Collection[str]) -> tuple[MetricKey, ...]:
    """The calculated values whose history values exist (E-075).

    ``active`` names the statistics with a value other than zero. A COP needs
    heat and electricity of the heat pump, the boiler efficiency the
    boiler's heat and fuel, the heat split boiler heat and heat pump values.
    """
    found: list[MetricKey] = []
    for category, inputs in COP_INPUTS.items():
        if _any(active, inputs.produced) and _any(active, inputs.used):
            found.append(MetricKey("cop", category))
    for category, inputs in EFFICIENCY_INPUTS.items():
        if _any(active, inputs.produced) and _any(active, inputs.used):
            found.append(MetricKey("boiler_efficiency", category))
    if _any(active, BOILER_HEAT) and (
        _any(active, HEAT_PUMP_HEAT) or _any(active, HEAT_PUMP_ELECTRICITY)
    ):
        found.append(MetricKey("heat_split"))
    return tuple(found)


def _any(active: Collection[str], slugs: tuple[str, ...]) -> bool:
    return any(slug in active for slug in slugs)


# ------------------------------------------------------------------ periods
def period_bounds(period: str, today: date) -> tuple[date, date]:
    """First day and the day after the last of a period (end excluded).

    The history knows only completed days, so a running period ends with
    yesterday.
    """
    month = today.replace(day=1)
    year = today.replace(month=1, day=1)
    if period == "current_month":
        return month, today
    if period == "previous_month":
        return (month - timedelta(days=1)).replace(day=1), month
    if period == "current_year":
        return year, today
    if period == "previous_year":
        return year.replace(year=year.year - 1), year
    raise ValueError(period)


def coverage(
    start: date, end: date, first_day: date | None, last_day: date | None
) -> tuple[int, int]:
    """Days of a period the import covers, and those it does not (yet).

    Covered are the days from the first to the last imported day; without
    a known first day the import counts as reaching back far enough.
    """
    total = max(0, (end - start).days)
    if last_day is None or total == 0:
        return 0, total
    low = start if first_day is None else max(start, first_day)
    high = min(end - timedelta(days=1), last_day)
    covered = max(0, (high - low).days + 1)
    return covered, total - covered


def period_attributes(
    period: str, today: date, first_day: date | None, last_day: date | None
) -> dict[str, object]:
    start, end = period_bounds(period, today)
    days, missing = coverage(start, end, first_day, last_day)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "days": days,
        "missing_days": missing,
        "unit_basis": UNIT_BASIS,
    }


def total(sums: PeriodSums, slugs: tuple[str, ...]) -> float | None:
    """The sum of some history values in a period; None if none has a row."""
    values = [value for slug in slugs if (value := sums.get(slug)) is not None]
    return sum(values) if values else None


def _kwh(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def _derived_from(*groups: tuple[str, ...]) -> dict[str, str]:
    return {slug: "history" for group in groups for slug in group}


# ---------------------------------------------------------------- formulas
@dataclass(frozen=True, slots=True)
class Result:
    """A calculated value, or None with the reason."""

    value: float | None
    reason: str | None = None


def cop(heat: float | None, electricity: float | None) -> Result:
    """Heat over electricity, 2 decimals. A value missing in the period
    counts as zero while the other one exists."""
    if heat is None and electricity is None:
        return Result(None, NO_DATA)
    used = electricity or 0.0
    if used < MIN_ELECTRICITY_KWH:
        return Result(None, TOO_LITTLE_ELECTRICITY)
    ratio = (heat or 0.0) / used
    if ratio < 0 or ratio > MAX_COP:
        return Result(None, IMPLAUSIBLE)
    return Result(round(ratio, 2))


@dataclass(frozen=True, slots=True)
class EfficiencyFamily:
    """How a family of controllers calculates the boiler efficiency: with
    the solar heat added to the boiler's heat or not, the highest value
    shown (None: no cap), and with the boiler's auxiliary electricity added
    to the fuel or not."""

    include_solar: bool
    cap_percent: float | None
    include_auxiliary: bool = True


# Room controllers (EasyControl, MyMode): no solar, no cap; R-02: like the
# controller app the fuel alone divides, the boiler's electricity is only
# shown as an attribute.
ROOM_CONTROLLER: Final = EfficiencyFamily(
    include_solar=False, cap_percent=None, include_auxiliary=False
)
# K30/K40 heat source counters: solar heat added, at most 150 %.
HEAT_SOURCE_COUNTERS: Final = EfficiencyFamily(include_solar=True, cap_percent=150.0)


@dataclass(frozen=True, slots=True)
class Efficiency:
    value: float | None
    reason: str | None
    # The value before the cap, None without a value.
    calculated: float | None
    auxiliary_included: bool
    solar_included: bool


def boiler_efficiency(
    heat: float | None,
    fuel: float | None,
    auxiliary: float | None,
    solar: float | None = None,
    *,
    family: EfficiencyFamily,
) -> Efficiency:
    """(Heat [+ solar]) / (fuel [+ auxiliary electricity]) x 100, 1 decimal.

    The auxiliary electricity only with a family that adds it; missing, it
    counts as zero (``auxiliary_included`` false either way). Missing solar
    heat is never guessed (``solar_included`` false).
    """
    auxiliary_included = family.include_auxiliary and auxiliary is not None
    solar_included = family.include_solar and solar is not None
    if heat is None and fuel is None:
        return Efficiency(None, NO_DATA, None, auxiliary_included, solar_included)
    if fuel is None or fuel < MIN_FUEL_KWH:
        return Efficiency(
            None, TOO_LITTLE_FUEL, None, auxiliary_included, solar_included
        )
    produced = (heat or 0.0) + ((solar or 0.0) if solar_included else 0.0)
    added = max(auxiliary or 0.0, 0.0) if family.include_auxiliary else 0.0
    calculated = produced / (fuel + added) * 100.0
    value = calculated
    if family.cap_percent is not None:
        value = min(value, family.cap_percent)
    return Efficiency(
        round(value, 1),
        None,
        round(calculated, 1),
        auxiliary_included,
        solar_included,
    )


# ------------------------------------------------------ values of a period
def cop_values(
    sums: PeriodSums, category: str
) -> tuple[float | None, dict[str, object]]:
    """The COP of one category and its attributes."""
    inputs = COP_INPUTS[category]
    heat = total(sums, inputs.produced)
    electricity = total(sums, inputs.used)
    result = cop(heat, electricity)
    environmental = (
        None
        if heat is None and electricity is None
        else (heat or 0.0) - (electricity or 0.0)
    )
    return result.value, {
        "heat_kwh": _kwh(heat),
        "electricity_kwh": _kwh(electricity),
        # Shown only: the electric heater does not count in the COP.
        "electric_heater_kwh": _kwh(total(sums, inputs.extra)),
        # Heat less electricity, below zero where the heat is smaller.
        "environmental_energy_kwh": _kwh(environmental),
        "reason": result.reason,
        "derived_from": _derived_from(inputs.produced, inputs.used, inputs.extra),
    }


def efficiency_values(
    sums: PeriodSums, category: str, family: EfficiencyFamily = ROOM_CONTROLLER
) -> tuple[float | None, dict[str, object]]:
    """The boiler efficiency of one category and its attributes."""
    inputs = EFFICIENCY_INPUTS[category]
    heat = total(sums, inputs.produced)
    fuel = total(sums, inputs.used)
    auxiliary = total(sums, inputs.extra)
    solar = total(sums, SOLAR) if family.include_solar else None
    result = boiler_efficiency(heat, fuel, auxiliary, solar, family=family)
    attributes: dict[str, object] = {
        "heat_kwh": _kwh(heat),
        "fuel_kwh": _kwh(fuel),
        "auxiliary_electricity_kwh": _kwh(auxiliary),
        "auxiliary_electricity_included": result.auxiliary_included,
        "reason": result.reason,
        "derived_from": _derived_from(
            inputs.produced,
            inputs.used,
            inputs.extra,
            SOLAR if family.include_solar else (),
        ),
    }
    if family.include_solar:
        attributes["solar_kwh"] = _kwh(solar)
    return result.value, attributes


_PARTS: Final = ("boiler", "heat_pump_electricity", "environmental", "solar")


def split_values(sums: PeriodSums) -> tuple[float | None, dict[str, object]]:
    """The heat pump's share of a hybrid system's energy and its parts.

    The environmental energy is the heat pump's heat less its electricity
    and may be below zero; it is used as it is. The state, the heat pump's
    electricity plus the environmental energy over the total of all four
    parts, equals the heat pump's heat over the boiler's, the heat pump's
    and the solar total, so it stays between 0 and 100 %. Only the
    environmental share itself can be below zero.
    """
    boiler = total(sums, BOILER_HEAT)
    heat = total(sums, HEAT_PUMP_HEAT)
    electricity = total(sums, HEAT_PUMP_ELECTRICITY)
    solar = total(sums, SOLAR)
    derived_from = _derived_from(
        BOILER_HEAT, HEAT_PUMP_HEAT, HEAT_PUMP_ELECTRICITY, SOLAR
    )
    if boiler is None and heat is None and electricity is None and solar is None:
        empty: dict[str, object] = {
            f"{name}_{unit}": None for unit in ("kwh", "percent") for name in _PARTS
        }
        return None, {**empty, "reason": NO_DATA, "derived_from": derived_from}
    parts = {
        "boiler": boiler or 0.0,
        "heat_pump_electricity": electricity or 0.0,
        "environmental": (heat or 0.0) - (electricity or 0.0),
        "solar": solar or 0.0,
    }
    whole = sum(parts.values())
    shares = whole >= MIN_TOTAL_KWH
    attributes: dict[str, object] = {
        f"{name}_kwh": _kwh(part) for name, part in parts.items()
    }
    attributes.update(
        {
            f"{name}_percent": round(part / whole * 100.0, 1) if shares else None
            for name, part in parts.items()
        }
    )
    share = parts["heat_pump_electricity"] + parts["environmental"]
    value = round(share / whole * 100.0, 1) if shares else None
    attributes["reason"] = None if shares else TOO_LITTLE_HEAT
    attributes["derived_from"] = derived_from
    return value, attributes


def metric_values(
    metric: MetricKey, sums: PeriodSums
) -> tuple[float | None, dict[str, object]]:
    """The value and attributes of a room controller's calculated value."""
    if metric.kind == "cop":
        return cop_values(sums, metric.category or "total")
    if metric.kind == "boiler_efficiency":
        return efficiency_values(sums, metric.category or "total")
    return split_values(sums)
