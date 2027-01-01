"""OA-5b: the discovery of the Open Web API (plan 3.11) against the simulated
Open Web API (tests/helpers/open_web_api_server.py, values synthetic, real HTTP
on 127.0.0.1), and the rules of the inventory under the Open Web API (origin of
a description, INV-34). Nothing reaches the Open Web API, the manufacturer
cloud or a heating; time comes from the injected SteadyClock.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import discovery as discovery_module
from custom_components.bosch_buderus_heating.discovery_inventory import (
    MAX_AGE,
    ORIGIN_OPEN_WEB_API,
    DiscoveryInventory,
    DiscoveryRecovery,
    _gateways,
    is_transient_result,
)
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K40_WEB,
    load_web_catalog,
)
from custom_components.bosch_buderus_heating.open_web_api.client import (
    BASIC_INFO_PATH,
    MAX_QUERY_PATHS,
    QUERY_PATH,
)
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    ASSUMED_SHAPE,
    BASIC,
    CORE_ROOTS,
    INVENTORY_START_SECONDS,
    MAX_WAVE_RUNS,
    PART_PREFIX,
    REDISCOVERY_SECONDS,
    SERIES,
    DiscoveryResult,
    GateStoreProgress,
    OpenWebApiDiscovery,
    PlantShape,
    inventory_usable,
    judged_refusals,
    needs_rebuild,
    recording_series,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiProvider,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RequestDeferred,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    BatchItemResult,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.recordings.series import ALL_SERIES
from custom_components.bosch_buderus_heating.request_gate import (
    Level,
    Purpose,
    RequestGate,
    Subset,
)
from tests.helpers.open_web_api_server import SimulatedOpenWebApi
from tests.test_open_web_api_provider import build
from tests.test_request_gate import OUTDOOR, POLICY

pytestmark = pytest.mark.usefixtures("socket_enabled")

CATALOG = load_web_catalog(K40_WEB)
SERIES_PATHS = frozenset(item.path for item in ALL_SERIES)
ELECTRICITY = "/recordings/heatSources/emon/total/electricity"
TOTAL = "/recordings/heatSources/emon/total"
# The main values a restart reads first (the leaves of the parts that feed
# entities: circuits, heat sources, system).
MAIN = 10


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


class MemoryProgress:
    """The store of the progress as the request gate keeps it."""

    def __init__(self) -> None:
        self.done: tuple[str, ...] = ()
        self.saves = 0

    def load(self) -> tuple[str, ...]:
        return self.done

    def save(self, done: Sequence[str]) -> None:
        assert len(done) <= 512 and all(0 < len(item) <= 256 for item in done)
        self.done = tuple(done)
        self.saves += 1


class Interrupted:
    """The provider, but the gate holds the request after the first "after"
    back (RequestDeferred: nothing sent)."""

    def __init__(self, reader: OpenWebApiProvider, after: int) -> None:
        self.reader = reader
        self.left = after
        self.purposes: list[Purpose | None] = []

    def _take(self, purpose: Purpose | None) -> None:
        self.purposes.append(purpose)
        if self.left <= 0:
            raise RequestDeferred("held back")
        self.left -= 1

    async def get_resource(
        self, gateway_id: str, path: str, *, purpose: Purpose | None = None, **kw: Any
    ) -> Resource:
        self._take(purpose)
        return await self.reader.get_resource(gateway_id, path, purpose=purpose, **kw)

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        purpose: Purpose | None = None,
        **kw: Any,
    ) -> tuple[BatchItemResult, ...]:
        self._take(purpose)
        return await self.reader.query(gateway_id, paths, purpose=purpose, **kw)


def discovery(
    reader: Any,
    sim: SimulatedOpenWebApi,
    progress: MemoryProgress,
    **options: Any,
) -> OpenWebApiDiscovery:
    return OpenWebApiDiscovery(
        reader,
        CATALOG,
        sim.gateway.gateway_id,
        progress,
        series_paths=SERIES_PATHS,
        wall_clock=sim.clock.time,
        **options,
    )


async def finish(item: OpenWebApiDiscovery, sim: SimulatedOpenWebApi) -> int:
    """Runs until the discovery is complete; returns the runs."""
    for runs in range(1, 40):
        result = await item.async_run()
        if result.state == "complete":
            return runs
        assert result.state == "deferred", result
        sim.clock.advance(60)
    raise AssertionError("the discovery did not finish")


def sent(sim: SimulatedOpenWebApi) -> list[Any]:
    """Every request of the account (the list of gateways included)."""
    return list(sim.requests())


def asked(sim: SimulatedOpenWebApi) -> list[Any]:
    """The requests to the gateway."""
    return list(sim.requests(sim.gateway.gateway_id))


def answered(sim: SimulatedOpenWebApi) -> list[tuple[str, tuple[str, ...]]]:
    """The requests the gateway answered (not those refused with 429)."""
    return [(e.resource, e.paths) for e in asked(sim) if e.status != 429]


def paths_of(requests: list[tuple[str, tuple[str, ...]]]) -> Counter[str]:
    return Counter(
        path for resource, paths in requests for path in paths or (resource,)
    )


async def test_oa_p06_first_discovery_within_sixty_requests_and_resumes(
    open_web_api, session
) -> None:
    """OA-P-06: the first discovery of a plant with one heating circuit, one
    hot water circuit and one heat source asks at most 60 requests (goal 45),
    each with the purpose discovery; a run held back half way and a restart
    (new provider, same store of the progress) go on where it ended: nothing
    left out, nothing done asked again but the part the break cut, at most
    one request more than without the break."""
    sim = open_web_api
    straight = MemoryProgress()
    whole = discovery(build(sim, session), sim, straight)
    await finish(whole, sim)
    total = len(sent(sim))
    assert total <= 60, total
    assert total <= 45, total  # the goal of the plan
    straight_paths = paths_of(answered(sim))
    to_gateway = len(answered(sim))
    assert whole.completed_at() == int(sim.clock.time())
    # Again with a break after five requests and a restart in between (an
    # hour later: the budget of the gateway is full again).
    sim.clock.advance(3600)
    sim.journal.clear()
    progress = MemoryProgress()
    first = Interrupted(build(sim, session, access="access-synthetic-2"), after=5)
    result = await discovery(first, sim, progress).async_run()
    assert result.state == "deferred" and result.reason == "deferred"
    assert len(answered(sim)) == 5
    assert BASIC in progress.done and SERIES not in progress.done
    restarted = Interrupted(build(sim, session, access="access-synthetic-2"), 999)
    await finish(discovery(restarted, sim, progress), sim)
    resumed = paths_of(answered(sim))
    # Nothing left out; again only the leaves of the one part the break cut.
    assert set(resumed) == set(straight_paths)
    twice = resumed - straight_paths
    assert len({path.split("/")[1] for path in twice}) <= 1
    assert len(answered(sim)) <= to_gateway + 1
    assert {*first.purposes, *restarted.purposes} == {Purpose.DISCOVERY}
    assert progress.done[:-1] == straight.done[:-1]


async def test_oa_p07_a_restart_with_the_inventory_reads_the_main_values_fast(
    open_web_api, session, hass: HomeAssistant
) -> None:
    """OA-P-07: after a complete discovery a restart starts from the
    inventory (at most seven days old): no discovery request, and the main
    values of the inventory stand after at most 10 requests."""
    sim = open_web_api
    progress = MemoryProgress()
    inventory = DiscoveryInventory(hass, "entry")
    gateway = Gateway(sim.gateway.gateway_id)
    first = discovery(
        build(sim, session),
        sim,
        progress,
        on_found=lambda found: inventory.record(
            gateway, found, origin=ORIGIN_OPEN_WEB_API
        ),
    )
    await finish(first, sim)
    sim.clock.advance(6 * 86400)
    sim.journal.clear()
    assert inventory_usable(6 * 86400)
    provider = build(sim, session, access="access-synthetic-3")
    again = discovery(provider, sim, progress)
    assert not again.due()
    assert (await again.async_run()).state == "not_due"
    assert sent(sim) == []
    stored = inventory.resources(gateway.gateway_id)
    main = [
        path
        for path, resource in stored.items()
        if path.startswith(CORE_ROOTS)
        and path != BASIC_INFO_PATH
        and not resource.references
    ]
    assert len(main) >= MAIN
    answered = await provider.query(
        gateway.gateway_id, main, purpose=Purpose.POLL_SETTINGS
    )
    assert all(item.resource is not None for item in answered)
    assert len(sent(sim)) == math.ceil(len(main) / MAX_QUERY_PATHS) <= 10


async def test_oa_5b_s01_basic_info_alone_folders_and_leaves_in_bulk(
    open_web_api, session
) -> None:
    """OA-5b-S01 (plan 3.11, G2): /system/basicInfo is read alone and never in
    a bulk query; the folders of the IDs and the leaves go in bulk queries of
    up to ten; the parts that feed entities come first; only paths of the
    positive list (the fixture checks it)."""
    sim = open_web_api
    progress = MemoryProgress()
    item = discovery(build(sim, session), sim, progress)
    await finish(item, sim)
    entries = asked(sim)
    assert entries[0].resource == BASIC_INFO_PATH
    assert sim.count(BASIC_INFO_PATH) == 1
    bulk = [entry for entry in entries if entry.resource == QUERY_PATH]
    assert bulk and all(len(entry.paths) <= MAX_QUERY_PATHS for entry in bulk)
    assert all(BASIC_INFO_PATH not in entry.paths for entry in bulk)
    assert all(not path.startswith("/recordings") for e in bulk for path in e.paths)
    assert "/heatingCircuits" in bulk[0].paths and "/dhwCircuits" in bulk[0].paths
    assert item.ids()["heatingCircuitId"] == ("hc1",)
    assert item.ids()["dhwCircuitId"] == ("dhw1",)
    assert item.ids()["heatSourceId"] == ("hs1",)
    parts = [d for d in progress.done if d.startswith(PART_PREFIX)]
    roots = ["/" + d.removeprefix(PART_PREFIX).split("/")[1] for d in parts]
    core = [root for root in roots if root in CORE_ROOTS]
    assert roots[: len(core)] == core  # entity parts first
    assert core == sorted(core, key=CORE_ROOTS.index)
    # Leaves of a circuit the plant does not have are never asked.
    queried = {path for entry in bulk for path in entry.paths}
    assert not any(path.startswith("/heatingCircuits/hc2") for path in queried)


async def test_oa_5b_s02_series_only_from_the_folders(open_web_api, session) -> None:
    """OA-5b-S02 (Phase 0, PA6): the series come only from the folders under
    /recordings, one request each; a series the folder does not list (the
    electricity of a heat pump) is never asked and never taken."""
    sim = open_web_api
    found: dict[str, Resource] = {}
    item = discovery(build(sim, session), sim, MemoryProgress(), on_found=found.update)
    await finish(item, sim)
    folders = [e for e in asked(sim) if e.resource.startswith("/recordings")]
    assert folders and all(not e.paths for e in folders)
    assert sim.count(ELECTRICITY) == 0
    series = recording_series(found, SERIES_PATHS)
    assert ELECTRICITY not in series
    assert f"{TOTAL}/compressor" in series and f"{TOTAL}/outputProduced" in series
    assert series <= SERIES_PATHS
    assert series <= set(sim.gateway.recordings)
    # No recording itself is read by the discovery.
    assert all(e.resource not in sim.gateway.recordings for e in folders)


async def test_oa_5b_s03_progress_per_access_and_gateway(open_web_api, session) -> None:
    """OA-5b-S03 (plan 3.13): the progress belongs to the pair (access,
    gateway) in the store of the request gate; another access or gateway
    starts on its own; nothing done drops the gateway from the store."""

    class GateStore:
        def __init__(self) -> None:
            self.rows: dict[tuple[str, str, int, str], tuple[str, ...]] = {}

        def discovery_progress(
            self, entry_id: str, connection_id: str, epoch: int, gateway_id: str
        ) -> tuple[str, ...]:
            return self.rows.get((entry_id, connection_id, epoch, gateway_id), ())

        def set_discovery_progress(
            self,
            entry_id: str,
            connection_id: str,
            epoch: int,
            gateway_id: str,
            done: Any,
        ) -> None:
            self.rows[(entry_id, connection_id, epoch, gateway_id)] = tuple(done)

    sim = open_web_api
    store = GateStore()
    gateway = sim.gateway.gateway_id
    mine = GateStoreProgress(store, "entry", "connection-a", 0, gateway)
    other = GateStoreProgress(store, "entry", "connection-b", 0, gateway)
    reader = Interrupted(build(sim, session), after=3)
    assert (await discovery(reader, sim, mine).async_run()).state == "deferred"
    assert BASIC in mine.load() and other.load() == ()
    assert GateStoreProgress(store, "entry", "connection-a", 1, gateway).load() == ()
    assert GateStoreProgress(store, "entry", "connection-a", 0, "x").load() == ()
    item = discovery(build(sim, session, access="access-synthetic-4"), sim, mine)
    await finish(item, sim)
    assert not item.due()
    assert other.load() == ()


async def test_oa_5b_s04_weekly_firmware_and_requested_discovery(
    open_web_api, session
) -> None:
    """OA-5b-S04 (D-22): a finished discovery is not repeated within a week;
    after a week, after a firmware change and on request it starts anew."""
    sim = open_web_api
    progress = MemoryProgress()
    item = discovery(build(sim, session), sim, progress)
    assert item.due() and item.completed_at() is None
    await finish(item, sim)
    assert REDISCOVERY_SECONDS == 7 * 86400
    sim.clock.advance(7 * 86400 - 1)
    assert not item.due()
    assert item.due(firmware_changed=True) and item.due(requested=True)
    before = len(sent(sim))
    assert (await item.async_run()).state == "not_due"
    assert len(sent(sim)) == before
    sim.clock.advance(1)
    assert item.due()
    result = await item.async_run()
    assert result.state == "complete" and result.found
    assert len(sent(sim)) == 2 * before
    result = await item.async_run(fresh=True)
    # Paths that answered 404 just now are not asked again (the provider).
    assert result.state == "complete" and 2 * before < len(sent(sim)) <= 3 * before


async def test_oa_f25_a_path_gone_after_a_firmware_change(
    open_web_api, session, hass: HomeAssistant
) -> None:
    """OA-F-25 (NFR-KO-07): a path gone after a firmware change behaves as
    in the existing discovery: the new discovery does not find it, the
    inventory keeps it within its age limit and the search series looks for
    it; a path outside the positive list never starts a search."""
    sim = open_web_api
    gateway = Gateway(sim.gateway.gateway_id)
    inventory = DiscoveryInventory(hass, "entry")
    item = discovery(
        build(sim, session),
        sim,
        MemoryProgress(),
        on_found=lambda found: inventory.record(
            gateway, found, origin=ORIGIN_OPEN_WEB_API
        ),
    )
    await finish(item, sim)
    gone = "/heatSources/hs1/pumpVolumeFlow"
    assert inventory.knows(gateway.gateway_id, gone)
    sim.gateway.drop(gone)
    result = await item.async_run(fresh=True)
    assert result.state == "complete" and gone not in result.found
    assert inventory.knows(gateway.gateway_id, gone)
    recovery = DiscoveryRecovery()
    app_only = "/heatingCircuits/hc1/notOfferedByTheSpecification"
    recovery.plan(
        {gone: "missing", app_only: "missing"},
        len(result.found),
        sim.clock.monotonic(),
        announce=False,
        offered=lambda path: CATALOG.allows("GET", path),
    )
    assert recovery.missing == {gone: "missing"}


async def test_oa_5b_s05_an_error_ends_the_run_and_keeps_the_progress(
    open_web_api, session
) -> None:
    """OA-5b-S05: an error of the Open Web API ends the run as failed with its
    class; the progress stays, the next run goes on."""
    sim = open_web_api
    progress = MemoryProgress()
    item = discovery(build(sim, session), sim, progress)
    sim.gateway.fail(QUERY_PATH, 503, times=None)
    result = await item.async_run()
    assert result.state == "failed" and result.reason
    assert progress.done == (BASIC,)
    sim.gateway.path_status.clear()
    sim.clock.advance(600)
    await finish(item, sim)
    assert not item.due()


def test_oa_5b_s06_shape_and_inventory_rules() -> None:
    """OA-5b-S06 (plan 3.11): without an inventory the first build assumes
    two heating circuits; after the first discovery the read plan is built
    once more with the real counts, and only when they differ; an inventory
    up to seven days old is a start."""
    assert PlantShape(2, 1) == ASSUMED_SHAPE
    real = PlantShape(1, 1)
    assert needs_rebuild(ASSUMED_SHAPE, real)
    assert not needs_rebuild(real, real)
    assert not needs_rebuild(ASSUMED_SHAPE, None)
    assert inventory_usable(0) and inventory_usable(INVENTORY_START_SECONDS)
    assert not inventory_usable(INVENTORY_START_SECONDS + 1)
    assert not inventory_usable(None)


async def test_oa_5b_s07_the_shape_follows_the_discovery(open_web_api, session) -> None:
    """OA-5b-S07 (plan 3.11): the discovery names the real shape (one heating
    circuit), which rebuilds the plan built with the assumed one, once."""
    sim = open_web_api
    item = discovery(build(sim, session), sim, MemoryProgress())
    assert item.shape() is None
    await finish(item, sim)
    shape = item.shape()
    assert shape == PlantShape(heating_circuits=1, dhw_circuits=1, zones=0)
    assert needs_rebuild(ASSUMED_SHAPE, shape)
    result = await item.async_run()
    assert result.state == "not_due" and result.shape == shape
    assert not needs_rebuild(shape, result.shape)


async def test_oa_5b_s08_the_weekly_search_reports_to_the_provider(
    open_web_api, session
) -> None:
    """OA-5b-S08 (F-59 c): a finished search reports whether every leaf
    answered nothing."""
    sim = open_web_api
    reports: list[bool] = []
    item = discovery(
        build(sim, session), sim, MemoryProgress(), note_search=reports.append
    )
    await finish(item, sim)
    assert reports == [False]
    for path in list(sim.gateway.documents):
        if path != BASIC_INFO_PATH:
            sim.gateway.drop(path)
    await item.async_run(fresh=True)
    assert reports == [False, True]


def test_oa_5b_s09_deferred_in_the_existing_discovery() -> None:
    """OA-5b-S09 (plan 3.12): a request the gate holds back is "deferred"
    in the existing discovery, a transient result and never a failure."""
    assert discovery_module._error_category(RequestDeferred("held")) == "deferred"
    assert is_transient_result("deferred")
    assert discovery_module._error_category(ServiceUnavailable("x")) != "deferred"


# ------------------------------------------------------------ inventory


def described(path: str, unit: str) -> Resource:
    return Resource(
        path,
        21.5,
        True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit, writable=True),
    )


SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
APP_ONLY = "/heatingCircuits/hc1/roomInfluence"
NEW = "/heatSources/hs1/pumpVolumeFlow"


def offered(path: str) -> bool:
    return path in (SETPOINT, NEW)


def test_oa_t30_app_descriptions_stay_byte_equal(hass: HomeAssistant) -> None:
    """OA-T-30 (M-46, plan 3.14): A→O→A: the Open Web API writes only paths
    without a description of the app and never overwrites one (also not its
    template); its descriptions carry the origin; back on the app, the app
    replaces them; the file of the app's descriptions stays byte-equal."""
    inventory = DiscoveryInventory(hass, "entry")
    gateway = Gateway("100000001")
    inventory.record(
        gateway, {SETPOINT: described(SETPOINT, "C"), APP_ONLY: described(APP_ONLY, "")}
    )
    before = inventory._data()["gateways"][gateway.gateway_id]
    inventory.record(
        gateway,
        {SETPOINT: described(SETPOINT, "K"), NEW: described(NEW, "l/min")},
        origin=ORIGIN_OPEN_WEB_API,
    )
    stored = inventory._data()["gateways"][gateway.gateway_id]
    for path in (SETPOINT, APP_ONLY):
        assert (
            stored["resources"][path]["resource"]
            == before["resources"][path]["resource"]
        )
        assert stored["templates"][path] == before["templates"][path]
        assert inventory.origin(gateway.gateway_id, path) is None
    assert inventory.resources(gateway.gateway_id)[SETPOINT].metadata.unit == "C"
    assert inventory.origin(gateway.gateway_id, NEW) == ORIGIN_OPEN_WEB_API
    assert stored["templates"][NEW]["origin"] == ORIGIN_OPEN_WEB_API
    # Reloaded: the origin stays; back on the app, the app's description wins.
    ((_, loaded),) = _gateways(inventory._data(), datetime.now(UTC))
    assert loaded.resources[NEW].origin == ORIGIN_OPEN_WEB_API
    assert loaded.resources[SETPOINT].origin is None
    assert loaded.template_origins == {NEW: ORIGIN_OPEN_WEB_API}
    # A template of the app outlives its row (older than 30 days): the Open
    # Web API may write the row again, never the template.
    stored_row = inventory._gateways[gateway.gateway_id].resources[APP_ONLY]
    stored_row.seen -= timedelta(days=31)
    inventory.record(
        gateway, {APP_ONLY: described(APP_ONLY, "K")}, origin=ORIGIN_OPEN_WEB_API
    )
    again = inventory._data()["gateways"][gateway.gateway_id]
    assert again["templates"][APP_ONLY] == before["templates"][APP_ONLY]
    assert APP_ONLY not in inventory._gateways[gateway.gateway_id].template_origins
    inventory.record(gateway, {NEW: described(NEW, "l/h")})
    assert inventory.origin(gateway.gateway_id, NEW) is None
    assert inventory.resources(gateway.gateway_id)[NEW].metadata.unit == "l/h"
    with pytest.raises(ValueError):
        inventory.record(gateway, {NEW: described(NEW, "")}, origin="other")


def test_oa_i23_unoffered_descriptions_stay_31_days(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """OA-I-23 (M-54, INV-34): 31 days under the Open Web API: the daily
    discovery confirms what it offers; the app's descriptions of paths it does
    not offer stay (held while the plant has their entities), also over a
    reload; a path without an entity ages as before."""
    inventory = DiscoveryInventory(hass, "entry")
    gateway = Gateway("100000001")
    orphan = "/heatingCircuits/hc1/noEntityAnyMore"
    inventory.record(
        gateway,
        {
            SETPOINT: described(SETPOINT, "C"),
            APP_ONLY: described(APP_ONLY, ""),
            orphan: described(orphan, ""),
        },
    )
    entities = (SETPOINT, APP_ONLY)
    for _day in range(31):
        freezer.tick(timedelta(days=1))
        inventory.record(
            gateway,
            {SETPOINT: described(SETPOINT, "K"), NEW: described(NEW, "")},
            origin=ORIGIN_OPEN_WEB_API,
        )
        held = inventory.hold_unoffered(gateway.gateway_id, entities, offered)
        assert held == (APP_ONLY,)
    kept = inventory.resources(gateway.gateway_id)
    assert set(kept) == {SETPOINT, APP_ONLY, NEW}
    assert kept[SETPOINT].metadata.unit == "C"
    assert orphan not in kept and timedelta(days=31) > MAX_AGE
    ((_, loaded),) = _gateways(inventory._data(), datetime.now(UTC))
    assert set(loaded.resources) == {SETPOINT, APP_ONLY, NEW}
    # An offered path is never held: only the discovery confirms it.
    assert inventory.hold_unoffered(gateway.gateway_id, (SETPOINT,), offered) == ()


def test_oa_5b_s10_a_result_without_found_parts(hass: HomeAssistant) -> None:
    """OA-5b-S10: a result starts empty; the state names what happened."""
    result = DiscoveryResult("deferred")
    assert result.found == {} and result.sent == 0 and result.shape is None


async def test_oa_5b_s18_an_entry_without_a_final_answer_is_asked_again(
    open_web_api, session
) -> None:
    """OA-5b-S18 (RV-OA-5b W3): a folder or a leaf whose entry of the bulk
    answer is a server error is not marked as done: the run ends as failed
    ("incomplete") and the next run asks it again; the parts that answered
    stay done."""
    sim = open_web_api
    progress = MemoryProgress()
    item = discovery(build(sim, session), sim, progress)
    sim.gateway.entry_status["/heatingCircuits"] = 500
    result = await item.async_run()
    assert (result.state, result.reason) == ("failed", "incomplete")
    assert "heatingCircuitId" not in item.ids()
    assert item.ids()["dhwCircuitId"] == ("dhw1",)
    assert "ids:heatingCircuitId" not in progress.done
    del sim.gateway.entry_status["/heatingCircuits"]
    leaf = "/heatingCircuits/hc1/operationMode"
    sim.gateway.entry_status[leaf] = 500
    sim.clock.advance(60)
    result = await item.async_run()
    assert (result.state, result.reason) == ("failed", "incomplete")
    assert item.ids()["heatingCircuitId"] == ("hc1",)
    assert f"{PART_PREFIX}/heatingCircuits/hc1" not in progress.done
    assert f"{PART_PREFIX}/dhwCircuits/dhw1" in progress.done
    assert SERIES not in progress.done and item.completed_at() is None
    del sim.gateway.entry_status[leaf]
    sim.clock.advance(60)
    sim.journal.clear()
    await finish(item, sim)
    queried = {path for entry in asked(sim) for path in entry.paths}
    assert leaf in queried
    assert not any(path.startswith("/dhwCircuits/dhw1/") for path in queried)
    assert f"{PART_PREFIX}/heatingCircuits/hc1" in progress.done


async def test_oa_5b_s19_a_held_back_single_read_ends_the_existing_discovery() -> None:
    """OA-5b-S19 (RV-OA-5b K1, plan 3.12): in the existing discovery, a
    single read the gate holds back in the fallback for a failed bulk entry
    ends the discovery as "deferred" (not a failure, nothing else asked)."""
    from custom_components.bosch_buderus_heating.discovery import (
        DiscoveryDiagnostics,
        DiscoveryPathSource,
    )
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        ResourceError,
    )

    class Held:
        def __init__(self) -> None:
            self.single: list[str] = []

        async def get_resource(self, _gateway_id: str, path: str, **_: Any) -> Any:
            self.single.append(path)
            raise RequestDeferred("held back")

    paths = ("/system/a", "/system/b")
    report = DiscoveryDiagnostics()
    for path in paths:
        report.scheduled(path, DiscoveryPathSource.OPTIONAL)
    results = tuple(
        BatchItemResult("gw", path, 500, error=ResourceError(path, 500))
        for path in paths
    )
    client = Held()
    with pytest.raises(RequestDeferred):
        await discovery_module._recover_invalid_bulk_results(
            client,  # type: ignore[arg-type]
            "gw",
            results,
            diagnostics=report,
        )
    assert client.single == ["/system/a"]
    assert report.stop_reason == "deferred"


async def test_oa_ll_s30_the_discovery_reports_the_leaves_it_got_a_refusal_for(
    open_web_api, session
) -> None:
    """OA-LL-S30 (RV-OA-LL round 14, H-2): a run reports the leaves the Open
    Web API refused (403, 404, 406) besides its finds, so the source can
    judge them like a refusal of its own reading; a leaf with a server error
    is no refusal (the run asks it again), and no find is a refusal."""
    sim = open_web_api
    item = discovery(build(sim, session), sim, MemoryProgress())
    statuses = {
        "/heatingCircuits/hc1/operationMode": 404,
        "/dhwCircuits/dhw1/actualTemp": 403,
        "/heatSources/actualSupplyTemperature": 406,
    }
    sim.gateway.entry_status.update(statuses)
    result = await item.async_run()
    assert result.state == "complete"
    refused, waved = judged_refusals(result, ())
    assert set(statuses) <= refused
    assert not refused & set(result.found)
    assert waved == set()
    assert "/heatSources/returnTemperature" in result.found
    leaf = "/heatSources/returnTemperature"
    sim.gateway.entry_status[leaf] = 500
    sim.clock.advance(60)
    again = await item.async_run(fresh=True)
    assert (again.state, again.reason) == ("failed", "incomplete")
    assert leaf not in judged_refusals(again, ())[0]


async def test_oa_ll_s32_a_wave_of_404_after_the_first_run_refuses_no_known_path(
    open_web_api, session
) -> None:
    """OA-LL-S32 (RV-OA-LL round 15, W-1; X150): after a complete run every
    leaf answers 404 (the gateway without data after a power cut). The next
    run still ends complete (it finds the folders of the recordings), but no
    path with a description of the first run counts as refused: in each
    query of leaves they came in a wave; they wait for their own reading."""
    sim = open_web_api
    item = discovery(build(sim, session), sim, MemoryProgress())
    first = await item.async_run()
    assert first.state == "complete"
    known = set(first.found)
    leaves = {path for path in known if not path.startswith("/recordings")}
    assert len(leaves) >= 10, sorted(known)
    sim.gateway.entry_status.update(dict.fromkeys(leaves, 404))
    sim.clock.advance(60)
    again = await item.async_run(fresh=True)
    assert again.state == "complete"
    assert again.found
    refused, waved = judged_refusals(again, known)
    assert refused & known == set(), sorted(refused & known)
    assert waved & leaves


async def test_oa_ll_s36_a_wave_in_the_first_run_leaves_its_parts_open_bounded(
    open_web_api, session
) -> None:
    """OA-LL-S36 (RV-OA-LL round 18 F-2, X150): a wave of 404 answers (every
    document but the basic information and the recordings) in the first run
    of a plant whose descriptions the inventory holds. The run ends complete
    (the shape without circuits), but the folders and parts the wave
    refused stay open (``open_paths``): the next run asks only those, as a
    continuation (purpose ``discovery`` like the first run, E-U5, round
    19 W-1; no new complete mark), and finds what a run without the wave
    finds. A wave that lasts
    leaves them open for MAX_WAVE_RUNS runs at most; then its refusals
    count and the run is not due any more."""
    sim = open_web_api
    plain = await discovery(build(sim, session), sim, MemoryProgress()).async_run()
    assert plain.state == "complete"
    known = set(plain.found)
    hidden = {
        path
        for path in sim.gateway.documents
        if not path.startswith("/recordings") and path != BASIC_INFO_PATH
    }
    for lasting in (False, True):
        saved = set(sim.gateway.missing)
        sim.gateway.missing |= hidden
        reader = Interrupted(build(sim, session), after=10_000)
        progress = MemoryProgress()
        searches: list[bool] = []
        item = discovery(
            reader,
            sim,
            progress,
            held=lambda: known,
            note_search=searches.append,
        )
        first = await item.async_run()
        assert first.state == "complete"
        finished = item.completed_at()
        assert finished is not None
        opened = set(item.open_paths())
        assert "/heatingCircuits" in opened and "/heatSources" in opened, opened
        assert set(reader.purposes) == {Purpose.DISCOVERY}
        if not lasting:
            sim.gateway.missing = saved
            reader.purposes.clear()
            sim.clock.advance(300)
            again = await item.async_run()
            assert again.state == "complete"
            assert reader.purposes and set(reader.purposes) == {Purpose.DISCOVERY}
            assert set(plain.found) <= set(first.found) | set(again.found)
            assert {path for path in plain.found if "/hc1/" in path} <= set(again.found)
            assert item.open_paths() == ()
            assert item.completed_at() == finished
            # No new search for the provider (F-59) and no second mark.
            assert len(searches) == 1
            assert sum(done.startswith("complete:") for done in progress.done) == 1
            assert (await item.async_run()).state == "not_due"
            continue
        runs = 1
        while item.open_paths():
            sim.clock.advance(300)
            assert (await item.async_run()).state == "complete"
            runs += 1
        assert runs == MAX_WAVE_RUNS
        assert (await item.async_run()).state == "not_due"
        sim.gateway.missing = saved


class Asked(Interrupted):
    """Interrupted, and the paths of each bulk query with its purpose."""

    def __init__(self, reader: OpenWebApiProvider, after: int) -> None:
        super().__init__(reader, after)
        self.asked: list[tuple[Purpose | None, str]] = []

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        purpose: Purpose | None = None,
        **kw: Any,
    ) -> tuple[BatchItemResult, ...]:
        self.asked.extend((purpose, path) for path in paths)
        return await super().query(gateway_id, paths, purpose=purpose, **kw)


async def test_oa_ll_s38_a_search_of_missing_parts_leaves_refused_paths_out(
    open_web_api, session
) -> None:
    """OA-LL-S38 (RV-OA-LL round 18 F-2, X150, REFUSAL_RETRY): a wave in the
    first run leaves parts open. Leaves of those parts the source refused
    already (their refusal stands for a day) are asked by the first run (a
    find would take the refusal back), but not by the search of missing
    parts: ``open_paths`` leaves them out, and so does the next run."""
    sim = open_web_api
    first_reader = Asked(build(sim, session), after=10_000)
    plain = await discovery(first_reader, sim, MemoryProgress()).async_run()
    known = set(plain.found)
    hidden = {
        path
        for path in sim.gateway.documents
        if not path.startswith("/recordings") and path != BASIC_INFO_PATH
    }
    early = "/heatSources/returnTemperature"  # a part without IDs
    assert early in hidden and early in {path for _p, path in first_reader.asked}
    sim.gateway.missing |= hidden
    reader = Asked(build(sim, session), after=10_000)
    refused = {early}
    item = discovery(
        reader, sim, MemoryProgress(), held=lambda: known, refused=lambda: refused
    )
    assert (await item.async_run()).state == "complete"
    leaves = [
        path for path in item.open_paths() if path in hidden and path.count("/") > 1
    ]
    assert len(leaves) >= 3, item.open_paths()
    refused.update(leaves[:3])
    assert refused <= {path for _purpose, path in reader.asked}, early
    assert refused.isdisjoint(item.open_paths())
    reader.asked.clear()
    sim.clock.advance(300)
    assert (await item.async_run()).state == "complete"
    asked = {path for _purpose, path in reader.asked}
    assert {purpose for purpose, _path in reader.asked} == {Purpose.DISCOVERY}
    assert asked and refused.isdisjoint(asked), sorted(refused & asked)


class Low(Interrupted):
    """Interrupted, and in level ``low`` the gate holds every request
    outside the core parts back (``low``, RequestDeferred: nothing sent)."""

    def __init__(self, reader: OpenWebApiProvider, *, low: bool) -> None:
        super().__init__(reader, after=10_000)
        self.low = low

    def _held(self, subset: Subset) -> None:
        if self.low and subset is not Subset.CORE:
            raise RequestDeferred("held back (low)")

    async def get_resource(
        self,
        gateway_id: str,
        path: str,
        *,
        purpose: Purpose | None = None,
        subset: Subset = Subset.ALL,
        **kw: Any,
    ) -> Resource:
        self._held(subset)
        return await super().get_resource(
            gateway_id, path, purpose=purpose, subset=subset, **kw
        )

    async def query(
        self,
        gateway_id: str,
        paths: Sequence[str],
        *,
        purpose: Purpose | None = None,
        subset: Subset = Subset.ALL,
        **kw: Any,
    ) -> tuple[BatchItemResult, ...]:
        self._held(subset)
        return await super().query(
            gateway_id, paths, purpose=purpose, subset=subset, **kw
        )


@pytest.mark.parametrize("continuing", [False, True], ids=["first", "continuation"])
async def test_oa_ll_s49_a_wave_and_a_held_back_rest_leave_the_core_parts_open(
    open_web_api, session, continuing: bool
) -> None:
    """OA-LL-S49 (RV-OA-LL round 21 A-1, X150, P4): a wave of 404 answers
    (every document but the basic information and the recordings) and level
    ``low`` in one run. The core parts go out first, the gate holds the rest
    back. The parts of the core refused in the wave stay open all the same
    (``open_paths``): in the first run, and in the continuation after a run
    with the wave. Once the wave ends and the gate lets the rest go, the next
    run finds them."""
    sim = open_web_api
    plain = await discovery(build(sim, session), sim, MemoryProgress()).async_run()
    assert plain.state == "complete"
    known = set(plain.found)
    hidden = {
        path
        for path in sim.gateway.documents
        if not path.startswith("/recordings") and path != BASIC_INFO_PATH
    }
    early = "/heatSources/returnTemperature"  # a core part without IDs
    assert early in hidden and early in known
    saved = set(sim.gateway.missing)
    sim.gateway.missing |= hidden
    reader = Low(build(sim, session), low=not continuing)
    progress = MemoryProgress()
    item = discovery(reader, sim, progress, held=lambda: known)
    if continuing:
        assert (await item.async_run()).state == "complete"
        assert early in item.open_paths()
        reader.low = True
        sim.clock.advance(300)
    assert (await item.async_run()).state == "deferred"
    (part,) = {part for part, path in item.plan(item.ids()) if path == early}
    assert f"{PART_PREFIX}{part}" not in progress.done, progress.done
    assert early in item.open_paths() or not continuing, item.open_paths()
    sim.gateway.missing = saved
    reader.low = False
    sim.clock.advance(300)
    last = await item.async_run()
    assert last.state == "complete" and early in last.found
    assert early not in item.open_paths()


async def test_oa_ll_s42_in_critical_the_continuation_waits_for_the_probe_slot(
    open_web_api, session
) -> None:
    """OA-LL-S42 (RV-OA-LL round 19 W-1, E-U5, 0f Nr. 42, P7): a wave in the
    first run leaves parts open; the level is critical when the
    continuation is due. The continuation asks with the purpose of the
    discovery, which critical holds back: it sends nothing and waits (held
    back, not failed; its parts stay open). The slot of a recovery probe
    (one request per half hour in critical) stays free: the probe of the
    pause (``provider.probe``, /system/basicInfo) is sent."""
    sim = open_web_api
    plain = await discovery(build(sim, session), sim, MemoryProgress()).async_run()
    known = set(plain.found)
    saved = set(sim.gateway.missing)
    sim.gateway.missing |= {
        path
        for path in sim.gateway.documents
        if not path.startswith("/recordings") and path != BASIC_INFO_PATH
    }
    gate = RequestGate(POLICY, clock=sim.clock)
    provider = build(sim, session, gate=gate)
    item = discovery(provider, sim, MemoryProgress(), held=lambda: known)
    assert (await item.async_run()).state == "complete"
    opened = item.open_paths()
    assert opened
    sim.gateway.missing = saved
    gateway = sim.gateway.gateway_id
    # Requests of another program leave a tenth of q: the next answer puts
    # the gate in level critical.
    available, _wait = sim.default_state()
    sim.consume_foreign(available - POLICY.quota // 10)
    sim.clock.advance(300)
    await provider.get_resource(gateway, OUTDOOR, purpose=Purpose.POLL_SETTINGS)
    assert gate.level(gateway) is Level.CRITICAL
    before = len(asked(sim))
    again = await item.async_run()
    assert again.state == "deferred" and again.sent == 0, again
    assert len(asked(sim)) == before
    assert item.open_paths() == opened
    assert await provider.probe(gateway)
    assert len(asked(sim)) == before + 1


async def test_oa_ll_s39_a_query_without_data_in_an_answering_run_leaves_nothing_open(
    open_web_api, session
) -> None:
    """OA-LL-S39 (RV-OA-LL round 18 F-2, X150): one query of leaves answers
    404 for every described path while the other queries of the run answer.
    The run as a whole is no wave: the parts are done as before (the
    refusals of that query wait in doubt, ``judged_refusals``), nothing
    stays open and no search of missing parts follows (it would warn of
    missing parts at every change of a plant without such a part)."""
    sim = open_web_api
    plain = await discovery(build(sim, session), sim, MemoryProgress()).async_run()
    known = set(plain.found)
    chunk = next(
        paths
        for paths in (
            tuple(item.path for item in answered) for answered in plain.leaf_answers
        )
        if len(known.intersection(paths)) >= 3
    )
    sim.gateway.missing |= set(chunk)
    item = discovery(build(sim, session), sim, MemoryProgress(), held=lambda: known)
    result = await item.async_run()
    assert result.state == "complete"
    _refused, waved = judged_refusals(result, known)
    assert waved & set(chunk), chunk
    assert item.open_paths() == ()
    assert (await item.async_run()).state == "not_due"
