"""L-24: heating, hot water and the electric heater of a room controller,
from its status icons (``/gateway/ui/icons``).

The list is read once per discovery as an optional leaf of ``/gateway`` and
then with the live values. A list of any length is read (its first 64
entries); an entry that is no text or longer than 32 characters counts as
one unknown icon (S-18, S-28). Only the 28 known icons count, others are
counted in the diagnostics and never shown. Expected, untested on a real
installation.
"""

from __future__ import annotations

import json
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_contracts
from custom_components.bosch_buderus_heating import rrc_service_values as values
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    poll_group as resource_poll_group,
)
from custom_components.bosch_buderus_heating.rrc_system_entities import (
    build_icon_states,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
ICONS = values.UI_ICONS
HEATING = f"{GW}:gateway:ui:icons:heating"
HOT_WATER = f"{GW}:gateway:ui:icons:hot_water"
HEATER = f"{GW}:gateway:ui:icons:electric_heater"
ALL_KNOWN = (
    "eco on",
    "eco off",
    "ch on",
    "ch off",
    "ch on hp",
    "ch off hp",
    "dhw on",
    "dhw off",
    "standby",
    "no ems",
    "optimum start",
    "low_noise",
    "hyb_none",
    "hyb_hp",
    "hyb_appl",
    "hyb_both",
    "fireplace",
    "calendar",
    "away",
    "boost",
    "error",
    "warning",
    "maintenance",
    "locking",
    "eheater active",
    "mixed active",
    "cooling",
    "window_open",
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def icons(value: object) -> Resource:
    return parse_resource(
        {"id": ICONS, "type": "stringArray", "writeable": 0, "value": value}
    )


def states(value: object) -> tuple[bool | None, bool | None, bool | None]:
    found = values.icon_list(icons(value))
    return tuple(  # type: ignore[return-value]
        values.icon_state(found, state) for state in values.ICON_STATES
    )


# ------------------------------------------------------------ pure rules
def test_all_28_icons_are_known() -> None:
    assert frozenset(ALL_KNOWN) == values.KNOWN_ICONS
    assert len(values.KNOWN_ICONS) == 28


def test_heating_on_hot_water_off() -> None:
    """Case 1."""
    assert states(["ch on hp", "dhw off"]) == (True, False, False)
    assert states(["ch on", "dhw on", "eheater active"]) == (True, True, True)
    assert states(["ch off", "dhw off"]) == (False, False, False)
    assert states(["ch off hp"]) == (False, None, False)


def test_an_empty_list_knows_only_the_electric_heater() -> None:
    """Case 2."""
    assert states([]) == (None, None, False)


@pytest.mark.parametrize(
    "value",
    [None, "ch on", {"0": "ch on"}, 3],
    ids=["null", "text", "object", "number"],
)
def test_no_list_leaves_everything_unknown(value: object) -> None:
    """Case 3: no crash, every state unknown."""
    assert states(value) == (None, None, None)


@pytest.mark.parametrize(
    "value",
    [
        ["ch on", 3, "dhw off"],
        ["ch on", None, "dhw off"],
        ["ch on", "x" * 33, "dhw off"],
        ["ch on", {"a": 1}, ["b"], "dhw off"],
    ],
    ids=["number", "null_item", "long", "nested"],
)
def test_a_bad_entry_is_one_unknown_icon(value: list[object]) -> None:
    """S-28: the rest of the list stays valid."""
    found = values.icon_list(icons(value))
    assert found is not None
    assert len(found) == len(value)
    assert values.known_icons(found) == ("ch on", "dhw off")
    assert values.unknown_icon_count(found) == len(value) - 2
    assert states(value) == (True, False, False)


def test_a_long_list_is_read_up_to_the_guard() -> None:
    """S-18/S-28: more than 16 icons are fine; only the first 64 count."""
    long = ["standby"] * 20 + ["ch on", "dhw on"]
    assert states(long) == (True, True, False)
    found = values.icon_list(icons(long))
    assert found is not None and len(found) == 22
    absurd = ["standby"] * values.MAX_ICONS + ["ch on"]
    found = values.icon_list(icons(absurd))
    assert found is not None and len(found) == values.MAX_ICONS == 64
    assert states(absurd) == (None, None, False)


def test_texts_of_32_characters_are_valid() -> None:
    assert values.icon_list(icons(["x" * 32])) == ("x" * 32,)
    assert values.icon_list(icons(["x" * 33])) == (values.UNREADABLE_ICON,)


def test_a_list_in_values_is_read_as_well() -> None:
    resource = parse_resource(
        {"id": ICONS, "type": "stringArray", "values": ["ch on", "dhw off"]}
    )
    assert values.icon_list(resource) == ("ch on", "dhw off")


def test_unknown_icons_are_counted_never_shown() -> None:
    """Case 4."""
    found = values.icon_list(icons(["foo", "ch on", "ch on", "bar"]))
    assert found is not None
    assert values.known_icons(found) == ("ch on",)
    assert values.unknown_icon_count(found) == 2
    assert values.icon_state(found, "heating") is True


def test_the_states_exist_once_the_list_was_read() -> None:
    """Case 5: no list, no entity."""
    assert build_icon_states({}, RRC_CONTEXT) == ()
    keys = {item.key for item in build_icon_states({ICONS: icons([])}, RRC_CONTEXT)}
    assert keys == {
        "rrc_heating_active",
        "rrc_hot_water_active",
        "rrc_electric_heater_active",
    }
    unavailable = parse_resource(
        {"id": ICONS, "type": "stringArray", "value": [], "available": "false"}
    )
    assert build_icon_states({ICONS: unavailable}, RRC_CONTEXT) == ()


def test_the_list_is_an_optional_leaf_read_with_the_live_values() -> None:
    assert rrc_contracts.optional_children("/gateway") == (ICONS,)
    assert resource_poll_group(icons([]), rrc_plant=True) is PollGroup.FAST
    assert rrc_contracts.is_mirror(ICONS)


# ------------------------------------------------------ through the setup
def entries(hass: HomeAssistant, entry) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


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


def state(hass: HomeAssistant, entry, unique_id: str):
    return hass.states.get(entries(hass, entry)[unique_id].entity_id)


async def test_the_icons_become_three_enabled_states(hass: HomeAssistant) -> None:
    tree = load_tree("rrc/ct200-shapes.json")
    # The controller does not list the leaf: it is read all the same.
    assert ICONS not in {ref.path for ref in tree["/gateway"].references}
    tree[ICONS] = icons(["ch on hp", "dhw off", "foo"])
    cloud = RrcCloud(tree)
    entry, clock, stack = await setup(hass, cloud)
    try:
        found = entries(hass, entry)
        for unique_id in (HEATING, HOT_WATER, HEATER):
            item = found[unique_id]
            assert item.domain == "binary_sensor"
            assert item.disabled_by is None
            assert item.entity_category is None
            assert item.translation_key and item.translation_key.startswith("rrc_")
        # The list itself is no entity.
        assert f"{GW}:gateway:ui:icons" not in found
        heating = state(hass, entry, HEATING)
        assert heating.state == STATE_ON
        assert heating.attributes["icons"] == ["ch on hp", "dhw off"]
        assert state(hass, entry, HOT_WATER).state == STATE_OFF
        assert state(hass, entry, HEATER).state == STATE_OFF
        assert "icons" not in state(hass, entry, HOT_WATER).attributes
        report = await async_get_config_entry_diagnostics(hass, entry)
        system = report["gateways"][0]["rrc_features"]["contracts"]["system"]
        assert system["ui_icons"] == {
            "present": True,
            "valid": True,
            "count": 3,
            "unknown_icon_count": 1,
        }
        assert "foo" not in json.dumps(report)

        # The live values: the next fast cycle shows the new list.
        coordinator = entry.runtime_data.coordinators[0]
        cloud.tree[ICONS] = replace(
            cloud.tree[ICONS], value=["ch off", "dhw on", "eheater active"]
        )
        clock.now += 120
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, HEATING).state == STATE_OFF
        assert state(hass, entry, HOT_WATER).state == STATE_ON
        assert state(hass, entry, HEATER).state == STATE_ON

        # S-28: a bad entry in a long list counts as unknown, the rest stays.
        cloud.tree[ICONS] = replace(
            cloud.tree[ICONS], value=[*(["standby"] * 18), "ch on", None, "x" * 40]
        )
        clock.now += 120
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, HEATING).state == STATE_ON
        assert state(hass, entry, HOT_WATER).state == STATE_UNKNOWN
        assert state(hass, entry, HEATING).attributes["icons"] == ["standby", "ch on"]
        report = await async_get_config_entry_diagnostics(hass, entry)
        system = report["gateways"][0]["rrc_features"]["contracts"]["system"]
        assert system["ui_icons"]["count"] == 21
        assert system["ui_icons"]["unknown_icon_count"] == 2
        # No list: every state unknown; a failed read: unavailable.
        cloud.tree[ICONS] = replace(cloud.tree[ICONS], value="ch on")
        clock.now += 120
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        for unique_id in (HEATING, HOT_WATER, HEATER):
            assert state(hass, entry, unique_id).state == STATE_UNKNOWN
        assert "icons" not in state(hass, entry, HEATING).attributes
        # A refused read: unavailable (a server error keeps the last
        # reading, as for every other value).
        cloud.down[ICONS] = 403
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, HEATING).state == STATE_UNAVAILABLE
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_controller_without_the_icons_gets_no_states(
    hass: HomeAssistant,
) -> None:
    """Case 5: the read answers HTTP 500, the discovery completes."""
    cloud = RrcCloud(load_tree("rrc/ct200-shapes.json"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        assert cloud.requested(ICONS) == 1
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        found = entries(hass, entry)
        assert not {HEATING, HOT_WATER, HEATER} & set(found)
    finally:
        await teardown(hass, entry, stack)


async def test_other_gateways_never_read_the_icons(hass: HomeAssistant) -> None:
    cloud = RrcCloud(
        load_tree("captures/k40-cloud-2026-11-05.json"),
        forbidden=set(),
        missing_as_500=False,
    )
    entry, _clock, stack = await setup(hass, cloud, Gateway(GW, device_type="k40"))
    try:
        assert ICONS not in cloud.all_requested()
    finally:
        await teardown(hass, entry, stack)
