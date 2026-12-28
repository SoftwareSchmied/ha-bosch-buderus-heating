"""LAT01 B: two read tracks (signals, data points), their load and sensors."""

from __future__ import annotations

import asyncio
import json
import statistics
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from custom_components.bosch_buderus_heating import gateway_reachable
from custom_components.bosch_buderus_heating import local_load_sensors as sensors
from custom_components.bosch_buderus_heating.local_api.catalog import (
    make_request,
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_budget import (
    MAXIMUM_START_GAP,
    MINIMUM_START_GAP,
    TRACKS,
    LocalReadBudget,
    ReadTrack,
    track_for,
)
from custom_components.bosch_buderus_heating.local_keepalive import ConnectionKind
from custom_components.bosch_buderus_heating.local_polling.capacity import (
    BORROW_SHARE,
    ReadLoad,
    TrackLoad,
    borrowable_seconds,
    combine,
    fast_estimate,
    needed_starts,
    read_load,
)
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.planner import (
    Lane,
    PollPlanner,
)
from custom_components.bosch_buderus_heating.local_read import (
    LocalReadClient,
    ReadResult,
    ReadState,
    _Attempt,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LOCAL_PAUSE_REASONS,
    LocalSelection,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.local_transport import (
    CertificateBinding,
    PortRole,
)
from custom_components.bosch_buderus_heating.managed_local import LocalSource
from tests.test_local_brake import Profile, simulate_plant
from tests.test_local_budget import Clock
from tests.test_local_polling import history, no_discovery, success
from tests.test_local_probe import CONTEXT
from tests.test_local_throughput import service as service
from tests.test_local_transport import TOKEN
from tests.test_managed_local import prepared as prepared
from tests.test_managed_local import ready, wait_until

COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
GATEWAY = "000123"
SIGNALS, DATA = ReadTrack.SIGNALS, ReadTrack.DATA_POINTS
DASH = "\u2013"
DATA_POINT = request_for_path("/heatSources/actualSupplyTemperature")
OTHER_POINT = request_for_path("/heatSources/returnTemperature")
SIGNAL_LIST = request_for_path("/signals")
THIRD_POINT = request_for_path("/heatingCircuits/hc2/currentRoomSetpoint")


def signal(name="SRC.OutdoorTemp"):
    return make_request(
        "/signals/{signalId}", parameters={"signalId": name}, signal_ids=(name,)
    )


# ------------------------------------------------------------ the budget


def test_signals_and_the_signal_list_run_in_the_signal_track():
    assert track_for("/signals/{signalId}") is SIGNALS
    assert track_for(SIGNAL_LIST.definition.template) is SIGNALS
    assert track_for(DATA_POINT.definition.template) is DATA
    assert track_for("/notifications") is DATA


def test_one_read_per_track_and_two_at_most():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    data = budget.claim(track=DATA)
    signal_lease = budget.claim(track=SIGNALS)
    assert data is not None and signal_lease is not None
    assert (data.track, signal_lease.track) == (DATA, SIGNALS)
    clock.advance(5)
    assert budget.claim(track=DATA) is None
    assert budget.claim(track=SIGNALS) is None
    assert budget.busy_for(DATA) and budget.busy_for(SIGNALS) and budget.busy
    budget.release(data)
    assert not budget.busy_for(DATA) and budget.busy_for(SIGNALS)
    assert not budget.busy
    assert budget.claim(track=DATA) is not None


def test_each_track_has_its_own_spacing_from_the_average():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    for _ in range(32):
        budget.observe(0.36, track=SIGNALS)
        budget.observe(0.031, track=DATA)
    assert budget.start_gap(track=SIGNALS) == pytest.approx(0.46)
    assert budget.start_gap(track=DATA) == MINIMUM_START_GAP
    assert budget.average_response(SIGNALS) == pytest.approx(0.36)
    # Starts are spaced per track: a data point starts right after a signal.
    first = budget.claim(track=SIGNALS)
    budget.release(first)
    assert budget.start_wait(track=SIGNALS) == pytest.approx(0.46)
    assert budget.start_wait(track=DATA) == 0
    assert budget.claim(track=DATA) is not None
    # The average follows one slow answer at once (a median would not).
    budget.observe(2.0, track=SIGNALS)
    expected = (31 * 0.36 + 2.0) / 32 + 0.1
    assert budget.start_gap(track=SIGNALS) == pytest.approx(expected)
    assert budget.start_gap(track=SIGNALS) > 0.46 + 0.05
    for _ in range(32):
        budget.observe(5.0, track=SIGNALS)
    assert budget.start_gap(track=SIGNALS) == MAXIMUM_START_GAP


def test_the_brake_and_a_pause_hold_for_both_tracks():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    for _ in range(32):
        budget.observe(0.36, track=SIGNALS)
    budget.brake("server_error")
    assert budget.brake_active
    assert budget.start_gap(track=DATA) == pytest.approx(0.2)
    assert budget.start_gap(track=SIGNALS) == pytest.approx(0.92)
    clock.advance(300)
    assert budget.start_gap(track=DATA) == pytest.approx(0.1)
    budget.defer(30)
    for track in TRACKS:
        assert budget.claim(track=track) is None
        assert budget.start_wait(track=track) == pytest.approx(30)


def test_the_spacing_without_the_brake_is_available_per_track():
    """Package C: what a reading costs, whether the brake is active or not."""
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    for _ in range(32):
        budget.observe(0.36, track=SIGNALS)
    budget.brake("timeout")
    assert budget.start_gap(track=SIGNALS, braked=False) == pytest.approx(0.46)
    assert budget.start_gap(track=DATA, braked=False) == pytest.approx(0.1)
    assert budget.start_gap(track=SIGNALS) == pytest.approx(0.92)
    assert budget.start_gap(track=DATA) == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("average_ms", "spacing_ms"),
    [
        (31, 100),
        (80, 120),
        (200, 300),
        (360, 460),
        (600, 700),
        (900, 1000),
        (1500, 1000),
        (None, 100),
    ],
)
def test_the_spacing_is_the_average_plus_a_bounded_margin(average_ms, spacing_ms):
    """Average + min(half of it, 100 ms), at least 100 ms, at most 1 s;
    the brake doubles it, still at most 1 s."""
    budget = LocalReadBudget(CONTEXT, clock=Clock())
    if average_ms is not None:
        for _ in range(32):
            budget.observe(average_ms / 1000, track=SIGNALS)
    assert round(budget.start_gap(track=SIGNALS) * 1000) == spacing_ms
    budget.brake("timeout")
    braked = min(1000, 2 * spacing_ms)
    assert round(budget.start_gap(track=SIGNALS) * 1000) == braked
    assert round(budget.start_gap(track=SIGNALS, braked=False) * 1000) == spacing_ms


async def test_a_setup_operation_holds_both_tracks():
    budget = LocalReadBudget(CONTEXT)
    async with budget.slot(is_current=lambda: True) as lease:
        assert lease.track is None and lease.exclusive
        for track in TRACKS:
            assert budget.busy_for(track) and budget.claim(track=track) is None
    # Without a waiting set-up operation, a running one itself holds both
    # tracks, and each track waits its own spacing after it.
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    lease = budget.claim(exclusive=True)
    assert lease is not None
    assert all(budget.busy_for(track) for track in TRACKS)
    budget.release(lease)
    assert budget.claim(track=SIGNALS) is None
    assert budget.claim(track=DATA) is None
    clock.advance(MINIMUM_START_GAP)
    assert budget.claim(track=SIGNALS).track is SIGNALS
    assert budget.claim(track=DATA).track is DATA


def test_end_to_end_times_only_feed_the_load():
    budget = LocalReadBudget(CONTEXT, clock=Clock())
    for _ in range(40):
        budget.observe_read(0.3, track=DATA)
    budget.observe_read(float("nan"), track=DATA)
    assert budget.average_read(DATA) == pytest.approx(0.3)
    assert budget.average_read(SIGNALS) is None
    assert budget.start_gap(track=DATA) == MINIMUM_START_GAP
    spacing = budget.start_spacing()["tracks"]["data_points"]
    assert spacing["read_samples"] == 32 and spacing["average_read_ms"] == 300.0


# ------------------------------------------------------------ the reader


def _reader(budget):
    binding = CertificateBinding(CONTEXT, PortRole.RESOURCES, b"\0" * 32)
    return LocalReadClient(
        CONTEXT, TOKEN, binding, budget=budget, is_current=lambda: True
    )


def test_the_gateway_time_counts_for_the_track_of_the_read():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    client = _reader(budget)
    for request, seconds in ((SIGNAL_LIST, 1.2), (signal(), 0.4), (DATA_POINT, 0.03)):
        track = track_for(request.definition.template)
        lease = budget.claim(track=track)
        attempt = _Attempt(
            lease, sent=10.0, answered=10.0 + seconds, done=10.1 + seconds
        )
        result = ReadResult(request, ReadState.SUCCESS, 200, http_requests=1)
        client._record(result, 9.9, attempt)
        budget.release(lease)
        clock.advance(2)
    assert budget.average_response(SIGNALS) == pytest.approx(0.8)
    assert budget.average_response(DATA) == pytest.approx(0.03)
    health = client.health()
    assert health["gateway_wait_by_track"]["signals"]["samples"] == 2
    assert health["gateway_wait_by_track"]["data_points"]["samples"] == 1
    listed = health["signal_list_gateway_wait"]
    assert listed["samples"] == 1 and listed["maximum_ms"] == pytest.approx(1200)


# ------------------------------------------------------------ the planner


def _planner():
    inventory = ResourceInventory(CONTEXT.identity)
    inventory.signal_ids = frozenset({"SRC.OutdoorTemp", "SRC.Other"})
    planner = PollPlanner(inventory, 0)
    no_discovery(planner)
    for request in (DATA_POINT, OTHER_POINT, signal(), signal("SRC.Other")):
        record = inventory.add(request, 0)
        inventory.accept(success(request, 0), 0)
        record.due = 0
    return planner


def test_explicit_reads_come_first_within_their_track():
    planner = _planner()
    operation = planner.explicit((history(),), 1)
    signal_work = planner.pick(1, SIGNALS)
    assert signal_work is not None and signal_work.lane is Lane.REGULAR
    work = planner.pick(1, DATA)
    assert work is not None and work.lane is Lane.EXPLICIT
    assert work.request.target == history().target
    planner.finish(work, success(work.request, 1.1), 1.1)
    assert operation.done
    # With nothing explicit pending, the regular plan goes on.
    later = planner.pick(1.3, DATA)
    assert later is not None and later.lane is Lane.REGULAR


def test_an_explicit_signal_waits_only_for_the_signal_track():
    planner = _planner()
    planner.explicit((signal("SRC.Other"),), 1)
    data = planner.pick(1, DATA)
    assert data is not None and data.lane is Lane.REGULAR
    work = planner.pick(1, SIGNALS)
    assert work is not None and work.lane is Lane.EXPLICIT
    assert work.request.path == "/signals/SRC.Other"


def test_new_candidates_come_only_in_the_data_point_track():
    planner = PollPlanner(ResourceInventory(CONTEXT.identity), 0)
    # Nothing known: the signal track never draws a candidate itself.
    assert planner.pick(0, SIGNALS) is None and planner.cursor == 0
    found = []
    now = 0.0
    while SIGNAL_LIST.target not in planner.inventory.records:
        work = planner.pick(now, DATA)
        assert work is not None and work.track is DATA
        assert work.request.path != "/signals"
        found.append(work.request.path)
        planner.finish(work, success(work.request, now), now)
        now += 0.2
    # The signal list was added on the way; it is read in its own track.
    work = planner.pick(now, SIGNALS)
    assert work is not None and work.request.target == SIGNAL_LIST.target
    assert work.lane is Lane.DISCOVERY and work.track is SIGNALS


def test_wheel_and_next_start_are_kept_per_track():
    planner = _planner()
    planner.start_gaps[SIGNALS] = 0.46
    first = planner.pick(1, SIGNALS)
    data = planner.pick(1, DATA)
    assert first is not None and data is not None
    assert planner.next_starts == {
        SIGNALS: pytest.approx(1.46),
        DATA: pytest.approx(1.1),
    }
    assert planner.wheels == {SIGNALS: 1, DATA: 1} and planner.wheel == 1
    planner.wheel = 7
    assert planner.wheels[DATA] == 7 and planner.wheels[SIGNALS] == 1


# ------------------------------------------------------------ the service


async def test_service_measures_the_end_to_end_time_of_its_reads(service):
    clock = Clock()
    clock.now = 1000.0
    polling, reader = service(clock)
    polling.inventory.signal_ids = frozenset({"SRC.OutdoorTemp"})
    for request in (DATA_POINT, signal()):
        polling.inventory.add(request, clock() - 120)
        polling.inventory.accept(success(request, clock() - 100), clock() - 100)
        polling.inventory.records[request.target].due = clock() - 1
    await polling._step()
    await asyncio.sleep(0)
    assert len(reader.calls) == 2  # one per track in the same pass
    clock.advance(0.35)
    reader.hold.set()
    for _ in range(5):
        await asyncio.sleep(0)
    assert polling.budget.average_read(DATA) == pytest.approx(0.35)
    assert polling.budget.average_read(SIGNALS) == pytest.approx(0.35)
    load = polling.read_load()
    assert load.data_points.needed == pytest.approx(1.0)
    assert load.data_points.average_read == pytest.approx(0.35)
    # 1 start a minute x 350 ms (longer than the 100 ms spacing) over the
    # 57 s of the track and half of the 57 - 0.35 s the signal track leaves.
    assert load.data_points.borrowable == pytest.approx((57 - 0.35) / 2)
    assert load.data_points.percent == round(0.35 / (57 + (57 - 0.35) / 2) * 100)
    assert load.signals.borrowable == 0


# ------------------------------------------- borrowing the signal slot


def test_the_data_point_track_borrows_the_slot_of_an_idle_signal_track():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    first = budget.claim(track=DATA)
    clock.advance(MINIMUM_START_GAP)
    assert budget.claim(track=DATA) is None  # without borrowing: one per track
    second = budget.claim(track=DATA, borrow=True)
    assert second is not None and second.borrowed and not first.borrowed
    budget.check_lease(second)  # admitted, not deferred
    # Never more than two reads: no signal, no third data point.
    clock.advance(MINIMUM_START_GAP)
    assert budget.claim(track=SIGNALS) is None
    assert budget.claim(track=DATA, borrow=True) is None
    budget.release(first)
    # The freed slot is open for a signal.
    assert budget.claim(track=SIGNALS) is not None


def test_borrowing_keeps_the_spacing_of_the_data_point_track():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    assert budget.claim(track=DATA) is not None
    assert budget.claim(track=DATA, borrow=True) is None
    clock.advance(MINIMUM_START_GAP / 2)
    assert budget.claim(track=DATA, borrow=True) is None
    clock.advance(MINIMUM_START_GAP / 2)
    assert budget.claim(track=DATA, borrow=True) is not None


def test_never_two_signals_and_no_borrowing_beside_a_signal():
    clock = Clock()
    budget = LocalReadBudget(CONTEXT, clock=clock)
    assert budget.claim(track=SIGNALS) is not None
    clock.advance(MAXIMUM_START_GAP)
    assert budget.claim(track=SIGNALS, borrow=True) is None
    assert budget.busy_for(SIGNALS, borrow=True)
    data = budget.claim(track=DATA, borrow=True)  # its own slot
    assert data is not None and not data.borrowed
    clock.advance(MAXIMUM_START_GAP)
    assert budget.claim(track=DATA, borrow=True) is None  # two reads run


def _borrowing_planner(signal_due):
    inventory = ResourceInventory(CONTEXT.identity)
    inventory.signal_ids = frozenset({"SRC.OutdoorTemp"})
    planner = PollPlanner(inventory, 0)
    no_discovery(planner)
    for request, due in (
        (DATA_POINT, 0),
        (OTHER_POINT, 0),
        (THIRD_POINT, 0),
        (signal(), signal_due),
    ):
        record = inventory.add(request, 0)
        inventory.accept(success(request, 0), 0)
        record.due = due
    return planner


def test_planner_lends_the_signal_slot_only_while_signals_have_no_work():
    planner = _borrowing_planner(signal_due=30)
    first = planner.pick(1, DATA)
    assert first is not None
    assert planner.pick(1.05, DATA) is None  # the spacing of the track
    second = planner.pick(1.1, DATA)
    assert second is not None and second.borrow
    assert planner.pick(1.2, DATA) is None and planner.pick(1.2) is None
    # A signal that becomes due stops the lending ...
    planner.finish(first, success(first.request, 1.3), 1.3)
    planner.inventory.records[signal().target].due = 1.3
    assert not planner.may_borrow(1.3)
    assert planner.pick(1.3, DATA) is None
    # ... and takes the slot that became free.
    work = planner.pick(1.3)
    assert work is not None and work.track is SIGNALS
    assert planner.pick(1.4, SIGNALS) is None  # never two signals
    assert planner.pick(1.4) is None  # never more than two reads


def test_no_lending_while_a_signal_runs_or_is_asked_for():
    planner = _borrowing_planner(signal_due=0)
    assert not planner.may_borrow(1)  # a regular signal is due
    work = planner.pick(1, SIGNALS)
    data = planner.pick(1, DATA)
    assert work is not None and data is not None and not data.borrow
    assert not planner.may_borrow(1.1)  # a signal read runs
    planner.finish(work, success(work.request, 1.2), 1.2)
    assert planner.may_borrow(1.2)
    planner.explicit((signal(),), 1.2)
    assert not planner.may_borrow(1.2)  # an explicit signal read is asked for
    assert planner.pick(1.3, DATA) is None


async def test_service_borrows_the_signal_slot_for_data_points(service):
    clock = Clock()
    clock.now = 1000.0
    polling, reader = service(clock)
    for request in (DATA_POINT, OTHER_POINT, THIRD_POINT):
        polling.inventory.add(request, clock() - 120)
        polling.inventory.accept(success(request, clock() - 100), clock() - 100)
        polling.inventory.records[request.target].due = clock() - 1
    await polling._step()
    await asyncio.sleep(0)
    assert len(reader.calls) == 1
    clock.advance(MINIMUM_START_GAP)
    await polling._step()
    await asyncio.sleep(0)
    assert len(reader.calls) == 2
    leases = polling.budget._state.root().leases
    assert sum(lease.borrowed for lease in leases) == 1
    clock.advance(MINIMUM_START_GAP)
    await polling._step()
    await asyncio.sleep(0)
    assert len(reader.calls) == 2  # never more than two reads
    reader.hold.set()


# ------------------------------------------------------------ the load


def test_load_of_the_reference_plant_by_calculation():
    signals = TrackLoad(57, 0.46, 0.36, None)
    data = TrackLoad(50, 0.1, 0.031, None)
    assert (signals.percent, data.percent) == (46, 9)
    # With the brake: 920 ms and 200 ms.
    assert TrackLoad(57, 0.92, 0.36, None).percent == 92
    assert TrackLoad(50, 0.2, 0.031, None).percent == 18
    # An end-to-end time longer than the spacing counts instead.
    assert TrackLoad(50, 0.1, 0.031, 0.3).percent == 26
    assert TrackLoad(57, 0.46, 0.36, 0.5).percent == 50
    assert (signals.response_ms, data.response_ms, signals.spacing_ms) == (
        360,
        31,
        460,
    )


def test_load_is_not_capped_at_100():
    """A large plant: 150 signals a minute at 450 ms each."""
    signals = TrackLoad(150, 0.45 + 0.1, 0.45, None)
    assert signals.percent == 145
    assert TrackLoad(120, 0.1, 0.03, None).percent == 21
    assert TrackLoad(0, 0.1, None, None).percent == 0


def test_the_data_point_track_counts_half_the_free_time_of_the_signal_track():
    """RV095B2: a slow Home Assistant host, 153 live data points and the
    signals of the reference plant (simulated): the data point track filled
    105 % of its own minute while the borrowed slot carried the rest and
    every value kept its minute."""
    signals = TrackLoad(57.1, 0.504, 0.404, 0.7595)
    data = TrackLoad(154.8, 0.1, 0.032, 0.3869)
    assert data.percent == 105  # its own minute only
    load = read_load(signals, data, False)
    assert load.signals == signals
    assert load.data_points.borrowable == pytest.approx(
        BORROW_SHARE * (57 - 57.1 * 0.7595)
    )
    assert load.data_points.percent == 94
    assert load.diagnostics()["data_points"]["borrowable_seconds"] == 6.8


def test_borrowing_counts_only_what_the_signal_track_leaves():
    data = TrackLoad(154.8, 0.1, 0.032, 0.3869)
    # A full signal track leaves nothing to borrow.
    full = TrackLoad(150, 0.55, 0.45, 0.6)
    assert borrowable_seconds(full) == 0
    assert read_load(full, data, False).data_points.percent == 105
    # Before the signal track finished a read, its time is not known.
    unknown = TrackLoad(0, 0.1, None, None)
    assert borrowable_seconds(unknown) == 0
    assert read_load(unknown, data, False).data_points.percent == 105
    # The spacing holds between all starts of the track, borrowed or not:
    # 600 starts at 100 ms never fit into its own minute.
    idle = TrackLoad(0, 0.1, 0.36, 0.5)
    assert borrowable_seconds(idle) == pytest.approx(28.5)
    busy = TrackLoad(600, 0.1, 0.03, 0.1)
    assert read_load(idle, busy, False).data_points.percent == 105
    # A track without a plan stays at 0.
    nothing = TrackLoad(0, 0.1, None, None)
    assert read_load(idle, nothing, False).data_points.percent == 0


def test_the_fast_estimate_counts_the_borrowable_time():
    inventory = ResourceInventory(CONTEXT.identity, 60)
    path = "/heatSources/compressor/powerElecActual"
    record = inventory.add(request_for_path(path), 0)
    inventory.accept(success(request_for_path(path), 0), 0)
    assert record.confirmed
    alone = fast_estimate(inventory, frozenset({path}), 0.1, 5.0)
    borrowing = fast_estimate(inventory, frozenset({path}), 0.1, 5.0, 28.5)
    # (1 + 5) starts a minute x 5 s: over 57 s, or over 57 + 28.5 s.
    assert (alone.percent, borrowing.percent) == (53, 35)
    assert (alone.base_percent, borrowing.base_percent) == (9, 6)


def test_needed_starts_per_track():
    inventory = ResourceInventory(CONTEXT.identity, 60)
    inventory.signal_ids = frozenset({"SRC.OutdoorTemp", "SRC.Other"})
    for request in (DATA_POINT, signal(), signal("SRC.Other")):
        record = inventory.add(request, 0)
        record.confirmed = True
    assert needed_starts(inventory, SIGNALS) == pytest.approx(2)
    assert needed_starts(inventory, DATA) == pytest.approx(1)
    assert needed_starts(inventory) == pytest.approx(3)


def test_several_local_accesses_add_up_per_track():
    first = ReadLoad(
        TrackLoad(57, 0.54, 0.36, 0.6), TrackLoad(50, 0.2, 0.03, None), False
    )
    second = ReadLoad(TrackLoad(3, 0.6, 0.4, None), TrackLoad(10, 0.4, None, 0.3), True)
    both = combine([first, second])
    # The data point track borrows half of the 57 - 60 x 0.6 = 21 s the
    # shared signal track leaves free.
    assert both == ReadLoad(
        TrackLoad(60, 0.6, 0.4, 0.6), TrackLoad(60, 0.4, 0.03, 0.3, 10.5), True
    )
    assert combine([first]) is first and combine([]) is None
    assert both.diagnostics() == {
        "brake_active": True,
        "signals": {
            "percent": 63,
            "needed_starts_per_minute": 60,
            "start_gap_ms": 600,
            "average_response_ms": 400.0,
            "average_read_ms": 600.0,
            "borrowable_seconds": 0.0,
        },
        "data_points": {
            # Its starts alone fill 42 % of its own minute.
            "percent": 42,
            "needed_starts_per_minute": 60,
            "start_gap_ms": 400,
            "average_response_ms": 30.0,
            "average_read_ms": 300.0,
            "borrowable_seconds": 10.5,
        },
    }


# ------------------------------------------------------------ the sensors


class FakeSelection:
    def __init__(self, load, *, configured=True):
        self.load = load
        self.listeners = []
        self.computed = 0
        self.has_configured_local_access = configured

    def read_load_available(self):
        return self.load is not None

    def read_load(self):
        self.computed += 1
        return self.load

    def subscribe_states(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)


def _load(signals_percent_needed=57.0, gap=0.54):
    return ReadLoad(
        TrackLoad(signals_percent_needed, gap, 0.36, None),
        TrackLoad(50, 0.2, 0.031, None),
        False,
    )


def _coordinator(hass, selection):
    listeners = []

    def add_listener(listener):
        listeners.append(listener)
        return lambda: listeners.remove(listener)

    return SimpleNamespace(
        hass=hass,
        gateway=SimpleNamespace(gateway_id=GATEWAY),
        local_selection=selection,
        async_add_listener=add_listener,
        listeners=listeners,
    )


async def _attached(hass, selection):
    coordinator = _coordinator(hass, selection)
    monitor = sensors.LocalLoadMonitor(coordinator)
    entities = [
        sensors.LocalLoadSensor(coordinator, monitor, track, kind)
        for track in TRACKS
        for kind in sensors.KINDS
    ]
    writes = []
    for entity in entities:
        entity.hass = hass
        entity.async_write_ha_state = lambda entity=entity: writes.append(entity)
        monitor.attach(entity)
    return coordinator, monitor, entities, writes


def test_six_disabled_diagnostic_sensors_without_attributes(hass):
    coordinator = _coordinator(hass, FakeSelection(_load()))
    monitor = sensors.LocalLoadMonitor(coordinator)
    entities = [
        sensors.LocalLoadSensor(coordinator, monitor, track, kind)
        for track in TRACKS
        for kind in sensors.KINDS
    ]
    assert [entity.unique_id for entity in entities] == [
        f"{GATEWAY}:local_signals_load",
        f"{GATEWAY}:local_signals_response_time",
        f"{GATEWAY}:local_signals_read_spacing",
        f"{GATEWAY}:local_data_points_load",
        f"{GATEWAY}:local_data_points_response_time",
        f"{GATEWAY}:local_data_points_read_spacing",
    ]
    for entity in entities:
        assert not isinstance(entity, CoordinatorEntity)
        assert entity.entity_registry_enabled_default is False
        assert entity.entity_category is EntityCategory.DIAGNOSTIC
        assert entity.state_class == "measurement"
        assert entity.extra_state_attributes is None
        assert entity.should_poll is False
        assert entity.available is False  # before the first figure
    units = [entity.native_unit_of_measurement for entity in entities]
    assert units == [PERCENTAGE, UnitOfTime.MILLISECONDS, UnitOfTime.MILLISECONDS] * 2


async def test_sensors_show_the_figures_of_their_track(hass):
    selection = FakeSelection(_load())
    _, monitor, entities, writes = await _attached(hass, selection)
    assert [entity.native_value for entity in entities] == [54, 360, 540, 18, 31, 200]
    assert all(entity.available for entity in entities)
    assert not writes  # Home Assistant writes the first state on adding
    assert selection.computed == 1  # once for all six
    for entity in entities:
        monitor.detach(entity)


async def test_updates_within_a_minute_write_nothing(hass):
    """Ten updates of the coordinator within 59 s: no write at all."""
    selection = FakeSelection(_load())
    coordinator, monitor, entities, writes = await _attached(hass, selection)
    selection.load = _load(signals_percent_needed=80)
    for _ in range(10):
        for listener in tuple(coordinator.listeners):
            listener()
        for listener in tuple(selection.listeners):
            listener()
    assert not writes and selection.computed == 1
    assert entities[0].native_value == 54
    # The minute: worked out once, only the changed sensor is written.
    monitor._tick()
    assert writes == [entities[0]] and selection.computed == 2
    assert entities[0].native_value == round(80 * 0.54 / 57 * 100)
    monitor._tick()
    assert writes == [entities[0]]  # nothing changed: nothing written
    for entity in entities:
        monitor.detach(entity)
    assert not coordinator.listeners and not selection.listeners


async def test_the_timer_runs_once_a_minute(hass):
    from homeassistant.util import dt as dt_util

    from tests.ha_test_helpers import async_fire_time_changed

    selection = FakeSelection(_load())
    _, monitor, entities, writes = await _attached(hass, selection)
    selection.load = _load(gap=0.6)
    async_fire_time_changed(hass, dt_util.utcnow() + sensors.UPDATE_INTERVAL)
    await hass.async_block_till_done()
    assert selection.computed == 2
    assert {entity.translation_key for entity in writes} == {
        "local_signals_load",
        "local_signals_read_spacing",
    }
    for entity in entities:
        monitor.detach(entity)
    async_fire_time_changed(hass, dt_util.utcnow() + 2 * sensors.UPDATE_INTERVAL)
    await hass.async_block_till_done()
    assert selection.computed == 2  # the last sensor removed stops the timer


async def test_a_change_of_availability_is_written_at_once(hass):
    selection = FakeSelection(_load())
    coordinator, monitor, entities, writes = await _attached(hass, selection)
    selection.load = None  # the local access stopped
    selection.listeners[0]()
    assert len(writes) == 6 and not any(entity.available for entity in entities)
    writes.clear()
    selection.load = _load()
    coordinator.listeners[0]()  # it runs again
    assert len(writes) == 6 and all(entity.available for entity in entities)
    for entity in entities:
        monitor.detach(entity)


async def test_sensors_are_added_once_a_local_access_runs(hass):
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from tests.ha_test_helpers import MockConfigEntry

    selection = FakeSelection(None)
    coordinator = _coordinator(hass, selection)
    entry = SimpleNamespace(async_on_unload=lambda unsubscribe: None)
    added = []
    sensors.track_local_load_sensors(entry, coordinator, added.extend)
    assert not added and len(coordinator.listeners) == 1
    coordinator.listeners[0]()
    assert not added
    selection.load = _load()
    coordinator.listeners[0]()
    assert len(added) == 6
    coordinator.listeners[0]()
    assert len(added) == 6  # once only
    # Known to the registry (also disabled): added before the access runs.
    config = MockConfigEntry(domain=DOMAIN)
    config.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{GATEWAY}:local_data_points_load", config_entry=config
    )
    selection.load = None
    again = []
    sensors.track_local_load_sensors(entry, _coordinator(hass, selection), again.extend)
    assert len(again) == 6


async def test_the_sensors_of_a_removed_local_access_are_removed(hass):
    """RV095B2 ENTITIES N1, changed by BA-1 (OA-11b, plan 3.16 rule 7, LO-6):
    at setup without a configured local access (it was removed) the six
    registry entries stay and their sensors are added, unavailable; they are
    never removed automatically any more, only with the button of the repair
    notice of entities without a source (local_only_cleanup). Other entities
    of the entry stay. A configured access that does not run (switched off)
    keeps them as before."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.const import DOMAIN
    from tests.ha_test_helpers import MockConfigEntry

    config = MockConfigEntry(domain=DOMAIN)
    config.add_to_hass(hass)
    registry = er.async_get(hass)

    def register_all():
        return [
            registry.async_get_or_create(
                "sensor", DOMAIN, f"{GATEWAY}:{key}", config_entry=config
            ).entity_id
            for key in sensors.translation_keys()
        ]

    own = register_all()
    others = [
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{GATEWAY}:{key}", config_entry=config
        ).entity_id
        for key in ("local_only:signals:SRC.CUHP.HP1.Stats.Starts", "gateway:uuid")
    ]
    entry = SimpleNamespace(async_on_unload=lambda unsubscribe: None)

    # Switched off, still configured: the sensors stay and are added.
    kept = []
    sensors.track_local_load_sensors(
        entry, _coordinator(hass, FakeSelection(None)), kept.extend
    )
    assert len(kept) == 6
    assert all(registry.async_get(entity_id) for entity_id in own)

    # Removed (BA-1): the six entries stay and are added (unavailable),
    # the others stay too.
    removed = FakeSelection(None, configured=False)
    coordinator = _coordinator(hass, removed)
    added = []
    sensors.track_local_load_sensors(entry, coordinator, added.extend)
    assert len(added) == 6
    assert not any(sensor.available for sensor in added)
    assert all(registry.async_get(entity_id) for entity_id in own)
    assert all(registry.async_get(entity_id) for entity_id in others)


def test_names_and_icons_in_every_language():
    strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    keys = sensors.translation_keys()
    english = {key: strings["entity"]["sensor"][key]["name"] for key in keys}
    prefix = f"Local access {DASH} "
    assert english == {
        "local_signals_load": prefix + "Signals load",
        "local_signals_response_time": prefix + "Signals response time",
        "local_signals_read_spacing": prefix + "Signals read spacing",
        "local_data_points_load": prefix + "Data points load",
        "local_data_points_response_time": prefix + "Data points response time",
        "local_data_points_read_spacing": prefix + "Data points read spacing",
    }
    assert "local_read_capacity" not in strings["entity"]["sensor"]
    files = sorted((COMPONENT / "translations").glob("*.json"))
    assert len(files) == 19
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        names = {key: data["entity"]["sensor"][key] for key in keys}
        assert all(set(entry) == {"name"} for entry in names.values()), path.name
        assert len({entry["name"] for entry in names.values()}) == 6, path.name
        assert "local_read_capacity" not in data["entity"]["sensor"], path.name
        if path.stem == "de":
            assert names["local_signals_load"]["name"] == (
                f"Lokaler Zugang {DASH} Signale Auslastung"
            )
            assert names["local_data_points_read_spacing"]["name"] == (
                f"Lokaler Zugang {DASH} Datenpunkte Leseabstand"
            )
        elif path.stem == "en":
            assert {key: entry["name"] for key, entry in names.items()} == english
        else:
            assert names["local_signals_load"]["name"] != english["local_signals_load"]
        reason = data["entity"]["binary_sensor"]["gateway_reachable"][
            "state_attributes"
        ]["local_pause_reason"]
        assert reason["name"].strip(), path.name
        assert set(reason["state"]) == set(LOCAL_PAUSE_REASONS), path.name
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert all(key in icons["entity"]["sensor"] for key in keys)
    assert "local_read_capacity" not in icons["entity"]["sensor"]


# ------------------------------------------------- selection and pause reason


def test_selection_takes_only_k40_local_sources():
    runtime = SimpleNamespace(snapshot=SimpleNamespace())
    selection = LocalSelection(runtime, "target")
    selection._local_bindings = lambda: ["local"]
    assert selection.read_load() is None and not selection.read_load_available()
    # An iCom or any other driver with the same method names: none.
    runtime.source_driver = lambda binding: SimpleNamespace(
        read_load=_load, read_load_available=lambda: True, pause_reason="connection"
    )
    assert selection.read_load() is None and not selection.read_load_available()
    runtime.local_state = lambda binding: SimpleNamespace(
        condition=LocalCondition.PAUSED
    )
    assert selection.local_pause_reason() is None


async def test_running_local_access_reports_its_load_and_pause_reason(hass, prepared):
    p = prepared
    await ready(hass, p)
    source = p.runtime.connection_driver("local").sources["local"]
    assert isinstance(source, LocalSource)
    selection = LocalSelection(p.runtime, p.target)
    load = source.read_load()
    assert load is not None and source.read_load_available()
    assert load.data_points.needed == pytest.approx(1.0)  # the hinted reading
    assert load.signals.needed == 0
    assert selection.read_load() == load and selection.read_load_available()
    report = source.diagnostics()["read_load"]
    assert set(report) == {"brake_active", "signals", "data_points"}
    assert report["data_points"]["start_gap_ms"] == 100
    assert selection.local_pause_reason() is None
    await source.service.budget.pause(600, "rate_limited")
    source.service.wake()
    await wait_until(
        hass,
        lambda: (
            getattr(p.runtime.local_state("local"), "condition", None)
            is LocalCondition.PAUSED
        ),
    )
    assert selection.local_pause_reason() == "rate_limited"
    await source.close()
    assert source.read_load() is None and not source.read_load_available()
    assert source.diagnostics()["read_load"] is None
    assert selection.read_load() is None


def _reachable(monkeypatch, selection):
    monkeypatch.setattr(
        gateway_reachable.CoordinatorEntity,
        "__init__",
        lambda self, coordinator: setattr(self, "coordinator", coordinator),
    )
    coordinator = SimpleNamespace(
        gateway=SimpleNamespace(gateway_id=GATEWAY),
        last_failed_refresh=SimpleNamespace(diagnostics=lambda: None),
        cloud_down_reason=lambda: "cloud_stopped",
        sign_in_rejected=False,
        local_selection=selection,
    )
    return gateway_reachable.GatewayReachableBinarySensor(coordinator)


@pytest.mark.parametrize(
    ("budget_reason", "shown"),
    [
        ("rate_limited", "rate_limited"),
        ("service_unavailable", "service_unavailable"),
        ("connection", "connection"),
        ("failure", "failure"),
        ("legacy", "failure"),
    ],
)
def test_pause_reason_is_shown_only_during_a_pause(monkeypatch, budget_reason, shown):
    source = object.__new__(LocalSource)
    paused = [False]
    source.service = SimpleNamespace(budget=SimpleNamespace(pause_reason=budget_reason))
    runtime = SimpleNamespace(
        snapshot=SimpleNamespace(),
        source_driver=lambda binding: source,
        local_state=lambda binding: SimpleNamespace(
            condition=LocalCondition.PAUSED if paused[0] else LocalCondition.READY
        ),
    )
    selection = LocalSelection(runtime, "target")
    selection._local_bindings = lambda: ["local"]
    selection.local_states = lambda: (runtime.local_state("local"),)
    selection.subscribe_states = lambda listener: lambda: None
    sensor = _reachable(monkeypatch, selection)
    sensor._evaluate()
    assert sensor.extra_state_attributes == {"cloud": "not_in_use", "local": "ready"}
    paused[0] = True
    sensor._evaluate()
    assert sensor.extra_state_attributes == {
        "cloud": "not_in_use",
        "local": "paused",
        "local_pause_reason": shown,
    }
    assert sensor.is_on is False
    paused[0] = False
    sensor._evaluate()
    assert "local_pause_reason" not in sensor.extra_state_attributes


# ------------------------------------------------- the reference plant


def test_reference_plant_keeps_its_live_values_in_both_tracks(monkeypatch):
    """Signals 360 ms and 57 a minute, data points 31 ms and 50 a minute,
    Home Assistant 250-350 ms end to end per read (the observed plant)."""
    result = simulate_plant(
        monkeypatch,
        Profile(setup=0.06, gateway=0.031, after=0.17, signal_gateway=0.36),
        live_data=50,
        live_signals=57,
    )
    for track in TRACKS:
        intervals = result.by_track[track]
        median = statistics.median(intervals)
        p95 = statistics.quantiles(intervals, n=20)[-1]
        assert median <= 60.5 and p95 <= 61.5, (track, median, p95)
    tracks = result.spacing["tracks"]
    assert 450 <= tracks["signals"]["current_ms"] <= 550
    assert tracks["data_points"]["current_ms"] == 100
    load = result.load
    print(
        "REFERENCE",
        {
            track.value: {
                "load": load.track(track).percent,
                "response_ms": load.track(track).response_ms,
                "spacing_ms": load.track(track).spacing_ms,
                "read_ms": round((load.track(track).average_read or 0) * 1000),
                "needed": round(load.track(track).needed, 1),
                "median": round(statistics.median(result.by_track[track]), 2),
                "p95": round(statistics.quantiles(result.by_track[track], n=20)[-1], 2),
            }
            for track in TRACKS
        },
    )
    assert 40 <= load.signals.percent <= 75
    assert 5 <= load.data_points.percent <= 40
    assert load.brake_active is False
    assert result.health["gateway_wait_by_track"]["signals"]["samples"] > 0


def test_a_slow_gateway_keeps_the_kept_alive_reads_braked_per_track(monkeypatch):
    result = simulate_plant(
        monkeypatch,
        Profile(
            setup=0.02,
            gateway=0.03,
            after=0.02,
            signal_gateway=0.9,
            kind=ConnectionKind.REUSED,
        ),
        live_data=20,
        live_signals=80,
        measure=300.0,
    )
    tracks = result.spacing["tracks"]
    assert tracks["signals"]["current_ms"] == 1000
    assert tracks["data_points"]["current_ms"] == 100
    # 80 signals a minute at 1 s each no longer fit: visible as load.
    assert result.load.signals.percent > 100
    assert statistics.median(result.by_track[ReadTrack.DATA_POINTS]) <= 60.5


def test_many_data_points_on_a_slow_host_stay_below_100_percent(monkeypatch):
    """RV095B2: 153 live data points, 57 signals a minute and a slow Home
    Assistant host: the borrowed slot carries what the own minute of the
    data point track cannot, so its load stays below 100 % while every value
    keeps its minute."""
    result = simulate_plant(
        monkeypatch,
        Profile(setup=0.1, gateway=0.031, after=0.25, signal_gateway=0.36),
        live_data=153,
        live_signals=57,
        measure=600.0,
        seed=5,
    )
    data = result.load.data_points
    assert round(data.seconds / 57 * 100) > 100  # its own minute alone
    assert data.borrowable > 0
    assert data.percent <= 100
    intervals = result.by_track[ReadTrack.DATA_POINTS]
    assert statistics.median(intervals) <= 60.5
    assert statistics.quantiles(intervals, n=20)[-1] <= 61.5


def test_fast_reads_go_on_when_the_borrowed_slot_carries_them(monkeypatch):
    """RV095B2: 110 live data points, six of them fast, on a slow host: the
    own minute of the data point track goes over 100 % now and then, which
    holds the fast values at 60 s (the load gate returns only below 90 %),
    though the borrowed slot carries them; with it the estimate stays below
    100 %."""
    result = simulate_plant(
        monkeypatch,
        Profile(setup=0.1, gateway=0.031, after=0.25, signal_gateway=0.36),
        live_data=110,
        live_signals=57,
        fast_count=6,
        measure=600.0,
    )
    # Counted on its own minute, the fast values went at 60 s throughout.
    assert statistics.median(result.fast_intervals) <= 11
    intervals = result.by_track[ReadTrack.DATA_POINTS]
    assert statistics.median(intervals) <= 60.5
    assert statistics.quantiles(intervals, n=20)[-1] <= 62
