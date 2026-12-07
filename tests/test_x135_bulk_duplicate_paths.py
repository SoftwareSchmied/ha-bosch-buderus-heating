"""X135: a bulk answer that names a requested path twice.

Two items of one path with different content: neither is taken, the path
gets the result of a left-out reading (a single read may recover it, the
last good value stays within its validity limit). Two items with the same
content are one answer. Before, the last item won.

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

from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceOmitted,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
)
from tests.helpers.chaos_external import json_text, to_wire
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_x40_golden import managed_entry, source_of
from tests.test_x132_second_circuit import (
    GATEWAY,
    HC1,
    HC2,
    SETPOINT,
    _targets,
    two_circuits,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

FIRST = HC1 + SETPOINT
SECOND = HC2 + SETPOINT


def _item(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": payload},
    }


def _setpoint(path: str, value: Any) -> dict[str, Any]:
    return {"id": path, "type": "floatValue", "value": value, "unitOfMeasure": "C"}


def _parse(*items: dict[str, Any], paths: tuple[str, ...] = (FIRST, SECOND)):
    answer = [{"gatewayId": "gateway-one", "resourcePaths": list(items)}]
    return parse_batch_response(answer, gateway_id="gateway-one", requested_paths=paths)


@pytest.mark.parametrize("order", ["genuine_first", "genuine_last"])
def test_a_path_answered_twice_differently_is_taken_from_neither_item(
    order: str,
) -> None:
    genuine = _item(SECOND, _setpoint(SECOND, 22.0))
    other = _item(SECOND, _setpoint(SECOND, 16.0))
    pair = (genuine, other) if order == "genuine_first" else (other, genuine)
    first, second = _parse(_item(FIRST, _setpoint(FIRST, 16.0)), *pair)
    assert first.resource is not None and first.resource.value == 16.0
    assert second.path == SECOND
    assert second.resource is None and not second.ok
    assert isinstance(second.error, ResourceOmitted)
    assert "twice" in str(second.error)
    # As a left-out reading: a single read may recover it.
    assert second.fallback_reason == "malformed"


def test_a_contradiction_stays_with_a_third_item_equal_to_the_first() -> None:
    genuine = _item(SECOND, _setpoint(SECOND, 22.0))
    (result,) = _parse(
        genuine,
        _item(SECOND, _setpoint(SECOND, 16.0)),
        genuine,
        paths=(SECOND,),
    )
    assert result.resource is None
    assert isinstance(result.error, ResourceOmitted)


@pytest.mark.parametrize(
    ("change", "contradicting"),
    [
        ({"serverStatus": 500}, True),
        ({"gatewayResponse": {"status": 404}}, True),
        (
            {"gatewayResponse": {"status": 200, "payload": _setpoint(SECOND, True)}},
            True,
        ),
        ({"gatewayResponse": {"status": 200, "payload": _setpoint(SECOND, 1)}}, False),
        ({"extra": None}, True),
        ({"resourcePath": "/resource" + SECOND}, False),
    ],
)
def test_only_different_content_counts_as_a_contradiction(
    change: dict[str, Any], contradicting: bool
) -> None:
    """``1`` and ``1.0`` are one value, ``true`` and ``1`` are not; the
    spelling of the path does not count."""
    one = _item(SECOND, _setpoint(SECOND, 1.0))
    (result,) = _parse(one, {**one, **change}, paths=(SECOND,))
    if contradicting:
        assert result.resource is None
        assert isinstance(result.error, ResourceOmitted)
    else:
        assert result.ok
        assert result.resource is not None and result.resource.value == 1.0


def test_identical_items_of_one_path_are_one_answer() -> None:
    first, second = _parse(
        _item(SECOND, _setpoint(SECOND, 22.0)),
        _item(FIRST, _setpoint(FIRST, 16.0)),
        _item(SECOND, _setpoint(SECOND, 22.0)),
    )
    assert first.resource is not None and first.resource.value == 16.0
    assert second.resource is not None and second.resource.value == 22.0


def test_a_contradiction_of_a_path_not_asked_changes_nothing() -> None:
    (result,) = _parse(
        _item(FIRST, _setpoint(FIRST, 16.0)),
        _item(SECOND, _setpoint(SECOND, 22.0)),
        _item(SECOND, _setpoint(SECOND, 16.0)),
        paths=(FIRST,),
    )
    assert result.ok and result.resource is not None
    assert result.resource.value == 16.0


class DuplicateCloud(RrcCloud):
    """Bulk answers as the cloud sends them, read by the real parser;
    ``second_items`` adds a second item for a path after its own."""

    def __init__(self, tree) -> None:
        super().__init__(tree, forbidden=set(), missing_as_500=False)
        self.second_items: dict[str, dict[str, Any]] = {}

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        results = await super().get_resources_bulk(gateway_id, paths, **kwargs)
        items = []
        for result in results:
            status = result.status or 500
            item: dict[str, Any] = {
                "resourcePath": result.path,
                "serverStatus": 200 if result.resource is not None else status,
                "gatewayResponse": {"status": status},
            }
            if result.resource is not None:
                item["gatewayResponse"]["payload"] = to_wire(result.resource)
            items.append(item)
            if result.path in self.second_items:
                items.append(_item(result.path, self.second_items[result.path]))
        body = json.loads(
            json_text([{"gatewayId": gateway_id, "resourcePaths": items}])
        )
        return parse_batch_response(
            body, gateway_id=gateway_id, requested_paths=tuple(paths)
        )


async def _cycle(hass: HomeAssistant, entry, clock: Clock) -> None:
    clock.now += 3600
    await source_of(entry).async_refresh()
    await hass.async_block_till_done()


async def test_a_contradicting_second_item_never_reaches_the_circuit(
    hass: HomeAssistant,
) -> None:
    """A second item for the setpoint of hc2 with another value, after the
    genuine one: hc2 keeps its own value (before, the second item won); an
    identical second item is read as usual."""
    cloud = DuplicateCloud(two_circuits(16.0, 22.0))
    clock = Clock()
    entry = managed_entry(hass, GATEWAY)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, GATEWAY))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        assert _targets(hass, entry.entry_id)["hc2"] == 22.0
        cloud.second_items[SECOND] = {**to_wire(cloud.tree[SECOND]), "value": 16.0}
        for _ in range(2):
            await _cycle(hass, entry, clock)
            shown = _targets(hass, entry.entry_id)
            assert shown["hc2"] != 16.0 and shown["hc2_sensor"] != "16.0"
            assert shown["hc2"] in (22.0, None)
            assert shown["hc1"] == 16.0
        setpoint = cloud.tree[SECOND]
        cloud.tree[SECOND] = replace(setpoint, value=21.0)
        cloud.second_items[SECOND] = to_wire(cloud.tree[SECOND])
        await _cycle(hass, entry, clock)
        shown = _targets(hass, entry.entry_id)
        assert shown["hc2"] == 21.0 and shown["hc2_sensor"] == "21.0"
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
