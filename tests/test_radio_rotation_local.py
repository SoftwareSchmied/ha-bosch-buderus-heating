"""#131: the live readings of the radio devices read in turn (local access).

The polling plan of a K40/MX400 local access with a simulated clock and
synthetic answers: N radio devices with three live readings each and three
other live readings. Nothing here confirms behaviour on a real gateway.
"""

from __future__ import annotations

import math
from collections import defaultdict

import pytest

from custom_components.bosch_buderus_heating.local_api.catalog import (
    ReadRequest,
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_budget import LocalReadBudget
from custom_components.bosch_buderus_heating.local_polling import service as module
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    SERVER_ERROR_RETRY,
    Freshness,
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.local_polling.planner import PollPlanner
from custom_components.bosch_buderus_heating.local_polling.policy import (
    PollClass,
    candidates,
    category,
    fast_eligible,
)
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.radio_rotation import device_of
from tests.test_local_budget import Clock
from tests.test_local_polling import no_discovery, success
from tests.test_local_probe import CONTEXT

LEAVES = ("roomtemperature", "actualHumidity", "rfConnectionStatus")
ROUNDS = {3: (3, 1), 13: (5, 3), 16: (4, 4), 30: (6, 5)}
STEP = 0.05
READ_SECONDS = 0.2


def _device_requests(device: str) -> list[ReadRequest]:
    return [request_for_path(f"/devices/{device}/{leaf}") for leaf in LEAVES]


def _others() -> list[ReadRequest]:
    return [
        request
        for request in candidates()
        if category(request) is PollClass.LIVE
        and not request.definition.template.startswith("/devices/")
    ][:3]


def _plant(count: int, *, interval: int = 60, cap=None):
    inventory = ResourceInventory(CONTEXT.identity, interval, cap)
    planner = PollPlanner(inventory, 0)
    no_discovery(planner)
    inventory.rotation_epoch = planner.epoch
    requests = [
        *(r for n in range(1, count + 1) for r in _device_requests(f"device{n}")),
        *_others(),
    ]
    # As after a restart: every stored reading is known and due at once.
    for request in requests:
        record = inventory.add(request, -10)
        record.confirmed, record.due = True, 0.0
    return inventory, planner


def _run(inventory, planner, start: float, seconds: float, answer=None):
    """Pick and finish reads like the service; returns the read starts."""
    reads: dict[str, list[float]] = defaultdict(list)
    pending: list[tuple[float, object]] = []
    now = start
    while now < start + seconds:
        for end, work in tuple(pending):
            if end <= now:
                pending.remove((end, work))
                result = (answer(work.request, now) if answer else None) or success(
                    work.request, now
                )
                planner.finish(work, result, now)
        work = planner.pick(now)
        if work is not None:
            reads[work.request.path].append(now)
            pending.append((now + READ_SECONDS, work))
            continue
        now = round(now + STEP, 6)
    return reads


def _devices_by_minute(reads) -> dict[int, set[str]]:
    found: dict[int, set[str]] = defaultdict(set)
    for path, stamps in reads.items():
        if (device := device_of(path)) is not None:
            for at in stamps:
                found[int(at // 60)].add(device)
    return found


def _server_error(request: ReadRequest) -> ReadResult:
    return ReadResult(
        request,
        ReadState.ACCESS_ERROR,
        503,
        ReadProblem.SERVICE_UNAVAILABLE,
        http_requests=1,
    )


@pytest.mark.parametrize("count", sorted(ROUNDS))
def test_each_device_comes_in_turn_locally(count: int) -> None:
    per_minute, minutes = ROUNDS[count]
    inventory, planner = _plant(count)
    reads = _run(inventory, planner, 0.0, 20 * 60)
    by_minute = _devices_by_minute(reads)
    # The first minute after the start reads every device once, as before.
    assert len(by_minute[0]) == count
    for minute in range(1, 20):
        assert len(by_minute[minute]) <= per_minute, minute
        assert len(by_minute[minute]) <= max(5, math.ceil(count / 5))
    for n in range(1, count + 1):
        stamps = [reads[r.path] for r in _device_requests(f"device{n}")]
        # All readings of a device in the same minute, every round.
        assert {tuple(int(at // 60) for at in s) for s in stamps} == {
            tuple(int(at // 60) for at in stamps[0])
        }
        gaps = [b - a for a, b in zip(stamps[0][1:], stamps[0][2:], strict=False)]
        assert gaps and all(abs(gap - minutes * 60) < 10 for gap in gaps), gaps
        assert stamps[0][1] < minutes * 60 + 10
    # The other live readings stay every minute.
    for request in _others():
        assert len(reads[request.path]) == 20
    state = inventory.rotation_state()
    assert state == {
        "devices": count,
        "devices_per_minute": per_minute,
        "round_seconds": minutes * 60,
    }
    record = inventory.records[_device_requests("device1")[0].target]
    assert inventory.period(record.request) == minutes * 60
    assert inventory.freshness_period(record) == minutes * 60


def test_no_local_device_reading_expires_after_a_failed_read() -> None:
    inventory, planner = _plant(13)
    failing = _device_requests("device7")[0]
    failed: list[float] = []

    def answer(request, now):
        if request == failing and 240 <= now < 400 and not failed:
            failed.append(now)
            return _server_error(request)
        return None

    worst = 0.0
    now = 0.0
    for _ in range(30):
        _run(inventory, planner, now, 60, answer)
        now += 60
        for record in inventory.records.values():
            view = inventory.view(record, now, source_ready=True)
            assert view.freshness is not Freshness.EXPIRED, record.request.path
            if record.request == failing and view.age_seconds is not None:
                worst = max(worst, view.age_seconds)
    assert failed
    # One missed turn: two rounds without a value, still within three.
    assert 2 * 180 - 60 <= worst < 3 * 180


def test_a_device_added_locally_moves_no_other() -> None:
    inventory, planner = _plant(13)
    reads = _run(inventory, planner, 0.0, 6 * 60)

    def phase(reads, n, start):
        stamps = [
            at for at in reads[_device_requests(f"device{n}")[0].path] if at >= start
        ]
        return int(stamps[0] // 60) % 3

    before = {n: phase(reads, n, 60) for n in range(1, 14)}
    for request in _device_requests("device14"):
        inventory.add(request, 360)
    later = _run(inventory, planner, 360, 6 * 60)
    after = {n: phase(later, n, 420) for n in range(1, 14)}
    assert after == before
    assert inventory.rotation_state()["devices"] == 14
    # It joined the turn with the fewest devices (device11 to device13).
    assert phase(later, 14, 540) == before[11]


def test_a_withdrawn_local_device_leaves_the_turns() -> None:
    """A device whose readings answer 404 (removed) no longer counts for the
    round; with its next value it joins again."""
    inventory, planner = _plant(16)
    _run(inventory, planner, 0.0, 60)
    assert inventory.rotation_state()["round_seconds"] == 240
    for request in _device_requests("device16"):
        inventory.accept(
            ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND),
            70.0,
        )
    assert inventory.rotation_state() == {
        "devices": 15,
        "devices_per_minute": 5,
        "round_seconds": 180,
    }
    inventory.accept(success(_device_requests("device16")[0], 80.0), 80.0)
    assert inventory.rotation_state()["devices"] == 16


def test_a_restart_spreads_the_local_devices_again() -> None:
    inventory, planner = _plant(13)
    reads = _run(inventory, planner, 0.0, 4 * 60)
    by_minute = _devices_by_minute(reads)
    assert [len(by_minute[m]) for m in range(4)] == [13, 5, 3, 5]
    assert by_minute[1] == {f"device{n}" for n in range(6, 11)}
    assert by_minute[3] == {f"device{n}" for n in range(1, 6)}


def test_the_configured_interval_and_the_cloud_pace() -> None:
    # Five minutes configured: three devices a minute, each every five.
    inventory, _planner = _plant(13, interval=300)
    assert inventory.rotation_state() == {
        "devices": 13,
        "devices_per_minute": 3,
        "round_seconds": 300,
    }
    # A paired cloud reading read every three minutes keeps the local one as
    # frequent, never below the round of the devices.
    capped, _planner = _plant(13, interval=900, cap=lambda request: 180)
    request = _device_requests("device1")[0]
    assert capped.base_period(request) == 180
    quick, _planner = _plant(
        13, cap=lambda item: 60 if item.path.endswith("/roomtemperature") else None
    )
    assert quick.base_period(request) == 180
    # A slower reading of a device keeps its own class (battery: 15 minutes).
    battery = request_for_path("/devices/device1/battery")
    assert quick.rotating_device(battery) is None
    assert quick.base_period(battery) == 900


def test_fast_reads_still_leave_the_devices_out() -> None:
    request = _device_requests("device1")[0]
    assert not fast_eligible(request)
    inventory = ResourceInventory(
        CONTEXT.identity, fast=lambda: frozenset({request.path})
    )
    inventory.add(request, 0)
    inventory.accept(success(request, 0), 0)
    assert inventory.period(request) == 60
    assert not inventory.is_fast(request)


def test_a_server_error_of_a_new_device_path_keeps_its_steps() -> None:
    """V3: the local access keeps its steps of 15 minutes, an hour, a day."""
    inventory = ResourceInventory(CONTEXT.identity)
    request = _device_requests("device1")[0]
    record = inventory.add(request, 0)
    for step, now in enumerate((0.0, 1000.0, 5000.0)):
        result = ReadResult(
            request, ReadState.PATH_ERROR, 500, ReadProblem.SERVICE_UNAVAILABLE
        )
        inventory.accept(result, now)
        assert record.due == now + SERVER_ERROR_RETRY[step]
    assert inventory.rotation_state() == {
        "devices": 0,
        "devices_per_minute": 0,
        "round_seconds": None,
    }


def test_the_service_starts_the_turns_with_its_sections(monkeypatch) -> None:
    monkeypatch.setattr(module, "start_offset", lambda scope: 2.5)
    clock = Clock()
    service = module.LocalPollingService(
        CONTEXT,
        object(),
        LocalReadBudget(CONTEXT, clock=clock),
        object(),
        is_current=lambda: True,
        publish=lambda snapshot: None,
        clock=clock,
    )
    assert service.inventory.rotation_epoch == service.planner.epoch
    assert service.planner.epoch == clock() + 2.5
    assert service.rotation_state()["devices"] == 0
