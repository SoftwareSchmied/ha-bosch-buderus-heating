"""X114: entity IDs follow the current names, once per config entry.

At the first start with this version the entity IDs Home Assistant gave to
the names of then are noted; when an entity is registered again with
another name, its entity ID moves to the one of the new name, once the
entity is added (or right away when it is disabled) and only to a free
entity ID. Entity IDs set in Home Assistant stay. Every value is synthetic;
the registry entries and their entity IDs are made by Home Assistant itself.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.recorder import DATA_INSTANCE
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import entity_id_names
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.entity_id_names import (
    KEPT_ISSUE,
    PAGE,
    RENAMED_ISSUE,
    ROUND,
    STORAGE_PREFIX,
    async_start_entity_id_names,
)
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed

AREA_IN_ENTITY_ID = hasattr(er, "EntityNamePart")
ARROW = " \N{RIGHTWARDS ARROW} "


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={}, version=4)
    entry.add_to_hass(hass)
    return entry


def _device(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    name: str = "Heat pump",
    key: str = "gw",
) -> dr.DeviceEntry:
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, key)}, name=name
    )


def _register(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device: dr.DeviceEntry | None,
    unique_id: str,
    name: str,
    *,
    domain: str = "sensor",
    **kwargs: Any,
) -> er.RegistryEntry:
    """Register (or register again) an entity the way the entity platform
    does: Home Assistant makes a new entity ID from the name and updates the
    names of an existing entry."""
    return er.async_get(hass).async_get_or_create(
        domain,
        DOMAIN,
        unique_id,
        config_entry=entry,
        device_id=device.id if device is not None else None,
        has_entity_name=True,
        object_id_base=name,
        original_name=name,
        **kwargs,
    )


def _added(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> None:
    """The entity writes its first state: Home Assistant added it."""
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None
    hass.states.async_set(entity_id, "1")


def _entity_id(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id is not None
    return entity_id


def _issue(hass: HomeAssistant, kind: str, entry: MockConfigEntry) -> Any:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{kind}_{entry.entry_id}")


async def _start(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await async_start_entity_id_names(hass, entry)
    await hass.async_block_till_done()


async def test_an_entity_id_of_the_old_name_moves_to_the_new_one(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:boost", "HC 1: Boost")
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_hc_1_boost"
    await _start(hass, entry)
    # The new version registers the entity with its new name and adds it.
    _register(hass, entry, device, "gw:boost", "Heating circuit 1 \N{EN DASH} Boost")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_hc_1_boost"
    _added(hass, "gw:boost")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_heating_circuit_1_boost"
    issue = _issue(hass, RENAMED_ISSUE, entry)
    assert issue is not None
    assert issue.translation_placeholders == {
        "count": "1",
        "entities": "sensor.heat_pump_hc_1_boost"
        + ARROW
        + "sensor.heat_pump_heating_circuit_1_boost",
    }
    assert issue.data == {"entry_id": entry.entry_id}
    assert not issue.is_fixable
    assert _issue(hass, KEPT_ISSUE, entry) is None
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert stored["rounds"] == [ROUND]
    assert stored["pending"] == []
    assert stored["renamed"] == [
        ["sensor.heat_pump_hc_1_boost", "sensor.heat_pump_heating_circuit_1_boost"]
    ]


async def test_an_entity_id_set_in_home_assistant_stays(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:boost", "HC 1: Boost")
    er.async_get(hass).async_update_entity(
        "sensor.heat_pump_hc_1_boost", new_entity_id="sensor.my_boost"
    )
    await _start(hass, entry)
    _register(hass, entry, device, "gw:boost", "Heating circuit 1 \N{EN DASH} Boost")
    _added(hass, "gw:boost")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:boost") == "sensor.my_boost"
    assert _issue(hass, RENAMED_ISSUE, entry) is None


async def test_a_disabled_entity_moves_without_being_added(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    for disabled_by in (
        er.RegistryEntryDisabler.USER,
        er.RegistryEntryDisabler.INTEGRATION,
    ):
        _register(
            hass,
            entry,
            device,
            f"gw:{disabled_by.value}",
            f"Old {disabled_by.value}",
            disabled_by=disabled_by,
        )
    await _start(hass, entry)
    for disabled_by in (
        er.RegistryEntryDisabler.USER,
        er.RegistryEntryDisabler.INTEGRATION,
    ):
        _register(
            hass, entry, device, f"gw:{disabled_by.value}", f"New {disabled_by.value}"
        )
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:user") == "sensor.heat_pump_new_user"
    assert _entity_id(hass, "gw:integration") == "sensor.heat_pump_new_integration"
    # The disabled state stays as it was.
    assert er.async_get(hass).async_get("sensor.heat_pump_new_user").disabled_by is (
        er.RegistryEntryDisabler.USER
    )


async def test_an_entity_moves_only_once_home_assistant_added_it(
    hass: HomeAssistant,
) -> None:
    """Never while Home Assistant adds the entity: a restored state is not one
    of the entity."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    hass.states.async_set("sensor.heat_pump_old", "unavailable", {"restored": True})
    _register(hass, entry, device, "gw:a", "New")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"


async def test_a_shown_name_changed_before_the_registration_waits(
    hass: HomeAssistant,
) -> None:
    """A disabled reading next to its control gets "(state)" in the registry
    before its entity is registered: it waits for the name its entity ID is
    made of."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(
        hass,
        entry,
        device,
        "gw:a",
        "Old",
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    await _start(hass, entry)
    er.async_get(hass).async_update_entity(
        "sensor.heat_pump_old", original_name="Old (state)"
    )
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        "gw:a",
        config_entry=entry,
        device_id=device.id,
        has_entity_name=True,
        object_id_base="New",
        original_name="New (state)",
    )
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"


async def test_a_taken_entity_id_keeps_the_old_one(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    # Another integration has the entity ID of the new name.
    er.async_get(hass).async_get_or_create(
        "sensor", "template", "mine", suggested_object_id="heat_pump_new"
    )
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    assert _issue(hass, RENAMED_ISSUE, entry) is None
    # Not tried: no change of an entity ID was refused.
    assert "could not be changed" not in caplog.text
    issue = _issue(hass, KEPT_ISSUE, entry)
    assert issue.translation_placeholders == {
        "count": "1",
        "entities": "sensor.heat_pump_old" + ARROW + "sensor.heat_pump_new",
    }


async def test_an_entity_id_held_by_a_moving_entity_waits_for_it(
    hass: HomeAssistant,
) -> None:
    """A takes B's old name, B gets a new one: A waits until B moved."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old A")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "Old B")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old_a"
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:b")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:b") == "sensor.heat_pump_new_b"
    # B's entity still removes its state under its old entity ID.
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old_a"
    hass.states.async_remove("sensor.heat_pump_old_b")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old_b"


async def test_an_unchanged_name_leaves_the_list(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Same")
    _register(hass, entry, device, "gw:b", "Old")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "Same")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert [item["entity_id"] for item in stored["pending"]] == ["sensor.heat_pump_old"]
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_same"
    await entry._async_process_on_unload(hass)


async def test_the_round_runs_once_per_entry(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    await _start(hass, entry)  # a new installation: nothing to note
    assert hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]["rounds"] == [ROUND]
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)  # a later start
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"


async def test_the_list_survives_a_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:b")
    await hass.async_block_till_done()
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert [item["entity_id"] for item in stored["pending"]] == ["sensor.heat_pump_old"]
    assert stored["renamed"] == [["sensor.heat_pump_old_b", "sensor.heat_pump_new_b"]]
    # The entry unloads before its other entity came back.
    await entry._async_process_on_unload(hass)
    await hass.async_block_till_done()
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"
    issue = _issue(hass, RENAMED_ISSUE, entry)
    assert issue.translation_placeholders["count"] == "2"


async def test_nothing_moves_after_the_entry_unloaded(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    await entry._async_process_on_unload(hass)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"


async def test_numbered_entity_ids_keep_their_order(hass: HomeAssistant) -> None:
    """Two gateways with the same device name: "_2" waits for the one
    without a number, then takes Home Assistant's next number."""
    entry = _entry(hass)
    first = _device(hass, entry, key="gw1")
    second = _device(hass, entry, key="gw2")
    _register(hass, entry, first, "gw1:a", "Old")
    _register(hass, entry, second, "gw2:a", "Old")
    assert _entity_id(hass, "gw2:a") == "sensor.heat_pump_old_2"
    await _start(hass, entry)
    _register(hass, entry, second, "gw2:a", "New")
    _added(hass, "gw2:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw2:a") == "sensor.heat_pump_old_2"
    _register(hass, entry, first, "gw1:a", "New")
    _added(hass, "gw1:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw1:a") == "sensor.heat_pump_new"
    assert _entity_id(hass, "gw2:a") == "sensor.heat_pump_new_2"


async def test_a_numbered_entity_id_with_a_name_of_its_own_loses_the_number(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:ch", "Status")
    _register(hass, entry, device, "gw:dhw", "Status")
    assert _entity_id(hass, "gw:dhw") == "sensor.heat_pump_status_2"
    await _start(hass, entry)
    for unique_id, name in (
        ("gw:ch", "Tariff status heating"),
        ("gw:dhw", "Tariff status hot water"),
    ):
        _register(hass, entry, device, unique_id, name)
        _added(hass, unique_id)
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:ch") == "sensor.heat_pump_tariff_status_heating"
    assert _entity_id(hass, "gw:dhw") == "sensor.heat_pump_tariff_status_hot_water"


async def test_a_new_device_name_comes_with_the_new_name(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    device = _device(hass, entry, name="Heating")
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    dr.async_get(hass).async_update_device(device.id, name="Heat pump")
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"


async def test_a_new_device_name_alone_moves_the_entity_id(hass: HomeAssistant) -> None:
    """The device has another name now (a radio device named after its list
    entry), the entity the same: its entity ID follows, as on a new
    installation; a disabled entity moves at once and still follows a new
    name of its own later."""
    entry = _entry(hass)
    device = _device(hass, entry, name="Room thermostat 10")
    _register(hass, entry, device, "gw:battery", "Battery low")
    _register(
        hass,
        entry,
        device,
        "gw:signal",
        "Signal",
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    await _start(hass, entry)
    dr.async_get(hass).async_update_device(device.id, name="Device 10")
    _register(hass, entry, device, "gw:battery", "Battery low")
    _added(hass, "gw:battery")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:battery") == "sensor.device_10_battery_low"
    assert _entity_id(hass, "gw:signal") == "sensor.device_10_signal"
    _register(hass, entry, device, "gw:signal", "Radio signal")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:signal") == "sensor.device_10_radio_signal"
    issue = _issue(hass, RENAMED_ISSUE, entry)
    # One line per entity, from its first to its last entity ID.
    assert sorted(issue.translation_placeholders["entities"].split(", ")) == [
        "sensor.room_thermostat_10_battery_low"
        + ARROW
        + "sensor.device_10_battery_low",
        "sensor.room_thermostat_10_signal" + ARROW + "sensor.device_10_radio_signal",
    ]
    assert issue.translation_placeholders["count"] == "2"
    await entry._async_process_on_unload(hass)


async def test_a_device_name_set_in_home_assistant_stays_in_front(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    dr.async_get(hass).async_update_device(device.id, name_by_user="Cellar")
    _register(hass, entry, device, "gw:a", "Old")
    assert _entity_id(hass, "gw:a") == "sensor.cellar_old"
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.cellar_new"


@pytest.mark.skipif(not AREA_IN_ENTITY_ID, reason="no area in front of entity IDs")
async def test_the_area_in_front_stays(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    area = ar.async_get(hass).async_create("Basement")
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    _register(hass, entry, device, "gw:a", "Old")
    assert _entity_id(hass, "gw:a") == "sensor.basement_heat_pump_old"
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.basement_heat_pump_new"


async def test_an_entity_id_of_an_earlier_layout_keeps_its_layout(
    hass: HomeAssistant,
) -> None:
    """An entity ID made before the area was put in front keeps the device
    name alone in front."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    area = ar.async_get(hass).async_create("Basement")
    dr.async_get(hass).async_update_device(device.id, area_id=area.id)
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"


async def test_a_move_of_0_9_3_beta_7_is_listed(hass: HomeAssistant) -> None:
    """The move of the renamed readings (``given_entity_ids``) runs before
    the entity is registered again: the notice names it too."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    er.async_get(hass).async_update_entity(
        "sensor.heat_pump_old", new_entity_id="sensor.heat_pump_new"
    )
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    issue = _issue(hass, RENAMED_ISSUE, entry)
    assert issue.translation_placeholders["entities"] == (
        "sensor.heat_pump_old" + ARROW + "sensor.heat_pump_new"
    )


async def test_the_round_ends_after_30_days(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer: Any
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:b")
    await hass.async_block_till_done()
    assert _issue(hass, RENAMED_ISSUE, entry) is not None
    freezer.tick(timedelta(days=31))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]["pending"] == []
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    # The notices end with the round.
    await entry._async_process_on_unload(hass)
    await _start(hass, entry)
    assert _issue(hass, RENAMED_ISSUE, entry) is None


async def test_the_notice_comes_back_at_the_next_start(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    ir.async_delete_issue(hass, DOMAIN, f"{RENAMED_ISSUE}_{entry.entry_id}")
    await entry._async_process_on_unload(hass)
    await _start(hass, entry)
    assert _issue(hass, RENAMED_ISSUE, entry) is not None


async def test_an_unreadable_list_starts_the_round(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    with patch(
        "homeassistant.helpers.storage.Store.async_load", side_effect=ValueError
    ):
        await async_start_entity_id_names(hass, entry)
    await hass.async_block_till_done()
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"


async def test_a_failure_never_stops_the_entry(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    with patch.object(
        entity_id_names.EntityIdNames, "note", side_effect=RuntimeError("secret")
    ):
        await async_start_entity_id_names(hass, entry)
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert warnings == [
        "Entity IDs could not be changed to the current names (RuntimeError)"
    ]


async def test_a_refused_move_keeps_the_entity_id(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    with patch.object(
        er.EntityRegistry, "async_update_entity", side_effect=ValueError("refused")
    ):
        _added(hass, "gw:a")
        await hass.async_block_till_done()
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    assert "An entity ID could not be changed (ValueError)" in caplog.text
    assert _issue(hass, KEPT_ISSUE, entry) is not None


async def test_entities_of_other_integrations_are_left_alone(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device = _device(hass, entry)
    other = er.async_get(hass).async_get_or_create(
        "sensor",
        "template",
        "x",
        config_entry=entry,
        device_id=device.id,
        has_entity_name=True,
        object_id_base="Old",
        original_name="Old",
    )
    await _start(hass, entry)
    er.async_get(hass).async_get_or_create(
        "sensor",
        "template",
        "x",
        config_entry=entry,
        device_id=device.id,
        has_entity_name=True,
        object_id_base="New",
        original_name="New",
    )
    hass.states.async_set(other.entity_id, "1")
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(other.entity_id) is not None


@pytest.mark.parametrize("language", LANGUAGES)
async def test_every_language(hass: HomeAssistant, language: str) -> None:
    """Names with the letters of each language (Cyrillic, Greek, accents):
    Home Assistant's entity ID of the old name moves to the one of the new
    name, as a new installation in that language gets it."""
    from custom_components.bosch_buderus_heating.name_translations import NAMES

    hass.config.language = language
    old = NAMES[language]["name_part_rrc_heating_mode"]
    new = NAMES[language]["name_part_rrc_selected_heating_schedule"]
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", old)
    old_id = _entity_id(hass, "gw:a")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", new)
    _added(hass, "gw:a")
    await hass.async_block_till_done()
    # A new installation in this language.
    fresh = MockConfigEntry(domain=DOMAIN, data={}, version=4)
    fresh.add_to_hass(hass)
    made = er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        "fresh:a",
        config_entry=fresh,
        device_id=_device(hass, fresh, key="fresh").id,
        has_entity_name=True,
        object_id_base=new,
        original_name=new,
    )
    assert _entity_id(hass, "gw:a") != old_id
    assert made.entity_id == _entity_id(hass, "gw:a") + "_2"


# ------------------------------------------- X129: an entity ID with a history


class _Recorder:
    """The answer of the recorder: the entity IDs with a history of their own."""

    def __init__(self, recorded: set[str], error: Exception | None) -> None:
        self.recorded = recorded
        self.error = error
        self.asked: list[str] = []

    async def __call__(
        self, hass: HomeAssistant, entity_ids: frozenset[str]
    ) -> frozenset[str]:
        self.asked.extend(sorted(entity_ids))
        if self.error is not None:
            raise self.error
        return frozenset(entity_ids & self.recorded)


@pytest.fixture
def recorder(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., _Recorder]:
    def use(recorded: set[str], error: Exception | None = None) -> _Recorder:
        answer = _Recorder(recorded, error)
        monkeypatch.setitem(hass.data, DATA_INSTANCE, object())
        monkeypatch.setattr(entity_id_names, "_async_recorded", answer)
        return answer

    return use


async def test_a_new_entity_id_with_a_history_of_its_own_keeps_the_old_one(
    hass: HomeAssistant, recorder: Callable[..., _Recorder]
) -> None:
    """Home Assistant does not merge two histories: it would keep the history
    of the entity under its old entity ID and continue the other one."""
    answer = recorder({"sensor.heat_pump_new"})
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:a")
    _added(hass, "gw:b")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    assert _entity_id(hass, "gw:b") == "sensor.heat_pump_new_b"
    assert _issue(hass, KEPT_ISSUE, entry).translation_placeholders == {
        "count": "1",
        "entities": "sensor.heat_pump_old" + ARROW + "sensor.heat_pump_new",
    }
    assert _issue(hass, RENAMED_ISSUE, entry).translation_placeholders == {
        "count": "1",
        "entities": "sensor.heat_pump_old_b" + ARROW + "sensor.heat_pump_new_b",
    }
    # Each entity ID is asked once.
    assert sorted(answer.asked) == ["sensor.heat_pump_new", "sensor.heat_pump_new_b"]


async def test_without_an_answer_of_the_recorder_the_entity_id_moves(
    hass: HomeAssistant,
    recorder: Callable[..., _Recorder],
    caplog: pytest.LogCaptureFixture,
) -> None:
    recorder({"sensor.heat_pump_new"}, RuntimeError("secret"))
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _added(hass, "gw:a")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_new"
    assert _issue(hass, KEPT_ISSUE, entry) is None
    assert (
        "The recorder could not say which entity IDs have a history (RuntimeError)"
        in caplog.text
    )
    # The error itself only in the details (debug).
    assert not [
        record
        for record in caplog.records
        if record.levelno >= logging.WARNING and "secret" in record.getMessage()
    ]


async def test_an_entity_id_moved_away_in_this_run_counts_as_free(
    hass: HomeAssistant, recorder: Callable[..., _Recorder]
) -> None:
    """The recorder moves the history of B in its own queue: the entity ID B
    leaves is free for A, whatever the recorder still has under it."""
    answer = recorder({"sensor.heat_pump_old_b"})
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old A")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "Old B")
    _added(hass, "gw:a")
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:b")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity_id(hass, "gw:b") == "sensor.heat_pump_new_b"
    hass.states.async_remove("sensor.heat_pump_old_b")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old_b"
    assert answer.asked == ["sensor.heat_pump_new_b"]


async def test_many_changes_come_in_numbered_parts(
    hass: HomeAssistant, freezer: Any
) -> None:
    entry = _entry(hass)
    renamed = [[f"sensor.old_{n}", f"sensor.new_{n}"] for n in range(2 * PAGE + 20)]
    # A part left from a longer list.
    left = f"{RENAMED_ISSUE}_{entry.entry_id}_4"
    ir.async_create_issue(
        hass,
        DOMAIN,
        left,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=f"{RENAMED_ISSUE}_pages",
    )
    names = entity_id_names.EntityIdNames(
        hass,
        entry,
        entity_id_names._store(hass, entry.entry_id),
        {
            "rounds": [ROUND],
            "started": dt_util.utcnow().isoformat(),
            "renamed": renamed,
            "kept": renamed[:3],
        },
    )
    names.start()
    issues = ir.async_get(hass)
    parts = [
        issues.async_get_issue(DOMAIN, f"{RENAMED_ISSUE}_{entry.entry_id}{suffix}")
        for suffix in ("", "_2", "_3")
    ]
    assert [part.translation_key for part in parts] == [f"{RENAMED_ISSUE}_pages"] * 3
    assert [
        (part.translation_placeholders["page"], part.translation_placeholders["pages"])
        for part in parts
    ] == [("1", "3"), ("2", "3"), ("3", "3")]
    assert {part.translation_placeholders["count"] for part in parts} == {"120"}
    listed = [
        pair.split(ARROW)
        for part in parts
        for pair in part.translation_placeholders["entities"].split(", ")
    ]
    assert listed == renamed
    assert len(parts[0].translation_placeholders["entities"].split(", ")) == PAGE
    assert issues.async_get_issue(DOMAIN, left) is None
    # Few entity IDs kept: one notice as before.
    kept = _issue(hass, KEPT_ISSUE, entry)
    assert kept.translation_key == KEPT_ISSUE
    assert set(kept.translation_placeholders) == {"count", "entities"}
    # The round ends: every part goes.
    freezer.tick(timedelta(days=31))
    names._show_notices()
    assert not [issue_id for domain, issue_id in issues.issues if domain == DOMAIN]


async def test_a_disabled_entity_is_not_watched(hass: HomeAssistant) -> None:
    """A disabled entity writes no state (enabled, its entry loads again)."""
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(
        hass,
        entry,
        device,
        "gw:a",
        "Old",
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    _register(hass, entry, device, "gw:b", "Old B")
    names = entity_id_names.EntityIdNames(
        hass, entry, entity_id_names._store(hass, entry.entry_id), {}
    )
    names.note()
    names.start()
    await hass.async_block_till_done()
    assert len(names.pending) == 2
    assert names._watched == frozenset({"sensor.heat_pump_old_b"})
    names.close()


def _round_of_0_9_3_waits(
    hass: HomeAssistant, hass_storage: dict[str, Any], entry: MockConfigEntry
) -> None:
    """The round of 0.9.3 began before this version and waits for every
    entity of the entry (within its 30 days)."""
    registry = er.async_get(hass)
    noted = [
        entity_id_names.note_entry(hass, registry, item)
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    ]
    assert all(item is not None for item in noted)
    hass_storage[STORAGE_PREFIX + entry.entry_id] = {
        "version": 1,
        "minor_version": 1,
        "key": STORAGE_PREFIX + entry.entry_id,
        "data": {
            "rounds": [ROUND],
            "started": (dt_util.utcnow() - timedelta(days=3)).isoformat(),
            "pending": [asdict(item) for item in noted],
            "renamed": [],
            "kept": [],
        },
    }


@pytest.mark.parametrize("round_of", ["this_version", "0_9_3"])
async def test_readings_named_after_0_9_3_keep_their_entity_id(
    hass: HomeAssistant, hass_storage: dict[str, Any], round_of: str
) -> None:
    """N15: a cloud reading named after 0.9.3 (X123) keeps the entity ID of
    its unnamed reading, disabled or not, with its local and cloud sensors;
    also while the round of 0.9.3 still waits for it (its 30 days). Other
    entities of the list still move."""
    entry = _entry(hass)
    device = _device(hass, entry)
    disabled = er.RegistryEntryDisabler.INTEGRATION
    readings = {
        "gw:heatingCircuits:hc1:targetSupplyTemp": (
            "targetSupplyTemp",
            "Heating circuit 1 \N{EN DASH} Target supply temperature",
        ),
        "gw:heatingCircuits:hc1:targetSupplyTemp:source_local": (
            "targetSupplyTemp (local)",
            "Heating circuit 1 \N{EN DASH} Target supply temperature (local)",
        ),
        "gw:heatSources:hybrid:llhTemperature": (
            "llhTemperature",
            "Low loss header temperature",
        ),
    }
    for unique_id, (old, _new) in readings.items():
        _register(hass, entry, device, unique_id, old, disabled_by=disabled)
    enabled = "gw:heatSources:fallbackOperation:status"
    _register(hass, entry, device, enabled, "status")
    _register(hass, entry, device, "gw:boost", "HC 1: Boost", disabled_by=disabled)
    before = {
        unique_id: _entity_id(hass, unique_id) for unique_id in [*readings, enabled]
    }
    if round_of == "0_9_3":
        # The round of 0.9.3 began before this version and waits for them.
        _round_of_0_9_3_waits(hass, hass_storage, entry)
    await _start(hass, entry)
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert [item["entity_id"] for item in stored["pending"]] == [
        "sensor.heat_pump_hc_1_boost"
    ]
    # This version registers them with their names.
    for unique_id, (_old, new) in readings.items():
        _register(hass, entry, device, unique_id, new)
    _register(hass, entry, device, enabled, "Fallback operation")
    _register(hass, entry, device, "gw:boost", "Heating circuit 1 \N{EN DASH} Boost")
    await hass.async_block_till_done()
    _added(hass, enabled)
    await hass.async_block_till_done()
    assert {
        unique_id: _entity_id(hass, unique_id) for unique_id in [*readings, enabled]
    } == before
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_heating_circuit_1_boost"
    issue = _issue(hass, RENAMED_ISSUE, entry)
    assert issue.translation_placeholders["count"] == "1"


@pytest.mark.parametrize("round_of", ["this_version", "0_9_3"])
async def test_a_heat_pumps_own_mode_counters_keep_their_entity_id(
    hass: HomeAssistant, hass_storage: dict[str, Any], round_of: str
) -> None:
    """RV095B2 K11 (FX7): a heat pump's own counters of heating and hot
    water had the names of the gateway's counters (one of each pair with
    "_2") and carry the number of the heat source now. Their entity IDs stay,
    also while the round of 0.9.3 waits for them; the gateway's counters keep
    theirs, and another renamed entity still moves."""
    entry = _entry(hass)
    device = _device(hass, entry)
    dash = " \N{EN DASH} "
    gateway = "gw:heatSources:emon:chConsumption:compressor"
    _register(hass, entry, device, gateway, f"Heating{dash}Compressor")
    counters = {
        "gw:heatSources:hs1:emon:chConsumption:compressor": (
            f"Heating{dash}Compressor",
            f"Heat pump 1{dash}Heating{dash}Compressor",
        ),
        "gw:heatSources:hs1:emon:dhwConsumption:outputProduced": (
            f"Hot water{dash}Heat produced",
            f"Heat pump 1{dash}Hot water{dash}Heat produced",
        ),
        "gw:heatSources:hs2:emon:chConsumption:total_electricity": (
            f"Heating{dash}Total electricity",
            f"Heat pump 2{dash}Heating{dash}Total electricity",
        ),
    }
    for unique_id, (old, _new) in counters.items():
        _register(hass, entry, device, unique_id, old)
    _register(hass, entry, device, "gw:boost", "HC 1: Boost")
    before = {
        unique_id: _entity_id(hass, unique_id) for unique_id in (*counters, gateway)
    }
    assert before["gw:heatSources:hs1:emon:chConsumption:compressor"] == (
        "sensor.heat_pump_heating_compressor_2"
    )
    if round_of == "0_9_3":
        _round_of_0_9_3_waits(hass, hass_storage, entry)
    await _start(hass, entry)
    # This version registers them with their names and adds them.
    for unique_id, (_old, new) in counters.items():
        _register(hass, entry, device, unique_id, new)
    _register(hass, entry, device, gateway, f"Heating{dash}Compressor")
    _register(hass, entry, device, "gw:boost", "Heating circuit 1 \N{EN DASH} Boost")
    for unique_id in (*counters, gateway, "gw:boost"):
        _added(hass, unique_id)
    await hass.async_block_till_done()
    assert {
        unique_id: _entity_id(hass, unique_id) for unique_id in (*counters, gateway)
    } == before
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_heating_circuit_1_boost"
    issue = _issue(hass, RENAMED_ISSUE, entry)
    assert issue.translation_placeholders["count"] == "1"
    await entry._async_process_on_unload(hass)


async def test_a_new_installation_names_a_heat_pumps_mode_counters_once(
    hass: HomeAssistant,
) -> None:
    """RV095B2 K11: a new installation gets the entity IDs of the current
    names, and the round moves nothing later."""
    entry = _entry(hass)
    device = _device(hass, entry)
    await _start(hass, entry)
    dash = " \N{EN DASH} "
    unique_id = "gw:heatSources:hs1:emon:chConsumption:compressor"
    _register(
        hass, entry, device, unique_id, f"Heat pump 1{dash}Heating{dash}Compressor"
    )
    _added(hass, unique_id)
    await hass.async_block_till_done()
    assert (
        _entity_id(hass, unique_id) == "sensor.heat_pump_heat_pump_1_heating_compressor"
    )
    assert _issue(hass, RENAMED_ISSUE, entry) is None
    await entry._async_process_on_unload(hass)


@pytest.mark.parametrize(
    ("language", "before", "now", "moved"),
    [
        ("hr", "Zaštita od preopterećenja aktivna", "Power Guard aktivan", None),
        (
            "de",
            "Power Guard aktiv",
            "Power Guard aktiv",
            "sensor.heat_pump_power_guard_aktiv",
        ),
    ],
)
async def test_a_reading_renamed_in_one_language_keeps_its_entity_id_there(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    language: str,
    before: str,
    now: str,
    moved: str | None,
) -> None:
    """N15 (FX6): Power Guard had its product name in 0.9.3 and 0.9.4 in
    every language but Croatian ("Zaštita od preopterećenja aktivna"). In
    Croatian its cloud sensor keeps its entity ID while the round of 0.9.3
    waits for it; in another language it follows as every reading (here a new
    device name)."""
    hass.config.language = language
    entry = _entry(hass)
    device = _device(hass, entry, name="Heating")
    unique_id = "gw:system:powerGuard:active"
    _register(hass, entry, device, unique_id, before)
    old = _entity_id(hass, unique_id)
    _round_of_0_9_3_waits(hass, hass_storage, entry)
    await _start(hass, entry)
    dr.async_get(hass).async_update_device(device.id, name="Heat pump")
    _register(hass, entry, device, unique_id, now)
    _added(hass, unique_id)
    await hass.async_block_till_done()
    assert _entity_id(hass, unique_id) == (moved or old)
    await entry._async_process_on_unload(hass)
