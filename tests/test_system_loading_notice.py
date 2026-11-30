"""L-05: a repair notice while the gateway loads or has not detected its system.

Real polling cycles of the coordinator against a small synthetic cloud: the
status and the bus are read with every cycle while the notice stands, the
notice follows the readings, and a completed load searches the plant again
once. Room controllers, iCom gateways and gateways without the paths get no
notice.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
)
from custom_components.bosch_buderus_heating.system_notice import (
    BUS_PATH,
    DATA_PROCESSING_PATH,
    SystemState,
    system_state,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_poll_cycle_limits import Clock

LIVE = "/heatSources/actualModulation"


def _text(path: str, value: str) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


class Cloud:
    def __init__(self, status: str | None, bus: str | None) -> None:
        self.state: dict[str, Resource] = {
            LIVE: Resource(
                LIVE, value=10, has_value=True, metadata=ResourceMetadata("floatValue")
            )
        }
        if status is not None:
            self.state[DATA_PROCESSING_PATH] = _text(DATA_PROCESSING_PATH, status)
        if bus is not None:
            self.state[BUS_PATH] = _text(BUS_PATH, bus)
        self.requests: list[tuple[str, ...]] = []

    async def bulk(self, gateway, paths, **_kwargs):
        self.requests.append(tuple(paths))
        return tuple(
            BatchItemResult(gateway, path, 200, resource=self.state[path])
            for path in paths
        )

    def set(self, path: str, value: str) -> None:
        self.state[path] = _text(path, value)


def _plant(
    hass: HomeAssistant,
    cloud: Cloud,
    *,
    device_type: str | None = "MX300",
) -> BoschBuderusDataUpdateCoordinator:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type=device_type), entry
    )
    resources = dict(cloud.state)
    coordinator.resources = dict(resources)
    coordinator.data = {
        path: ResourceSnapshot(resource, True, datetime.now(UTC))
        for path, resource in resources.items()
    }
    groups: dict[PollGroup, tuple[str, ...]] = {}
    for path, resource in resources.items():
        group = poll_group(resource)
        groups[group] = (*groups.get(group, ()), path)
    coordinator._paths_by_group = {
        group: paths
        for group, paths in groups.items()
        if group in coordinator._poll_intervals
    }
    coordinator.last_update_success = True
    return coordinator


def _notices(hass: HomeAssistant) -> set[str]:
    return {
        issue.translation_key
        for issue in ir.async_get(hass).issues.values()
        if issue.domain == DOMAIN
        and issue.translation_key in ("system_loading", "system_not_detected")
    }


async def _cycle(coordinator, cloud, clock) -> set[str]:
    """One regular cycle a minute later; the paths it read."""
    clock.now += 60.0
    before = len(cloud.requests)
    await coordinator.async_refresh()
    return {path for chunk in cloud.requests[before:] for path in chunk}


@pytest.fixture
def clock():
    clock = Clock()
    with patch.object(coordinator_module, "monotonic", clock):
        yield clock


def test_the_status_is_static_and_the_bus_slow_by_default() -> None:
    assert poll_group(_text(DATA_PROCESSING_PATH, "x")) is PollGroup.STATIC
    assert poll_group(_text(BUS_PATH, "EMS2_0")) is not PollGroup.FAST


async def test_loading_shows_the_notice_and_reads_the_status_every_minute(
    hass: HomeAssistant, clock: Clock
) -> None:
    cloud = Cloud("processing", "EMS2_0")
    coordinator = _plant(hass, cloud)
    await coordinator.async_refresh()
    assert _notices(hass) == {"system_loading"}
    for _ in range(3):
        read = await _cycle(coordinator, cloud, clock)
        assert {DATA_PROCESSING_PATH, BUS_PATH} <= read
    assert _notices(hass) == {"system_loading"}

    # Loaded: the notice goes, the plant is searched again once, and the
    # status is static again.
    cloud.set(DATA_PROCESSING_PATH, "Completed")
    with patch.object(coordinator, "request_rescan") as rescan:
        read = await _cycle(coordinator, cloud, clock)
        assert DATA_PROCESSING_PATH in read
        assert _notices(hass) == set()
        rescan.assert_called_once()
        read = await _cycle(coordinator, cloud, clock)
        read |= await _cycle(coordinator, cloud, clock)
        rescan.assert_called_once()
    assert DATA_PROCESSING_PATH not in read
    assert BUS_PATH not in read


@pytest.mark.parametrize("bus", ["No_Bus", "Detecting", "detecting"])
async def test_no_bus_says_not_detected_before_loading(
    hass: HomeAssistant, clock: Clock, bus: str
) -> None:
    cloud = Cloud("processing", bus)
    coordinator = _plant(hass, cloud)
    await coordinator.async_refresh()
    assert _notices(hass) == {"system_not_detected"}
    read = await _cycle(coordinator, cloud, clock)
    assert {DATA_PROCESSING_PATH, BUS_PATH} <= read
    # The bus is found: the loading notice takes its place.
    cloud.set(BUS_PATH, "EMS2_0")
    await _cycle(coordinator, cloud, clock)
    assert _notices(hass) == {"system_loading"}
    cloud.set(DATA_PROCESSING_PATH, "completed")
    await _cycle(coordinator, cloud, clock)
    assert _notices(hass) == set()


@pytest.mark.parametrize(
    ("status", "bus", "device_type"),
    [
        # A room controller and an iCom gateway keep their own handling.
        ("processing", "No_Bus", "rrc2"),
        ("processing", "No_Bus", "icom"),
        # An empty status says nothing; a known bus is no notice.
        ("", "EMS2_0", "MX300"),
        ("completed", "EMS2_0", "MX300"),
        # A gateway without the paths.
        (None, None, "MX300"),
    ],
)
async def test_no_notice_where_it_does_not_apply(
    hass: HomeAssistant, clock: Clock, status, bus, device_type
) -> None:
    cloud = Cloud(status, bus)
    coordinator = _plant(hass, cloud, device_type=device_type)
    await coordinator.async_refresh()
    read = await _cycle(coordinator, cloud, clock)
    assert _notices(hass) == set()
    assert DATA_PROCESSING_PATH not in read


@pytest.mark.parametrize(
    ("status", "bus", "expected"),
    [
        ("processing", "EMS2_0", SystemState(loading=True)),
        ("COMPLETED", "EMS2_0", SystemState(completed=True)),
        (" ", "No_Bus", SystemState(not_detected=True)),
        (None, "Detecting", SystemState(not_detected=True)),
        (None, None, SystemState()),
    ],
)
def test_the_state_of_the_readings(status, bus, expected) -> None:
    readings = {}
    if status is not None:
        readings[DATA_PROCESSING_PATH] = _text(DATA_PROCESSING_PATH, status)
    if bus is not None:
        readings[BUS_PATH] = _text(BUS_PATH, bus)
    assert system_state(readings) == expected


@pytest.mark.parametrize(
    ("bus", "notice"),
    [("No_Bus", "system_not_detected"), ("EMS2_0", "system_loading")],
)
async def test_unloading_the_entry_ends_the_notice(
    hass: HomeAssistant, clock: Clock, bus: str, notice: str
) -> None:
    """Disabling or removing the connection unloads the entry: its notice goes
    with it, and a reload that still finds the system loading shows it again."""
    from unittest.mock import MagicMock

    from custom_components.bosch_buderus_heating import async_unload_entry
    from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry

    cloud = Cloud("processing", bus)
    coordinator = _plant(hass, cloud)
    await coordinator.async_refresh()
    await _cycle(coordinator, cloud, clock)
    assert _notices(hass) == {notice}

    entry = coordinator.config_entry
    entry.runtime_data = MagicMock(spec=ManagedEntry)
    entry.runtime_data.unload = AsyncMock(return_value=True)
    assert await async_unload_entry(hass, entry)
    assert _notices(hass) == set()

    again = _plant(hass, cloud)
    await again.async_refresh()
    assert _notices(hass) == {notice}
