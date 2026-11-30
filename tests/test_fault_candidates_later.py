"""Fault sources whose discovery read got no answer are read again later (X55)."""

from __future__ import annotations

from itertools import pairwise
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    RequestTimeout,
    Resource,
    ResourceNotFound,
    ServiceUnavailable,
)
from tests.test_coordinator import _coordinator

DISCOVER = (
    "custom_components.bosch_buderus_heating.coordinator.async_discover_resources"
)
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
        self.clock: list[float] = [0.0]
        self.reads: list[tuple[float, tuple[str, ...]]] = []

    def bulk(self, gateway_id, paths, *args, **kwargs):
        self.reads.append((self.clock[0], tuple(paths)))
        if any(path in (ACTIVE, HISTORY) for path in paths) and (
            self.answer == "timeout"
        ):
            raise RequestTimeout()
        return tuple(self._item(gateway_id, path) for path in paths)

    def _item(self, gateway_id: str, path: str) -> BatchItemResult:
        if path == NOTIFICATIONS.path:
            return BatchItemResult(gateway_id, path, 200, NOTIFICATIONS)
        if path not in (ACTIVE, HISTORY):
            return BatchItemResult(gateway_id, path, 200, Resource(path))
        if path == HISTORY or self.answer == "not_found":
            return BatchItemResult(
                gateway_id, path, 404, error=ResourceNotFound(path, 404)
            )
        if self.answer == "server_error":
            return BatchItemResult(gateway_id, path, 503, error=ServiceUnavailable(503))
        return BatchItemResult(gateway_id, path, 200, ACTIVE_LIST)


def _probes(client) -> list[float]:
    return [
        call.args[1]
        for call in client.get_resources_bulk.await_args_list
        if ACTIVE in call.args[1]
    ]


def _probe_times(cloud: Cloud) -> list[float]:
    return [time for time, paths in cloud.reads if ACTIVE in paths]


async def _start(hass, cloud: Cloud, clock: list[float]):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    cloud.clock = clock
    client.get_resources_bulk.side_effect = cloud.bulk
    # A single read of a source the bulk answer failed fails the same way.
    client.get_resource.side_effect = ServiceUnavailable(503)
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


# The reads of the fault sources after the discovery at 1000 s: 15 minutes,
# one hour and six hours later, then every six hours (P08-F2).
FIRST_READS = (1900.0, 1900.0 + 3600, 1900.0 + 3600 + 21600)
SIX_HOURS = 21600.0


@pytest.mark.parametrize("answer", ["timeout", "server_error"])
async def test_without_any_answer_the_delays_grow_then_stay_at_six_hours(
    hass, answer
) -> None:
    """X55, P08-F2 B: 15 minutes, one hour and six hours between reads, never
    every cycle, and then every six hours without a limit. From the third
    later read on the sources no longer count as waiting for an answer."""
    cloud = Cloud()
    cloud.answer = answer
    clock = [1000.0]
    coordinator, client = await _start(hass, cloud, clock)
    waiting = {"timeout": {ACTIVE, HISTORY}, "server_error": {ACTIVE}}[answer]
    assert set(coordinator._fault_candidates_pending) == waiting
    assert coordinator.faults._unanswered_source_keys
    expected = 1
    for number, due in enumerate(FIRST_READS, start=1):
        await _cycle(coordinator, clock, due - 5)
        assert len(_probes(client)) == expected
        await _cycle(coordinator, clock, due + 1)
        expected += 1
        assert len(_probes(client)) == expected
        # The first two later reads still wait for an answer, the third not.
        assert bool(coordinator.faults._unanswered_source_keys) is (number < 3)
    summary = coordinator.diagnostics_summary
    with patch(MONOTONIC, return_value=FIRST_READS[-1] + 1):
        assert summary()["fault_source_reads_without_answer"] == 4
        assert summary()["fault_sources_counted_as_waiting"] is False
        assert summary()["fault_sources_waiting"] == len(waiting)
        assert summary()["fault_sources_retry_in_seconds"] == SIX_HOURS
    # Still read, every six hours, and still not waited for.
    last = FIRST_READS[-1]
    for _ in range(3):
        await _cycle(coordinator, clock, last + SIX_HOURS - 5)
        assert len(_probes(client)) == expected
        last += SIX_HOURS
        await _cycle(coordinator, clock, last + 1)
        expected += 1
        assert len(_probes(client)) == expected
        assert set(coordinator._fault_candidates_pending) == waiting
        assert not coordinator.faults._unanswered_source_keys


async def test_the_cloud_load_of_a_source_that_never_answers_stays_bounded(
    hass,
) -> None:
    """P08-F2 B: over three days of cycles every five minutes a source that
    keeps failing is read the discovery, three times in the first seven
    hours and then at most every six hours, never more."""
    cloud = Cloud()
    clock = [1000.0]
    coordinator, _client = await _start(hass, cloud, clock)
    end = 1000.0 + 3 * 86400
    at = 1000.0
    while at < end:
        at += 300.0
        await _cycle(coordinator, clock, at)
    reads = _probe_times(cloud)
    hours = (end - FIRST_READS[-1]) / 3600
    assert len(reads) <= 1 + len(FIRST_READS) + int(hours // 6) + 1
    assert len(reads) >= 1 + len(FIRST_READS) + int(hours // 6) - 1
    gaps = [later - earlier for earlier, later in pairwise(reads)]
    assert all(gap >= 900.0 for gap in gaps)
    assert all(gap >= SIX_HOURS for gap in gaps[3:])


async def test_a_source_answering_after_days_counts_again(hass) -> None:
    """P08-F2 B: a source that answers at one of the six-hourly reads is a
    fault source again, and a later failure starts the delays anew."""
    cloud = Cloud()
    clock = [1000.0]
    coordinator, _client = await _start(hass, cloud, clock)
    for due in FIRST_READS:
        await _cycle(coordinator, clock, due + 1)
    await _cycle(coordinator, clock, FIRST_READS[-1] + SIX_HOURS + 1)
    assert not coordinator.faults._unanswered_source_keys
    cloud.answer = "data"
    await _cycle(coordinator, clock, FIRST_READS[-1] + 2 * SIX_HOURS + 1)
    assert ACTIVE in coordinator.resources
    assert coordinator._fault_candidates_pending == ()
    assert coordinator._fault_candidate_failures == 0
    assert len(coordinator.faults.active_faults) == 1


async def test_a_new_discovery_starts_the_delays_anew(hass) -> None:
    """P08-F2 B: the next discovery (a restart, a firmware change, a rescan)
    reads the sources itself; without an answer the source waits again for
    the three later reads before the local list decides alone."""
    cloud = Cloud()
    clock = [1000.0]
    coordinator, _client = await _start(hass, cloud, clock)
    for due in FIRST_READS:
        await _cycle(coordinator, clock, due + 1)
    assert not coordinator.faults._unanswered_source_keys
    discovered = {item.path: item for item in (NOTIFICATIONS, HEAT_SOURCE)}
    coordinator.resources = {}
    clock[0] = FIRST_READS[-1] + 60
    with (
        patch(DISCOVER, AsyncMock(return_value=discovered)),
        patch(MONOTONIC, side_effect=lambda: clock[0]),
    ):
        coordinator.data = await coordinator._async_update_data()
    assert coordinator._fault_candidate_failures == 1
    assert coordinator.faults._unanswered_source_keys
    assert coordinator._fault_candidates_retry_at == clock[0] + 900.0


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
