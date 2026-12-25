"""Gateway outages in real polling cycles: pauses, idle cycles, recovery."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import refresh_outage
from custom_components.bosch_buderus_heating.coordinator import (
    IdleAfterFailure,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import ServerTimeout
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.test_coordinator import _coordinator, _resource, _snapshot, _success

# A core path: the per-item fallback would read it individually.
CORE = "/heatSources/actualModulation"
OTHER = "/heatSources/noncritical"
THIRD = "/system/sensors/temperatures/outdoor_t1"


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


def _timeout(path: str) -> BatchItemResult:
    """The cloud answered, but the gateway did not answer for this item."""
    return BatchItemResult("gateway-one", path, 504, server_status=504)


def _polling(hass: HomeAssistant, client: AsyncMock, *paths: str):
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    return coordinator


async def test_gateway_wide_server_errors_pause_no_reading(
    hass: HomeAssistant,
) -> None:
    """B02: every item 5xx is the gateway's outage, not each reading's."""
    client = AsyncMock()
    paths = (CORE, OTHER, THIRD)
    coordinator = _polling(hass, client, *paths)
    client.get_resources_bulk.return_value = tuple(_timeout(path) for path in paths)
    client.get_resource.side_effect = ServiceUnavailable(504)
    with clock() as now:
        await coordinator.async_refresh()

        assert not coordinator.last_update_success
        # No reading is paused, and no single read goes to the silent gateway.
        assert all(coordinator.resource_pause_remaining_seconds(p) == 0 for p in paths)
        client.get_resource.assert_not_awaited()
        assert coordinator._gateway_failure_count == 1
        assert all(not coordinator.data[path].available for path in paths)
        assert all(coordinator.data[path].resource.value == 1.0 for path in paths)

        # The gateway answers a minute later: every reading is read at once.
        client.get_resources_bulk.return_value = tuple(
            _success(path, 2.0) for path in paths
        )
        now.now += 60
        await coordinator.async_refresh()

    assert client.get_resources_bulk.await_count == 2
    assert coordinator.last_update_success
    assert all(coordinator.data[path].available for path in paths)
    assert all(coordinator.data[path].resource.value == 2.0 for path in paths)


async def test_repeated_gateway_wide_errors_open_only_the_circuit_breaker(
    hass: HomeAssistant,
) -> None:
    """B02: the breaker handles the outage; afterwards nothing stays paused."""
    client = AsyncMock()
    paths = (CORE, OTHER)
    coordinator = _polling(hass, client, *paths)
    client.get_resources_bulk.return_value = tuple(_timeout(path) for path in paths)
    with clock() as now:
        for _ in range(APP_READ_PLAN.circuit_failures):
            await coordinator.async_refresh()
            now.now += 60
        assert coordinator._circuit_open_until > now.now
        assert not coordinator._negative_until
        client.get_resource.assert_not_awaited()

        client.get_resources_bulk.return_value = tuple(
            _success(path, 3.0) for path in paths
        )
        now.now = coordinator._circuit_open_until + 1
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert all(coordinator.data[path].resource.value == 3.0 for path in paths)


@pytest.mark.parametrize("status", [504, 408, 499])
async def test_single_slow_reading_keeps_its_gateway_timeout_pause(
    hass: HomeAssistant, status: int
) -> None:
    """B02: a 504 next to answered items still pauses that one reading; so
    does no answer in time (408, 499) when its single read gets none either."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    client.get_resources_bulk.return_value = (
        _success(OTHER, 2.0),
        BatchItemResult("gateway-one", CORE, status, server_status=status),
    )
    client.get_resource.side_effect = (
        ServiceUnavailable(504) if status == 504 else ServerTimeout(status)
    )
    with clock():
        await coordinator.async_refresh()
        remaining = coordinator.resource_pause_remaining_seconds(CORE)

    assert coordinator.last_update_success
    assert remaining == APP_READ_PLAN.gateway_timeout_pause.total_seconds()
    assert coordinator.resource_pause_remaining_seconds(OTHER) == 0
    # The bounded per-item fallback still tries the slow reading once.
    client.get_resource.assert_awaited_once()


async def test_idle_cycle_after_failure_stays_failure(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """B03: Leerlauf nach Fehlschlag bleibt Fehlschlag.

    A single item with 504 cannot tell a slow reading from a silent gateway:
    the reading is paused and the cycle fails. The following cycles have
    nothing to request; they must not report the cloud recovered.
    """
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE)
    client.get_resources_bulk.return_value = (_timeout(CORE),)
    client.get_resource.side_effect = ServiceUnavailable(504)
    caplog.set_level(logging.DEBUG)
    with clock() as now:
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert coordinator.cloud_unavailable()
        outage_failures = coordinator._refresh_outage.failures
        poll_failures = coordinator._poll_failures
        since = coordinator._unreachable_since
        caplog.clear()

        for _ in range(3):
            now.now += 60
            await coordinator.async_refresh()
            assert not coordinator.last_update_success
            assert coordinator.cloud_unavailable()
            assert coordinator.control_status()[0] == "cloud_unreachable"
            assert isinstance(coordinator.last_exception, IdleAfterFailure)

        # Nothing was requested and nothing counted as another failure.
        assert client.get_resources_bulk.await_count == 1
        assert coordinator._refresh_outage.failures == outage_failures
        assert coordinator._poll_failures == poll_failures
        # The time without the cloud keeps running (paired counters).
        assert coordinator._unreachable_since == since
        assert "recovered" not in caplog.text
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

        # Only an answered request ends the failure.
        client.get_resources_bulk.return_value = (_success(CORE, 2.0),)
        now.now = 1000.0 + APP_READ_PLAN.gateway_timeout_pause.total_seconds() + 60
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert not coordinator.cloud_unavailable()
    assert coordinator.data[CORE].resource.value == 2.0


async def test_idle_cycle_while_successful_stays_successful(
    hass: HomeAssistant,
) -> None:
    """B03: without a failure before it, an idle cycle is a normal cycle."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE)
    client.get_resources_bulk.return_value = (_success(CORE, 2.0),)
    with clock() as now:
        await coordinator.async_refresh()
        now.now += 10  # FAST is not due again yet
        await coordinator.async_refresh()

    assert client.get_resources_bulk.await_count == 1
    assert coordinator.last_update_success
    assert coordinator.last_exception is None


def _no_answer_in_time(path: str, status: int) -> BatchItemResult:
    """The cloud answered the request, but got no answer in time for this item
    (408 or 499)."""
    return BatchItemResult("gateway-one", path, status, server_status=status)


@pytest.mark.parametrize(
    "statuses", [(408, 408, 408), (499, 499, 499), (408, 499, 504)]
)
async def test_no_answer_in_time_for_every_reading_is_an_outage(
    hass: HomeAssistant, statuses: tuple[int, int, int]
) -> None:
    """408/499 for every item: the gateway itself did not answer, like 504.

    No single reads go to the silent gateway, the cycle fails, and after the
    usual failed cycles the circuit breaker pauses the requests.
    """
    client = AsyncMock()
    paths = (CORE, OTHER, THIRD)
    coordinator = _polling(hass, client, *paths)
    client.get_resources_bulk.return_value = tuple(
        _no_answer_in_time(path, status)
        for path, status in zip(paths, statuses, strict=True)
    )
    client.get_resource.return_value = _resource(CORE, 5.0)
    threshold = APP_READ_PLAN.circuit_failures
    with clock() as now:
        for cycle in range(threshold + 2):
            await coordinator.async_refresh()
            assert not coordinator.last_update_success, cycle
            now.now += 60

        assert coordinator._circuit_open_until > now.now
        assert coordinator._gateway_failure_count >= threshold
    client.get_resource.assert_not_awaited()
    # One request per cycle until the breaker opened, none while it is open.
    assert client.get_resources_bulk.await_count == threshold
    assert not coordinator._negative_until
    for path in paths:
        snapshot = coordinator.data[path]
        assert not snapshot.available
        assert not snapshot.ended
        assert snapshot.resource.value == 1.0


@pytest.mark.parametrize("status", [408, 499])
async def test_no_answer_in_time_next_to_answered_readings_is_read_alone(
    hass: HomeAssistant, status: int
) -> None:
    """One item 408/499 next to readings with data: read once on its own."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER, THIRD)
    client.get_resources_bulk.return_value = (
        _no_answer_in_time(CORE, status),
        _success(OTHER, 2.0),
        _success(THIRD, 2.0),
    )
    client.get_resource.return_value = _resource(CORE, 5.0)
    with clock():
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert coordinator._gateway_failure_count == 0
    client.get_resource.assert_awaited_once()
    assert client.get_resource.await_args.args[1] == CORE
    assert coordinator.data[CORE].resource.value == 5.0
    assert coordinator.data[OTHER].resource.value == 2.0


# Thirty readings fill the first batch; the last one is read in a batch alone.
LONE_OTHERS = tuple(f"/system/sensors/temperatures/t{index}" for index in range(30))


def _single_read_error(status: int) -> Exception:
    return ServerTimeout(status) if status in (408, 499) else ServiceUnavailable(status)


async def _lone_reading_cycles(
    hass: HomeAssistant, status: int, cycles: int = 10
) -> tuple[object, AsyncMock, list[tuple[str, ...]], float]:
    """Real cycles a minute apart: the last reading, in a batch of its own,
    answers ``status`` and its single read gets no answer; the others answer.

    Returns the coordinator, the client, the batches and the pause left."""
    client = AsyncMock()
    paths = (*LONE_OTHERS, CORE)
    coordinator = _polling(hass, client, *paths)
    coordinator._paths_by_group = {PollGroup.SLOW: paths}
    batches: list[tuple[str, ...]] = []

    async def bulk(_gateway: str, chunk, *args, **kwargs):
        batches.append(tuple(chunk))
        return tuple(
            BatchItemResult("gateway-one", path, status, server_status=status)
            if path == CORE
            else _success(path, 2.0)
            for path in chunk
        )

    client.get_resources_bulk.side_effect = bulk
    client.get_resource.side_effect = _single_read_error(status)
    with clock() as now:
        for cycle in range(cycles):
            await coordinator.async_refresh()
            assert coordinator.last_update_success, cycle
            now.now += 60
        remaining = coordinator.resource_pause_remaining_seconds(CORE)
    return coordinator, client, batches, remaining


@pytest.mark.parametrize("status", [408, 499, 502, 503, 504])
async def test_a_lone_reading_without_any_answer_waits_like_a_gateway_timeout(
    hass: HomeAssistant, status: int
) -> None:
    """A reading read alone whose single read gets no answer either is slow
    itself while the others answer: it waits 15 minutes, like a gateway
    timeout, instead of being requested every minute with a probe."""
    coordinator, client, batches, remaining = await _lone_reading_cycles(hass, status)

    # One batch of thirty, one of the lone reading and one single read in
    # ten minutes: the group interval is 15 minutes.
    assert [len(batch) for batch in batches] == [30, 1]
    assert client.get_resource.await_count == 1
    assert coordinator._gateway_failure_count == 0
    assert remaining == APP_READ_PLAN.gateway_timeout_pause.total_seconds() - 600
    snapshot = coordinator.data[CORE]
    assert not snapshot.available
    assert not snapshot.ended
    assert snapshot.resource.value == 1.0


async def test_a_lone_reading_answering_http_500_keeps_its_own_count(
    hass: HomeAssistant,
) -> None:
    """HTTP 500 already has its pause after three answers in a row (P21.6);
    the lone reading gets it after three cycles, not at once."""
    threshold = coordinator_module.SERVER_ERROR_PAUSE_THRESHOLD
    _coordinator, client, batches, remaining = await _lone_reading_cycles(hass, 500)

    assert [batch for batch in batches if CORE in batch] == [(CORE,)] * threshold
    assert client.get_resource.await_count == threshold
    # Each further cycle until the pause adds one answered probe.
    assert len(batches) == 2 * threshold
    paused_at = 10 - threshold + 1  # minutes before the end of the ten cycles
    assert (
        remaining
        == APP_READ_PLAN.gateway_timeout_pause.total_seconds() - paused_at * 60
    )


async def test_a_lone_reading_whose_single_read_answers_keeps_its_cadence(
    hass: HomeAssistant,
) -> None:
    """The single read answers: the reading is read at its normal cadence."""
    client = AsyncMock()
    paths = (*LONE_OTHERS, CORE)
    coordinator = _polling(hass, client, *paths)
    coordinator._paths_by_group = {PollGroup.SLOW: paths}
    client.get_resources_bulk.side_effect = lambda _gateway, chunk, *a, **k: tuple(
        BatchItemResult("gateway-one", path, 408, server_status=408)
        if path == CORE
        else _success(path, 2.0)
        for path in chunk
    )
    client.get_resource.return_value = _resource(CORE, 5.0)
    with clock() as now:
        for _ in range(3):
            await coordinator.async_refresh()
            now.now += 60
        assert coordinator.resource_pause_remaining_seconds(CORE) == 0

    assert coordinator.data[CORE].resource.value == 5.0
    assert client.get_resources_bulk.await_count == 2


async def test_a_lone_reading_without_an_answer_and_no_other_answer_is_an_outage(
    hass: HomeAssistant,
) -> None:
    """Nothing else answered in the cycle: no pause for the reading, the cycle
    fails and the circuit breaker handles the outage."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE)
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", CORE, 503, server_status=503),
    )
    client.get_resource.side_effect = ServiceUnavailable(503)
    with clock():
        await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert coordinator._gateway_failure_count == 1
    assert coordinator.resource_pause_remaining_seconds(CORE) == 0


@pytest.mark.parametrize("status", [408, 503])
async def test_a_failing_batch_of_several_readings_waits_for_no_pause(
    hass: HomeAssistant, status: int
) -> None:
    """Several readings of a batch fail together beside answered ones: they say
    nothing about a single reading, so none is paused; the batch is read again
    a minute later, after a reading that answered (COORD-3)."""
    client = AsyncMock()
    failing = (CORE, OTHER)
    paths = (*LONE_OTHERS, *failing)
    coordinator = _polling(hass, client, *paths)
    coordinator._paths_by_group = {PollGroup.SLOW: paths}
    batches: list[tuple[str, ...]] = []

    async def bulk(_gateway: str, chunk, *args, **kwargs):
        batches.append(tuple(chunk))
        return tuple(
            BatchItemResult("gateway-one", path, status, server_status=status)
            if path in failing
            else _success(path, 2.0)
            for path in chunk
        )

    client.get_resources_bulk.side_effect = bulk
    with clock() as now:
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        for path in failing:
            assert coordinator.resource_pause_remaining_seconds(path) == 0
        now.now += 60
        await coordinator.async_refresh()

    client.get_resource.assert_not_awaited()
    assert batches[1] == failing
    assert len(batches[2]) == 1 and batches[2][0] in LONE_OTHERS
    assert batches[3] == failing
