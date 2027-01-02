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

import asyncio
import contextlib
import gc
from collections import Counter
from collections.abc import AsyncIterator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast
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
    QUOTA_REBUILD_SECONDS,
    REBUILD_DISCOVERY,
    REBUILD_LOCAL_READINGS,
    REBUILD_QUOTA,
    OpenWebApiCoordinator,
    OpenWebApiSource,
    registered_paths,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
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
from custom_components.bosch_buderus_heating.platform_gate import PlatformGate
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    PointTError,
    RequestDeferred,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import open_web_api_read_plan
from custom_components.bosch_buderus_heating.request_gate import (
    HeldBack,
    Level,
    RequestGate,
    Subset,
)
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.sensor import (
    build_sensor_descriptions,
    sensor_unique_suffix,
)
from tests.helpers.fake_clock import SteadyClock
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
from tests.test_request_gate import ACCESS, POLICY, known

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
    """OA-5a-S14 (RV-OA-5b K4, RV-OA-5a W5): after a complete discovery the
    plan is computed again when the paths per group (counted by the source,
    as for a start) or the circuits differ from those it was built with: the
    source starts anew after the cycle, once. Later discoveries of the same
    source change nothing then; equal counts change nothing, but a later run
    with other counts (RV-OA-LL round 18 F-2: the parts a wave left open,
    found by the search of missing parts) starts the source anew."""
    built = Counter({PollGroup.FAST: 20, PollGroup.CONTROL: 10})
    assert needs_rebuild(ASSUMED_SHAPE, None, built_counts=built, counts=built + built)
    assert not needs_rebuild(
        ASSUMED_SHAPE,
        ASSUMED_SHAPE,
        built_counts=built,
        counts=Counter({**built, PollGroup.SLOW: 0}),
    )
    assert needs_rebuild(ASSUMED_SHAPE, PlantShape(1, 1))
    coordinator, source = _follower(quota=1000)
    coordinator._built_counts = Counter()
    source.plan_counts.return_value = Counter({PollGroup.FAST: 1})
    resources = {SETPOINT: described(SETPOINT, "C"), APP_ONLY: described(APP_ONLY, "")}
    coordinator._plan_after_discovery(resources, PlantShape(1, 0))
    source.plan_counts.assert_called_once_with(coordinator.gateway, resources)
    source.rebuild_read_plan.assert_not_called()  # not within the cycle
    assert coordinator._follow_plan(now=0.0) == REBUILD_DISCOVERY
    source.rebuild_read_plan.assert_called_once_with(REBUILD_DISCOVERY)
    coordinator._plan_after_discovery({**resources, "/x/y": resources[SETPOINT]}, None)
    assert source.plan_counts.call_count == 1  # a later discovery counts nothing
    assert coordinator._follow_plan(now=1.0) is None
    assert source.rebuild_read_plan.call_count == 1
    same, source = _follower(quota=1000)
    same._built_counts = Counter({PollGroup.FAST: 1})
    source.plan_counts.return_value = Counter({PollGroup.FAST: 1})
    same._plan_after_discovery(resources, PlantShape(1, 0))
    assert same._follow_plan(now=0.0) is None
    source.plan_counts.return_value = Counter({PollGroup.FAST: 1, PollGroup.SLOW: 2})
    same._plan_after_discovery(resources, PlantShape(1, 0))
    assert same._follow_plan(now=1.0) == REBUILD_DISCOVERY


def _follower(quota: int) -> tuple[OpenWebApiCoordinator, Any]:
    """An Open Web API coordinator with its source for the plan checks only:
    its plan was built with q = ``quota``."""
    coordinator = object.__new__(OpenWebApiCoordinator)
    source = SimpleNamespace(
        plan_counts=Mock(),
        rebuild_read_plan=Mock(return_value=True),
        connection=SimpleNamespace(quota=Mock(return_value=quota)),
        local_skipped=Mock(return_value=frozenset()),  # O: none (OA-5a-N4)
    )
    coordinator.__dict__.update(
        _built_skipped=frozenset(),
        _local_since=None,
        _local_pending=False,
        _local_known_since=None,
        _built_counts=Counter(),
        _owa_source=source,
        _plan=O_PLAN,
        _plan_quota=quota,
        _rebuild_reason=None,
        _quota_since=None,
        _rebuild_asked=False,
        gateway=Gateway(GATEWAY),
    )
    return coordinator, source


def test_oa_u35_q_other_than_the_plans_for_a_day_starts_the_source_anew() -> None:
    """OA-U-35 (RV-OA-5a W5): q of the gateway other than the plan's (here
    halved) for 24 h starts the source anew once, so its new coordinator
    computes the plan with the new q (tests/test_open_web_api_source.py
    S10: intervals at least as long); a q back within the day resets the
    wait; a start the runtime cannot take now is asked for again."""
    coordinator, source = _follower(quota=1000)
    connection = source.connection
    connection.quota.return_value = 500
    assert coordinator._follow_plan(now=0.0) is None
    assert coordinator._follow_plan(now=QUOTA_REBUILD_SECONDS - 1) is None
    connection.quota.return_value = 1000
    assert coordinator._follow_plan(now=QUOTA_REBUILD_SECONDS) is None
    connection.quota.return_value = 500
    assert coordinator._follow_plan(now=QUOTA_REBUILD_SECONDS + 1) is None
    source.rebuild_read_plan.return_value = False
    assert coordinator._follow_plan(now=2 * QUOTA_REBUILD_SECONDS + 1) is None
    source.rebuild_read_plan.return_value = True
    assert coordinator._follow_plan(now=2 * QUOTA_REBUILD_SECONDS + 2) == REBUILD_QUOTA
    assert coordinator._follow_plan(now=3 * QUOTA_REBUILD_SECONDS) is None
    assert [call.args for call in source.rebuild_read_plan.call_args_list] == [
        (REBUILD_QUOTA,),
        (REBUILD_QUOTA,),
    ]


def test_oa_5a_s15_a_new_plan_is_a_new_start_of_the_source() -> None:
    """OA-5a-S15 (RV-OA-5a W5): the one way to a new plan is a new start of
    the source of the binding (``rebuild_read_plan`` of the connection, also
    the hook for a change between O and OL): after the running cycle the
    runtime restarts the published source; without one, after the access was
    closed or when the source changed meanwhile, nothing starts."""
    runtime = _runtime()
    context = object()
    runtime.source_context = Mock(return_value=context)
    runtime.restart_source = Mock()
    runtime.source_data = Mock(return_value=None)
    hass = Mock()
    connection = _connection(runtime, hass)
    assert connection.rebuild_read_plan("plant-1", REBUILD_LOCAL_READINGS)
    runtime.restart_source.assert_not_called()  # after the running cycle
    (restart,) = hass.loop.call_soon.call_args.args
    restart()
    # K-4 (OA-5a-N4): the view stays shown until the new source publishes.
    runtime.restart_source.assert_called_once_with(context, keep_view=True)
    assert connection.rebuild_read_plan("plant-1", REBUILD_QUOTA)
    runtime.source_context.return_value = object()  # another source meanwhile
    hass.loop.call_soon.call_args.args[0]()
    assert runtime.restart_source.call_count == 1
    runtime.source_context.return_value = None
    assert not connection.rebuild_read_plan("plant-1", REBUILD_QUOTA)
    runtime.source_context.return_value = context
    connection._closed = True
    assert not connection.rebuild_read_plan("plant-1", REBUILD_QUOTA)
    source = object.__new__(OpenWebApiSource)
    source.connection, source.binding_id = Mock(), "plant-1"
    source.rebuild_read_plan(REBUILD_DISCOVERY)
    source.connection.rebuild_read_plan.assert_called_once_with(
        "plant-1", REBUILD_DISCOVERY
    )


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
    inventory = Mock(
        resources=Mock(return_value={SETPOINT: described(SETPOINT, "C")}),
        refused=Mock(return_value={}),
    )
    discovery = Mock(
        async_run=AsyncMock(return_value=DiscoveryResult("not_due", shape=None)),
        open_paths=Mock(return_value=()),
    )
    owa.__dict__.update(
        _discovery=discovery, inventory=inventory, gateway=Gateway(GATEWAY), hass=hass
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


async def test_oa_i23_every_form_of_unique_id_holds_its_path(
    hass: HomeAssistant,
) -> None:
    """OA-I-23 (INV-34, RV-OA-5a-2 W2): the paths held for the plant's
    registered entities come from the unique IDs the platforms make from
    their real descriptions (resources of a captured plant): a sensor of a
    reading, a sensor of a part of a value (``…:<subkey>``), a sensor under
    its legacy key (``gateway:<key>``) and the controls of the number and
    select platforms (``<key>:control``). A stored path without an entity
    is not held."""
    from tests.test_cloud_polling_plan import _capture

    resources = _capture()
    sensors = build_sensor_descriptions(resources)
    plain = next(
        d
        for d in sensors
        if d.value_key is None and "gateway:" not in (sensor_unique_suffix(d))
    )
    part = next(d for d in sensors if d.value_key is not None)
    legacy = next(d for d in sensors if sensor_unique_suffix(d).startswith("gateway:"))
    number = build_number_descriptions(resources)[0]
    select = build_select_descriptions(resources)[0]
    entry = Mock(entry_id="entry-1")
    registry = er.async_get(hass)
    unique_ids = {
        plain.resource_path: sensor_unique_suffix(plain),
        part.resource_path: sensor_unique_suffix(part),
        legacy.resource_path: sensor_unique_suffix(legacy),
        number.resource_path: f"{number.key}:control",
        select.resource_path: f"{select.key}:control",
    }
    assert ":" in unique_ids[part.resource_path].removeprefix(
        part.resource_path.strip("/").replace("/", ":")
    )
    for suffix in unique_ids.values():
        registry.async_get_or_create("sensor", DOMAIN, f"{GATEWAY}:{suffix}")
    orphan = "/heatingCircuits/hc1/noEntity"
    stored = [*unique_ids, orphan]
    entries = list(registry.entities.values())
    with patch(
        "custom_components.bosch_buderus_heating.managed_open_web_api."
        "er.async_entries_for_config_entry",
        return_value=entries,
    ):
        held = registered_paths(hass, entry.entry_id, GATEWAY, stored)
    assert set(held) == set(unique_ids), sorted(set(unique_ids) - set(held))


def test_oa_5a_s18_the_connection_builds_the_discovery_of_a_gateway() -> None:
    """OA-5a-S18: the connection builds the discovery of a gateway with the
    positive list of its type, its progress in the store of the request gate
    per key epoch, what it finds stored with the origin of the Open Web API
    and the end of a search handed to the provider; without catalogs (not
    connected) there is none. RV-OA-LL round 18 F-2: it judges a wave by the
    stored descriptions and leaves the refused paths out of a search of
    missing parts."""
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
    refused = "/heatSources/returnTemperature"
    inventory.resources.return_value = {
        SETPOINT: described(SETPOINT, "C"),
        refused: described(refused, "C"),
    }
    inventory.refused.return_value = {refused: None}
    assert set(discovery._held()) == {SETPOINT, refused}
    assert set(discovery._refused()) == {refused}


async def test_oa_5a_s26_a_waiter_that_goes_leaves_no_error_of_the_loop() -> None:
    """OA-5a-S26 (RV-OA-5a K2, RV-OA-5a-2 K1): the single flight of the list
    of gateways (PlatformGate.get) goes on for the other waiters when one is
    cancelled (its source stopped), and a flight that fails after its only waiter went
    is no error of the loop (with ``asyncio.shield`` it would be: "exception
    in shielded future"). Nor is one that fails after one of two waiters
    went: the other gets the error (RV-OA-5a-N2 W1, M-OA-5a-61)."""
    loop = asyncio.get_running_loop()
    errors: list[dict[str, Any]] = []
    handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    release = asyncio.Event()
    failure: list[Exception] = []
    fetched: list[int] = []

    async def fetch() -> list[str]:
        fetched.append(1)
        await release.wait()
        if failure:
            raise failure[0]
        return ["list"]

    async def turns() -> None:
        for _ in range(5):
            await asyncio.sleep(0)

    try:
        # Every request is let through: only the flight and its waiters count.
        gate = SimpleNamespace(admit=lambda *args, **kwargs: contextlib.nullcontext())
        platform = PlatformGate(cast(RequestGate, gate), "access", fetch)
        first = asyncio.ensure_future(platform.get())
        second = asyncio.ensure_future(platform.get())
        await turns()
        first.cancel()
        await turns()
        assert fetched == [1] and not second.done()
        release.set()
        assert await second == ["list"]
        assert first.cancelled()
        platform.forget()
        release.clear()
        failure.append(PointTError("refused"))
        waiter = asyncio.ensure_future(platform.get())
        await turns()
        assert fetched == [1, 1]
        waiter.cancel()
        await turns()
        release.set()
        await turns()
        gc.collect()
        await turns()
        assert errors == []
        # Two wait, one goes, then the flight fails: the other one gets the
        # error, the loop reports nothing.
        release.clear()
        first = asyncio.ensure_future(platform.get())
        second = asyncio.ensure_future(platform.get())
        await turns()
        assert len(fetched) == 3
        first.cancel()
        await turns()
        assert not second.done()
        release.set()
        await turns()
        assert first.cancelled()
        assert isinstance(second.exception(), PointTError)
        gc.collect()
        await turns()
        assert errors == []
    finally:
        loop.set_exception_handler(handler)


async def _turns() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_oa_5a_n2_s01_the_flight_ends_with_its_last_waiter() -> None:
    """OA-5a-N2-S01 (RV-OA-6 round 5 i27, RV-OA-5a K2): while a waiter is
    left, the single flight of the list goes on for it when another one is
    cancelled; once the last waiter is cancelled (its source stopped, the
    entry unloaded) nobody needs the answer and the flight is cancelled
    with it. The next caller starts a flight of its own, also one that comes
    in the same turn as the last waiter goes (RV-OA-5a-N2 K2, M-OA-5a-71)."""
    loop = asyncio.get_running_loop()
    errors: list[dict[str, Any]] = []
    handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    release = asyncio.Event()
    fetched: list[int] = []
    cancelled: list[int] = []

    async def fetch() -> list[str]:
        fetched.append(1)
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.append(1)
            raise
        return ["list"]

    try:
        gate = SimpleNamespace(admit=lambda *args, **kwargs: contextlib.nullcontext())
        platform = PlatformGate(cast(RequestGate, gate), "access", fetch)
        # K2: one of two waiters goes; the flight goes on for the other.
        first = asyncio.ensure_future(platform.get())
        second = asyncio.ensure_future(platform.get())
        await _turns()
        first.cancel()
        await _turns()
        assert fetched == [1]
        assert cancelled == []
        assert not second.done()
        release.set()
        assert await second == ["list"]
        assert first.cancelled()
        # Both go: the flight is cancelled with the last one.
        platform.forget()
        release.clear()
        third = asyncio.ensure_future(platform.get())
        fourth = asyncio.ensure_future(platform.get())
        await _turns()
        assert fetched == [1, 1]
        third.cancel()
        await _turns()
        assert cancelled == []
        assert not fourth.done()
        fourth.cancel()
        await _turns()
        assert cancelled == [1]
        assert third.cancelled() and fourth.cancelled()
        # A new caller does not meet the cancelled flight.
        release.set()
        newest = asyncio.ensure_future(platform.get())
        await _turns()
        assert newest.done() and not newest.cancelled()
        assert newest.result() == ["list"]
        assert fetched == [1, 1, 1]
        # The last waiter goes and a new caller comes in the same turn: it
        # does not meet the dying flight, it starts its own.
        platform.forget()
        release.clear()
        only = asyncio.ensure_future(platform.get())
        await _turns()
        assert fetched == [1, 1, 1, 1]
        only.cancel()
        same = asyncio.ensure_future(platform.get())
        await _turns()
        assert only.cancelled()
        assert not same.done()
        assert fetched == [1, 1, 1, 1, 1]
        release.set()
        await _turns()
        assert same.done() and not same.cancelled()
        assert same.result() == ["list"]
        gc.collect()
        await _turns()
        assert errors == []
    finally:
        loop.set_exception_handler(handler)


async def test_oa_5a_n2_s02_a_cancelled_flight_frees_its_ticket() -> None:
    """OA-5a-N2-S02: a flight cancelled with its last waiter while its
    request is on its way (admitted, no answer yet) ends its ticket like any
    cancelled request: nothing is booked for the access (the platform has no
    quota, RV-OA-5a-N2 K1), its ticket is closed, the 10 s of the platform
    count from the admission (a list at once is held back) and the next list
    is admitted once they have passed."""
    clock = SteadyClock()
    gate = RequestGate(POLICY, clock=clock)
    started = asyncio.Event()
    release = asyncio.Event()
    fetched: list[int] = []
    cancelled: list[int] = []

    async def fetch() -> list[str]:
        fetched.append(1)
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.append(1)
            raise
        return ["list"]

    platform = PlatformGate(gate, ACCESS, fetch, clock=clock)
    waiter = asyncio.ensure_future(platform.get(fresh=True))
    await started.wait()
    before = gate.view(ACCESS)
    assert before is not None
    assert before.in_flight == 1
    assert before.book == {} and before.book_slots == 0
    waiter.cancel()
    await _turns()
    assert waiter.cancelled()
    assert cancelled == [1]
    after = gate.view(ACCESS)
    assert after is not None
    assert after.in_flight == 0
    assert after.book == {} and after.book_slots == 0
    with pytest.raises(HeldBack) as held:
        await platform.get(fresh=True)
    assert held.value.reason == "spacing"
    assert fetched == [1]
    clock.advance(10)
    release.set()
    again = asyncio.ensure_future(platform.get(fresh=True))
    await _turns()
    assert again.done() and again.result() == ["list"]
    assert fetched == [1, 1]
