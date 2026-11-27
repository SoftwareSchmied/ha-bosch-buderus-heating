"""The delete marker of each holiday slot (``/system/holidayModes/hmN/delete``).

The older holiday format reports a delete marker per slot ("TRUE" or
"FALSE"). Its reading shows on or off, and each slot's reading has a name
with the number of its slot, so that every one gets an entity ID of its own
instead of the same one with "_2", "_3" ... How an installation of
0.9.3-beta.6 or before gets these entity IDs is in test_given_entity_ids.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.resource_catalog import (
    UNKNOWN_FLAG,
    resource_name,
    unknown_entity_kind,
)

PLANT = "holidays_legacy"
SLOT_2 = "gateway-one:system:holidayModes:hm2:delete"
SLOT_4 = "gateway-one:system:holidayModes:hm4:delete"
PATH_2 = "/system/holidayModes/hm2/delete"
PATH_4 = "/system/holidayModes/hm4/delete"
DASH = " \N{EN DASH} "
# The entity IDs of the names with the slot number (the update from
# 0.9.3-beta.6: see test_given_entity_ids).
AFTER = {
    "en": {
        SLOT_2: "sensor.heating_system_holiday_2_delete",
        SLOT_4: "sensor.heating_system_holiday_4_delete",
    },
    "de": {
        SLOT_2: "sensor.heating_anlage_urlaubszeit_2_loschen",
        SLOT_4: "sensor.heating_anlage_urlaubszeit_4_loschen",
    },
}


def _entry(hass, freezer):
    from tests import test_x40_golden as golden

    freezer.move_to(golden.FROZEN)
    return golden.managed_entry(hass, golden.PLANTS[PLANT].gateway)


def _cloud(value: Any = None):
    """The plant of the golden master; with ``value`` as the delete marker
    of both slots."""
    from tests import test_x40_golden as golden

    tree = golden.with_containers(golden.load_tree(golden.PLANTS[PLANT].source))
    if value is not None:
        for path in (PATH_2, PATH_4):
            tree[path] = replace(tree[path], value=value)
    return golden.RrcCloud(tree, forbidden=set(), missing_as_500=False)


def _ids(hass, entry) -> dict[str, str]:
    return {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.unique_id in (SLOT_2, SLOT_4)
    }


async def _start(
    hass, entry, value: Any = None
) -> tuple[dict[str, str], list[str], dict[str, Any]]:
    """One start of the plant (managed entry, real setup and its first
    discovery): the entity IDs of the delete markers, the entity IDs that
    changed during the start and the states of the delete markers; then it
    stops."""
    from tests import test_x40_golden as golden

    plant = golden.PLANTS[PLANT]
    changed: list[str] = []

    @callback
    def note(event) -> None:
        if "old_entity_id" in event.data:
            changed.append(
                f"{event.data['old_entity_id']} -> {event.data['entity_id']}"
            )

    unsubscribe = hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, note)
    try:
        with golden.cloud_patches(_cloud(value), golden.Clock(), plant.gateway):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await golden.wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            ids = _ids(hass, entry)
            states = {key: hass.states.get(entity_id) for key, entity_id in ids.items()}
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    finally:
        unsubscribe()
    return ids, changed, states


# --- names and states ---------------------------------------------------------


@pytest.mark.parametrize(
    ("language", "two", "four"),
    [
        ("en", f"Holiday 2{DASH}Delete", f"Holiday 4{DASH}Delete"),
        ("de", f"Urlaubszeit 2{DASH}Löschen", f"Urlaubszeit 4{DASH}Löschen"),
    ],
)
def test_each_holiday_slot_names_its_delete_marker_with_its_number(language, two, four):
    assert resource_name(PATH_2, language=language) == two
    assert resource_name(PATH_4, language=language) == four
    # Other paths keep their names (the other fields of a slot: see
    # test_given_entity_ids).
    assert resource_name("/system/holidayModes/hm2/delete/x", language="en") == "X"
    assert resource_name("/heatingCircuits/hc1/delete", language="en") == "Delete"
    assert resource_name("/system/other/hm2/delete", language="en") == "Delete"


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_a_new_installation_gives_each_delete_marker_an_entity_id_of_its_own(
    hass, freezer, language
):
    """A new installation: one entity ID per slot, none with "_2"; no
    entity ID changes during the start."""
    hass.config.language = language
    ids, changed, _ = await _start(hass, _entry(hass, freezer))
    assert ids == AFTER[language]
    assert changed == []
    registry = er.async_get(hass)
    for entity_id in ids.values():
        item = registry.async_get(entity_id)
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert item.translation_key == "on_off_state"
    assert registry.async_get(ids[SLOT_2]).original_name == (
        f"System{DASH}Holiday 2{DASH}Delete"
        if language == "en"
        else f"Anlage{DASH}Urlaubszeit 2{DASH}Löschen"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("value", "state"),
    [
        (None, "off"),  # the plant's own "FALSE"
        ("FALSE", "off"),
        ("TRUE", "on"),
        ("false", "off"),
        ("true", "on"),
        ("True", "on"),
        (" true ", "on"),
        (0, "off"),
        (1, "on"),
        (1.0, "on"),
        ("maybe", "unknown"),
        ("", "unknown"),
        (2, "unknown"),
    ],
)
async def test_the_delete_marker_shows_on_or_off(hass, freezer, value, state):
    """The reading shows on or off for every spelling of true and false
    (also 1 and 0); anything else is unknown, never the raw value."""
    entry = _entry(hass, freezer)
    ids, _, _ = await _start(hass, entry, value)
    registry = er.async_get(hass)
    for entity_id in ids.values():
        registry.async_update_entity(entity_id, disabled_by=None)
    _, _, states = await _start(hass, entry, value)
    assert {key: item.state for key, item in states.items()} == {
        SLOT_2: state,
        SLOT_4: state,
    }
    for item in states.values():
        assert item.attributes["options"] == ["on", "off"]
        assert item.attributes["device_class"] == "enum"


@pytest.mark.parametrize("value", ["FALSE", "TRUE", "false", 0, 1, 1.0, "maybe"])
def test_a_delete_marker_is_a_flag_whatever_its_value(value):
    from tests import test_x40_golden as golden

    tree = golden.load_tree(golden.PLANTS[PLANT].source)
    resource = replace(tree[PATH_2], value=value)
    assert unknown_entity_kind(resource) == UNKNOWN_FLAG
    # The other fields of a slot stay what they were.
    assert unknown_entity_kind(tree["/system/holidayModes/hm2/hcMode"]) != UNKNOWN_FLAG


def test_a_delete_marker_without_a_scalar_value_gets_no_entity():
    from tests import test_x40_golden as golden

    tree = golden.load_tree(golden.PLANTS[PLANT].source)
    assert unknown_entity_kind(replace(tree[PATH_2], value=None)) is None
