"""R5: the read plan holds every cadence value of the coordinator (plan 3.9).

CH-04 and CH-08 compare the app cloud's plans with the constants recorded
before the change (tests/fixtures/read_plan/app_cadence_before_r5.json) and
run the display hold through real cycles. The R5-S tests check the validation
of the plans and the switches the app cloud does not use (pause owner,
follow-up reads, a request not sent, the validity per value class) through
real cycles as well.
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.cloud_hold import (
    GRACE_CYCLES,
    GRACE_MAX_SECONDS,
    CloudHold,
)
from custom_components.bosch_buderus_heating.const import PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    FAULT_CANDIDATE_LATER_DELAYS,
    Freshness,
    write_read_back_schedule,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.const import MAX_BULK_PATHS
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    PointTError,
    RateLimited,
    RequestDeferred,
    TransportError,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    APP_READ_PLAN_CLOUD_FRIENDLY,
    APP_READ_PLANS,
    PauseOwner,
    ReadPlan,
    RecordingAccess,
    RecoveryPolicy,
    ValueClass,
    app_read_plan,
    apply_read_plan,
    value_class,
)
from custom_components.bosch_buderus_heating.recordings.sources import Outcome
from custom_components.bosch_buderus_heating.write_policies import (
    APP_WRITE_PLAN,
    WritePlan,
)
from tests.test_cloud_hold import _cycle, _fail
from tests.test_cloud_outages_plant import _plant, _refresh
from tests.test_cloud_polling_plan import Clock
from tests.test_coordinator import _coordinator
from tests.test_recordings_manager import Clock as RecordingClock
from tests.test_recordings_manager import Cloud as RecordingCloud
from tests.test_recordings_manager import local, manager

ROOT = Path(__file__).parents[1]
COORDINATOR = "custom_components.bosch_buderus_heating.coordinator"
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
BEFORE = json.loads(
    (
        ROOT / "tests" / "fixtures" / "read_plan" / "app_cadence_before_r5.json"
    ).read_text(encoding="utf-8")
)
# Cadence constants that only the read plan holds now.
FORMER_CONSTANTS = frozenset(
    {
        "POLL_INTERVALS",
        "POLL_INTERVALS_CLOUD_FRIENDLY",
        "ACTIVE_NOTIFICATION_INTERVAL",
        "ACTIVE_FAULT_INTERVAL_CLOUD_FRIENDLY",
        "CIRCUIT_FAILURE_THRESHOLD",
        "CIRCUIT_OPEN_INTERVAL",
        "RATE_LIMIT_REPAIR_THRESHOLD",
        "RATE_LIMIT_REPAIR_WINDOW",
        "GATEWAY_TIMEOUT_PAUSE",
        "FAULT_CANDIDATE_RETRY_DELAYS",
        "LOCAL_SERVED_INTERVAL",
        "VALIDITY_INTERVALS",
        "ERROR_GRACE_SECONDS",
        "ERROR_MIN_FAILURES",
        "CLOUD_BUDGET",
        "CLOUD_BACKFILL",
        "CLOUD_FAIL_PAUSE",
        "CLOUD_FAILURES_PER_RUN",
        "CLOUD_HOUR_DAYS",
        "CLOUD_REREAD",
    }
)
# Modules that take the hold and the request size from the read plan only;
# the families without a read plan keep the constants of cloud_hold.
PLAN_READERS = (
    "coordinator.py",
    "held_readings.py",
    "refresh_outage.py",
    "local_selection.py",
    "recordings/manager.py",
)


def _seconds(value: timedelta) -> float:
    return value.total_seconds()


def _names(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.alias):
            found.add(node.asname or node.name)
    return found


# --------------------------------------------------------------- CH-04


@pytest.mark.parametrize("profile", sorted(BEFORE["profiles"]))
def test_ch04_the_app_plans_hold_the_cadence_used_before(profile: str) -> None:
    """CH-04: every cadence value of the app cloud is the constant it was."""
    plan = APP_READ_PLANS[profile]
    before = BEFORE["profiles"][profile]
    assert {
        group.value: _seconds(interval) for group, interval in plan.intervals.items()
    } == before["intervals"]
    assert _seconds(plan.active_fault_interval) == before["active_fault_interval"]
    assert _seconds(plan.wake_interval) == before["wake_interval"]
    assert dict(plan.validity_intervals) == dict.fromkeys(
        ValueClass, BEFORE["validity_intervals"]
    )
    assert _seconds(plan.paired_interval) == BEFORE["paired_interval"]
    assert plan.max_batch == BEFORE["max_batch"] == MAX_BULK_PATHS
    assert _seconds(plan.outage_error_after) == BEFORE["outage_error_after"]
    assert plan.outage_min_failures == BEFORE["outage_min_failures"]
    assert plan.circuit_failures == BEFORE["circuit_failures"]
    assert _seconds(plan.circuit_open) == BEFORE["circuit_open"]
    assert plan.rate_limit_repair == BEFORE["rate_limit_repair"]
    assert _seconds(plan.rate_limit_window) == BEFORE["rate_limit_window"]
    assert _seconds(plan.gateway_timeout_pause) == BEFORE["gateway_timeout_pause"]
    assert [
        _seconds(delay)
        for delay in (plan.gateway_timeout_pause, *FAULT_CANDIDATE_LATER_DELAYS)
    ] == BEFORE["fault_candidate_retry_delays"]
    assert plan.hold_cycles == BEFORE["hold_cycles"]
    assert _seconds(plan.hold_max) == BEFORE["hold_max"]
    recordings = plan.recordings
    assert {
        "reads_per_run": recordings.reads_per_run,
        "backfill_per_run": recordings.backfill_per_run,
        "failures_per_run": recordings.failures_per_run,
        "fail_pause": _seconds(recordings.fail_pause),
        "reread": _seconds(recordings.reread),
        "hour_days": recordings.hour_days,
    } == BEFORE["recordings"]
    # The switches of the app cloud keep today's behaviour.
    assert plan.recovery == RecoveryPolicy(PauseOwner.COORDINATOR)
    assert plan.follow_up_reads is True
    assert plan.start_from_inventory is False
    assert plan.explicit_mode == "refresh"
    assert plan.paired_reads == "slower"


def test_ch04_the_write_plan_of_the_app_follows_the_gateway() -> None:
    """CH-04: the app cloud's write plan leaves the read-back schedule to the
    type of the gateway, as before."""
    expected = BEFORE["read_back_delays"]
    k40 = Gateway("gateway-1", device_type="k40")
    other = Gateway("gateway-1", device_type=None)
    assert WritePlan() == APP_WRITE_PLAN
    assert write_read_back_schedule(other, icom=True) == tuple(expected["icom"])
    assert write_read_back_schedule(k40, icom=False) == tuple(expected["k30_k40"])
    assert write_read_back_schedule(other, icom=False) is expected["other"]


def test_ch04_no_cadence_constant_outside_the_read_plan() -> None:
    """CH-04 (HA-06): the former cadence constants are defined and read
    nowhere in the integration; the hold and the request size of the heating
    coordinator come from its read plan."""
    for path in sorted(PACKAGE.rglob("*.py")):
        names = _names(ast.parse(path.read_text(encoding="utf-8")))
        assert not names & FORMER_CONSTANTS, path.relative_to(PACKAGE)
    for module in PLAN_READERS:
        names = _names(ast.parse((PACKAGE / module).read_text(encoding="utf-8")))
        assert not names & {"GRACE_CYCLES", "GRACE_MAX_SECONDS", "MAX_BULK_PATHS"}, (
            module
        )


# --------------------------------------------------------------- CH-08


async def test_ch08_the_heating_hold_ends_at_the_limit_of_the_app_plan(
    hass: HomeAssistant,
) -> None:
    """CH-08: real cycles; the last values stay shown for exactly
    ``hold_cycles`` failed refreshes, the next one ends the hold."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _cycle(coordinator, clock)
        assert coordinator.last_update_success
        _fail(cloud)
        for failed in range(1, 4):
            await _cycle(coordinator, clock)
            assert not coordinator.last_update_success
            assert coordinator.cloud_holding(), failed
        assert coordinator.cloud_hold.failures == 3
        await _cycle(coordinator, clock)
        assert not coordinator.cloud_holding()
        assert coordinator.cloud_hold.diagnostics(clock.now)["grace_cycles"] == 3
        await coordinator.async_shutdown()


def test_ch08_the_hold_limits_are_the_same_for_every_family() -> None:
    """CH-08: the families without a read plan keep the same limits as the
    heating coordinator (3 refreshes, 300 s)."""
    family = CloudHold()
    assert (family.cycles, family.max_seconds) == (GRACE_CYCLES, GRACE_MAX_SECONDS)
    assert (
        APP_READ_PLAN.hold_cycles,
        APP_READ_PLAN.hold_max.total_seconds(),
    ) == (GRACE_CYCLES, GRACE_MAX_SECONDS)
    hold = CloudHold(cycles=1, max_seconds=10.0)
    hold.failed(0.0)
    assert hold.holding(10.0)
    assert not hold.holding(10.1)
    hold.failed(5.0)
    assert not hold.holding(5.0)


# ----------------------------------------------------------- R5-S01/S02


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"intervals": {PollGroup.FAST: timedelta(seconds=60)}}, "every timed group"),
        (
            {
                "intervals": {
                    **APP_READ_PLAN.intervals,
                    PollGroup.SLOW: timedelta(0),
                }
            },
            "longer than zero",
        ),
        ({"wake_interval": timedelta(minutes=2)}, "at least as often"),
        ({"active_fault_interval": timedelta(seconds=30)}, "at least as often"),
        ({"validity_intervals": {ValueClass.MEASUREMENT: 3}}, "every value class"),
        (
            {"validity_intervals": {ValueClass.MEASUREMENT: 3, ValueClass.SETTING: 0}},
            "at least 1",
        ),
        ({"max_batch": 0}, "at least 1"),
        ({"hold_cycles": 0}, "at least 1"),
        ({"hold_max": timedelta(0)}, "longer than zero"),
        ({"circuit_open": timedelta(0)}, "longer than zero"),
        (
            {"recovery": RecoveryPolicy(PauseOwner.GATE, (timedelta(minutes=2),))},
            "replace follow-up reads",
        ),
    ],
)
def test_r5_s01_a_plan_that_does_not_fit_is_refused(
    changes: dict[str, object], message: str
) -> None:
    """R5-S01: ``ReadPlan.__post_init__`` refuses bundles that do not fit."""
    with pytest.raises(ValueError, match=message):
        replace(APP_READ_PLAN, **changes)


def test_r5_s01_parts_of_a_plan_check_themselves() -> None:
    """R5-S01: the recovery, the recordings and the write plan validate."""
    with pytest.raises(ValueError, match="must grow"):
        RecoveryPolicy(PauseOwner.GATE, (timedelta(minutes=5), timedelta(minutes=2)))
    with pytest.raises(ValueError, match="longer than zero"):
        RecoveryPolicy(PauseOwner.GATE, (timedelta(0),))
    with pytest.raises(ValueError, match="within reads_per_run"):
        replace(APP_READ_PLAN.recordings, backfill_per_run=25)
    with pytest.raises(ValueError, match="at least 1"):
        replace(APP_READ_PLAN.recordings, hour_days=0)
    with pytest.raises(ValueError, match="positive delays"):
        WritePlan(())
    with pytest.raises(ValueError, match="positive delays"):
        WritePlan((0.0, 1.0))
    probing = replace(
        APP_READ_PLAN,
        follow_up_reads=False,
        recovery=RecoveryPolicy(
            PauseOwner.GATE, (timedelta(minutes=2), timedelta(minutes=5))
        ),
    )
    assert probing.recovery.probe_delays[-1] == timedelta(minutes=5)
    assert isinstance(probing.recordings, RecordingAccess)
    with pytest.raises(TypeError):
        probing.intervals[PollGroup.FAST] = timedelta(seconds=1)  # type: ignore[index]


def test_r5_s02_the_plan_of_a_profile_and_its_computation() -> None:
    """R5-S02: one app plan per polling profile; without a quota a plan runs
    as written, a quota is computed by its kind of access."""
    assert set(APP_READ_PLANS) == {profile.value for profile in PollingProfile}
    assert app_read_plan(PollingProfile.CLOUD_FRIENDLY) is APP_READ_PLAN_CLOUD_FRIENDLY
    assert app_read_plan("standard") is APP_READ_PLAN
    for other in (None, "", "unknown", ["cloud_friendly"]):
        assert app_read_plan(other) is APP_READ_PLAN
    assert apply_read_plan(APP_READ_PLAN, {PollGroup.FAST: 12}, None) is APP_READ_PLAN
    with pytest.raises(NotImplementedError):
        apply_read_plan(APP_READ_PLAN, {PollGroup.FAST: 12}, 1000)
    assert value_class(True) is ValueClass.SETTING
    assert value_class(False) is ValueClass.MEASUREMENT
    assert isinstance(APP_READ_PLAN, ReadPlan)


async def test_r5_s02_the_coordinator_runs_the_plan_of_its_profile(
    hass: HomeAssistant,
) -> None:
    """R5-S02: the coordinator takes the plan of its profile and its write
    plan; the wake-up and the hold come from them."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, _cloud):
        assert coordinator.read_plan is APP_READ_PLAN
        assert coordinator.write_plan is APP_WRITE_PLAN
        assert coordinator._tick_seconds == 60.0
        assert coordinator.cloud_hold.cycles == APP_READ_PLAN.hold_cycles
        await coordinator.async_shutdown()
    plan = replace(
        APP_READ_PLAN,
        hold_cycles=1,
        hold_max=timedelta(seconds=30),
        outage_error_after=timedelta(seconds=60),
        outage_min_failures=1,
    )
    with patch(f"{COORDINATOR}.app_read_plan", return_value=plan):
        other = _coordinator(hass, AsyncMock())
    assert other.read_plan is plan
    assert (other.cloud_hold.cycles, other.cloud_hold.max_seconds) == (1, 30.0)
    assert other.cloud_hold.diagnostics(0.0)["grace_max_seconds"] == 30.0


# --------------------------------------------------------------- R5-S03


@pytest.mark.parametrize("owner", list(PauseOwner))
async def test_r5_s03_only_the_owner_of_the_pauses_pauses(
    hass: HomeAssistant, owner: PauseOwner
) -> None:
    """R5-S03: real cycle with a rate limit; with the request gate as the
    owner the coordinator sets no pause of its own but counts the event."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, _cloud):
        coordinator._read_plan = replace(
            coordinator.read_plan, recovery=RecoveryPolicy(owner)
        )
        coordinator.client.get_resources_bulk.side_effect = RateLimited(60)
        clock.now += 60
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        await _refresh(coordinator)
        assert not coordinator.last_update_success
        assert coordinator._rate_limit_events == 1
        if owner is PauseOwner.COORDINATOR:
            assert coordinator._cloud_backoff_until > clock.now
        else:
            assert coordinator._cloud_backoff_until == 0.0
        await coordinator.async_shutdown()


# --------------------------------------------------------------- R5-S04


def test_r5_s04_a_request_not_sent_is_no_transport_error() -> None:
    """R5-S04: ``RequestDeferred`` is a ``PointTError`` and neither a
    ``TransportError`` nor a ``RateLimited`` (plan 3.12)."""
    assert issubclass(RequestDeferred, PointTError)
    assert not issubclass(RequestDeferred, TransportError | RateLimited)


async def test_r5_s04_a_cycle_the_gate_holds_back_keeps_every_value(
    hass: HomeAssistant,
) -> None:
    """R5-S04: real cycles; a request held back counts no failure, the
    readings keep their values, read first in the next cycle. After a failed
    cycle, one that sent nothing ends no outage."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        await _cycle(coordinator, clock)
        before = dict(coordinator.data)
        answer = coordinator.client.get_resources_bulk.side_effect
        coordinator.client.get_resources_bulk.side_effect = RequestDeferred()
        await _cycle(coordinator, clock)
        assert coordinator.last_update_success
        assert coordinator.data == before
        assert coordinator._gateway_failure_count == 0
        assert coordinator.cloud_hold.failures == 0
        held = coordinator._deferred_poll_paths
        assert held
        coordinator.client.get_resources_bulk.side_effect = answer
        start = len(cloud.batches)
        await _cycle(coordinator, clock)
        assert set(held) <= {
            path for _, paths in cloud.batches[start:] for path in paths
        }
        assert coordinator._deferred_poll_paths == ()
        _fail(cloud)
        await _cycle(coordinator, clock)
        assert not coordinator.last_update_success
        failures = coordinator.cloud_hold.failures
        coordinator.client.get_resources_bulk.side_effect = RequestDeferred()
        await _cycle(coordinator, clock)
        assert not coordinator.last_update_success
        assert coordinator.cloud_hold.failures == failures
        await coordinator.async_shutdown()


async def test_r5_s04_readings_after_a_request_held_back_keep_their_values(
    hass: HomeAssistant,
) -> None:
    """R5-S04: real cycle; the first request is sent, the next one held back:
    the readings of the held request stay available with their values."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, _cloud):
        await _cycle(coordinator, clock)
        answer = coordinator.client.get_resources_bulk.side_effect
        calls = 0

        async def first_only(gateway, paths, **kwargs):
            nonlocal calls
            calls += 1
            if calls > 1:
                raise RequestDeferred
            return await answer(gateway, paths, **kwargs)

        coordinator.client.get_resources_bulk.side_effect = first_only
        await _cycle(coordinator, clock)
        held = coordinator._deferred_poll_paths
        assert calls == 2 and held
        assert coordinator.last_update_success
        for path in held:
            snapshot = coordinator.data[path]
            assert snapshot.available, path
            assert snapshot.freshness is Freshness.FRESH, path
        await coordinator.async_shutdown()


async def test_r5_s04_a_recording_held_back_is_not_counted(
    hass: HomeAssistant,
) -> None:
    """R5-S04: a recording the gate holds back ends the run without a read
    or a failure; its interval keeps no read time, so it stays due."""
    clock = RecordingClock(local(2026, 11, 14, 10))
    cloud = RecordingCloud(fail=RequestDeferred())
    rec = await manager(hass, clock, [], cloud)
    await rec.async_run("start")
    run = rec.runs[-1]
    assert len(cloud.calls) == 1
    assert run["cloud_reads"] == 0
    assert run.get("cloud") == "deferred"
    assert not any(name.startswith("cloud_") for name in run["outcomes"])
    assert rec._cloud_read_at == {}
    assert rec._cloud_deferred == {}
    assert Outcome.DEFERRED == "deferred"


# --------------------------------------------------------------- R5-S05


@pytest.mark.parametrize("follow_up", [True, False])
async def test_r5_s05_follow_up_reads_only_where_the_plan_has_them(
    hass: HomeAssistant, follow_up: bool
) -> None:
    """R5-S05: real cycle; the single read of a reading a request left
    without an answer, and the single reads after a failed request, come only
    with ``follow_up_reads`` (the app cloud's plan)."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        coordinator._read_plan = replace(
            coordinator.read_plan, follow_up_reads=follow_up
        )
        path = coordinator._paths_by_group[PollGroup.FAST][0]
        cloud.failing = {path: 500}
        await _cycle(coordinator, clock)
        assert coordinator.last_update_success
        assert [read for _, read in cloud.gets] == ([path] if follow_up else [])
        # The single reads after a whole failed request (the core fallback).
        priority = "/heatSources/actualSupplyTemperature"
        reads = len(cloud.gets)
        await coordinator._async_core_fallback((priority,))
        assert [read for _, read in cloud.gets[reads:]] == (
            [priority] if follow_up else []
        )
        await coordinator.async_shutdown()


# --------------------------------------------------------------- R5-S06


async def test_r5_s06_the_validity_follows_the_class_of_the_reading(
    hass: HomeAssistant,
) -> None:
    """R5-S06 (hook OA-RES): a setting takes the validity of its class, a
    measurement keeps its own."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, _cloud):
        await _cycle(coordinator, clock)
        snapshots = list(coordinator.data.values())
        setting = next(
            item
            for item in snapshots
            if item.resource.metadata.writable
            and coordinator.validity_limit(item) is not None
        )
        measurement = next(
            item
            for item in snapshots
            if not item.resource.metadata.writable
            and coordinator.validity_limit(item) is not None
        )
        setting_limit = coordinator.validity_limit(setting)
        measurement_limit = coordinator.validity_limit(measurement)
        coordinator._read_plan = replace(
            coordinator.read_plan,
            validity_intervals={ValueClass.MEASUREMENT: 3, ValueClass.SETTING: 5},
        )
        assert coordinator.validity_limit(setting) * 3 == setting_limit * 5
        assert coordinator.validity_limit(measurement) == measurement_limit
        await coordinator.async_shutdown()


def test_r5_s06_a_write_plan_comes_before_the_gateway() -> None:
    """R5-S06: a schedule of the access's write plan wins over the gateway's."""
    plan = WritePlan((3.0, 10.0))
    k40 = Gateway("gateway-1", device_type="k40")
    assert write_read_back_schedule(k40, icom=True, plan=plan) == (3.0, 10.0)


def test_r8_s10_a_read_plan_asks_no_more_than_a_bulk_request_carries() -> None:
    """R8-S10 (RV-R5 K3): a read plan never asks more readings per request
    than a bulk request carries."""
    assert replace(APP_READ_PLAN, max_batch=MAX_BULK_PATHS).max_batch == 30
    with pytest.raises(ValueError, match="at most 30"):
        replace(APP_READ_PLAN, max_batch=MAX_BULK_PATHS + 1)
