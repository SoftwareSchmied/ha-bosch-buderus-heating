"""K-E3: a reading next to a control of the same value says "(state)".

The pair is found by the resource: the control's unique ID is the reading's
with ":control" (both on the same device). The real setups follow the
procedure of tests/test_x40_golden.py (setup and one refresh cycle) on its
plants; only the shown name changes, and an entity ID only where it
follows the name since X114 (``golden.X114_ENTITY_IDS``).
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.state_twins import (
    StateTwinName,
    control_unique_id,
    state_suffix,
)
from tests import test_x40_golden as golden
from tests.ha_test_helpers import MockConfigEntry

READINGS = ("sensor", "binary_sensor")
PLANTS = (
    "k40_cloud_local",
    "rrc_device_settings",
    "rrc_tc100",
    "connectkey_variable_tariff",
    "connectkey_zone_controls",
)


# Z2-F8: the hot water optimisation reading had the entity ID of the heating
# one with "_2"; it has an entity ID of its own now (test_vtn_controls).
# X96.f: a new radio device of a room controller is named after its entry in
# the device list, and its generated entity IDs follow (see the named
# exception X96.f in test_x40_golden.py); only these plants and devices.
X96F_PLANTS = frozenset({"rrc_ct200", "rrc_device_settings"})
X96F_DEVICE = re.compile(r":devices:device\d+(?::|$)")
OWN_ENTITY_IDS = {
    "gateway-one:system:variableTariff:dhw:optimization": (
        "sensor.heating_system_tariff_optimization_hot_water"
    ),
}


def _recorded(name: str) -> dict[str, Any]:
    return json.loads(golden._path(name).read_text(encoding="utf-8"))


async def _snapshot(hass: HomeAssistant, freezer: Any, name: str) -> dict[str, Any]:
    freezer.move_to(golden.FROZEN)
    return await golden.build_snapshot(hass, golden.PLANTS[name])


def _pairs(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Reading unique ID -> its control's row."""
    controls = {
        row["unique_id"]: row for row in rows if row["platform"] not in READINGS
    }
    return {
        row["unique_id"]: controls[control_unique_id(row["unique_id"])]
        for row in rows
        if row["platform"] in READINGS
        and control_unique_id(row["unique_id"]) in controls
    }


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", PLANTS)
async def test_a_reading_next_to_its_control_says_state(
    hass: HomeAssistant, freezer: Any, name: str
) -> None:
    snapshot = await _snapshot(hass, freezer, name)
    rows = snapshot["entities"]
    pairs = _pairs(rows)
    assert pairs
    for row in rows:
        if row["platform"] not in READINGS or not row["original_name"]:
            continue
        control = pairs.get(row["unique_id"])
        assert row["original_name"].endswith(" (state)") is (control is not None)
        if control is not None:
            # The same device; a name of its own.
            assert row["device"] == control["device"]
            assert row["original_name"] != control["original_name"]
            state = snapshot["states"].get(f"sensor {row['unique_id']}")
            if state is not None:
                assert state["attributes"]["friendly_name"].endswith(" (state)")
    # No reading shares its name with a control of its device any more.
    controls = {
        (json.dumps(row["device"]), row["original_name"])
        for row in rows
        if row["platform"] not in READINGS and row["original_name"]
    }
    assert [
        row["unique_id"]
        for row in rows
        if row["platform"] in READINGS
        and (json.dumps(row["device"]), row["original_name"]) in controls
    ] == []
    # Only the name: every entity recorded before keeps its entity ID (as
    # this Home Assistant makes it, see for_this_home_assistant).
    recorded = golden.for_this_home_assistant(
        _recorded(name), snapshot.get("areas", {})
    )
    before = {
        (row["platform"], row["unique_id"]): row["entity_id"]
        for row in recorded["entities"]
    }
    x114 = {
        (platform, unique_id): after
        for platform, unique_id, _before, after in golden.X114_ENTITY_IDS.get(name, [])
    }
    for row in rows:
        key = (row["platform"], row["unique_id"])
        if name in X96F_PLANTS and X96F_DEVICE.search(row["unique_id"]):
            continue
        if key in before and row["unique_id"] in pairs:
            assert row["entity_id"] == OWN_ENTITY_IDS.get(
                row["unique_id"], x114.get(key, before[key])
            )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_silent_mode_read_locally_is_its_state(
    hass: HomeAssistant, freezer: Any
) -> None:
    """The K40 reports the state of its silent mode under a path of its own;
    the reading is the state of the silent mode setting."""
    snapshot = await _snapshot(hass, freezer, "k40_cloud_local")
    rows = {
        f"{row['platform']} {row['unique_id']}": row for row in snapshot["entities"]
    }
    local = rows[
        "sensor gateway-one:local_only:system:powerConstraints:silentMode:status"
    ]
    control = rows["select gateway-one:system:silentMode:enabled:control"]
    assert local["original_name"] == control["original_name"] + " (state)"
    assert local["entity_id"] == "sensor.heating_system_silent_mode"


@pytest.mark.parametrize(
    ("language", "word"),
    [("en", "state"), ("de", "Status"), ("cs", "stav"), ("sv", "status")],
)
def test_the_addition_follows_the_language(language: str, word: str) -> None:
    assert state_suffix(language) == word


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_addition_is_in_the_language_of_home_assistant(
    hass: HomeAssistant, freezer: Any
) -> None:
    hass.config.language = "de"
    snapshot = await _snapshot(hass, freezer, "k40_cloud")
    rows = snapshot["entities"]
    pairs = _pairs(rows)
    named = [row for row in rows if row["unique_id"] in pairs]
    assert named
    assert all(row["original_name"].endswith(" (Status)") for row in named)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_existing_installation_keeps_its_entity_ids_and_own_names(
    hass: HomeAssistant, freezer: Any
) -> None:
    """The registry of the recorded setup (names before, enabled and disabled
    readings, one named by the user): the readings get the new name, the
    entity IDs and the user's name stay."""
    recorded = _recorded("k40_cloud")
    pairs = _pairs(recorded["entities"])
    own = next(
        row
        for row in recorded["entities"]
        if row["unique_id"] in pairs and row["disabled_by"] is None
    )
    original = golden.managed_entry

    def with_registry(hass: HomeAssistant, gateway: Gateway) -> MockConfigEntry:
        entry = original(hass, gateway)
        registry = er.async_get(hass)
        for row in recorded["entities"]:
            item = registry.async_get_or_create(
                row["platform"],
                DOMAIN,
                row["unique_id"],
                config_entry=entry,
                suggested_object_id=row["entity_id"].split(".", 1)[1],
                disabled_by=(
                    er.RegistryEntryDisabler(row["disabled_by"])
                    if row["disabled_by"]
                    else None
                ),
                has_entity_name=True,
                original_name=row["original_name"],
            )
            assert item.entity_id == row["entity_id"]
        registry.async_update_entity(own["entity_id"], name="My own name")
        return entry

    with patch.object(golden, "managed_entry", with_registry):
        snapshot = await _snapshot(hass, freezer, "k40_cloud")
    after = {(row["platform"], row["unique_id"]): row for row in snapshot["entities"]}
    registry = er.async_get(hass)
    for row in recorded["entities"]:
        if row["unique_id"] not in pairs:
            continue
        now = after[(row["platform"], row["unique_id"])]
        assert now["entity_id"] == row["entity_id"]
        assert now["disabled_by"] == row["disabled_by"]
        assert now["original_name"] == row["original_name"] + " (state)"
    item = registry.async_get(own["entity_id"])
    assert item is not None and item.name == "My own name"
    shown = snapshot["states"][f"sensor {own['unique_id']}"]
    assert shown["attributes"]["friendly_name"].endswith("My own name")


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("name", "path", "enabled"),
    [
        # An enabled reading: shown with its new name at once.
        ("connectkey_zone_controls", "/zones/zone1/heating/operationMode", True),
        # A disabled one (never added): its registry entry gets the new name.
        ("k40_cloud", "/system/awayMode/enabled", False),
    ],
)
async def test_a_control_that_comes_later_renames_its_reading(
    hass: HomeAssistant, freezer: Any, name: str, path: str, enabled: bool
) -> None:
    """The setting is not writable at first: the reading alone, without
    "(state)". Once the gateway reports it writable, the control comes and
    the reading gets "(state)" (registry and shown name); the entity ID
    stays."""
    from dataclasses import replace

    from tests.helpers.managed_runtime import wait_for_sources
    from tests.helpers.rrc_cloud import Clock, cloud_patches

    reading = "gateway-one:" + path.strip("/").replace("/", ":")
    freezer.move_to(golden.FROZEN)
    plant = golden.PLANTS[name]
    cloud = plant.build()
    setting = cloud.tree[path]
    cloud.tree[path] = replace(
        setting, metadata=replace(setting.metadata, writable=False)
    )
    clock = Clock()
    entry = golden.managed_entry(hass, plant.gateway)
    registry = er.async_get(hass)

    def control() -> er.RegistryEntry | None:
        return next(
            (
                item
                for item in registry.entities.values()
                if item.unique_id == f"{reading}:control"
            ),
            None,
        )

    with cloud_patches(cloud, clock, plant.gateway):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, reading)
        assert entity_id is not None and control() is None
        item = registry.async_get(entity_id)
        assert item is not None and (item.disabled_by is None) is enabled
        before = item.original_name
        assert before and not before.endswith(" (state)")
        cloud.tree[path] = setting
        clock.now += 3600
        await golden.source_of(entry).async_refresh()
        await hass.async_block_till_done()
        assert control() is not None
        item = registry.async_get(entity_id)
        assert item is not None and item.original_name == before + " (state)"
        assert registry.async_get_entity_id("sensor", DOMAIN, reading) == entity_id
        shown = hass.states.get(entity_id)
        if enabled:
            assert shown is not None
            assert shown.attributes["friendly_name"].endswith(before + " (state)")
        else:
            assert shown is None
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


class _Reading(StateTwinName):
    _attr_has_entity_name = True
    _attr_name = "Boost"

    def __init__(self, coordinator: object, unique_id: str) -> None:
        self.coordinator = coordinator
        self._attr_unique_id = unique_id


class _Control(_Reading):
    pass


def test_a_reading_and_its_control_find_each_other_in_either_order() -> None:
    """Also on the setup path of an entry that is not managed."""
    from homeassistant.helpers.entity import Entity

    from custom_components.bosch_buderus_heating.platform_scope import (
        setup_platform,
    )

    class Coordinator:
        pass

    for first in ("sensor", "switch"):
        coordinator = Coordinator()
        runtime = SimpleNamespace(
            coordinators=(coordinator,), client=SimpleNamespace(metrics=None)
        )
        entry = SimpleNamespace(runtime_data=runtime, entry_id="e")
        reading = _Reading(coordinator, "gw:heatingCircuits:hc1:boostMode")
        control = _Control(coordinator, "gw:heatingCircuits:hc1:boostMode:control")
        other = _Reading(coordinator, "gw:heatingCircuits:hc1:boostTemperature")
        added: list[Entity] = []
        for platform in (first, "switch" if first == "sensor" else "sensor"):
            entities = [control] if platform == "switch" else [reading, other]

            def build(scope: object, add: Any, entities: list[Any] = entities) -> None:
                add(entities)

            setup_platform(
                entry,  # type: ignore[arg-type]
                Platform(platform),
                added.extend,  # type: ignore[arg-type]
                build,
            )
        assert reading.name == "Boost (state)"
        assert other.name == "Boost"
        # The entity ID comes from the name without the addition.
        assert reading.suggested_object_id == "Boost"
        assert len(added) == 3


def test_two_readings_of_one_setting_both_say_state() -> None:
    """The silent mode of a K40: its setting read from the cloud and its state
    read locally; both are readings of the one control, in either order."""
    from custom_components.bosch_buderus_heating import state_twins

    for control_first in (True, False):
        twins = state_twins._Twins()
        cloud = _Reading(None, "gw:system:silentMode:enabled")
        local = _Reading(
            None, "gw:local_only:system:powerConstraints:silentMode:status"
        )
        control = _Control(None, "gw:system:silentMode:enabled:control")
        notes = [("sensor", cloud), ("sensor", local)]
        notes.insert(0 if control_first else 2, ("select", control))
        for domain, entity in notes:
            twins.note(domain, entity)
        assert cloud.name == local.name == "Boost (state)"
        assert control.name == "Boost"


def test_the_table_keeps_no_source_alive() -> None:
    """A source (coordinator) that is unloaded is freed: the table of its
    readings and controls holds neither it nor its entities."""
    import gc
    import weakref

    from custom_components.bosch_buderus_heating import state_twins

    class Coordinator:
        pass

    coordinator = Coordinator()
    reading = _Reading(coordinator, "gw:heatingCircuits:hc1:boostMode")
    control = _Control(coordinator, "gw:heatingCircuits:hc1:boostMode:control")
    state_twins.note_entity("sensor", reading)
    state_twins.note_entity("switch", control)
    assert reading.name == "Boost (state)"
    gone = weakref.ref(coordinator)
    entity = weakref.ref(reading)
    del coordinator, reading, control
    gc.collect()
    assert gone() is None
    assert entity() is None


def _same_names_on_a_device(hass: HomeAssistant, entry: Any) -> list[list[str]]:
    """Enabled entities of one device that show the same name."""
    registry = er.async_get(hass)
    shown: dict[tuple[str | None, str], list[str]] = {}
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        state = hass.states.get(item.entity_id)
        if item.disabled_by is not None or state is None:
            continue
        name = state.attributes.get("friendly_name")
        shown.setdefault((item.device_id, str(name)), []).append(item.entity_id)
    return [sorted(ids) for ids in shown.values() if len(ids) > 1]


def _only_readable(tree: dict[str, Any], path: str) -> None:
    from custom_components.bosch_buderus_heating.pointt.parsers import (
        parse_resource,
    )
    from tests.helpers.rrc_absence import _raw

    resource = tree[path]
    raw = {**_raw(resource), "writeable": 0, "value": resource.value}
    for key, attribute in (
        ("minValue", "minimum"),
        ("maxValue", "maximum"),
        ("unitOfMeasure", "unit"),
    ):
        if (value := getattr(resource.metadata, attribute, None)) is not None:
            raw[key] = value
    tree[path] = parse_resource(raw)


BOOST_PAIRS = (
    (("switch", "boostShortcut:switch"), "boostMode"),
    (("number", "boostShortcut:temperature"), "boostTemperature"),
    (("number", "boostShortcut:duration"), "boostDuration"),
)


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    "readable_only", [False, True], ids=["writable_leaves", "boost_shortcut_only"]
)
async def test_the_boost_readings_of_a_room_controller_say_state(
    hass: HomeAssistant, readable_only: bool
) -> None:
    """A CT200 or TC100.2 writes its boost through one structure; the switch
    and the numbers of it are the controls of the boost readings."""
    from unittest.mock import AsyncMock

    from tests.helpers.rrc_absence import absence_tree, setup, teardown
    from tests.helpers.rrc_cloud import RrcCloud

    tree = absence_tree()
    if readable_only:
        # The TC100.2 reports the boost leaves as readings only.
        _only_readable(tree, "/heatingCircuits/hc1/boostMode")
        _only_readable(tree, "/heatingCircuits/hc1/boostTemperature")
    with patch(
        "custom_components.bosch_buderus_heating.async_migrate_entry",
        AsyncMock(return_value=True),
    ):
        entry, _coordinator, _clock, _sleeps, stack = await setup(hass, RrcCloud(tree))
    try:
        registry = er.async_get(hass)
        prefix = "gateway-one:heatingCircuits:hc1:"
        for (domain, control), reading in BOOST_PAIRS:
            control_id = registry.async_get_entity_id(domain, DOMAIN, prefix + control)
            reading_id = registry.async_get_entity_id(
                "sensor", DOMAIN, prefix + reading
            )
            assert control_id is not None and reading_id is not None
            # Also a disabled reading (the boost duration) is renamed.
            assert registry.async_get(reading_id).original_name == (
                f"{registry.async_get(control_id).original_name} (state)"
            )
            if (reading_state := hass.states.get(reading_id)) is not None:
                control_name = hass.states.get(control_id).attributes["friendly_name"]
                assert reading_state.attributes["friendly_name"] == (
                    f"{control_name} (state)"
                )
            # Only the name: the entity ID comes from the name without it,
            # the name of the control.
            assert reading_id == "sensor." + control_id.split(".", 1)[1]
        assert _same_names_on_a_device(hass, entry) == []
    finally:
        await teardown(hass, entry, stack)


def test_the_addition_passes_on_what_home_assistant_adds_to_the_name_lookup() -> None:
    """A later Home Assistant may hand more to its name lookup: the reading
    passes everything on and still says "(state)"."""
    from homeassistant.helpers.entity import Entity

    original = Entity._name_internal
    handed: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def later(
        self: Entity,
        device_class_name: str | None,
        platform_translations: dict[str, str],
        *more: object,
        **options: object,
    ) -> Any:
        handed.append((more, options))
        return original(self, device_class_name, platform_translations)

    reading = _Reading(None, "gw:heatingCircuits:hc1:boostMode")
    reading.mark_state_twin("sensor")
    with patch.object(Entity, "_name_internal", later):
        assert reading._name_internal(None, {}, "more") == "Boost (state)"
        assert reading._name_internal(None, {}, option=True) == "Boost (state)"
        assert reading._name_internal(
            device_class_name=None, platform_translations={}
        ) == ("Boost (state)")
    assert handed == [(("more",), {}), ((), {"option": True}), ((), {})]
