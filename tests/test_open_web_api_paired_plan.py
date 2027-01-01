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

import math
from datetime import timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch_buderus_heating import coordinator as plant_coordinator
from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.coordinator import (
    POLL_DUE_TOLERANCE_SECONDS,
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.local_polling import (
    inventory as local_inventory,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    late_after,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    eligible_path,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    LOCAL_EQUAL_SECONDS,
    LOCAL_FIRST_INTERVALS,
    LOCAL_REBUILD_SECONDS,
    REBUILD_DISCOVERY,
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
from custom_components.bosch_buderus_heating.read_plan import (
    PairedReads,
    open_web_api_read_plan,
)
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
    coordinator._next_update = {PollGroup.FAST: 0.0}
    coordinator.data = {}
    coordinator.last_update_success = True
    coordinator.asked = asked
    return coordinator


def test_oa_5a_n4_s03_a_new_plan_follows_a_change_that_holds_for_a_day() -> None:
    """OA-5a-N4-S03 (B2, as with q; K-6 of RV-OA-5a-N4): other paired
    readings offered by the local access start a new plan
    (REBUILD_LOCAL_READINGS) once the difference has held for 24 h. Only
    readings equal to the plan's for LOCAL_EQUAL_SECONDS end a difference
    (asymmetric): equal for a moment, or for less than that, it goes on;
    the new start is asked for once."""
    assert LOCAL_REBUILD_SECONDS == 86400
    assert LOCAL_EQUAL_SECONDS == 3600
    same, other = frozenset({RETURN}), frozenset({RETURN, OUTDOOR})
    day, equal = LOCAL_REBUILD_SECONDS, LOCAL_EQUAL_SECONDS
    for back_for in (0.5, equal - 1):
        skipped = {"now": same}
        coordinator = _coordinator(skipped)
        assert coordinator._follow_plan(0.0) is None
        skipped["now"] = other
        assert coordinator._follow_plan(10.0) is None
        skipped["now"] = same  # in time again, not long enough
        assert coordinator._follow_plan(100.0) is None
        assert coordinator._follow_plan(100.0 + back_for) is None
        skipped["now"] = other
        assert coordinator._follow_plan(101.0 + back_for) is None
        # Equal again for a moment, an hour after the first moment.
        skipped["now"] = same
        assert coordinator._follow_plan(101.0 + back_for + equal) is None
        skipped["now"] = other
        assert coordinator._follow_plan(102.0 + back_for + equal) is None
        assert coordinator._follow_plan(10.0 + day - 1) is None
        assert coordinator.asked == []
        assert coordinator._follow_plan(10.0 + day) == REBUILD_LOCAL_READINGS
        assert coordinator._follow_plan(10.0 + day + 60) is None
        assert coordinator.asked == [REBUILD_LOCAL_READINGS]
    # Equal for LOCAL_EQUAL_SECONDS: the difference ended, a new one counts
    # from its own start.
    skipped = {"now": same}
    coordinator = _coordinator(skipped)
    skipped["now"] = other
    assert coordinator._follow_plan(10.0) is None
    skipped["now"] = same
    assert coordinator._follow_plan(100.0) is None
    assert coordinator._follow_plan(100.0 + equal) is None
    skipped["now"] = other
    start = 101.0 + equal
    assert coordinator._follow_plan(start) is None
    assert coordinator._follow_plan(10.0 + day) is None
    assert coordinator._follow_plan(start + day - 1) is None
    assert coordinator.asked == []
    assert coordinator._follow_plan(start + day) == REBUILD_LOCAL_READINGS
    assert coordinator.asked == [REBUILD_LOCAL_READINGS]


def test_oa_5a_n4_s09_a_plan_built_before_the_local_inventory_looks_once() -> None:
    """OA-5a-N4-S09 (RV-OA-5a-N4 W-1, K-1): after a start of the access the
    OL plan is built before the local inventory is published and measured.
    One main interval after it is there (the time starts again while it is
    gone), at the next deadline of the main readings and before that cycle
    reads, a plan whose paired readings differ is computed anew once, at
    once and not after 24 h: the cycle reads nothing, the start reads of the
    new source take its place (no main reading twice). That is its first
    look, later changes wait the 24 h. With the same readings nothing starts
    and the cycle reads as planned. In an outage of the cloud (the last cycle
    failed) the look waits for a deadline after a cycle that succeeded
    (K-5)."""
    published = {"published": False}
    skipped = {"now": frozenset({RETURN, OUTDOOR})}
    coordinator = _coordinator(
        skipped, built=frozenset(), pending=True, published=published
    )
    assert LOCAL_FIRST_INTERVALS == 1
    assert coordinator._follow_plan(0.0) is None  # not published yet
    assert not coordinator._look_now(0.0)
    published["published"] = True
    assert coordinator._follow_plan(100.0) is None
    published["published"] = False  # gone again: the time starts anew
    assert coordinator._follow_plan(200.0) is None
    published["published"] = True
    assert coordinator._follow_plan(300.0) is None
    assert not coordinator._look_now(300.0 + MAIN - 1)  # the main readings are due
    # A main interval after it came, between two deadlines of the main
    # readings: the look waits for the next one, the cycles start nothing.
    due = 300.0 + MAIN + 600.0
    coordinator._next_update = {PollGroup.FAST: due}
    assert not coordinator._look_now(300.0 + MAIN)
    assert coordinator._follow_plan(300.0 + MAIN) is None
    assert not coordinator._look_now(due - POLL_DUE_TOLERANCE_SECONDS - 1)
    assert coordinator.asked == []
    assert coordinator._look_now(due - POLL_DUE_TOLERANCE_SECONDS)
    assert coordinator.asked == ["looked", REBUILD_LOCAL_READINGS]
    assert not coordinator._local_pending
    assert not coordinator._look_now(due + 60)
    assert coordinator._follow_plan(due + 60) is None
    assert coordinator.asked == ["looked", REBUILD_LOCAL_READINGS]
    # K-5: in an outage of the cloud the look waits for a cycle that
    # succeeded, then comes at a deadline of the main readings.
    outage = _coordinator(skipped, built=frozenset(), pending=True, published=published)
    outage._follow_plan(0.0)
    outage.last_update_success = False
    assert not outage._look_now(MAIN)
    assert outage._local_pending and outage.asked == []
    outage.last_update_success = True
    assert outage._look_now(MAIN + 60)
    assert outage.asked == ["looked", REBUILD_LOCAL_READINGS]
    # The inventory is gone at the deadline: no look, its time starts anew.
    gone = _coordinator(skipped, built=frozenset(), pending=True, published=published)
    gone._follow_plan(0.0)
    published["published"] = False
    assert not gone._look_now(MAIN)
    published["published"] = True
    assert not gone._look_now(MAIN + 1)
    assert gone._local_known_since is None and gone.asked == []
    # The same readings as built: the look ends without a new start and the
    # cycle reads; a change after it waits the 24 h.
    same = {"now": frozenset({RETURN})}
    looked = _coordinator(same, pending=True)
    assert looked._follow_plan(0.0) is None
    assert not looked._look_now(MAIN)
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
    coordinator._cloud_answered = set()
    coordinator._doubtful = {}
    coordinator._found_now = False
    coordinator.inventory = SimpleNamespace(
        resources=lambda gateway_id: {}, refused=lambda gateway_id: {}
    )
    coordinator.gateway = SimpleNamespace(gateway_id="gateway-1")
    coordinator.hass = SimpleNamespace(data={})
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
        return SimpleNamespace(state="partial", found={}, shape=None, leaf_answers=[])

    def discovery(gateway: Any, inventory: Any, answered: Any = None) -> Any:
        seen["answered"] = answered
        return SimpleNamespace(async_run=run, open_paths=tuple)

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
    it leaves out exactly the paired readings the local access read in time
    at the look that the cloud skips, and counts every other path of the
    inventory the Open Web API offers; the readings the cloud reads all the
    same are never left out. The local access of the harness reads its
    paired readings mostly less often than their period (the plan counts
    them); one it read in time only at the look stays left out, and the
    cloud reads it as a stand-in at most once per main interval while its
    local value ended (OA-P-17). A local outage of an hour keeps the
    inventory and starts no new source."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    looked: list[tuple[frozenset[str], frozenset[str] | None]] = []
    look = OpenWebApiSource.local_looked

    def note(self: OpenWebApiSource) -> None:
        gateway = self.coordinator.gateway
        selection = LocalSelection(self.connection.runtime, self.binding.target_id)
        looked.append((self.local_skipped(gateway), selection.offered_paths()))
        look(self)

    monkeypatch.setattr(OpenWebApiSource, "local_looked", note)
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
        assert len(looked) == 1, looked
        skipped, offered = looked[0]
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
        assert skipped == expected
        assert coordinator._built_skipped == expected
        assert sum(coordinator._built_counts.values()) == len(inventory) - len(expected)
        # The paired readings the cloud reads all the same count.
        assert {RETURN, OUTDOOR, PRESSURE} <= inventory.keys()
        assert PRESSURE not in coordinator._built_skipped
        start = harness.clock.monotonic()
        window = 2 * STEP + 1800
        await run_for(harness, window)
        rows = [
            entry
            for entry in harness.simulator.journal
            if entry.monotonic >= start and entry.status == 200
        ]
        assert rows, "the cloud read nothing"
        most = math.ceil(window / main.total_seconds())
        for path in coordinator._built_skipped:
            times = [entry.monotonic for entry in rows if path in entry.paths]
            assert len(times) <= most, (path, times)
        selection = LocalSelection(source.connection.runtime, source.binding.target_id)
        harness.outage("local", True)
        await run_for(harness, 3600)
        assert selection.offered_paths() is not None
        assert running(harness) is coordinator
        assert not coordinator._rebuild_asked
        harness.outage("local", False)


def test_oa_5a_n4_s17_one_look_per_access_and_binding() -> None:
    """OA-5a-N4-S17 (RV-OA-5a-N4 K-3): the first look at the local inventory
    is due once per start of the access and binding: after it a new source
    of the same binding (the one the look started) does not look again, a
    source of another binding of the access still does; a plan that reads
    the paired readings anyway and a plant without a local access never
    look."""
    plan = SimpleNamespace(paired_reads=PairedReads.SKIP_WHILE_LOCAL)
    connection = SimpleNamespace(local_looked=set())

    def source(binding_id: str, *, local: bool = True, reads: Any = plan) -> Any:
        made = object.__new__(OpenWebApiSource)
        made.connection = connection
        made.binding_id = binding_id
        made._base_plan = lambda: (reads, local)
        return made

    first = source("binding-1")
    assert first.local_look_due()
    first.local_looked()
    assert connection.local_looked == {"binding-1"}
    assert not first.local_look_due()
    assert not source("binding-1").local_look_due(), "the new source looks again"
    assert source("binding-2").local_look_due()
    assert not source("binding-3", local=False).local_look_due()
    every = SimpleNamespace(paired_reads=PairedReads.SLOWER)
    assert not source("binding-4", reads=every).local_look_due()


async def test_oa_5a_n4_s14_the_first_look_reads_no_main_reading_twice(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S14 (RV-OA-5a-N4 K-1, K-3): an OL entry with the real client
    against the simulator, its local access taken as reading in time (B2
    acts). The first look after the start builds one new plan that leaves
    the paired readings out; it comes at a deadline of the main readings, and
    the start reads of the new source take the place of that cycle: around
    the new start no main reading and no fault list is read again before
    its interval, and the new source reads them soon after the look. The
    new source of the same binding does not look again (one look per
    access)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    monkeypatch.setattr(local_inventory, "late_after", lambda interval: 1e9)
    rebuilds: list[tuple[float, str]] = []
    asked = OpenWebApiSource.rebuild_read_plan
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:

        def note(self: OpenWebApiSource, reason: str) -> bool:
            rebuilds.append((harness.clock.monotonic(), reason))
            return asked(self, reason)

        monkeypatch.setattr(OpenWebApiSource, "rebuild_read_plan", note)

        def looks() -> list[float]:
            return [at for at, reason in rebuilds if reason == REBUILD_LOCAL_READINGS]

        end = harness.clock.monotonic() + 2 * SETTLE
        while not looks() and harness.clock.monotonic() < end:
            await run_for(harness, STEP)
        assert looks(), rebuilds
        look = looks()[0]
        await run_for(harness, 2 * STEP)
        main = running(harness).read_plan.intervals[PollGroup.FAST].total_seconds()
        await run_for(harness, main)
        assert looks() == [look], rebuilds
        coordinator = running(harness)
        source = coordinator._owa_source
        assert coordinator._built_skipped, "B2 left no paired reading out"
        assert source.binding_id in source.connection.local_looked
        assert not source.local_look_due() and not coordinator._local_pending
        spaced = {
            path: (group, coordinator.read_plan.intervals[group].total_seconds())
            for group in (PollGroup.FAST, PollGroup.NOTIFICATIONS)
            for path in coordinator._paths_by_group.get(group, ())
        }
        reads: dict[str, list[float]] = {}
        for entry in harness.simulator.journal:
            if (
                entry.gateway_id is not None
                and entry.status == 200
                and look - main / 2 <= entry.monotonic
            ):
                for path in entry.paths:
                    if path in spaced:
                        reads.setdefault(path, []).append(entry.monotonic)
        assert {spaced[path][0] for path in reads} == {
            PollGroup.FAST,
            PollGroup.NOTIFICATIONS,
        }
        for path, times in reads.items():
            assert min(times) - look <= 300, (path, times, look)
            gaps = [later - earlier for earlier, later in pairwise(times)]
            assert all(gap >= 0.9 * spaced[path][1] for gap in gaps), (path, times)


def _active_b2(harness: ChaosHarness, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The local access of the harness taken as reading in time (B2 acts);
    the new plans the sources ask for, with their time and reason."""
    monkeypatch.setattr(local_inventory, "late_after", lambda interval: 1e9)
    rebuilds: list[tuple[float, str]] = []
    asked = OpenWebApiSource.rebuild_read_plan

    def note(self: OpenWebApiSource, reason: str) -> bool:
        rebuilds.append((harness.clock.monotonic(), reason))
        return asked(self, reason)

    monkeypatch.setattr(OpenWebApiSource, "rebuild_read_plan", note)
    return rebuilds


def _looks(rebuilds: list[tuple[float, str]]) -> list[float]:
    return [at for at, reason in rebuilds if reason == REBUILD_LOCAL_READINGS]


def _current(harness: ChaosHarness) -> OpenWebApiCoordinator | None:
    try:
        return running(harness)
    except AssertionError:  # between two sources
        return None


DOWN = frozenset({"unavailable", "unknown"})
# The fault counters show a state once the new source read the fault list.
FAULT_COUNTERS = ("active_faults", "active_notifications")
K4_REST = (
    "RV-OA-5a-N4 K-4, the rest, owned by OA-ON (managed_platforms.py): the "
    "entity platform removes the entities of the old source and adds those "
    "of the new one when the published source changes, so every entity "
    "writes the state unavailable for a moment (no time of the clock passes)"
)


async def _through_the_new_plan(
    hass: HomeAssistant, harness: ChaosHarness, monkeypatch: pytest.MonkeyPatch
) -> tuple[float, dict[str, tuple[str, Any]], dict[str, list[tuple[float, str]]], Any]:
    """An OL entry whose first look starts a new plan (B2 acts), up to one
    main interval after the look: the time of the look, the sensors shown
    right before it (state, source), every change of a sensor state after
    it (time of the clock, state) and the coordinator before the look."""
    rebuilds = _active_b2(harness, monkeypatch)
    changes: dict[str, list[tuple[float, str]]] = {}

    @callback
    def record(event: Event[Any]) -> None:
        new = event.data.get("new_state")
        if new is not None and new.domain == "sensor":
            changes.setdefault(new.entity_id, []).append(
                (harness.clock.monotonic(), new.state)
            )

    def shown() -> dict[str, tuple[str, Any]]:
        return {
            state.entity_id: (state.state, state.attributes.get("source"))
            for state in hass.states.async_all("sensor")
        }

    stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
    before = shown()
    end = harness.clock.monotonic() + 2 * SETTLE
    previous = None
    while not _looks(rebuilds) and harness.clock.monotonic() < end:
        before = shown()
        previous = _current(harness)
        changes.clear()
        await run_for(harness, STEP)
    if not _looks(rebuilds):
        pytest.fail(f"no look started a new plan: {rebuilds}")
    look = _looks(rebuilds)[0]
    main = None
    while main is None or harness.clock.monotonic() < look + main:
        await run_for(harness, STEP)
        coordinator = _current(harness)
        if main is None and coordinator is not None:
            main = coordinator.read_plan.intervals[PollGroup.FAST].total_seconds()
    stop()
    return look, before, changes, previous


def _down_seconds(changes: list[tuple[float, str]], end: float) -> list[float]:
    """How long each spell of unavailable or unknown lasted (time of the
    clock; 0 for a state written and replaced at the same moment)."""
    spells: list[float] = []
    since: float | None = None
    for at, state in changes:
        if state in DOWN and since is None:
            since = at
        elif state not in DOWN and since is not None:
            spells.append(at - since)
            since = None
    if since is not None:
        spells.append(end - since)
    return spells


async def test_oa_5a_n4_s18_the_display_holds_through_the_new_plan_of_the_look(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S18 (RV-OA-5a-N4 K-4): an OL entry whose first look starts a
    new plan (B2 acts). Every state change after the look is recorded, not
    only the state at each wake-up (a state shown for a moment counts).
    The view of the old source stays shown until the new source publishes
    and the new source shows the values read so far until it read them
    itself (K-4): no sensor shown right before the look, from the local
    access or from the cloud, is unavailable for any time of the clock;
    the fault counters at most until the new source read the fault list
    (less than a wake-up). Before, every sensor went unavailable at the new
    start and those of the cloud stayed so until the first reading of the
    new source."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        look, before, changes, previous = await _through_the_new_plan(
            hass, harness, monkeypatch
        )
        end = harness.clock.monotonic()
        # The view handed over ended when the new source published: no value
        # of it stays current, no timer of it runs.
        assert previous is not None and previous is not running(harness)
        assert previous._validity_unsub is None
        assert all(snapshot.ended for snapshot in (previous.data or {}).values())
    shown = {entity for entity, (state, _) in before.items() if state not in DOWN}
    local = {entity for entity in shown if before[entity][1] == "local"}
    if not local or not shown - local:
        pytest.fail(f"no sensor shown locally and from the cloud: {before}")
    assert look < end
    for entity in sorted(shown):
        spells = _down_seconds(changes.get(entity, []), end)
        if entity.endswith(FAULT_COUNTERS):
            assert all(spell < STEP for spell in spells), (entity, spells)
        else:
            assert all(spell == 0 for spell in spells), (entity, spells)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=K4_REST)
async def test_oa_5a_n4_s18_no_sensor_is_unavailable_for_a_moment(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S18 (RV-OA-5a-N4 K-4, the rest): through the new plan of the
    look no sensor shown before writes the state unavailable at all, also
    not for a moment (K4_REST)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        _, before, changes, _ = await _through_the_new_plan(hass, harness, monkeypatch)
    down = sorted(
        entity
        for entity, (state, _) in before.items()
        if state not in DOWN
        and not entity.endswith(FAULT_COUNTERS)
        and any(new in DOWN for _, new in changes.get(entity, []))
    )
    assert down == [], down


async def test_oa_5a_n4_s19_no_look_in_an_outage_of_the_cloud(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S19 (RV-OA-5a-N4 K-5): an OL entry whose first look would
    start a new plan (B2 acts). The local inventory has come, then the cloud
    fails and a cycle failed. The deadline of the look falls
    into the outage: no new plan, no new source, and the cycle of the look
    does not report the plant as read; after the outage the look comes at a
    later deadline, once."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        rebuilds = _active_b2(harness, monkeypatch)
        end = harness.clock.monotonic() + 2 * SETTLE
        coordinator = None
        while coordinator is None and harness.clock.monotonic() < end:
            await run_for(harness, STEP)
            current = _current(harness)
            # OA-5a-N5: the source that the look concerns, not one whose
            # complete discovery asked for a new plan already: that plan
            # takes the local inventory in, its look changes nothing. The
            # first ask of the discovery is turned down (the source is still
            # starting) and comes again with the next cycle; the outage in
            # between held it and the look never came (2 in 3 runs red).
            if (
                current is not None
                and current._local_pending
                and current._local_known_since is not None
                and current._rebuild_reason is None
                and not current._rebuild_asked
            ):
                coordinator = current
        assert coordinator is not None, "the local inventory did not come"
        assert not _looks(rebuilds)
        main = coordinator.read_plan.intervals[PollGroup.FAST].total_seconds()
        harness.outage("cloud", True)
        # A cycle in the outage failed before the look is due (the gate
        # spaces the cycles of the harness up to the deadline of the look).
        coordinator.async_set_update_error(UpdateFailed("outage of the cloud"))
        assert not coordinator.last_update_success
        assert coordinator._local_pending
        down_until = harness.clock.monotonic() + main + 3 * STEP
        while harness.clock.monotonic() < down_until:
            await run_for(harness, STEP)
            assert running(harness) is coordinator, rebuilds
            assert not coordinator.last_update_success
        assert not _looks(rebuilds) and coordinator._local_pending
        harness.outage("cloud", False)
        up_until = harness.clock.monotonic() + 2 * main + 3 * STEP
        while not _looks(rebuilds) and harness.clock.monotonic() < up_until:
            await run_for(harness, STEP)
        await run_for(harness, 3 * STEP)
        assert len(_looks(rebuilds)) == 1, rebuilds
        assert running(harness)._built_skipped, "B2 left no paired reading out"


async def test_oa_t1d_s33_the_plan_of_the_discovery_comes_after_an_outage_no_look(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-T1d-S33 (RV-OA-LL round 9 KL-2, the twin of OA-5a-N4-S19): an OL
    entry whose first complete discovery asks for a new plan; the source
    turns the ask down while it starts (held here until the cloud is back),
    the local inventory comes, then the cloud fails and a cycle failed. In
    the outage no new plan and no new source; after it the first cycle that
    succeeds starts the plan of the discovery, which takes the local
    inventory in (B2 leaves paired readings out), and no look comes, neither
    before that plan nor after it."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        rebuilds = _active_b2(harness, monkeypatch)
        noted = OpenWebApiSource.rebuild_read_plan
        held: list[float] = []
        hold = [True]

        def starting(self: OpenWebApiSource, reason: str) -> bool:
            if hold[0] and reason == REBUILD_DISCOVERY:
                held.append(harness.clock.monotonic())
                return False  # turned down: the source still starts
            return noted(self, reason)

        monkeypatch.setattr(OpenWebApiSource, "rebuild_read_plan", starting)
        end = harness.clock.monotonic() + 2 * SETTLE
        coordinator = None
        while coordinator is None and harness.clock.monotonic() < end:
            await run_for(harness, STEP)
            current = _current(harness)
            if (
                current is not None
                and current._local_pending
                and current._local_known_since is not None
                and current._rebuild_reason == REBUILD_DISCOVERY
                and not current._rebuild_asked
                and held
            ):
                # Due and turned down at least once (before the first ask
                # the plan is due the same way).
                coordinator = current
        assert coordinator is not None, ("no plan of the discovery due", held)
        assert held and not _looks(rebuilds), rebuilds
        main = coordinator.read_plan.intervals[PollGroup.FAST].total_seconds()
        harness.outage("cloud", True)
        coordinator.async_set_update_error(UpdateFailed("outage of the cloud"))
        down_until = harness.clock.monotonic() + main + 3 * STEP
        while harness.clock.monotonic() < down_until:
            await run_for(harness, STEP)
            assert running(harness) is coordinator, rebuilds
            assert not coordinator.last_update_success
        assert not rebuilds, rebuilds
        hold[0] = False
        harness.outage("cloud", False)
        up_until = harness.clock.monotonic() + 2 * main + 3 * STEP
        while _current(harness) in (coordinator, None) and (
            harness.clock.monotonic() < up_until
        ):
            await run_for(harness, STEP)
        fresh = running(harness)
        assert fresh is not coordinator, rebuilds
        assert [reason for _, reason in rebuilds] == [REBUILD_DISCOVERY], rebuilds
        assert fresh._built_skipped, (
            "the plan of the discovery left no paired reading out"
        )
        # A further main interval: no look of the new plan either.
        await run_for(harness, main + 3 * STEP)
        assert running(harness) is fresh, rebuilds
        assert not _looks(rebuilds), rebuilds
