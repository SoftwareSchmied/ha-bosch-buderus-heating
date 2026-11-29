"""Fault sources whose discovery read got no answer are read again later (X55)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    RequestTimeout,
    Resource,
    ResourceNotFound,
    ServiceUnavailable,
)
from tests.test_coordinator import _coordinator

DISCOVER = "custom_components.bosch_buderus_heating.coordinator.async_discover_resources"
MONOTONIC = "custom_components.bosch_buderus_heating.coordinator.monotonic"
NOTIFICATIONS = Resource("/notifications", has_values=True)
HEAT_SOURCE = Resource("/heatSources/hs1")
ACTIVE = "/heatSources/hs1/activefailure"
HISTORY = "/heatSources/hs1/failurelist"
ACTIVE_LIST = Resource(ACTIVE, values=({"ccd": "6249", "fc": "12"},), has_values=True)


class Cloud:
    """Answers of the fault sources; every other path answers with data."""

    def __init__(self) -> None:
        self.answer = "server_error"

    def bulk(self, gateway_id, paths, *args, **kwargs):
        if any(path in (ACTIVE, HISTORY) for path in paths) and (
            self.answer == "timeout"
        ):
            raise RequestTimeout()
        return tuple(self._item(gateway_id, path) for path in paths)

    def _item(self, gateway_id: str, path: str) -> BatchItemResult:
        if path == NOTIFICATIONS.path:
            return BatchItemResult(gateway_id, path, 200, NOTIFICATIONS)
        if path == HISTORY or self.answer == "not_found":
            return BatchItemResult(
                gateway_id, path, 404, error=ResourceNotFound(path, 404)
            )
        if self.answer == "server_error":
            return BatchItemResult(
                gateway_id, path, 503, error=ServiceUnavailable(503)
            )
        return BatchItemResult(gateway_id, path, 200, ACTIVE_LIST)


def _probes(client) -> list[float]:
    return [
        call.args[1]
        for call in client.get_resources_bulk.await_args_list
        if ACTIVE in call.args[1]
    ]


async def _start(hass, cloud: Cloud, clock: list[float]):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    client.get_resources_bulk.side_effect = cloud.bulk
    discovered = {item.path: item for item in (NOTIFICATIONS, HEAT_SOURCE)}
    with (
        patch(DISCOVER, AsyncMock(return_value=discovered)),
        patch(MONOTONIC, side_effect=lambda: clock[0]),
    ):
        coordinator.data = await coordinator._async_update_data()
    return coordinator, client


async def _cycle(coordinator, clock: list[float], at: float) -> None:
    clock[0] = at
    with patch(MONOTONIC, side_effect=lambda: clock[0]):
        coordinator.data = await coordinator._async_update_data()


async def test_a_fault_source_with_a_server_error_is_read_again_later(hass) -> None:
    """X55: no longer only at the next discovery; after 15 minutes, and the
    source counts once it answers."""
    cloud = Cloud()
    clock = [1000.0]
    coordinator, client = await _start(hass, cloud, clock)
    assert len(_probes(client)) == 1
    assert ACTIVE not in coordinator.resources
    summary = coordinator.diagnostics_summary
    with patch(MONOTONIC, return_value=1000.0):
        assert summary()["fault_sources_waiting"] == 1
        assert summary()["fault_sources_retry_in_seconds"] == 900
    # Polling cycles before the delay ask nothing of it.
    for at in (1060.0, 1300.0, 1890.0):
        await _cycle(coordinator, clock, at)
    assert len(_probes(client)) == 1
    cloud.answer = "data"
    await _cycle(coordinator, clock, 1901.0)
    assert len(_probes(client)) == 2
    assert ACTIVE in coordinator.resources
    assert coordinator._fault_candidates_pending == ()
    assert len(coordinator.faults.active_faults) == 1
    with patch(MONOTONIC, return_value=1901.0):
        assert summary()["fault_sources_waiting"] == 0
        assert summary()["fault_sources_retry_in_seconds"] is None


async def test_without_any_answer_the_delays_grow_and_end(hass) -> None:
    """X55: 15 minutes, one hour and six hours between reads, never every
    cycle; still without an answer they wait for the next discovery."""
    cloud = Cloud()
    cloud.answer = "timeout"
    clock = [1000.0]
    coordinator, client = await _start(hass, cloud, clock)
    # A whole-request timeout is no answer for either source.
    assert set(coordinator._fault_candidates_pending) == {ACTIVE, HISTORY}
    assert coordinator.faults._unanswered_source_keys
    expected = 1
    for due in (1900.0, 1900.0 + 3600, 1900.0 + 3600 + 21600):
        await _cycle(coordinator, clock, due - 5)
        assert len(_probes(client)) == expected
        await _cycle(coordinator, clock, due + 1)
        expected += 1
        assert len(_probes(client)) == expected
    assert coordinator._fault_candidates_pending == ()
    assert not coordinator.faults._unanswered_source_keys
    await _cycle(coordinator, clock, 1900.0 + 3600 + 43200 + 1)
    assert len(_probes(client)) == expected


async def test_an_explicit_answer_is_not_read_again(hass) -> None:
    """X55: a 404 (or 403) answers for the source: placeholder and pause as
    before, no later read of the candidate."""
    cloud = Cloud()
    cloud.answer = "not_found"
    clock = [1000.0]
    coordinator, client = await _start(hass, cloud, clock)
    assert coordinator._fault_candidates_pending == ()
    assert ACTIVE in coordinator.resources  # the placeholder
    await _cycle(coordinator, clock, 1000.0 + 901)
    assert len(_probes(client)) == 1
