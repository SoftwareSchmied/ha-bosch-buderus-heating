"""R-10: the room and the name of a radio device of an RRC room controller.

Where the controller reports ``/devices/deviceN/zone`` and
``/devices/deviceN/name`` as writable (the synthetic CT200 shapes), each
radio device gets a disabled selection of its room and a disabled text of
its name; both are read again right before the one request, sent once and
read back, and follow the cloud hold through real cycles.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc, rrc_device_room, rrc_events
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.rrc_contract_device_room import (
    CONTROLLER_KIND,
)
from custom_components.bosch_buderus_heating.rrc_device_room_entities import (
    build_names,
    build_rooms,
)
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from tests.helpers.rrc_cloud import RrcCloud, load_tree
from tests.test_cloud_hold_families import _entity, _hold_window
from tests.test_p9_rrcwrite_controls import (
    FAILURES,
    GW,
    _entries,
    enable,
    entity_id,
    legacy_setup_path,  # noqa: F401
    setup,
    teardown,
    uid,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ROOM = "/devices/device3/zone"
NAME = "/devices/device3/name"
ROOM_KEY = ("select", uid(ROOM))
NAME_KEY = ("text", uid(NAME))


def _tree() -> dict[str, Resource]:
    return load_tree("rrc/ct200-shapes.json")


def _changed(tree: dict[str, Resource], path: str, **fields: Any) -> None:
    resource = tree[path]
    tree[path] = replace(resource, metadata=replace(resource.metadata, **fields))


def _listed(tree: dict[str, Resource], identifier: int, **fields: Any) -> None:
    """The device list with changed fields of one entry."""
    devices = tree[rrc.DEVICE_LIST]
    assert isinstance(devices.value, list)
    tree[rrc.DEVICE_LIST] = replace(
        devices,
        value=[
            {**item, **fields} if item["id"] == identifier else item
            for item in devices.value
        ],
    )


async def _select(hass: HomeAssistant, target: str, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": target, "option": option},
        blocking=True,
    )


async def test_each_radio_device_gets_a_disabled_room_and_name(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        entries = _entries(hass, entry)
        for device in range(2, 12):
            for key in (
                ("select", uid(f"/devices/device{device}/zone")),
                ("text", uid(f"/devices/device{device}/name")),
            ):
                item = entries[key]
                assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
                assert item.entity_category is not None
        assert entries[ROOM_KEY].original_name == "Room"
        assert entries[NAME_KEY].original_name == "Device name"
        # The controller itself stays in its room and keeps its name.
        assert ("select", uid("/devices/device1/zone")) not in entries
        assert ("text", uid("/devices/device1/name")) not in entries
        assert cloud.requested("/devices/device1/zone") == 0
        # The raw name has no entity; the room keeps a disabled reading.
        assert ("sensor", uid(NAME, "value")) not in entries
        assert ("sensor", f"{GW}:devices:device3:name") not in entries
        reading = entries[("sensor", f"{GW}:devices:device3:zone")]
        assert reading.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert reading.original_name == "Room (state)"
        assert cloud.requested(ROOM) >= 1
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


def _leaf_copy(tree: dict[str, Resource], path: str, source: str) -> None:
    tree[path] = replace(tree[source], path=path)


def test_the_controller_and_an_unlisted_device_get_no_room_or_name() -> None:
    """The leaves of the controller (device1) and of a device the list does
    not hold give no control, also when they are read and writable."""
    tree = _tree()
    assert ROOM in tree and NAME in tree
    controller = rrc_device_room._list_entry(tree, 1)
    assert controller is not None
    assert str(controller["type"]).casefold() == CONTROLLER_KIND
    assert rrc_device_room._list_entry(tree, 77) is None
    for device in ("device1", "device77"):
        _leaf_copy(tree, f"/devices/{device}/zone", ROOM)
        _leaf_copy(tree, f"/devices/{device}/name", NAME)
    context = ControlContext(rrc_plant=True)
    rooms = {item.resource_path for item in build_rooms(tree, context)}
    names = {item.resource_path for item in build_names(tree, context)}
    assert ROOM in rooms and NAME in names
    for device in ("device1", "device77"):
        assert f"/devices/{device}/zone" not in rooms
        assert f"/devices/{device}/name" not in names
    assert not rrc_device_room.listed_radio_device(tree, "/devices/device1/name")
    assert not rrc_device_room.movable(tree, "/devices/device77/zone")


async def test_the_room_is_written_once_and_read_back(hass: HomeAssistant) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, ROOM_KEY)
        target = entity_id(hass, entry, ROOM_KEY)
        state = hass.states.get(target)
        assert state.state == "2: Raum 2"
        assert state.attributes["options"][:2] == ["1: Raum 1", "2: Raum 2"]
        assert len(state.attributes["options"]) == 11
        lists = cloud.requested(rrc.DEVICE_LIST)
        await _select(hass, target, "1: Raum 1")
        assert cloud.written() == [("PUT", ROOM, 1)]
        assert hass.states.get(target).state == "1: Raum 1"
        # The device list is read again after the confirmed write.
        assert cloud.requested(rrc.DEVICE_LIST) > lists
        # The room it is in already sends nothing.
        await _select(hass, target, "1: Raum 1")
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)


def _not_writable(tree: dict[str, Resource]) -> None:
    _changed(tree, ROOM, writable=False)


def _fixed(tree: dict[str, Resource]) -> None:
    _listed(tree, 3, positioningMode="fixed")


def _a_text(tree: dict[str, Resource]) -> None:
    tree[ROOM] = parse_resource(
        {"id": ROOM, "type": "stringValue", "writeable": 1, "value": "2"}
    )


def _unused(tree: dict[str, Resource]) -> None:
    _changed(tree, ROOM, used=False)


def _unlisted(tree: dict[str, Resource]) -> None:
    devices = tree[rrc.DEVICE_LIST]
    assert isinstance(devices.value, list)
    tree[rrc.DEVICE_LIST] = replace(
        devices, value=[item for item in devices.value if item["id"] != 3]
    )


@pytest.mark.parametrize(
    "change",
    [_not_writable, _fixed, _a_text, _unused, _unlisted],
    ids=["not_writable", "fixed", "text", "unused", "unlisted"],
)
async def test_no_room_selection_without_a_writable_movable_room(
    hass: HomeAssistant, change
) -> None:
    tree = _tree()
    change(tree)
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        entries = _entries(hass, entry)
        assert ROOM_KEY not in entries
        # The other devices keep theirs.
        assert ("select", uid("/devices/device2/zone")) in entries
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_fixed_device_keeps_its_name_control(hass: HomeAssistant) -> None:
    tree = _tree()
    _fixed(tree)
    _changed(tree, ROOM, writable=True)
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        entries = _entries(hass, entry)
        assert ROOM_KEY not in entries
        assert NAME_KEY in entries
    finally:
        await teardown(hass, entry, stack)


async def test_no_name_text_where_the_name_is_not_writable(
    hass: HomeAssistant,
) -> None:
    tree = _tree()
    _changed(tree, NAME, writable=False)
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        entries = _entries(hass, entry)
        assert NAME_KEY not in entries
        assert ("sensor", f"{GW}:devices:device3:name") not in entries
        assert ROOM_KEY in entries
    finally:
        await teardown(hass, entry, stack)


async def test_a_room_changed_elsewhere_is_not_overwritten(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, ROOM_KEY)
        target = entity_id(hass, entry, ROOM_KEY)
        cloud.tree[ROOM] = replace(cloud.tree[ROOM], value=5.0)
        with pytest.raises(ServiceValidationError) as refused:
            await _select(hass, target, "1: Raum 1")
        assert refused.value.translation_key == "write_validation_failed"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_room_outside_the_reported_limits_is_refused_unsent(
    hass: HomeAssistant,
) -> None:
    tree = _tree()
    _changed(tree, ROOM, maximum=2.0)
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, ROOM_KEY)
        target = entity_id(hass, entry, ROOM_KEY)
        with pytest.raises(ServiceValidationError) as refused:
            await _select(hass, target, "3: Raum 3")
        assert refused.value.translation_key == "zone_assignment_outside_limits"
        with pytest.raises(ServiceValidationError):
            await _select(hass, target, "12: Raum 12")
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("failure", sorted(FAILURES))
async def test_a_failed_room_is_sent_once_and_not_shown(
    hass: HomeAssistant, failure: str
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, ROOM_KEY)
        target = entity_id(hass, entry, ROOM_KEY)
        FAILURES[failure](cloud, ROOM)
        with pytest.raises(HomeAssistantError):
            await _select(hass, target, "1: Raum 1")
        assert cloud.written() == [("PUT", ROOM, 1)]
        assert hass.states.get(target).state != "1: Raum 1"
    finally:
        await teardown(hass, entry, stack)


async def test_the_device_name_is_written_once_in_base64_and_read_back(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        target = entity_id(hass, entry, NAME_KEY)
        assert hass.states.get(target).state == "Geraet 3"
        await hass.services.async_call(
            "text",
            "set_value",
            {"entity_id": target, "value": " Fenster links "},
            blocking=True,
        )
        assert cloud.written() == [("PUT", NAME, rrc_events.wire_name("Fenster links"))]
        assert hass.states.get(target).state == "Fenster links"
        await hass.services.async_call(
            "text",
            "set_value",
            {"entity_id": target, "value": "Fenster links"},
            blocking=True,
        )
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("name", ["", "   ", "x" * 33, "a\tb"])
async def test_a_device_name_that_does_not_fit_is_refused_unsent(
    hass: HomeAssistant, name: str
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        component = hass.data["entity_components"]["text"]
        entity = component.get_entity(entity_id(hass, entry, NAME_KEY))
        with pytest.raises(HomeAssistantError) as refused:
            await entity.async_set_value(name)
        assert refused.value.translation_key == "rrc_device_name_invalid"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_device_name_changed_elsewhere_is_not_overwritten(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        cloud.tree[NAME] = replace(cloud.tree[NAME], value=rrc_events.wire_name("Bad"))
        component = hass.data["entity_components"]["text"]
        entity = component.get_entity(entity_id(hass, entry, NAME_KEY))
        with pytest.raises(HomeAssistantError) as refused:
            await entity.async_set_value("Küche")
        assert refused.value.translation_key == "rrc_device_name_changed"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_room_and_name_follow_the_cloud_hold_through_real_cycles(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(_tree())
    entry, clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, ROOM_KEY, NAME_KEY)
        coordinator = entry.runtime_data.coordinators[0]

        async def change_room() -> None:
            select = _entity(hass, "RrcDeviceRoom")
            await _select(hass, select.entity_id, "1: Raum 1")

        await _hold_window(
            hass,
            coordinator,
            cloud,
            clock,
            {"RrcDeviceRoom", "RrcDeviceName"},
            change_room,
        )
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


def test_the_room_and_the_name_are_read_after_every_other_device_leaf() -> None:
    devices = _tree()[rrc.DEVICE_LIST]
    paths = rrc.device_setting_paths(devices)
    rooms = [index for index, path in enumerate(paths) if path.endswith("/zone")]
    names = [index for index, path in enumerate(paths) if path.endswith("/name")]
    others = [
        index
        for index, path in enumerate(paths)
        if not path.endswith(("/zone", "/name"))
    ]
    assert rooms and names and others
    assert max(others) < min(rooms + names)
    assert "/devices/device1/zone" not in paths
    assert "/devices/device1/name" not in paths
    # A limit drops them first.
    assert not any(
        path.endswith(("/zone", "/name"))
        for path in rrc.device_setting_paths(devices, len(others))
    )
