"""Readings whose answer could not be read (X92, X78)."""

from __future__ import annotations

from custom_components.bosch_buderus_heating.coordinator import (
    _error_category,
    _result_category,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    InvalidPayload,
    ResourceOmitted,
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
