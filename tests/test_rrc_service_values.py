"""L-25: the bus connection and the hybrid service values of a room
controller.

The bus connection is read once per discovery as an optional leaf of
``/system``; ``unknown`` shows as "not configured" (F-03). The compressor
status, the maximum supply temperature and the smart grid mode are read once
the heat source type reads any hybrid type (R-05). All are disabled
diagnostic sensors; nothing is written.
Expected, untested on a real installation.
"""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_contracts
from custom_components.bosch_buderus_heating import rrc_service_values as values
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    poll_group as resource_poll_group,
)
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
CONNECTION = f"{GW}:system:interfaces:ems:connectionType:value"
COMPRESSOR = f"{GW}:heatSources:hybrid:compressorStatus:value"
MAX_SUPPLY = f"{GW}:heatSources:hybrid:maxSupplyTemp:value"
SMART_GRID = f"{GW}:heatSources:hybrid:smartGridMode:value"
HYBRID_IDS = (COMPRESSOR, MAX_SUPPLY, SMART_GRID)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def text(path: str, value: object) -> Resource:
    return parse_resource({"id": path, "type": "stringValue", "value": value})


def number(path: str, value: object, unit: str | None = None) -> Resource:
    data: dict[str, object] = {"id": path, "type": "floatValue", "value": value}
    if unit is not None:
        data["unitOfMeasure"] = unit
    return parse_resource(data)


def description(key: str):
    return next(item for item in SERVICE_SENSORS if item.key == key)


# ------------------------------------------------------------ pure rules
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("wireless", "wireless"),
        ("wired", "wired"),
        ("none", "none"),
        ("WIRED", "wired"),
        ("fibre", "fibre"),
        ("unknown", "not_configured"),
        (" UNKNOWN ", "not_configured"),
        ("Unknown", "not_configured"),
        ("unknown2", "unknown2"),
        ("", None),
        (3, None),
    ],
)
def test_the_bus_connection(value: object, expected: str | None) -> None:
    """Case 1; another text shows as it is."""
    resource = text(values.EMS_CONNECTION_TYPE, value)
    assert values.ems_connection(resource) == expected
    assert sensor_value(description("rrc_ems_connection_type"), resource) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "blocked"),
        (1, "normal"),
        (2, "preferred"),
        (3, "forced"),
        ("2", "preferred"),
    ],
)
def test_the_smart_grid_modes(value: object, expected: str) -> None:
    resource = number(values.HYBRID_SMART_GRID_MODE, value)
    assert values.smart_grid_mode(resource) == expected


@pytest.mark.parametrize("value", [4, -1, 1.5, True, None, "x", "4"])
def test_another_smart_grid_mode_is_unknown(value: object) -> None:
    """Case 4: no error."""
    resource = number(values.HYBRID_SMART_GRID_MODE, value)
    assert values.smart_grid_mode(resource) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ok", "ok"),
        ("low_outd_temp", "low_outd_temp"),
        ("high_outd_temp", "high_outd_temp"),
        ("highest_permitted_temp", "highest_permitted_temp"),
        ("heat_up", "heat_up"),
        ("xyz", "xyz"),
    ],
)
def test_the_compressor_status(value: str, expected: str) -> None:
    """Case 5: an unknown status is shown as it is, never taken as OK."""
    resource = text(values.HYBRID_COMPRESSOR_STATUS, value)
    assert values.compressor_status(resource) == expected


@pytest.mark.parametrize("unit", ["C", "°C", "c", "Celsius", "ºC", "degC", "celsius"])
def test_the_maximum_supply_temperature_takes_every_celsius_spelling(
    unit: str,
) -> None:
    max_supply = description("rrc_hybrid_max_supply_temperature")
    reading = number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, unit)
    assert sensor_value(max_supply, reading) == 55.0


@pytest.mark.parametrize("unit", ["F", "fahrenheit", "K", "bar"])
def test_the_maximum_supply_temperature_takes_no_other_unit(unit: str) -> None:
    max_supply = description("rrc_hybrid_max_supply_temperature")
    reading = number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, unit)
    assert sensor_value(max_supply, reading) is None


@pytest.mark.parametrize("unit", ["bar", "Bar", "BAR"])
def test_a_listed_unit_counts_in_any_letter_case(unit: str) -> None:
    from custom_components.bosch_buderus_heating.rrc_system_entities import (
        PRESSURE,
    )

    reading = number(PRESSURE.resource_path, 1.5, unit)
    assert sensor_value(PRESSURE, reading) == 1.5


def test_the_maximum_supply_temperature_needs_celsius() -> None:
    max_supply = description("rrc_hybrid_max_supply_temperature")
    assert (
        sensor_value(
            max_supply, number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, "C")
        )
        == 55.0
    )
    # S-22: a missing or empty unit counts as °C, as the controller app.
    assert (
        sensor_value(max_supply, number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0))
        == 55.0
    )
    for empty in ("", "  "):
        resource = number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, empty)
        assert sensor_value(max_supply, resource) == 55.0, repr(empty)
    assert (
        sensor_value(
            max_supply, number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, "F")
        )
        is None
    )
    # Any spelling of °C the other readings accept.
    for unit in ("°C", "ºC", "degC", "Celsius", " c "):
        resource = number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, unit)
        assert sensor_value(max_supply, resource) == 55.0, unit
    for unit in ("K", "Fahrenheit", "bar"):
        resource = number(values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, unit)
        assert sensor_value(max_supply, resource) is None, unit


def test_every_hybrid_type_reads_the_hybrid_values() -> None:
    """Case 2, R-05: every hybrid type in any letter case."""
    for hybrid in ("Hybrid", "Hybrid_Gas", "Hybrid_Oil", "hybrid", "HYBRID_OIL"):
        assert values.hybrid_paths(text(values.HEAT_SOURCE_TYPE, hybrid)) == (
            values.HYBRID_PATHS
        ), hybrid
    for other in ("HeatPump", "Hybrid_Wood", "Boiler", "", None, 3):
        assert values.hybrid_paths(text(values.HEAT_SOURCE_TYPE, other)) == ()
    # Only the type itself, not another path with that value.
    assert values.hybrid_paths(text("/heatSources/other", "Hybrid")) == ()


def test_poll_groups_and_registry() -> None:
    assert rrc_contracts.optional_children("/system") == (values.EMS_CONNECTION_TYPE,)
    assert (
        resource_poll_group(text(values.EMS_CONNECTION_TYPE, "wired"), rrc_plant=True)
        is PollGroup.SLOW
    )
    for path in values.HYBRID_PATHS:
        assert resource_poll_group(number(path, 1), rrc_plant=True) is PollGroup.FAST
        assert rrc_contracts.is_mirror(path)
    assert rrc_contracts.is_mirror(values.EMS_CONNECTION_TYPE)


def test_only_the_maximum_supply_temperature_takes_a_missing_unit() -> None:
    """S-22 changes no other reading: the pressure still needs bar."""
    from custom_components.bosch_buderus_heating.rrc_system_entities import (
        PRESSURE,
        SENSORS,
    )

    assert sensor_value(PRESSURE, number(PRESSURE.resource_path, 1.5)) is None
    assert sensor_value(PRESSURE, number(PRESSURE.resource_path, 1.5, "")) is None
    optional = [
        item.key for item in (*SENSORS, *SERVICE_SENSORS) if item.unit_optional
    ]
    assert optional == ["rrc_hybrid_max_supply_temperature"]


def test_the_sensors_are_disabled_diagnostics() -> None:
    for item in SERVICE_SENSORS:
        assert item.entity_registry_enabled_default is False
        assert item.entity_category is not None
    tree = {
        values.EMS_CONNECTION_TYPE: text(values.EMS_CONNECTION_TYPE, "wired"),
        values.HYBRID_SMART_GRID_MODE: number(values.HYBRID_SMART_GRID_MODE, 7),
    }
    keys = {item.key for item in build_sensors(tree, RRC_CONTEXT)}
    # An unknown smart grid mode at the start gives its entity, as unknown.
    assert "rrc_ems_connection_type" in keys
    assert "smart_grid_mode" in keys
    tree[values.HYBRID_MAX_SUPPLY_TEMPERATURE] = number(
        values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, "F"
    )
    keys = {item.key for item in build_sensors(tree, RRC_CONTEXT)}
    # Other values still need a usable reading.
    assert "rrc_hybrid_max_supply_temperature" not in keys


# ------------------------------------------------------ through the setup
def entries(hass: HomeAssistant, entry) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def setup(hass: HomeAssistant, cloud: RrcCloud):
    entry = _entry(hass)
    clock = Clock()
    stack = cloud_patches(cloud, clock, Gateway(GW))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, clock, stack


async def teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


async def enable(hass: HomeAssistant, entry, *unique_ids: str) -> None:
    registry = er.async_get(hass)
    found = entries(hass, entry)
    for unique_id in unique_ids:
        registry.async_update_entity(found[unique_id].entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entry, unique_id: str):
    return hass.states.get(entries(hass, entry)[unique_id].entity_id)


def plant(heat_source_type: str | None) -> dict[str, Resource]:
    tree = load_tree("rrc/ct200-shapes.json")
    tree[values.EMS_CONNECTION_TYPE] = text(values.EMS_CONNECTION_TYPE, "wireless")
    if heat_source_type is not None:
        tree[values.HEAT_SOURCE_TYPE] = text(values.HEAT_SOURCE_TYPE, heat_source_type)
    tree[values.HYBRID_COMPRESSOR_STATUS] = text(values.HYBRID_COMPRESSOR_STATUS, "xyz")
    tree[values.HYBRID_MAX_SUPPLY_TEMPERATURE] = number(
        values.HYBRID_MAX_SUPPLY_TEMPERATURE, 55.0, "C"
    )
    tree[values.HYBRID_SMART_GRID_MODE] = number(values.HYBRID_SMART_GRID_MODE, 0)
    return tree


async def test_a_hybrid_plant_shows_its_service_values(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant("Hybrid"))
    entry, clock, stack = await setup(hass, cloud)
    try:
        requested = cloud.all_requested()
        for path in (values.EMS_CONNECTION_TYPE, *values.HYBRID_PATHS):
            assert path in requested, path
        found = entries(hass, entry)
        for unique_id in (CONNECTION, *HYBRID_IDS):
            item = found[unique_id]
            assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            assert item.entity_category is not None
        assert found[SMART_GRID].translation_key == "smart_grid_mode"
        await enable(hass, entry, CONNECTION, *HYBRID_IDS)
        assert state(hass, entry, CONNECTION).state == "wireless"
        assert state(hass, entry, COMPRESSOR).state == "xyz"
        max_supply = state(hass, entry, MAX_SUPPLY)
        assert float(max_supply.state) == 55.0
        assert max_supply.attributes["unit_of_measurement"] == "°C"
        assert state(hass, entry, SMART_GRID).state == "blocked"

        # Case 4 and 5 in the regular cycle.
        coordinator = entry.runtime_data.coordinators[0]
        cloud.tree[values.HYBRID_SMART_GRID_MODE] = number(
            values.HYBRID_SMART_GRID_MODE, 4
        )
        cloud.tree[values.HYBRID_COMPRESSOR_STATUS] = text(
            values.HYBRID_COMPRESSOR_STATUS, "ok"
        )
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, SMART_GRID).state == STATE_UNKNOWN
        assert state(hass, entry, COMPRESSOR).state == "ok"
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


async def test_an_unknown_smart_grid_mode_at_the_start_shows_as_unknown(
    hass: HomeAssistant,
) -> None:
    tree = plant("Hybrid")
    tree[values.HYBRID_SMART_GRID_MODE] = number(values.HYBRID_SMART_GRID_MODE, 7)
    cloud = RrcCloud(tree)
    entry, clock, stack = await setup(hass, cloud)
    try:
        assert SMART_GRID in entries(hass, entry)
        await enable(hass, entry, SMART_GRID)
        assert state(hass, entry, SMART_GRID).state == STATE_UNKNOWN
        cloud.tree[values.HYBRID_SMART_GRID_MODE] = number(
            values.HYBRID_SMART_GRID_MODE, 2
        )
        clock.now += 3600
        await entry.runtime_data.coordinators[0].async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, SMART_GRID).state == "preferred"
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("heat_source_type", ["Hybrid_Gas", "hybrid_oil"])
async def test_a_gas_or_oil_hybrid_shows_its_service_values(
    hass: HomeAssistant, heat_source_type: str
) -> None:
    """R-05 and S-22: a gas or oil hybrid reads the three values once per
    discovery; a maximum supply temperature without a unit shows in °C."""
    tree = plant(heat_source_type)
    tree[values.HYBRID_MAX_SUPPLY_TEMPERATURE] = number(
        values.HYBRID_MAX_SUPPLY_TEMPERATURE, 60.0
    )
    tree[values.EMS_CONNECTION_TYPE] = text(values.EMS_CONNECTION_TYPE, "unknown")
    cloud = RrcCloud(tree)
    entry, clock, stack = await setup(hass, cloud)
    try:
        for path in values.HYBRID_PATHS:
            assert cloud.requested(path) == 1, path
        found = entries(hass, entry)
        for unique_id in (CONNECTION, *HYBRID_IDS):
            assert found[unique_id].disabled_by is er.RegistryEntryDisabler.INTEGRATION
        await enable(hass, entry, CONNECTION, *HYBRID_IDS)
        max_supply = state(hass, entry, MAX_SUPPLY)
        assert float(max_supply.state) == 60.0
        assert max_supply.attributes["unit_of_measurement"] == "°C"
        # F-03: the bus not set up yet is its own state, not "unknown".
        assert state(hass, entry, CONNECTION).state == "not_configured"
        # Another unit in the regular cycle: no value, nothing guessed.
        cloud.tree[values.HYBRID_MAX_SUPPLY_TEMPERATURE] = number(
            values.HYBRID_MAX_SUPPLY_TEMPERATURE, 140.0, "F"
        )
        cloud.tree[values.EMS_CONNECTION_TYPE] = text(
            values.EMS_CONNECTION_TYPE, "wired"
        )
        clock.now += 3600
        await entry.runtime_data.coordinators[0].async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, MAX_SUPPLY).state == "unavailable"
        assert state(hass, entry, CONNECTION).state == "wired"
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("heat_source_type", ["HeatPump", "Boiler", None])
async def test_other_types_never_read_the_hybrid_values(
    hass: HomeAssistant, heat_source_type: str | None
) -> None:
    """Case 2."""
    cloud = RrcCloud(plant(heat_source_type))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        requested = cloud.all_requested()
        assert values.EMS_CONNECTION_TYPE in requested
        assert not set(values.HYBRID_PATHS) & requested
        assert not set(HYBRID_IDS) & set(entries(hass, entry))
    finally:
        await teardown(hass, entry, stack)


async def test_missing_hybrid_values_give_nothing_and_no_warning(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Case 3: the paths answer 404; the discovery completes."""
    cloud = RrcCloud(plant("Hybrid"))
    for path in values.HYBRID_PATHS:
        cloud.down[path] = 404
    caplog.set_level(logging.WARNING)
    entry, clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        for path in values.HYBRID_PATHS:
            assert cloud.requested(path) >= 1
        assert not set(HYBRID_IDS) & set(entries(hass, entry))
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not set(HYBRID_IDS) & set(entries(hass, entry))
        assert not [
            record
            for record in caplog.records
            if record.levelno >= logging.WARNING
            and record.name.startswith(PACKAGE)
            and "hybrid" in record.getMessage().casefold()
        ]
    finally:
        await teardown(hass, entry, stack)


async def test_the_bus_connection_answering_500_gives_no_entity(
    hass: HomeAssistant,
) -> None:
    tree = plant(None)
    del tree[values.EMS_CONNECTION_TYPE]
    cloud = RrcCloud(tree)
    entry, clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        assert cloud.requested(values.EMS_CONNECTION_TYPE) == 1
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert CONNECTION not in entries(hass, entry)
    finally:
        await teardown(hass, entry, stack)
