"""Tests for validated PointT write transactions."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.pointt import (
    AccessTokenRejected,
    InvalidPayload,
    ProtocolError,
    RateLimited,
    RefreshRefused,
    RequestTimeout,
    Resource,
    ResourceError,
    ResourceMetadata,
    ServerTimeout,
    ServiceUnavailable,
    TokenEndpointRejection,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.writes import (
    AUXILIARY_HEATER_OPERATION_MODE_POLICY,
    DHW_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    SILENT_MODE_POLICY,
    WriteNotSent,
    WriteService,
    enum_policy_for_resource,
    number_policy_for_resource,
)

PATH = "/heatingCircuits/hc1/operationMode"


def _resource(
    value: str = "manual",
    *,
    path: str = PATH,
    writable: bool = True,
    resource_type: str = "stringValue",
    allowed_values: tuple[str, ...] = ("off", "manual", "auto"),
) -> Resource:
    return Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=resource_type,
            allowed_values=allowed_values,
            writable=writable,
        ),
    )


async def test_write_is_confirmed_only_after_read_back() -> None:
    client = AsyncMock()
    client.put_resource_value.return_value = None
    confirmed = _resource("auto")
    client.get_resource.return_value = confirmed
    sleep = AsyncMock()
    service = WriteService(client, sleep=sleep, read_back_delay=0.25)

    result = await service.async_write_enum(
        "gateway-one",
        _resource(),
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )

    client.put_resource_value.assert_awaited_once_with("gateway-one", PATH, "auto")
    sleep.assert_awaited_once_with(0.25)
    client.get_resource.assert_awaited_once_with("gateway-one", PATH)
    assert result.resource is confirmed
    assert result.request.value == "auto"
    assert not result.put_timed_out


async def test_matching_value_is_a_confirmed_noop() -> None:
    client = AsyncMock()
    current = _resource()
    client.get_resource.return_value = current

    result = await WriteService(client).async_write_enum(
        "gateway-one",
        current,
        "manual",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )

    assert result.resource is current
    client.put_resource_value.assert_not_awaited()
    client.get_resource.assert_awaited_once_with("gateway-one", PATH)


async def test_matching_cache_does_not_skip_an_external_change() -> None:
    client = AsyncMock()
    client.put_resource_value.return_value = None
    client.get_resource.side_effect = [_resource("auto"), _resource("manual")]
    result = await WriteService(client, sleep=AsyncMock()).async_write_enum(
        "gateway-one",
        _resource("manual"),
        "manual",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )
    client.put_resource_value.assert_awaited_once_with("gateway-one", PATH, "manual")
    assert result.resource.value == "manual"


async def test_matching_cache_revalidates_live_write_permissions() -> None:
    client = AsyncMock()
    client.get_resource.return_value = _resource("auto", writable=False)
    with pytest.raises(WriteValidationError):
        await WriteService(client).async_write_enum(
            "gateway-one",
            _resource("manual"),
            "manual",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )
    client.put_resource_value.assert_not_awaited()


async def test_an_unlisted_spelling_of_off_stands_for_off() -> None:
    """P09.8: a reading of "off" while the gateway lists only "Off" is
    already Off; nothing is sent."""
    path = "/dhwCircuits/dhw1/operationMode"
    client = AsyncMock()
    current = _resource("off", path=path, allowed_values=("Off", "high"))
    client.get_resource.return_value = current

    result = await WriteService(client).async_write_enum(
        "gateway-one", current, "Off", DHW_OPERATION_MODE_POLICY
    )

    assert result.resource is current
    client.put_resource_value.assert_not_awaited()


@pytest.mark.parametrize(("current", "requested"), [("Off", "off"), ("off", "Off")])
async def test_a_listed_spelling_of_off_is_written_as_chosen(
    current: str, requested: str
) -> None:
    """A code the gateway lists next to its other spelling is written as
    chosen, even while the other spelling is read."""
    path = "/dhwCircuits/dhw1/operationMode"
    listed = ("Off", "off", "high")
    client = AsyncMock()
    client.put_resource_value.return_value = None
    client.get_resource.return_value = _resource(
        requested, path=path, allowed_values=listed
    )

    result = await WriteService(client, sleep=AsyncMock()).async_write_enum(
        "gateway-one",
        _resource(current, path=path, allowed_values=listed),
        requested,
        DHW_OPERATION_MODE_POLICY,
    )

    client.put_resource_value.assert_awaited_once_with("gateway-one", path, requested)
    client.get_resource.assert_awaited_once_with("gateway-one", path)
    assert result.resource.value == requested


async def test_timed_out_put_is_not_retried_and_can_be_confirmed() -> None:
    client = AsyncMock()
    client.put_resource_value.side_effect = RequestTimeout()
    client.get_resource.return_value = _resource("auto")

    result = await WriteService(client, sleep=AsyncMock()).async_write_enum(
        "gateway-one",
        _resource(),
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )

    assert client.put_resource_value.await_count == 1
    assert result.put_timed_out


async def test_disconnected_put_is_confirmed_without_another_write() -> None:
    client = AsyncMock()
    client.put_resource_value.side_effect = ServiceUnavailable()
    client.get_resource.side_effect = [
        ServiceUnavailable(),
        _resource("manual"),
        _resource("auto"),
    ]
    result = await WriteService(client, sleep=AsyncMock()).async_write_enum(
        "gateway-one", _resource(), "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
    )
    assert result.resource.value == "auto"
    assert not result.put_timed_out
    client.put_resource_value.assert_awaited_once()
    assert client.get_resource.await_count == 3


async def test_disconnected_put_with_failed_readback_is_unconfirmed() -> None:
    client = AsyncMock()
    client.put_resource_value.side_effect = ServiceUnavailable()
    client.get_resource.side_effect = ServiceUnavailable()
    with pytest.raises(WriteNotConfirmed):
        await WriteService(client, sleep=AsyncMock()).async_write_enum(
            "gateway-one", _resource(), "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
    client.put_resource_value.assert_awaited_once()
    assert client.get_resource.await_count == 3


async def test_delayed_read_back_retries_only_get_requests() -> None:
    client = AsyncMock()
    client.put_resource_value.return_value = None
    client.get_resource.side_effect = (_resource("manual"), _resource("auto"))
    sleep = AsyncMock()

    result = await WriteService(
        client, sleep=sleep, read_back_delay=0.25
    ).async_write_enum(
        "gateway-one",
        _resource(),
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )

    assert result.resource.value == "auto"
    assert client.put_resource_value.await_count == 1
    assert client.get_resource.await_count == 2
    assert [call.args[0] for call in sleep.await_args_list] == [0.25, 0.5]


@pytest.mark.parametrize(
    "response",
    [
        Resource(path=PATH),
        _resource("manual"),
        _resource("auto", path="/heatingCircuits/hc2/operationMode"),
    ],
)
async def test_a_write_answer_without_the_value_is_read_back(
    response: Resource,
) -> None:
    """X93: a success answer without a value, with another value or for
    another path leaves the outcome open: the read-back decides, as after a
    timeout, and nothing is sent again."""
    client = AsyncMock()
    client.put_resource_value.return_value = response
    client.get_resource.return_value = _resource("auto")
    sleep = AsyncMock()

    result = await WriteService(client, sleep=sleep).async_write_enum(
        "gateway-one",
        _resource(),
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    )

    assert result.resource.value == "auto"
    client.put_resource_value.assert_awaited_once()
    client.get_resource.assert_awaited_once_with("gateway-one", PATH)


@pytest.mark.parametrize(
    ("error", "counted"),
    [
        (ServiceUnavailable(request_sent=False), False),
        (RequestTimeout(), True),
        (None, True),
    ],
)
async def test_only_a_request_that_left_counts_as_sent(error, counted) -> None:
    """X72: ``on_sent`` (the sent counter of a room controller) is called once
    the request went out, but not for one that certainly never left."""
    client = AsyncMock()
    client.put_resource_value.side_effect = error
    client.put_resource_value.return_value = None
    client.get_resource.return_value = _resource("auto")
    sent: list[int] = []
    service = WriteService(client, sleep=AsyncMock())
    try:
        await service.async_write_enum(
            "gateway-one",
            _resource(),
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
            on_sent=lambda: sent.append(1),
        )
    except WriteNotSent:
        assert not counted
    assert sent == ([1] if counted else [])
    client.put_resource_value.assert_awaited_once()


@pytest.mark.parametrize(
    "error", [InvalidPayload("bad response"), ProtocolError("another id")]
)
async def test_an_unreadable_write_answer_is_read_back(error: Exception) -> None:
    client = AsyncMock()
    client.put_resource_value.side_effect = error
    client.get_resource.return_value = _resource()
    sleep = AsyncMock()

    with pytest.raises(WriteNotConfirmed):
        await WriteService(client, sleep=sleep).async_write_enum(
            "gateway-one",
            _resource(),
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )
    client.put_resource_value.assert_awaited_once()
    assert client.get_resource.await_count == 3


@pytest.mark.parametrize(
    ("resource", "value"),
    [
        (_resource(path="/dhwCircuits/dhw1/operationMode"), "auto"),
        (_resource(writable=False), "auto"),
        (_resource(resource_type="floatValue"), "auto"),
        (Resource(path=PATH, metadata=ResourceMetadata(writable=True)), "auto"),
        (_resource(), "holiday"),
        (_resource(allowed_values=("off", "manual")), "auto"),
    ],
)
async def test_write_validation_blocks_unreleased_shapes(
    resource: Resource, value: str
) -> None:
    client = AsyncMock()

    with pytest.raises(WriteValidationError):
        await WriteService(client).async_write_enum(
            "gateway-one",
            resource,
            value,
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )
    client.put_resource_value.assert_not_awaited()


async def test_unconfirmed_or_timed_out_read_back_fails() -> None:
    client = AsyncMock()
    client.put_resource_value.return_value = None
    client.get_resource.return_value = _resource("manual")
    service = WriteService(client, sleep=AsyncMock())

    with pytest.raises(WriteNotConfirmed):
        await service.async_write_enum(
            "gateway-one",
            _resource(),
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )

    client.get_resource.side_effect = RequestTimeout()
    with pytest.raises(WriteNotConfirmed):
        await service.async_write_enum(
            "gateway-one",
            _resource(),
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )


def test_negative_read_back_delay_is_rejected() -> None:
    with pytest.raises(ValueError):
        WriteService(AsyncMock(), read_back_delay=-0.1)
    with pytest.raises(ValueError):
        WriteService(AsyncMock(), read_back_attempts=0)


def _number_resource(
    value: float = 20.0,
    *,
    path: str = "/heatingCircuits/hc1/manualRoomSetpoint",
    unit: str = "C",
    minimum: float | None = 5.0,
    maximum: float | None = 30.0,
    writable: bool = True,
) -> Resource:
    return Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            minimum=minimum,
            maximum=maximum,
            writable=writable,
        ),
    )


@pytest.mark.parametrize("live", [20.0, 22.0])
async def test_matching_number_cache_is_checked_against_cloud(live: float) -> None:
    client = AsyncMock()
    cached = _number_resource(20.0)
    policy = number_policy_for_resource(cached)
    assert policy is not None
    client.put_resource_value.return_value = None
    client.get_resource.side_effect = [_number_resource(live), cached]
    result = await WriteService(client, sleep=AsyncMock()).async_write_number(
        "gateway-one", cached, 20.0, policy
    )
    assert result.resource.value == 20.0
    assert client.put_resource_value.await_count == int(live != 20.0)
    assert client.get_resource.await_count == 1 + int(live != 20.0)


async def test_number_write_is_bounded_and_confirmed() -> None:
    client = AsyncMock()
    current = _number_resource()
    confirmed = _number_resource(20.5)
    client.put_resource_value.return_value = None
    client.get_resource.return_value = confirmed
    policy = number_policy_for_resource(current)
    assert policy is not None

    result = await WriteService(client, sleep=AsyncMock()).async_write_number(
        "gateway-one", current, 20.5, policy
    )

    assert result.resource is confirmed
    client.put_resource_value.assert_awaited_once_with(
        "gateway-one", current.path, 20.5
    )


@pytest.mark.parametrize(
    ("resource", "value"),
    [
        (_number_resource(writable=False), 20.5),
        (_number_resource(unit="bar"), 20.5),
        (_number_resource(minimum=None), 20.5),
        (_number_resource(maximum=None), 20.5),
        (_number_resource(), 30.5),
        (_number_resource(), float("inf")),
    ],
)
async def test_number_write_rejects_unsafe_metadata_or_value(
    resource: Resource, value: float
) -> None:
    client = AsyncMock()
    policy = next(
        policy
        for candidate in (_number_resource(),)
        if (policy := number_policy_for_resource(candidate)) is not None
    )

    with pytest.raises(WriteValidationError):
        await WriteService(client).async_write_number(
            "gateway-one", resource, value, policy
        )
    client.put_resource_value.assert_not_awaited()


async def test_hc2_subset_write_rejects_unadvertised_modes() -> None:
    path = "/heatingCircuits/hc2/operationMode"
    current = _resource(path=path, allowed_values=("manual", "auto", "future-mode"))
    confirmed = _resource("auto", path=path, allowed_values=("manual", "auto"))
    client = AsyncMock()
    client.put_resource_value.return_value = None
    client.get_resource.return_value = confirmed
    service = WriteService(client, sleep=AsyncMock())

    result = await service.async_write_enum(
        "gateway-one", current, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
    )
    assert result.resource is confirmed
    client.put_resource_value.assert_awaited_once_with("gateway-one", path, "auto")
    client.get_resource.assert_awaited_once_with("gateway-one", path)

    client.reset_mock()
    for rejected in ("off", "unadvertised-mode"):
        with pytest.raises(WriteValidationError):
            await service.async_write_enum(
                "gateway-one", current, rejected, HEATING_CIRCUIT_OPERATION_MODE_POLICY
            )
    client.put_resource_value.assert_not_awaited()
    client.get_resource.assert_not_awaited()


def test_policy_discovery_excludes_administrative_writes() -> None:
    enum_resource = _resource()
    admin = Resource(
        path="/gateway/tosAccepted",
        value="true",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("true", "false"),
            writable=True,
        ),
    )

    assert enum_policy_for_resource(enum_resource) is not None
    silent_mode = _resource(
        "auto",
        path="/system/silentMode/enabled",
        allowed_values=("off", "auto", "on"),
    )
    assert enum_policy_for_resource(silent_mode) is SILENT_MODE_POLICY
    auxiliary_heater_mode = _resource(
        "off",
        path="/heatSources/additionalHeater/operationMode",
        allowed_values=("off", "manual", "auto"),
    )
    assert (
        enum_policy_for_resource(auxiliary_heater_mode)
        is AUXILIARY_HEATER_OPERATION_MODE_POLICY
    )
    assert enum_policy_for_resource(admin) is None
    assert number_policy_for_resource(_number_resource()) is not None
    maximum_supply = _number_resource(
        40.0,
        path="/heatingCircuits/hc1/maxFlowTemp",
        minimum=30.0,
        maximum=60.0,
    )
    maximum_supply_policy = number_policy_for_resource(maximum_supply)
    assert maximum_supply_policy is not None
    assert maximum_supply_policy.step == 1.0

    other_system = _number_resource(
        55.0,
        path="/heatingCircuits/hc7/maxFlowTemp",
        minimum=20.0,
        maximum=80.0,
    )
    assert number_policy_for_resource(other_system) is maximum_supply_policy


# P03.3: a write the cloud refuses with a client error.


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (UnexpectedHttpStatus(400), 400),
        (UnexpectedHttpStatus(409), 409),
        (UnexpectedHttpStatus(412), 412),
        (UnexpectedHttpStatus(423), 423),
        (ResourceError("/x", 403), 403),
        (ResourceError("/x", 404), 404),
        (ResourceError("/x", 428), 428),
    ],
)
def test_a_client_error_is_a_refusal(error, status):
    from custom_components.bosch_buderus_heating.pointt import refusal_from

    refused = refusal_from(error)
    assert refused is not None and refused.status == status
    assert refused.precondition is (status == 412)
    assert refusal_from(refused) is refused


@pytest.mark.parametrize(
    "error",
    [
        UnexpectedHttpStatus(401),
        ServerTimeout(408),
        ServerTimeout(499),
        RateLimited(30),
        ServiceUnavailable(503),
        UnexpectedHttpStatus(502),
        RequestTimeout(),
        AccessTokenRejected("rejected"),
        RefreshRefused(400, rejection=TokenEndpointRejection(400)),
        InvalidPayload("garbled"),
        ValueError("x"),
    ],
)
def test_other_failures_are_no_refusal(error):
    from custom_components.bosch_buderus_heating.pointt import refusal_from

    assert refusal_from(error) is None


@pytest.mark.parametrize("status", [400, 403, 404, 409, 412, 423])
async def test_a_refused_put_is_never_read_back_or_sent_again(status):
    from custom_components.bosch_buderus_heating.pointt import WriteRefused

    resource = Resource(
        "/heatingCircuits/hc1/operationMode",
        value="auto",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("auto", "manual"),
            writable=True,
        ),
    )
    client = AsyncMock()
    client.put_resource_value.side_effect = (
        ResourceError(resource.path, status)
        if status in (403, 404)
        else UnexpectedHttpStatus(status)
    )
    service = WriteService(client, sleep=AsyncMock())
    with pytest.raises(WriteRefused) as raised:
        await service.async_write_enum(
            "gateway", resource, "manual", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
    assert raised.value.status == status
    client.put_resource_value.assert_awaited_once()
    client.get_resource.assert_not_awaited()


# P11.8: fallback options whatever the current value is ------------------------


@pytest.mark.parametrize("missing", [True, False])
@pytest.mark.parametrize("value", ["fast", "unknownValue"])
def test_fallback_any_current_offers_the_fallback_options(missing, value) -> None:
    from dataclasses import replace

    from custom_components.bosch_buderus_heating.write_policies import (
        EnumWritePolicy,
    )
    from custom_components.bosch_buderus_heating.writes import advertised_options

    base = EnumWritePolicy(
        r"^/x$",
        frozenset({"stringValue"}),
        frozenset({"slow", "fast"}),
        known_only=True,
        fallback_options=("slow", "fast"),
    )
    resource = _resource(value, path="/x", allowed_values=())
    resource = replace(
        resource,
        metadata=replace(resource.metadata, allowed_values_missing=missing),
    )
    # Without the flag (#113): only without any list and with a known value.
    expected = ("slow", "fast") if missing and value == "fast" else ()
    assert advertised_options(resource, base) == expected
    flagged = replace(base, fallback_any_current=True)
    assert advertised_options(resource, flagged) == ("slow", "fast")
    # A reported list stays as reported.
    listed = replace(
        resource, metadata=replace(resource.metadata, allowed_values=("slow",))
    )
    assert advertised_options(listed, flagged) == ("slow",)
