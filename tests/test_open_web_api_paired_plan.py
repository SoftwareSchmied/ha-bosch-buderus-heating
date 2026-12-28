"""OA-5a-N4: the paired readings of the read plan in OL (B2, plan 3.9).

The plan of an OL binding leaves out the paired readings the cloud does not
read while their local value is valid. Which ones: the readings the local
access can give by its inventory (not what it shows at the moment), less
those the cloud reads all the same (adjustable through the cloud, or read by
a control or a calculation: coordinator._CLOUD_COPY_IN_USE). A change of
that set is followed by a new plan only once it has held for 24 h, so a
local outage or a short change starts no new source (and costs no start
reads). The harness tests run the real client of the Open Web API against
the simulator of OA-T0 on one test clock.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import coordinator as plant_coordinator
from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    late_after,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    eligible_path,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    LOCAL_FIRST_INTERVALS,
    LOCAL_REBUILD_SECONDS,
    REBUILD_LOCAL_READINGS,
    OpenWebApiConnection,
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import open_web_api_read_plan
from tests.models.ha_chaos import ChaosHarness
from tests.test_open_web_api_recovery import SETTLE, STEP, run_for, running

pytestmark = pytest.mark.usefixtures("socket_enabled")

RETURN = "/heatSources/returnTemperature"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
WATER = "/dhwCircuits/dhw1/actualTemp"
PRESSURE = "/heatSources/systemPressure"  # read by a control (cloud copy)
COMPRESSOR = "/heatSources/compressor/status"  # the stand-in's cloud path
STAND_IN = "/heatSources/hs1/refrigerant/status"
UNPAIRED = "/heatingCircuits/hc1/notPaired"


def _view(
    path: str,
    *,
    actual: float | None = 60.0,
    target: int | None = 60,
    problem: str | None = None,
) -> Any:
    """A resource view of the local inventory: path, the measured interval
    between its last two answers, its period and its problem."""
    return SimpleNamespace(
        request=SimpleNamespace(path=path),
        actual_interval_seconds=actual,
        target_interval_seconds=target,
        observation=None,
        problem=problem,
    )


def _selection(states: dict[str, Any]) -> LocalSelection:
    """A selection whose local bindings publish ``states`` (None: none)."""
    runtime = Mock()
    runtime.local_state.side_effect = states.get
    selection = LocalSelection(runtime, "plant")
    selection._local_bindings = lambda: list(states)  # type: ignore[method-assign]
    return selection


def test_oa_5a_n4_s01_the_local_access_offers_what_its_inventory_knows() -> None:
    """OA-5a-N4-S01 (B2; RV-OA-5a-N4 W-1): the paired readings the local
    access offers are the ones its inventory reads in time: the interval it
    measured between the last two answers is at most the period and the
    grace before late (the value stays shown between two reads; the
    measured interval stays during an outage). Not offered: a reading read
    less often (the cloud reads it while its value is not shown), one with a
    single answer so far, one the gateway answers as missing. A stand-in
    counts for its cloud path, an unpaired reading never. While no local
    source has published an inventory (none, or an empty one) nothing is
    known."""
    late = late_after(60)
    selection = _selection(
        {
            "local-1": SimpleNamespace(
                current_observations=(),  # shown now: none (an outage)
                resources=(
                    _view(RETURN, actual=late),  # just in time
                    _view(OUTDOOR, actual=None),  # one answer so far
                    _view(WATER, actual=late + 1),  # read too seldom
                    _view(PRESSURE, problem="not_found"),  # missing (for now)
                    _view(STAND_IN),
                    _view(UNPAIRED),
                ),
            ),
            "local-2": None,
        }
    )
    assert eligible_path(COMPRESSOR) and not eligible_path(UNPAIRED)
    assert all(eligible_path(path) for path in (RETURN, OUTDOOR, WATER, PRESSURE))
    assert selection.offered_paths() == {RETURN, COMPRESSOR} | (
        {STAND_IN} if eligible_path(STAND_IN) else set()
    )
    assert _selection({"local-1": None}).offered_paths() is None
    assert (
        _selection({"local-1": SimpleNamespace(resources=())}).offered_paths() is None
    )
    assert _selection({}).offered_paths() is None


def _resource(path: str, *, writable: bool = False) -> Resource:
    return Resource(path, metadata=ResourceMetadata(writable=writable))


@pytest.mark.parametrize("local", [True, False])
def test_oa_5a_n4_s04_the_plan_leaves_out_only_what_the_cloud_skips(
    local: bool,
) -> None:
    """OA-5a-N4-S04 (B2): in OL the plan leaves out a paired reading only if
    the local access offers it, it cannot be adjusted through the cloud and
    no control or calculation reads it from the cloud
    (_CLOUD_COPY_IN_USE); without a published local inventory, and in O,
    every reading counts (the plan reads less, never more)."""
    resources = {
        RETURN: _resource(RETURN),
        OUTDOOR: _resource(OUTDOOR),  # not in the local inventory
        WATER: _resource(WATER, writable=True),
        PRESSURE: _resource(PRESSURE),
        UNPAIRED: _resource(UNPAIRED),
    }
    source = SimpleNamespace(
        _base_plan=lambda: (open_web_api_read_plan("standard", local=local), local),
        connection=SimpleNamespace(runtime=Mock()),
        binding=SimpleNamespace(target_id="plant"),
        _resources=lambda gateway, given: given,
    )

    def skipped(offered: frozenset[str] | None) -> frozenset[str]:
        with patch.object(managed_open_web_api, "LocalSelection") as selection:
            selection.return_value.offered_paths.return_value = offered
            return OpenWebApiSource.local_skipped(source, Mock(), resources)  # type: ignore[arg-type]

    offered = frozenset({RETURN, WATER, PRESSURE, UNPAIRED})
    assert skipped(offered) == ({RETURN} if local else set())
    assert skipped(None) == set()
    assert skipped(frozenset()) == set()


MAIN = 1500.0  # the main interval of the plan of the fake coordinator


def _coordinator(
    skipped: dict[str, frozenset[str]],
    *,
    built: frozenset[str] = frozenset({RETURN}),
    pending: bool = False,
    published: dict[str, bool] | None = None,
) -> Any:
    """An OL coordinator with only what _follow_plan reads: its plan was
    built with the paired readings ``built``; the source gives ``skipped``
    (and with ``pending`` whether the local inventory is published) and
    records each new start it is asked for and the end of its first look."""
    coordinator = object.__new__(OpenWebApiCoordinator)
    asked: list[str] = []
    state = {"published": True} if published is None else published
    source = SimpleNamespace(
        connection=SimpleNamespace(quota=lambda gateway_id: 1000),
        local_skipped=lambda gateway, resources=None: skipped["now"],
        local_published=lambda: state["published"],
        local_looked=lambda: asked.append("looked"),
        rebuild_read_plan=lambda reason: asked.append(reason) or True,
    )
    coordinator._owa_source = source
    coordinator.gateway = SimpleNamespace(gateway_id="gateway-1")
    coordinator._plan_quota = 1000
    coordinator._quota_since = None
    coordinator._rebuild_reason = None
    coordinator._rebuild_asked = False
    coordinator._built_skipped = built
    coordinator._local_since = None
    coordinator._local_pending = pending
    coordinator._local_known_since = None
    coordinator._plan = SimpleNamespace(
        intervals={PollGroup.FAST: timedelta(seconds=MAIN)}
    )
    coordinator.asked = asked
    return coordinator


def test_oa_5a_n4_s03_a_new_plan_follows_a_change_that_holds_for_a_day() -> None:
    """OA-5a-N4-S03 (B2, as with q): other paired readings offered by the
    local access start a new plan (REBUILD_LOCAL_READINGS) only once the
    difference has held for 24 h; one that ends before starts the time anew;
    the new start is asked for once."""
    skipped = {"now": frozenset({RETURN})}
    coordinator = _coordinator(skipped)
    assert LOCAL_REBUILD_SECONDS == 86400
    assert coordinator._follow_plan(0.0) is None
    skipped["now"] = frozenset({RETURN, OUTDOOR})
    assert coordinator._follow_plan(10.0) is None
    assert coordinator._follow_plan(10.0 + LOCAL_REBUILD_SECONDS - 1) is None
    skipped["now"] = frozenset({RETURN})  # back before the day is over
    assert coordinator._follow_plan(10.0 + LOCAL_REBUILD_SECONDS - 0.5) is None
    skipped["now"] = frozenset()
    start = 10.0 + LOCAL_REBUILD_SECONDS
    assert coordinator._follow_plan(start) is None
    assert coordinator._follow_plan(start + LOCAL_REBUILD_SECONDS - 1) is None
    assert coordinator.asked == []
    end = start + LOCAL_REBUILD_SECONDS
    assert coordinator._follow_plan(end) == REBUILD_LOCAL_READINGS
    assert coordinator._follow_plan(end + 60) is None
    assert coordinator.asked == [REBUILD_LOCAL_READINGS]


def test_oa_5a_n4_s09_a_plan_built_before_the_local_inventory_looks_once() -> None:
    """OA-5a-N4-S09 (RV-OA-5a-N4 W-1): after a start of the access the OL
    plan is built before the local inventory is published and measured. One
    main interval after it is there (the time starts again while it is
    gone), a plan whose paired readings differ is computed anew once, at
    once and not after 24 h; that is its first look, later changes wait the
    24 h. With the same readings nothing starts, and a change after the
    look waits the 24 h."""
    published = {"published": False}
    skipped = {"now": frozenset({RETURN, OUTDOOR})}
    coordinator = _coordinator(
        skipped, built=frozenset(), pending=True, published=published
    )
    assert LOCAL_FIRST_INTERVALS == 1
    assert coordinator._follow_plan(0.0) is None  # not published yet
    published["published"] = True
    assert coordinator._follow_plan(100.0) is None
    published["published"] = False  # gone again: the time starts anew
    assert coordinator._follow_plan(200.0) is None
    published["published"] = True
    assert coordinator._follow_plan(300.0) is None
    assert coordinator._follow_plan(300.0 + MAIN - 1) is None
    assert coordinator.asked == []
    assert coordinator._follow_plan(300.0 + MAIN) == REBUILD_LOCAL_READINGS
    assert coordinator.asked == ["looked", REBUILD_LOCAL_READINGS]
    assert coordinator._follow_plan(300.0 + MAIN + 60) is None
    # The same readings as built: the look ends without a new start; a
    # change after it waits the 24 h.
    same = {"now": frozenset({RETURN})}
    looked = _coordinator(same, pending=True)
    assert looked._follow_plan(0.0) is None
    assert looked._follow_plan(MAIN) is None
    assert looked.asked == ["looked"] and not looked._local_pending
    same["now"] = frozenset()
    assert looked._follow_plan(MAIN + 60) is None
    assert looked._follow_plan(MAIN + 60 + LOCAL_REBUILD_SECONDS - 1) is None
    assert looked._follow_plan(MAIN + 60 + LOCAL_REBUILD_SECONDS) == (
        REBUILD_LOCAL_READINGS
    )


DAY = 86400.0


async def test_oa_5a_n4_s13_a_reading_of_the_discovery_counts_at_its_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S13 (round N2 of the long runs; OA-P-01 in the start phase): a discovery
    answers the main readings at 1000 s and ends at 1255 s. The main
    readings are next due one main interval after their answer (not after
    the end of the discovery), a slow group answered at the end one interval
    after that; a group the discovery did not answer keeps the deadline of
    the end. The next discovery starts with no answers."""
    clock = {"now": 0.0}
    monkeypatch.setattr(plant_coordinator, "monotonic", lambda: clock["now"])
    main, slow = 1200.0, 3600.0
    coordinator = object.__new__(OpenWebApiCoordinator)
    coordinator._paths_by_group = {
        PollGroup.FAST: (RETURN, OUTDOOR),
        PollGroup.SLOW: (WATER,),
        PollGroup.CONTROL: (PRESSURE,),
    }
    coordinator._poll_intervals = {
        PollGroup.FAST: timedelta(seconds=main),
        PollGroup.SLOW: timedelta(seconds=slow),
        PollGroup.CONTROL: timedelta(seconds=main),
    }
    coordinator.faults = SimpleNamespace(active_faults=())
    coordinator._answered_at = {RETURN: 0.0}  # of an earlier discovery
    coordinator.inventory = SimpleNamespace(resources=lambda gateway_id: {})
    coordinator.gateway = SimpleNamespace(gateway_id="gateway-1")
    coordinator._discovery = None
    seen: dict[str, Any] = {}

    def tell(resources: dict[str, Resource]) -> None:
        if seen["answered"] is not None:  # the coordinator listens
            seen["answered"](resources)

    async def run(*, fresh: bool = False) -> Any:
        clock["now"] = 1000.0
        tell({OUTDOOR: _resource(OUTDOOR)})
        clock["now"] = 1100.0
        tell({RETURN: _resource(RETURN), OUTDOOR: _resource(OUTDOOR)})
        clock["now"] = 1255.0
        tell({WATER: _resource(WATER)})
        return SimpleNamespace(state="partial", found={}, shape=None)

    def discovery(gateway: Any, inventory: Any, answered: Any = None) -> Any:
        seen["answered"] = answered
        return SimpleNamespace(async_run=run)

    coordinator._owa_source = SimpleNamespace(
        connection=SimpleNamespace(discovery=discovery)
    )

    async def base(self: Any, **options: Any) -> dict[str, Any]:
        await self._discover_resources()
        end = plant_coordinator.monotonic()
        self._next_update = {  # as the plant coordinator sets them at the end
            group: end + interval.total_seconds()
            for group, interval in self._poll_intervals.items()
        }
        return {}

    monkeypatch.setattr(BoschBuderusDataUpdateCoordinator, "_async_discover_data", base)
    await coordinator._async_discover_data(announce=False)
    assert coordinator._answered_at == {OUTDOOR: 1000.0, RETURN: 1100.0, WATER: 1255.0}
    # The discovery of the access hands every answer on, after the inventory.
    monkeypatch.setattr(managed_open_web_api, "gate_store", lambda hass: None)
    monkeypatch.setattr(managed_open_web_api, "GateStoreProgress", Mock())
    monkeypatch.setattr(
        managed_open_web_api,
        "OpenWebApiDiscovery",
        lambda *a, **k: SimpleNamespace(**k),
    )
    connection = object.__new__(OpenWebApiConnection)
    connection.hass, connection.connection_id, connection._epoch = None, "web", 1
    connection.entry = SimpleNamespace(entry_id="entry")
    connection.catalog = lambda gateway: object()  # type: ignore[method-assign]
    connection._provider = lambda: Mock()  # type: ignore[method-assign]
    inventory, answers = Mock(), []
    made = connection.discovery(
        SimpleNamespace(gateway_id="gateway-1"), inventory, answered=answers.append
    )
    made.on_found({RETURN: _resource(RETURN)})
    assert inventory.record.call_count == 1
    assert answers == [{RETURN: _resource(RETURN)}]
    assert coordinator._next_update == {
        PollGroup.FAST: 1000.0 + main,
        PollGroup.SLOW: 1255.0 + slow,
        PollGroup.CONTROL: 1255.0 + main,
    }


@pytest.mark.multiday
async def test_oa_5a_n4_s11_an_ol_day_after_the_first_look_keeps_its_plan(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S11 (B2, RV-OA-5a-N4 W-1; OA-P-02 with the running plan):
    more than 25 h of an OL entry with the real client against the
    simulator. The first look at the local inventory ends within one main
    interval after it came and starts at most one new source; after it the
    source runs a whole day without another start, the cloud reads none of
    the paired readings the running plan leaves out, and the requests of
    the gateway in 24 h stay within the share of OL (0.25 q)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await run_for(harness, SETTLE)
        main = running(harness).read_plan.intervals[PollGroup.FAST]
        await run_for(harness, main.total_seconds())
        await run_for(harness, 2 * STEP)
        coordinator = running(harness)
        source = coordinator._owa_source
        assert source.binding_id in source.connection.local_looked
        start = harness.clock.monotonic()
        for _hour in range(25):
            await run_for(harness, 3600)
            assert running(harness) is coordinator, "a new source within the day"
        rows = [
            entry
            for entry in harness.simulator.journal
            if entry.monotonic >= start and entry.gateway_id is not None
        ]
        read = {path for entry in rows if entry.status == 200 for path in entry.paths}
        assert not read & coordinator._built_skipped
        times = sorted(entry.monotonic for entry in rows)
        most = max(
            sum(1 for moment in times if begin <= moment < begin + DAY)
            for begin in times
        )
        share = coordinator.read_plan.quota_share or 0.0
        assert most <= share * coordinator._plan_quota, (most, share)


async def test_oa_5a_n4_s02_an_ol_plan_counts_by_the_local_inventory(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S02 (B2, RV-OA-5a-N4 W-1; AK-24, OA-P-02 in short): an OL
    entry with the real client against the simulator. One main interval
    after the local inventory came the running plan has had its first look:
    it leaves out exactly the paired readings the local access reads in time
    that the cloud skips, and counts every other path of the inventory the
    Open Web API offers. The cloud reads none of the readings the running
    plan leaves out (the plan counts none too few; the local access of the
    harness reads its paired readings less often than their period, so the
    cloud reads them and the plan counts them). A local outage of an hour
    keeps the inventory and starts no new source."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await run_for(harness, SETTLE)
        main = running(harness).read_plan.intervals[PollGroup.FAST]
        await run_for(harness, main.total_seconds())
        await run_for(harness, 2 * STEP)
        coordinator = running(harness)
        source = coordinator._owa_source
        gateway = coordinator.gateway
        assert source.binding_id in source.connection.local_looked
        assert not coordinator._local_pending
        selection = LocalSelection(source.connection.runtime, source.binding.target_id)
        offered = selection.offered_paths()
        assert offered is not None, "the local access published no inventory"
        catalog = source.connection.catalog(gateway)
        inventory = {
            path: resource
            for path, resource in source._resources(gateway, None).items()
            if catalog is None or catalog.allows("GET", path)
        }
        expected = {
            path
            for path, resource in inventory.items()
            if path in offered
            and eligible_path(path)
            and not resource.metadata.writable
            and path not in {PRESSURE, "/dhwCircuits/dhw1/currentSetpoint"}
        }
        assert source.local_skipped(gateway) == expected
        assert coordinator._built_skipped == expected
        assert sum(coordinator._built_counts.values()) == len(inventory) - len(expected)
        # The paired readings the cloud reads all the same count.
        assert {RETURN, OUTDOOR} <= inventory.keys()
        assert not {RETURN, OUTDOOR} & coordinator._built_skipped
        start = harness.clock.monotonic()
        await run_for(harness, 2 * STEP + 1800)
        read = {
            path
            for entry in harness.simulator.journal
            if entry.monotonic >= start and entry.status == 200
            for path in entry.paths
        }
        assert read, "the cloud read nothing"
        assert not read & coordinator._built_skipped
        harness.outage("local", True)
        await run_for(harness, 3600)
        assert selection.offered_paths() is not None
        assert source.local_skipped(gateway) >= expected
        assert running(harness) is coordinator
        assert not coordinator._rebuild_asked
        harness.outage("local", False)
