"""OA-5a: the coordinator with the read plan of the Open Web API, through
real cycles on the anonymized plant of tests/test_cloud_outages_plant.py
with a simulated clock (no Open Web API, no cloud, no Home Assistant entry).

The plan is the one of the Open Web API (O): probes after a failed main
cycle and the hold up to its limit (OA-F-26), the gate as the only owner of
the pauses (INV-33), the fault list with the main readings also during a
fault (OA-P-18), the explicit refresh in place of the next cycle (OA-P-13),
every group without a value read at once after a start (OA-I-31), the
paired readings in OL and the single reads a gate defers. Requests go
through a real request gate with the policy of the Open Web API where the
admission matters.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, PropertyMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator as _plant_clock
from custom_components.bosch_buderus_heating import local_gap_fill
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    ORIGIN_OPEN_WEB_API,
)
from custom_components.bosch_buderus_heating.faults import FaultTracker
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiCoordinator,
)
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.open_web_api.client import QUERY_PATH
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    DiscoveryResult,
)
from custom_components.bosch_buderus_heating.open_web_api.policy import (
    open_web_api_policy,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    PathNotOffered,
    RateLimited,
    RequestDeferred,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    BatchItemResult,
    Resource,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    PairedReads,
    open_web_api_read_plan,
)
from custom_components.bosch_buderus_heating.request_gate import (
    HELD_BY_LEVEL,
    READING_WINDOW_SECONDS,
    HeldBack,
    Level,
    Purpose,
    RequestGate,
    Subset,
    current_purpose,
    current_reading,
)
from tests.test_cloud_outages_plant import Cloud, _plant, _refresh, _shown
from tests.test_cloud_polling_plan import Clock
from tests.test_request_gate import known

COORDINATOR = "custom_components.bosch_buderus_heating.coordinator"
LOCAL_SELECTION = "custom_components.bosch_buderus_heating.local_selection"
O_PLAN = open_web_api_read_plan("standard", local=False)
MINUTE = 60.0
INTEGRATION = "custom_components.bosch_buderus_heating"


class GateClock:
    """The simulated clock of the plant for the request gate."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    def monotonic(self) -> float:
        return self.clock.now

    def time(self) -> float:
        return self.clock.utc().timestamp()

    async def sleep(self, seconds: float) -> None:
        self.clock.now += max(0.0, seconds)

    def call_later(self, delay: float, callback: Any) -> Any:
        return _Timer()


class _Timer:
    def cancel(self) -> None:
        return None


@contextmanager
def owa_plant(
    hass: HomeAssistant, clock: Clock, *, plan=O_PLAN, gated: bool = False
) -> Iterator[tuple[Any, Cloud, list[tuple[float, Purpose, tuple[str, ...]]]]]:
    """The plant with the read plan of the Open Web API and its probe while
    unavailable (the override of OpenWebApiCoordinator, OA-CS); with
    ``gated`` each bulk query asks a real request gate (policy of the Open
    Web API) with the purpose and mark the cycle set. Records (time,
    purpose, paths)."""
    sent: list[tuple[float, Purpose, tuple[str, ...]]] = []
    with (
        patch(f"{COORDINATOR}.app_read_plan", return_value=plan),
        patch.object(
            BoschBuderusDataUpdateCoordinator,
            "_async_probe_while_unavailable",
            OpenWebApiCoordinator._async_probe_while_unavailable,
        ),
        _plant(hass, clock) as (coordinator, cloud),
    ):
        gate = RequestGate(
            open_web_api_policy(lambda method, path: True, ()), clock=GateClock(clock)
        )
        answer = cloud.bulk
        # For the tests of the levels: the gate and every bulk query asked
        # (purpose, subset, paths), also the ones the gate held back.
        cloud.gate = gate
        cloud.subsets = []

        async def bulk(gateway: str, paths: Any, subset: Subset = Subset.ALL) -> Any:
            paths = tuple(paths)
            cloud.subsets.append((current_purpose(), subset, paths))
            if gated:
                async with gate.admit(
                    gateway,
                    QUERY_PATH,
                    "GET",
                    paths=paths,
                    reading=current_reading(),
                    subset=subset,
                ):
                    sent.append((clock.now, current_purpose(), paths))
                    return await answer(gateway, paths)
            sent.append((clock.now, current_purpose(), paths))
            return await answer(gateway, paths)

        coordinator.client.get_resources_bulk.side_effect = bulk
        single = cloud.get
        probe = plan.recovery.unavailable_probe

        async def get(gateway: str, path: str, **options: Any) -> Any:
            # OA-5a-N3 B1: the probe while unavailable is one single GET; it
            # fails like the bulk queries while the gateway does not answer.
            if path != probe:
                return await single(gateway, path, **options)
            if gated:
                async with gate.admit(gateway, path, "GET", reading=current_reading()):
                    sent.append((clock.now, current_purpose(), (path,)))
            else:
                sent.append((clock.now, current_purpose(), (path,)))
            if cloud.all_status is not None:
                raise ServiceUnavailable(cloud.all_status)
            return Resource(path, has_value=True, value="answered")

        coordinator.client.get_resource.side_effect = get
        # The state of the probe's unexpected errors (OpenWebApiCoordinator
        # sets it in its __init__, RV-OA-5a-N3 W-1).
        coordinator._probe_error = None
        coordinator._probe_error_logged = False
        gate.set_cadence(
            "gateway-1",
            plan.intervals[PollGroup.FAST].total_seconds(),
            local_readings=False,
            wake_interval=plan.wake_interval.total_seconds(),
        )
        yield coordinator, cloud, sent


def _groups(coordinator: Any) -> dict[PollGroup, tuple[str, ...]]:
    return dict(coordinator._paths_by_group)


async def _minutes(coordinator: Any, clock: Clock, count: int) -> None:
    for _ in range(count):
        clock.now += MINUTE
        await _refresh(coordinator)


async def test_oa_f26_probes_read_the_failed_paths_and_the_hold_bridges_the_outage(
    hass: HomeAssistant,
) -> None:
    """OA-F-26 (M-34, AK-24): a failed main cycle is probed after 2 and 5
    minutes with exactly its failed paths in one request each (no request
    in the wake-ups between, no follow-up single reads); the readings stay
    shown without a gap up to the hold limit (validity of the main readings
    minus one wake-up) and only then become unavailable."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, cloud, sent):
        assert coordinator.read_plan is O_PLAN
        fast = _groups(coordinator)[PollGroup.FAST][0]
        start = clock.now
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        cloud.all_status = 504
        await _refresh(coordinator)
        assert not coordinator.last_update_success
        failed = [path for _at, _purpose, paths in sent for path in paths]
        main = len(sent)
        assert main >= 1 and cloud.gets == []
        await _minutes(coordinator, clock, 1)
        assert len(sent) == main  # nothing between the probes
        await _minutes(coordinator, clock, 1)
        assert len(sent) == main + 1
        probe_at, purpose, probe = sent[-1]
        assert probe_at - start == pytest.approx(2 * MINUTE, abs=1.0)
        assert purpose is Purpose.PROBE_RECOVERY
        assert probe == tuple(failed[: O_PLAN.max_batch])
        await _minutes(coordinator, clock, 3)
        assert len(sent) == main + 2 and sent[-1][1] is Purpose.PROBE_RECOVERY
        assert sent[-1][2] == probe
        shown = []
        hold = O_PLAN.hold_max.total_seconds()
        while clock.now - start < hold - MINUTE:
            await _minutes(coordinator, clock, 1)
            shown.append(_shown(coordinator, fast))
        assert all(shown), shown.index(False)
        assert cloud.gets == []
        await _minutes(coordinator, clock, 3)
        assert not _shown(coordinator, fast)
        cloud.all_status = None
        while not coordinator.last_update_success:
            await _minutes(coordinator, clock, 1)
        assert _shown(coordinator, fast)
        await coordinator.async_shutdown()


async def test_oa_5a_s19_an_unavailable_gateway_costs_one_probe_per_main_interval(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S19 (RV-OA-5a W1): past the hold limit (state unavailable) one
    read of /system/basicInfo with the purpose probe_recovery replaces each
    main cycle: over two hours of outage exactly one request per main
    interval, nothing in the wake-ups between. Its first answer ends the state and the
    cycle goes on with the due groups at once."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, cloud, sent):
        main = O_PLAN.intervals[PollGroup.FAST].total_seconds()
        start = clock.now
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        cloud.all_status = 504
        await _refresh(coordinator)
        hold = O_PLAN.hold_max.total_seconds()
        while clock.now - start < hold + main:
            await _minutes(coordinator, clock, 1)
        assert coordinator.read_cycle.unavailable(clock.now)
        begin = len(sent)
        while clock.now - start < hold + main + 2 * 3600:
            await _minutes(coordinator, clock, 1)
        window = sent[begin:]
        assert len(window) == pytest.approx(2 * 3600 / main, abs=1)
        assert {paths for _at, _purpose, paths in window} == {("/system/basicInfo",)}
        assert {purpose for _at, purpose, _paths in window} == {Purpose.PROBE_RECOVERY}
        gaps = [later[0] - earlier[0] for earlier, later in itertools.pairwise(window)]
        assert all(gap == pytest.approx(main, abs=MINUTE + 1) for gap in gaps), gaps
        assert not coordinator.last_update_success
        cloud.all_status = None
        before = len(sent)
        while len(sent) == before:
            await _minutes(coordinator, clock, 1)
        assert sent[before][2] == ("/system/basicInfo",)
        assert len(sent) > before + 1  # the due groups in the same wake-up
        assert coordinator.last_update_success
        assert not coordinator.read_cycle.unavailable(clock.now)
        await coordinator.async_shutdown()


async def _until_unavailable(coordinator: Any, cloud: Cloud, clock: Clock) -> float:
    """The gateway stops answering until the state is unavailable (past the
    hold limit and one main interval); returns the main interval."""
    main = O_PLAN.intervals[PollGroup.FAST].total_seconds()
    start = clock.now
    for group in coordinator._poll_intervals:
        coordinator._next_update[group] = clock.now
    cloud.all_status = 504
    await _refresh(coordinator)
    while clock.now - start < O_PLAN.hold_max.total_seconds() + main:
        await _minutes(coordinator, clock, 1)
    assert coordinator.read_cycle.unavailable(clock.now)
    return main


async def test_oa_5a_n3_s05_an_unexpected_error_of_the_probe_is_one_failed_refresh(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-5a-N3-S05 (B1, AK-63, RV-OA-5a-N3 W-1): an error of the probe that
    is no error of the client (a ValueError, as the refused bulk query
    raised) is one failed refresh per main interval for the outage log: no
    line "Unexpected error", the state unavailable stays; the first of each
    outage is one warning with its traceback (later ones at debug level),
    its type in the diagnostics. The next answer of the probe ends the
    outage; the next outage warns again."""
    caplog.set_level(logging.DEBUG, logger=INTEGRATION)
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, cloud, _sent):
        main = await _until_unavailable(coordinator, cloud, clock)
        answer = coordinator.client.get_resource.side_effect
        coordinator.client.get_resource.side_effect = ValueError("refused")
        failures = coordinator._refresh_outage.failures
        first = len(caplog.records)
        end = clock.now + 2 * main
        while clock.now < end:
            await _minutes(coordinator, clock, 1)
        assert coordinator._refresh_outage.failures >= failures + 2
        assert not coordinator.last_update_success
        assert coordinator.read_cycle.unavailable(clock.now)
        assert _probe_warnings(caplog.records[first:]) == 1
        assert not [
            record
            for record in caplog.records[first:]
            if "Unexpected error" in record.getMessage()
            or (record.exc_info and record.levelno > logging.WARNING)
        ]
        assert coordinator._probe_error == "ValueError"
        coordinator.client.get_resource.side_effect = answer
        cloud.all_status = None
        back = clock.now
        while not coordinator.last_update_success:
            assert clock.now - back <= main, "no recovery"
            await _minutes(coordinator, clock, 1)
        # A second outage with the same fault warns once again.
        await _until_unavailable(coordinator, cloud, clock)
        coordinator.client.get_resource.side_effect = TypeError("fault")
        first = len(caplog.records)
        end = clock.now + 2 * main
        while clock.now < end:
            await _minutes(coordinator, clock, 1)
        assert _probe_warnings(caplog.records[first:]) == 1
        assert coordinator._probe_error == "TypeError"
        await coordinator.async_shutdown()


def _probe_warnings(records: list[logging.LogRecord]) -> int:
    """The warnings with a traceback of a failed probe among ``records``."""
    return sum(
        record.levelno == logging.WARNING
        and record.exc_info is not None
        and "probe of an unavailable gateway failed" in record.getMessage()
        for record in records
    )


@pytest.mark.parametrize(
    ("status", "recovers"),
    [(403, True), (404, True), (406, True), (0, False), (429, False)],
)
async def test_oa_5a_n3_s06_a_probe_refused_by_the_gateway_ends_the_state(
    hass: HomeAssistant, status: int, recovers: bool
) -> None:
    """OA-5a-N3-S06 (B1, as with the bulk query before; RV-OA-5a-N3 K-a,
    K-b): a probe the gateway answered, even with a refusal of the path
    (403, 404, 406: PROBE_ANSWERED), ends the state unavailable; a refusal
    before anything was sent (status 0) is no answer and the state stays. A
    rate limit (429) is no answer either: it is a rate limit event of the
    plant (``_cloud_refusal``; the pause itself is the gate's, plan 3.12,
    INV-33), the state stays."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, cloud, _sent):
        main = await _until_unavailable(coordinator, cloud, clock)
        cloud.all_status = None  # the bulk queries of the cycle would answer
        coordinator.client.get_resource.side_effect = (
            RateLimited(retry_after=900)
            if status == 429
            else PathNotOffered("/system/basicInfo", status)
        )
        events = coordinator._rate_limit_events
        end = clock.now + main
        while clock.now < end and not coordinator.last_update_success:
            await _minutes(coordinator, clock, 1)
        assert coordinator.last_update_success is recovers
        assert coordinator.read_cycle.unavailable(clock.now) is not recovers
        assert (coordinator._rate_limit_events > events) is (status == 429)
        assert coordinator._cloud_backoff_until <= clock.now  # the gate's pause
        await coordinator.async_shutdown()


async def test_inv33_the_gate_alone_holds_the_pause_of_a_rate_limit(
    hass: HomeAssistant,
) -> None:
    """INV-33 (M-60, plan 3.12): with the gate as the owner of the pauses a
    429 sets no pause of the coordinator (``_cloud_backoff_until``); the
    event still counts for the repeated-rate-limit repair. The app plan
    keeps its own pause."""
    for plan, owns in ((O_PLAN, False), (APP_READ_PLAN, True)):
        clock = Clock()
        with owa_plant(hass, clock, plan=plan) as (coordinator, _cloud, _sent):
            coordinator.client.get_resources_bulk.side_effect = RateLimited(
                retry_after=900
            )
            for group in coordinator._poll_intervals:
                coordinator._next_update[group] = clock.now
            await _refresh(coordinator)
            assert (coordinator._cloud_backoff_until > clock.now) is owns
            assert coordinator._rate_limit_events == 1
            await coordinator.async_shutdown()


async def test_oa_p18_an_active_fault_is_read_with_the_main_readings(
    hass: HomeAssistant,
) -> None:
    """OA-P-18 (M-49): while a real fault is active the fault list is read
    every main interval under the Open Web API, not every minute as with
    the app cloud."""
    results = {}
    for name, plan in (("owa", O_PLAN), ("app", APP_READ_PLAN)):
        clock = Clock()
        with (
            patch.object(
                FaultTracker,
                "active_faults",
                new_callable=PropertyMock,
                return_value=(object(),),
            ),
            owa_plant(hass, clock, plan=plan) as (coordinator, _cloud, sent),
        ):
            faults = set(_groups(coordinator)[PollGroup.NOTIFICATIONS])
            assert faults
            await _minutes(coordinator, clock, 60)
            results[name] = sum(1 for _at, _p, paths in sent if faults & set(paths))
            assert (
                coordinator._group_interval(PollGroup.NOTIFICATIONS)
                == plan.active_fault_interval
            )
            await coordinator.async_shutdown()
    assert results["owa"] <= 4
    assert results["app"] >= 50


async def test_oa_p13_explicit_refreshes_every_minute_read_once_per_main_interval(
    hass: HomeAssistant,
) -> None:
    """OA-P-13 (M-36, AK-22): an explicit refresh every minute for two hours
    asks with the purpose explicit and takes the place of the next cycle;
    the gate lets one full reading through per main interval, a refresh it
    refuses sends nothing and leaves the deadlines as they were."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, _cloud, sent):
        start = clock.now
        for _ in range(120):
            clock.now += MINUTE
            await coordinator.async_request_refresh()
            await _refresh(coordinator)
        readings = sorted({round(at - start) // 60 for at, _p, _paths in sent})
        main = O_PLAN.intervals[PollGroup.FAST].total_seconds() / 60
        assert len(readings) <= 120 / main + 1, readings
        assert {purpose for _at, purpose, _paths in sent} <= {
            Purpose.EXPLICIT,
            Purpose.POLL_CORE,
            Purpose.POLL_SETTINGS,
        }
        assert any(purpose is Purpose.EXPLICIT for _at, purpose, _paths in sent)
        assert not coordinator.read_cycle.explicit
        await coordinator.async_shutdown()


async def test_oa_5a_s20_an_explicit_refresh_in_level_low_reads_only_settings(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S20 (RV-OA-5a W5/K3): in level low the gate admits an explicit
    refresh only for settings: the settings of the cycle form requests of their own and
    ask again with the subset settings, the main readings and the groups of
    a longer interval it made due are not sent and keep their deadline (no
    extra cycle). In level normal no request asks
    with the subset settings (the spacing of the full readings holds). The
    refresh becomes the cycle only under the lock (begin)."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, cloud, sent):
        groups = _groups(coordinator)
        await coordinator.async_request_refresh()  # level normal
        assert all(subset is Subset.ALL for _p, subset, _paths in cloud.subsets)
        assert not coordinator.read_cycle.explicit
        assert not coordinator.read_cycle.explicit_pending
        # One main interval later: a refresh within the spacing of the gate
        # reads no group a cycle just read (OA-5a-N4-S07).
        clock.now += O_PLAN.intervals[PollGroup.FAST].total_seconds()
        known(cloud.gate, 220, "gateway-1")
        assert cloud.gate.level("gateway-1") is Level.LOW
        fast_due = coordinator._next_update[PollGroup.FAST]
        # Groups of a longer interval, not read lately: the refresh makes
        # them due, the level holds them back, they get their deadline back.
        slow_due = {
            group: coordinator._next_update[group]
            for group in (PollGroup.ENERGY, PollGroup.SLOW, PollGroup.HOURLY)
            if group in coordinator._next_update
        }
        assert slow_due and all(due > clock.now + MINUTE for due in slow_due.values())
        before = len(sent)
        await coordinator.async_request_refresh()
        read = [path for _at, _p, paths in sent[before:] for path in paths]
        assert read, "no settings read"
        assert set(read) == set(groups[PollGroup.CONTROL])  # every setting
        assert {purpose for _at, purpose, _paths in sent[before:]} == {Purpose.EXPLICIT}
        settings = [
            paths
            for purpose, subset, paths in cloud.subsets
            if subset is Subset.SETTINGS
        ]
        assert settings and {path for paths in settings for path in paths} == set(read)
        assert coordinator._next_update[PollGroup.FAST] == fast_due
        assert {group: coordinator._next_update[group] for group in slow_due} == (
            slow_due
        )
        assert not coordinator.read_cycle.explicit
        await coordinator.async_shutdown()


async def test_oa_5a_n4_s08_an_explicit_refresh_after_a_cycle_reads_no_path_twice(
    hass: HomeAssistant,
) -> None:
    """OA-5a-N4-S08 (OA-P-13, AK-22; RV-OA-LL round 2): an explicit refresh
    every minute right after the cycle of the plan, for two hours: no path
    is read twice within the spacing of the gate (main interval less half a
    wake-up). The refresh reads only the groups the plan did not read
    lately, in place of a cycle and not as a full reading beside it."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, _cloud, sent):
        await _minutes(coordinator, clock, 30)
        start = len(sent)
        for _ in range(120):
            clock.now += MINUTE
            await _refresh(coordinator)
            await coordinator.async_request_refresh()
        main = O_PLAN.intervals[PollGroup.FAST].total_seconds()
        spacing = main - O_PLAN.wake_interval.total_seconds() / 2
        times: dict[str, list[float]] = {}
        for at, _purpose, paths in sent[start:]:
            for path in paths:
                times.setdefault(path, []).append(at)
        too_soon = {
            path: later - earlier
            for path, moments in times.items()
            for earlier, later in itertools.pairwise(moments)
            if later - earlier < spacing
        }
        assert not too_soon, too_soon
        purposes = {purpose for _at, purpose, _paths in sent[start:]}
        assert {Purpose.EXPLICIT, Purpose.POLL_CORE} <= purposes, purposes
        fast = _groups(coordinator)[PollGroup.FAST]
        assert all(len(times[path]) <= 120 * MINUTE / main + 1 for path in fast)
        await coordinator.async_shutdown()


async def test_oa_5a_n4_s10_a_refresh_after_a_failed_cycle_reads_the_main_readings(
    hass: HomeAssistant,
) -> None:
    """OA-5a-N4-S10 (RV-OA-5a-N4 W-2; OA-P-13): the cycle at the deadline of
    the main readings fails (503); its deadlines move on without a reading.
    An explicit refresh a minute later reads the main readings and the fault
    list (asked by the failed cycle, without an answer), as no bulk query
    read them with success within the spacing of the gate."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, cloud, sent):
        await _minutes(coordinator, clock, 30)
        clock.now = coordinator._next_update[PollGroup.FAST]
        cloud.all_status = 503
        await _refresh(coordinator)
        cloud.all_status = None
        assert coordinator._next_update[PollGroup.FAST] > clock.now + MINUTE
        clock.now += MINUTE
        before = len(sent)
        await coordinator.async_request_refresh()
        read = {path for _at, _p, paths in sent[before:] for path in paths}
        assert set(_groups(coordinator)[PollGroup.FAST]) <= read, read
        # Also the fault list, the first bulk query the failed cycle asked.
        assert set(_groups(coordinator)[PollGroup.NOTIFICATIONS]) <= read, read
        assert {purpose for _at, purpose, _paths in sent[before:]} == {Purpose.EXPLICIT}
        await coordinator.async_shutdown()


async def test_oa_5a_n4_s16_a_refresh_reads_what_a_partial_answer_missed(
    hass: HomeAssistant,
) -> None:
    """OA-5a-N4-S16 (RV-OA-5a-N4 K-2; OA-P-13): at the deadline of the main
    readings one of them gets an item error beside the answered ones (also
    on its own GET); its group moves on as planned. An explicit refresh a
    minute later reads the main readings again, so the missing value does
    not wait for the next deadline. A main reading the plant does not have
    (404) makes no refresh read its group again, and one that keeps failing
    only once (W-3)."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, cloud, sent):
        await _minutes(coordinator, clock, 30)
        fast = set(_groups(coordinator)[PollGroup.FAST])
        missing = sorted(fast)[0]
        clock.now = coordinator._next_update[PollGroup.FAST]
        cloud.failing[missing] = 500
        cloud.get_status = 503
        await _refresh(coordinator)
        del cloud.failing[missing]
        cloud.get_status = None
        assert coordinator._next_update[PollGroup.FAST] > clock.now + MINUTE
        clock.now += MINUTE
        before = len(sent)
        await coordinator.async_request_refresh()
        read = {path for _at, _p, paths in sent[before:] for path in paths}
        assert fast <= read, read
        assert {purpose for _at, purpose, _paths in sent[before:]} == {Purpose.EXPLICIT}
        # A path the plant does not have: the group counts as read.
        clock.now = coordinator._next_update[PollGroup.FAST]
        cloud.failing[missing] = 404
        await _refresh(coordinator)
        clock.now += MINUTE
        before = len(sent)
        await coordinator.async_request_refresh()
        read = {path for _at, _p, paths in sent[before:] for path in paths}
        assert not fast & read, read
        # W-3 (round 3): a main reading that keeps failing (500, its own GET
        # 503) for three hours, with an explicit refresh every minute: after
        # the one read again at once of its first error the main readings
        # come at most once per main interval, as with a 404.
        main = O_PLAN.intervals[PollGroup.FAST].total_seconds()
        clock.now = coordinator._next_update[PollGroup.FAST] - MINUTE
        cloud.failing[missing] = 500
        cloud.get_status = 503
        start = len(sent)
        for _minute in range(180):
            clock.now += MINUTE
            await _refresh(coordinator)
            await coordinator.async_request_refresh()
        # A reading of the main readings: its bulk queries in a row, of one
        # purpose (a refresh right after the plan's reading is one more).
        readings: list[float] = []
        last: tuple[float, Purpose] | None = None
        for at, purpose, paths in sent[start:]:
            if not fast & set(paths):
                continue
            if last is None or purpose is not last[1] or at - last[0] > 30:
                readings.append(at)
            last = (at, purpose)
        assert len(readings) >= 3 * 3600 / main - 1, readings
        gaps = [later - earlier for earlier, later in itertools.pairwise(readings[1:])]
        assert all(gap >= 0.9 * main for gap in gaps), (readings, gaps)
        await coordinator.async_shutdown()


async def test_oa_i31_every_group_without_a_value_is_read_at_once_after_a_start(
    hass: HomeAssistant,
) -> None:
    """OA-I-31 (M-74): a start from the inventory (a reload) makes every
    group without a value due: the first cycle reads all of them, the main
    readings first, then settings, slow readings and containers; with the
    gate exhausted it reads nothing and the values stay empty."""
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, _cloud, sent):
        resources = dict(coordinator.resources)
        coordinator.start_from_inventory(
            resources, reason="start_from_inventory", age_seconds=0, seen={}
        )
        groups = _groups(coordinator)
        await _refresh(coordinator)
        assert coordinator.last_update_success
        read = [path for _at, _p, paths in sent for path in paths]
        wanted = {path for items in groups.values() for path in items}
        assert wanted <= set(read)

        def first(group: PollGroup) -> int:
            return min(read.index(path) for path in groups[group])

        order = [
            first(group)
            for group in (PollGroup.FAST, PollGroup.CONTROL, PollGroup.SLOW)
            if groups.get(group)
        ]
        assert order == sorted(order)
        if groups.get(PollGroup.HOURLY):
            assert first(PollGroup.HOURLY) > first(PollGroup.FAST)
        await coordinator.async_shutdown()
    clock = Clock()
    with owa_plant(hass, clock, gated=True) as (coordinator, cloud, sent):
        resources = dict(coordinator.resources)
        known(cloud.gate, 0, "gateway-1")
        assert cloud.gate.level("gateway-1") is Level.EXHAUSTED
        coordinator.start_from_inventory(
            resources, reason="start_from_inventory", age_seconds=0, seen={}
        )
        wanted = {path for items in _groups(coordinator).values() for path in items}
        await _refresh(coordinator)
        assert sent == []  # exhausted: no request
        assert not any(_shown(coordinator, path) for path in wanted)
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("reason", "goes_on"),
    [
        ("spacing", True),
        (HELD_BY_LEVEL, True),
        ("paused_access", False),
        ("paused_gateway", False),
        ("total_cap", False),
        ("read_cap", False),
        (None, False),
    ],
)
async def test_oa_ll_s14_a_purpose_held_back_leaves_the_requests_of_the_others(
    hass: HomeAssistant, reason: str | None, goes_on: bool
) -> None:
    """OA-LL-S14 (OA-P-19, RV-OA-LL round 9): the gate holds back the
    settings of a cycle (the fault list first, spaced by an hour in
    critical). Held back for their purpose alone (spacing, level) the
    main readings of the same cycle are still read, and the settings are
    asked once only (the gate is not asked again for them in this cycle);
    the readings held back stay valid one interval longer. Held back for
    the whole cycle (a pause, a cap of the book, a deferral without a
    reason) nothing more is asked after it, as before."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, _cloud, sent):
        recorded = coordinator.client.get_resources_bulk.side_effect
        asked: list[Purpose] = []
        held: set[str] = set()

        async def bulk(gateway: str, paths: Any, subset: Subset = Subset.ALL) -> Any:
            purpose = current_purpose()
            asked.append(purpose)
            if purpose is Purpose.POLL_SETTINGS:
                held.update(paths)
                raise HeldBack(reason) if reason else RequestDeferred("held")
            return await recorded(gateway, paths, subset)

        coordinator.client.get_resources_bulk.side_effect = bulk
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        await _refresh(coordinator)
        assert coordinator.last_update_success
        first = asked.index(Purpose.POLL_SETTINGS)
        fast = set(_groups(coordinator)[PollGroup.FAST])
        core = {
            path for _at, p, paths in sent if p is Purpose.POLL_CORE for path in paths
        }
        deferred = coordinator.read_cycle._deferred
        if goes_on:
            # A request of the main readings came after the held one.
            assert Purpose.POLL_CORE in asked[first + 1 :], asked
            assert fast <= core, sorted(fast - core)
            assert asked.count(Purpose.POLL_SETTINGS) == 1, asked
            assert not fast & set(deferred)
        else:
            assert asked[first + 1 :] == [], asked
        assert held <= set(deferred), sorted(held - set(deferred))
        await coordinator.async_shutdown()


async def test_oa_5a_s07_a_deferred_single_read_is_not_counted_as_a_failure(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S07 (RV-R5 W1): a single read the gate defers ends the single
    reads without a failure; the readings keep their values. Fault sources
    the gate defers stay pending for a later cycle."""
    clock = Clock()
    with owa_plant(hass, clock, plan=APP_READ_PLAN) as (coordinator, _cloud, _sent):
        coordinator.client.get_resource.side_effect = RequestDeferred("held")
        fast = _groups(coordinator)[PollGroup.FAST][:2]
        before = coordinator.capability_metrics(fast[0])
        assert await coordinator._async_single_get_fallback(tuple(fast)) == ()
        assert coordinator.client.get_resource.call_count == 1
        assert coordinator.capability_metrics(fast[0]) == before
        coordinator._fault_candidates_pending = {"/notifications-x"}
        coordinator.client.get_resources_bulk.side_effect = RequestDeferred("held")
        await coordinator._async_read_fault_candidates(dict(coordinator.data))
        assert coordinator._fault_candidates_pending == {"/notifications-x"}
        await coordinator.async_shutdown()


async def test_oa_5a_s08_without_follow_up_reads_a_failed_batch_is_not_split(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S08 (RV-R5 W2): with follow-up reads off (the Open Web API) the
    readings of a batch that failed beside answered ones are not read apart
    in later cycles (COORD-3, with its outage probe) and no single read
    follows; the app cloud keeps COORD-3."""
    for plan, split in ((O_PLAN, False), (APP_READ_PLAN, True)):
        clock = Clock()
        with owa_plant(hass, clock, plan=plan) as (coordinator, cloud, _sent):
            slow = _groups(coordinator)[PollGroup.SLOW]
            answer = cloud.bulk

            async def bulk(
                gateway: str, paths: Any, slow: Any = slow, answer: Any = answer
            ) -> Any:
                if slow[0] in paths:
                    raise ServiceUnavailable(503)
                return await answer(gateway, paths)

            coordinator.client.get_resources_bulk.side_effect = bulk
            for group in coordinator._poll_intervals:
                coordinator._next_update[group] = clock.now
            await _refresh(coordinator)
            assert coordinator.last_update_success
            assert bool(coordinator._failing_batch_paths) is split
            if not split:
                assert cloud.gets == []
            await coordinator.async_shutdown()


async def test_oa_5a_s23_a_deferred_reading_stays_shown_one_interval_longer(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S23 (RV-OA-5a W4 a): readings the gate deferred (nothing sent)
    stay valid and shown one interval of their group longer, then they become
    unavailable; a deferred cycle is no failure."""
    clock = Clock()
    with owa_plant(hass, clock) as (coordinator, _cloud, _sent):
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        await _refresh(coordinator)
        fast = _groups(coordinator)[PollGroup.FAST][0]
        snapshot = coordinator.data[fast]
        interval = O_PLAN.intervals[PollGroup.FAST]
        base = coordinator.validity_limit(snapshot)
        assert base is not None
        coordinator.client.get_resources_bulk.side_effect = RequestDeferred("held")
        start = clock.now
        while clock.now - start < base.total_seconds() - MINUTE:
            await _minutes(coordinator, clock, 1)
        assert coordinator.last_update_success
        assert coordinator.validity_limit(coordinator.data[fast]) == base + interval
        await _minutes(coordinator, clock, 3)
        assert _shown(coordinator, fast)
        while clock.now - start < (base + interval).total_seconds() + MINUTE:
            await _minutes(coordinator, clock, 1)
        assert not _shown(coordinator, fast)
        await coordinator.async_shutdown()


async def test_oa_5a_s24_a_flapping_local_value_costs_one_stand_in_per_main_interval(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S24 (RV-OA-5a W4 b), OA-P-17: in OL a paired reading whose local value
    ends every minute (flapping) is read from the cloud as a stand-in at
    most once per main interval and path."""
    ol_plan = open_web_api_read_plan("standard", local=True)
    clock = Clock()
    with owa_plant(hass, clock, plan=ol_plan) as (coordinator, _cloud, _sent):
        path = _groups(coordinator)[PollGroup.FAST][0]
        old = coordinator.data[path]
        coordinator.data[path] = replace(
            old, last_success=old.last_success - timedelta(hours=2)
        )
        stand_ins = []
        main = ol_plan.intervals[PollGroup.FAST].total_seconds()
        start = clock.now
        while clock.now - start < 2 * main:
            coordinator._local_served[path] = clock.now  # shown locally
            coordinator._urgent_reads.clear()
            coordinator._update_local_served()  # and ended again
            if path in coordinator._urgent_reads:
                stand_ins.append(clock.now - start)
            clock.now += MINUTE
        assert stand_ins == [0.0, main], stand_ins
        await coordinator.async_shutdown()


async def test_oa_5a_s25_a_change_of_the_faults_makes_the_settings_due_debounced(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S25 (RV-OA-5a W4 c): in OL a change of the active fault codes
    makes the settings due in the next wake-up, at most once per event
    spacing (10 minutes); a change within it waits for its end and is not
    lost."""
    ol_plan = open_web_api_read_plan("standard", local=True)
    codes: list[str] = []
    clock = Clock()
    with (
        patch.object(
            FaultTracker,
            "active",
            new_callable=PropertyMock,
            side_effect=lambda: [Mock(fingerprint=code) for code in codes],
        ),
        owa_plant(hass, clock, plan=ol_plan) as (coordinator, _cloud, sent),
    ):
        groups = _groups(coordinator)
        settings = set(groups[PollGroup.CONTROL]) - set(groups[PollGroup.FAST])
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = clock.now
        await _refresh(coordinator)  # the codes seen first: no event
        start = clock.now

        def settings_read_at() -> list[int]:
            return sorted(
                {
                    round((at - start) / MINUTE)
                    for at, _purpose, paths in sent
                    if at > start and settings & set(paths)
                }
            )

        coordinator._next_update[PollGroup.FAST] = clock.now  # a main cycle
        codes.append("A")
        clock.now += MINUTE
        await _refresh(coordinator)  # sees A: the settings are due
        await _minutes(coordinator, clock, 1)
        assert settings_read_at() == [2]
        coordinator._next_update[PollGroup.FAST] = clock.now
        codes.append("B")
        await _minutes(coordinator, clock, 1)  # within the spacing: waits
        await _minutes(coordinator, clock, 1)
        assert settings_read_at() == [2]
        while clock.now - start < 12 * MINUTE:
            coordinator._next_update[PollGroup.FAST] = clock.now
            await _minutes(coordinator, clock, 1)
        assert len(settings_read_at()) == 2 and settings_read_at()[1] >= 11
        assert coordinator.read_cycle.events == 2
        await coordinator.async_shutdown()


async def test_oa_5a_s11_paired_readings_are_skipped_while_the_local_value_is_valid(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S11 (plan 3.9, OL): under a plan that skips paired readings a
    locally shown reading is not read from the cloud at any time (the app
    cloud reads it at its slower rate), and the local values count as on
    whatever the option says (LocalSelection.enabled, one place)."""
    ol_plan = open_web_api_read_plan("standard", local=True)
    for plan, skipped in ((ol_plan, True), (APP_READ_PLAN, False)):
        clock = Clock()
        with owa_plant(hass, clock, plan=plan) as (coordinator, _cloud, _sent):
            path = _groups(coordinator)[PollGroup.FAST][0]
            coordinator._local_served[path] = clock.now
            assert coordinator._served_skip(path, clock.now) is skipped
            await coordinator.async_shutdown()
    with patch(f"{LOCAL_SELECTION}.local_values_enabled", return_value=False):
        assert not LocalSelection(Mock(), "target").enabled
        selection = LocalSelection(Mock(), "target")
        selection.paired_reads = PairedReads.SKIP_WHILE_LOCAL
        assert selection.enabled


def _grid_coordinator(tick: float = 60.0) -> Any:
    """An Open Web API coordinator with only what the deadlines read: a fast
    group of 300 s and a slow group of 3600 s, a wake-up of ``tick``."""
    coordinator = object.__new__(OpenWebApiCoordinator)
    coordinator._poll_intervals = {
        PollGroup.FAST: timedelta(seconds=300),
        PollGroup.SLOW: timedelta(seconds=3600),
    }
    coordinator._tick_seconds = tick
    coordinator._next_update = {}
    coordinator._spread_progress = {}
    coordinator._interrupted_progress = {}
    return coordinator


def test_oa_5a_n4_s20_the_deadlines_lie_on_one_grid() -> None:
    """OA-5a-N4-S20 (RV-OA-LL round 6 W-1): the next deadline of a group is
    the deadline it had, moved on by whole intervals to the first one more
    than half an interval after the reading: a reading a wake-up or more
    late, a reading outside the wake-ups (the read-back of a change, an
    explicit refresh) or a later new start keep the grid of the group, and
    a group read late keeps its next deadline (no interval skipped)."""
    coordinator = _grid_coordinator()
    fast, slow = PollGroup.FAST, PollGroup.SLOW
    coordinator._advance_groups((fast, slow), 1000.0)
    assert coordinator._next_update == {fast: 1300.0, slow: 4600.0}
    # A wake-up late (1340 instead of 1300): 1600, not 1640.
    coordinator._advance_groups((fast,), 1340.0)
    assert coordinator._next_update[fast] == 1600.0
    # 110 s after its deadline: 1900, no interval skipped.
    coordinator._advance_groups((fast,), 1710.0)
    assert coordinator._next_update[fast] == 1900.0
    # Read outside the wake-ups 200 s before its deadline: it stays.
    coordinator._advance_groups((fast,), 1700.0)
    assert coordinator._next_update[fast] == 1900.0
    coordinator._advance_groups((slow,), 4620.0)
    assert coordinator._next_update == {fast: 1900.0, slow: 8200.0}
    # More than half an interval late: the next point of the grid after it.
    coordinator._advance_groups((fast,), 2100.0)
    assert coordinator._next_update[fast] == 2500.0
    # Every reading moment: on the grid of the group, more than half an
    # interval after the reading and at most one and a half (or the deadline
    # it had, read early).
    for moment in (2401.0, 2549.9, 2650.0, 2651.0, 2899.0, 7777.7, 8200.0):
        for group, interval in ((fast, 300.0), (slow, 3600.0)):
            before = coordinator._next_update[group]
            coordinator._advance_groups((group,), moment)
            deadline = coordinator._next_update[group]
            assert (deadline - before) % interval == 0, (group, moment, deadline)
            assert moment + interval / 2 < deadline, (group, moment)
            assert deadline <= max(before, moment + 1.5 * interval), (group, moment)
    # A new period: the slots of the group are due again.
    coordinator._spread_progress[fast] = {"/a": 1.0}
    coordinator._advance_groups((fast,), 9000.0)
    assert fast not in coordinator._spread_progress


def test_oa_5a_n4_s20_a_slot_waits_for_a_cycle_with_a_due_group() -> None:
    """OA-5a-N4-S20 (RV-OA-LL round 6 W-1): the paths of a slot (O41) are
    read only in a cycle that reads a due group anyway; a wake-up with no
    group due, or with every path of the due groups already read in their
    period, reads no slot (it would cost a request of its own)."""
    coordinator = _grid_coordinator()
    fast, slow = PollGroup.FAST, PollGroup.SLOW
    paths = {fast: ("/a", "/b"), slow: ("/c",)}
    done: dict[PollGroup, set[str]] = {fast: set(), slow: set()}
    coordinator._progress = lambda group, now: done[group]
    slot = ((slow, "/c"),)
    with patch.object(
        BoschBuderusDataUpdateCoordinator, "_early_reads", return_value=slot
    ) as base:
        assert coordinator._early_reads(paths, (), 100.0) == ()
        base.assert_not_called()
        assert coordinator._early_reads(paths, (fast,), 100.0) == slot
        done[fast] = {"/a"}
        assert coordinator._early_reads(paths, (fast,), 100.0) == slot
        done[fast] = {"/a", "/b"}
        assert coordinator._early_reads(paths, (fast,), 100.0) == ()
        assert base.call_count == 2


# OA-ON-2-S03: the gateway's energy collection that the app described and
# the Open Web API does not have (404 in the capture).
APP_ONLY = "/heatSources/emon/dhwConsumption"


class _Refusals:
    """The refused paths the inventory keeps, with their times (RV-OA-LL
    round 12)."""

    def __init__(self) -> None:
        self.kept: dict[str, datetime] = {}

    def refused(self, _gateway: str) -> dict[str, datetime]:
        return dict(self.kept)

    def note_refused(
        self, _gateway: str, paths: Iterable[str], at: datetime | None = None
    ) -> None:
        self.kept.update(dict.fromkeys(paths, at or dt_util.utcnow()))

    def release_refused(self, _gateway: str, paths: Iterable[str]) -> None:
        for path in paths:
            self.kept.pop(path, None)


def _refusing_coordinator(
    origins: dict[str, str | None], refusals: _Refusals | None = None
) -> Any:
    """An Open Web API coordinator with only what the refusals of the app's
    descriptions read: the inventory gives each path's origin, stores every
    path of ``origins`` and keeps the refusals; a 404 pauses for an hour."""
    coordinator = object.__new__(OpenWebApiCoordinator)
    coordinator.hass = SimpleNamespace(data={})
    coordinator.gateway = SimpleNamespace(gateway_id="gw")
    kept = refusals or _Refusals()
    coordinator.inventory = SimpleNamespace(
        origin=lambda _gateway, path: origins.get(path),
        resources=lambda _gateway: {path: Resource(path=path) for path in origins},
        refused=kept.refused,
        note_refused=kept.note_refused,
        release_refused=kept.release_refused,
        refusals=kept,
    )
    coordinator.resources = {path: Resource(path=path) for path in origins}
    coordinator._negative_until = {}
    coordinator._refusal_pause = lambda _path, _status: timedelta(hours=1)
    coordinator._requeried = {}
    coordinator._requery_added = set()
    coordinator._doubtful = {}
    coordinator._cloud_answered = set()
    coordinator._found_now = False
    coordinator._answered_at = {}
    coordinator._refused_loaded = False
    coordinator._capability_metrics = {}
    coordinator._poll_group = lambda _resource: PollGroup.SLOW
    coordinator._poll_intervals = {PollGroup.SLOW: timedelta(minutes=5)}
    coordinator._rebuild_poll_groups = lambda: None
    coordinator.data = {}
    return coordinator


def _snapshot(
    category: str | None,
    *,
    available: bool = False,
    attempt: int = 0,
    source: SnapshotSource = SnapshotSource.BATCH,
) -> Any:
    return SimpleNamespace(
        last_error_category=category,
        available=available,
        last_attempt=attempt,
        source=source,
    )


# A reading that answered in the same cycle (RV-OA-LL round 12).
ANSWERED = "/dhwCircuits/dhw1/actualTemp"


@pytest.mark.parametrize(
    ("before", "after", "origin", "answered_before", "refused"),
    [
        ("startup_inventory", "http_404", None, False, True),
        ("startup_inventory", "http_403", None, False, True),
        ("startup_inventory", "http_406", None, False, True),
        # Its own reading before: a 404 is a failure of a known reading.
        (None, "http_404", None, True, False),
        # RV-OA-LL round 13: found only by its stored description, never
        # answered by the Open Web API: its first refusal counts.
        (None, "http_404", None, False, True),
        # The Open Web API described it itself: its 404 counts as usual.
        ("startup_inventory", "http_404", ORIGIN_OPEN_WEB_API, False, False),
        # No refusal: a server error stays a failure.
        ("startup_inventory", "http_500", None, False, False),
        (None, "http_500", None, False, False),
    ],
)
def test_oa_ll_s16_a_refused_app_description_is_not_read_again(
    monkeypatch: pytest.MonkeyPatch,
    before: str | None,
    after: str,
    origin: str | None,
    answered_before: bool,
    refused: bool,
) -> None:
    """OA-LL-S16 (OA-ON-2-S03): after a change from the app the first cycle
    of the source of the Open Web API reads the gateway's energy
    collections the app described and gets 404. A path of the app's
    description that the source had not read yet and the Open Web API
    refused waits like a refused reading (it was read again by each new
    start of the source); a new start of the source keeps it waiting, and
    the failed reading stays what it is (no value is made up)."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    coordinator = _refusing_coordinator({APP_ONLY: origin})
    # A source that took the refusals of the inventory already (once per
    # source, _refused): its own refusal counts at once.
    coordinator._refused()
    if answered_before:
        coordinator._note_refused(
            {}, {APP_ONLY: _snapshot(None, available=True, attempt=0)}
        )
    failed = _snapshot(after, attempt=1)
    answer = _snapshot(None, available=True, attempt=1)
    data = {APP_ONLY: failed, ANSWERED: answer}
    coordinator._note_refused({APP_ONLY: _snapshot(before)}, data)
    assert data == {APP_ONLY: failed, ANSWERED: answer}
    assert (APP_ONLY in coordinator._refused()) is refused
    assert (coordinator._negative_until.get(APP_ONLY) == 4600.0) is refused
    coordinator._note_refused({}, None)
    # A new start of the source: the refusal holds over it.
    again = _refusing_coordinator({APP_ONLY: origin, "/system/x": None})
    again.hass = coordinator.hass
    again._negative_until["/system/x"] = 0.0
    again._hold_refused()
    assert (APP_ONLY in again._negative_until) is refused
    assert again._negative_until["/system/x"] == 0.0
    # A longer pause stays.
    again._negative_until[APP_ONLY] = 9000.0
    again._hold_refused()
    assert again._negative_until[APP_ONLY] == 9000.0


@pytest.mark.parametrize("rediscovery", [False, True])
async def test_oa_ll_s17_a_refused_path_comes_back_only_when_found(
    rediscovery: bool,
) -> None:
    """OA-LL-S17 (OA-ON-2-S03): a stored description of a path the Open
    Web API refused is no find of a discovery (it was shown as a fresh
    reading with the app's old values and read again with 404 after the new
    plan) and no part the discovery misses (it searched for it again with a
    warning); a discovery that finds a refused path takes the refusal back
    and it is read again at once."""
    found = "/heatSources/emon/chConsumption"
    kept = "/heatSources/emon/totalConsumption"
    coordinator = _refusing_coordinator({APP_ONLY: None, found: None, kept: None})
    coordinator._refused().update({APP_ONLY, found})
    coordinator._negative_until.update({APP_ONLY: 5000.0, found: 5000.0})
    planned: list[set[str]] = []
    coordinator._plan_after_discovery = lambda resources, _shape: planned.append(
        set(resources)
    )

    async def run(fresh: bool = False) -> DiscoveryResult:
        return DiscoveryResult("complete", found={found: Resource(path=found)})

    coordinator._discovery = SimpleNamespace(async_run=run, open_paths=tuple)
    discovered = await coordinator._discover_resources(rediscovery=rediscovery)
    assert coordinator._refused() == {APP_ONLY}
    assert coordinator._negative_until == {APP_ONLY: 5000.0}
    if rediscovery:
        assert set(discovered) == {found}
        return
    assert set(discovered) == {found, kept}
    assert planned == [{found, kept}]
    # No part the discovery misses: no search series, no warning.
    coordinator.inventory.expected = lambda _gateway, _origin: dict.fromkeys(
        (APP_ONLY, found, kept)
    )
    coordinator.view_capabilities = SimpleNamespace(
        gateway=SimpleNamespace(offered=dict)
    )
    assert set(coordinator._expected_resources()) == {found, kept}


def _offering(paths: set[str]) -> Any:
    """The view of a positive list of these paths."""
    gateway = SimpleNamespace(
        offers=paths.__contains__,
        offered=lambda readings: {
            path: value for path, value in readings.items() if path in paths
        },
    )
    return SimpleNamespace(gateway=gateway)


@pytest.mark.parametrize("found_unoffered", [False, True])
async def test_oa_ll_s18_an_app_description_outside_the_positive_list_is_no_find(
    found_unoffered: bool,
) -> None:
    """OA-LL-S18 (P12, RV-OA-LL round 10 point 3): after a change from the
    app the stored descriptions stand for a discovery of the Open Web API only
    for paths of its positive list. One outside it (the heating temperature
    of a circuit) is no find: it was merged as a fresh reading with the app's
    last value, and its control showed the old value and had every change
    refused. A path of the positive list stands as before; a discovery that
    finds a path takes it in (each run here finds the mode of the circuit: a
    run without a find counts nothing, RV-OA-LL round 18)."""
    offered = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = "/heatingCircuits/hc1/operationMode"
    outside = "/heatingCircuits/hc1/temperatureLevels/comfort2"
    coordinator = _refusing_coordinator({offered: None, outside: None})
    coordinator.view_capabilities = _offering({offered})
    planned: list[set[str]] = []
    coordinator._plan_after_discovery = lambda resources, _shape: planned.append(
        set(resources)
    )
    found = {mode: Resource(path=mode)}
    if found_unoffered:
        found[outside] = Resource(path=outside)

    async def run(fresh: bool = False) -> DiscoveryResult:
        return DiscoveryResult("complete", found=dict(found))

    coordinator._discovery = SimpleNamespace(async_run=run, open_paths=tuple)
    discovered = await coordinator._discover_resources()
    expected = {offered, mode, outside} if found_unoffered else {offered, mode}
    assert set(discovered) == expected
    assert planned == [expected]
    if found_unoffered:
        assert discovered[outside] is found[outside]


async def test_oa_ll_s19_a_new_source_holds_refused_paths_before_its_first_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S19 (OA-ON-2-S03, RV-OA-LL round 10 W-2): a newly built source
    whose resources hold a path refused before (in the same Home Assistant)
    pauses it before its first cycle reads: without the hold the first cycle
    asked for it again (a second series of 404 and more counted
    requests)."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    coordinator = _refusing_coordinator({APP_ONLY: None, "/system/x": None})
    coordinator._refused().add(APP_ONLY)
    coordinator._look_now = lambda: False
    coordinator._hold_unoffered = lambda: ()
    coordinator._follow_plan = lambda: None
    paused: list[dict[str, float]] = []

    async def cycle(self: Any) -> dict[str, Any]:
        paused.append(dict(self._negative_until))
        return {}

    monkeypatch.setattr(OpenWebApiCoordinator.__mro__[1], "_async_update_data", cycle)
    assert await coordinator._async_update_data() == {}
    assert paused == [{APP_ONLY: 4600.0}]


def test_oa_ll_s20_a_refusal_holds_over_a_new_start_of_home_assistant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S20 (0f Nr. 33, RV-OA-LL round 12): a refusal is kept in the
    inventory with its time. After a new start of Home Assistant (an empty
    memory, the same inventory) the first source takes it over and holds the
    path before its first cycle; before a day has passed it is not asked."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator({APP_ONLY: None}, refusals)
    coordinator._note_refused(
        {APP_ONLY: _snapshot("startup_inventory")},
        {
            APP_ONLY: _snapshot("http_404", attempt=1),
            ANSWERED: _snapshot(None, available=True, attempt=1),
        },
    )
    assert set(refusals.kept) == {APP_ONLY}
    restarted = _refusing_coordinator({APP_ONLY: None}, refusals)
    assert restarted.hass.data == {}
    restarted._hold_refused()
    assert restarted._refused() == {APP_ONLY}
    assert restarted._negative_until == {APP_ONLY: 4600.0}
    assert restarted._requeried == {}
    # Several entries of the plant: their refusals add up.
    other = _Refusals()
    other.kept["/heatSources/emon/chConsumption"] = dt_util.utcnow()
    second = _refusing_coordinator({APP_ONLY: None}, other)
    second.hass = restarted.hass
    assert second._refused() == {APP_ONLY, "/heatSources/emon/chConsumption"}


def test_oa_ll_s21_refusals_without_any_answer_wait_for_a_cycle_with_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S21 (RV-OA-LL round 12): a first cycle in which every reading
    was refused (a disturbance: the rights of the key, an error of the Open
    Web API) notes no refusal and keeps none for a day; a later cycle with
    answers in which the path is refused again notes it."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator({APP_ONLY: None, ANSWERED: None}, refusals)
    first = {
        APP_ONLY: _snapshot("http_404", attempt=1),
        ANSWERED: _snapshot("http_403", attempt=1),
    }
    coordinator._note_refused(
        {
            APP_ONLY: _snapshot("startup_inventory"),
            ANSWERED: _snapshot("startup_inventory"),
        },
        first,
    )
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert coordinator._negative_until == {}
    # The next cycle: the reading answers, the path is refused again.
    coordinator._note_refused(
        first,
        {
            APP_ONLY: _snapshot("http_404", attempt=2),
            ANSWERED: _snapshot(None, available=True, attempt=2),
        },
    )
    assert coordinator._refused() == {APP_ONLY}
    assert set(refusals.kept) == {APP_ONLY}
    assert set(coordinator._doubtful) == set()


@pytest.mark.parametrize("stored", [True, False])
def test_oa_ll_s22_a_refused_path_is_asked_again_once_a_day(
    monkeypatch: pytest.MonkeyPatch, stored: bool
) -> None:
    """OA-LL-S22 (0f Nr. 33, RV-OA-LL round 12): a day after its refusal
    (the stored time alone counts) a refused path is asked once more: its
    pause ends and no hold sets it again until its answer. Refused again,
    it waits another day; an answer takes it out of the refusals. A path
    without a resource (``stored``: False, no entity) joins the resources
    for that reading and leaves them after a new refusal."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator({APP_ONLY: None}, refusals)
    if not stored:
        del coordinator.resources[APP_ONLY]
    coordinator._refused().add(APP_ONLY)
    refusals.kept[APP_ONLY] = dt_util.utcnow() - timedelta(hours=23)
    coordinator._negative_until[APP_ONLY] = 990.0
    coordinator._hold_refused()
    assert coordinator._requeried == {}
    assert coordinator._negative_until[APP_ONLY] == (4600.0 if stored else 990.0)
    day_ago = dt_util.utcnow() - timedelta(hours=24, seconds=1)
    refusals.kept[APP_ONLY] = day_ago
    coordinator._negative_until[APP_ONLY] = 99999.0  # another pause
    coordinator._hold_refused()
    assert coordinator._requeried == {APP_ONLY: 0}
    assert APP_ONLY not in coordinator._negative_until
    assert APP_ONLY in coordinator.resources
    # Not asked yet (the gate held its group back): still asked for.
    coordinator._note_refused({}, {})
    coordinator._hold_refused()
    assert coordinator._requeried == {APP_ONLY: 0}
    assert APP_ONLY not in coordinator._negative_until
    # Refused again: another day; held, no second question.
    coordinator._capability_metrics[APP_ONLY] = SimpleNamespace(
        attempts=1, last_result="not_found"
    )
    coordinator._note_refused({}, {})
    assert coordinator._requeried == {}
    assert coordinator._refused() == {APP_ONLY}
    assert refusals.kept[APP_ONLY] > day_ago
    assert (APP_ONLY in coordinator.resources) is stored
    coordinator._hold_refused()
    assert coordinator._requeried == {}
    assert (coordinator._negative_until.get(APP_ONLY) == 4600.0) is stored
    # A day later it answers: no longer refused.
    refusals.kept[APP_ONLY] = day_ago
    coordinator._hold_refused()
    assert coordinator._requeried == {APP_ONLY: 1}
    coordinator._capability_metrics[APP_ONLY] = SimpleNamespace(
        attempts=2, last_result="success"
    )
    coordinator._note_refused({}, {})
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert APP_ONLY in coordinator.resources


# RV-OA-LL round 13: in OL a paired reading the local access gives (the start
# reads skip it, the discovery leaves it as found by its stored description),
# a path the discovery found and another path.
PAIRED_PATH = "/heatSources/actualHeatDemand"
FOUND = "/heatSources/returnTemperature"
OTHER = "/system/sensors/temperatures/outdoor_t1"


def test_oa_ll_s25_a_path_found_by_its_stored_description_is_refused_by_its_first_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S25 (0f Nr. 31, 33; RV-OA-LL round 13): the discovery leaves a
    paired reading as found by its stored description (available, but no
    answer of the Open Web API). The first refusal of its own reading, in a
    cycle in which the Open Web API answered another reading, refuses it and
    keeps it with its time (before, it was refused only by the start reads
    of a later source, and nothing held over a new start until then). A path
    the Open Web API answered in this source (a find of the discovery, a
    reading) fails as a known reading."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator(
        {PAIRED_PATH: None, FOUND: None, ANSWERED: None}, refusals
    )
    # The cycle of the discovery: it found one path, the stored descriptions
    # stand for the others.
    coordinator._discovery_answered({FOUND: Resource(path=FOUND)})
    discovered = {
        path: _snapshot(
            None, available=True, attempt=1, source=SnapshotSource.DISCOVERY
        )
        for path in (PAIRED_PATH, FOUND, ANSWERED)
    }
    coordinator._note_refused(
        {path: _snapshot("startup_inventory") for path in discovered}, discovered
    )
    assert coordinator._refused() == set()
    assert coordinator._cloud_answered == {FOUND}
    # A later cycle: both refused, another reading answers.
    later = {
        PAIRED_PATH: _snapshot("http_404", attempt=2),
        FOUND: _snapshot("http_404", attempt=2),
        ANSWERED: _snapshot(None, available=True, attempt=2),
    }
    coordinator._note_refused(discovered, later)
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(refusals.kept) == {PAIRED_PATH}
    assert coordinator._negative_until == {PAIRED_PATH: 4600.0}
    # The reading that answered before fails as a known reading.
    third = {
        **later,
        ANSWERED: _snapshot("http_404", attempt=3),
        FOUND: _snapshot(None, available=True, attempt=3),
    }
    coordinator._note_refused(later, third)
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(refusals.kept) == {PAIRED_PATH}


def test_oa_ll_s26_a_refusal_needs_an_answer_of_the_open_web_api_in_its_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S26 (RV-OA-LL round 12 check 6, round 13): a cycle in which only
    stored descriptions stand and the local access gives a value has no
    answer of the Open Web API: a refusal in it is a possible disturbance and
    waits (an available snapshot is no answer). A find of the running
    discovery is an answer, for its own cycle only."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator(
        {PAIRED_PATH: None, OTHER: None, ANSWERED: None}, refusals
    )
    stored = {
        path: _snapshot(None, available=True, source=SnapshotSource.DISCOVERY)
        for path in (PAIRED_PATH, OTHER, ANSWERED)
    }
    quiet = {
        PAIRED_PATH: _snapshot("http_404", attempt=1),
        ANSWERED: _snapshot(
            None, available=True, attempt=1, source=SnapshotSource.DISCOVERY
        ),
        OTHER: _snapshot(None, available=True, attempt=1, source=SnapshotSource.LOCAL),
    }
    coordinator._note_refused(stored, quiet)
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert set(coordinator._doubtful) == {PAIRED_PATH}
    # The next cycle: the discovery found a path, the path is refused again.
    coordinator._discovery_answered({ANSWERED: Resource(path=ANSWERED)})
    found = {
        **quiet,
        PAIRED_PATH: _snapshot("http_404", attempt=2),
        ANSWERED: _snapshot(
            None, available=True, attempt=2, source=SnapshotSource.DISCOVERY
        ),
    }
    coordinator._note_refused(quiet, found)
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(refusals.kept) == {PAIRED_PATH}
    # A cycle after it without an answer: another refusal waits again.
    after = {**found, OTHER: _snapshot("http_404", attempt=3)}
    coordinator._note_refused(found, after)
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(coordinator._doubtful) == {OTHER}


async def test_oa_ll_s27_finds_of_a_failed_cycle_are_no_answer_of_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S27 (RV-OA-LL round 14, H-1): a cycle whose discovery found
    paths and then ended with an error leaves no answer behind: the next
    cycle without any answer of the Open Web API does not refuse a path it
    never answered (a possible disturbance: it waits, ``_doubtful``)."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    coordinator = _refusing_coordinator({PAIRED_PATH: None, FOUND: None}, refusals)
    coordinator._look_now = lambda: False
    coordinator._hold_unoffered = lambda: ()
    coordinator._follow_plan = lambda: None
    coordinator.data = {PAIRED_PATH: _snapshot(None, attempt=0)}
    cycles = iter(("fails", "refused"))

    async def cycle(self: Any) -> dict[str, Any]:
        if next(cycles) == "fails":
            self._discovery_answered({FOUND: Resource(path=FOUND)})
            raise UpdateFailed("the cycle ended early")
        return {PAIRED_PATH: _snapshot("http_404", attempt=1)}

    monkeypatch.setattr(OpenWebApiCoordinator.__mro__[1], "_async_update_data", cycle)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    await coordinator._async_update_data()
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert set(coordinator._doubtful) == {PAIRED_PATH}


def _refused_item(path: str) -> BatchItemResult:
    """The entry of a bulk answer refusing ``path`` (404)."""
    return BatchItemResult("gw", path, 404, error=ResourceNotFound(path, 404))


# The end of the validity of a value carried over (any time will do).
AT_END = datetime(2026, 12, 31, 12, 0)


def _refusing_discovery(
    coordinator: Any,
    found: Iterable[str],
    refused: Iterable[str],
    *,
    together: bool = False,
) -> list[set[str]]:
    """The discovery of ``coordinator`` finds ``found`` and gets a 404 for
    ``refused``, each in a query of its own or all in one query without any
    data (``together``); returns the read plans it builds."""
    planned: list[set[str]] = []
    coordinator._plan_after_discovery = lambda resources, _shape: planned.append(
        set(resources)
    )
    finds = {path: Resource(path=path) for path in found}

    async def run(fresh: bool = False) -> DiscoveryResult:
        coordinator._discovery_answered(finds)
        items = [_refused_item(path) for path in sorted(refused)]
        queries = [tuple(items)] if together else [(item,) for item in items]
        if finds:  # the finds come in a query of their own
            queries.append(
                tuple(
                    BatchItemResult("gw", path, 200, resource=resource)
                    for path, resource in finds.items()
                )
            )
        return DiscoveryResult("complete", found=dict(finds), leaf_answers=queries)

    coordinator._discovery = SimpleNamespace(async_run=run, open_paths=tuple)
    return planned


async def test_oa_ll_s28_the_discovery_refuses_a_path_it_never_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S28 (RV-OA-LL round 14, H-2; 0f Nr. 31, 33, P12): a path of the
    app's stored description the discovery got a refusal for is refused by
    it, under the rules of a refusal of its own reading: its description no
    longer stands for a find (it showed the app's old value as available
    until the first own reading, about 40 minutes in OL), nor does a value
    carried over from the app's view, and the refusal is kept in the
    inventory. Not refused: a path the Open Web API described
    itself or answered before in this source, one without a stored
    description, and every path of a run that found nothing (a
    disturbance: they wait)."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    owa = "/heatSources/actualSupplyTemperature"
    coordinator = _refusing_coordinator(
        {PAIRED_PATH: None, owa: ORIGIN_OPEN_WEB_API, ANSWERED: None, OTHER: None},
        refusals,
    )
    coordinator._cloud_answered.add(ANSWERED)
    carried = _snapshot(None, available=True)
    coordinator._carried = {PAIRED_PATH: carried, OTHER: carried}
    coordinator._carried_ends = {PAIRED_PATH: AT_END, OTHER: AT_END}
    planned = _refusing_discovery(
        coordinator, {FOUND}, {PAIRED_PATH, owa, ANSWERED, "/system/not/stored"}
    )
    discovered = await coordinator._discover_resources()
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(refusals.kept) == {PAIRED_PATH}
    assert set(discovered) == {owa, ANSWERED, OTHER, FOUND}
    assert planned == [{owa, ANSWERED, OTHER, FOUND}]
    # Nor is the app's value carried over shown for it (K-4, P12).
    assert coordinator._carried == {OTHER: carried}
    assert coordinator._carried_ends == {OTHER: AT_END}
    coordinator._hold_refused()
    assert coordinator._negative_until == {PAIRED_PATH: 4600.0}
    # A run that found nothing: a disturbance, the path waits.
    _refusing_discovery(coordinator, (), {OTHER})
    discovered = await coordinator._discover_resources()
    assert coordinator._refused() == {PAIRED_PATH}
    assert set(coordinator._doubtful) == {OTHER}
    assert OTHER in discovered


async def test_oa_ll_s29_the_entity_of_a_refused_path_shows_the_local_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S29 (0f Nr. 26, RV-OA-LL round 14): in the source that refused
    a paired reading the entity shows the current local reading while the
    path stays refused: the refused path is no resource of the source (the
    discovery leaves its stored description out), so the reading only the
    local access has fills the gap; the cloud's answer would come first only
    once it delivers the path again. Without a current local reading there is
    nothing to show."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(
        local_gap_fill,
        "cloud_form",
        lambda observation: (
            Resource(path=observation.path, value=observation.value, has_value=True),
            None,
        ),
    )
    coordinator = _refusing_coordinator({PAIRED_PATH: None, OTHER: None})
    _refusing_discovery(coordinator, {FOUND}, {PAIRED_PATH})
    coordinator.resources = await coordinator._discover_resources()
    assert PAIRED_PATH not in coordinator.resources
    observations: dict[str, Any] = {
        PAIRED_PATH: SimpleNamespace(
            path=PAIRED_PATH, value=["ch"], observed_at=dt_util.utcnow()
        )
    }
    coordinator.local_selection = SimpleNamespace(
        local_observations=lambda: observations,
        supplement_snapshots=dict,
        _cached=lambda _key, work: work(),
    )
    coordinator.inventory.templates = lambda _gateway: {}
    coordinator.counter_guard = None
    coordinator._gap_memo = {}
    coordinator._local_controls = {}
    coordinator._gaps_shown = set()
    coordinator.data = {FOUND: _snapshot(None, available=True, attempt=1)}
    shown = coordinator.display_snapshot(PAIRED_PATH)
    assert coordinator.refuses(PAIRED_PATH)
    assert shown is not None and shown.available
    assert shown.source is SnapshotSource.LOCAL
    assert shown.resource.value == ["ch"]
    observations.clear()
    assert coordinator.display_snapshot(PAIRED_PATH) is None


async def test_oa_ll_s31_a_wave_of_404_in_the_discovery_refuses_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S31 (RV-OA-LL round 15, W-1; X150): a query of the discovery
    in which at least three paths with a stored description answer 404 and
    none has data is a wave (after a power cut), judged like the request of
    a cycle: it refuses none of them, they wait (``_doubtful``), also when
    the run found other paths. A 404 next to an answer with data in the same
    query refuses as before."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    wave = ("/system/a", "/system/b", "/system/c", PAIRED_PATH)
    coordinator = _refusing_coordinator(dict.fromkeys((*wave, OTHER, FOUND)), refusals)
    _refusing_discovery(coordinator, {FOUND}, wave, together=True)
    discovered = await coordinator._discover_resources()
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert set(coordinator._doubtful) == set(wave)
    assert set(wave) <= set(discovered)
    # The same 404 next to data in its query: refused.
    coordinator._discovery_answered = lambda resources: None
    answered = (
        *(_refused_item(path) for path in wave[:3]),
        BatchItemResult("gw", FOUND, 200, resource=Resource(path=FOUND)),
    )

    async def run(fresh: bool = False) -> DiscoveryResult:
        return DiscoveryResult(
            "complete", found={FOUND: Resource(path=FOUND)}, leaf_answers=[answered]
        )

    coordinator._discovery = SimpleNamespace(async_run=run, open_paths=tuple)
    await coordinator._discover_resources()
    assert coordinator._refused() == set(wave[:3])


async def test_oa_ll_s33_a_wave_over_the_queries_of_a_run_refuses_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S33 (RV-OA-LL round 15, W-1; X150): the queries of the
    discovery mostly hold leaves the plant does not have, so after a power
    cut each query holds fewer than three described paths, all 404, and no
    leaf of the whole run has data (the run found only the folders of the
    recordings). Judged over the run like one request of a cycle it is a
    wave: nothing is refused, the described paths wait."""
    monkeypatch.setattr(_plant_clock, "monotonic", lambda: 1000.0)
    refusals = _Refusals()
    described = ("/system/a", "/system/b", PAIRED_PATH)
    coordinator = _refusing_coordinator(dict.fromkeys((*described, OTHER)), refusals)
    coordinator._plan_after_discovery = lambda _resources, _shape: None
    folder = "/recordings/heatSources"
    queries = [
        (_refused_item(path), _refused_item(f"/system/absent{index}"))
        for index, path in enumerate(described)
    ]

    async def run(fresh: bool = False) -> DiscoveryResult:
        return DiscoveryResult(
            "complete", found={folder: Resource(path=folder)}, leaf_answers=queries
        )

    coordinator._discovery = SimpleNamespace(async_run=run, open_paths=tuple)
    discovered = await coordinator._discover_resources()
    assert coordinator._refused() == set()
    assert refusals.kept == {}
    assert set(coordinator._doubtful) == set(described)
    assert set(described) <= set(discovered)


# ============================================================ TOR-Z2
MODE = "/heatingCircuits/hc1/operationMode"
SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
NOTIFICATIONS = "/notifications"
# The available tokens of a gateway header that put the gate in each level.
LEVEL_BUDGETS = {
    Level.NORMAL: 1000,
    Level.LOW: 220,
    Level.CRITICAL: 100,
    Level.EXHAUSTED: 0,
}
LEVELS = pytest.mark.parametrize("level", [Level.NORMAL, Level.LOW, Level.CRITICAL])


class _OwaPlantCoordinator(OpenWebApiCoordinator):
    """The coordinator of the Open Web API on the anonymized plant, built
    like the plant's own: its steps around the requests the gate classifies
    (INV-36), with only what they read of the binding."""

    _plan = O_PLAN

    def __init__(self, *args: Any) -> None:
        self._views = None
        self._view_read_only = False
        self._owa_source = SimpleNamespace(
            connection=SimpleNamespace(permission="unknown", gate=None)
        )
        self._answered_at = {}
        self._doubtful: dict[str, Any] = {}
        self._cloud_answered: set[str] = set()
        self._discovery = None
        BoschBuderusDataUpdateCoordinator.__init__(self, *args)
        runtime = SimpleNamespace(connection_phase=lambda _connection: None)
        self.source = SimpleNamespace(
            current=lambda: True,
            connection=SimpleNamespace(runtime=runtime, connection_id="owa"),
        )


@contextmanager
def classified_plant(
    hass: HomeAssistant, clock: Clock, level: Level, *, paused: bool = True
) -> Iterator[tuple[Any, Cloud, list[tuple[float, Purpose, tuple[str, ...]]]]]:
    """The gated plant (``owa_plant``) with the coordinator of the Open Web
    API in ``level``; ``paused``: the gate pauses the gateway for 300 s
    (a 429)."""
    with (
        patch(
            "tests.test_cloud_outages_plant.BoschBuderusDataUpdateCoordinator",
            _OwaPlantCoordinator,
        ),
        owa_plant(hass, clock, gated=True) as (coordinator, cloud, sent),
    ):
        gated = coordinator.client.get_resources_bulk.side_effect

        async def bulk(
            gateway: str, paths: Any, subset: Subset = Subset.ALL, **_options: Any
        ) -> Any:
            return await gated(gateway, paths, subset)

        coordinator.client.get_resources_bulk.side_effect = bulk
        known(cloud.gate, LEVEL_BUDGETS[level], "gateway-1")
        assert cloud.gate.level("gateway-1") is level
        if paused:
            cloud.gate.observe("gateway-1", {"retry-after": "5"}, 429)
            assert cloud.gate.paused_until("gateway-1") is not None
        yield coordinator, cloud, sent


@LEVELS
async def test_tor_z2_t1_a_held_back_setpoint_search_is_no_failure(
    hass: HomeAssistant, level: Level
) -> None:
    """TOR-Z2 Z2-T1 (INV-36, P93), TOR-Z3: the search for a setpoint after a
    change of the mode asks as a reading of the settings in every level; the
    gate holds it back in its pause: no failure of the reading, the next
    wait asks again and reads it once the pause is over."""
    clock = Clock()

    async def wait(seconds: float) -> None:
        clock.now += seconds

    with (
        classified_plant(hass, clock, level) as (coordinator, cloud, sent),
        patch.object(_plant_clock, "_recovery_wait", wait),
        patch.object(_plant_clock, "MANUAL_SETPOINT_RETRY_DELAYS", (3.0, 400.0)),
    ):
        assert coordinator.data[MODE].resource.value == "manual"
        del coordinator.data[SETPOINT]
        await coordinator._async_recover_manual_setpoint(MODE, SETPOINT)
        assert [(purpose, paths) for purpose, _subset, paths in cloud.subsets] == [
            (Purpose.POLL_SETTINGS, (SETPOINT,))
        ] * 2
        assert [paths for _time, _purpose, paths in sent] == [(SETPOINT,)]
        assert "request_failed" not in str(coordinator.capability_metrics(SETPOINT))
        assert coordinator.data[SETPOINT].available
        assert cloud.gate.unclassified == 0
        await coordinator.async_shutdown()


@LEVELS
async def test_tor_z2_t2_a_held_back_fault_probe_warns_not_and_reads_later(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, level: Level
) -> None:
    """TOR-Z2 Z2-T2 (INV-36, X55): the probe of the fault sources after the
    discovery and their later read ask as settings in every level; the gate
    holds the probe back in its pause: no warning, the sources wait, and the
    later read gets them once the pause is over. RV-OA-TOR-Z2 (3a): the
    purpose holds for the probe alone; another request of the discovery
    without a purpose of its own still counts as unclassified."""
    clock = Clock()
    caplog.set_level(logging.WARNING, logger=INTEGRATION)
    with classified_plant(hass, clock, level) as (coordinator, cloud, sent):
        found = {
            path: resource
            for path, resource in coordinator.resources.items()
            if path != NOTIFICATIONS
        }

        async def discover(**_options: Any) -> dict[str, Resource]:
            with suppress(RequestDeferred):
                await coordinator.client.get_resources_bulk("gateway-1", (MODE,))
            return dict(found)

        coordinator._discover_resources = discover
        await coordinator._async_discover_data()
        assert not [
            record
            for record in caplog.records
            if "fault-resource discovery failed" in record.getMessage()
        ]
        waiting = coordinator._fault_candidates_pending
        assert NOTIFICATIONS in waiting
        assert sent == []
        assert [purpose for purpose, _subset, _paths in cloud.subsets] == [
            Purpose.UNCLASSIFIED,
            Purpose.POLL_SETTINGS,
        ]
        cloud.subsets.clear()
        clock.now += 301.0
        await coordinator._async_read_fault_candidates(dict(coordinator.data))
        assert [(purpose, paths) for _time, purpose, paths in sent] == [
            (Purpose.POLL_SETTINGS, waiting)
        ]
        assert {purpose for purpose, _subset, _paths in cloud.subsets} == {
            Purpose.POLL_SETTINGS
        }
        assert NOTIFICATIONS in coordinator.resources
        assert cloud.gate.unclassified == 0
        await coordinator.async_shutdown()


async def _held_reads(coordinator: Any, cloud: Cloud, caplog: Any) -> None:
    """The setpoint search (3 s, 10 s, 20 s) and the probe of the fault
    sources after a discovery, both held back by the gate: no failure of the
    reading, no warning, the fault sources wait; the setpoint keeps its
    regular reading (RV-OA-TOR-Z2 3c: the search ends silently)."""
    del coordinator.data[SETPOINT]
    await coordinator._async_recover_manual_setpoint(MODE, SETPOINT)
    found = {
        path: resource
        for path, resource in coordinator.resources.items()
        if path != NOTIFICATIONS
    }

    async def discover(**_options: Any) -> dict[str, Resource]:
        return dict(found)

    coordinator._discover_resources = discover
    await coordinator._async_discover_data()
    assert [(purpose, paths) for purpose, _subset, paths in cloud.subsets][-4:] == [
        *[(Purpose.POLL_SETTINGS, (SETPOINT,))] * 3,
        (Purpose.POLL_SETTINGS, coordinator._fault_candidates_pending),
    ]
    assert NOTIFICATIONS in coordinator._fault_candidates_pending
    assert "request_failed" not in str(coordinator.capability_metrics(SETPOINT))
    assert not [
        record
        for record in caplog.records
        if "fault-resource discovery failed" in record.getMessage()
    ]
    assert any(SETPOINT in paths for paths in coordinator._paths_by_group.values())
    assert cloud.gate.unclassified == 0


async def test_tor_z2_t3_held_back_by_the_spacing_of_critical_is_no_failure(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """TOR-Z2 Z2-T3 (RV-OA-TOR-Z2 3b), TOR-Z3: in the level critical the
    settings are read at most hourly, the search for a setpoint with them; a
    search 3 s after a read of the fault sources belongs to its reading (the
    window of an unmarked reading), after the window the spacing of the
    level holds back the next searches and reads of the fault sources,
    without a failure or a warning."""
    clock = Clock()
    caplog.set_level(logging.WARNING, logger=INTEGRATION)

    async def wait(seconds: float) -> None:
        clock.now += seconds

    with (
        classified_plant(hass, clock, Level.CRITICAL, paused=False) as (
            coordinator,
            cloud,
            sent,
        ),
        patch.object(_plant_clock, "_recovery_wait", wait),
    ):
        coordinator.resources.pop(NOTIFICATIONS)
        coordinator._fault_candidates_pending = (NOTIFICATIONS,)
        await coordinator._async_read_fault_candidates(dict(coordinator.data))
        del coordinator.data[SETPOINT]
        await coordinator._async_recover_manual_setpoint(MODE, SETPOINT)
        assert [(purpose, paths) for _time, purpose, paths in sent] == [
            (Purpose.POLL_SETTINGS, (NOTIFICATIONS,)),
            (Purpose.POLL_SETTINGS, (SETPOINT,)),
        ]
        coordinator.resources.pop(NOTIFICATIONS)
        clock.now += READING_WINDOW_SECONDS
        await _held_reads(coordinator, cloud, caplog)
        assert len(sent) == 2
        await coordinator.async_shutdown()


# The spacing of the settings in critical (the table of the policy).
SETTINGS_SPACING = (
    open_web_api_policy(lambda _method, _path: True, ())
    .purposes[Purpose.POLL_SETTINGS][list(Level).index(Level.CRITICAL)]
    .every_seconds
)
# The probe of RV-Z3: the next cycle 10 s after the side reading.
CYCLE_AFTER_SIDE = 10.0


async def _side_reading(coordinator: Any, side: str) -> None:
    """A reading of the settings without the mark of a cycle: the search
    for a setpoint after a change of the mode, or the later read of the
    fault sources."""
    if side == "setpoint_search":
        del coordinator.data[SETPOINT]
        await coordinator._async_recover_manual_setpoint(MODE, SETPOINT)
    else:
        coordinator.resources.pop(NOTIFICATIONS)
        coordinator._fault_candidates_pending = (NOTIFICATIONS,)
        await coordinator._async_read_fault_candidates(dict(coordinator.data))


async def _cycle_settings(coordinator: Any, clock: Clock) -> bool:
    """A reading of the settings of a new cycle, marked by the read cycle of
    the coordinator as its own requests are; whether the gate let it
    through."""
    group = next(
        group
        for group, paths in coordinator._paths_by_group.items()
        if SETPOINT in paths
    )
    cycle = coordinator.read_cycle
    cycle.begin(now=clock.now)
    try:
        with cycle.request((group,), (SETPOINT,)):
            await coordinator.client.get_resources_bulk("gateway-1", (SETPOINT,))
    except RequestDeferred:
        return False
    return True


@LEVELS
@pytest.mark.parametrize("side", ["setpoint_search", "fault_sources"])
async def test_tor_z4_a_side_reading_takes_not_the_slot_of_the_cycle(
    hass: HomeAssistant, level: Level, side: str
) -> None:
    """TOR-Z4 (W-1 of RV-Z3, P4, P7, P8): the setpoint search and the
    later read of the fault sources are readings of the settings without the
    mark of the cycle. Sent when the slot is due (an hour after the settings
    of cycle 1), they take no slot: cycle 2, 10 s later, reads its settings
    in every level (before: held back up to an hour in critical, the
    settings up to two hours old). The book: test_request_gate.py."""
    clock = Clock()

    async def wait(seconds: float) -> None:
        clock.now += seconds

    with (
        classified_plant(hass, clock, level, paused=False) as (
            coordinator,
            cloud,
            sent,
        ),
        patch.object(_plant_clock, "_recovery_wait", wait),
        patch.object(_plant_clock, "MANUAL_SETPOINT_RETRY_DELAYS", (0.0,)),
    ):
        assert await _cycle_settings(coordinator, clock)
        clock.now += SETTINGS_SPACING
        before = len(sent)
        await _side_reading(coordinator, side)
        assert [(purpose, paths) for _at, purpose, paths in sent[before:]] == [
            (
                Purpose.POLL_SETTINGS,
                (SETPOINT,) if side == "setpoint_search" else (NOTIFICATIONS,),
            )
        ]
        clock.now += CYCLE_AFTER_SIDE
        assert await _cycle_settings(coordinator, clock)
        assert sent[-1][1:] == (Purpose.POLL_SETTINGS, (SETPOINT,))
        assert cloud.gate.unclassified == 0
        await coordinator.async_shutdown()


async def test_tor_z2_t4_held_back_by_the_level_exhausted_is_no_failure(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """TOR-Z2 Z2-T4 (RV-OA-TOR-Z2 3b): in the level exhausted no
    setting and no new check is read; the setpoint search, the probe of the
    fault sources and their later read are held back without a failure or a
    warning, the fault sources wait."""
    clock = Clock()
    caplog.set_level(logging.WARNING, logger=INTEGRATION)

    async def wait(seconds: float) -> None:
        clock.now += seconds

    with (
        classified_plant(hass, clock, Level.EXHAUSTED, paused=False) as (
            coordinator,
            cloud,
            sent,
        ),
        patch.object(_plant_clock, "_recovery_wait", wait),
    ):
        await _held_reads(coordinator, cloud, caplog)
        waiting = coordinator._fault_candidates_pending
        await coordinator._async_read_fault_candidates(dict(coordinator.data))
        assert coordinator._fault_candidates_pending == waiting
        assert cloud.subsets[-1][0] is Purpose.POLL_SETTINGS
        assert sent == []
        await coordinator.async_shutdown()


def _held_snapshot(path: str, value: Any, at: datetime, **fields: Any) -> Any:
    return ResourceSnapshot(
        resource=Resource(
            path=path, value=value, has_value=value is not None, **fields
        ),
        available=True,
        last_success=at,
        last_attempt=at,
    )


async def test_oa_ll_s34_a_path_in_doubt_holds_its_value_one_validity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-LL-S34 (0f Nr. 27, 31; X150, RV-OA-LL round 17 W-1): a path the
    discovery left in doubt (a wave) is no find, but like a value held in a
    wave it keeps the value it showed: the one carried over from the view
    before (K-4), else its stored description (also a list of values, the
    heat demand), for one validity from the beginning of the doubt. After
    that, and without a value to hold, it shows none until its own reading
    answers, like a start from the inventory. A path the Open Web API
    answered in this source is not held."""
    now = dt_util.utcnow()
    begun = now - timedelta(minutes=20)
    carried, stored, demand, empty, late, answered = (
        "/heatSources/systemPressure",
        "/dhwCircuits/dhw1/actualTemp",
        "/heatSources/actualHeatDemand",
        "/system/sensors/temperatures/outdoor_t1",
        "/heatSources/returnTemperature",
        "/heatSources/hs1/actualModulation",
    )
    paths = (carried, stored, demand, empty, late, answered)
    coordinator = _refusing_coordinator(dict.fromkeys(paths))
    validity = timedelta(minutes=30)
    coordinator._expired = lambda snapshot, at: at - snapshot.last_success > validity
    coordinator._deadlines_from_answers = lambda: None
    coordinator._carried = {carried: _held_snapshot(carried, 1.8, now)}
    coordinator._doubtful = dict.fromkeys(paths, begun)
    coordinator._doubtful[late] = now - timedelta(minutes=40)
    coordinator._cloud_answered = {answered}
    found = {
        carried: _held_snapshot(carried, 1.5, now),
        stored: _held_snapshot(stored, 48.0, now),
        demand: _held_snapshot(demand, None, now, values=("ch",), has_values=True),
        empty: _held_snapshot(empty, None, now),
        late: _held_snapshot(late, 30.0, now),
        answered: _held_snapshot(answered, 40.0, now),
    }

    async def discovered(self: Any, **_options: Any) -> dict[str, Any]:
        return dict(found)

    monkeypatch.setattr(
        ManagedPointTCoordinator, "_async_discover_data", discovered, raising=False
    )
    data = await coordinator._async_discover_data()
    for path, value in ((carried, 1.8), (stored, 48.0), (demand, None)):
        assert data[path].available, path
        assert data[path].resource.value == value, path
        assert data[path].last_success == begun, path
    assert data[demand].resource.values == ("ch",)
    for path in (empty, late):
        assert not data[path].available, path
        assert data[path].last_error_category == "startup_inventory", path
    assert data[answered] is found[answered]


def test_oa_ll_s35_the_next_source_takes_the_carried_values_on() -> None:
    """OA-LL-S35 (K-4, 0f Nr. 31; RV-OA-LL round 17 W-1): the source of a new
    read plan of the binding takes over the values its source before still
    carried over from the app's view, with their ends (the chain of K-4); a
    value the source before no longer showed is not taken. The new source
    keeps the doubt of the one before. Hint H: a change from the app's view
    begins without an old doubt (its old beginning would end the hold of a
    new wave at once)."""
    now = dt_util.utcnow()
    shown, ended, doubted = (
        "/heatSources/systemPressure",
        "/dhwCircuits/dhw1/actualTemp",
        "/heatSources/actualHeatDemand",
    )
    offered = SimpleNamespace(gateway=SimpleNamespace(offers=lambda _path: True))

    def source() -> Any:
        coordinator = _refusing_coordinator(dict.fromkeys((shown, ended, doubted)))
        coordinator.view_capabilities = offered
        coordinator._handing_over = True
        coordinator._carried = {}
        coordinator._carried_ends = {}
        return coordinator

    first = source()
    earlier = now - timedelta(minutes=5)
    first._carried = {
        shown: _held_snapshot(shown, 1.8, earlier),
        ended: _held_snapshot(ended, 48.0, earlier),
    }
    first._carried_ends = {
        shown: now + timedelta(minutes=10),
        ended: now - timedelta(minutes=1),
    }
    second = source()
    second.hass = first.hass
    second._doubtful = {doubted: earlier}
    second.carry_over(first)
    assert set(second._carried) == {shown}
    assert second._carried[shown] is first._carried[shown]
    assert second._carried_ends == {shown: first._carried_ends[shown]}
    assert second._doubtful == {doubted: earlier}
    # A change from the app's view.
    app = object.__new__(ManagedPointTCoordinator)
    app.gateway = SimpleNamespace(gateway_id="gw")
    app._handing_over = True
    app.data = {}
    app._carried = {}
    app._carried_ends = {}
    third = source()
    third._doubtful = {doubted: now - timedelta(hours=2)}
    third.carry_over(app)
    assert third._doubtful == {}
