"""P15.6: an iCom gateway's boiler total energy and solar yield as period entities.

Every iCom gateway is asked for the solar yield of the first solar circuit,
and a boiler (as for its heating and hot water energy) for its total energy
``/recordings/heatSources/actualPower``; both are samples of the mean power
there. Entities appear only for paths that answer, disabled by default. The
solar yield takes W as well (a thousandth of kW) and no answer without a
unit; values above the plausibility limit are discarded. Synthetic answers;
expected, untested on a real installation.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings.measures import (
    ANCHOR_SUPPLY,
    entity_name,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    SOLAR_YIELD,
    series_unit_factor,
)
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_recordings_manager import Clock

TOTAL_POWER = BY_KEY["total_actual_power"]
YESTERDAY = NOW.date() - timedelta(days=1)


def test_the_units_of_the_solar_yield() -> None:
    assert series_unit_factor(SOLAR_YIELD, "W", icom=True) == 0.001
    assert series_unit_factor(SOLAR_YIELD, "w", icom=True) == 0.001
    assert series_unit_factor(SOLAR_YIELD, "kW", icom=True) == 1.0
    assert series_unit_factor(SOLAR_YIELD, "kWh", icom=True) == 1.0
    # Without a unit the scale is unknown: not taken.
    assert series_unit_factor(SOLAR_YIELD, None, icom=True) is None
    assert series_unit_factor(SOLAR_YIELD, "", icom=True) is None
    # W only for the solar yield.
    assert series_unit_factor(TOTAL_POWER, "W", icom=True) is None
    assert series_unit_factor(SOLAR_YIELD, "W") is None


async def test_an_icom_boiler_reads_its_total_energy_and_the_solar_yield(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "issue_104_icom_boiler")
    manager, calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {
            TOTAL_POWER.path: lambda interval: recording(interval, 6.0, unit="kW"),
            SOLAR_YIELD.path: lambda interval: recording(interval, 500.0, unit="W"),
        },
    )
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert {TOTAL_POWER.path, SOLAR_YIELD.path} <= asked
    assert {"total_actual_power", "sc1_solar_yield"} <= set(manager.available())
    # The mean of the samples times the hours: 6 kW for 24 hours, 0.5 kW.
    total = manager.daily("total_actual_power", YESTERDAY, YESTERDAY)
    assert total and total[0].y == pytest.approx(144.0)
    solar = manager.daily("sc1_solar_yield", YESTERDAY, YESTERDAY)
    assert solar and solar[0].y == pytest.approx(12.0)
    specs = {spec.key: spec for spec in manager.specs()}
    power = specs["heatSources:actualPower:yesterday"]
    yield_ = specs["solarCircuits:sc1:solarYield:yesterday"]
    assert not power.enabled_default and not yield_.enabled_default
    assert entity_name("de", power) == (
        "Gesamt \N{EN DASH} Energie Kessel gestern (Anlagenaufzeichnung)"
    )
    assert entity_name("en", power) == (
        "Total \N{EN DASH} Boiler energy yesterday (system recording)"
    )
    assert entity_name("de", yield_) == "Solarertrag gestern (Anlagenaufzeichnung)"
    assert power.measure.anchor == ANCHOR_SUPPLY
    assert yield_.measure.anchor == "/solarCircuits/sc1/solarYield"
    series = manager.diagnostics()["series"]
    assert series["sc1_solar_yield"]["unit"] == "W"  # type: ignore[index]
    await coordinator.async_shutdown()


@pytest.mark.parametrize("unit", ["foo", None])
async def test_a_solar_yield_in_an_unknown_unit_gives_no_entity(
    hass: HomeAssistant, unit: str | None
) -> None:
    def answer(interval: str) -> dict[str, Any]:
        found = recording(interval, 0.5)
        if unit is None:
            del found["unitOfMeasure"]
        else:
            found["unitOfMeasure"] = unit
        return found

    coordinator = await plant(hass, "issue_104_icom_boiler")
    manager, _calls = await recordings(
        hass, coordinator, Clock(NOW), {SOLAR_YIELD.path: answer}
    )
    await manager.async_run("start")
    assert "sc1_solar_yield" not in manager.available()
    assert not any("solarYield" in spec.key for spec in manager.specs())
    report = manager.diagnostics()["series"]["sc1_solar_yield"]  # type: ignore[index]
    assert report["cloud"] == "unit"
    assert report.get("unit") == unit
    await coordinator.async_shutdown()


async def test_values_in_w_sent_as_kw_are_discarded(hass: HomeAssistant) -> None:
    """500 W sent as kW would be 500 kW: above the plausibility limit."""
    coordinator = await plant(hass, "issue_104_icom_boiler")
    manager, _calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {SOLAR_YIELD.path: lambda interval: recording(interval, 500.0, unit="kW")},
    )
    await manager.async_run("start")
    assert not manager.daily("sc1_solar_yield", YESTERDAY, YESTERDAY) or all(
        item.c == 0 for item in manager.daily("sc1_solar_yield", YESTERDAY, YESTERDAY)
    )
    events = manager.diagnostics()["series"]["sc1_solar_yield"]["events"]  # type: ignore[index]
    assert events["discarded_implausible"] >= 1
    await coordinator.async_shutdown()


async def test_a_solar_yield_kept_for_the_diagnostics_before_is_read_again(
    hass: HomeAssistant,
) -> None:
    """An earlier version read it for its state only: "ok" without values."""
    coordinator = await plant(hass, "issue_467_icom_heat_pump")
    manager, calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {SOLAR_YIELD.path: lambda interval: recording(interval, 0.5)},
    )
    manager._load(
        {"cloud": {SOLAR_YIELD.path: ["ok", NOW.timestamp() - 86400]}}
    )
    assert SOLAR_YIELD.key not in manager.ledgers
    await manager.async_run("start")
    assert SOLAR_YIELD.path in {path for path, _ in calls}
    assert "sc1_solar_yield" in manager.available()
    await coordinator.async_shutdown()


async def test_a_k40_gateway_never_reads_the_solar_yield_path(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "k40_own")
    manager, calls = await recordings(
        hass,
        coordinator,
        Clock(NOW),
        {SOLAR_YIELD.path: lambda interval: recording(interval, 0.5)},
    )
    await manager.async_run("start")
    assert SOLAR_YIELD.path not in {path for path, _ in calls}
    await coordinator.async_shutdown()
