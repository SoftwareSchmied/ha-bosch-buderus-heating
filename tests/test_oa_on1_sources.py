"""OA-ON-1: the source of the Open Web API without the app's extras.

An O, OL or A entry of the mode harness (tests/helpers/mode_harness.py) with
the real client of the Open Web API against the simulator of OA-T0, every
timer on one test clock: no network, no real wait. The source of the Open
Web API stays dark until OA-ON; these tests switch it on for the test only
(as tests/test_open_web_api_recovery.py), in real cycles.

- The firmware update list is a function of the app account: a view whose
  cloud account lacks it (the Open Web API) gets no tracker, no entity and
  no control; the app keeps them (asked by capability, not by the kind).
- The search for fault sources after a discovery asks only paths the active
  access offers in a bulk query; the app asks every candidate as before.
- After a cloud change from the Open Web API back to the app, the parts the
  app expects to find again are only those it described itself: the paths
  only the Open Web API described are no missing parts of the app.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.cloud_signals import SIGNALS_PATH
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    ORIGIN_OPEN_WEB_API,
)
from custom_components.bosch_buderus_heating.firmware_updates import (
    existing_tracker,
    firmware_list_offered,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiCoordinator,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiResourceClient,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import PathNotOffered
from tests.helpers.mode_harness import GATEWAY_ID, ModeHarness, mode_harness
from tests.test_icom_local_plant import started
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures("socket_enabled")

INTEGRATION = "custom_components.bosch_buderus_heating"
STEP = 60.0
# The first complete discovery, the new start of the source with its plan
# and the first read of the firmware update list (10 min and up to 3 min
# more) lie within this time of the start.
SETTLE = 3600.0
FIRMWARE_WARNING = "The firmware update list could not be read"
FAULT_WARNING = "Optional PointT fault-resource discovery failed"
MISSING_WARNING = "previously known PointT resources are missing"
NOTIFICATIONS = "/notifications"
# A fault source the Open Web API offers that the test plant has not.
DEVICE_ERRORS = "/devices/device1/errors"
FIRMWARE_IDS = (
    (Platform.UPDATE, f"{GATEWAY_ID}:firmware_update"),
    (Platform.SWITCH, f"{GATEWAY_ID}:firmware_auto_update"),
    (Platform.BUTTON, f"{GATEWAY_ID}:gateway_update_start"),
)


def coordinators(harness: ModeHarness) -> list[BoschBuderusDataUpdateCoordinator]:
    """The plant coordinators of the running sources of the entry."""
    assert harness.entry is not None
    connections = harness.entry.runtime_data.connections
    found = []
    for key in connections.snapshot.bindings:
        coordinator = getattr(connections.source_driver(key), "coordinator", None)
        if isinstance(coordinator, BoschBuderusDataUpdateCoordinator):
            found.append(coordinator)
    return found


def warnings(caplog: pytest.LogCaptureFixture, first: int = 0) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records[first:]
        if record.name.startswith(INTEGRATION) and record.levelno >= logging.WARNING
    ]


def views(harness: ModeHarness) -> list[BoschBuderusDataUpdateCoordinator]:
    """The coordinators of the running sources and the plant views of the
    entry (L: the view from the local readings)."""
    assert harness.entry is not None
    shown = harness.entry.runtime_data.connections.target_views().values()
    kind = BoschBuderusDataUpdateCoordinator
    return [*coordinators(harness), *(view for view in shown if isinstance(view, kind))]


async def run_for(harness: ModeHarness, seconds: float) -> None:
    await harness.advance(seconds, step=STEP)


@pytest.mark.parametrize("mode", ["O", "OL", "A", "L", "AL"])
async def test_oa_on_1_s01_the_firmware_list_only_where_the_account_carries_it(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mode: str,
) -> None:
    """OA-ON-1-S01 (RV-W5 W-2, firmware update list): with the source of the
    Open Web API on, an O or OL entry runs past the first read of the
    firmware update list. The view of the Open Web API lacks the function
    of the app account: its coordinator has no tracker (nothing asked its
    client for the list, no warning "could not be read"), and none of the
    update entity, the switch and the button of the firmware exists. An A or
    AL entry keeps the tracker of its app coordinator and reads the list as
    before; under L the view from the local readings carries the list too
    and, read-only, builds no update platform, as before (703cd3a6)."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await run_for(harness, SETTLE)
        running = views(harness)
        assert running, "no coordinator runs"
        registry = er.async_get(hass)
        firmware = [
            unique_id
            for platform, unique_id in FIRMWARE_IDS
            if registry.async_get_entity_id(platform, DOMAIN, unique_id) is not None
        ]
        tracked = []
        for coordinator in running:
            tracker = existing_tracker(coordinator)
            if "O" in mode:
                assert isinstance(coordinator, OpenWebApiCoordinator)
                assert not firmware_list_offered(coordinator)
                assert tracker is None, tracker.diagnostics()
                continue
            assert not isinstance(coordinator, OpenWebApiCoordinator)
            assert firmware_list_offered(coordinator)
            if coordinator.read_only_view:
                assert tracker is None, tracker.diagnostics()
                continue
            assert tracker is not None
            assert tracker.attempts >= 1, tracker.diagnostics()
            tracked.append(coordinator)
        assert bool(tracked) == ("A" in mode), (mode, running)
        if "O" in mode:
            assert firmware == [], firmware
        assert not [text for text in warnings(caplog) if FIRMWARE_WARNING in text]


async def test_oa_on_1_s02_the_fault_sources_are_asked_only_where_offered(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-ON-1-S02 (fault-resource discovery): the discovery of an O entry
    with the source on looks for the fault sources of the plant, among them
    paths outside the positive list of the Open Web API. Only the offered
    ones go to a bulk query: none of the others is asked or refused before
    sending (PathNotOffered), and no warning "fault-resource discovery
    failed". The offered ones are still asked: /notifications is read, and
    the error list of a radio device the discovery has not read (added to
    the candidates of the plant) goes to the query of the fault sources."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    asked: list[tuple[str, ...]] = []
    refused: list[str] = []
    probed: list[str] = []
    bulk = OpenWebApiResourceClient.get_resources_bulk
    candidates_of = coordinator_module.fault_resource_candidates

    def with_device(resources: Any, **kwargs: Any) -> tuple[str, ...]:
        return (*candidates_of(resources, **kwargs), DEVICE_ERRORS)

    async def counted(client: Any, gateway_id: str, paths: Any, **kwargs: Any) -> Any:
        asked.append(tuple(paths))
        if sys._getframe(1).f_code.co_name == "_async_discover_data_once":
            probed.extend(paths)
        try:
            return await bulk(client, gateway_id, paths, **kwargs)
        except PathNotOffered:
            refused.extend(paths)
            raise

    monkeypatch.setattr(OpenWebApiResourceClient, "get_resources_bulk", counted)
    monkeypatch.setattr(coordinator_module, "fault_resource_candidates", with_device)
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await run_for(harness, SETTLE)
        (coordinator,) = coordinators(harness)
        assert isinstance(coordinator, OpenWebApiCoordinator)
        offered = coordinator.offered_path
        assert offered is not None
        assert offered(NOTIFICATIONS) and NOTIFICATIONS in coordinator.resources
        assert offered(DEVICE_ERRORS)
        candidates = with_device(
            coordinator.resources, device_type=coordinator.gateway.device_type
        )
        # The plant has fault sources the Open Web API does not offer.
        unoffered = [path for path in candidates if not offered(path)]
        assert unoffered, candidates
    asked_candidates = {path for paths in asked for path in paths if path in candidates}
    assert not asked_candidates & set(unoffered), sorted(asked_candidates)
    assert NOTIFICATIONS in asked_candidates, sorted(asked_candidates)
    assert DEVICE_ERRORS in probed, probed
    assert not set(probed) & set(unoffered), probed
    assert not set(refused) & set(candidates), refused
    assert not [text for text in warnings(caplog) if FAULT_WARNING in text]


async def test_oa_on_1_s03_back_to_the_app_expects_only_the_apps_parts(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-ON-1-S03 (OA-T-20, O -> A; T10, T11, T14, T19 of the matrix): an O
    entry with the source on stores the descriptions of the Open Web API,
    among them paths the app never gave (origin open_web_api: the
    recordings, /system/basicInfo, readings of the heat pump). After the
    cloud change to the app and an hour, the app expects only its own
    descriptions: none of those paths is missing or searched again, no
    search series starts, no warning "previously known PointT resources are
    missing"; the Open Web API itself still expects every description (its
    view keeps the offered ones)."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await run_for(harness, 300)
        (web,) = coordinators(harness)
        assert isinstance(web, OpenWebApiCoordinator)
        inventory = web.inventory
        assert inventory is not None
        stored = inventory.resources(GATEWAY_ID)
        only_web = {
            path
            for path in stored
            if inventory.origin(GATEWAY_ID, path) == ORIGIN_OPEN_WEB_API
        }
        # The cause: descriptions only the Open Web API wrote.
        assert only_web, sorted(stored)
        assert set(inventory.expected(GATEWAY_ID, ORIGIN_OPEN_WEB_API)) == set(stored)
        first = len(caplog.records)
        await harness.run_step("cloud_change_to_app")
        await run_for(harness, SETTLE)
        assert harness.current_mode() == "A"
        (app,) = coordinators(harness)
        assert not isinstance(app, OpenWebApiCoordinator)
        assert app.inventory is inventory
        # The app did not find them; they stay described by the Open Web API.
        left = {
            path
            for path in only_web
            if inventory.origin(GATEWAY_ID, path) == ORIGIN_OPEN_WEB_API
        }
        assert left, "the app found every path of the Open Web API"
        assert not left & set(inventory.expected(GATEWAY_ID, None))
        recovery = app.discovery_recovery
        assert not left & set(recovery.missing), sorted(left & set(recovery.missing))
        assert not left & recovery.known
        assert recovery.missing == {}, recovery.diagnostics(0.0)
        assert recovery.state in ("none", "complete"), recovery.state
        assert not [text for text in warnings(caplog, first) if MISSING_WARNING in text]


@pytest.mark.parametrize("mode", ["O", "A"])
async def test_oa_on_1_s04_the_signals_only_where_the_access_offers_them(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-ON-1-S04 (signal list, X143): the gateway of the test plant is a
    K40, whose signals the app lists below /signals. An O entry with the
    source on runs past the first read of the list: /signals is outside the
    positive list of the Open Web API, so its coordinator reads no signals,
    no bulk query names a path below /signals and the series counts no
    attempt. An A entry reads the list as before."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    asked: list[str] = []
    bulk = OpenWebApiResourceClient.get_resources_bulk

    async def counted(client: Any, gateway_id: str, paths: Any, **kwargs: Any) -> Any:
        asked.extend(paths)
        return await bulk(client, gateway_id, paths, **kwargs)

    monkeypatch.setattr(OpenWebApiResourceClient, "get_resources_bulk", counted)
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await run_for(harness, SETTLE)
        (coordinator,) = coordinators(harness)
        # A K40: the signals apply to its gateway as such.
        assert BoschBuderusDataUpdateCoordinator.cloud_signals_apply(coordinator)
        attempts = coordinator.cloud_signals.diagnostics(0.0)["attempts"]
        if mode == "O":
            assert isinstance(coordinator, OpenWebApiCoordinator)
            assert not coordinator.cloud_signals_apply()
            assert attempts == 0, coordinator.cloud_signals.diagnostics(0.0)
        else:
            assert not isinstance(coordinator, OpenWebApiCoordinator)
            assert coordinator.cloud_signals_apply()
            assert isinstance(attempts, int) and attempts >= 1
    assert not [path for path in asked if path.startswith(SIGNALS_PATH)], asked


@pytest.mark.usefixtures("enable_custom_integrations", "fast")
async def test_oa_on_1_s05_a_system_without_a_cloud_account_keeps_the_firmware_list(
    hass: HomeAssistant, gateway: Any
) -> None:
    """OA-ON-1-S05 (firmware update list, a view without a cloud account):
    an iCom system read in full from its gateway (P16b, the view of the
    gateway tree, no cloud account at all) does not lack the function of
    the app account; its coordinator keeps its tracker as before
    (703cd3a6), only a view whose cloud account lacks the list loses it."""
    entry, view = await started(hass, gateway)
    assert view.reads_gateway_tree and view.without_cloud
    assert firmware_list_offered(view)
    assert existing_tracker(view) is not None
    await hass.config_entries.async_unload(entry.entry_id)
