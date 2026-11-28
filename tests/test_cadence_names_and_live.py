"""Polling groups of circuit names and live measurements (X79, X91).

A circuit name the gateway reports writable is read again like the program
names (X79), and live measurements whose names carry no polling token (flow,
showers, flue gas, the supply and return of an iCom system) are read every
minute as the entity documentation says (X91). Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
)
from tests.ha_test_helpers import MockConfigEntry


def text(path: str, value: str, *, writable: bool) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=writable),
    )


def number(path: str, value: float, unit: str | None = None) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )


@pytest.mark.parametrize(
    "path", ["/heatingCircuits/hc1/name", "/dhwCircuits/dhw1/name"]
)
def test_a_writable_circuit_name_is_read_like_the_program_names(path) -> None:
    assert poll_group(text(path, "Floor", writable=True)) is PollGroup.CONTROL
    assert poll_group(text(path, "Floor", writable=False)) is PollGroup.STATIC
    program = text("/heatingCircuits/hc1/switchPrograms/nameA", "A", writable=True)
    assert poll_group(program) is PollGroup.CONTROL


@pytest.mark.parametrize(
    "path",
    ["/gateway/name", "/heatSources/hs1/name", "/heatingCircuits/hc1/sub/name"],
)
def test_other_writable_names_keep_their_group(path) -> None:
    assert poll_group(text(path, "x", writable=True)) is PollGroup.STATIC


def coordinator_with(hass, *readings: Resource, device_type: str | None = None):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": ["gateway"]}
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway", device_type=device_type), entry
    )
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in readings}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    coordinator.last_update_success = True
    answers = dict(coordinator.resources)

    async def bulk(gateway, paths):
        return tuple(
            BatchItemResult(gateway, path, 200, answers[path]) for path in paths
        )

    client.get_resources_bulk.side_effect = bulk
    return coordinator, client, answers


async def test_a_name_changed_in_the_app_shows_after_a_cycle(hass) -> None:
    """Real cycle: the writable name is part of the control reads and the
    renamed circuit is published without a reload."""
    path = "/heatingCircuits/hc1/name"
    name = text(path, "Floor", writable=True)
    room = number("/heatingCircuits/hc1/roomtemperature", 20.5, "C")
    coordinator, _client, answers = coordinator_with(hass, name, room)
    coordinator._rebuild_poll_groups()
    assert path in coordinator._paths_by_group[PollGroup.CONTROL]
    answers[path] = replace(name, value="Ground floor")
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data[path].resource.value == "Ground floor"
    await coordinator.async_shutdown()


LIVE = (
    ("/dhwCircuits/dhw1/outTemp", "C"),
    ("/dhwCircuits/dhw1/volumeFlow", "l/min"),
    ("/dhwCircuits/dhw1/numberOfShowersAvailable", None),
    ("/dhwCircuits/dhw1/sensor/waterFlow", "l/min"),
    ("/dhwCircuits/dhw1/sensor/gasFlow", "l/min"),
    ("/dhwCircuits/dhw1/sensor/fanSpeed", "%"),
    ("/system/sensors/temperatures/supply_t1", "C"),
    ("/system/sensors/temperatures/return", "C"),
    ("/system/sensors/temperatures/chimney", "C"),
    ("/heatSources/additionalHeater/flowTemp", "C"),
    ("/ventilation/zone1/sensors/supplyTemp", "C"),
    ("/ventilation/zone1/sensors/exhaustTemp", "C"),
    ("/ventilation/zone1/sensors/extractTemp", "C"),
    ("/ventilation/zone1/sensors/outdoorTemp", "C"),
)


@pytest.mark.parametrize(("path", "unit"), LIVE)
def test_documented_live_values_are_read_every_minute(path, unit) -> None:
    assert poll_group(number(path, 12.0, unit)) is PollGroup.FAST


@pytest.mark.parametrize(
    ("path", "group"),
    [
        # Documented with 15 minutes: the outdoor temperature changes slowly.
        ("/system/sensors/temperatures/outdoor_t1", PollGroup.SLOW),
        ("/dhwCircuits/dhw1/sensor/somethingElse", PollGroup.SLOW),
        ("/dhwCircuits/dhw1/outTempLimit", PollGroup.SLOW),
    ],
)
def test_neighbours_of_the_live_values_keep_their_group(path, group) -> None:
    assert poll_group(number(path, 12.0, "C")) is group


async def test_a_live_flow_is_requested_in_the_minute_cycle(hass) -> None:
    flow = number("/dhwCircuits/dhw1/volumeFlow", 6.5, "l/min")
    coordinator, _client, answers = coordinator_with(hass, flow)
    coordinator._rebuild_poll_groups()
    assert flow.path in coordinator._paths_by_group[PollGroup.FAST]
    assert coordinator.scheduled_interval(flow.path) == (
        True,
        coordinator._poll_intervals[PollGroup.FAST],
    )
    answers[flow.path] = replace(flow, value=7.0)
    await coordinator.async_refresh()
    assert coordinator.data[flow.path].resource.value == 7.0
    await coordinator.async_shutdown()
