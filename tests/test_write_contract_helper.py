"""The shared fake gateway of the write contract, tried on real writes.

The heating circuit setpoint runs through the real coordinator write
(``async_write_control``), a structured value through a real
``RrcStructWrite``. Every failure the contract distinguishes is answered
once; the counts show one request and no second one, and the read-back
decides only where the outcome is open. Every value is synthetic.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
    WriteNotConfirmed,
    WriteRefused,
    refusal_from,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceForbidden,
    ResourceNotFound,
    ResourcePasswordChanged,
    ServerTimeout,
    UnexpectedHttpStatus,
)
from custom_components.bosch_buderus_heating.write_policies import (
    RRC_READ_BACK_DELAYS,
    RrcWriteNotConfirmed,
)
from custom_components.bosch_buderus_heating.writes import number_policy_for_resource
from tests.helpers.write_contract import (
    ALL_FAILURES,
    CONFIRMED,
    DEVIATING,
    LATE,
    MISSING,
    NO_ANSWER_STATUSES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    SERVER_ERROR_STATUSES,
    SHOWN,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
    reads_back_after,
    struct_writer,
    write_error,
)

SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
STRUCT = "/zones/zn1/synthetic/events"
OPEN_OUTCOMES = (*NO_ANSWER_STATUSES, *SERVER_ERROR_STATUSES, TIMEOUT)


def setpoint(value: float = 20.0) -> Resource:
    return Resource(
        SETPOINT,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=5,
            maximum=30,
            step_size=0.5,
            writable=True,
        ),
    )


def setup(hass, *, device_type: str | None = None):
    gateway = ContractGateway(setpoint())
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    policy = number_policy_for_resource(setpoint(), coordinator.control_context())
    assert policy is not None
    return gateway, coordinator, policy


def snapshot(coordinator):
    return coordinator.data[SETPOINT]


# --- the helper itself ----------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (400, UnexpectedHttpStatus),
        (403, ResourceForbidden),
        (404, ResourceNotFound),
        (409, UnexpectedHttpStatus),
        (412, UnexpectedHttpStatus),
        pytest.param(423, ResourcePasswordChanged, id="423-gateway_code_changed"),
        (408, ServerTimeout),
        (499, ServerTimeout),
        (429, RateLimited),
        (500, ServiceUnavailable),
        (503, ServiceUnavailable),
        (TIMEOUT, RequestTimeout),
    ],
)
def test_each_failure_is_the_error_of_the_real_status_table(failure, kind):
    error = write_error(failure, SETPOINT)
    assert type(error) is kind
    if failure != TIMEOUT:
        assert getattr(error, "status", failure) == failure
    assert (refusal_from(error) is not None) is (failure in REFUSED_STATUSES)
    assert reads_back_after(failure) is (failure in OPEN_OUTCOMES)


def test_the_rate_limit_carries_its_pause():
    assert write_error(429, retry_after="30").retry_after == 30
    assert write_error(429, retry_after=None).retry_after is None


@pytest.mark.parametrize("failure", [200, 302, 600, "slow", None])
def test_no_error_for_what_is_no_failure(failure):
    with pytest.raises(ValueError):
        write_error(failure)


def test_every_failure_is_listed_once():
    assert len(set(ALL_FAILURES)) == len(ALL_FAILURES) == 12
    assert RATE_LIMIT_STATUS in ALL_FAILURES


async def test_a_planned_failure_meets_one_request_of_its_method_and_path():
    gateway = ContractGateway(setpoint(), Resource(STRUCT, values=(), has_values=True))
    gateway.fail_next_write(409, method="POST", path=STRUCT)
    client = gateway.client

    await client.put_resource_value("g", SETPOINT, 21.0)
    await client.delete_resource("g", STRUCT)
    with pytest.raises(UnexpectedHttpStatus):
        await client.post_resource("g", STRUCT, {"a": 1})
    await client.post_resource("g", STRUCT, {"a": 2})

    assert [(item.method, item.path) for item in gateway.sent] == [
        ("PUT", SETPOINT),
        ("DELETE", STRUCT),
        ("POST", STRUCT),
        ("POST", STRUCT),
    ]
    assert gateway.write_count() == 4
    assert gateway.write_count("POST") == 2
    assert gateway.write_count("PUT", SETPOINT) == 1
    assert gateway.write_count(path=STRUCT) == 3


async def test_a_planned_failure_of_one_path_spares_the_others():
    gateway = ContractGateway(setpoint(), Resource(STRUCT, values=(), has_values=True))
    gateway.fail_next_write(412, path=STRUCT)

    await gateway.client.put_resource_value("g", SETPOINT, 21.0)
    with pytest.raises(UnexpectedHttpStatus):
        await gateway.client.put_resource_json("g", STRUCT, [{"a": 1}])

    assert gateway.state[SETPOINT].value == 21.0
    assert gateway.state[STRUCT].values == ()
    assert gateway.write_count("PUT") == 2


async def test_reads_count_as_read_backs_only_after_a_write():
    gateway = ContractGateway(setpoint())
    await gateway.client.get_resource("g", SETPOINT)
    await gateway.client.get_resources_bulk("g", [SETPOINT])
    assert gateway.read_back_count() == 0
    await gateway.client.put_resource_value("g", SETPOINT, 21.0)
    shown = await gateway.client.get_resource("g", SETPOINT)
    assert shown.value == 21.0
    assert gateway.reads == [SETPOINT] * 3
    assert gateway.read_back_count(SETPOINT) == 1


async def test_the_read_back_modes_of_one_written_path():
    gateway = ContractGateway(setpoint())
    gateway.fail_next_write(TIMEOUT)
    with pytest.raises(RequestTimeout):
        await gateway.client.put_resource_value("g", SETPOINT, 21.0)
    read = gateway.client.get_resource

    assert (await read("g", SETPOINT)).value == 20.0  # SHOWN: not taken
    gateway.read_back(CONFIRMED)
    assert (await read("g", SETPOINT)).value == 21.0
    gateway.read_back(DEVIATING)
    assert (await read("g", SETPOINT)).value == 20.0
    gateway.read_back(DEVIATING, value=22.5)
    assert (await read("g", SETPOINT)).value == 22.5
    gateway.read_back(MISSING, error=ServiceUnavailable(503))
    with pytest.raises(ServiceUnavailable):
        await read("g", SETPOINT)
    bulk = await gateway.client.get_resources_bulk("g", [SETPOINT])
    assert bulk[0].status == 503 and not bulk[0].ok
    gateway.read_back(SHOWN)
    with pytest.raises(ValueError):
        gateway.read_back("sometimes")
    with pytest.raises(ValueError):
        gateway.read_back(LATE, after=0)


async def test_an_unknown_path_is_not_found():
    gateway = ContractGateway()
    with pytest.raises(ResourceNotFound):
        await gateway.client.get_resource("g", SETPOINT)
    (item,) = await gateway.client.get_resources_bulk("g", [SETPOINT])
    assert item.status == 404 and not item.ok


# --- the heating circuit setpoint: the real coordinator write --------------------


async def test_a_confirmed_change_is_sent_once_and_read_back(hass):
    gateway, coordinator, policy = setup(hass)

    confirmed = await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert confirmed.value == 21.5
    assert gateway.write_count() == gateway.write_count("PUT", SETPOINT) == 1
    assert gateway.sent[0].value == 21.5
    assert gateway.read_back_count(SETPOINT) >= 1
    assert gateway.sleeps and gateway.sleeps[0] == 0.5
    assert snapshot(coordinator).resource.value == 21.5
    assert snapshot(coordinator).freshness is Freshness.FRESH


@pytest.mark.parametrize("status", REFUSED_STATUSES)
async def test_a_refused_change_reads_nothing_back_and_sends_nothing_again(
    hass, status
):
    gateway, coordinator, policy = setup(hass)
    gateway.fail_next_write(status)

    with pytest.raises(WriteRefused) as refused:
        await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert refused.value.status == status
    assert refused.value.precondition is (status == 412)
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0
    assert gateway.sleeps == []
    assert gateway.state[SETPOINT].value == 20.0
    assert snapshot(coordinator).resource.value == 20.0
    assert snapshot(coordinator).freshness is Freshness.FRESH


@pytest.mark.parametrize("failure", OPEN_OUTCOMES)
async def test_an_open_outcome_taken_by_the_gateway_is_confirmed_by_reading(
    hass, failure
):
    gateway, coordinator, policy = setup(hass)
    gateway.fail_next_write(failure, applied=True)

    confirmed = await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert confirmed.value == 21.5
    assert gateway.write_count() == 1
    assert gateway.read_back_count(SETPOINT) >= 1
    assert snapshot(coordinator).freshness is Freshness.FRESH


@pytest.mark.parametrize("failure", OPEN_OUTCOMES)
async def test_an_open_outcome_confirmed_by_the_read_back(hass, failure):
    gateway, coordinator, policy = setup(hass)
    gateway.fail_next_write(failure)
    gateway.read_back(CONFIRMED)

    confirmed = await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert confirmed.value == 21.5
    assert gateway.write_count() == 1


@pytest.mark.parametrize("failure", [*OPEN_OUTCOMES, None])
@pytest.mark.parametrize("value", [None, 22.0])
async def test_a_deviating_read_back_is_not_confirmed(hass, failure, value):
    gateway, coordinator, policy = setup(hass)
    if failure is not None:
        gateway.fail_next_write(failure)
    if value is None:
        gateway.read_back(DEVIATING)
    else:
        gateway.read_back(DEVIATING, value=value)

    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert gateway.write_count() == 1
    assert gateway.read_back_count(SETPOINT) == len(gateway.sleeps) >= 1
    assert snapshot(coordinator).freshness is Freshness.STALE


@pytest.mark.parametrize("failure", [*OPEN_OUTCOMES, None])
async def test_a_missing_read_back_is_not_confirmed_with_its_cause(hass, failure):
    gateway, coordinator, policy = setup(hass)
    if failure is not None:
        gateway.fail_next_write(failure, applied=True)
    gateway.read_back(MISSING)

    with pytest.raises(WriteNotConfirmed) as raised:
        await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert isinstance(raised.value.__cause__, RequestTimeout)
    assert gateway.write_count() == 1
    assert gateway.read_back_count(SETPOINT) >= 1
    assert snapshot(coordinator).freshness is Freshness.STALE


async def test_a_rate_limit_ends_the_change_and_holds_the_next_one(hass):
    gateway, coordinator, policy = setup(hass)
    gateway.fail_next_write(RATE_LIMIT_STATUS)

    with pytest.raises(RateLimited):
        await coordinator.async_write_control(SETPOINT, 21.5, policy)
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0
    requests = len(gateway.reads) + gateway.write_count()

    with pytest.raises(RateLimited):
        await coordinator.async_write_control(SETPOINT, 22.0, policy)
    assert len(gateway.reads) + gateway.write_count() == requests


async def test_a_late_confirmation_within_the_schedule(hass):
    gateway, coordinator, policy = setup(hass)
    gateway.read_back(LATE, after=2)

    confirmed = await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert confirmed.value == 21.5
    assert gateway.read_back_count(SETPOINT) == 2
    assert gateway.sleeps == [0.5, 1.0]


async def test_a_confirmation_after_the_schedule_is_not_awaited(hass):
    gateway, coordinator, policy = setup(hass)
    gateway.read_back(LATE, after=10)

    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert gateway.sleeps == [0.5, 1.0, 2.0]
    assert gateway.write_count() == 1


async def test_an_icom_gateway_reads_back_on_its_own_schedule(hass):
    gateway, coordinator, policy = setup(hass, device_type="icom")
    gateway.read_back(MISSING)

    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_control(SETPOINT, 21.5, policy)

    assert gateway.sleeps == list(ICOM_READ_BACK_DELAYS)
    assert gateway.write_count() == 1


# --- a structured value: the real RrcStructWrite --------------------------------


def _events(*names: str) -> Resource:
    return Resource(
        STRUCT,
        values=tuple({"name": name} for name in names),
        has_values=True,
        metadata=ResourceMetadata(resource_type="arrayData", writable=True),
    )


async def _struct_write(gateway: ContractGateway, body: list):
    client = gateway.client

    async def preflight() -> Resource:
        return await client.get_resource(gateway.gateway_id, STRUCT)

    async def send(_current: Resource) -> None:
        await client.put_resource_json(gateway.gateway_id, STRUCT, body)

    async def confirm(_current: Resource) -> Resource | None:
        reading = await client.get_resource(gateway.gateway_id, STRUCT)
        return reading if list(reading.values) == body else None

    return await struct_writer(gateway).async_write(
        preflight=preflight, send=send, confirm=confirm
    )


BODY = [{"name": "a"}, {"name": "b"}]


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_a_structured_write_follows_the_contract(failure):
    gateway = ContractGateway(_events("a"))
    gateway.fail_next_write(failure, applied=True)

    if reads_back_after(failure):
        confirmed = await _struct_write(gateway, BODY)
        assert list(confirmed.values) == BODY
        assert gateway.read_back_count(STRUCT) == 1
    else:
        with pytest.raises(Exception) as raised:
            await _struct_write(gateway, BODY)
        assert gateway.read_back_count() == 0
        assert gateway.sleeps == []
        refused = refusal_from(raised.value)
        if failure == RATE_LIMIT_STATUS:
            assert isinstance(raised.value, RateLimited) and refused is None
        else:
            assert refused is not None and refused.status == failure
    assert gateway.write_count("PUT", STRUCT) == 1


@pytest.mark.parametrize("failure", OPEN_OUTCOMES)
async def test_a_structured_write_not_taken_is_never_sent_again(failure):
    gateway = ContractGateway(_events("a"))
    gateway.fail_next_write(failure)

    with pytest.raises(RrcWriteNotConfirmed):
        await _struct_write(gateway, BODY)

    assert gateway.write_count() == 1
    assert gateway.sleeps == list(RRC_READ_BACK_DELAYS)
    assert gateway.read_back_count(STRUCT) == len(RRC_READ_BACK_DELAYS)


async def test_a_structured_read_back_that_never_answers(hass):
    gateway = ContractGateway(_events("a"))
    gateway.read_back(MISSING)

    with pytest.raises(RrcWriteNotConfirmed) as raised:
        await _struct_write(gateway, BODY)

    assert isinstance(raised.value.__cause__, RequestTimeout)
    assert gateway.write_count() == 1
