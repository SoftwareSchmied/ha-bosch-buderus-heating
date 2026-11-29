"""Readings whose answer could not be read (X92, X78)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from custom_components.bosch_buderus_heating.coordinator import (
    _error_category,
    _result_category,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    InvalidPayload,
    ResourceOmitted,
    ServiceUnavailable,
)
from tests.test_validity import RETURN, _polling, _sensor_for, _temperature

MODULATION = "/heatSources/actualModulation"


def _unreadable(path: str = RETURN) -> BatchItemResult:
    """An item of an answered bulk read: status 200, data it cannot read."""
    return BatchItemResult(
        "gateway-one",
        path,
        200,
        error=InvalidPayload("Bulk item did not contain a gateway response"),
        server_status=200,
    )


def _answered(path: str = MODULATION) -> BatchItemResult:
    return BatchItemResult(
        "gateway-one", path, 200, resource=_temperature(path, 12.0)
    )


def test_categories_of_unreadable_data() -> None:
    """X92: never "success" or "http_200" for an answer without a value."""
    unreadable = InvalidPayload("unreadable")
    assert _result_category(unreadable, 200) == "malformed"
    assert _result_category(unreadable, None) == "malformed"
    assert _result_category(ResourceOmitted("left out"), None) == "malformed"
    assert _result_category(None, 200) == "success"
    assert _error_category(unreadable, 200) == "malformed"
    assert _error_category(unreadable, None) == "malformed"
    # A reading the answer left out keeps its own category (no answer).
    assert _error_category(ResourceOmitted("left out"), None) == "resourceomitted"
    assert _error_category(None, 404) == "http_404"


async def test_an_unreadable_item_is_reported_as_malformed_and_ends_the_value(
    hass,
) -> None:
    """X92 (decision A): the value ends at once like before; the diagnostics
    no longer count the answer as a success."""
    coordinator, client = _polling(
        hass, _temperature(RETURN), _temperature(MODULATION)
    )
    sensor = _sensor_for(coordinator, RETURN)
    client.get_resources_bulk.return_value = (_unreadable(), _answered())
    client.get_resource.side_effect = InvalidPayload("still unreadable")
    await coordinator.async_refresh()

    metrics = coordinator.capability_metrics(RETURN)
    assert metrics["successful"] == 0
    assert metrics["success_rate_percent"] == 0.0
    assert metrics["last_result"] == "malformed"
    assert set(metrics["results"]) == {"malformed"}
    stored = coordinator.data[RETURN]
    assert stored.last_error_category == "malformed"
    assert stored.ended and not sensor.available
    assert coordinator.capability_metrics(MODULATION)["last_result"] == "success"


def _bulk(unreadable: set[str]):
    def read(gateway_id, paths, *args, **kwargs):
        return tuple(
            _unreadable(path) if path in unreadable else _answered(path)
            for path in paths
        )

    return read


def _requested(client, path: str) -> int:
    return sum(path in call.args[1] for call in client.get_resources_bulk.await_args_list)


async def _cycles(coordinator, clock: list[float], count: int, step: float = 61.0):
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.monotonic",
        side_effect=lambda: clock[0],
    ):
        for _ in range(count):
            await coordinator.async_refresh()
            clock[0] += step


async def test_a_reading_that_stays_unreadable_waits_after_three_cycles(hass) -> None:
    """X78: no single read in every cycle for a reading whose answers keep
    giving no readable value; paused like a gateway timeout, then read again."""
    coordinator, client = _polling(
        hass, _temperature(RETURN), _temperature(MODULATION)
    )
    client.get_resources_bulk.side_effect = _bulk({RETURN})
    client.get_resource.side_effect = InvalidPayload("still unreadable")
    clock = [1000.0]
    await _cycles(coordinator, clock, 2)
    assert client.get_resource.await_count == 2
    assert coordinator.diagnostics_summary()["malformed_reading_pauses"] == 0
    await _cycles(coordinator, clock, 1)
    assert client.get_resource.await_count == 3
    assert coordinator.diagnostics_summary()["malformed_reading_pauses"] == 1
    paused_until = coordinator._negative_until[RETURN]
    assert paused_until == pytest.approx(clock[0] - 61.0 + 900.0)

    # Ten more minutes: neither the bulk read nor a single read asks for it.
    requested = _requested(client, RETURN)
    await _cycles(coordinator, clock, 10)
    assert client.get_resource.await_count == 3
    assert _requested(client, RETURN) == requested
    assert _requested(client, MODULATION) > requested

    # After the pause it is read again; a readable answer ends the series.
    clock[0] = paused_until + 1.0
    client.get_resources_bulk.side_effect = _bulk(set())
    await _cycles(coordinator, clock, 1)
    assert coordinator.data[RETURN].available
    assert RETURN not in coordinator._malformed_streak
    assert coordinator.diagnostics_summary()["malformed_reading_pauses"] == 1


async def test_a_readable_answer_in_between_starts_the_count_again(hass) -> None:
    """X78: only cycles in a row count, and a single read that gives the
    value counts as an answer."""
    coordinator, client = _polling(
        hass, _temperature(RETURN), _temperature(MODULATION)
    )
    client.get_resources_bulk.side_effect = _bulk({RETURN})
    client.get_resource.side_effect = InvalidPayload("still unreadable")
    clock = [1000.0]
    await _cycles(coordinator, clock, 2)
    # The single read recovers the value once.
    client.get_resource.side_effect = None
    client.get_resource.return_value = _temperature(RETURN, 31.0)
    await _cycles(coordinator, clock, 1)
    assert coordinator.data[RETURN].available
    client.get_resource.side_effect = InvalidPayload("still unreadable")
    await _cycles(coordinator, clock, 2)
    assert RETURN not in coordinator._negative_until
    assert client.get_resource.await_count == 5
    await _cycles(coordinator, clock, 1)
    assert RETURN in coordinator._negative_until


async def test_a_reading_left_out_of_every_answer_waits_as_well(hass) -> None:
    """X78: a reading the bulk answer keeps leaving out (no single value
    either) is paused the same way."""
    coordinator, client = _polling(
        hass, _temperature(RETURN), _temperature(MODULATION)
    )

    def read(gateway_id, paths, *args, **kwargs):
        return tuple(
            BatchItemResult(
                "gateway-one", path, None, error=ResourceOmitted("left out")
            )
            if path == RETURN
            else _answered(path)
            for path in paths
        )

    client.get_resources_bulk.side_effect = read
    client.get_resource.side_effect = InvalidPayload("still unreadable")
    clock = [1000.0]
    await _cycles(coordinator, clock, 3)
    assert RETURN in coordinator._negative_until
    assert client.get_resource.await_count == 3


async def test_a_server_error_item_does_not_count_as_unreadable(hass) -> None:
    """X78: only data that cannot be read counts; HTTP 500 keeps its own
    series (P21.6)."""
    coordinator, client = _polling(
        hass, _temperature(RETURN), _temperature(MODULATION)
    )

    def read(gateway_id, paths, *args, **kwargs):
        return tuple(
            BatchItemResult(
                "gateway-one",
                path,
                502,
                error=ServiceUnavailable(502),
                server_status=502,
            )
            if path == RETURN
            else _answered(path)
            for path in paths
        )

    client.get_resources_bulk.side_effect = read
    client.get_resource.side_effect = ServiceUnavailable(502)
    clock = [1000.0]
    await _cycles(coordinator, clock, 4)
    assert RETURN not in coordinator._malformed_streak
    assert coordinator.diagnostics_summary()["malformed_reading_pauses"] == 0
