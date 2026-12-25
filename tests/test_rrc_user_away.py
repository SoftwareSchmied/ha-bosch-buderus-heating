"""B-06: the away status of each user of a room controller's automatic absence.

Names, contact data, addresses and coordinates are never read. Only each
user's away status is: user 1 once per discovery, each further user once the
one before answered. Each becomes a disabled binary sensor named by its
number, never by a name; nothing is written, and neither a stored inventory
nor the diagnostics keep a value of it. Expected, untested on a real
installation.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_contract_extras as extras
from custom_components.bosch_buderus_heating import rrc_contracts
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    stored_resource,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    is_never_read,
    is_private_resource,
    supports_entity,
)
from custom_components.bosch_buderus_heating.rrc_extras_entities import (
    build_away_users,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
USER = [extras.away_status_path(number) for number in range(1, 5)]
MARKER = "PRIVATE-MARKER-AWAY"
NEVER = (
    "/system/autoAway/users",
    "/system/autoAway/users/list",
    "/system/autoAway/users/us1",
    "/system/autoAway/users/us1/name",
    "/system/autoAway/users/us1/phone",
    "/system/autoAway/users/us1/awayStatus/name",
    "/system/location/coordinates",
    "/gateway/user/email",
    "/gateway/installer/phone",
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def status(path: str, value: object, **fields: object) -> Resource:
    kind = "stringValue" if isinstance(value, str) else "object"
    return parse_resource(
        {"id": path, "type": kind, "writeable": 1, "value": value, **fields}
    )


def unique_id(number: int) -> str:
    return f"{GW}:system:autoAway:users:us{number}:awayStatus:away"


# ------------------------------------------------------------ pure rules
@pytest.mark.parametrize(
    ("value", "away"),
    [
        ("true", True),
        ("false", False),
        (" TRUE ", True),
        (True, True),
        (False, False),
        ({"away": "true"}, True),
        ({"away": False, "name": MARKER}, False),
        ({"name": "true"}, None),
        ("yes", None),
        ("", None),
        (1, None),
        (None, None),
        (["true"], None),
    ],
)
def test_the_away_status(value: object, away: bool | None) -> None:
    assert extras.away_status(value) is away


def test_the_users_are_numbered_and_bounded() -> None:
    assert extras.away_user(USER[0]) == 1
    assert extras.away_user(extras.away_status_path(16)) == 16
    for path in (
        extras.away_status_path(17),
        "/system/autoAway/users/us0/awayStatus",
        "/system/autoAway/users/us1/name",
        "/system/autoAway/users/usx/awayStatus",
    ):
        assert extras.away_user(path) is None, path
    assert extras.next_away_status(USER[0]) == USER[1]
    assert extras.next_away_status(extras.away_status_path(16)) is None
    assert extras.next_away_status("/system/autoAway/enabled") is None


def test_only_the_away_status_is_read_and_it_stays_private() -> None:
    for path in USER:
        assert not is_never_read(path), path
        # No generic entity, and a stored inventory keeps no value.
        assert is_private_resource(path), path
        assert not supports_entity(status(path, "true"), rrc_plant=True)
    for path in NEVER:
        assert is_never_read(path), path
    kept = stored_resource(status(USER[0], {"away": "true", "name": MARKER}))
    assert MARKER not in repr(kept)
    assert kept.value is None


def test_the_contract_probes_the_first_user_only() -> None:
    registry = rrc_contracts.registry()
    assert registry.optional_children("/system/autoAway") == (USER[0],)
    assert rrc_contracts.poll_group(USER[2]) is PollGroup.CONTROL


def test_the_sensors_need_a_status_they_can_read() -> None:
    resources = {
        USER[1]: status(USER[1], "true"),
        USER[0]: status(USER[0], "false"),
        USER[2]: status(USER[2], "maybe"),
        USER[3]: status(USER[3], "true", available="false"),
    }
    built = build_away_users(resources, RRC_CONTEXT)
    assert [item.resource_path for item in built] == [USER[0], USER[1]]
    for item in built:
        assert item.translation_key == "rrc_user_away"
        assert item.entity_registry_enabled_default is False
        assert item.device_class is None


# --------------------------------------------------------------- real setup
def plant(**changes: Resource | None) -> dict[str, Resource]:
    """The CT200 shapes (their user list and user 1's name hold private
    markers) with the away status of users 1 and 2."""
    tree = load_tree("rrc/ct200-shapes.json")
    tree[USER[0]] = status(USER[0], "false")
    tree[USER[1]] = status(USER[1], {"away": "true", "name": MARKER})
    for path, resource in changes.items():
        if resource is None:
            tree.pop(path, None)
        else:
            tree[path] = resource
    return tree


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


async def cycle(hass: HomeAssistant, entry, clock: Clock, seconds: int = 600):
    clock.now += seconds
    await entry.runtime_data.coordinators[0].async_refresh()
    await hass.async_block_till_done()


async def test_each_user_is_read_and_shown_without_a_name(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger=PACKAGE)
    cloud = RrcCloud(plant())
    entry, clock, stack = await setup(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        # Users 1 and 2 answer; user 3 is asked once (500), user 4 never.
        assert [cloud.requested(path) for path in USER] == [1, 1, 1, 0]
        assert not [path for path in cloud.all_requested() if is_never_read(path)]
        assert coordinator.discovery_diagnostics.stop_reason == "complete"
        found = entries(hass, entry)
        for number in (1, 2):
            item = found[unique_id(number)]
            assert item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            assert item.translation_key == "rrc_user_away"
        assert unique_id(3) not in found
        registry = er.async_get(hass)
        for number in (1, 2):
            registry.async_update_entity(
                found[unique_id(number)].entity_id, disabled_by=None
            )
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        found = entries(hass, entry)
        first = hass.states.get(found[unique_id(1)].entity_id)
        assert first.state == STATE_OFF
        assert first.attributes["friendly_name"].endswith("User 1 absent")
        second = hass.states.get(found[unique_id(2)].entity_id)
        assert second.state == STATE_ON
        assert second.attributes["friendly_name"].endswith("User 2 absent")

        # Followed at the pace of the automatic absence.
        cloud.tree[USER[0]] = status(USER[0], "true")
        cloud.tree[USER[1]] = status(USER[1], "later")
        await cycle(hass, entry, clock)
        assert hass.states.get(found[unique_id(1)].entity_id).state == STATE_ON
        assert hass.states.get(found[unique_id(2)].entity_id).state == STATE_UNKNOWN
        cloud.tree[USER[0]] = status(USER[0], "true", available="false")
        await cycle(hass, entry, clock)
        assert hass.states.get(found[unique_id(1)].entity_id).state == (
            STATE_UNAVAILABLE
        )
        assert cloud.writes == []

        # No name, contact or location anywhere.
        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        texts = (
            json.dumps(diagnostics),
            json.dumps(coordinator.inventory._data()),
            json.dumps(
                [(s.state, dict(s.attributes)) for s in hass.states.async_all()]
            ),
            json.dumps([item.original_name for item in found.values()]),
            caplog.text,
        )
        for text in texts:
            for marker in (MARKER, "PRIVATE-MARKER", "UFJJVkFURS1NQVJLRVItTkFNRQ"):
                assert marker not in text
    finally:
        await teardown(hass, entry, stack)


async def test_without_an_away_status_one_probe(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant(**{USER[0]: None, USER[1]: None}))
    entry, clock, stack = await setup(hass, cloud)
    try:
        assert [cloud.requested(path) for path in USER] == [1, 0, 0, 0]
        for _ in range(3):
            await cycle(hass, entry, clock)
        assert [cloud.requested(path) for path in USER] == [1, 0, 0, 0]
        assert not {unique_id(1), unique_id(2)} & set(entries(hass, entry))
    finally:
        await teardown(hass, entry, stack)


async def test_other_gateways_never_ask(hass: HomeAssistant) -> None:
    cloud = RrcCloud(
        load_tree("captures/k40-cloud-2026-11-05.json"),
        forbidden=set(),
        missing_as_500=False,
    )
    entry, _clock, stack = await setup(hass, cloud, Gateway(GW, device_type="k40"))
    try:
        assert not [
            path for path in cloud.all_requested() if path.startswith("/system/auto")
        ]
    finally:
        await teardown(hass, entry, stack)
