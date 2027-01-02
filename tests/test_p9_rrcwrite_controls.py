"""p9-rrcwrite: the new controls of a room controller through real setups.

Every control is created from the CT200 tree of ``ct200-shapes.json`` with
the leaf of the case laid over it (synthetic values), enabled, written once
through Home Assistant and confirmed by the read-back of the fake cloud. The
failure paths (403, 429, a timeout and a read-back that never shows the
value) send exactly one request and never show the value as set. Expected
behaviour; nothing here is confirmed on a real controller.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_events
from custom_components.bosch_buderus_heating.cloud_hold import GRACE_CYCLES
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceNotFound,
    ResourceReference,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT, assess_control
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def uid(path: str, role: str = "control") -> str:
    return f"{GW}:{path.strip('/').replace('/', ':')}:{role}"


def add_leaf(tree: dict[str, Resource], wire: dict[str, Any]) -> dict[str, Resource]:
    """The tree with one more leaf, referenced from its parents."""
    resource = parse_resource(wire)
    tree[resource.path] = resource
    child = resource.path
    while (parent := child.rsplit("/", 1)[0]) != "":
        container = tree.get(parent)
        if container is None:
            tree[parent] = parse_resource(
                {"id": parent, "type": "refEnum", "references": [{"id": child}]}
            )
        elif all(item.path != child for item in container.references):
            tree[parent] = replace(
                container,
                references=(*container.references, ResourceReference(child)),
            )
        child = parent
    return tree


@dataclass(frozen=True, slots=True)
class Case:
    """One control: its wire resource, the action and what it sends."""

    card: str
    platform: str
    wire: dict[str, Any]
    service: str
    data: dict[str, Any]
    sent: Any
    shown: str
    before: str | None = None
    unique_id: str | None = None

    @property
    def path(self) -> str:
        return str(self.wire["id"])

    @property
    def key(self) -> tuple[str, str]:
        return (self.platform, self.unique_id or uid(self.path))


def _text(path: str, value: str, **fields: Any) -> dict[str, Any]:
    return {"id": path, "type": "stringValue", "writeable": 1, "value": value, **fields}


CASES = (
    Case(
        "R-14",
        "switch",
        _text("/devices/device2/etrv/whisperMode/enabled", "false"),
        "turn_on",
        {},
        "true",
        STATE_ON,
        before=STATE_OFF,
    ),
    Case(
        "R-15",
        "switch",
        # The reading in capitals shows on (any letter case, like the app).
        _text("/gateway/pirSensitivity", "HIGH"),
        "turn_off",
        {},
        "disable",
        STATE_OFF,
        before=STATE_ON,
    ),
    Case(
        "R-15",
        "switch",
        _text("/gateway/pirSensitivity", "disable"),
        "turn_on",
        {},
        "high",
        STATE_ON,
        before=STATE_OFF,
    ),
    Case(
        "R-01",
        "switch",
        _text("/heatSources/enabled", "true", allowedValues=["true", "false"]),
        "turn_off",
        {},
        "false",
        STATE_OFF,
        before=STATE_ON,
    ),
    Case(
        "L-21",
        "select",
        _text("/gateway/ui/splashScreen", "clock"),
        "select_option",
        {"option": "weather"},
        "weather",
        "weather",
        before="clock",
    ),
    Case(
        "L-21",
        "select",
        _text("/gateway/time/timeZone", "Europe/Berlin"),
        "select_option",
        {"option": "Europe/Vienna"},
        "Europe/Vienna",
        "Europe/Vienna",
        before="Europe/Berlin",
    ),
    Case(
        "R-16",
        "select",
        _text("/zones/zn1/icon", "living room"),
        "select_option",
        {"option": "kitchen"},
        "kitchen",
        "kitchen",
        before="living_room",
    ),
    Case(
        "R-08",
        "select",
        _text(
            "/heatingCircuits/hc1/typeRoomControl",
            "room",
            allowedValues=["room", "outdoor"],
        ),
        "select_option",
        {"option": "outdoor"},
        "outdoor",
        "outdoor",
        before="room",
    ),
    Case(
        "R-08",
        "select",
        _text(
            "/heatingCircuits/hc1/buildingHeatup",
            "normal",
            allowedValues=["slow", "normal", "fast"],
        ),
        "select_option",
        {"option": "fast"},
        "fast",
        "fast",
        before="normal",
    ),
    Case(
        "L-02",
        "number",
        {
            "id": "/energy/offset",
            "type": "floatValue",
            "writeable": 1,
            "unitOfMeasure": "%",
            "minValue": 50.0,
            "maxValue": 150.0,
            "stepSize": 1.0,
            "value": 100.0,
        },
        "set_value",
        {"value": 105},
        105,
        "105.0",
        before="100.0",
    ),
)
IDS = [f"{case.card}-{case.path.rsplit('/', 1)[-1]}-{case.sent}" for case in CASES]


def tree_with(case: Case) -> dict[str, Resource]:
    return add_leaf(load_tree("rrc/ct200-shapes.json"), dict(case.wire))


def _entries(hass: HomeAssistant, entry) -> dict[tuple[str, str], er.RegistryEntry]:
    return {
        (item.domain, item.unique_id): item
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


def no_wait(entry) -> list[float]:
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    coordinator = entry.runtime_data.coordinators[0]
    coordinator._write_service._sleep = sleep
    coordinator._switch_program_service.sleep = sleep
    return sleeps


async def teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


async def enable(hass: HomeAssistant, entry, *keys: tuple[str, str]) -> None:
    registry = er.async_get(hass)
    entries = _entries(hass, entry)
    for key in keys:
        registry.async_update_entity(entries[key].entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    no_wait(entry)


def entity_id(hass: HomeAssistant, entry, key: tuple[str, str]) -> str:
    return _entries(hass, entry)[key].entity_id


async def act(hass: HomeAssistant, case: Case, target: str) -> None:
    await hass.services.async_call(
        case.platform,
        case.service,
        {"entity_id": target, **case.data},
        blocking=True,
    )


@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_the_control_is_disabled_and_writes_once(
    hass: HomeAssistant, case: Case
) -> None:
    cloud = RrcCloud(tree_with(case))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        item = _entries(hass, entry)[case.key]
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert item.entity_category is not None
        assert item.entity_category.value == "config"
        assert item.translation_key is not None
        await enable(hass, entry, case.key)
        target = entity_id(hass, entry, case.key)
        if case.before is not None:
            assert hass.states.get(target).state == case.before
        await act(hass, case, target)
        assert cloud.written() == [("PUT", case.path, case.sent)]
        assert hass.states.get(target).state == case.shown
        # The next regular cycle keeps the value and sends nothing again.
        coordinator = entry.runtime_data.coordinators[0]
        _clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(target).state == case.shown
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)


FAILURES: dict[str, Callable[[RrcCloud, str], None]] = {
    "403": lambda cloud, path: cloud.forbidden.add(path),
    "429": lambda cloud, path: cloud.rate_limit_writes.__setitem__(path, 30.0),
    "timeout": lambda cloud, path: cloud.timeout_after_write.__setitem__(path, False),
    "not_taken": lambda cloud, path: cloud.ignore_writes.add(path),
    "404": lambda cloud, path: cloud.write_errors.__setitem__(
        path, ResourceNotFound(path, 404)
    ),
    "500": lambda cloud, path: cloud.write_errors.__setitem__(
        path, ServiceUnavailable(500)
    ),
}


@pytest.mark.parametrize("failure", sorted(FAILURES))
@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_a_failed_write_is_sent_once_and_not_shown(
    hass: HomeAssistant, case: Case, failure: str
) -> None:
    cloud = RrcCloud(tree_with(case))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, case.key)
        target = entity_id(hass, entry, case.key)
        FAILURES[failure](cloud, case.path)
        with pytest.raises(HomeAssistantError):
            await act(hass, case, target)
        assert cloud.written() == [("PUT", case.path, case.sent)]
        assert hass.states.get(target).state != case.shown
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("case", CASES, ids=IDS)
async def test_a_setting_that_is_not_writable_gets_no_control(
    hass: HomeAssistant, case: Case
) -> None:
    cloud = RrcCloud(tree_with(replace(case, wire={**case.wire, "writeable": 0})))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert case.key not in _entries(hass, entry)
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


# --------------------------------------------- R-15: only for its two values
PRESENCE = "/gateway/pirSensitivity"
PRESENCE_KEY = ("switch", uid(PRESENCE))


@pytest.mark.parametrize(
    ("wire", "offered"),
    [
        pytest.param(_text(PRESENCE, "medium"), False, id="other_level"),
        pytest.param(_text(PRESENCE, "7"), False, id="number"),
        pytest.param(_text(PRESENCE, "High"), True, id="capitals"),
        pytest.param(
            _text(PRESENCE, "high", allowedValues=["low", "medium", "high"]),
            False,
            id="list_without_disable",
        ),
        pytest.param(
            _text(PRESENCE, "disable", allowedValues=["disable", "low"]),
            False,
            id="list_without_high",
        ),
        pytest.param(
            _text(PRESENCE, "low", allowedValues=["low", "high", "disable"]),
            True,
            id="list_with_both",
        ),
        pytest.param(_text(PRESENCE, "medium", allowedValues=[]), False, id="empty"),
        pytest.param(
            _text(PRESENCE, "high", allowedValues=["high"]), False, id="only_high"
        ),
    ],
)
async def test_the_presence_sensor_is_a_switch_only_for_its_two_values(
    hass: HomeAssistant, wire: dict[str, Any], offered: bool
) -> None:
    cloud = RrcCloud(add_leaf(load_tree("rrc/ct200-shapes.json"), dict(wire)))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert (PRESENCE_KEY in _entries(hass, entry)) is offered
        # Never a selection instead, not even of a single value.
        assert ("select", uid(PRESENCE)) not in _entries(hass, entry)
        # The reading itself stays.
        assert ("sensor", uid(PRESENCE, "value")) in _entries(hass, entry)
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize(
    ("allowed", "reason"),
    [(["high"], "too_few_options"), (["disable", "medium"], "too_few_options")],
)
def test_the_presence_sensor_needs_both_values_advertised(
    allowed: list[str], reason: str
) -> None:
    resource = parse_resource(_text(PRESENCE, "high", allowedValues=allowed))
    assessment = assess_control(resource, RRC_CONTEXT)
    assert not assessment.eligible
    assert assessment.rejection_reason == reason


# ------------------------------------------------------------ R-16: room name
NAME = "/zones/zn1/name"
NAME_KEY = ("text", uid(NAME))


async def test_the_room_name_is_written_once_in_base64_and_read_back(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(load_tree("rrc/ct200-shapes.json"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        item = _entries(hass, entry)[NAME_KEY]
        assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert item.entity_category is not None
        await enable(hass, entry, NAME_KEY)
        target = entity_id(hass, entry, NAME_KEY)
        assert hass.states.get(target).state == "Raum 1"
        await hass.services.async_call(
            "text",
            "set_value",
            {"entity_id": target, "value": " Küche "},
            blocking=True,
        )
        assert cloud.written() == [("PUT", NAME, rrc_events.wire_name("Küche"))]
        assert hass.states.get(target).state == "Küche"
        # The same name again sends nothing.
        await hass.services.async_call(
            "text", "set_value", {"entity_id": target, "value": "Küche"}, blocking=True
        )
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("name", ["", "   ", "x" * 33, "ä" * 17, "a\tb"])
async def test_a_room_name_that_does_not_fit_is_refused_unsent(
    hass: HomeAssistant, name: str
) -> None:
    cloud = RrcCloud(load_tree("rrc/ct200-shapes.json"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        target = entity_id(hass, entry, NAME_KEY)
        component = hass.data["entity_components"]["text"]
        entity = component.get_entity(target)
        with pytest.raises(HomeAssistantError) as refused:
            await entity.async_set_value(name)
        assert refused.value.translation_key == "rrc_room_name_invalid"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_a_room_name_changed_elsewhere_is_not_overwritten(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(load_tree("rrc/ct200-shapes.json"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        target = entity_id(hass, entry, NAME_KEY)
        cloud.tree[NAME] = replace(cloud.tree[NAME], value=rrc_events.wire_name("Büro"))
        component = hass.data["entity_components"]["text"]
        with pytest.raises(HomeAssistantError) as refused:
            await component.get_entity(target).async_set_value("Küche")
        assert refused.value.translation_key == "rrc_room_name_changed"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("failure", sorted(FAILURES))
async def test_a_failed_room_name_is_sent_once(
    hass: HomeAssistant, failure: str
) -> None:
    cloud = RrcCloud(load_tree("rrc/ct200-shapes.json"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY)
        target = entity_id(hass, entry, NAME_KEY)
        FAILURES[failure](cloud, NAME)
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                "text",
                "set_value",
                {"entity_id": target, "value": "Küche"},
                blocking=True,
            )
        assert cloud.written() == [("PUT", NAME, rrc_events.wire_name("Küche"))]
        assert hass.states.get(target).state != "Küche"
    finally:
        await teardown(hass, entry, stack)


async def test_a_room_name_that_is_not_writable_gets_no_text(
    hass: HomeAssistant,
) -> None:
    tree = load_tree("rrc/ct200-shapes.json")
    tree[NAME] = replace(
        tree[NAME], metadata=replace(tree[NAME].metadata, writable=False)
    )
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert NAME_KEY not in _entries(hass, entry)
    finally:
        await teardown(hass, entry, stack)


# ------------------------------------------------- R-16: unknown room icon
async def test_an_unknown_room_icon_is_shown_and_choosing_it_sends_nothing(
    hass: HomeAssistant,
) -> None:
    case = CASES[6]
    tree = tree_with(replace(case, wire={**case.wire, "value": "garage"}))
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, case.key)
        target = entity_id(hass, entry, case.key)
        state = hass.states.get(target)
        assert state.state == "garage"
        assert "garage" in state.attributes["options"]
        assert "kitchen" in state.attributes["options"]
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": target, "option": "garage"},
            blocking=True,
        )
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


# ------------------------------------------------- the cloud hold (real cycles)
BLIP = ServiceUnavailable(503)
UNREACHABLE = "command_cloud_unreachable"
R01 = next(case for case in CASES if case.card == "R-01")


async def _cycle(hass: HomeAssistant, coordinator, clock: Clock) -> None:
    clock.now += 60
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def _shown(hass: HomeAssistant, targets: list[str]) -> dict[str, bool]:
    return {
        target: hass.states.get(target).state != "unavailable" for target in targets
    }


async def through_an_outage(
    hass: HomeAssistant,
    entry,
    cloud: RrcCloud,
    clock: Clock,
    targets: list[str],
    refused: list[Callable[[], Any]],
) -> None:
    """Real cycles: the entities stay over three failed cycles and refuse a
    change unsent, go unavailable when the hold ends (a change still sends
    nothing) and come back with the cloud."""
    coordinator = entry.runtime_data.coordinators[0]
    await _cycle(hass, coordinator, clock)
    assert all(_shown(hass, targets).values()), _shown(hass, targets)
    written = len(cloud.written())
    cloud.bulk_error = BLIP
    for failed in range(1, GRACE_CYCLES + 1):
        await _cycle(hass, coordinator, clock)
        assert coordinator.cloud_holding()
        assert all(_shown(hass, targets).values()), (failed, _shown(hass, targets))
        if failed == 2:
            for change in refused:
                with pytest.raises(HomeAssistantError) as caught:
                    await change()
                assert caught.value.translation_key == UNREACHABLE
    await _cycle(hass, coordinator, clock)
    assert not coordinator.cloud_holding()
    assert not any(_shown(hass, targets).values()), _shown(hass, targets)
    for change in refused:
        with pytest.raises(HomeAssistantError):
            await change()
    assert len(cloud.written()) == written
    cloud.bulk_error = None
    clock.now += 300
    await _cycle(hass, coordinator, clock)
    assert coordinator.last_update_success
    assert all(_shown(hass, targets).values()), _shown(hass, targets)
    assert len(cloud.written()) == written


async def test_the_room_name_and_the_heat_source_switch_follow_the_cloud(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(tree_with(R01))
    entry, clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, NAME_KEY, R01.key)
        name = entity_id(hass, entry, NAME_KEY)
        switch = entity_id(hass, entry, R01.key)
        texts = hass.data["entity_components"]["text"]
        switches = hass.data["entity_components"]["switch"]

        async def rename() -> None:
            await texts.get_entity(name).async_set_value("Küche")

        async def switch_off() -> None:
            await switches.get_entity(switch).async_turn_off()

        await through_an_outage(
            hass, entry, cloud, clock, [name, switch], [rename, switch_off]
        )
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


# -------------------------------------------------- R-01: used and available
@pytest.mark.parametrize(
    ("flags", "offered"),
    [
        ({}, True),
        ({"used": "true", "available": "true"}, True),
        ({"used": "false"}, False),
        ({"available": "false"}, False),
    ],
    ids=["no_flags", "used", "unused", "unavailable"],
)
async def test_the_heat_source_switch_needs_a_used_and_available_setting(
    hass: HomeAssistant, flags: dict[str, str], offered: bool
) -> None:
    tree = add_leaf(load_tree("rrc/ct200-shapes.json"), {**R01.wire, **flags})
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        assert (R01.key in _entries(hass, entry)) is offered
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_the_heat_source_switch_goes_unavailable_once_unused(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(tree_with(R01))
    entry, clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, R01.key)
        target = entity_id(hass, entry, R01.key)
        coordinator = entry.runtime_data.coordinators[0]
        assert hass.states.get(target).state == STATE_ON
        shown = cloud.tree[R01.path]
        cloud.tree[R01.path] = replace(
            shown, metadata=replace(shown.metadata, used=False)
        )
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        await _cycle(hass, coordinator, clock)
        assert hass.states.get(target).state == "unavailable"
        switches = hass.data["entity_components"]["switch"]
        with pytest.raises(HomeAssistantError):
            await switches.get_entity(target).async_turn_off()
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


# --------------------------------- the names of existing readings (registry)
async def test_the_readings_next_to_new_controls_keep_their_names(
    hass: HomeAssistant,
) -> None:
    """The heat source reading keeps its name and the splash screen its
    translated states; only the new switch has the new name. A reading next
    to a control is marked "(state)" (K-E3)."""
    tree = tree_with(R01)
    add_leaf(tree, _text("/gateway/ui/splashScreen", "clock"))
    add_leaf(
        tree,
        _text(
            "/heatingCircuits/hc1/typeRoomControl",
            "room",
            allowedValues=["room", "outdoor"],
        ),
    )
    cloud = RrcCloud(tree)
    entry, _clock, stack = await setup(hass, cloud)
    try:
        found = {
            (domain, unique_id.removeprefix(f"{GW}:")): item
            for (domain, unique_id), item in _entries(hass, entry).items()
            if any(
                part in unique_id
                for part in ("heatSources:enabled", "splashScreen", "typeRoomControl")
            )
        }
        names = {
            key: (item.original_name, item.translation_key)
            for key, item in found.items()
        }
        assert names == {
            ("sensor", "heatSources:enabled"): (
                "Heat generator \N{EN DASH} Enabled (state)",
                None,
            ),
            ("switch", "heatSources:enabled:control"): (
                "Heat generator \N{EN DASH} Heat generator connected",
                "rrc_heat_source_connected",
            ),
            ("binary_sensor", "heatSources:enabled:flag"): (
                "Heat generator connected",
                "rrc_heat_source_connected",
            ),
            ("sensor", "gateway:ui:splashScreen"): (
                "Gateway \N{EN DASH} Splash screen (state)",
                "on_off_text",
            ),
            ("select", "gateway:ui:splashScreen:control"): (
                "Gateway \N{EN DASH} Splash screen",
                "rrc_splash_screen",
            ),
            ("sensor", "heatingCircuits:hc1:typeRoomControl"): (
                "Heating circuit 1 \N{EN DASH} Room control type (state)",
                None,
            ),
            ("select", "heatingCircuits:hc1:typeRoomControl:control"): (
                "Heating circuit 1 \N{EN DASH} Room control type",
                "rrc_room_control_type",
            ),
        }
        # The entity ID of the heat source reading stays as it was.
        assert found[("sensor", "heatSources:enabled")].entity_id.startswith(
            "sensor.room_controller_heat_generator_enabled"
        )
    finally:
        await teardown(hass, entry, stack)
