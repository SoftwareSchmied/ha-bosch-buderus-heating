"""L-23: the appliance type as the last source of the plant kind.

A system on a Modbus bus or without a bus (``/system/bus`` ``MODBUS`` or
``No_Bus``) that reports no EMS type at all (no heat source type, no
``/heatSources/type``, no heat pump type) names its kind in
``/system/appliance/type``. Only then is that value taken; every other
system keeps its sources. Synthetic values; expected, untested on a real
installation.
"""

from __future__ import annotations

import copy

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.plant_inputs import current_plant
from tests.test_plant_detection import load_case
from tests.test_plant_inputs import _coordinator, _start

APPLIANCE = "/system/appliance/type"


async def _inputs(hass: HomeAssistant, values: dict[str, str]):
    case = copy.deepcopy(load_case("issue_104_icom_boiler"))
    case["values"] = values
    coordinator = _coordinator(hass, case)
    tracker = await _start(hass, coordinator)
    inputs = tracker._inputs
    result = current_plant(coordinator)
    await coordinator.async_shutdown()
    return inputs, result


@pytest.mark.parametrize("bus", ["MODBUS", "No_Bus", "modbus"])
async def test_a_modbus_or_busless_system_takes_the_appliance_type(
    hass: HomeAssistant, bus: str
) -> None:
    inputs, result = await _inputs(hass, {"/system/bus": bus, APPLIANCE: "heatPump"})
    assert inputs is not None
    assert inputs.heat_sources_type == "heatPump"
    assert result is not None and result.plant_kind == "heat_pump"


@pytest.mark.parametrize(
    "values",
    [
        {"/heatSources/hs1/type": "GasBoiler"},
        {"/heatSources/type": "GasBoiler"},
    ],
)
async def test_an_ems_type_wins(hass: HomeAssistant, values: dict[str, str]) -> None:
    inputs, result = await _inputs(
        hass, {"/system/bus": "MODBUS", APPLIANCE: "heatPump", **values}
    )
    assert inputs is not None
    assert inputs.heat_sources_type in (None, "GasBoiler")
    assert result is not None and result.plant_kind == "boiler"


async def test_a_heat_pump_type_keeps_the_appliance_type_out(
    hass: HomeAssistant,
) -> None:
    inputs, _result = await _inputs(
        hass,
        {
            "/system/bus": "No_Bus",
            APPLIANCE: "GasBoiler",
            "/heatSources/hs1/heatPumpType": "air_water",
        },
    )
    assert inputs is not None
    assert inputs.heat_sources_type is None


@pytest.mark.parametrize("bus", ["EMS2_0", "EMS1_0", None])
async def test_other_buses_keep_their_sources(
    hass: HomeAssistant, bus: str | None
) -> None:
    values = {APPLIANCE: "heatPump"}
    if bus is not None:
        values["/system/bus"] = bus
    inputs, _result = await _inputs(hass, values)
    assert inputs is not None
    assert inputs.heat_sources_type is None


async def test_without_an_appliance_type_nothing_is_taken(
    hass: HomeAssistant,
) -> None:
    inputs, _result = await _inputs(hass, {"/system/bus": "MODBUS"})
    assert inputs is not None
    assert inputs.heat_sources_type is None
