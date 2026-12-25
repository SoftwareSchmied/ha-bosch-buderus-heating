"""P21.6: a reading that keeps answering HTTP 500 is paused like a 504.

All cases run real polling cycles; only the cloud answers are simulated.
"""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.coordinator import (
    SERVER_ERROR_PAUSE_THRESHOLD,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.read_plan import APP_READ_PLAN
from tests.test_coordinator import _success
from tests.test_coordinator_outages import CORE, OTHER, THIRD, _polling, clock

STEP = 300.0  # longer than the FAST interval, shorter than the pause


def _status(path: str, status: int) -> BatchItemResult:
    return BatchItemResult("gateway-one", path, status, server_status=status)


def _answers(
    client: AsyncMock, answer: Callable[[str], BatchItemResult]
) -> list[tuple[str, ...]]:
    """Answer each requested reading; return the requested readings per call."""
    requested: list[tuple[str, ...]] = []

    async def bulk(_gateway_id: str, paths, **_kwargs):
        requested.append(tuple(paths))
        return tuple(answer(path) for path in paths)

    client.get_resources_bulk.side_effect = bulk
    client.get_resource.side_effect = ServiceUnavailable(500)
    return requested


def _lasting_500(path: str) -> BatchItemResult:
    return _status(path, 500) if path == CORE else _success(path, 2.0)


async def test_a_lasting_500_pauses_only_that_reading(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER, THIRD)
    requested = _answers(client, _lasting_500)
    with clock() as now:
        for cycle in range(1, SERVER_ERROR_PAUSE_THRESHOLD + 1):
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            paused = coordinator.resource_pause_remaining_seconds(CORE)
            if cycle < SERVER_ERROR_PAUSE_THRESHOLD:
                assert paused == 0, cycle
            now.now += STEP
        # From the third answer in a row: paused like a gateway timeout.
        assert paused == APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        assert coordinator.resource_pause_remaining_seconds(OTHER) == 0
        assert coordinator.resource_pause_remaining_seconds(THIRD) == 0

        # The other readings keep their cadence; the paused one is not asked.
        calls = len(requested)
        await coordinator.async_refresh()
        assert len(requested) == calls + 1
        assert CORE not in requested[-1]
        assert {OTHER, THIRD} <= set(requested[-1])
        assert coordinator.data[OTHER].resource.value == 2.0
        # The last good value stays, shown as unavailable.
        assert coordinator.data[CORE].resource.value == 1.0
        assert not coordinator.data[CORE].available

        # After the pause it is asked again; still 500: paused again at once.
        now.now += APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        await coordinator.async_refresh()
        assert CORE in requested[-1]
        assert coordinator.resource_pause_remaining_seconds(CORE) == (
            APP_READ_PLAN.gateway_timeout_pause.total_seconds()
        )

        # Once it answers again, the series starts from the beginning.
        client.get_resources_bulk.side_effect = None
        _answers(client, lambda path: _success(path, 3.0))
        now.now += APP_READ_PLAN.gateway_timeout_pause.total_seconds() + 1
        await coordinator.async_refresh()
        assert coordinator.data[CORE].resource.value == 3.0
        assert coordinator.data[CORE].available
        assert CORE not in coordinator._server_error_streak

        _answers(client, _lasting_500)
        now.now += STEP
        await coordinator.async_refresh()
        assert coordinator.resource_pause_remaining_seconds(CORE) == 0


async def test_another_answer_ends_the_series(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    statuses = iter((500, 500, 502, 500, 500))

    def answer(path: str) -> BatchItemResult:
        return _status(path, next(statuses)) if path == CORE else _success(path, 2.0)

    _answers(client, answer)
    with clock() as now:
        for _ in range(5):
            await coordinator.async_refresh()
            assert coordinator.resource_pause_remaining_seconds(CORE) == 0
            now.now += STEP


async def test_other_server_errors_keep_their_own_rules(hass: HomeAssistant) -> None:
    """502 and 503 in a row are no lasting 500: no pause for them."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    _answers(
        client,
        lambda path: _status(path, 503) if path == CORE else _success(path, 2.0),
    )
    with clock() as now:
        for _ in range(SERVER_ERROR_PAUSE_THRESHOLD + 2):
            await coordinator.async_refresh()
            now.now += STEP
        assert coordinator.resource_pause_remaining_seconds(CORE) == 0


async def test_gateway_wide_500_pauses_and_counts_nothing(
    hass: HomeAssistant,
) -> None:
    """Every item 500: the gateway's outage, not a reading's (B02)."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    _answers(client, lambda path: _status(path, 500))
    with clock() as now:
        for _ in range(SERVER_ERROR_PAUSE_THRESHOLD + 1):
            await coordinator.async_refresh()
            assert not coordinator.last_update_success
            now.now = max(now.now + STEP, coordinator._circuit_open_until + 1)
        assert not coordinator._negative_until
        assert not coordinator._server_error_streak

        # Afterwards one reading answers 500 next to an answered one: the
        # series starts at one, nothing is paused yet.
        _answers(client, _lasting_500)
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.resource_pause_remaining_seconds(CORE) == 0
        assert coordinator._server_error_streak == {CORE: 1}


async def test_a_request_without_answer_neither_counts_nor_ends_the_series(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    with clock() as now:
        for step in range(SERVER_ERROR_PAUSE_THRESHOLD + 1):
            if step == 1:
                # The whole bulk request fails without an item answer.
                client.get_resources_bulk.side_effect = ServiceUnavailable(500)
                client.get_resource.side_effect = ServiceUnavailable(500)
            else:
                _answers(client, _lasting_500)
            await coordinator.async_refresh()
            if step < SERVER_ERROR_PAUSE_THRESHOLD:
                assert coordinator.resource_pause_remaining_seconds(CORE) == 0, step
            now.now = max(now.now + STEP, coordinator._circuit_open_until + 1)
        assert coordinator._server_error_streak[CORE] == SERVER_ERROR_PAUSE_THRESHOLD
        assert coordinator.resource_pause_remaining_seconds(CORE) > 0
        assert coordinator.resource_pause_remaining_seconds(OTHER) == 0


@pytest.mark.parametrize("discovery", ["_async_rescan", "_async_firmware_discovery"])
async def test_a_new_discovery_forgets_the_series(
    hass: HomeAssistant, discovery: str
) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    _answers(client, _lasting_500)
    with clock() as now:
        for _ in range(SERVER_ERROR_PAUSE_THRESHOLD - 1):
            await coordinator.async_refresh()
            now.now += STEP
    assert coordinator._server_error_streak == {CORE: SERVER_ERROR_PAUSE_THRESHOLD - 1}
    discover = AsyncMock(side_effect=coordinator_module.UpdateFailed("stop"))
    coordinator._async_discover_data = discover
    # The requested discovery (A6) or the one after a firmware change.
    await getattr(coordinator, discovery)()
    assert discover.await_count == 1
    assert not coordinator._server_error_streak


async def test_a_lone_500_without_any_other_answer_counts_nothing(
    hass: HomeAssistant,
) -> None:
    """A request with this reading alone and no other answer in the cycle says
    nothing about the reading: the circuit breaker handles it, no count."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE)
    requested = _answers(client, lambda path: _status(path, 500))
    with clock() as now:
        for _ in range(SERVER_ERROR_PAUSE_THRESHOLD + 2):
            await coordinator.async_refresh()
            assert not coordinator.last_update_success
            now.now = max(now.now + STEP, coordinator._circuit_open_until + 1)
        assert len(requested) == SERVER_ERROR_PAUSE_THRESHOLD + 2
        assert not coordinator._server_error_streak
        assert coordinator.resource_pause_remaining_seconds(CORE) == 0


async def test_a_lone_500_counts_after_another_request_of_the_cycle_answered(
    hass: HomeAssistant,
) -> None:
    """The reading alone in the last request of a cycle whose first request
    answered: the gateway answers, so the series counts."""
    client = AsyncMock()
    fillers = tuple(f"/system/sensors/temperatures/t{index}" for index in range(30))
    coordinator = _polling(hass, client, *fillers, CORE)
    requested = _answers(client, _lasting_500)
    with clock() as now:
        for _ in range(SERVER_ERROR_PAUSE_THRESHOLD):
            await coordinator.async_refresh()
            assert coordinator.last_update_success
            now.now += STEP
        assert requested[0][-1:] != (CORE,)
        assert requested[1] == (CORE,)
        assert coordinator._server_error_streak == {CORE: SERVER_ERROR_PAUSE_THRESHOLD}
        assert coordinator.resource_pause_remaining_seconds(CORE) > 0


async def test_a_500_next_to_an_explicit_refusal_counts(hass: HomeAssistant) -> None:
    """Another reading of the request answered (here: not found), so the
    gateway answers and the 500 concerns this reading."""
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    _answers(
        client,
        lambda path: _status(path, 500) if path == CORE else _status(path, 404),
    )
    with clock() as now:
        await coordinator.async_refresh()
        now.now += STEP
    assert coordinator._server_error_streak == {CORE: 1}
