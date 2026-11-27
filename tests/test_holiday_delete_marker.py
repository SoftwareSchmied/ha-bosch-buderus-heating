"""The delete marker of each holiday slot (``/system/holidayModes/hmN/delete``).

The older holiday format reports a delete marker per slot ("TRUE" or
"FALSE"). Its reading shows on or off, and each slot's reading has a name
with the number of its slot, so that every one gets an entity ID of its own
instead of the same one with "_2", "_3" ... An installation of 0.9.3-beta.6
or before gets these entity IDs once at the next start, where Home
Assistant gave the old ones; an entity ID set in Home Assistant stays.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.resource_catalog import (
    UNKNOWN_FLAG,
    earlier_holiday_delete_name,
    resource_name,
    unknown_entity_kind,
)

PLANT = "holidays_legacy"
SLOT_2 = "gateway-one:system:holidayModes:hm2:delete"
SLOT_4 = "gateway-one:system:holidayModes:hm4:delete"
PATH_2 = "/system/holidayModes/hm2/delete"
PATH_4 = "/system/holidayModes/hm4/delete"
DASH = " \N{EN DASH} "
# The entity IDs Home Assistant gave up to 0.9.3-beta.6 (every slot was
# named "System - Delete") and the ones of the names with the slot number.
BEFORE = {
    "en": {
        SLOT_2: "sensor.heating_system_delete",
        SLOT_4: "sensor.heating_system_delete_2",
    },
    "de": {
        SLOT_2: "sensor.heating_anlage_delete",
        SLOT_4: "sensor.heating_anlage_delete_2",
    },
}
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


def _as_before_the_update(hass, entry, ids: dict[str, str]) -> dict[str, str]:
    """The registry of 0.9.3-beta.6, as it was stored: the delete markers
    with the entity IDs Home Assistant gave them (``ids``), disabled like
    a new one. The registry entry of each is returned by unique ID."""
    registry = er.async_get(hass)
    return {
        unique_id: registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            suggested_object_id=entity_id.removeprefix("sensor."),
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        ).id
        for unique_id, entity_id in ids.items()
    }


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
    # Other fields of a slot and other paths keep their names.
    assert resource_name("/system/holidayModes/hm2/hcMode", language="en") == "Hc Mode"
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


# --- the update ---------------------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_the_update_gives_the_delete_markers_their_entity_ids_once(
    hass, freezer, language
):
    """An installation of 0.9.3-beta.6: at the next start both delete
    markers (the one without and the one with "_2") take the entity IDs of
    their new names, before their entities are added. Each keeps its
    registry entry, so its settings and its history stay. A second start
    changes nothing."""
    hass.config.language = language
    entry = _entry(hass, freezer)
    kept = _as_before_the_update(hass, entry, BEFORE[language])
    registry = er.async_get(hass)
    # A name and an activation set in Home Assistant are no entity ID.
    registry.async_update_entity(
        BEFORE[language][SLOT_4], name="Holiday 4 delete", disabled_by=None
    )
    ids, changed, states = await _start(hass, entry)
    assert ids == AFTER[language]
    assert sorted(changed) == sorted(
        f"{BEFORE[language][key]} -> {AFTER[language][key]}" for key in (SLOT_2, SLOT_4)
    )
    for key, entity_id in AFTER[language].items():
        assert registry.async_get(entity_id).id == kept[key]
    four = registry.async_get(AFTER[language][SLOT_4])
    assert (four.name, four.disabled_by) == ("Holiday 4 delete", None)
    assert states[SLOT_4].state == "off"
    # A second start: nothing left to do.
    again, changed, _ = await _start(hass, entry)
    assert (again, changed) == (ids, [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_later_slot_with_a_higher_number_moves_too(hass, freezer):
    """Home Assistant numbers further slots on ("_3", ...): each moves."""
    entry = _entry(hass, freezer)
    _as_before_the_update(
        hass,
        entry,
        {
            SLOT_2: "sensor.heating_system_delete",
            SLOT_4: "sensor.heating_system_delete_3",
        },
    )
    ids, changed, _ = await _start(hass, entry)
    assert ids == AFTER["en"]
    assert len(changed) == 2


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_taken_entity_id_stays_with_its_owner(hass, freezer, caplog):
    """The new entity ID of a slot is taken (here by another integration):
    that delete marker keeps its entity ID; the other one moves."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, BEFORE["en"])
    registry = er.async_get(hass)
    taken = registry.async_get_or_create(
        "sensor",
        "other_integration",
        "holiday",
        suggested_object_id="heating_system_holiday_4_delete",
    )
    assert taken.entity_id == AFTER["en"][SLOT_4]
    ids, changed, _ = await _start(hass, entry)
    assert ids == {SLOT_2: AFTER["en"][SLOT_2], SLOT_4: BEFORE["en"][SLOT_4]}
    assert changed == [f"{BEFORE['en'][SLOT_2]} -> {AFTER['en'][SLOT_2]}"]
    assert registry.async_get(taken.entity_id).platform == "other_integration"
    # Not even tried: Home Assistant would refuse it.
    assert "could not be changed" not in caplog.text


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_entity_id_shown_by_another_entity_stays_with_it(
    hass, freezer, caplog
):
    """The new entity ID has a state of an entity without a registry entry:
    the delete marker keeps its entity ID."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, BEFORE["en"])
    hass.states.async_set(AFTER["en"][SLOT_2], "on")
    ids, changed, _ = await _start(hass, entry)
    assert ids == {SLOT_2: BEFORE["en"][SLOT_2], SLOT_4: AFTER["en"][SLOT_4]}
    assert changed == [f"{BEFORE['en'][SLOT_4]} -> {AFTER['en'][SLOT_4]}"]
    assert "could not be changed" not in caplog.text


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "own",
    [
        "sensor.holiday_4_delete_flag",
        "sensor.heating_system_delete_2_2",
        "sensor.heating_system_delete_1",
        "sensor.heating_system_delete_02",
        "sensor.basement_heating_system_delete_2",
        "sensor.heating_system_delete_x",
    ],
)
async def test_an_entity_id_set_in_home_assistant_stays(hass, freezer, own):
    """An entity ID the user set (anything but one Home Assistant gave)
    stays; the delete marker whose entity ID is still the given one moves."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, {**BEFORE["en"], SLOT_4: own})
    ids, changed, _ = await _start(hass, entry)
    assert ids == {SLOT_2: AFTER["en"][SLOT_2], SLOT_4: own}
    assert changed == [f"{BEFORE['en'][SLOT_2]} -> {AFTER['en'][SLOT_2]}"]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_without_the_given_entity_id_of_the_first_slot_the_others_stay(
    hass, freezer
):
    """The "_2" of a slot is only known to be given while the entity ID
    without it is there: when the user set another one for the first slot,
    both stay."""
    entry = _entry(hass, freezer)
    _as_before_the_update(
        hass,
        entry,
        {SLOT_2: "sensor.holiday_delete", SLOT_4: BEFORE["en"][SLOT_4]},
    )
    ids, changed, _ = await _start(hass, entry)
    assert ids == {SLOT_2: "sensor.holiday_delete", SLOT_4: BEFORE["en"][SLOT_4]}
    assert changed == []


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            (
                "sensor.basement_heating_system_delete",
                "sensor.basement_heating_system_delete_2",
            ),
            (
                "sensor.basement_heating_system_holiday_2_delete",
                "sensor.basement_heating_system_holiday_4_delete",
            ),
        ),
        (
            ("sensor.system_delete", "sensor.system_delete_2"),
            ("sensor.system_holiday_2_delete", "sensor.system_holiday_4_delete"),
        ),
    ],
)
async def test_the_part_in_front_of_the_name_stays(hass, freezer, before, after):
    """Home Assistant puts the device name (on some versions also the area)
    in front of the name: it stays, only the name part changes."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, dict(zip((SLOT_2, SLOT_4), before, strict=True)))
    ids, _, _ = await _start(hass, entry)
    assert ids == dict(zip((SLOT_2, SLOT_4), after, strict=True))


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_entity_id_of_another_language_stays(hass, freezer):
    """Entity IDs made in another language than the one of Home Assistant
    now are not taken for the given ones: they stay."""
    hass.config.language = "de"
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, BEFORE["en"])
    ids, changed, _ = await _start(hass, entry)
    assert ids == BEFORE["en"]
    assert changed == []


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_only_the_delete_markers_of_this_gateway_move(hass, freezer):
    """Another gateway's delete marker and another field of a slot keep
    their entity IDs, even where they look like given ones."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, BEFORE["en"])
    registry = er.async_get(hass)
    other = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-two:system:holidayModes:hm2:delete",
        suggested_object_id="heating_system_delete_3",
    )
    field = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:system:holidayModes:hm4:dhwMode",
        suggested_object_id="heating_system_delete_4",
        config_entry=entry,
    )
    foreign = registry.async_get_or_create(
        "sensor",
        "other_integration",
        "gateway-one:system:holidayModes:hm5:delete",
        suggested_object_id="heating_system_delete_5",
    )
    ids, changed, _ = await _start(hass, entry)
    assert ids == AFTER["en"]
    assert sorted(changed) == sorted(
        f"{BEFORE['en'][key]} -> {AFTER['en'][key]}" for key in (SLOT_2, SLOT_4)
    )
    for item in (other, field, foreign):
        assert registry.async_get(item.entity_id).unique_id == item.unique_id


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_delete_marker_of_another_platform_proves_nothing(hass, freezer):
    """Only the sensors of the delete markers count: an entity of another
    platform with the old name does not make an "_2" a given one."""
    entry = _entry(hass, freezer)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "switch",
        DOMAIN,
        SLOT_2,
        suggested_object_id="heating_system_delete",
        config_entry=entry,
    )
    _as_before_the_update(
        hass, entry, {SLOT_2: "sensor.holiday_delete", SLOT_4: BEFORE["en"][SLOT_4]}
    )
    ids, changed, _ = await _start(hass, entry)
    assert ids[SLOT_4] == BEFORE["en"][SLOT_4]
    assert changed == []


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_refused_change_leaves_the_entity_id_and_the_start_goes_on(
    hass, freezer, caplog, monkeypatch
):
    """Home Assistant refuses the new entity ID (for example a race with
    another integration): the entity ID stays, a warning says so and the
    start goes on with every entity."""
    entry = _entry(hass, freezer)
    _as_before_the_update(hass, entry, BEFORE["en"])
    original = er.EntityRegistry.async_update_entity

    def refuse(self, entity_id, **kwargs):
        if "new_entity_id" in kwargs:
            raise ValueError("Entity with this ID is already registered")
        return original(self, entity_id, **kwargs)

    monkeypatch.setattr(er.EntityRegistry, "async_update_entity", refuse)
    ids, changed, _ = await _start(hass, entry)
    assert ids == BEFORE["en"]
    assert changed == []
    assert caplog.text.count("An entity ID could not be changed") == 2


def test_only_a_delete_marker_has_a_name_of_before():
    assert earlier_holiday_delete_name(PATH_2) == "Delete"
    assert earlier_holiday_delete_name("/system/holidayModes/hm2/hcMode") is None
    # A part of a reading keeps the usual name with the part.
    assert resource_name(PATH_2, "level", language="en") == "Delete Level"
