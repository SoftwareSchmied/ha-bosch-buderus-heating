"""P01.9: a room controller the cloud reports as not supported.

HTTP 400 on ``/gateway/productType`` while other paths of the gateway answer
raises a repair notice. The cycles are real: a coordinator discovers and
refreshes against a fake cloud.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import refresh_outage
from custom_components.bosch_buderus_heating.access_precondition import (
    access_diagnostics,
    forget_entry_access,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    ResourceError,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.repair_scope import repair_id
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.room_controller_support import (
    ISSUE_PREFIX,
    discovery_answer,
    product_type_answer,
)
from custom_components.bosch_buderus_heating.rrc import PRODUCT_TYPE_PATH
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.rrc_cloud import RrcCloud, load_tree, with_containers
from tests.test_coordinator import _resource, _snapshot, _success

ZONES = "/zones/list"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@contextmanager
def clock():
    current = Clock()
    with (
        patch.object(coordinator_module, "monotonic", current),
        patch.object(refresh_outage, "monotonic", current),
    ):
        yield current


def _coordinator(
    hass: HomeAssistant, client: object, device_type: str = "rrc2"
) -> BoschBuderusDataUpdateCoordinator:
    client.metrics = RequestMetrics()  # type: ignore[attr-defined]
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type=device_type), entry
    )


def _issue(hass: HomeAssistant, coordinator: BoschBuderusDataUpdateCoordinator):
    return ir.async_get(hass).async_get_issue(
        DOMAIN,
        repair_id(
            ISSUE_PREFIX,
            coordinator.config_entry,
            coordinator.connection_id or "",
            coordinator.gateway.gateway_id,
        ),
    )


async def test_a_400_on_the_product_type_in_discovery_raises_the_notice(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    cloud = RrcCloud(with_containers(load_tree("rrc/zone_climate.json")))
    cloud.down[PRODUCT_TYPE_PATH] = 400
    coordinator = _coordinator(hass, cloud)
    caplog.set_level(logging.WARNING)
    with clock():
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert ZONES in coordinator.resources
    issue = _issue(hass, coordinator)
    assert issue is not None
    assert issue.translation_key == "room_controller_not_supported"
    assert issue.is_fixable is False
    assert "reports the device as not supported" in caplog.text
    report = access_diagnostics(hass, coordinator.config_entry.entry_id, 0.0)
    assert report[0]["product_type_status"] == 400
    # A reload ends the notice.
    forget_entry_access(hass, coordinator.config_entry.entry_id)
    assert _issue(hass, coordinator) is None
    await coordinator.async_shutdown()


async def test_an_answered_product_type_raises_nothing(hass: HomeAssistant) -> None:
    cloud = RrcCloud(with_containers(load_tree("rrc/zone_climate.json")))
    coordinator = _coordinator(hass, cloud)
    with clock():
        await coordinator.async_refresh()
    assert PRODUCT_TYPE_PATH in coordinator.resources
    assert _issue(hass, coordinator) is None
    assert access_diagnostics(hass, coordinator.config_entry.entry_id, 0.0) == []
    await coordinator.async_shutdown()


def _cycle_client(answers):
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        answers(gateway, path) for path in paths
    )
    # No single read answers either.
    client.get_resource.side_effect = ResourceError("/", 500)
    return client


def _prepared(hass, client, device_type="rrc2"):
    coordinator = _coordinator(hass, client, device_type)
    paths = (PRODUCT_TYPE_PATH, ZONES)
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    if device_type != "rrc2":
        coordinator.resources = {
            PRODUCT_TYPE_PATH: _resource(PRODUCT_TYPE_PATH, 1.0),
            "/system/a": _resource("/system/a", 1.0),
        }
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: tuple(coordinator.resources)}
    return coordinator


def _bad_request(gateway: str, path: str) -> BatchItemResult:
    return BatchItemResult(
        gateway, path, 400, error=ResourceError(path, 400), server_status=400
    )


async def test_a_400_in_a_later_cycle_beside_data_raises_it_and_data_end_it(
    hass: HomeAssistant,
) -> None:
    client = _cycle_client(
        lambda gateway, path: (
            _bad_request(gateway, path)
            if path == PRODUCT_TYPE_PATH
            else _success(path, 2.0)
        )
    )
    coordinator = _prepared(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert _issue(hass, coordinator) is not None
        # The product type answers again: the notice goes.
        client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
            _success(path, 3.0) for path in paths
        )
        now.now += 600
        await coordinator.async_refresh()
    assert _issue(hass, coordinator) is None
    report = access_diagnostics(hass, coordinator.config_entry.entry_id, 0.0)
    assert "product_type_status" not in report[0]
    await coordinator.async_shutdown()


async def test_a_400_without_any_other_answer_keeps_the_original_error(
    hass: HomeAssistant,
) -> None:
    client = _cycle_client(
        lambda gateway, path: (
            _bad_request(gateway, path)
            if path == PRODUCT_TYPE_PATH
            else BatchItemResult(gateway, path, 500, server_status=500)
        )
    )
    coordinator = _prepared(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert _issue(hass, coordinator) is None
    await coordinator.async_shutdown()


async def test_another_gateway_with_a_400_on_the_product_type_gets_none(
    hass: HomeAssistant,
) -> None:
    client = _cycle_client(
        lambda gateway, path: (
            _bad_request(gateway, path)
            if path == PRODUCT_TYPE_PATH
            else _success(path, 2.0)
        )
    )
    coordinator = _prepared(hass, client, device_type="K40")
    with clock():
        await coordinator.async_refresh()
    assert _issue(hass, coordinator) is None
    await coordinator.async_shutdown()


def test_the_answers_are_read_from_results_and_reports() -> None:
    assert product_type_answer(()) == (None, False)
    assert product_type_answer((_success(ZONES, 1.0),)) == (None, True)
    assert product_type_answer(
        (_bad_request("g", PRODUCT_TYPE_PATH), _success(ZONES, 1.0))
    ) == (400, True)

    class Report:
        def __init__(self, bulk, fallback=None, discovered=False):
            self.bulk_result = bulk
            self.fallback_result = fallback
            self.discovered = discovered

    assert discovery_answer({}, True) == (None, True)
    assert discovery_answer({PRODUCT_TYPE_PATH: Report("http_400")}, True) == (
        400,
        True,
    )
    # The single read after the bulk item decides.
    assert discovery_answer(
        {PRODUCT_TYPE_PATH: Report("http_500", "http_400")}, False
    ) == (400, False)
    assert discovery_answer(
        {PRODUCT_TYPE_PATH: Report("success", discovered=True)}, True
    ) == (200, True)
    assert discovery_answer({PRODUCT_TYPE_PATH: Report("timeout")}, True) == (
        None,
        True,
    )
