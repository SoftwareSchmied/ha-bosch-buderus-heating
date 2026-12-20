"""The repair notice of #111: silent mode settings the gateway no longer offers.

After an update the gateway of discussion #111 (K40RF, firmware 16.00.01)
answered 404 for the power reduction, start and stop time of the silent mode
(the section itself 403, its on/off setting still there). The three numbers
stayed in the registry as no longer provided, and the inventory of the
discovery no longer expected the settings, so no "Controls missing" notice
came. These tests run the same state through Home Assistant on a K40 entry,
with the cloud alone and with the local access next to it. The answers are
simulated.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_x40_golden import (
    GATEWAY_ID,
    k40_tree,
    local_readings,
    managed_entry,
    source_of,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

SECTION = "/system/silentMode"
SETTINGS = ("powerReduction", "startTime", "stopTime")
PATHS = tuple(f"{SECTION}/{key}" for key in SETTINGS)
# The shape of the K40 gateways with firmware 16.00.01 (#138, #150).
ITEMS: tuple[dict[str, Any], ...] = (
    {
        "id": f"{SECTION}/enabled",
        "type": "stringValue",
        "value": "off",
        "allowedValues": ["off", "auto", "on"],
        "writeable": 1,
        "recordable": 0,
        "used": "true",
    },
    {
        "id": f"{SECTION}/powerReduction",
        "type": "integerValue",
        "value": 40,
        "unitOfMeasure": "%",
        "minValue": 30,
        "maxValue": 60,
        "writeable": 1,
        "recordable": 0,
        "used": "true",
    },
    *(
        {
            "id": f"{SECTION}/{key}",
            "type": "integerValue",
            "value": value,
            "unitOfMeasure": "mins",
            "minValue": 0,
            "maxValue": 1380,
            "stepSize": 60,
            "writeable": 1,
            "recordable": 0,
            "used": "true",
        }
        for key, value in (("startTime", 1320), ("stopTime", 360))
    ),
)


def _tree() -> dict[str, Resource]:
    tree = k40_tree()
    for item in ITEMS:
        tree[item["id"]] = parse_resource(item)
    return tree


def _notices(hass: HomeAssistant) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, _issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
        and (issue.translation_key or "").startswith("missing_controls")
    ]


@contextmanager
def _plant(
    cloud: RrcCloud, clock: Clock, gateway: Gateway, local: bool
) -> Iterator[None]:
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        if local:
            stack.enter_context(local_readings())
        yield


@pytest.mark.parametrize("local", [False, True], ids=["cloud", "cloud_and_local"])
async def test_silent_mode_settings_no_longer_offered_are_named(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
    local: bool,
) -> None:
    cloud = RrcCloud(_tree(), forbidden={SECTION}, missing_as_500=False)
    clock = Clock()
    gateway = Gateway(GATEWAY_ID, device_type="k40")
    entry = managed_entry(hass, gateway)
    with _plant(cloud, clock, gateway, local):
        try:
            await _check(hass, freezer, cloud, clock, entry)
        finally:
            # Unloaded within the simulated cloud, also after a failure.
            if entry.state is ConfigEntryState.LOADED:
                assert await hass.config_entries.async_unload(entry.entry_id)
                await hass.async_block_till_done()
    # RV095B2 N3: the simulated local access runs without noise of its own.
    assert "Reading the recordings failed" not in caplog.text


async def _start(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for_sources(hass, entry, 1)
    await hass.async_block_till_done()


async def _check(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    cloud: RrcCloud,
    clock: Clock,
    entry: MockConfigEntry,
) -> None:
    registry = er.async_get(hass)
    await _start(hass, entry)
    numbers = {
        key: registry.async_get_entity_id(
            "number", DOMAIN, f"{GATEWAY_ID}:system:silentMode:{key}:control"
        )
        for key in SETTINGS
    }
    mode = registry.async_get_entity_id(
        "select", DOMAIN, f"{GATEWAY_ID}:system:silentMode:enabled:control"
    )
    assert mode is not None
    assert all(numbers.values())
    # The state of #111: the inventory no longer expects the settings (an
    # ended search, the age limit), the registry keeps the numbers.
    source_of(entry).inventory.forget(GATEWAY_ID, PATHS)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    for path in PATHS:
        del cloud.tree[path]
    clock.now += 600
    await _start(hass, entry)
    coordinator = source_of(entry)
    report = coordinator.discovery_diagnostics.paths
    assert {path: report[path].bulk_result for path in PATHS} == dict.fromkeys(
        PATHS, "http_404"
    )
    assert coordinator.discovery_recovery.missing_since() == {}
    for entity_id in numbers.values():
        state = hass.states.get(entity_id)
        assert state is None or state.attributes.get("restored")

    async def cycle(seconds: int) -> None:
        clock.now += seconds
        freezer.tick(timedelta(seconds=seconds))
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    await cycle(0)
    await cycle(3540)
    assert _notices(hass) == []
    await cycle(60)
    notices = _notices(hass)
    assert len(notices) == 1
    placeholders = notices[0].translation_placeholders or {}
    assert placeholders["count"] == "3"
    named = placeholders["entities"]
    assert all(f"({entity_id})" in named for entity_id in numbers.values())
    # The on/off setting is still offered and is not named.
    assert mode not in named

    # Offered again: the next search brings the numbers back under the same
    # entity IDs, and the notice goes.
    for item in ITEMS[1:]:
        cloud.tree[item["id"]] = parse_resource(item)
    assert coordinator.request_rescan() == "planned"
    await cycle(60)
    await cycle(60)
    assert _notices(hass) == []
    for key, entity_id in numbers.items():
        assert (
            registry.async_get_entity_id(
                "number", DOMAIN, f"{GATEWAY_ID}:system:silentMode:{key}:control"
            )
            == entity_id
        )
        state = hass.states.get(entity_id)
        assert state is not None
        assert not state.attributes.get("restored")
