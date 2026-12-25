from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.pointt import (
    InvalidBatchEnvelope,
    InvalidPayload,
    ResourceError,
    ResourceNotFound,
    ResourcePasswordChanged,
)
from custom_components.bosch_buderus_heating.pointt.bulk import (
    chunk_resource_paths,
    normalize_resource_path,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    parse_gateway,
    parse_gateway_list,
    parse_gateways,
    parse_part_number,
    parse_resource,
    resource_error,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("heating/status", "/heating/status"), (" /resource/heat/temp ", "/heat/temp")],
)
def test_normalize_resource_path(raw: str, expected: str) -> None:
    assert normalize_resource_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["/", pytest.param("../secret", id="../private"), "/a/../b", "/a?x=1", "https://x"],
)
def test_normalize_resource_path_rejects_unsafe_values(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize_resource_path(raw)


def test_chunk_resource_paths_obeys_limit() -> None:
    chunks = tuple(chunk_resource_paths(f"/r/{index}" for index in range(31)))
    assert tuple(map(len, chunks)) == (30, 1)
    with pytest.raises(ValueError):
        tuple(chunk_resource_paths(["/r"], size=31))


@given(
    st.integers(min_value=1, max_value=30), st.lists(st.text(min_size=1), max_size=80)
)
def test_chunk_size_never_exceeds_requested_bound(size: int, parts: list[str]) -> None:
    safe = [
        f"/resource/{index}/v{part.replace('/', '_')}"
        for index, part in enumerate(parts)
    ]
    safe = [path.replace("?", "_").replace("#", "_").replace(":", "_") for path in safe]
    chunks = tuple(chunk_resource_paths(safe, size=size))
    assert all(1 <= len(chunk) <= size for chunk in chunks)


@pytest.mark.parametrize("reference", ["../broken", {"id": "../broken"}])
def test_invalid_cloud_reference_names_nothing_to_read(reference):
    """X91: the broken reference is dropped (noted); an invalid ID of the
    reading itself stays a protocol error."""
    resource = parse_resource({"references": [reference]}, path="/heatingCircuits")
    assert resource.references == ()
    assert resource.metadata.metadata_issues == ("references",)
    with pytest.raises(InvalidPayload, match="resource path"):
        parse_resource({"id": "../broken"})


def test_invalid_bulk_paths_and_references_do_not_discard_healthy_items():
    payload = [
        {
            "gatewayId": "gateway",
            "resourcePaths": [
                {"resourcePath": "../broken", "serverStatus": 200},
                {
                    "resourcePath": "/heatingCircuits",
                    "serverStatus": 200,
                    "gatewayResponse": {
                        "status": 200,
                        "payload": {"references": ["../broken"]},
                    },
                },
                {
                    "resourcePath": "/system/healthStatus",
                    "serverStatus": 200,
                    "gatewayResponse": {"status": 200, "payload": {"value": "ok"}},
                },
            ],
        }
    ]
    results = parse_batch_response(
        payload,
        gateway_id="gateway",
        requested_paths=("/heatingCircuits", "/system/healthStatus", "/notifications"),
    )
    # X91: the broken reference is dropped; the container itself is read.
    assert results[0].resource is not None
    assert results[0].resource.references == ()
    assert results[1].resource.value == "ok"
    assert results[2].fallback_reason == "malformed"


def test_gateway_variants_and_part_number() -> None:
    gateway = parse_gateway(
        {"gatewayId": "gw-1", "deviceType": "heatpump", "unknown": "ignored"}
    )
    assert gateway.gateway_id == "gw-1"
    assert (
        parse_gateways({"gateways": [{"id": "one"}, {"gateway_id": "two"}]})[
            1
        ].gateway_id
        == "two"
    )
    assert parse_gateways({"id": "one"}) == (parse_gateway({"id": "one"}),)
    assert parse_part_number({"partnumber": "873820"}) == "873820"


def test_gateway_accepts_observed_device_id() -> None:
    gateway = parse_gateway({"deviceId": "pointt-gateway", "deviceType": "MX300"})

    assert gateway.gateway_id == "pointt-gateway"
    assert gateway.device_type == "MX300"


def test_resource_parser_preserves_supported_json_values() -> None:
    resource = parse_resource(
        {
            "id": "/heat/temp",
            "value": {"current": 21.5},
            "values": [1, "auto", {"nested": True}],
            "type": "floatValue",
            "unitOfMeasure": "C",
            "allowedValues": ["auto", 1],
            "minValue": 5,
            "maxValue": 30.5,
            "writeable": 1,
            "references": ["/heat/mode", {"id": "/heat/target", "name": "Target"}],
            "futureField": {"ignored": True},
        }
    )
    assert resource.path == "/heat/temp"
    assert resource.value == {"current": 21.5}
    assert resource.has_value
    assert resource.metadata.unit == "C"
    assert resource.metadata.writable
    assert resource.references[1].name == "Target"


def test_resource_parser_normalizes_structured_values_object() -> None:
    resource = parse_resource(
        {
            "id": "/heatSources/systemPressureRange",
            "type": "systemPressureValues",
            "unitOfMeasure": "bar",
            "values": {
                "highSystemPressure": 2.5,
                "lowPressureThreshold": 0.6,
            },
        }
    )

    assert resource.values == (
        {"highSystemPressure": 2.5, "lowPressureThreshold": 0.6},
    )


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"id": "/x", "value": object()},
    ],
)
def test_resource_parser_rejects_malformed_known_fields(payload: object) -> None:
    with pytest.raises(InvalidPayload):
        parse_resource(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"id": ""},
        {"id": "/x", "value": [object()]},
        {"id": "/x", "value": float("inf")},
    ],
)
def test_resource_parser_rejects_additional_invalid_shapes(payload: object) -> None:
    with pytest.raises(InvalidPayload):
        parse_resource(payload)


@pytest.mark.parametrize(
    ("field", "raw", "issue"),
    [
        ("minValue", "5", "minValue"),
        ("minValue", True, "minValue"),
        ("minValue", float("inf"), "minValue"),
        ("maxValue", {"value": 5}, "maxValue"),
        ("unitOfMeasure", 3, "unitOfMeasure"),
        ("writeable", "true", "writeable"),
        ("writeable", "yes", "writeable"),
        ("writeable", 2, "writeable"),
        ("allowedValues", {}, "allowedValues"),
        ("allowedValues", ["on", {"mode": "x"}, [1]], "allowedValues"),
    ],
)
def test_metadata_of_the_wrong_type_is_not_reported(
    field: str, raw: object, issue: str
) -> None:
    """Strictness A4: the resource and its value stay; the faulty field
    counts as not reported and is named for the diagnostics."""
    resource = parse_resource(
        {
            "id": "/x",
            "type": "floatValue",
            "value": 21.5,
            "minValue": 5,
            "maxValue": 30,
            "unitOfMeasure": "C",
            "writeable": 1,
            field: raw,
        }
    )
    metadata = resource.metadata
    assert resource.value == 21.5
    assert metadata.metadata_issues == (issue,)
    expected = {
        "minValue": ("minimum", None),
        "maxValue": ("maximum", None),
        "unitOfMeasure": ("unit", None),
        # Never writable without a valid flag: nothing is written.
        "writeable": ("writable", False),
    }
    if field in expected:
        name, value = expected[field]
        assert getattr(metadata, name) is value
    if field == "allowedValues":
        assert metadata.allowed_values == (("on",) if isinstance(raw, list) else ())
        assert not metadata.allowed_values_missing


def test_correct_metadata_reports_no_issue() -> None:
    metadata = parse_resource(
        {
            "id": "/x",
            "type": "floatValue",
            "value": 1,
            "minValue": 0,
            "maxValue": 2,
            "unitOfMeasure": "C",
            "writeable": True,
            "allowedValues": ["a"],
        }
    ).metadata
    assert metadata.metadata_issues == ()
    assert (metadata.minimum, metadata.maximum, metadata.unit) == (0, 2, "C")
    assert metadata.writable is True


def test_references_without_a_path_are_skipped() -> None:
    resource = parse_resource(
        {
            "id": "/x",
            "references": [3, {}, {"id": ""}, {"id": "/x/a", "name": 5}, "/x/b"],
        }
    )
    assert [(item.path, item.name) for item in resource.references] == [
        ("/x/a", None),
        ("/x/b", None),
    ]


@pytest.mark.parametrize("field", ["used", "available"])
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        ("true", True),
        ("false", False),
        ("True", True),
        ("FALSE", False),
        (" true", True),
    ],
)
def test_resource_parser_reads_boolean_and_observed_string_flags(
    field: str, raw: object, expected: bool
) -> None:
    # The TC100.2 RRC controller sends used as the JSON strings "true"/"false".
    metadata = parse_resource({"id": "/x", field: raw}).metadata
    assert getattr(metadata, field) is expected
    assert metadata.availability_flags_valid


@pytest.mark.parametrize("field", ["used", "available"])
@pytest.mark.parametrize("raw", [1, 0, "yes", "1", "", None, [], {}])
def test_resource_parser_keeps_other_flag_forms_malformed(
    field: str, raw: object
) -> None:
    metadata = parse_resource({"id": "/x", field: raw}).metadata
    assert getattr(metadata, field) is None
    assert not metadata.availability_flags_valid


def test_resource_parser_accepts_missing_availability_flags() -> None:
    metadata = parse_resource({"id": "/x"}).metadata
    assert metadata.used is None and metadata.available is None
    assert metadata.availability_flags_valid


def test_bulk_response_keeps_partial_success_in_request_order() -> None:
    payload = [
        {
            "gatewayId": "gw",
            "resourcePaths": [
                {
                    "resourcePath": "/missing",
                    "serverStatus": 404,
                    "gatewayResponse": {"status": 404},
                },
                {
                    "resourcePath": "/ok",
                    "serverStatus": "200",
                    "gatewayResponse": {"status": 200, "payload": {"value": 42}},
                },
                {
                    "resourcePath": "/bad",
                    "serverStatus": 200,
                    "gatewayResponse": {"status": 200, "payload": []},
                },
            ],
        }
    ]
    results = parse_batch_response(
        payload,
        gateway_id="gw",
        requested_paths=["/ok", "/missing", "/omitted", "/bad"],
    )

    assert [item.path for item in results] == ["/ok", "/missing", "/omitted", "/bad"]
    assert results[0].ok and results[0].resource is not None
    assert results[0].resource.value == 42
    assert isinstance(results[1].error, ResourceNotFound)
    assert isinstance(results[2].error, InvalidPayload)
    assert isinstance(results[3].error, InvalidPayload)


def test_bulk_response_accepts_observed_k30_reference_envelope() -> None:
    payload = [
        {
            "gatewayId": "k30-gateway",
            "resourcePaths": [
                {
                    "resourcePath": "/system",
                    "serverStatus": 200,
                    "gatewayResponse": {
                        "status": 200,
                        "payload": {
                            "id": "/system",
                            "type": "refEnum",
                            "references": [
                                {
                                    "id": "/system/brand",
                                    "uri": "http://k30/system/brand",
                                }
                            ],
                        },
                    },
                }
            ],
        }
    ]

    result = parse_batch_response(
        payload, gateway_id="k30-gateway", requested_paths=["/system"]
    )[0]

    assert result.ok
    assert result.resource is not None
    assert result.resource.metadata.resource_type == "refEnum"
    assert tuple(reference.path for reference in result.resource.references) == (
        "/system/brand",
    )


@pytest.mark.parametrize(
    "payload", [[], {}, [{"gatewayId": "other", "resourcePaths": []}]]
)
def test_bulk_response_rejects_invalid_envelopes(payload: object) -> None:
    with pytest.raises((InvalidBatchEnvelope, InvalidPayload)):
        parse_batch_response(payload, gateway_id="gw", requested_paths=["/x"])


def test_bulk_response_maps_server_and_gateway_failures() -> None:
    payload = [
        {
            "resourcePaths": [
                {"resourcePath": "/server", "serverStatus": True},
                {"resourcePath": "/missing-response", "serverStatus": 200},
                {
                    "resourcePath": "/gateway",
                    "serverStatus": 200,
                    "gatewayResponse": {"status": 406},
                },
                {"ignored": "without path"},
            ]
        }
    ]
    results = parse_batch_response(
        payload,
        gateway_id="gw",
        requested_paths=["/server", "/missing-response", "/gateway"],
    )
    assert all(not result.ok for result in results)
    assert results[0].status is None
    assert results[0].server_status is None
    assert results[0].gateway_status is None
    assert isinstance(results[1].error, InvalidPayload)
    assert results[1].server_status == 200
    assert results[1].gateway_status is None
    assert results[2].server_status == 200
    assert results[2].gateway_status == 406


@pytest.mark.parametrize("status", [403, 406, 409])
def test_resource_error_maps_known_and_generic_statuses(status: int) -> None:
    error = resource_error("/path", status)
    assert error.status == status
    assert error.path == "/path"


def test_a_423_bulk_item_is_a_changed_passcode() -> None:
    """P01.8: HTTP 423 (locked) per item, in the bulk answer as well."""
    results = parse_batch_response(
        [
            {
                "gatewayId": "gw",
                "resourcePaths": [
                    {"resourcePath": "/system", "serverStatus": 423},
                    {
                        "resourcePath": "/gateway",
                        "serverStatus": 200,
                        "gatewayResponse": {"status": 423},
                    },
                ],
            }
        ],
        gateway_id="gw",
        requested_paths=("/system", "/gateway"),
    )
    for result in results:
        assert isinstance(result.error, ResourcePasswordChanged)
        assert isinstance(result.error, ResourceError)
        assert result.status == 423
    assert isinstance(resource_error("/path", 423), ResourcePasswordChanged)


@pytest.mark.parametrize(
    "response_id", ["/heatingCircuits/hc2/operationMode", "../broken", None, 7]
)
def test_resource_rejects_supplied_id_that_cannot_confirm_requested_path(response_id):
    with pytest.raises(InvalidPayload):
        parse_resource(
            {"id": response_id, "value": "auto"},
            path="/heatingCircuits/hc1/operationMode",
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"value": "auto"},
        {"id": "/resource/heatingCircuits/hc1/operationMode", "value": "auto"},
    ],
)
def test_resource_accepts_missing_id_or_equivalent_normalized_id(payload):
    resource = parse_resource(payload, path="/heatingCircuits/hc1/operationMode")
    assert resource.path == "/heatingCircuits/hc1/operationMode"


def test_bulk_mismatched_inner_id_is_local_to_its_requested_path():
    from custom_components.bosch_buderus_heating.pointt.parsers import (
        parse_batch_response,
    )

    one = "/heatingCircuits/hc1/operationMode"
    two = "/heatingCircuits/hc2/operationMode"
    payload = [
        {
            "gatewayId": "synthetic",
            "resourcePaths": [
                {
                    "resourcePath": path,
                    "serverStatus": 200,
                    "gatewayResponse": {
                        "status": 200,
                        "payload": {"id": two, "value": "auto"},
                    },
                }
                for path in (one, two)
            ],
        }
    ]
    result = parse_batch_response(
        payload, gateway_id="synthetic", requested_paths=[one, two]
    )
    assert not result[0].ok and isinstance(result[0].error, InvalidPayload)
    assert result[1].ok and result[1].resource.path == two


# --- C20/AUTH-7: one unexpected gateway entry does not void the list ---


def test_unreadable_gateway_entries_are_skipped_and_counted() -> None:
    payload = [
        {"deviceId": "gw-1", "deviceType": "heatpump"},
        {"deviceType": "new-device-without-id"},
        {"deviceId": 12345},
        "not-an-object",
        {"deviceId": "gw-2", "firmwareVersion": 15, "model": ["x"]},
    ]
    gateways, skipped = parse_gateway_list(payload)
    assert [gateway.gateway_id for gateway in gateways] == ["gw-1", "gw-2"]
    assert skipped == 3
    # Unexpected types of descriptive fields are treated as absent.
    assert gateways[1].firmware_version is None and gateways[1].model is None
    assert gateways[0].device_type == "heatpump"
    assert parse_gateways(payload) == gateways
    assert parse_gateways({"gateways": payload}) == gateways


def test_single_gateway_tolerates_unexpected_descriptive_fields() -> None:
    gateway = parse_gateway({"id": "gw", "deviceType": 7, "firmware_version": 1.5})
    assert gateway.gateway_id == "gw"
    assert gateway.device_type is None and gateway.firmware_version is None
    with pytest.raises(InvalidPayload):
        parse_gateway({"deviceType": "no-id"})


@pytest.mark.parametrize(
    "payload", [[{"model": "x"}], {"gateways": [{"id": 3}]}, "text", {"gateways": 3}]
)
def test_gateway_list_without_any_readable_entry_is_invalid(payload) -> None:
    with pytest.raises(InvalidPayload):
        parse_gateway_list(payload)


def test_empty_gateway_list_is_a_valid_answer() -> None:
    assert parse_gateway_list([]) == ((), 0)


@pytest.mark.parametrize(
    ("server", "gateway", "reason"),
    [
        (408, None, "item_408"),
        (499, None, "item_499"),
        (200, 408, "item_408"),
        (200, 499, "item_499"),
        (409, None, None),
        (404, None, None),
        (503, None, "server_5xx"),
    ],
)
def test_items_without_an_answer_in_time_are_read_again(server, gateway, reason):
    """P03.2: a bulk item with HTTP 408 or 499 is read once more by itself."""
    item: dict[str, object] = {"resourcePath": "/system/x", "serverStatus": server}
    if gateway is not None:
        item["gatewayResponse"] = {"status": gateway, "payload": {}}
    (result,) = parse_batch_response(
        [{"gatewayId": "gateway", "resourcePaths": [item]}],
        gateway_id="gateway",
        requested_paths=("/system/x",),
    )
    assert result.resource is None
    assert result.fallback_reason == reason
