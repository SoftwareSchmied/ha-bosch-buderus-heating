"""L-04: how the heat generator is connected to a room controller.

The component list (``/system/info``) decides: the first row with the token
8 and its type number (205 OpenTherm, 206 IRTS, 211 on/off, 219 heat
interface unit, anything else EMS). An empty list, or one the controller
reports unavailable or unused, is EMS. Without a list the sensor is
unavailable. Only the token and the type are read; a version, serial number
or name in the list never shows. Expected, untested on a real installation.
"""

from __future__ import annotations

import json
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_service_values as values
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.rrc_system_entities import (
    APPLIANCE_CONNECTION,
    build_sensors,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
UNIQUE_ID = f"{GW}:system:info:appliance_connection"
# Marker texts that must never leave the component list.
SERIAL = "SERIAL-MARKER-4711"
VERSION = "NF01.06-MARKER"
NAME = "PRODUCT-NAME-MARKER"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def info(rows: list[object], **fields: object) -> Resource:
    return parse_resource(
        {
            "id": values.SYSTEM_INFO,
            "type": "arrayData",
            "writeable": 0,
            "recordable": 0,
            "values": rows,
            **fields,
        }
    )


def row(token: object, type_id: object, **extra: object) -> dict[str, object]:
    return {
        "Tok": token,
        "Id": type_id,
        "Ver": VERSION,
        "SerialNumber": SERIAL,
        "ProductName": NAME,
        **extra,
    }


def heat_sources_info(rows: list[object]) -> Resource:
    return parse_resource(
        {"id": values.HEAT_SOURCE_INFO, "type": "arrayData", "values": rows}
    )


def heat_source_type(value: str) -> Resource:
    return parse_resource(
        {"id": values.HEAT_SOURCE_TYPE, "type": "stringValue", "value": value}
    )


# ------------------------------------------------------------ pure rules
@pytest.mark.parametrize(
    ("type_id", "expected"),
    [
        ("205", "opentherm"),
        ("206", "irts"),
        ("211", "on_off"),
        ("219", "hiu"),
        ("999", "ems"),
        ("0", "ems"),
        ("abc", "ems"),
        (205, "opentherm"),
    ],
)
def test_the_first_row_with_token_8_decides(type_id: object, expected: str) -> None:
    assert values.appliance_connection(info([row("8", type_id)])) == expected


def test_only_the_first_token_8_row_counts_also_with_numbers() -> None:
    rows = [row("3", "219"), row(8, "206"), row("8", "205")]
    assert values.appliance_connection(info(rows)) == "irts"
    # Rows of another shape are skipped, not taken as EMS.
    assert values.appliance_connection(info(["x", 3, row("8", "211")])) == "on_off"


@pytest.mark.parametrize(
    "resource",
    [
        info([]),
        info([row("3", "205")]),
        info([row("8", "205")], available="false"),
        info([row("8", "205")], used="false"),
    ],
    ids=["empty", "no_token_8", "unavailable", "unused"],
)
def test_an_empty_or_unusable_list_is_ems(resource: Resource) -> None:
    assert values.appliance_connection(resource) == "ems"


def test_without_a_list_nothing_is_guessed() -> None:
    assert values.appliance_connection(None) is None
    no_list = parse_resource(
        {"id": values.SYSTEM_INFO, "type": "stringValue", "value": "x"}
    )
    assert values.appliance_connection(no_list) is None


def test_the_appliance_follows_the_heat_source_list_and_type() -> None:
    empty = heat_sources_info([])
    listed = heat_sources_info([{"Tok": "8", "Id": "4711"}])
    pump = heat_source_type("HeatPump")
    boiler = heat_source_type("Boiler")
    assert values.appliance("ems", empty, pump) == "no_appliance"
    assert values.appliance("opentherm", empty, pump) == "no_appliance"
    assert values.appliance("ems", listed, pump) == "heat_pump"
    assert values.appliance("ems", listed, heat_source_type("heat_pump")) == (
        "heat_pump"
    )
    assert values.appliance("ems", listed, boiler) == "ems"
    assert values.appliance("ems", None, None) == "ems"
    assert values.appliance("irts", listed, pump) == "irts"
    assert values.appliance("hiu", None, boiler) == "hiu"


def test_the_sensor_exists_on_every_controller() -> None:
    """Disabled diagnostic; also without a component list (then
    unavailable)."""
    assert APPLIANCE_CONNECTION in build_sensors({}, RRC_CONTEXT)
    assert APPLIANCE_CONNECTION.entity_registry_enabled_default is False
    assert APPLIANCE_CONNECTION.entity_category is not None
    assert APPLIANCE_CONNECTION.options == list(values.CONNECTIONS)


# ------------------------------------------------------ through the setup
def entries(hass: HomeAssistant, entry) -> dict[str, er.RegistryEntry]:
    registry = er.async_get(hass)
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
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


async def enable(hass: HomeAssistant, entry) -> None:
    registry = er.async_get(hass)
    registry.async_update_entity(
        entries(hass, entry)[UNIQUE_ID].entity_id, disabled_by=None
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def tree(*rows: dict[str, object]) -> dict[str, Resource]:
    resources = load_tree("rrc/ct200-shapes.json")
    resources[values.SYSTEM_INFO] = info(list(rows))
    resources[values.HEAT_SOURCE_TYPE] = heat_source_type("HeatPump")
    resources[values.HEAT_SOURCE_INFO] = heat_sources_info([{"Tok": "8", "Id": "4711"}])
    heat_sources = resources["/heatSources"]
    resources["/heatSources"] = replace(
        heat_sources,
        references=(
            *heat_sources.references,
            ResourceReference(values.HEAT_SOURCE_INFO),
        ),
    )
    return resources


async def test_an_opentherm_controller_shows_its_connection(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(tree(row("3", "150"), row("8", "205")))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        item = entries(hass, entry)[UNIQUE_ID]
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert item.entity_category is not None
        assert item.translation_key == "rrc_appliance_connection"
        await enable(hass, entry)
        state = hass.states.get(item.entity_id)
        assert state.state == "opentherm"
        assert state.attributes["appliance"] == "opentherm"
        # Case 4: no serial number, name or version, neither in the entity
        # nor in the diagnostics.
        shown = json.dumps(dict(state.attributes)) + state.state
        report = await async_get_config_entry_diagnostics(hass, entry)
        features = json.dumps(report["gateways"][0]["rrc_features"])
        for marker in (SERIAL, VERSION, NAME):
            assert (marker in shown) is False, marker
            assert (marker in features) is False, marker
        assert (SERIAL in json.dumps(report)) is False
        assert set(state.attributes) <= {
            "appliance",
            "device_class",
            "friendly_name",
            "icon",
            "options",
        }
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


async def test_ems_with_a_heat_pump_and_without_a_list(hass: HomeAssistant) -> None:
    """An empty list is EMS (the attribute names the heat pump); once the
    list is not read any more, the sensor is unavailable."""
    cloud = RrcCloud(tree())
    entry, clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry)
        entity_id = entries(hass, entry)[UNIQUE_ID].entity_id
        state = hass.states.get(entity_id)
        assert state.state == "ems"
        assert state.attributes["appliance"] == "heat_pump"
        coordinator = entry.runtime_data.coordinators[0]
        # The heat source list empties in a regular cycle: no appliance.
        cloud.tree[values.HEAT_SOURCE_INFO] = heat_sources_info([])
        before = cloud.requested(values.HEAT_SOURCE_INFO)
        clock.now += 2 * 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert cloud.requested(values.HEAT_SOURCE_INFO) > before
        assert hass.states.get(entity_id).attributes["appliance"] == "no_appliance"
    finally:
        await teardown(hass, entry, stack)


async def test_without_the_component_list_the_sensor_is_unavailable(
    hass: HomeAssistant,
) -> None:
    resources = load_tree("rrc/ct200-shapes.json")
    assert values.SYSTEM_INFO not in resources  # answers HTTP 500
    cloud = RrcCloud(resources)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert values.SYSTEM_INFO in cloud.all_requested()
        await enable(hass, entry)
        state = hass.states.get(entries(hass, entry)[UNIQUE_ID].entity_id)
        assert state.state == STATE_UNAVAILABLE
    finally:
        await teardown(hass, entry, stack)


async def test_an_unavailable_list_is_ems_and_a_boiler_is_ems(
    hass: HomeAssistant,
) -> None:
    resources = tree(row("8", "219"))
    resources[values.SYSTEM_INFO] = info([row("8", "219")], available="false")
    resources[values.HEAT_SOURCE_TYPE] = heat_source_type("Boiler")
    cloud = RrcCloud(resources)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry)
        state = hass.states.get(entries(hass, entry)[UNIQUE_ID].entity_id)
        assert state.state == "ems"
        assert state.attributes["appliance"] == "ems"
    finally:
        await teardown(hass, entry, stack)
