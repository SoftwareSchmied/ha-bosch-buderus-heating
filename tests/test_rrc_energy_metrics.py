"""P14.3: the formulas, periods and reasons of the calculated values of a
room controller's energy history (``rrc_energy_metrics``, no Home Assistant).

Values are synthetic kWh sums of a period by history value (slug).
"""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.bosch_buderus_heating import rrc_energy_metrics as metrics
from custom_components.bosch_buderus_heating.rrc_energy import KEY_BY_SLUG
from custom_components.bosch_buderus_heating.rrc_energy_metrics import (
    HEAT_SOURCE_COUNTERS,
    ROOM_CONTROLLER,
    EfficiencyFamily,
    MetricKey,
    available_metrics,
    boiler_efficiency,
    cop,
    cop_values,
    coverage,
    efficiency_values,
    metric_values,
    period_attributes,
    period_bounds,
    split_values,
)

HEAT_PUMP = {
    "heat_pump_heat_heating": 30.0,
    "heat_pump_heat_hot_water": 9.0,
    "heat_pump_electricity_heating": 8.0,
    "heat_pump_electricity_hot_water": 4.0,
    "electric_heater_heating": 2.0,
    "electric_heater_hot_water": 1.0,
}
BOILER = {
    "boiler_heat_heating": 70.0,
    "boiler_heat_hot_water": 20.0,
    "gas_heating": 80.0,
    "gas_hot_water": 15.0,
    "boiler_electricity_heating": 4.0,
    "boiler_electricity_hot_water": 1.0,
}


def test_every_history_value_used_is_one_of_the_import() -> None:
    assert set(metrics.SLUGS) <= set(KEY_BY_SLUG)
    assert "solar_electricity_produced" in metrics.SLUGS
    assert not any(slug.startswith("environmental") for slug in metrics.SLUGS)


# --------------------------------------------------------------------- COP
def test_the_total_cop_is_heat_over_electricity_without_the_heater() -> None:
    value, attributes = cop_values(HEAT_PUMP, "total")
    # (30 + 9) / (8 + 4); the electric heater (3 kWh) is not divided by.
    assert value == 3.25
    assert attributes["heat_kwh"] == 39.0
    assert attributes["electricity_kwh"] == 12.0
    assert attributes["electric_heater_kwh"] == 3.0
    assert attributes["environmental_energy_kwh"] == 27.0
    assert attributes["reason"] is None
    assert attributes["derived_from"] == dict.fromkeys(
        (
            *metrics.HEAT_PUMP_HEAT,
            *metrics.HEAT_PUMP_ELECTRICITY,
            *metrics.ELECTRIC_HEATER,
        ),
        "history",
    )


@pytest.mark.parametrize(
    ("category", "expected", "heater"),
    [("heating", 3.75, 2.0), ("hot_water", 2.25, 1.0)],
)
def test_the_cop_of_a_category(category: str, expected: float, heater: float) -> None:
    value, attributes = cop_values(HEAT_PUMP, category)
    assert value == expected
    assert attributes["electric_heater_kwh"] == heater


def test_cooling_has_a_cop_and_counts_in_the_total() -> None:
    sums = {
        **HEAT_PUMP,
        "heat_pump_cooling_produced": 10.0,
        "heat_pump_electricity_cooling": 4.0,
    }
    value, attributes = cop_values(sums, "cooling")
    assert value == 2.5
    assert attributes["electric_heater_kwh"] is None
    # A day only with cooling: 10 - 4 = +6 kWh environmental energy.
    assert attributes["environmental_energy_kwh"] == 6.0
    total, total_attributes = cop_values(sums, "total")
    assert total == round(49 / 16, 2)
    assert total_attributes["environmental_energy_kwh"] == 33.0


def test_a_negative_environmental_energy_stays_negative() -> None:
    """U-33: heat 3 kWh, electricity 5 kWh -> -2 kWh, not 0."""
    sums = {"heat_pump_heat_heating": 3.0, "heat_pump_electricity_heating": 5.0}
    value, attributes = cop_values(sums, "heating")
    assert value == 0.6
    assert attributes["environmental_energy_kwh"] == -2.0


@pytest.mark.parametrize(
    ("heat", "electricity", "reason"),
    [
        (5.0, None, "too_little_electricity"),
        (5.0, 0.0, "too_little_electricity"),
        (1.0, 0.09, "too_little_electricity"),
        (16.0, 1.0, "implausible"),
        (None, None, "no_data"),
    ],
)
def test_a_cop_without_a_plausible_value_has_a_reason(
    heat: float | None, electricity: float | None, reason: str
) -> None:
    """Never a denominator of 1 for missing electricity."""
    assert cop(heat, electricity) == metrics.Result(None, reason)


def test_the_cop_limits() -> None:
    assert cop(1.5, 0.1).value == 15.0
    assert cop(None, 2.0).value == 0.0  # heat missing in the period: zero
    assert cop(1.0, 3.0).value == 0.33


# ---------------------------------------------------------- boiler efficiency
def test_a_room_controllers_efficiency_divides_by_the_fuel_alone() -> None:
    """R-02: like the controller app; the boiler's electricity is shown."""
    value, attributes = efficiency_values(BOILER, "total")
    # 90 / 95 x 100
    assert value == round(90 / 95 * 100, 1) == 94.7
    assert attributes == {
        "heat_kwh": 90.0,
        "fuel_kwh": 95.0,
        "auxiliary_electricity_kwh": 5.0,
        "auxiliary_electricity_included": False,
        "reason": None,
        "derived_from": dict.fromkeys(
            (*metrics.BOILER_HEAT, *metrics.FUEL, *metrics.BOILER_ELECTRICITY),
            "history",
        ),
    }
    assert efficiency_values(BOILER, "heating")[0] == round(70 / 80 * 100, 1)
    assert efficiency_values(BOILER, "hot_water")[0] == round(20 / 15 * 100, 1)
    # The K30/K40 counters keep adding it: 90 / (95 + 5) x 100.
    value, attributes = efficiency_values(BOILER, "total", HEAT_SOURCE_COUNTERS)
    assert value == 90.0
    assert attributes["auxiliary_electricity_included"] is True


def test_without_auxiliary_electricity_the_fuel_alone_divides() -> None:
    sums = {"boiler_heat_heating": 45.0, "gas_heating": 50.0}
    value, attributes = efficiency_values(sums, "heating")
    assert value == 90.0
    assert attributes["auxiliary_electricity_kwh"] is None
    assert attributes["auxiliary_electricity_included"] is False


def test_a_room_controller_shows_more_than_150_percent() -> None:
    """U-34 criterion 11: 160 kWh heat, 100 kWh fuel -> 160 %, no reason."""
    result = boiler_efficiency(160.0, 100.0, 0.0, family=ROOM_CONTROLLER)
    assert (result.value, result.reason, result.calculated) == (160.0, None, 160.0)


def test_solar_does_not_change_a_room_controllers_efficiency() -> None:
    """U-34 criterion 12."""
    sums = {**BOILER, "solar_electricity_produced": 80.0}
    assert efficiency_values(sums, "total") == efficiency_values(BOILER, "total")
    result = boiler_efficiency(90.0, 95.0, 5.0, 80.0, family=ROOM_CONTROLLER)
    assert result.value == 94.7
    assert result.solar_included is False
    assert result.auxiliary_included is False


@pytest.mark.parametrize(("fuel", "auxiliary"), [(None, 1.0), (0.0, 5.0), (0.09, 1.0)])
def test_too_little_fuel_has_no_efficiency(
    fuel: float | None, auxiliary: float
) -> None:
    """Below 0.1 kWh of fuel, also with auxiliary electricity: never 1."""
    result = boiler_efficiency(5.0, fuel, auxiliary, family=ROOM_CONTROLLER)
    assert (result.value, result.reason) == (None, "too_little_fuel")


def test_no_boiler_values_at_all_is_no_data() -> None:
    value, attributes = efficiency_values({}, "total")
    assert value is None
    assert attributes["reason"] == "no_data"


@pytest.mark.parametrize(
    ("heat", "solar", "family", "value", "calculated"),
    [
        # K30/K40 (P14.4): heat plus solar, capped at 150 %.
        (90.0, 0.0, HEAT_SOURCE_COUNTERS, 90.0, 90.0),
        (90.0, 80.0, HEAT_SOURCE_COUNTERS, 150.0, 170.0),
        (95.0, 55.0, HEAT_SOURCE_COUNTERS, 150.0, 150.0),
        (94.0, 55.0, HEAT_SOURCE_COUNTERS, 149.0, 149.0),
        # The same inputs on a room controller: no solar, no cap, the fuel
        # alone divides (R-02).
        (90.0, 80.0, ROOM_CONTROLLER, 94.7, 94.7),
        (160.0, 80.0, ROOM_CONTROLLER, 168.4, 168.4),
        (160.0, 0.0, HEAT_SOURCE_COUNTERS, 150.0, 160.0),
    ],
)
def test_the_families_of_the_shared_efficiency(
    heat: float,
    solar: float,
    family: EfficiencyFamily,
    value: float,
    calculated: float,
) -> None:
    """Gas 95 kWh, auxiliary electricity 5 kWh (U-34 criteria 5 and 6)."""
    result = boiler_efficiency(heat, 95.0, 5.0, solar, family=family)
    assert (result.value, result.calculated, result.reason) == (
        value,
        calculated,
        None,
    )
    assert result.solar_included is family.include_solar


def test_a_family_with_solar_never_guesses_a_missing_solar_value() -> None:
    result = boiler_efficiency(90.0, 95.0, 5.0, None, family=HEAT_SOURCE_COUNTERS)
    assert (result.value, result.solar_included) == (90.0, False)
    value, attributes = efficiency_values(BOILER, "total", HEAT_SOURCE_COUNTERS)
    assert value == 90.0
    assert attributes["solar_kwh"] is None
    assert "solar_electricity_produced" in attributes["derived_from"]
    with_solar = {**BOILER, "solar_electricity_produced": 80.0}
    value, attributes = efficiency_values(with_solar, "total", HEAT_SOURCE_COUNTERS)
    assert (value, attributes["solar_kwh"]) == (150.0, 80.0)


# ---------------------------------------------------------------- heat split
def test_the_heat_split_of_a_hybrid_system() -> None:
    sums = {**BOILER, **HEAT_PUMP, "solar_electricity_produced": 11.0}
    value, attributes = split_values(sums)
    # boiler 90, heat pump electricity 12, environmental 27, solar 11 -> 140
    assert value == round(39 / 140 * 100, 1)
    assert attributes["boiler_kwh"] == 90.0
    assert attributes["heat_pump_electricity_kwh"] == 12.0
    assert attributes["environmental_kwh"] == 27.0
    assert attributes["solar_kwh"] == 11.0
    assert attributes["boiler_percent"] == round(90 / 140 * 100, 1)
    assert attributes["environmental_percent"] == round(27 / 140 * 100, 1)
    assert attributes["reason"] is None
    assert set(attributes["derived_from"]) == set(metrics.SPLIT_SLUGS)


def test_a_negative_environmental_energy_in_the_heat_split() -> None:
    """The share stays the heat pump's heat over all heat (0 to 100 %);
    only the environmental part itself is below zero."""
    sums = {
        "boiler_heat_heating": 7.0,
        "heat_pump_heat_heating": 3.0,
        "heat_pump_electricity_heating": 5.0,
    }
    value, attributes = split_values(sums)
    assert value == 30.0
    assert attributes["environmental_kwh"] == -2.0
    assert attributes["environmental_percent"] == -20.0
    assert attributes["heat_pump_electricity_percent"] == 50.0
    assert attributes["solar_kwh"] == 0.0


@pytest.mark.parametrize(
    ("sums", "reason"),
    [({}, "no_data"), ({"boiler_heat_heating": 0.05}, "too_little_heat")],
)
def test_a_heat_split_without_heat(sums: dict[str, float], reason: str) -> None:
    value, attributes = split_values(sums)
    assert value is None
    assert attributes["reason"] == reason
    assert attributes["boiler_percent"] is None


# -------------------------------------------------------- which values exist
def test_only_a_heat_pump_has_cop_values_only() -> None:
    found = available_metrics(set(HEAT_PUMP))
    assert found == (
        MetricKey("cop", "total"),
        MetricKey("cop", "heating"),
        MetricKey("cop", "hot_water"),
    )


def test_only_a_boiler_has_efficiency_values_only() -> None:
    found = available_metrics(set(BOILER) | {"solar_electricity_produced"})
    assert found == (
        MetricKey("boiler_efficiency", "total"),
        MetricKey("boiler_efficiency", "heating"),
        MetricKey("boiler_efficiency", "hot_water"),
    )


def test_a_hybrid_system_has_all_values() -> None:
    active = (
        set(BOILER)
        | set(HEAT_PUMP)
        | {
            "heat_pump_cooling_produced",
            "heat_pump_electricity_cooling",
        }
    )
    found = available_metrics(active)
    assert MetricKey("cop", "cooling") in found
    assert MetricKey("heat_split") in found
    assert len(found) == 8


def test_heat_without_fuel_or_electricity_has_no_value() -> None:
    assert available_metrics({"boiler_heat_heating", "heat_pump_heat_heating"}) == (
        MetricKey("heat_split"),
    )
    assert available_metrics({"gas_heating", "heat_pump_electricity_heating"}) == ()
    assert available_metrics(set()) == ()


def test_the_unique_id_roles_and_default_activation() -> None:
    assert MetricKey("cop", "total").role == "rrc_energy_cop_total"
    assert MetricKey("cop", "total").enabled_by_default
    assert not MetricKey("cop", "heating").enabled_by_default
    assert MetricKey("boiler_efficiency", "total").enabled_by_default
    assert (
        MetricKey("boiler_efficiency", "hot_water").role
        == "rrc_energy_boiler_efficiency_hot_water"
    )
    assert MetricKey("heat_split").role == "rrc_energy_heat_split"
    assert not MetricKey("heat_split").enabled_by_default


def test_metric_values_picks_the_formula() -> None:
    sums = {**BOILER, **HEAT_PUMP}
    assert metric_values(MetricKey("cop", "total"), sums) == cop_values(sums, "total")
    assert metric_values(MetricKey("boiler_efficiency", "heating"), sums) == (
        efficiency_values(sums, "heating")
    )
    assert metric_values(MetricKey("heat_split"), sums) == split_values(sums)


# ------------------------------------------------------------------ periods
@pytest.mark.parametrize(
    ("today", "period", "bounds"),
    [
        (date(2026, 11, 3), "current_month", (date(2026, 11, 1), date(2026, 11, 3))),
        (date(2026, 11, 3), "previous_month", (date(2026, 10, 1), date(2026, 11, 1))),
        (date(2026, 11, 3), "current_year", (date(2026, 1, 1), date(2026, 11, 3))),
        (date(2026, 11, 3), "previous_year", (date(2025, 1, 1), date(2026, 1, 1))),
        (date(2028, 3, 1), "previous_month", (date(2028, 2, 1), date(2028, 3, 1))),
        (date(2028, 3, 1), "current_month", (date(2028, 3, 1), date(2028, 3, 1))),
        (date(2027, 1, 1), "previous_month", (date(2026, 12, 1), date(2027, 1, 1))),
        (date(2027, 1, 1), "current_year", (date(2027, 1, 1), date(2027, 1, 1))),
        (date(2027, 1, 1), "previous_year", (date(2026, 1, 1), date(2027, 1, 1))),
    ],
)
def test_the_period_bounds(today: date, period: str, bounds: tuple[date, date]) -> None:
    """A running period ends before today: the history has completed days."""
    assert period_bounds(period, today) == bounds


def test_an_unknown_period_is_refused() -> None:
    with pytest.raises(ValueError, match="today"):
        period_bounds("today", date(2026, 11, 3))


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [
        (date(2026, 10, 10), date(2026, 10, 31), (22, 9)),
        (None, date(2026, 10, 31), (31, 0)),
        (date(2026, 9, 1), date(2026, 10, 20), (20, 11)),
        (date(2026, 11, 1), date(2026, 11, 2), (0, 31)),
        (date(2026, 9, 1), date(2026, 9, 30), (0, 31)),
        (date(2026, 9, 1), None, (0, 31)),
    ],
)
def test_the_days_an_import_covers(
    first: date | None, last: date | None, expected: tuple[int, int]
) -> None:
    assert coverage(date(2026, 10, 1), date(2026, 11, 1), first, last) == expected


def test_the_period_attributes() -> None:
    assert period_attributes(
        "current_month", date(2026, 11, 3), date(2026, 10, 30), date(2026, 11, 2)
    ) == {
        "period_start": "2026-11-01",
        "period_end": "2026-11-03",
        "days": 2,
        "missing_days": 0,
        "unit_basis": "kwh_expected",
    }
    assert coverage(date(2027, 1, 1), date(2027, 1, 1), None, date(2026, 12, 31)) == (
        0,
        0,
    )
