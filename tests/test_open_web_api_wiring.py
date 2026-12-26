"""OA-5a: the wiring of the discovery of the Open Web API (OA-5b) into the
provider, the connection and the coordinator: the subset of each discovery
request (RV-OA-5b W2), a fresh run after a firmware change or on request
(K3), the read plan computed once more with the real paths per group (K4),
the positive list in the poll and in the search for missing parts, the
origin of the stored descriptions and the daily hold of the descriptions
the Open Web API does not offer (INV-34, entity part of OA-I-23).

Simulated Open Web API (tests/helpers/open_web_api_server.py, values
synthetic, real HTTP on 127.0.0.1) and the anonymized plant of
tests/test_cloud_outages_plant.py; nothing reaches the Open Web API, a cloud
or a heating.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.discovery_inventory import (
    MAX_AGE,
    ORIGIN_OPEN_WEB_API,
    DiscoveryInventory,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    HOLD_SECONDS,
    OpenWebApiCoordinator,
)
from custom_components.bosch_buderus_heating.open_web_api.client import GatewayKind
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    ASSUMED_SHAPE,
    CORE_ROOTS,
    PART_PREFIX,
    DiscoveryResult,
    OpenWebApiDiscovery,
    PlantShape,
    core_subset,
    needs_rebuild,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    PointTError,
    RequestDeferred,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import open_web_api_read_plan
from custom_components.bosch_buderus_heating.request_gate import Level, Subset
from tests.helpers.open_web_api_server import SimulatedOpenWebApi
from tests.test_cloud_polling_plan import Clock
from tests.test_managed_open_web_api import _connection, _runtime
from tests.test_open_web_api_discovery import (
    CATALOG,
    SERIES_PATHS,
    MemoryProgress,
    described,
)
from tests.test_open_web_api_provider import build
from tests.test_open_web_api_read_cycle import owa_plant
from tests.test_request_gate import known

pytestmark = pytest.mark.usefixtures("socket_enabled")


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


O_PLAN = open_web_api_read_plan("standard", local=False)
SETPOINT = "/heatingCircuits/hc1/currentRoomSetpoint"
APP_ONLY = "/heatingCircuits/hc1/appOnlyReading"
GATEWAY = "100000001"


class LowLevel:
    """The provider while the gate stands at level low: the header shows
    little left before each request (the simulator's answers would raise it
    again). Records each request with its subset and whether it left."""

    def __init__(self, provider: Any, gateway_id: str) -> None:
        self.provider = provider
        self.gateway_id = gateway_id
        self.asked: list[tuple[tuple[str, ...], Subset, bool]] = []

    async def _ask(self, paths: tuple[str, ...], subset: Subset, send: Any) -> Any:
        known(self.provider._gate, 220, self.gateway_id)
        assert self.provider._gate.level(self.gateway_id) is Level.LOW
        try:
            answer = await send()
        except RequestDeferred:
            self.asked.append((paths, subset, False))
            raise
        self.asked.append((paths, subset, True))
        return answer

    async def get_resource(self, gateway_id: str, path: str, **kw: Any) -> Any:
        return await self._ask(
            (path,),
            kw.get("subset", Subset.ALL),
            lambda: self.provider.get_resource(gateway_id, path, **kw),
        )

    async def query(self, gateway_id: str, paths: Any, **kw: Any) -> Any:
        return await self._ask(
            tuple(paths),
            kw.get("subset", Subset.ALL),
            lambda: self.provider.query(gateway_id, paths, **kw),
        )


async def test_oa_5a_s13_discovery_in_level_low_finishes_the_core_parts(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-5a-S13 (RV-OA-5b W2): in level low the discovery asks basicInfo,
    the ID folders and the parts under the core roots with subset core and
    finishes them; the first request of the rest (subset all) is deferred
    without leaving, the run ends deferred and goes on later."""
    sim = open_web_api
    provider = build(sim, session)
    gateway = sim.gateway.gateway_id
    reader = LowLevel(provider, gateway)
    progress = MemoryProgress()
    discovery = OpenWebApiDiscovery(
        reader,
        CATALOG,
        gateway,
        progress,
        series_paths=SERIES_PATHS,
        wall_clock=sim.clock.time,
    )
    result = await discovery.async_run()
    assert result.state == "deferred"
    sent = [(paths, subset) for paths, subset, left in reader.asked if left]
    held = [(paths, subset) for paths, subset, left in reader.asked if not left]
    assert sent and all(subset is Subset.CORE for _paths, subset in sent)
    # basicInfo, the ID folders and leaves under the core roots only.
    assert any(core_subset(paths) is Subset.CORE for paths, _subset in sent)
    assert core_subset(held[0][0]) is Subset.ALL
    assert held == [(held[0][0], Subset.ALL)]
    parts = [item.removeprefix(PART_PREFIX) for item in progress.done]
    parts = [item for item in parts if item.startswith("/")]
    assert parts and all("/" + part.split("/")[1] in CORE_ROOTS for part in parts)
    assert core_subset(["/recordings/x"]) is Subset.ALL
    assert core_subset(["/system/basicInfo", "/heatingCircuits"]) is Subset.CORE


def test_oa_5a_s14_the_plan_is_rebuilt_once_with_the_real_paths() -> None:
    """OA-5a-S14 (RV-OA-5b K4, plan 3.11): after the first complete
    discovery the plan is computed once more when the paths per group or
    the circuits differ from those it was built with; later discoveries do
    not change it again; equal counts change nothing."""
    built = Counter({PollGroup.FAST: 20, PollGroup.CONTROL: 10})
    assert needs_rebuild(ASSUMED_SHAPE, None, built_counts=built, counts=built + built)
    assert not needs_rebuild(
        ASSUMED_SHAPE,
        ASSUMED_SHAPE,
        built_counts=built,
        counts=Counter({**built, PollGroup.SLOW: 0}),
    )
    assert needs_rebuild(ASSUMED_SHAPE, PlantShape(1, 1))
    coordinator = object.__new__(OpenWebApiCoordinator)
    rebuilt = open_web_api_read_plan("cloud_friendly", local=False)
    source = SimpleNamespace(read_plan=Mock(return_value=rebuilt))
    coordinator.__dict__.update(
        _plan_rebuilt=False,
        _built_counts=Counter(),
        _owa_source=source,
        _plan=O_PLAN,
        gateway=Gateway(GATEWAY),
        offered_path=lambda path: path != APP_ONLY,
        rebuild_read_plan=Mock(),
    )
    resources = {SETPOINT: described(SETPOINT, "C"), APP_ONLY: described(APP_ONLY, "")}
    coordinator._plan_after_discovery(resources, PlantShape(1, 0))
    coordinator.rebuild_read_plan.assert_called_once_with(rebuilt)
    ((_gateway, counts), _kw) = source.read_plan.call_args
    assert sum(counts.values()) == 1  # the path outside the positive list not
    assert coordinator.plan_for(None) is rebuilt
    coordinator._plan_after_discovery({**resources, "/x/y": resources[SETPOINT]}, None)
    assert coordinator.rebuild_read_plan.call_count == 1


async def test_oa_5a_s15_the_coordinator_applies_a_rebuilt_plan(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S15: a rebuilt plan sets the intervals, the hold and the plan
    of the read cycle of the running coordinator."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, _cloud, _sent):
        slower = open_web_api_read_plan("cloud_friendly", local=False)
        coordinator.rebuild_read_plan(slower)
        assert coordinator.read_plan is slower
        assert coordinator.read_cycle.plan is slower
        assert coordinator._poll_intervals == dict(slower.intervals)
        assert coordinator.cloud_hold.cycles == slower.hold_cycles
        assert coordinator.cloud_hold.max_seconds == slower.hold_max.total_seconds()
        await coordinator.async_shutdown()


async def test_oa_5a_s16_firmware_and_request_start_the_discovery_anew(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S16 (RV-OA-5b K3): the discovery after a firmware change and the
    requested one run fresh (a finished discovery would answer not due);
    the Open Web API coordinator hands it to its discovery, a deferred run is
    no result and a failed one an error."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, _cloud, _sent):
        with patch.object(
            coordinator,
            "_async_discover_data",
            AsyncMock(side_effect=UpdateFailed("no")),
        ) as discover:
            await coordinator._async_rescan()
            await coordinator._async_firmware_discovery()
        assert [call.kwargs.get("fresh") for call in discover.call_args_list] == [
            True,
            True,
        ]
        await coordinator.async_shutdown()
    owa = object.__new__(OpenWebApiCoordinator)
    inventory = Mock(resources=Mock(return_value={SETPOINT: described(SETPOINT, "C")}))
    discovery = Mock(
        async_run=AsyncMock(return_value=DiscoveryResult("not_due", shape=None))
    )
    owa.__dict__.update(
        _discovery=discovery, inventory=inventory, gateway=Gateway(GATEWAY)
    )
    assert set(await owa._discover_resources(fresh=True)) == {SETPOINT}
    discovery.async_run.assert_awaited_once_with(fresh=True)
    assert await owa._discover_resources(rediscovery=True) == {}
    discovery.async_run.return_value = DiscoveryResult("deferred")
    with pytest.raises(RequestDeferred):
        await owa._discover_resources()
    discovery.async_run.return_value = DiscoveryResult("failed", reason="incomplete")
    with pytest.raises(PointTError):
        await owa._discover_resources()


async def test_oa_5a_s17_a_path_outside_the_positive_list_is_never_polled(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S17 (plan 3.11): a stored description the Open Web API does not
    offer stays a resource (its entity exists) but is in no poll group, and
    no search series starts for it; the descriptions this coordinator
    stores carry its origin."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, _cloud, _sent):
        paths = sorted(coordinator.resources)
        coordinator._rebuild_poll_groups()
        everything = {
            path for group in coordinator._paths_by_group.values() for path in group
        }
        unoffered = sorted(everything)[0]
        coordinator.offered_path = lambda path: path != unoffered
        coordinator._rebuild_poll_groups()
        polled = {
            path for group in coordinator._paths_by_group.values() for path in group
        }
        assert unoffered in coordinator.resources and unoffered not in polled
        assert polled == everything - {unoffered}
        other = next(path for path in paths if path != unoffered)
        recovery = coordinator.discovery_recovery
        recovery.plan(
            {unoffered: "http_404", other: "http_404"},
            len(paths),
            clock.now,
            announce=False,
            offered=coordinator.offered_path,
        )
        assert set(recovery.missing) == {other}
        await coordinator.async_shutdown()
    assert OpenWebApiCoordinator.inventory_origin == ORIGIN_OPEN_WEB_API


async def test_oa_i23_no_entity_is_restored_after_31_days_under_the_open_web_api(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """OA-I-23 (entity part, INV-34, M-54): the coordinator of the Open Web
    API holds the stored descriptions of the paths it does not offer once a
    day for the plant's registered entities; after 31 days they are still
    in the inventory a reload starts its entities from (no entry restored),
    a description without an entity ages."""
    entry = SimpleNamespace(entry_id="entry-1")
    registry = er.async_get(hass)
    config_entry = Mock(entry_id="entry-1")
    for path in (SETPOINT, APP_ONLY):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{GATEWAY}:{path.removeprefix('/').replace('/', ':')}",
        )
    entries = list(registry.entities.values())
    inventory = DiscoveryInventory(hass, entry.entry_id)
    gateway = Gateway(GATEWAY)
    orphan = "/heatingCircuits/hc1/noEntity"
    inventory.record(
        gateway,
        {
            SETPOINT: described(SETPOINT, "C"),
            APP_ONLY: described(APP_ONLY, ""),
            orphan: described(orphan, ""),
        },
    )
    coordinator = object.__new__(OpenWebApiCoordinator)
    coordinator.__dict__.update(
        inventory=inventory,
        offered_path=lambda path: path == SETPOINT,
        gateway=gateway,
        hass=hass,
        _config_entry=config_entry,
        _held_at=None,
    )
    with patch(
        "custom_components.bosch_buderus_heating.managed_open_web_api."
        "er.async_entries_for_config_entry",
        return_value=entries,
    ):
        now = 1_000_000.0
        for _day in range(31):
            freezer.tick(timedelta(days=1))
            now += HOLD_SECONDS
            inventory.record(
                gateway,
                {SETPOINT: described(SETPOINT, "K")},
                origin=ORIGIN_OPEN_WEB_API,
            )
            assert coordinator._hold_unoffered(now) == (APP_ONLY,)
            assert coordinator._hold_unoffered(now + 60) == ()  # once a day
    kept = inventory.resources(GATEWAY)
    assert set(kept) == {SETPOINT, APP_ONLY}
    assert orphan not in kept and timedelta(days=31) > MAX_AGE


def test_oa_5a_s18_the_connection_builds_the_discovery_of_a_gateway() -> None:
    """OA-5a-S18: the connection builds the discovery of a gateway with the
    positive list of its type, its progress in the store of the request gate
    per key epoch, what it finds stored with the origin of the Open Web API
    and the end of a search handed to the provider; without catalogs (not
    connected) there is none."""
    hass = Mock()
    connection = _connection(_runtime(), hass)
    gateway = Gateway(GATEWAY, device_type="k40")
    inventory = Mock()
    assert connection.discovery(gateway, inventory) is None
    connection.catalogs = {GatewayKind.K40: CATALOG}
    provider = Mock()
    connection.provider = provider
    with patch(
        "custom_components.bosch_buderus_heating.managed_open_web_api.gate_store"
    ) as store:
        discovery = connection.discovery(gateway, inventory)
    assert isinstance(discovery, OpenWebApiDiscovery)
    assert connection.catalog(Gateway(GATEWAY, device_type="something")) is CATALOG
    discovery._progress.load()
    store.return_value.discovery_progress.assert_called_once_with(
        "entry-1", "owa", connection._epoch, GATEWAY
    )
    discovery._on_found({SETPOINT: described(SETPOINT, "C")})
    inventory.record.assert_called_once()
    assert inventory.record.call_args.kwargs == {"origin": ORIGIN_OPEN_WEB_API}
    discovery._note_search(True)
    provider.note_search.assert_called_once_with(GATEWAY, all_not_found=True)
    assert discovery._series_paths >= SERIES_PATHS
