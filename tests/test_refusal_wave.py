"""P21.9: HTTP 406 for every reading is a short refusal of the gateway.

The polling cases run real cycles; only the cloud answers are simulated.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    RefusalWave,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.transport import RateLimitBackoff
from custom_components.bosch_buderus_heating.refusal_wave import (
    MIN_WAVE_ITEMS,
    is_refusal_wave,
    without_refusal_wave,
)
from custom_components.bosch_buderus_heating.startup_data import (
    MAX_MISSING_ANSWERS,
    RETRY_DELAYS,
    StartupGatewayData,
)
from custom_components.bosch_buderus_heating.startup_reader import StartupReader
from tests.test_coordinator import _success
from tests.test_coordinator_outages import CORE, OTHER, THIRD, _polling, clock

PATHS = (CORE, OTHER, THIRD)


def _status(path: str, status: int, gateway: str = "gateway-one") -> BatchItemResult:
    return BatchItemResult(gateway, path, status)


def _wave(
    *paths: str, first: int = 406, gateway: str = "gateway-one"
) -> tuple[BatchItemResult, ...]:
    """406 for every reading; the first one may answer a gateway timeout."""
    return tuple(
        _status(path, first if index == 0 else 406, gateway)
        for index, path in enumerate(paths)
    )


# ------------------------------------------------------------ the rule


def test_what_counts_as_a_wave() -> None:
    assert MIN_WAVE_ITEMS == 3
    assert is_refusal_wave(_wave(*PATHS))
    assert is_refusal_wave(_wave(*PATHS, first=504))
    assert is_refusal_wave(_wave(*PATHS, first=500))
    # No answer in time (408, 499) is no refusal either, like a gateway timeout.
    assert is_refusal_wave(_wave(*PATHS, first=408))
    assert is_refusal_wave(_wave(*PATHS, first=499))
    assert not is_refusal_wave(tuple(_status(path, 408) for path in PATHS))
    # Too few readings to tell it from readings refused for good.
    assert not is_refusal_wave(_wave(CORE, OTHER))
    # A reading with data, another client error or no 406 at all.
    assert not is_refusal_wave((*_wave(CORE, OTHER), _success(THIRD, 2.0)))
    assert not is_refusal_wave((*_wave(CORE, OTHER), _status(THIRD, 404)))
    assert not is_refusal_wave(tuple(_status(path, 504) for path in PATHS))
    assert not is_refusal_wave(
        (*_wave(CORE, OTHER), BatchItemResult("gateway-one", THIRD, None))
    )
    # Data next to a server error status is still an answer of the gateway.
    assert not is_refusal_wave(
        (
            *_wave(CORE, OTHER),
            BatchItemResult("gateway-one", THIRD, 500, Resource(THIRD, value=2.0)),
        )
    )


def test_the_406_items_of_a_wave_become_answers_without_data() -> None:
    results = _wave(*PATHS, first=504)
    changed = without_refusal_wave(results)
    assert changed[0] is results[0]  # the gateway timeout stays as it is
    for item in changed[1:]:
        assert item.status is None
        assert isinstance(item.error, RefusalWave)
        assert isinstance(item.error, ServiceUnavailable)
    explicit = _wave(CORE, OTHER)
    assert without_refusal_wave(explicit) is explicit


# ------------------------------------------------------------ polling


async def test_a_wave_holds_the_values_and_pauses_no_reading(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, *PATHS)
    client.get_resources_bulk.return_value = _wave(*PATHS, first=504)
    client.get_resource.side_effect = ServiceUnavailable(406)
    with clock() as now:
        await coordinator.async_refresh()

        assert not coordinator.last_update_success
        assert coordinator._gateway_failure_count == 1
        for path in PATHS:
            snapshot = coordinator.data[path]
            assert not snapshot.available
            # Held within its validity limit, not ended as a refused reading.
            assert not snapshot.ended
            assert snapshot.last_error_category == (
                "http_504" if path == CORE else "no_answer_refusalwave"
            )
            assert snapshot.resource.value == 1.0
            assert coordinator.resource_pause_remaining_seconds(path) == 0
        assert not coordinator._negative_until
        assert not coordinator._server_error_streak
        # No single read goes to the refusing gateway.
        client.get_resource.assert_not_awaited()
        assert coordinator._capability_metrics[OTHER].last_result == "refusal_wave"

        # A minute later the gateway answers: every reading is read at once.
        client.get_resources_bulk.return_value = tuple(
            _success(path, 2.0) for path in PATHS
        )
        now.now += 60
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert all(coordinator.data[path].available for path in PATHS)
    assert all(coordinator.data[path].resource.value == 2.0 for path in PATHS)


@pytest.mark.parametrize("first", [408, 499])
async def test_a_wave_with_no_answer_in_time_for_one_reading_is_still_a_wave(
    hass: HomeAssistant, first: int
) -> None:
    """One reading without an answer in time (408, 499) next to the 406
    answers: the wave stays a short refusal of the whole gateway."""
    client = AsyncMock()
    coordinator = _polling(hass, client, *PATHS)
    client.get_resources_bulk.return_value = _wave(*PATHS, first=first)
    client.get_resource.side_effect = ServiceUnavailable(406)
    with clock():
        await coordinator.async_refresh()

    assert not coordinator.last_update_success
    assert coordinator._gateway_failure_count == 1
    client.get_resource.assert_not_awaited()
    assert not coordinator._negative_until
    for path in PATHS:
        snapshot = coordinator.data[path]
        assert not snapshot.ended
        assert snapshot.resource.value == 1.0
    assert coordinator.data[OTHER].last_error_category == "no_answer_refusalwave"


async def test_repeated_waves_open_only_the_circuit_breaker(
    hass: HomeAssistant,
) -> None:
    """Like gateway timeouts for every reading: the breaker, no path pause."""
    client = AsyncMock()
    coordinator = _polling(hass, client, *PATHS)
    client.get_resources_bulk.return_value = _wave(*PATHS)
    with clock() as now:
        for _ in range(coordinator_module.CIRCUIT_FAILURE_THRESHOLD):
            await coordinator.async_refresh()
            now.now += 60
        assert coordinator._circuit_open_until > now.now
        assert not coordinator._negative_until
        assert all(not coordinator.data[path].ended for path in PATHS)

        client.get_resources_bulk.return_value = tuple(
            _success(path, 3.0) for path in PATHS
        )
        now.now = coordinator._circuit_open_until + 1
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert all(coordinator.data[path].resource.value == 3.0 for path in PATHS)


async def test_a_406_next_to_an_answer_stays_explicit(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, *PATHS)
    client.get_resources_bulk.return_value = (
        _status(CORE, 406),
        _status(OTHER, 406),
        _success(THIRD, 2.0),
    )
    with clock():
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    for path in (CORE, OTHER):
        assert coordinator.data[path].ended
        assert coordinator.data[path].last_error_category == "http_406"
    assert coordinator.data[THIRD].resource.value == 2.0


async def test_two_refused_readings_alone_stay_explicit(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _polling(hass, client, CORE, OTHER)
    client.get_resources_bulk.return_value = _wave(CORE, OTHER)
    with clock():
        await coordinator.async_refresh()
    assert all(coordinator.data[path].ended for path in (CORE, OTHER))


# ------------------------------------------------------------ supplementary


async def test_supplementary_reads_keep_a_wave_pending() -> None:
    """No path is given up as not supported because of a wave."""
    paths = ("/devices/synthetic/productName", "/devices/a/b", "/devices/c/d")
    client = Mock()
    client.backoff = RateLimitBackoff()
    client.get_resources_bulk = AsyncMock(return_value=_wave(*paths, gateway="one"))
    client.get_resource = AsyncMock()
    state = StartupGatewayData()
    for path in paths:
        state.schedule(path, 2, referenced_child=True)
    service = StartupReader(client, "one", state, roots=("/devices",))
    with patch(
        "custom_components.bosch_buderus_heating.startup_reader.monotonic",
        return_value=100,
    ):
        result = await service.async_read_batch(())
    assert set(dict(result.outcomes).values()) == {"refusal_wave"}
    for path in paths:
        assert state.reads[path].pending
        assert state.reads[path].result != "unsupported"
        assert state.reads[path].next_attempt == 160

    # Two refused paths alone stay what they were: missing.
    client.get_resources_bulk.return_value = tuple(
        BatchItemResult("one", path, 406) for path in paths[:2]
    )
    state = StartupGatewayData()
    for path in paths[:2]:
        state.schedule(path, 2, referenced_child=True)
    service = StartupReader(client, "one", state, roots=("/devices",))
    with patch(
        "custom_components.bosch_buderus_heating.startup_reader.monotonic",
        return_value=200,
    ):
        result = await service.async_read_batch(())
    assert set(dict(result.outcomes).values()) == {"http_406"}
    assert all(state.reads[path].result == "unsupported" for path in paths[:2])


@pytest.mark.parametrize("status", [404, 403])
def test_other_refusals_are_never_a_wave(status: int) -> None:
    assert not is_refusal_wave(tuple(_status(path, status) for path in PATHS))
    assert not is_refusal_wave(
        tuple(
            BatchItemResult("gateway-one", path, None, Resource(path, value=1.0))
            for path in PATHS
        )
    )


async def test_supplementary_reads_give_up_a_lasting_wave() -> None:
    """Paths that keep answering 406 together are no short refusal for ever:
    after the fifth such answer they count as not supported, until the next
    discovery, and the retries follow the delays of a server error."""
    paths = ("/devices/synthetic/productName", "/devices/a/b", "/devices/c/d")
    client = Mock()
    client.backoff = RateLimitBackoff()
    client.get_resources_bulk = AsyncMock(return_value=_wave(*paths, gateway="one"))
    state = StartupGatewayData()
    for path in paths:
        state.schedule(path, 2, referenced_child=True)
    service = StartupReader(client, "one", state, roots=("/devices",))
    now = 100.0
    delays = []
    for _ in range(MAX_MISSING_ANSWERS + 3):
        if not state.due(now):
            break
        with patch(
            "custom_components.bosch_buderus_heating.startup_reader.monotonic",
            return_value=now,
        ):
            await service.async_read_batch(())
        if not state.reads[paths[0]].pending:
            break
        delays.append(state.reads[paths[0]].next_attempt - now)
        now = state.reads[paths[0]].next_attempt
    assert client.get_resources_bulk.await_count == MAX_MISSING_ANSWERS
    assert delays == list(RETRY_DELAYS[: MAX_MISSING_ANSWERS - 1])
    for path in paths:
        assert state.reads[path].result == "unsupported"
        assert not state.reads[path].pending

    # A new discovery asks once more.
    state.begin_discovery()
    for path in paths:
        assert state.reads[path].result == "pending"
        assert state.reads[path].missing_answers == 0


async def test_a_short_wave_then_data_starts_the_count_anew() -> None:
    paths = ("/devices/synthetic/productName", "/devices/a/b", "/devices/c/d")
    client = Mock()
    client.backoff = RateLimitBackoff()
    client.get_resources_bulk = AsyncMock(return_value=_wave(*paths, gateway="one"))
    state = StartupGatewayData()
    for path in paths:
        state.schedule(path, 2, referenced_child=True)
    service = StartupReader(client, "one", state, roots=("/devices",))
    with patch(
        "custom_components.bosch_buderus_heating.startup_reader.monotonic",
        return_value=100.0,
    ):
        result = await service.async_read_batch(())
    assert set(dict(result.outcomes).values()) == {"refusal_wave"}
    assert all(state.reads[path].missing_answers == 1 for path in paths)
    assert all(state.reads[path].result == "refusal_wave" for path in paths)
    assert all(state.reads[path].next_attempt == 160.0 for path in paths)

    client.get_resources_bulk.return_value = tuple(
        BatchItemResult(
            "one",
            path,
            200,
            Resource(
                path,
                value="MX300",
                has_value=True,
                metadata=ResourceMetadata(resource_type="stringValue"),
            ),
        )
        for path in paths
    )
    with patch(
        "custom_components.bosch_buderus_heating.startup_reader.monotonic",
        return_value=160.0,
    ):
        await service.async_read_batch(())
    assert all(state.reads[path].missing_answers == 0 for path in paths)
    assert all(not state.reads[path].pending for path in paths)
