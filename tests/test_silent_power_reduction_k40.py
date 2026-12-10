"""Silent mode power reduction of a K40, set end to end (discussion #111).

A user reported that the power reduction of the silent mode could no longer be
set after the update from 0.9.3 to 0.9.4. These tests set it the way Home
Assistant does (the ``number.set_value`` service) on a K40 entry run through
Home Assistant, with the cloud alone and with the local access next to it,
with the shape real K40 gateways report (``integerValue``, %, limits 30 and
60, no step). The answers are simulated.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_x40_golden import (
    GATEWAY_ID,
    k40_tree,
    local_readings,
    managed_entry,
    source_of,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

POWER = "/system/silentMode/powerReduction"
UNIQUE_ID = f"{GATEWAY_ID}:system:silentMode:powerReduction:control"
# The shape of the K40 gateways in the diagnostics of #138 and #150.
POWER_ITEM: dict[str, Any] = {
    "id": POWER,
    "type": "integerValue",
    "value": 40,
    "unitOfMeasure": "%",
    "minValue": 30,
    "maxValue": 60,
    "writeable": 1,
    "recordable": 0,
    "used": "true",
}
SILENT_MODE_ITEM: dict[str, Any] = {
    "id": "/system/silentMode/enabled",
    "type": "stringValue",
    "value": "off",
    "allowedValues": ["off", "auto", "on"],
    "writeable": 1,
    "recordable": 0,
    "used": "true",
}


def _tree() -> dict[str, Resource]:
    tree = k40_tree()
    for item in (POWER_ITEM, SILENT_MODE_ITEM):
        tree[item["id"]] = parse_resource(item)
    return tree


@dataclass(slots=True)
class Plant:
    cloud: RrcCloud
    clock: Clock
    entry: MockConfigEntry
    entity_id: str

    def puts(self) -> list[Any]:
        return [value for method, path, value in self.cloud.written() if path == POWER]


@pytest.fixture(params=[False, True], ids=["cloud", "cloud_and_local"])
async def plant(
    hass: HomeAssistant, request: pytest.FixtureRequest
) -> AsyncIterator[Plant]:
    cloud = RrcCloud(_tree(), forbidden=set(), missing_as_500=False)
    clock = Clock()
    gateway = Gateway(GATEWAY_ID, device_type="k40")
    entry = managed_entry(hass, gateway)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        if request.param:
            stack.enter_context(local_readings())
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        entity_id = er.async_get(hass).async_get_entity_id("number", DOMAIN, UNIQUE_ID)
        assert entity_id is not None
        yield Plant(cloud, clock, entry, entity_id)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def _set(hass: HomeAssistant, plant: Plant, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": plant.entity_id, "value": value},
        blocking=True,
    )


async def _cycle(hass: HomeAssistant, plant: Plant, seconds: float) -> None:
    plant.clock.now += seconds
    await source_of(plant.entry).async_refresh()
    await hass.async_block_till_done()
    # The combined pass of local readings follows a few seconds later.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=6))
    await hass.async_block_till_done()


async def test_the_power_reduction_is_an_enabled_number_with_the_gateways_limits(
    hass: HomeAssistant, plant: Plant
) -> None:
    entry = er.async_get(hass).async_get(plant.entity_id)
    assert entry is not None
    assert entry.disabled_by is None
    state = hass.states.get(plant.entity_id)
    assert state is not None
    assert state.state == "40.0"
    assert state.attributes["min"] == 30
    assert state.attributes["max"] == 60
    assert state.attributes["step"] == 10
    assert state.attributes["unit_of_measurement"] == "%"


async def test_the_power_reduction_is_set_through_the_service(
    hass: HomeAssistant, plant: Plant
) -> None:
    await _set(hass, plant, 50)
    assert plant.puts() == [50]
    assert isinstance(plant.puts()[0], int)
    assert hass.states.get(plant.entity_id).state == "50.0"
    await _set(hass, plant, 30)
    assert plant.puts() == [50, 30]
    assert hass.states.get(plant.entity_id).state == "30.0"


@pytest.mark.parametrize("value", [45, 25, 70])
async def test_a_value_off_the_steps_or_limits_is_refused_before_a_request(
    hass: HomeAssistant, plant: Plant, value: float
) -> None:
    with pytest.raises((ServiceValidationError, WriteValidationError)):
        await _set(hass, plant, value)
    assert plant.puts() == []
    assert hass.states.get(plant.entity_id).state == "40.0"


async def test_the_power_reduction_stays_settable_over_hours_of_cycles(
    hass: HomeAssistant, plant: Plant
) -> None:
    await _set(hass, plant, 50)
    for seconds in (60, 300, 900, 3600, 3600, 7200):
        await _cycle(hass, plant, seconds)
        assert hass.states.get(plant.entity_id).state == "50.0"
    await _set(hass, plant, 60)
    assert plant.puts() == [50, 60]
    assert hass.states.get(plant.entity_id).state == "60.0"
