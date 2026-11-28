"""Cloud answers read tolerantly: one bad part never voids the rest (X91, X60).

A malformed entry of a bulk answer, a type that is no text, a broken
reference or values of the wrong shape leave the other readings and the rest
of the reading as they are. Every value is synthetic; the cycles run through
the real coordinator with the real parser of the bulk answer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    InvalidBatchEnvelope,
    ResourceOmitted,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    parse_resource,
)
from tests.ha_test_helpers import MockConfigEntry

GATEWAY = "gateway"
ROOM = "/heatingCircuits/hc1/roomtemperature"
SUPPLY = "/heatSources/actualSupplyTemperature"


def payload(path: str, value: object = 21.5, **fields: object) -> dict[str, object]:
    return {
        "id": path,
        "type": "floatValue",
        "value": value,
        "unitOfMeasure": "C",
        **fields,
    }


def item(path: str, body: object) -> dict[str, object]:
    return {
        "resourcePath": path,
        "serverStatus": 200,
        "gatewayResponse": {"status": 200, "payload": body},
    }


def envelope(*items: object, gateway: object = GATEWAY) -> dict[str, object]:
    return {"gatewayId": gateway, "resourcePaths": list(items)}


def test_an_entry_that_is_no_object_leaves_the_requested_gateway() -> None:
    answer = [None, "garbage", envelope(item(ROOM, payload(ROOM)))]
    (result,) = parse_batch_response(answer, gateway_id=GATEWAY, requested_paths=[ROOM])
    assert result.resource is not None
    assert result.resource.value == 21.5


def test_only_entries_that_are_no_object_name_no_gateway() -> None:
    with pytest.raises(InvalidBatchEnvelope):
        parse_batch_response([None, 5], gateway_id=GATEWAY, requested_paths=[ROOM])


def test_an_item_that_is_no_object_omits_only_its_own_path() -> None:
    answer = [envelope(item(ROOM, payload(ROOM)), None, "x", 7)]
    results = parse_batch_response(
        answer, gateway_id=GATEWAY, requested_paths=[ROOM, SUPPLY]
    )
    by_path = {result.path: result for result in results}
    assert by_path[ROOM].resource is not None
    assert isinstance(by_path[SUPPLY].error, ResourceOmitted)


def test_a_type_that_is_no_text_is_not_reported_and_the_value_stays() -> None:
    resource = parse_resource(payload(ROOM, type=5), path=ROOM)
    assert resource.value == 21.5
    assert resource.metadata.resource_type is None
    assert "type" in resource.metadata.metadata_issues


def test_a_broken_reference_drops_only_itself() -> None:
    body = {
        "id": "/system",
        "type": "refEnum",
        "references": [
            {"id": "/system/a/../b"},
            {"id": "/system/brand"},
            "/system/bus",
        ],
    }
    resource = parse_resource(body, path="/system")
    assert [reference.path for reference in resource.references] == [
        "/system/brand",
        "/system/bus",
    ]
    assert "references" in resource.metadata.metadata_issues


def test_references_that_are_no_list_name_nothing() -> None:
    resource = parse_resource(payload(ROOM, references="/system"), path=ROOM)
    assert resource.references == ()
    assert resource.value == 21.5
    assert "references" in resource.metadata.metadata_issues


@pytest.mark.parametrize("values", ["text", 5, True])
def test_values_of_another_shape_are_not_reported(values) -> None:
    resource = parse_resource(payload(ROOM, values=values), path=ROOM)
    assert resource.values == ()
    assert not resource.has_values
    assert resource.value == 21.5
    assert "values" in resource.metadata.metadata_issues


def test_well_formed_values_keep_their_shapes() -> None:
    listed = parse_resource(payload(ROOM, values=[1, 2]), path=ROOM)
    single = parse_resource(payload(ROOM, values={"a": 1}), path=ROOM)
    assert listed.values == (1, 2)
    assert single.values == ({"a": 1},)
    assert not listed.metadata.metadata_issues
    assert not single.metadata.metadata_issues


def reading(path: str, value: float) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )


def coordinator_answering(hass, answer, *readings: Resource):
    """The real coordinator; its client parses ``answer`` like the cloud's."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": [GATEWAY]}
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway(GATEWAY, device_type="k40"), entry
    )
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in readings}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    coordinator.last_update_success = True

    async def bulk(gateway, paths):
        return parse_batch_response(
            answer["body"], gateway_id=gateway, requested_paths=list(paths)
        )

    client.get_resources_bulk.side_effect = bulk
    client.get_resource.side_effect = AssertionError("no single read expected")
    return coordinator, client


async def test_a_cycle_reads_the_good_items_beside_a_broken_one(hass) -> None:
    answer = {"body": [None, envelope(item(ROOM, payload(ROOM, 22.0)), None)]}
    coordinator, client = coordinator_answering(
        hass, answer, reading(ROOM, 21.0), reading(SUPPLY, 40.0)
    )
    client.get_resource.side_effect = None
    client.get_resource.return_value = reading(SUPPLY, 41.0)
    coordinator._rebuild_poll_groups()
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data[ROOM].resource.value == 22.0
    # The path the broken item would have answered keeps its last good value.
    assert coordinator.data[SUPPLY].resource.value in (40.0, 41.0)
    await coordinator.async_shutdown()


# --- X91: the null rule for booleans and answers without a type ---------


def flag(path: str, value: object, resource_type: str | None = "booleanValue"):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=resource_type),
    )


@pytest.mark.parametrize("resource_type", ["booleanValue", None])
async def test_a_null_boolean_or_untyped_answer_keeps_the_last_value(
    hass, resource_type
) -> None:
    """Real cycle: HTTP 200 with a null value is no new reading."""
    path = "/heatSources/hs1/defrostActive"
    known = flag(path, True, resource_type)
    body = {"id": path, "value": None}
    if resource_type is not None:
        body["type"] = resource_type
    answer = {"body": [envelope(item(path, body))]}
    coordinator, _client = coordinator_answering(hass, answer, known)
    coordinator._rebuild_poll_groups()
    await coordinator.async_refresh()
    assert coordinator.data[path].resource.value is True
    assert coordinator.data[path].resource.has_value
    await coordinator.async_shutdown()


def test_the_null_rule_keeps_its_limits() -> None:
    from custom_components.bosch_buderus_heating.null_reading import (
        is_null_reading,
    )

    path = "/heatSources/hs1/defrostActive"
    assert is_null_reading(flag(path, None))
    assert is_null_reading(flag(path, None, None))
    assert not is_null_reading(flag(path, False))
    assert not is_null_reading(flag(path, None, "refEnum"))
