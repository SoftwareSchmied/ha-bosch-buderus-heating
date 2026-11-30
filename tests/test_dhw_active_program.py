"""P06.7: the active hot water program A or B (iCom; K30/K40 only where listed).

An iCom gateway reads ``/dhwCircuits/dhwN/activeSwitchProgram`` of each hot
water circuit once, also where the circuit does not list it; a 404 means
there is none and it is not asked again before the next search. Other
gateways read it only where it is listed. The selection is disabled by
default; its programs have no names.
"""

from __future__ import annotations

import copy
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating import switch_program_sensor
from custom_components.bosch_buderus_heating.discovery import (
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.discovery_containers import (
    known_child_suffixes,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
)
from custom_components.bosch_buderus_heating.switch_program_select import (
    SwitchProgramSelect,
    descriptions,
)
from custom_components.bosch_buderus_heating.switch_program_selection import (
    ACTIVE_SWITCH_PROGRAM_POLICY,
    is_active_program_path,
    name_path,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests import test_dynamic_controls
from tests.switch_program_helpers import DHW, PAYLOADS, resource
from tests.test_dynamic_controls import setup_selects

DHW_ACTIVE = "/dhwCircuits/dhw1/activeSwitchProgram"
DHW_B = "/dhwCircuits/dhw1/switchPrograms/B"


def active_item(**change):
    return {
        "id": DHW_ACTIVE,
        "type": "stringValue",
        "value": "A",
        "writeable": 1,
        "allowedValues": ["A", "B"],
    } | change


def program_b():
    item = copy.deepcopy(PAYLOADS[DHW])
    item["id"] = DHW_B
    return item


def readings(**change):
    items = {path: resource(copy.deepcopy(item)) for path, item in PAYLOADS.items()}
    items[DHW_B] = resource(program_b())
    items[DHW_ACTIVE] = resource(active_item(**change))
    return items


# Selection -------------------------------------------------------------------


def test_a_hot_water_selection_is_offered_enabled_by_default():
    assert is_active_program_path(DHW_ACTIVE)
    assert name_path(DHW_ACTIVE, "A") is None
    found = {item.resource_path: item for item in descriptions(readings())}
    assert found[DHW_ACTIVE].key == "dhwCircuits:dhw1:activeSwitchProgram"
    # X67: enabled by default like the selection of a heating circuit.
    assert found[DHW_ACTIVE].entity_registry_enabled_default is True
    # The heating circuit's selection stays enabled.
    assert found[
        "/heatingCircuits/hc1/activeSwitchProgram"
    ].entity_registry_enabled_default
    assert assess_control(readings()[DHW_ACTIVE]).policy is ACTIVE_SWITCH_PROGRAM_POLICY


@pytest.mark.parametrize("change", [{"allowedValues": ["A"]}, {"writeable": 0}])
def test_one_program_or_no_permission_gives_no_selection(change):
    found = {item.resource_path for item in descriptions(readings(**change))}
    assert DHW_ACTIVE not in found


def test_the_programs_of_a_circuit_running_another_value_are_not_active():
    attributes = switch_program_sensor.attributes(
        resource(copy.deepcopy(PAYLOADS[DHW])),
        readings(),
        False,
        0,
        0,
        active=resource(
            active_item(value="HP_OPTIMIZED", allowedValues=["A", "HP_OPTIMIZED"])
        ),
    )
    assert attributes is not None and attributes["active"] is False


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


async def test_the_selection_switches_the_hot_water_program_once(hass, environment):
    from tests.switch_program_helpers import Gateway as ProgramGateway

    coordinator, client, _ = environment
    gateway = ProgramGateway(
        coordinator, client, **{DHW_ACTIVE: active_item(), DHW_B: program_b()}
    )
    added: list[object] = []
    await setup_selects(hass, environment[2], added.extend)
    (entity,) = [
        item
        for item in added
        if isinstance(item, SwitchProgramSelect)
        and item.entity_description.resource_path == DHW_ACTIVE
    ]
    assert entity.entity_description.entity_registry_enabled_default is True
    # No names are read below a hot water circuit.
    assert entity.extra_resource_paths == (DHW, DHW_B)
    assert entity.options == ["a", "b"] and entity.current_option == "a"
    assert entity.extra_state_attributes == {"program_names": {}, "program_name": None}
    await entity.async_select_option("b")
    assert gateway.value_puts == [(DHW_ACTIVE, "B")]
    assert gateway.raw_puts == []
    assert entity.current_option == "b"


async def test_the_dialog_marks_the_hot_water_program_that_is_not_active(
    hass, environment
):
    from tests.test_switch_program_flow import make_flow, open_program

    flow, _ = make_flow(
        hass, environment, **{DHW_ACTIVE: active_item(value="B"), DHW_B: program_b()}
    )
    week, _ = await open_program(flow, DHW)
    assert week["step_id"] == "switch_program_week_dhw_inactive"
    assert week["last_step"] is False
    week, _ = await open_program(flow, DHW_B)
    assert week["step_id"] == "switch_program_week_dhw"


# Discovery -------------------------------------------------------------------


def _container(path: str, *children: str) -> Resource:
    return Resource(
        path, references=tuple(ResourceReference(child) for child in children)
    )


async def _discover(device_type, *, listed=False, answer=True, rediscovery=False):
    circuit = "/dhwCircuits/dhw1"
    children = ("/dhwCircuits/dhw1/operationMode",)
    if listed:
        children = (*children, DHW_ACTIVE)
    resources = {
        "/dhwCircuits": _container("/dhwCircuits", circuit),
        circuit: _container(circuit, *children),
        "/dhwCircuits/dhw1/operationMode": resource(
            {
                "id": "/dhwCircuits/dhw1/operationMode",
                "type": "stringValue",
                "value": "eco",
                "writeable": 1,
                "allowedValues": ["eco", "high"],
            }
        ),
    }
    if answer:
        resources[DHW_ACTIVE] = resource(active_item())
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths, **_: tuple(
        BatchItemResult(gateway, item, 200, resource=resources[item])
        if item in resources
        else BatchItemResult(gateway, item, 404)
        for item in paths
    )
    found = await async_discover_resources(
        client,
        "gateway",
        roots=("/dhwCircuits",),
        gateway=Gateway("gateway", device_type=device_type),
        rediscovery=rediscovery,
    )
    sent = [
        item
        for request in client.get_resources_bulk.await_args_list
        for item in request.args[1]
    ]
    return found, sent


async def test_an_icom_gateway_asks_for_the_active_program_once():
    found, sent = await _discover("icom")
    assert sent.count(DHW_ACTIVE) == 1
    assert DHW_ACTIVE in found
    # Read after every other path of the discovery.
    assert sent[-1] == DHW_ACTIVE


async def test_no_active_program_is_noted_and_not_asked_again():
    found, sent = await _discover("icom", answer=False)
    assert sent.count(DHW_ACTIVE) == 1
    assert DHW_ACTIVE not in found


async def test_a_listed_active_program_is_read_once():
    found, sent = await _discover("icom", listed=True)
    assert sent.count(DHW_ACTIVE) == 1
    assert DHW_ACTIVE in found


@pytest.mark.parametrize("device_type", ["MX400", None])
async def test_other_gateways_ask_only_where_it_is_listed(device_type):
    _found, sent = await _discover(device_type)
    assert DHW_ACTIVE not in sent
    found, sent = await _discover(device_type, listed=True)
    assert sent.count(DHW_ACTIVE) == 1 and DHW_ACTIVE in found


async def test_the_search_for_missing_parts_does_not_ask_again():
    _found, sent = await _discover("icom", rediscovery=True)
    assert DHW_ACTIVE not in sent


def test_the_hot_water_child_is_known_and_understood():
    assert "/activeSwitchProgram" in known_child_suffixes()["dhwCircuits"]
    assert capability_maturity(DHW_ACTIVE) is CapabilityMaturity.UNDERSTOOD


def test_the_sensor_is_disabled_like_the_heating_circuit_one():
    from custom_components.bosch_buderus_heating.sensor import (
        build_sensor_descriptions,
    )

    found = {
        description.resource_path: description
        for description in build_sensor_descriptions(readings())
        if description.resource_path.endswith("/activeSwitchProgram")
    }
    for path in (DHW_ACTIVE, "/heatingCircuits/hc1/activeSwitchProgram"):
        assert found[path].entity_registry_enabled_default is False
        assert found[path].translation_key is None
