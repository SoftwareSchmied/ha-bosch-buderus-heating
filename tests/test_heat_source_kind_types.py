"""The reported heat pump type of the heat generator sensor (synthetic)."""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.heat_source_kind import (
    _REPORTED,
    AIR,
    HEAT_PUMP_TYPES,
    heat_pump_type,
)


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        (["air_water"], "air_water"),
        (["airwater"], "air_water"),
        (["exhaustAir_water"], "exhaust_air_water"),
        (["exhaustairwater"], "exhaust_air_water"),
        (["liquid_water"], "brine_water"),
        (["water_water"], "water_water"),
        (["air_water", "AIR_WATER"], "air_water"),
        (["air_water", "liquid_water"], None),
        (["air_water", "unknown_water"], "air_water"),
        (["unknown_water"], None),
        ([1, None, ["air_water"]], None),
        ([], None),
    ],
)
def test_heat_pump_type(reported, expected):
    assert heat_pump_type(reported) == expected
    assert expected is None or expected in HEAT_PUMP_TYPES


def test_an_exhaust_air_unit_stays_an_air_source():
    """heat_source_type (and with it the defrost logic) is unchanged."""
    assert _REPORTED["exhaustair_water"] == AIR
    assert _REPORTED["exhaust_air"] == AIR
