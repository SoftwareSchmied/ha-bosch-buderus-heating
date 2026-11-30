"""X132 (#155): a second heating circuit shows its own target, and a bulk
answer never gives one circuit the reading of another.

(a) Two heating circuits behind the cloud (the K40 capture with a copy of
its circuit as hc2), both in the mode auto: each climate and each target
sensor shows the ``currentRoomSetpoint`` of its own circuit, also after the
value of one of them changes.
(b) A bulk answer whose item for a requested path carries the ID of another
path, or answers a path that was not asked, is discarded for that path: the
circuit keeps its own last reading and never takes the other one.

The answers go through the real parser of the bulk answer. Values are
synthetic.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.discovery_inventory import (
    resource_from_data,
    resource_to_data,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    InvalidPayload,
    ResourceOmitted,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
)
from tests.helpers.chaos_external import json_text, to_wire
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_x40_golden import k40_tree, managed_entry, source_of

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

HC1 = "/heatingCircuits/hc1"
HC2 = "/heatingCircuits/hc2"
SETPOINT = "/currentRoomSetpoint"
GATEWAY = Gateway("gateway-one", device_type="k40")


def two_circuits(first: float, second: float) -> dict[str, Resource]:
    """The K40 capture with its circuit copied as hc2; both in auto."""
    tree = k40_tree()
    for path, resource in list(tree.items()):
        if path.startswith(HC1):
            text = json.dumps(resource_to_data(resource)).replace(HC1, HC2)
            copied = resource_from_data(json.loads(text))
            tree[copied.path] = copied
    root = resource_to_data(tree["/heatingCircuits"])
    root["references"] = [*root["references"], {"path": HC2, "name": None}]
    tree["/heatingCircuits"] = resource_from_data(root)
    for circuit, value in ((HC1, first), (HC2, second)):
        mode = tree[circuit + "/operationMode"]
        tree[circuit + "/operationMode"] = replace(mode, value="auto")
        setpoint = tree[circuit + SETPOINT]
        tree[circuit + SETPOINT] = replace(setpoint, value=value)
    return tree


class WireCloud(RrcCloud):
    """Bulk answers as the cloud sends them, read by the real parser;
    ``payloads`` replaces the payload of a path, ``labels`` the path an
    item names."""

    def __init__(self, tree: dict[str, Resource]) -> None:
        super().__init__(tree, forbidden=set(), missing_as_500=False)
        self.payloads_by_path: dict[str, dict[str, Any]] = {}
        self.labels: dict[str, str] = {}

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        results = await super().get_resources_bulk(gateway_id, paths, **kwargs)
        items = []
        for result in results:
            status = result.status or 500
            item: dict[str, Any] = {
                "resourcePath": self.labels.get(result.path, result.path),
                "serverStatus": 200 if result.resource is not None else status,
                "gatewayResponse": {"status": status},
            }
            if result.resource is not None:
                item["gatewayResponse"]["payload"] = self.payloads_by_path.get(
                    result.path, to_wire(result.resource)
                )
            items.append(item)
        body = json.loads(
            json_text([{"gatewayId": gateway_id, "resourcePaths": items}])
        )
        return parse_batch_response(
            body, gateway_id=gateway_id, requested_paths=tuple(paths)
        )


def _entity(hass: HomeAssistant, entry_id: str, domain: str, suffix: str) -> str:
    registry = er.async_get(hass)
    (entity_id,) = [
        item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry_id)
        if item.domain == domain and item.unique_id.endswith(suffix)
    ]
    return entity_id


def _targets(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    shown: dict[str, Any] = {}
    for circuit in ("hc1", "hc2"):
        climate = hass.states.get(
            _entity(hass, entry_id, "climate", f":heatingCircuits:{circuit}:climate")
        )
        assert climate is not None
        shown[circuit] = climate.attributes.get("temperature")
        sensor = hass.states.get(
            _entity(
                hass,
                entry_id,
                "sensor",
                f":heatingCircuits:{circuit}:currentRoomSetpoint",
            )
        )
        assert sensor is not None
        shown[circuit + "_sensor"] = sensor.state
    return shown


async def _cycle(hass: HomeAssistant, entry, clock: Clock) -> None:
    clock.now += 3600
    await source_of(entry).async_refresh()
    await hass.async_block_till_done()


async def test_the_second_circuit_shows_its_own_target_in_auto(
    hass: HomeAssistant,
) -> None:
    cloud = WireCloud(two_circuits(16.0, 22.0))
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        assert _targets(hass, entry.entry_id) == {
            "hc1": 16.0,
            "hc1_sensor": "16.0",
            "hc2": 22.0,
            "hc2_sensor": "22.0",
        }
        for circuit, value in ((HC2, 19.0), (HC1, 17.5)):
            setpoint = cloud.tree[circuit + SETPOINT]
            cloud.tree[circuit + SETPOINT] = replace(setpoint, value=value)
            await _cycle(hass, entry, clock)
        assert _targets(hass, entry.entry_id) == {
            "hc1": 17.5,
            "hc1_sensor": "17.5",
            "hc2": 19.0,
            "hc2_sensor": "19.0",
        }
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize("fault", ["payload_id", "item_path"])
async def test_an_answer_for_another_path_never_reaches_the_second_circuit(
    hass: HomeAssistant, fault: str
) -> None:
    """The item for hc2 carries the ID of hc1 in its payload, or names hc1
    as its path: hc2 keeps its own last value and the next normal answer
    shows again."""
    cloud = WireCloud(two_circuits(16.0, 22.0))
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        before = _targets(hass, entry.entry_id)
        assert before["hc2"] == 22.0
        foreign = {**to_wire(cloud.tree[HC1 + SETPOINT]), "value": 16.0}
        if fault == "payload_id":
            cloud.payloads_by_path[HC2 + SETPOINT] = foreign
        else:
            # A path the request did not name.
            cloud.labels[HC2 + SETPOINT] = HC1 + "/notAsked"
        for _ in range(2):
            await _cycle(hass, entry, clock)
            shown = _targets(hass, entry.entry_id)
            assert shown["hc2"] != 16.0 and shown["hc2_sensor"] != "16.0"
            assert shown["hc2"] in (22.0, None)
            assert shown["hc1"] == 16.0
        cloud.payloads_by_path.clear()
        cloud.labels.clear()
        setpoint = cloud.tree[HC2 + SETPOINT]
        cloud.tree[HC2 + SETPOINT] = replace(setpoint, value=21.0)
        await _cycle(hass, entry, clock)
        assert _targets(hass, entry.entry_id)["hc2"] == 21.0
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _item(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": payload},
    }


def _setpoint(path: str, value: float) -> dict[str, Any]:
    return {"id": path, "type": "floatValue", "value": value, "unitOfMeasure": "C"}


def test_the_parser_discards_an_item_with_the_id_of_another_path() -> None:
    first, second = HC1 + SETPOINT, HC2 + SETPOINT
    answer = [
        {
            "gatewayId": "gateway-one",
            "resourcePaths": [
                _item(first, _setpoint(first, 16.0)),
                _item(second, _setpoint(first, 16.0)),
            ],
        }
    ]
    results = parse_batch_response(
        answer, gateway_id="gateway-one", requested_paths=(first, second)
    )
    assert [item.path for item in results] == [first, second]
    assert results[0].resource is not None and results[0].resource.value == 16.0
    assert results[1].resource is None
    assert isinstance(results[1].error, InvalidPayload)


def test_the_parser_never_takes_an_item_of_a_path_not_asked() -> None:
    first, second = HC1 + SETPOINT, HC2 + SETPOINT
    answer = [
        {
            "gatewayId": "gateway-one",
            "resourcePaths": [_item(first, _setpoint(first, 16.0))],
        }
    ]
    (result,) = parse_batch_response(
        answer, gateway_id="gateway-one", requested_paths=(second,)
    )
    assert result.path == second
    assert result.resource is None
    assert isinstance(result.error, ResourceOmitted)
