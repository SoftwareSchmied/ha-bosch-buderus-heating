"""X59: a value set in °F never lands just beyond a limit off the grid.

Home Assistant converts a target set in °F into the device's unit; the
entities write the nearest grid value. Where a maximum is not on the grid
itself (60.8 °C with whole degrees), the nearest grid value of a value within
the limits may lie beyond it: then the last grid value within the limit is
written instead of refusing the change. One helper serves the number
entities, the climates and the water heater (``numbers.snap_to_grid``).
Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating.numbers import snap_to_grid
from tests.circuit_control_helpers import (
    COOLING_SETPOINT,
    Cloud,
    coordinator_for,
    number_entity,
    variant,
    with_flags,
)
from tests.test_heating_climate_cooling import MANUAL, TEMPORARY, climate, readings
from tests.test_heating_controls import scalar
from tests.test_pointt_water_heater import LEVEL, bounded, control_setup


def fahrenheit(value: float) -> float:
    """The °C value Home Assistant hands over for a target set in °F."""
    return (value - 32) * 5 / 9


# --- the helper --------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "base", "step", "minimum", "maximum", "expected"),
    [
        # Nearest grid value beyond a maximum off the grid: the last one in.
        (60.61, 0.0, 1.0, 30.0, 60.8, 60.0),
        (60.8, 0.0, 1.0, 30.0, 60.8, 60.0),
        (29.85, 5.0, 0.5, 5.0, 29.9, 29.5),
        # Within the limits anyway: unchanged rule.
        (51.67, 0.0, 1.0, 30.0, 60.8, 52.0),
        (60.4, 0.0, 1.0, 30.0, 60.8, 60.0),
        # A minimum off the grid: the first grid value within it.
        (20.4, 0.0, 1.0, 20.3, 30.0, 21.0),
        (20.3, 0.0, 1.0, 20.3, 30.0, 21.0),
        # Above the first grid value within it: the nearest one as before.
        (20.6, 0.0, 1.0, 20.3, 30.0, 21.0),
        # A value outside the limits stays outside (refused by the write).
        (61.2, 0.0, 1.0, 30.0, 60.8, 61.0),
        (19.8, 0.0, 1.0, 20.5, 30.0, 20.0),
        # No grid value within the limits: the nearest one, refused later.
        (20.7, 0.0, 1.0, 20.5, 20.8, 21.0),
        # Without limits as before.
        (60.61, 0.0, 1.0, None, None, 61.0),
        # Without a usable step unchanged.
        (60.61, 0.0, None, 30.0, 60.8, 60.61),
        (60.61, 0.0, 0.0, 30.0, 60.8, 60.61),
        (60.61, 0.0, float("nan"), 30.0, 60.8, 60.61),
    ],
)
def test_the_grid_value_stays_within_the_limits(
    value, base, step, minimum, maximum, expected
):
    assert (
        snap_to_grid(value, base, step, minimum=minimum, maximum=maximum) == expected
    )


def test_limits_that_are_no_numbers_are_ignored():
    assert snap_to_grid(60.61, 0.0, 1.0, minimum=float("nan"), maximum=None) == 61.0
    assert snap_to_grid(60.61, 0.0, 1.0, maximum=float("inf")) == 61.0


# --- the entities ------------------------------------------------------------


async def test_the_water_heater_writes_the_last_degree_below_its_maximum(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(LEVEL + "high", 48, 30, 60.8)
    )
    # 141.1 °F is 60.61 °C: 61 lies beyond 60.8, 60 is written.
    await heater.async_set_temperature(temperature=fahrenheit(141.1))
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 60.0
    )
    assert plant[LEVEL + "high"].value == 60


async def test_the_climate_writes_the_last_step_below_its_maximum(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    items = [
        item if item.path != MANUAL else scalar(MANUAL, 20, maximum=29.9)
        for item in readings(su_wi="forced", heat_cool="heat", cooling=None)
    ]
    items = [
        item if item.path != MANUAL.replace("manualRoomSetpoint", "operationMode")
        else scalar(item.path, "manual", options=("off", "manual", "auto"))
        for item in items
    ]
    gateway, _, entity = climate(hass, *items)
    await entity.async_set_temperature(temperature=29.85)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 29.5)]


async def test_a_temporary_target_takes_the_last_step_below_its_maximum(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    items = [
        item
        if item.path != TEMPORARY
        else scalar(TEMPORARY, -1, minimum=-1, maximum=29.9)
        for item in readings(
            su_wi="forced", heat_cool="heat", cooling=None, temporary=True
        )
    ]
    gateway, _, entity = climate(hass, *items)
    await entity.async_set_temperature(temperature=29.85)
    assert [(item.path, item.value) for item in gateway.sent] == [(TEMPORARY, 29.5)]


async def test_a_number_writes_the_last_step_below_its_maximum(hass):
    hass.config.units = US_CUSTOMARY_SYSTEM
    resources = variant("icom/season-circuit.json", "V2")
    resources[COOLING_SETPOINT] = with_flags(resources[COOLING_SETPOINT], maximum=29.9)
    coordinator = coordinator_for(hass, resources)
    cloud = Cloud(coordinator)
    entity = number_entity(hass, coordinator, COOLING_SETPOINT)
    # 85.7 °F is 29.83 °C: 30 lies beyond 29.9, 29.5 is written.
    native = entity.convert_to_native_value(85.7)
    assert native == 29.5
    await entity.async_set_native_value(native)
    assert cloud.puts == [(COOLING_SETPOINT, 29.5)]


async def test_the_zone_climate_writes_the_last_step_below_its_maximum(hass):
    from tests.test_zone_climate import MANUAL as ZONE_MANUAL
    from tests.test_zone_climate import MODE as ZONE_MODE
    from tests.test_zone_climate import changed
    from tests.test_zone_climate import climate as zone_climate
    from tests.test_zone_climate import zone_plant

    coordinator, cloud = zone_plant.__wrapped__(hass)
    hass.config.units = US_CUSTOMARY_SYSTEM
    changed(coordinator, cloud, ZONE_MODE, value="manual")
    changed(coordinator, cloud, ZONE_MANUAL, maximum=29.9)
    entity = zone_climate(hass, coordinator)
    await entity.async_set_temperature(temperature=29.85)
    assert cloud.puts == [(ZONE_MANUAL, 29.5)]


async def test_the_room_controller_zone_writes_the_last_step_below_its_maximum(
    hass, enable_custom_integrations
):
    from tests.test_rrc_zone_climate import (
        MANUAL as RRC_MANUAL,
    )
    from tests.test_rrc_zone_climate import (
        climate as rrc_climate,
    )
    from tests.test_rrc_zone_climate import (
        path,
        set_temperature,
        setup,
        teardown,
        zone_cloud,
        zone_tree,
    )

    hass.config.units = US_CUSTOMARY_SYSTEM
    tree = zone_tree()
    target = tree[path(1, RRC_MANUAL)]
    tree[path(1, RRC_MANUAL)] = replace(
        target, metadata=replace(target.metadata, maximum=29.9)
    )
    cloud = zone_cloud(tree)
    with patch(
        "custom_components.bosch_buderus_heating.async_migrate_entry",
        AsyncMock(return_value=True),
    ):
        entry, _coordinator, _sleeps, stack, _clock = await setup(hass, cloud)
        try:
            # 85.7 °F is 29.83 °C: 30 lies beyond 29.9, 29.5 is written.
            await set_temperature(hass, rrc_climate(hass, 1), temperature=85.7)
            assert cloud.written("PUT") == [("PUT", path(1, RRC_MANUAL), 29.5)]
        finally:
            await teardown(hass, entry, stack)
