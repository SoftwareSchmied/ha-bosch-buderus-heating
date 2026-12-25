"""S-45: the total solar gain of a solar circuit is read directly.

A solar circuit whose directory does not list ``totalSolarGain`` is still
asked for it once per discovery, like its other optional readings; an
answer adds it, a refusal (404 or 403) adds nothing and is not repeated.
No firmware check. Synthetic answers.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.discovery import (
    DiscoveryDiagnostics,
    _optional_children,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Resource,
    ResourceMetadata,
    ResourceReference,
)

SC1 = "/solarCircuits/sc1"
GAIN = f"{SC1}/totalSolarGain"
COLLECTOR = f"{SC1}/collectorTemperature"


def _reading(path: str, value: float, unit: str) -> Resource:
    return Resource(
        path,
        value,
        True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )


def test_every_solar_circuit_asks_for_its_total_gain() -> None:
    assert GAIN in _optional_children(SC1)
    assert "/solarCircuits/sc2/totalSolarGain" in _optional_children(
        "/solarCircuits/sc2"
    )
    # Not below another container.
    assert "/dhwCircuits/dhw1/totalSolarGain" not in _optional_children(
        "/dhwCircuits/dhw1"
    )


def _tree(*, gain: Resource | None) -> dict[str, Resource]:
    resources = {
        "/solarCircuits": Resource(
            "/solarCircuits", references=(ResourceReference(SC1),)
        ),
        # The circuit lists only its collector, never the total gain.
        SC1: Resource(SC1, references=(ResourceReference(COLLECTOR),)),
        COLLECTOR: _reading(COLLECTOR, 47.5, "C"),
    }
    if gain is not None:
        resources[GAIN] = gain
    return resources


def _client(resources: dict[str, Resource], status: int = 404) -> AsyncMock:
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, item, 200, resource=resources[item])
        if item in resources
        else BatchItemResult(gateway, item, status)
        for item in paths
    )
    return client


def _sent(client: AsyncMock) -> list[str]:
    return [
        item
        for request in client.get_resources_bulk.await_args_list
        for item in request.args[1]
    ]


async def test_an_unlisted_total_gain_is_found() -> None:
    client = _client(_tree(gain=_reading(GAIN, 1234.0, "kWh")))
    report = DiscoveryDiagnostics()

    found = await async_discover_resources(
        client, "gateway", roots=("/solarCircuits",), diagnostics=report
    )

    assert _sent(client).count(GAIN) == 1
    assert found[GAIN].value == 1234.0
    assert report.paths[GAIN].discovered


@pytest.mark.parametrize("status", [404, 403])
async def test_a_missing_total_gain_changes_nothing(status: int) -> None:
    client = _client(_tree(gain=None), status)
    report = DiscoveryDiagnostics()

    found = await async_discover_resources(
        client, "gateway", roots=("/solarCircuits",), diagnostics=report
    )

    assert _sent(client).count(GAIN) == 1
    assert GAIN not in found
    # The rest of the circuit stays.
    assert COLLECTOR in found
    assert not report.paths[GAIN].discovered
    client.get_resource.assert_not_awaited()
