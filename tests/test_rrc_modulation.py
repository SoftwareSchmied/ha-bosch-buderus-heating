"""L-22: the modulation of the heat generator on a room controller.

``/heatSources/modulation`` is read once per discovery as an optional leaf of
``/heatSources`` and then like a measurement: a list of texts, the first entry
the eco value (no unit), the second the modulation in %. An unreadable entry
is unknown, never 0. A controller without the list is asked for
``/heatSources/actualModulation`` instead. Both sensors are disabled
diagnostics; nothing is written. Expected, untested on a real installation.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_contracts
from custom_components.bosch_buderus_heating import rrc_service_values as values
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.rrc_system_entities import (
    SERVICE_SENSORS,
    build_sensors,
    sensor_value,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
MODULATION = values.HEAT_SOURCE_MODULATION
FALLBACK = values.ACTUAL_MODULATION
PERCENT_ID = f"{GW}:heatSources:modulation:percent"
ECO_ID = f"{GW}:heatSources:modulation:eco"
# The generic sensor of the current modulation (its semantic key).
FALLBACK_ID = f"{GW}:gateway:modulation"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def modulation(value: object = None, **fields: object) -> Resource:
    data: dict[str, object] = {
        "id": MODULATION,
        "type": "stringArray",
        "writeable": 0,
        "value": ["3", "45.5"] if value is None else value,
        **fields,
    }
    return parse_resource(data)


def descriptions():
    return {
        item.key: item
        for item in SERVICE_SENSORS
        if item.resource_path == MODULATION
    }


# ------------------------------------------------------------ pure rules
@pytest.mark.parametrize(
    ("value", "eco", "percent"),
    [
        (["3", "45.5"], 3.0, 45.5),
        ([" 2.5 ", "0"], 2.5, 0.0),
        (["0", "100"], 0.0, 100.0),
        ([4, 37], 4.0, 37.0),
        (["", "x"], None, None),
        (["nan", "inf"], None, None),
        (["3", "101"], 3.0, None),
        (["3", "-1"], 3.0, None),
        (["-2", "50"], -2.0, 50.0),
        ([True, False], None, None),
        ([None, ["50"]], None, None),
        (["3"], 3.0, None),
        ([], None, None),
        (["3", "45", "9"], 3.0, 45.0),
    ],
)
def test_each_entry_is_a_number_or_unknown(
    value: list[object], eco: float | None, percent: float | None
) -> None:
    resource = modulation(value)
    assert values.is_modulation_list(resource)
    assert values.modulation_entry(resource, values.MODULATION_ECO) == eco
    assert values.modulation_entry(resource, values.MODULATION_PERCENT) == percent


def test_a_list_in_values_counts_and_other_shapes_are_no_list() -> None:
    listed = parse_resource(
        {"id": MODULATION, "type": "stringArray", "values": ["1", "20"]}
    )
    assert values.modulation_entry(listed, values.MODULATION_PERCENT) == 20.0
    for value in ("45", 45, None):
        resource = parse_resource(
            {"id": MODULATION, "type": "stringValue", "value": value}
        )
        assert not values.is_modulation_list(resource)
        assert values.modulation_entry(resource, 1) is None
    assert values.modulation_entry(None, 1) is None
    assert values.modulation_entry(modulation(), 5) is None
    assert values.modulation_entry(modulation(), -1) is None


def test_the_fallback_is_the_current_modulation_only() -> None:
    assert values.modulation_fallback(MODULATION) == FALLBACK
    for path in (FALLBACK, "/heatSources/refillNeeded", "/heatSources/modulation/1"):
        assert values.modulation_fallback(path) is None


def test_the_contract_and_the_sensors() -> None:
    registry = rrc_contracts.registry()
    assert MODULATION in registry.optional_children("/heatSources")
    assert rrc_contracts.poll_group(MODULATION) is PollGroup.FAST
    assert rrc_contracts.is_mirror(MODULATION)
    found = descriptions()
    percent = found["rrc_heat_source_modulation"]
    eco = found["rrc_heat_source_eco_value"]
    assert percent.native_unit_of_measurement == "%"
    # The eco value has no unit of its own: none is guessed.
    assert eco.native_unit_of_measurement is None
    assert eco.device_class is None
    for item in (percent, eco):
        assert item.entity_registry_enabled_default is False
        assert item.entity_category is EntityCategory.DIAGNOSTIC
        assert item.state_class == "measurement"
    assert sensor_value(percent, modulation()) == 45.5
    assert sensor_value(eco, modulation()) == 3.0


def test_the_sensors_need_a_list() -> None:
    def built(resource: Resource) -> set[str]:
        return {
            item.key
            for item in build_sensors({MODULATION: resource}, RRC_CONTEXT)
            if item.resource_path == MODULATION
        }

    both = {"rrc_heat_source_modulation", "rrc_heat_source_eco_value"}
    assert built(modulation()) == both
    # An unreadable entry: both entities, the entry unknown.
    assert built(modulation(["", "?"])) == both
    text = parse_resource({"id": MODULATION, "type": "stringValue", "value": "45"})
    assert built(text) == set()
    assert built(modulation(available="false")) == set()


# --------------------------------------------------------------- real setup
def entries(hass: HomeAssistant, entry) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def plant(*, listed: bool = False, **changes: Resource | None) -> dict[str, Resource]:
    """The CT200 shapes; ``/heatSources`` names no leaf unless ``listed``."""
    tree = load_tree("rrc/ct200-shapes.json")
    if not listed:
        tree["/heatSources"] = parse_resource(
            {"id": "/heatSources", "type": "refEnum", "references": []}
        )
    tree[MODULATION] = modulation()
    for path, resource in changes.items():
        if resource is None:
            tree.pop(path, None)
        else:
            tree[path] = resource
    return tree


async def setup(hass: HomeAssistant, cloud: RrcCloud, gateway: Gateway | None = None):
    entry = _entry(hass)
    clock = Clock()
    stack = cloud_patches(cloud, clock, gateway or Gateway(GW))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, clock, stack


async def teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


async def cycle(hass: HomeAssistant, entry, clock: Clock, seconds: int = 3600):
    clock.now += seconds
    await entry.runtime_data.coordinators[0].async_refresh()
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entry, unique_id: str):
    return hass.states.get(entries(hass, entry)[unique_id].entity_id)


async def test_the_modulation_list_is_read_and_shown(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant(**{FALLBACK: None}))
    entry, clock, stack = await setup(hass, cloud)
    try:
        assert cloud.requested(MODULATION) == 1
        # The list answered: the current modulation is never asked for.
        assert cloud.requested(FALLBACK) == 0
        found = entries(hass, entry)
        for unique_id in (PERCENT_ID, ECO_ID):
            assert found[unique_id].disabled_by is er.RegistryEntryDisabler.INTEGRATION
        registry = er.async_get(hass)
        for unique_id in (PERCENT_ID, ECO_ID):
            registry.async_update_entity(found[unique_id].entity_id, disabled_by=None)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        percent = state(hass, entry, PERCENT_ID)
        assert float(percent.state) == 45.5
        assert percent.attributes["unit_of_measurement"] == "%"
        eco = state(hass, entry, ECO_ID)
        assert float(eco.state) == 3.0
        assert "unit_of_measurement" not in eco.attributes

        # Unreadable entries in the next cycle: unknown, never 0.
        cloud.tree[MODULATION] = modulation(["", "n/a"])
        await cycle(hass, entry, clock)
        assert state(hass, entry, PERCENT_ID).state == STATE_UNKNOWN
        assert state(hass, entry, ECO_ID).state == STATE_UNKNOWN
        # Read like a measurement: a minute later already.
        cloud.tree[MODULATION] = modulation(["1", "12"])
        await cycle(hass, entry, clock, 60)
        assert float(state(hass, entry, PERCENT_ID).state) == 12.0
        # Reported unavailable: unavailable.
        cloud.tree[MODULATION] = modulation(available="false")
        await cycle(hass, entry, clock)
        assert state(hass, entry, PERCENT_ID).state == STATE_UNAVAILABLE
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


async def test_without_the_list_the_current_modulation_is_read(
    hass: HomeAssistant,
) -> None:
    """An older controller answers 500 for the list: its current modulation
    is read instead, once per discovery, and shown by its own sensor."""
    cloud = RrcCloud(plant(**{MODULATION: None}))
    entry, clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        assert cloud.requested(MODULATION) == 1
        assert cloud.requested(FALLBACK) == 1
        assert FALLBACK in coordinator.resources
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        found = entries(hass, entry)
        assert PERCENT_ID not in found and ECO_ID not in found
        assert FALLBACK_ID in found
        await cycle(hass, entry, clock)
        assert cloud.requested(MODULATION) == 1
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_controller_with_neither_value(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant(**{MODULATION: None, FALLBACK: None}))
    entry, clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        assert cloud.requested(MODULATION) == 1
        assert cloud.requested(FALLBACK) == 1
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        for _ in range(3):
            await cycle(hass, entry, clock, 600)
        assert cloud.requested(MODULATION) == 1
        assert cloud.requested(FALLBACK) == 1
        found = entries(hass, entry)
        assert not {PERCENT_ID, ECO_ID, FALLBACK_ID} & set(found)
    finally:
        await teardown(hass, entry, stack)


async def test_a_listed_current_modulation_stays_as_it_was(
    hass: HomeAssistant,
) -> None:
    """A controller that names its current modulation keeps that sensor
    next to the two new ones."""
    cloud = RrcCloud(plant(listed=True))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert cloud.requested(FALLBACK) == 1
        found = entries(hass, entry)
        assert {PERCENT_ID, ECO_ID, FALLBACK_ID} <= set(found)
    finally:
        await teardown(hass, entry, stack)


async def test_other_gateways_never_ask_for_the_list(hass: HomeAssistant) -> None:
    cloud = RrcCloud(
        load_tree("captures/k40-cloud-2026-11-05.json"),
        forbidden=set(),
        missing_as_500=False,
    )
    entry, _clock, stack = await setup(hass, cloud, Gateway(GW, device_type="k40"))
    try:
        assert cloud.requested(MODULATION) == 0
    finally:
        await teardown(hass, entry, stack)
