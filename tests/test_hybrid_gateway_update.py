"""An XCU hybrid manager on a K30/K40 gateway with old firmware (P11.9).

The case ``plant_cases/issue_138_xcu_hybrid_old_firmware.json`` is the XCU
case of #138 with a constructed older gateway firmware (13.02.00). The plant
model runs in real coordinator cycles; the controls, the repair notice, the
write refusal and the diagnostics follow its last inputs. Every value is
synthetic.
"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import hybrid_controls as hybrid
from custom_components.bosch_buderus_heating.component_rows import ComponentRow
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.control import async_set_control
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.diagnostics import _control_diagnostics
from custom_components.bosch_buderus_heating.hybrid_gateway_update import (
    ISSUE_KEY,
    update_required,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.plant_detection import PlantInputs
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.writes import (
    WriteService,
    assess_control,
)
from tests.test_coordinator_outages import clock
from tests.test_hybrid_controls import plant as hybrid_plant
from tests.test_plant_detection import load_case
from tests.test_plant_inputs import NOW, _answers, _coordinator, _cycle, _start

OLD = "issue_138_xcu_hybrid_old_firmware"
NEW = "issue_138_xcu_hybrid"


def _inputs(
    rows=((16, 83),),
    *,
    gateway_class="mx300",
    platform=None,
    firmware="13.02.00",
) -> PlantInputs:
    return PlantInputs(
        gateway_class=gateway_class,
        gateway_firmware=firmware,
        components=tuple(ComponentRow(type_id, tok) for type_id, tok in rows),
        platform=platform,
    )


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        (_inputs(), True),
        (_inputs(gateway_class="k40rf"), True),
        (_inputs(gateway_class="K30RF", firmware="13.99.99"), True),
        (_inputs(firmware="14.00.00"), False),
        (_inputs(firmware="16.00.09"), False),
        (_inputs(firmware=None), None),
        # Type 248 at the hybrid place, or the XCU not the first row there.
        (_inputs(((248, 83),)), False),
        (_inputs(((248, 83), (16, 83))), False),
        (_inputs(((16, 72),)), False),
        (_inputs(()), False),
        # Room controllers and iCom are never locked.
        (_inputs(platform="rrc"), False),
        (_inputs(platform="icom"), False),
        (_inputs(gateway_class="somethingElse"), False),
        (_inputs(gateway_class=None), False),
        (None, False),
    ],
)
def test_when_an_update_is_required(inputs, expected):
    assert update_required(inputs) is expected


def _hybrid_coordinator(hass: HomeAssistant, case_name: str, *, firmware=True):
    case = copy.deepcopy(load_case(case_name))
    if not firmware:
        case["gateway"].pop("firmware")
    coordinator = _coordinator(hass, case)
    for resource in hybrid_plant().values():
        coordinator.resources[resource.path] = resource
        coordinator.data[resource.path] = ResourceSnapshot(resource, True, NOW)
    return coordinator


def _controls(coordinator) -> set[str]:
    context = coordinator.control_context()
    resources = {path: item.resource for path, item in coordinator.data.items()}
    return {
        item.resource_path
        for build in (build_number_descriptions, build_select_descriptions)
        for item in build(resources, context)
        if item.resource_path in hybrid.CONTROL_PATHS
    }


def _issue(hass: HomeAssistant):
    registry = ir.async_get(hass)
    return [
        issue
        for (domain, key), issue in registry.issues.items()
        if domain == DOMAIN and key.startswith(ISSUE_KEY)
    ]


async def test_an_old_gateway_firmware_locks_the_hybrid_controls(hass):
    coordinator = _hybrid_coordinator(hass, OLD)
    await _start(hass, coordinator)
    context = coordinator.control_context()
    assert context.hybrid_update_required is True
    assert _controls(coordinator) == set()
    # The readings stay.
    resources = {path: item.resource for path, item in coordinator.data.items()}
    sensors = {item.key for item in build_sensor_descriptions(resources)}
    assert "heatSources:hybrid:controlStrategy" in sensors
    # The repair notice comes with the next cycle.
    with clock() as now:
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
    (issue,) = _issue(hass)
    assert issue.translation_key == ISSUE_KEY
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_placeholders == {
        "firmware": "13.02.00",
        "minimum": "14.00.00",
    }
    # Diagnostics: true.
    report = _control_diagnostics(coordinator.data[hybrid.GAS_PATH].resource, context)
    assert report["hybrid"]["gateway_update_required"] is True
    await coordinator.async_shutdown()


async def test_an_existing_control_refuses_to_write(hass):
    coordinator = _hybrid_coordinator(hass, OLD)
    await _start(hass, coordinator)
    client = coordinator.client
    coordinator._write_service = WriteService(client)
    for path, value in (
        (hybrid.ELECTRICITY_PATH, 0.31),
        (hybrid.STRATEGY_PATH, "cost"),
    ):
        policy = assess_control(coordinator.data[path].resource).policy
        assert policy is not None
        with pytest.raises(hybrid.HybridGatewayUpdateRequired):
            await coordinator.async_write_control(path, value, policy)
        with pytest.raises(ServiceValidationError) as caught:
            await async_set_control(coordinator, path, value, policy)
        assert caught.value.translation_key == "hybrid_gateway_update_required"
    client.put_resource_value.assert_not_awaited()
    client.get_resources_bulk.assert_not_awaited()
    await coordinator.async_shutdown()


async def test_a_gateway_update_ends_the_notice_and_the_lock(hass):
    coordinator = _hybrid_coordinator(hass, OLD)
    await _start(hass, coordinator)
    with clock() as now:
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
        assert len(_issue(hass)) == 1
        # The gateway is updated: it reports 16.00.09 now.
        coordinator.gateway = replace(coordinator.gateway, firmware_version="16.00.09")
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
        await _cycle(coordinator, now)
    assert _issue(hass) == []
    assert coordinator.control_context().hybrid_update_required is False
    assert _controls(coordinator) == {
        hybrid.STRATEGY_PATH,
        *hybrid.PRICE_PATHS,
    }
    await coordinator.async_shutdown()


async def test_a_new_gateway_firmware_changes_nothing(hass):
    coordinator = _hybrid_coordinator(hass, NEW)
    await _start(hass, coordinator)
    assert coordinator.control_context().hybrid_update_required is False
    assert _controls(coordinator) == {hybrid.STRATEGY_PATH, *hybrid.PRICE_PATHS}
    with clock() as now:
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
    assert _issue(hass) == []
    await coordinator.async_shutdown()


async def test_an_unknown_gateway_firmware_locks_nothing(hass):
    coordinator = _hybrid_coordinator(hass, OLD, firmware=False)
    await _start(hass, coordinator)
    context = coordinator.control_context()
    assert context.hybrid_update_required is None
    assert _controls(coordinator) == {hybrid.STRATEGY_PATH, *hybrid.PRICE_PATHS}
    with clock() as now:
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
    assert _issue(hass) == []
    report = _control_diagnostics(coordinator.data[hybrid.GAS_PATH].resource, context)
    assert report["hybrid"]["gateway_update_required"] is None
    await coordinator.async_shutdown()


def test_the_hybrid_rule_alone():
    readings = hybrid_plant()
    for path in hybrid.CONTROL_PATHS:
        assert hybrid.offered(path, readings)
        assert not hybrid.offered(path, readings, update_required=True)
        # Unknown firmware: no lock.
        assert hybrid.offered(path, readings, update_required=None)
    assert hybrid.offered(
        "/heatSources/hybrid/bivalentSetpoint", {}, update_required=True
    )
    report = _control_diagnostics(readings[hybrid.GAS_PATH])
    assert "gateway_update_required" not in report["hybrid"]
    assert replace(readings[hybrid.GAS_PATH]).path == hybrid.GAS_PATH


async def test_unloading_the_entry_ends_the_notice(hass):
    """Disabling or removing the connection unloads the entry: the notice goes
    with it."""
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.bosch_buderus_heating import async_unload_entry
    from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry

    coordinator = _hybrid_coordinator(hass, OLD)
    await _start(hass, coordinator)
    with clock() as now:
        coordinator.client.get_resources_bulk.return_value = _answers(coordinator)
        await _cycle(coordinator, now)
    assert len(_issue(hass)) == 1
    entry = coordinator.config_entry
    entry.runtime_data = MagicMock(spec=ManagedEntry)
    entry.runtime_data.unload = AsyncMock(return_value=True)
    assert await async_unload_entry(hass, entry)
    assert _issue(hass) == []
    await coordinator.async_shutdown()
