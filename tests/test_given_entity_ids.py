"""Entity IDs Home Assistant gave to the names readings had before.

Some readings had the name of another reading up to 0.9.3-beta.6, so Home
Assistant numbered their entity IDs ("_2", "_3" ...). Since 0.9.3-beta.7 each
has a name of its own and a new installation gives it the entity ID of that
name. An installation from before gets that entity ID once, at the next
start and before the entities are added, where Home Assistant gave the old
one; an entity ID set in Home Assistant stays (``given_entity_ids``).

The starts are real starts of a plant of the golden master; the state "as
before the update" is made from the entries of a first real start (with
their devices), only their entity IDs set to the ones of 0.9.3-beta.6.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import resource_name

HOLIDAYS = "holidays_legacy"
# Home Assistant puts the area of the device in front of the entity ID of a
# new entity from 2026.9 (the versions with entity name parts).
AREA_IN_ENTITY_ID = hasattr(er, "EntityNamePart")
DASH = " \N{EN DASH} "
FIELDS = ("delete", "hcMode", "dhwMode", "fixTemperature")
# The entity IDs of 0.9.3-beta.6 (one name per field for all slots) and the
# ones of the names with the slot number, of the slots 2 and 4.
BEFORE = {
    "en": {
        "delete": ("sensor.heating_system_delete", "sensor.heating_system_delete_2"),
        "hcMode": ("sensor.heating_system_hc_mode", "sensor.heating_system_hc_mode_2"),
        "dhwMode": (
            "sensor.heating_system_dhw_mode",
            "sensor.heating_system_dhw_mode_2",
        ),
        "fixTemperature": (
            "sensor.heating_system_fix_temperature",
            "sensor.heating_system_fix_temperature_2",
        ),
    },
    "de": {
        "delete": ("sensor.heating_anlage_delete", "sensor.heating_anlage_delete_2"),
        "hcMode": ("sensor.heating_anlage_hc_mode", "sensor.heating_anlage_hc_mode_2"),
        "dhwMode": (
            "sensor.heating_anlage_dhw_mode",
            "sensor.heating_anlage_dhw_mode_2",
        ),
        "fixTemperature": (
            "sensor.heating_anlage_fix_temperature",
            "sensor.heating_anlage_fix_temperature_2",
        ),
    },
}
AFTER = {
    "en": {
        "delete": "sensor.heating_system_holiday_{slot}_delete",
        "hcMode": "sensor.heating_system_holiday_{slot}_heating",
        "dhwMode": "sensor.heating_system_holiday_{slot}_hot_water",
        "fixTemperature": "sensor.heating_system_holiday_{slot}_constant_temperature",
    },
    "de": {
        "delete": "sensor.heating_anlage_urlaubszeit_{slot}_loschen",
        "hcMode": "sensor.heating_anlage_urlaubszeit_{slot}_heizung",
        "dhwMode": "sensor.heating_anlage_urlaubszeit_{slot}_warmwasser",
        "fixTemperature": (
            "sensor.heating_anlage_urlaubszeit_{slot}_konstante_temperatur"
        ),
    },
}


def _key(slot: int, field: str, gateway: str = "gateway-one") -> str:
    return f"{gateway}:system:holidayModes:hm{slot}:{field}"


def _before(language: str = "en") -> dict[str, str]:
    """Unique ID -> entity ID of 0.9.3-beta.6 (slot 2 first, slot 4 "_2")."""
    return {
        _key(slot, field): ids[index]
        for field, ids in BEFORE[language].items()
        for index, slot in enumerate((2, 4))
    }


def _after(language: str = "en") -> dict[str, str]:
    return {
        _key(slot, field): pattern.format(slot=slot)
        for field, pattern in AFTER[language].items()
        for slot in (2, 4)
    }


def _entry(hass: HomeAssistant, freezer: Any, gateway: Gateway | None = None):
    from tests import test_x40_golden as golden

    freezer.move_to(golden.FROZEN)
    return golden.managed_entry(hass, gateway or golden.PLANTS[HOLIDAYS].gateway)


def _holidays_cloud():
    from tests import test_x40_golden as golden

    return golden.PLANTS[HOLIDAYS].build()


def _ids(
    hass: HomeAssistant, entry: Any, part: str = ":holidayModes:"
) -> dict[str, str]:
    return {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor" and part in item.unique_id
    }


async def _start(
    hass: HomeAssistant,
    entry: Any,
    cloud: Any = None,
    gateway: Gateway | None = None,
    part: str = ":holidayModes:",
) -> tuple[dict[str, str], list[str]]:
    """One real start of the plant (managed entry, setup and its first
    discovery): the entity IDs of its readings with ``part``, and the entity
    IDs that changed during the start; then it stops."""
    from tests import test_x40_golden as golden

    changed: list[str] = []

    @callback
    def note(event) -> None:
        if "old_entity_id" in event.data:
            changed.append(
                f"{event.data['old_entity_id']} -> {event.data['entity_id']}"
            )

    unsubscribe = hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, note)
    try:
        with golden.cloud_patches(
            cloud or _holidays_cloud(),
            golden.Clock(),
            gateway or golden.PLANTS[HOLIDAYS].gateway,
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await golden.wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            ids = _ids(hass, entry, part)
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    finally:
        unsubscribe()
    return ids, changed


def _set(hass: HomeAssistant, ids: dict[str, str]) -> dict[str, str]:
    """The entity IDs of before on the entries of a real start (each keeps
    its device, settings and registry entry); the registry ID by unique ID."""
    registry = er.async_get(hass)
    current = {item.unique_id: item for item in registry.entities.values()}
    # First out of the way, so that the old ones can be set in any order.
    for unique_id in ids:
        item = current[unique_id]
        registry.async_update_entity(
            item.entity_id, new_entity_id=f"sensor.moving_{item.id}"
        )
    for unique_id, entity_id in ids.items():
        item = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        registry.async_update_entity(item, new_entity_id=entity_id)
    return {unique_id: current[unique_id].id for unique_id in ids}


async def _as_before_the_update(
    hass: HomeAssistant, entry: Any, ids: dict[str, str], **start: Any
) -> dict[str, str]:
    """A real first start, then the entity IDs of 0.9.3-beta.6."""
    await _start(hass, entry, **start)
    return _set(hass, ids)


def _moved(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(
        f"{before[key]} -> {after[key]}" for key in before if before[key] != after[key]
    )


# --- the entity IDs Home Assistant gives ---------------------------------------


@pytest.mark.parametrize(
    ("entity_id", "number"),
    [
        ("sensor.heating_system_delete", 1),
        ("sensor.heating_system_delete_2", 2),
        ("sensor.heating_system_delete_3", 3),
        ("sensor.heating_system_delete_10", 10),
        ("sensor.heating_system_delete_1", None),
        ("sensor.heating_system_delete_02", None),
        ("sensor.heating_system_delete_2_2", None),
        ("sensor.heating_system_delete_x", None),
        ("sensor.urlaub_heating_system_delete", None),
        ("sensor.heating_system_delete_extra_2", None),
        ("switch.heating_system_delete", None),
    ],
)
def test_only_the_entity_ids_home_assistant_gives_count(entity_id, number):
    from custom_components.bosch_buderus_heating.given_entity_ids import given_number

    assert given_number("sensor", "Heating System \N{EN DASH} Delete", entity_id) == (
        number
    )


def test_a_long_name_is_cut_like_home_assistant_cuts_it():
    """Home Assistant cuts an entity ID at 255 characters (no "_" at the end)
    and makes room for its number."""
    from custom_components.bosch_buderus_heating.given_entity_ids import (
        given_entity_id,
        given_number,
    )

    name = "Heating " + "x" * 300
    given = given_entity_id("sensor", name)
    assert len(given) == 255
    assert given_number("sensor", name, given) == 1
    numbered = given[:253] + "_2"
    assert given_number("sensor", name, numbered) == 2
    assert given_number("sensor", name, given + "_2") is None
    # A cut that ends on "_" loses it.
    assert given_entity_id("sensor", "a" * 246 + " b") == "sensor." + "a" * 246 + "_b"
    assert given_entity_id("sensor", "a" * 247 + " b") == "sensor." + "a" * 247


# --- the readings of the holiday slots ------------------------------------------


@pytest.mark.parametrize(
    ("language", "names"),
    [
        (
            "en",
            (
                "Holiday 2{d}Delete",
                "Holiday 2{d}Heating",
                "Holiday 2{d}Hot water",
                "Holiday 2{d}Constant temperature",
            ),
        ),
        (
            "de",
            (
                "Urlaubszeit 2{d}Löschen",
                "Urlaubszeit 2{d}Heizung",
                "Urlaubszeit 2{d}Warmwasser",
                "Urlaubszeit 2{d}Konstante Temperatur",
            ),
        ),
    ],
)
def test_each_reading_of_a_holiday_slot_is_named_with_its_number(language, names):
    for field, name in zip(FIELDS, names, strict=True):
        path = f"/system/holidayModes/hm2/{field}"
        assert resource_name(path, language=language) == name.format(d=DASH)
    # Other fields of a slot and other paths keep their names.
    assert resource_name("/system/holidayModes/hm2/startStop", language="en") == (
        "Start Stop"
    )
    assert resource_name("/system/holidayModes/hm2/hcMode/x", language="en") == "X"
    assert resource_name("/heatingCircuits/hc1/hcMode", language="en") == "Hc Mode"
    assert resource_name("/system/other/hm2/dhwMode", language="en") == "Dhw Mode"
    # A part of a reading keeps the usual name with the part.
    assert resource_name("/system/holidayModes/hm2/hcMode", "level", language="en") == (
        "Hc Mode Level"
    )


def test_the_names_of_before_of_the_holiday_slots():
    from custom_components.bosch_buderus_heating.resource_catalog import (
        earlier_reading_name,
    )

    for field, before in zip(
        FIELDS, ("Delete", "Hc Mode", "Dhw Mode", "Fix Temperature"), strict=True
    ):
        earlier = earlier_reading_name(f"/system/holidayModes/hm3/{field}", "fr")
        assert earlier is not None
        assert (earlier.name, earlier.numbered_only) == (before, False)
    assert earlier_reading_name("/system/holidayModes/hm3/startStop", "en") is None
    assert earlier_reading_name("/heatingCircuits/hc1/hcMode", "en") is None


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_a_new_installation_gives_each_holiday_slot_reading_its_own_entity_id(
    hass, freezer, language
):
    """A new installation: one entity ID per slot and field, none with
    "_2"; no entity ID changes during the start."""
    hass.config.language = language
    ids, changed = await _start(hass, _entry(hass, freezer))
    assert {key: ids[key] for key in _after(language)} == _after(language)
    assert changed == []
    registry = er.async_get(hass)
    assert registry.async_get(ids[_key(4, "fixTemperature")]).original_name == (
        f"System{DASH}Holiday 4{DASH}Constant temperature"
        if language == "en"
        else f"Anlage{DASH}Urlaubszeit 4{DASH}Konstante Temperatur"
    )


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_the_update_gives_the_holiday_slot_readings_their_entity_ids_once(
    hass, freezer, language
):
    """An installation of 0.9.3-beta.6: at the next start every reading of a
    slot (the one without and the one with "_2") takes the entity ID of its
    new name, before the entities are added. Each keeps its registry entry,
    so its settings and its history stay; a disabled one moves as well. A
    second start changes nothing."""
    hass.config.language = language
    entry = _entry(hass, freezer)
    kept = await _as_before_the_update(hass, entry, _before(language))
    registry = er.async_get(hass)
    # A name and an activation set in Home Assistant are no entity ID.
    registry.async_update_entity(
        _before(language)[_key(4, "hcMode")], name="Holiday heating", disabled_by=None
    )
    ids, changed = await _start(hass, entry)
    assert {key: ids[key] for key in _after(language)} == _after(language)
    assert sorted(changed) == _moved(_before(language), _after(language))
    for key, entity_id in _after(language).items():
        assert registry.async_get(entity_id).id == kept[key]
    four = registry.async_get(_after(language)[_key(4, "hcMode")])
    assert (four.name, four.disabled_by) == ("Holiday heating", None)
    assert registry.async_get(_after(language)[_key(2, "dhwMode")]).disabled_by is (
        er.RegistryEntryDisabler.INTEGRATION
    )
    # A second start: nothing left to do.
    again, changed = await _start(hass, entry)
    assert (again, changed) == (ids, [])


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("number", ["3", "12"])
async def test_a_numbered_entity_id_moves_without_the_one_before(hass, freezer, number):
    """Home Assistant numbers on ("_3" ...), and the first slot may have been
    renamed or removed since: a numbered entity ID of the old name is one
    Home Assistant gave, also without the one before it."""
    entry = _entry(hass, freezer)
    before = {
        _key(2, "hcMode"): "sensor.holiday_heating",
        _key(4, "hcMode"): f"sensor.heating_system_hc_mode_{number}",
    }
    await _as_before_the_update(hass, entry, before)
    ids, changed = await _start(hass, entry)
    assert ids[_key(2, "hcMode")] == "sensor.holiday_heating"
    assert ids[_key(4, "hcMode")] == "sensor.heating_system_holiday_4_heating"
    assert changed == [
        f"sensor.heating_system_hc_mode_{number} -> "
        "sensor.heating_system_holiday_4_heating"
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "own",
    [
        "sensor.urlaub_system_delete",
        "sensor.urlaub_heating_system_delete",
        "sensor.basement_heating_system_delete",
        "sensor.heating_system_delete_extra",
        "sensor.heating_system_delete_2_2",
        "sensor.heating_system_delete_1",
        "sensor.heating_system_delete_02",
        "sensor.system_delete",
        "sensor.holiday_4_delete_flag",
    ],
)
async def test_an_entity_id_set_in_home_assistant_stays(hass, freezer, own):
    """An entity ID the user set (anything but one Home Assistant gave, also
    one that ends like it) stays; the one that is still the given one moves."""
    entry = _entry(hass, freezer)
    before = {
        _key(2, "delete"): "sensor.heating_system_delete_2",
        _key(4, "delete"): own,
    }
    await _as_before_the_update(hass, entry, before)
    ids, changed = await _start(hass, entry)
    assert ids[_key(4, "delete")] == own
    assert changed == [
        "sensor.heating_system_delete_2 -> sensor.heating_system_holiday_2_delete"
    ]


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
            ("sensor.heating_system_delete", "sensor.heating_system_delete_2"),
            (
                "sensor.heating_system_holiday_2_delete",
                "sensor.heating_system_holiday_4_delete",
            ),
        ),
    ],
)
async def test_the_area_in_front_stays_where_home_assistant_put_it(
    hass, freezer, before, after
):
    """Home Assistant from 2026.9 puts the area of the device in front of the
    device name of a new entity: such an entity ID moves with the area in
    front, and one made before the area was set moves as well."""
    entry = _entry(hass, freezer)
    keys = (_key(2, "delete"), _key(4, "delete"))
    await _as_before_the_update(hass, entry, dict(zip(keys, before, strict=True)))
    area = ar.async_get(hass).async_create("Basement")
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        devices.async_update_device(device.id, area_id=area.id)
    ids, _ = await _start(hass, entry)
    if before[0].startswith("sensor.basement_") and not AREA_IN_ENTITY_ID:
        # Home Assistant before 2026.9 never put the area there: set by hand.
        after = before
    assert [ids[key] for key in keys] == list(after)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_area_in_front_that_the_device_does_not_have_stays(hass, freezer):
    """An entity ID with a word in front that is no area of the device was set
    in Home Assistant: it stays."""
    entry = _entry(hass, freezer)
    keys = (_key(2, "delete"), _key(4, "delete"))
    before = (
        "sensor.basement_heating_system_delete",
        "sensor.basement_heating_system_delete_2",
    )
    await _as_before_the_update(hass, entry, dict(zip(keys, before, strict=True)))
    ar.async_get(hass).async_create("Basement")
    ids, changed = await _start(hass, entry)
    assert [ids[key] for key in keys] == list(before)
    assert changed == []


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("before", "after"),
    [
        # Made from the device name of the integration, renamed afterwards.
        (
            ("sensor.heating_system_delete", "sensor.heating_system_delete_2"),
            (
                "sensor.heating_system_holiday_2_delete",
                "sensor.heating_system_holiday_4_delete",
            ),
        ),
        # Made from the device name given in Home Assistant.
        (
            ("sensor.boiler_room_system_delete", "sensor.boiler_room_system_delete_2"),
            (
                "sensor.boiler_room_system_holiday_2_delete",
                "sensor.boiler_room_system_holiday_4_delete",
            ),
        ),
    ],
)
async def test_a_device_renamed_in_home_assistant_keeps_its_part(
    hass, freezer, before, after
):
    entry = _entry(hass, freezer)
    keys = (_key(2, "delete"), _key(4, "delete"))
    await _as_before_the_update(hass, entry, dict(zip(keys, before, strict=True)))
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        devices.async_update_device(device.id, name_by_user="Boiler room")
    ids, _ = await _start(hass, entry)
    assert [ids[key] for key in keys] == list(after)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_entity_id_of_another_language_stays(hass, freezer):
    """Entity IDs made in another language than the one of Home Assistant
    now are not taken for given ones: they stay."""
    entry = _entry(hass, freezer)
    await _as_before_the_update(hass, entry, _before("en"))
    hass.config.language = "de"
    ids, changed = await _start(hass, entry)
    assert {key: ids[key] for key in _before("en")} == _before("en")
    assert changed == []


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_taken_entity_id_stays_with_its_owner(hass, freezer, caplog):
    """The new entity ID is taken: by another integration's registry entry,
    or by the state of an entity without one. That reading keeps its entity
    ID, the others move; nothing is tried that Home Assistant would refuse."""
    entry = _entry(hass, freezer)
    await _as_before_the_update(hass, entry, _before("en"))
    registry = er.async_get(hass)
    taken = registry.async_get_or_create(
        "sensor",
        "other_integration",
        "holiday",
        suggested_object_id="heating_system_holiday_4_delete",
    )
    assert taken.entity_id == _after()[_key(4, "delete")]
    hass.states.async_set(_after()[_key(2, "hcMode")], "on")
    ids, changed = await _start(hass, entry)
    stays = {_key(4, "delete"), _key(2, "hcMode")}
    assert ids == {
        key: (_before()[key] if key in stays else _after()[key]) for key in _after()
    }
    assert len(changed) == len(_after()) - 2
    assert registry.async_get(taken.entity_id).platform == "other_integration"
    assert "could not be changed" not in caplog.text


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_only_the_readings_of_this_gateway_move(hass, freezer):
    """Another gateway's reading, another integration's entity and another
    platform keep their entity IDs, even where they look like given ones
    (without a device Home Assistant makes the entity ID of the name alone)."""
    entry = _entry(hass, freezer)
    await _as_before_the_update(hass, entry, _before("en"))
    registry = er.async_get(hass)
    other = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        _key(3, "delete", "gateway-two"),
        suggested_object_id="system_delete_3",
    )
    foreign = registry.async_get_or_create(
        "sensor",
        "other_integration",
        _key(5, "delete"),
        suggested_object_id="system_delete_5",
    )
    switch = registry.async_get_or_create(
        "switch",
        DOMAIN,
        _key(5, "delete"),
        suggested_object_id="system_delete",
        config_entry=entry,
    )
    ids, changed = await _start(hass, entry)
    assert {key: ids[key] for key in _after()} == _after()
    assert sorted(changed) == _moved(_before(), _after())
    for item in (other, foreign, switch):
        assert registry.async_get(item.entity_id).unique_id == item.unique_id


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_refused_change_leaves_the_entity_id_and_the_start_goes_on(
    hass, freezer, caplog, monkeypatch
):
    """Home Assistant refuses the new entity ID (for example a race with
    another integration): the entity ID stays, a warning says so and the
    start goes on with every entity."""
    entry = _entry(hass, freezer)
    await _as_before_the_update(hass, entry, _before("en"))
    original = er.EntityRegistry.async_update_entity

    def refuse(self, entity_id, **kwargs):
        if "new_entity_id" in kwargs:
            raise ValueError("Entity with this ID is already registered")
        return original(self, entity_id, **kwargs)

    monkeypatch.setattr(er.EntityRegistry, "async_update_entity", refuse)
    ids, changed = await _start(hass, entry)
    assert {key: ids[key] for key in _before()} == _before()
    assert changed == []
    assert caplog.text.count("An entity ID could not be changed") == len(_before())


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_unexpected_failure_of_the_moves_never_stops_the_start(
    hass, freezer, caplog, monkeypatch
):
    """X63: an unexpected error while the entity IDs of renamed readings are
    worked out (here from the name lookup) is logged with its class only, the
    entity IDs stay and every entity of the view is still added."""
    from custom_components.bosch_buderus_heating import given_entity_ids

    entry = _entry(hass, freezer)
    await _as_before_the_update(hass, entry, _before("en"))
    calls: list[str] = []

    def broken(coordinator, path):
        calls.append(path)
        raise RuntimeError("synthetic secret-detail")

    monkeypatch.setattr(given_entity_ids, "renamed_reading", broken)
    shown: set[str] = set()

    @callback
    def note(event) -> None:
        if event.data["new_state"] is not None:
            shown.add(event.data["entity_id"])

    unsubscribe = hass.bus.async_listen("state_changed", note)
    try:
        ids, changed = await _start(hass, entry)
    finally:
        unsubscribe()
    assert calls
    assert {key: ids[key] for key in _before()} == _before()
    assert changed == []
    # The sensors of the view were added: each enabled one had a state.
    enabled = {
        item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor" and item.disabled_by is None
    }
    assert enabled
    assert enabled <= shown
    errors = [
        record.getMessage() for record in caplog.records if record.levelname == "ERROR"
    ]
    # The message names the class; the details follow at debug level only.
    assert errors == [
        "Entity IDs of renamed readings could not be changed (RuntimeError)"
    ]


# --- two gateways with the same device name -----------------------------------

TWO = Gateway("gateway-two")


async def _two_gateways(hass, freezer, ids: dict[str, str]):
    """Two gateways with the same device name ("Heating"), each started once
    for real, then with the entity IDs of 0.9.3-beta.6."""
    one = _entry(hass, freezer)
    await _start(hass, one)
    # Added once the integration is loaded: each start sets up one entry.
    two = _entry(hass, freezer, TWO)
    await _start(hass, two, gateway=TWO)
    _set(hass, ids)
    return one, two


# 0.9.3-beta.6: the first gateway got the delete markers first.
TWO_BEFORE = {
    _key(2, "delete"): "sensor.heating_system_delete",
    _key(4, "delete"): "sensor.heating_system_delete_2",
    _key(2, "delete", "gateway-two"): "sensor.heating_system_delete_3",
    _key(4, "delete", "gateway-two"): "sensor.heating_system_delete_4",
}


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("second_first", [False, True])
async def test_of_two_gateways_with_the_same_name_the_lower_number_moves(
    hass, freezer, second_first
):
    """The same reading of two gateways with the same device name: the one
    with the lower number (or none) takes the new entity ID, the other one
    stays, whichever gateway starts first; later starts change nothing."""
    one, two = await _two_gateways(hass, freezer, TWO_BEFORE)
    order = [(two, TWO), (one, None)] if second_first else [(one, None), (two, TWO)]
    for _ in range(2):
        for entry, gateway in order:
            await _start(hass, entry, gateway=gateway)
    registry = er.async_get(hass)
    found = {
        key: registry.async_get_entity_id("sensor", DOMAIN, key) for key in TWO_BEFORE
    }
    assert found == {
        _key(2, "delete"): "sensor.heating_system_holiday_2_delete",
        _key(4, "delete"): "sensor.heating_system_holiday_4_delete",
        _key(2, "delete", "gateway-two"): "sensor.heating_system_delete_3",
        _key(4, "delete", "gateway-two"): "sensor.heating_system_delete_4",
    }


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_second_gateway_moves_where_the_first_has_its_own_entity_ids(
    hass, freezer
):
    """The first gateway's readings have entity IDs set in Home Assistant:
    the second gateway's numbered ones take the free new entity IDs."""
    ids = {
        **TWO_BEFORE,
        _key(2, "delete"): "sensor.first_holiday_delete",
        _key(4, "delete"): "sensor.first_holiday_delete_4",
    }
    one, two = await _two_gateways(hass, freezer, ids)
    updated, changed = await _start(hass, two, gateway=TWO)
    assert {key: updated[key] for key in ids if key.startswith("gateway-two")} == {
        _key(2, "delete", "gateway-two"): "sensor.heating_system_holiday_2_delete",
        _key(4, "delete", "gateway-two"): "sensor.heating_system_holiday_4_delete",
    }
    assert len(changed) == 2
    first, _ = await _start(hass, one)
    assert first[_key(2, "delete")] == "sensor.first_holiday_delete"


# --- the active heat source of a hybrid system --------------------------------

ACTIVE = "/heatSources/hybrid/activeHeatSource"
ACTIVE_KEY = "gateway-one:heatSources:hybrid:activeHeatSource"
FLAME_KEY = "gateway-one:heatSources:flameStatus"


def _hybrid_cloud():
    """A plant of the golden master with the active heat source of a hybrid
    system next to "Heat source active" (/heatSources/flameStatus)."""
    from tests import test_x40_golden as golden

    tree = golden.load_tree("connectkey/zone-climate.json")
    tree[ACTIVE] = parse_resource(
        {
            "id": ACTIVE,
            "type": "stringValue",
            "value": "boiler",
            "allowedValues": ["boiler", "heatPump"],
            "writeable": 0,
        }
    )
    return golden.RrcCloud(
        golden.with_containers(tree), forbidden=set(), missing_as_500=False
    )


@pytest.mark.parametrize(
    ("language", "earlier", "now"),
    [
        ("es", "Fuente de calor activa", "Fuente de calor en uso"),
        ("fr", "Source de chaleur active", "Source de chaleur utilisée"),
        ("it", "Fonte di calore attiva", "Fonte di calore in uso"),
        ("pt", "Fonte de calor ativa", "Fonte de calor em uso"),
    ],
)
def test_the_active_heat_source_has_a_name_apart_from_heat_source_active(
    language, earlier, now
):
    from custom_components.bosch_buderus_heating.resource_catalog import (
        earlier_reading_name,
    )

    assert resource_name(ACTIVE, language=language) == now
    assert resource_name("/heatSources/flameStatus", language=language) == earlier
    name = earlier_reading_name(ACTIVE, language)
    assert name is not None
    assert (name.name, name.numbered_only) == (earlier, True)


@pytest.mark.parametrize("language", ["en", "de", "sv", "cs"])
def test_elsewhere_the_active_heat_source_keeps_its_name(language):
    from custom_components.bosch_buderus_heating.resource_catalog import (
        earlier_reading_name,
    )

    earlier = earlier_reading_name(ACTIVE, language)
    assert earlier is not None
    assert earlier.name == resource_name(ACTIVE, language=language)
    assert earlier.name != resource_name("/heatSources/flameStatus", language=language)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_where_the_name_stayed_a_numbered_entity_id_stays(hass, freezer):
    """English always had "Active heat source": a numbered entity ID of it
    was not given for another name, so it stays."""
    entry = _entry(hass, freezer)
    ids, _ = await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    numbered = f"{ids[ACTIVE_KEY]}_2"
    _set(hass, {ACTIVE_KEY: numbered})
    ids, changed = await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    assert (ids[ACTIVE_KEY], changed) == (numbered, [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_active_heat_source_gets_its_own_entity_id(hass, freezer):
    """Spanish: a new installation gives the active heat source an entity ID
    of its own; an installation of 0.9.3-beta.6 with "_2" gets it once at
    the next start, and "Heat source active" keeps its entity ID."""
    hass.config.language = "es"
    entry = _entry(hass, freezer)
    ids, changed = await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    own = "sensor.heating_generador_de_calor_fuente_de_calor_en_uso"
    flame = "sensor.heating_generador_de_calor_fuente_de_calor_activa"
    assert (ids[ACTIVE_KEY], ids[FLAME_KEY], changed) == (own, flame, [])
    _set(hass, {ACTIVE_KEY: f"{flame}_2"})
    ids, changed = await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    assert (ids[ACTIVE_KEY], ids[FLAME_KEY]) == (own, flame)
    assert changed == [f"{flame}_2 -> {own}"]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_active_heat_source_without_a_number_keeps_its_entity_id(
    hass, freezer
):
    """Without "Heat source active" next to it, Home Assistant gave the
    active heat source the entity ID of the name without a number: it
    stays."""
    hass.config.language = "fr"
    entry = _entry(hass, freezer)
    await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    kept = "sensor.heating_generateur_de_chaleur_source_de_chaleur_active"
    _set(hass, {FLAME_KEY: "sensor.flame", ACTIVE_KEY: kept})
    ids, changed = await _start(hass, entry, _hybrid_cloud(), part=":heatSources:")
    assert (ids[ACTIVE_KEY], changed) == (kept, [])


def test_no_new_name_is_a_name_of_before():
    """No reading takes an entity ID that another reading had before: no new
    name of a renamed reading is the old name of one (in any language)."""
    from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
    from custom_components.bosch_buderus_heating.resource_catalog import (
        earlier_reading_name,
    )

    paths = [
        *(
            f"/system/holidayModes/hm{slot}/{field}"
            for slot in (1, 2)
            for field in FIELDS
        ),
        "/system/variableTariff/dhw/optimization",
        "/system/variableTariff/dhw/status",
        ACTIVE,
        "/dhwCircuits/dhw1/temperatureLevels/high",
    ]
    for language in LANGUAGES:
        names = {}
        for path in paths:
            room_controller = path.startswith("/dhwCircuits/")
            name = earlier_reading_name(path, language, rrc_plant=room_controller)
            now = resource_name(path, language=language, rrc_plant=room_controller)
            # Only the readings whose name changed in this language.
            if name is not None and name.name != now:
                names[path] = (name.name, now)
        assert len(names) > 4, language
        earlier = {before for before, _now in names.values()}
        assert not earlier & {now for _before, now in names.values()}, language


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_entity_without_a_device_moves_by_its_name_alone(hass, freezer):
    """An entry without a device: Home Assistant made its entity ID of the
    name alone, so such an entity ID moves to the new name alone."""
    entry = _entry(hass, freezer)
    registry = er.async_get(hass)
    for key, entity_id in (
        (_key(2, "delete"), "sensor.system_delete"),
        (_key(4, "delete"), "sensor.system_delete_2"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            key,
            suggested_object_id=entity_id.removeprefix("sensor."),
            config_entry=entry,
        )
    ids, changed = await _start(hass, entry)
    assert (ids[_key(2, "delete")], ids[_key(4, "delete")]) == (
        "sensor.system_holiday_2_delete",
        "sensor.system_holiday_4_delete",
    )
    assert len(changed) == 2


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_parts_of_the_entity_id_set_in_home_assistant_count(hass, freezer):
    """Home Assistant from 2026.9 can be set to make entity IDs of other
    parts, here the floor, the area and the device: such an entity ID moves
    with them."""
    registry = er.async_get(hass)
    if not hasattr(registry, "async_update_settings"):
        pytest.skip("this Home Assistant has no setting of the entity ID parts")
    from homeassistant.helpers import floor_registry as fr

    entry = _entry(hass, freezer)
    keys = (_key(2, "delete"), _key(4, "delete"))
    before = (
        "sensor.ground_floor_basement_heating_system_delete",
        "sensor.ground_floor_basement_heating_system_delete_2",
    )
    await _as_before_the_update(hass, entry, dict(zip(keys, before, strict=True)))
    floor = fr.async_get(hass).async_create("Ground floor")
    area = ar.async_get(hass).async_create("Basement", floor_id=floor.floor_id)
    devices = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        devices.async_update_device(device.id, area_id=area.id)
    registry.async_update_settings(
        entity_id_parts=[
            er.EntityNamePart.FLOOR,
            er.EntityNamePart.AREA,
            er.EntityNamePart.DEVICE,
            er.EntityNamePart.ENTITY,
        ]
    )
    ids, _ = await _start(hass, entry)
    assert [ids[key] for key in keys] == [
        "sensor.ground_floor_basement_heating_system_holiday_2_delete",
        "sensor.ground_floor_basement_heating_system_holiday_4_delete",
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_another_integration_with_the_same_unique_id_holds_nothing_back(
    hass, freezer
):
    """An entity of another integration with the same unique ID and a lower
    number of the old name is no gateway of this one: the reading moves."""
    entry = _entry(hass, freezer)
    before = {
        _key(2, "delete"): "sensor.holiday_two",
        _key(4, "delete"): "sensor.heating_system_delete_2",
    }
    await _as_before_the_update(hass, entry, before)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        "other_integration",
        _key(4, "delete"),
        suggested_object_id="heating_system_delete",
    )
    ids, _ = await _start(hass, entry)
    assert ids[_key(4, "delete")] == "sensor.heating_system_holiday_4_delete"


def test_only_a_room_controller_had_the_hot_water_setpoint_named_like_the_temperature():
    from custom_components.bosch_buderus_heating.resource_catalog import (
        earlier_reading_name,
    )

    path = "/dhwCircuits/dhw1/temperatureLevels/high"
    assert earlier_reading_name(path, "en") is None
    earlier = earlier_reading_name(path, "en", rrc_plant=True)
    assert earlier is not None
    assert (earlier.name, earlier.numbered_only) == ("Hot water temperature", True)
    assert (
        earlier_reading_name(
            "/dhwCircuits/dhw1/temperatureLevels/eco", "en", rrc_plant=True
        )
        is None
    )
