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


# --- X91: energy, power and pressure units in any letter case -------------


@pytest.mark.parametrize(
    ("reported", "canonical"),
    [
        ("kwh", "kWh"),
        ("KWH", "kWh"),
        ("kWh ", "kWh"),
        ("WH", "Wh"),
        ("kw", "kW"),
        ("KW", "kW"),
        ("watt", "W"),
        ("Bar", "bar"),
        ("MBAR", "mbar"),
        ("kpa", "kPa"),
        ("°c", "°C"),
    ],
)
def test_units_differing_in_letter_case_are_the_same_unit(reported, canonical):
    from custom_components.bosch_buderus_heating.unit_contracts import (
        canonical_unit,
    )

    assert canonical_unit(reported) == canonical


@pytest.mark.parametrize("unit", ["mW", "MW", "MWh", "mWh", "Mbit", "kg"])
def test_a_scale_that_changes_with_the_letter_case_stays_unknown(unit):
    from custom_components.bosch_buderus_heating.unit_contracts import (
        ENERGY_UNITS,
        POWER_UNITS,
        PRESSURE_UNITS,
        canonical_unit,
    )

    assert unit not in POWER_UNITS
    assert unit not in ENERGY_UNITS
    assert unit not in PRESSURE_UNITS
    assert canonical_unit(unit) == unit


@pytest.mark.parametrize("unit", ["kwh", "KWH", " kWh"])
def test_an_energy_counter_in_another_letter_case_is_read(unit) -> None:
    from custom_components.bosch_buderus_heating.energy_contracts import (
        assess_energy,
    )

    counter = Resource(
        "/heatSources/emon/totalConsumption",
        value={"compressor": 120.5, "eheater": 3.0},
        has_value=True,
        metadata=ResourceMetadata(resource_type="emonValue", unit=unit),
    )
    assessment = assess_energy(counter)
    assert assessment.reason is None
    assert assessment.scale == 1.0


@pytest.mark.parametrize(
    ("path", "unit", "shown"),
    [
        ("/heatSources/systemPressure", "Bar", "bar"),
        ("/heatSources/hs1/actualPower", "kw", "kW"),
        ("/heatSources/hs1/actualPower", "W ", "W"),
    ],
)
def test_a_sensor_shows_power_and_pressure_in_another_letter_case(
    path, unit, shown
) -> None:
    from custom_components.bosch_buderus_heating.sensor import _measurement_attributes

    resource = Resource(
        path,
        value=1.5,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )
    native, device_class, _state_class, _scale = _measurement_attributes(resource, None)
    assert native == shown
    assert device_class in ("pressure", "power")


def test_an_icom_pressure_in_another_letter_case_keeps_its_range() -> None:
    from custom_components.bosch_buderus_heating.reading_placeholders import (
        outside_icom_range,
    )

    path = "/heatSources/systemPressure"
    assert outside_icom_range(path, "Bar", 25.0)
    assert not outside_icom_range(path, "BAR", 1.8)


# --- X91: one unreadable entry of the state list -------------------------


@pytest.mark.parametrize(
    "state",
    [
        [{"open": -3276.8}, "x"],
        [{"open": -3276.8}, {"short": "abc"}],
        [{"open": -3276.8}, {"short": True}],
        [None, {"open": -3276.8}],
    ],
)
def test_one_unreadable_state_entry_leaves_the_other_markers(state) -> None:
    resource = parse_resource(payload(ROOM, state=state), path=ROOM)
    assert resource.metadata.numeric_error_states_valid
    assert resource.metadata.numeric_error_values == (-3276.8,)


def test_a_marker_given_as_text_still_marks_its_value() -> None:
    resource = parse_resource(
        payload(ROOM, state=[{"open": "-3276.8"}, {"short": "3276.7 "}]), path=ROOM
    )
    assert resource.metadata.numeric_error_values == (-3276.8, 3276.7)


@pytest.mark.parametrize("state", ["open", {"open": -3276.8}])
def test_a_state_that_is_no_list_makes_the_markers_unknown(state) -> None:
    resource = parse_resource(payload(ROOM, state=state), path=ROOM)
    assert not resource.metadata.numeric_error_states_valid


# --- P01-F4: a long state list keeps its first 256 entries ---------------


@pytest.mark.parametrize("length", [33, 256, 257, 1000])
def test_a_long_state_list_keeps_its_markers(length) -> None:
    """More than 32 entries no longer void the markers; of a list beyond the
    bound the first 256 entries count."""
    from custom_components.bosch_buderus_heating.pointt.parsers import (
        MAX_STATE_ENTRIES,
    )

    assert MAX_STATE_ENTRIES == 256
    state = [{"open": -3276.8}, *([{}] * (length - 2)), {"short": 3276.7}]
    resource = parse_resource(payload(ROOM, state=state), path=ROOM)
    assert resource.metadata.numeric_error_states_valid
    expected = (-3276.8, 3276.7) if length <= 256 else (-3276.8,)
    assert resource.metadata.numeric_error_values == expected


@pytest.mark.parametrize("length", [33, 256, 300])
def test_a_long_state_list_keeps_its_off_and_low_flow_values(length) -> None:
    filler = [{}] * (length - 2)
    setpoint = parse_resource(
        payload(ROOM, state=[{"off": 0}, *filler, {"off": 1.5}]), path=ROOM
    )
    assert setpoint.metadata.off_values == ((0, 1.5) if length <= 256 else (0,))
    flow_path = "/dhwCircuits/dhw1/waterFlow"
    flow = parse_resource(
        {
            "id": flow_path,
            "type": "floatValue",
            "value": 5.0,
            "unitOfMeasure": "l/min",
            "state": [{"lowflow": 65535}, *filler, {"lowflow": 9999}],
        },
        path=flow_path,
    )
    assert flow.metadata.below_range_values == (
        (9999, 65535) if length <= 256 else (65535,)
    )


async def test_a_reading_with_a_long_state_list_stays_a_reading(hass) -> None:
    """Real cycle: a room temperature whose state list has 300 entries is
    shown; its first marker still counts."""
    from custom_components.bosch_buderus_heating.entity_resources import (
        temperature,
    )

    state = [{"open": -3276.8}, *([{}] * 299)]
    answer = {"body": [envelope(item(ROOM, payload(ROOM, 21.5, state=state)))]}
    coordinator, _client = coordinator_answering(hass, answer, reading(ROOM, 20.0))
    coordinator._rebuild_poll_groups()
    await coordinator.async_refresh()
    stored = coordinator.data[ROOM].resource
    assert stored.metadata.numeric_error_states_valid
    assert stored.metadata.numeric_error_values == (-3276.8,)
    assert temperature(stored) == 21.5
    await coordinator.async_shutdown()


async def test_a_climate_shows_its_room_temperature_beside_a_text_marker(
    hass,
) -> None:
    """Real cycle: the room temperature of the climate stays a reading."""
    from custom_components.bosch_buderus_heating.entity_resources import (
        temperature,
    )

    body = payload(ROOM, 21.5, state=[{"open": -3276.8}, "x"])
    answer = {"body": [envelope(item(ROOM, body))]}
    coordinator, _client = coordinator_answering(hass, answer, reading(ROOM, 20.0))
    coordinator._rebuild_poll_groups()
    await coordinator.async_refresh()
    stored = coordinator.data[ROOM].resource
    assert stored.value == 21.5
    assert temperature(stored) == 21.5
    await coordinator.async_shutdown()


# --- X60: a number no reading can have voids only itself -----------------


def _bulk_text(room_value: str, supply_value: str, extra: str = "") -> bytes:
    def entry(path: str, value: str) -> str:
        return (
            '{"resourcePath": "' + path + '", "serverStatus": 200, '
            '"gatewayResponse": {"status": 200, "payload": {"id": "' + path + '", '
            '"type": "floatValue", "unitOfMeasure": "C", "value": '
            + value
            + extra
            + "}}}"
        )

    return (
        '[{"gatewayId": "'
        + GATEWAY
        + '", "resourcePaths": ['
        + entry(ROOM, room_value)
        + ", "
        + entry(SUPPLY, supply_value)
        + "]}]"
    ).encode()


def coordinator_on_wire(hass, body: bytes, *readings: Resource):
    """The real coordinator with the real PointT client and transport; every
    request gets ``body``."""
    from custom_components.bosch_buderus_heating.pointt import PointTClient
    from custom_components.bosch_buderus_heating.pointt.transport import RetryPolicy
    from tests.helpers.chaos_external import Answer, AnswerSession

    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": [GATEWAY]}
    )
    entry.add_to_hass(hass)
    session = AnswerSession(lambda _method, _path, _body: Answer(body=body))
    client = PointTClient(
        session,  # type: ignore[arg-type]
        "synthetic-access",
        retry_policy=RetryPolicy(attempts=1, base_delay=0.0, maximum_delay=0.0),
    )
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway(GATEWAY, device_type="k40"), entry
    )
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in readings}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    coordinator.last_update_success = True
    coordinator._rebuild_poll_groups()
    return coordinator


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1" + "0" * 400])
async def test_one_number_no_reading_can_have_leaves_the_other_readings(
    hass, number
) -> None:
    """Real cycle over the transport: before, the whole bulk answer was
    invalid and every reading of the batch went without a value."""
    coordinator = coordinator_on_wire(
        hass, _bulk_text(number, "41.0"), reading(ROOM, 21.0), reading(SUPPLY, 40.0)
    )
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data[SUPPLY].resource.value == 41.0
    assert coordinator.data[SUPPLY].available
    # The reading with the number keeps its last good value.
    assert coordinator.data[ROOM].resource.value == 21.0
    await coordinator.async_shutdown()


async def test_a_limit_no_reading_can_have_is_not_reported(hass) -> None:
    coordinator = coordinator_on_wire(
        hass,
        _bulk_text("22.0", "41.0", ', "minValue": NaN, "maxValue": 1e400'),
        reading(ROOM, 21.0),
        reading(SUPPLY, 40.0),
    )
    await coordinator.async_refresh()
    room = coordinator.data[ROOM].resource
    assert room.value == 22.0
    assert room.metadata.minimum is None
    assert room.metadata.maximum is None
    await coordinator.async_shutdown()
