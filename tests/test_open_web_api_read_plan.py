"""OA-5a: the read plan of the Open Web API and its computation (plan 3.9).

``apply_read_plan`` computes the intervals of a binding from q and the
number of paths per group, stretching the hourly containers, then the slow
readings, then the main ones in steps of five minutes until the own reads
stay within the share of the plan (O 0.6 q, OL 0.25 q). Every plant here is
synthetic (paths per group only).
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    EXTRA_GROUPS,
    MAIN_GROUPS,
    O_RESERVE,
    OL_RESERVE,
    OPEN_WEB_API_READ_PLANS,
    OPEN_WEB_API_RECORDINGS,
    SLOW_GROUPS,
    STRETCH_ORDER,
    ExplicitMode,
    PairedReads,
    PauseOwner,
    RecordingForm,
    apply_read_plan,
    daily_requests,
    open_web_api_read_plan,
    polling_target,
    recordings_per_day,
)

Q = 1000
STANDARD_O = open_web_api_read_plan("standard", local=False)
STANDARD_OL = open_web_api_read_plan("standard", local=True)


def plant(circuits: int, water: int, *, zones: int = 0) -> dict[PollGroup, int]:
    """Paths per group of a synthetic K40 plant (4 circuits + 1 hot water
    circuit: 51 main readings with the fault list, as in plan 3.9)."""
    return {
        PollGroup.FAST: 5 + 5 * circuits + 3 * water + 2 * zones,
        PollGroup.NOTIFICATIONS: 1,
        PollGroup.CONTROL: 3 + 4 * circuits + 3 * water + 2 * zones,
        PollGroup.ENERGY: 9,
        PollGroup.SLOW: 8 + 6 * circuits + 3 * water + zones,
        PollGroup.HOURLY: 2 + circuits + water,
        PollGroup.STATIC: 12,
    }


def _load(plan, counts) -> int:
    return daily_requests(plan.intervals, counts, plan.max_batch)


def _day(plan, counts) -> float:
    """The own requests of a day: the timed groups, the recordings of a day
    and the fixed reserve (plan 3.9, ADR 0007)."""
    return _load(plan, counts) + recordings_per_day(plan) + plan.quota_reserve * Q


def _shorter(plan, counts, groups) -> int:
    """The load with these groups read five minutes more often."""
    intervals = {
        group: interval - (timedelta(minutes=5) if group in groups else timedelta())
        for group, interval in plan.intervals.items()
    }
    return daily_requests(intervals, counts, plan.max_batch)


def test_oa_u16_the_plans_of_the_open_web_api_follow_the_table() -> None:
    """OA-U-16: main readings 15 min (cloud-friendly 30), slow and containers
    60 min (120), settings in OL 30 min (60), the fault list with the main
    readings, 10 paths per request, the gate owns the pauses, probes after 2
    and 5 minutes instead of follow-up reads, the hold is the validity of the
    main readings minus one wake-up; the levels of the gate are only the
    safety net: a reference plant needs no stretching."""
    for (profile, local), plan in OPEN_WEB_API_READ_PLANS.items():
        main = timedelta(minutes=15 if profile == "standard" else 30)
        assert plan.intervals[PollGroup.FAST] == main
        assert plan.intervals[PollGroup.NOTIFICATIONS] == main
        assert plan.intervals[PollGroup.CONTROL] == main * (2 if local else 1)
        for group in (*SLOW_GROUPS, *EXTRA_GROUPS):
            assert plan.intervals[group] == main * 4
        assert plan.active_fault_interval == main
        assert plan.max_batch == 10
        assert plan.recovery.pause_owner is PauseOwner.GATE
        assert plan.recovery.probe_delays == (
            timedelta(minutes=2),
            timedelta(minutes=5),
        )
        assert not plan.follow_up_reads
        assert plan.paired_reads is PairedReads.SKIP_WHILE_LOCAL
        assert plan.start_from_inventory
        assert plan.explicit_mode is ExplicitMode.REPLACE_NEXT_CYCLE
        assert plan.quota_share == (0.25 if local else 0.6)
        assert plan.hold_max == main * 3 - plan.wake_interval
        assert plan.outage_error_after == plan.hold_max
        assert plan.outage_min_failures == 2
        # Each failed main read in the hold and its probes count as a cycle.
        assert plan.hold_cycles >= 3 * (1 + len(plan.recovery.probe_delays))
        assert (plan.circuit_open, plan.gateway_timeout_pause) == (main, main)
        # Spans up to yesterday once a day (OA-5b), never the app's form.
        assert plan.recordings is OPEN_WEB_API_RECORDINGS
        assert plan.recordings.form is RecordingForm.SPAN
        # The settings follow a change of the faults only in OL (K1).
        assert plan.event_spacing == (timedelta(minutes=10) if local else None)
        assert plan.quota_reserve == (OL_RESERVE if local else O_RESERVE)
        assert plan.recovery.unavailable_probe == "/system/basicInfo"
        assert open_web_api_read_plan(profile, local=local) is plan
    assert open_web_api_read_plan(None, local=False) is STANDARD_O
    assert APP_READ_PLAN.recordings.form is RecordingForm.INTERVAL
    assert APP_READ_PLAN.quota_share is None and APP_READ_PLAN.event_spacing is None
    assert APP_READ_PLAN.recovery.unavailable_probe is None
    reference = plant(1, 1)
    assert apply_read_plan(STANDARD_O, reference, Q) is STANDARD_O
    assert _day(STANDARD_O, reference) <= 0.6 * Q
    # The planning values for the timed groups (q = 1000): O with the
    # reserve the budget runs measured (OA-5a-N4), OL as in plan 3.9.
    assert polling_target(STANDARD_O, Q) == pytest.approx(525)
    assert polling_target(STANDARD_OL, Q) == pytest.approx(175)


@pytest.mark.parametrize("circuits", [1, 2, 3, 4])
@pytest.mark.parametrize("water", [0, 1, 2])
@pytest.mark.parametrize("zones", [0, 2])
def test_oa_u35_every_plant_stays_within_its_share(
    circuits: int, water: int, zones: int
) -> None:
    """OA-U-35: 1-4 heating circuits x 0-2 hot water circuits (with zones)
    stay at or below 0.6 q with the recordings of a day and the reserve; the
    classes are stretched in their order (containers -> slow -> main) and
    the earlier ones shortened again while the target holds: no stretched
    class could be read five minutes more often within the target, the main
    readings only once the others are at their longest; q halved builds a
    plan with main readings at least as far apart and no more requests (an
    earlier class may come back shorter once the main readings are
    stretched, step 2 of ADR 0007)."""
    counts = plant(circuits, water, zones=zones)
    plan = apply_read_plan(STANDARD_O, counts, Q)
    target = polling_target(STANDARD_O, Q)
    assert _load(plan, counts) <= target
    assert _day(plan, counts) <= 0.6 * Q
    order = ((EXTRA_GROUPS, 4), (SLOW_GROUPS, 4), (MAIN_GROUPS, 4))
    assert order == STRETCH_ORDER
    for groups, _factor in order:
        if any(plan.intervals[group] > STANDARD_O.intervals[group] for group in groups):
            assert _shorter(plan, counts, groups) > target, (groups, plan.intervals)
    if plan.intervals[PollGroup.FAST] > STANDARD_O.intervals[PollGroup.FAST]:
        longest = {
            group: STANDARD_O.intervals[group] * (1 if group in MAIN_GROUPS else 4)
            for group in STANDARD_O.intervals
        }
        assert daily_requests(longest, counts, plan.max_batch) > target
    for group in MAIN_GROUPS:
        assert (plan.intervals[group] - STANDARD_O.intervals[group]) % timedelta(
            minutes=5
        ) == timedelta(0)
    assert plan.hold_max == plan.intervals[PollGroup.FAST] * 3 - plan.wake_interval
    assert plan.active_fault_interval == plan.intervals[PollGroup.NOTIFICATIONS]
    halved = apply_read_plan(STANDARD_O, counts, Q // 2)
    assert halved.intervals[PollGroup.FAST] >= plan.intervals[PollGroup.FAST]
    assert _load(halved, counts) <= _load(plan, counts)
    if _load(plan, counts) > 0.6 * Q / 2:
        assert halved.intervals != plan.intervals


# OA-LL (follow-up round, plant at the limit, q = 1000): the requests of a
# day the plan does not count (the discovery day, the read-backs of writes,
# the window with the start), measured with the reserve 0.045: at most 562
# in 24 h for a plan of 524.
MEASURED_EXTRAS = 562 - 524


@pytest.mark.parametrize("circuits", [1, 2, 3, 4])
@pytest.mark.parametrize("water", [0, 1, 2])
@pytest.mark.parametrize("zones", [0, 2])
def test_oa_5a_n4_s05_the_reserve_of_o_holds_what_the_budget_runs_measured(
    circuits: int, water: int, zones: int
) -> None:
    """OA-5a-N4-S05 (K3 of RV-OA-5a-N3 round 2, the long runs): the reserve
    of O is at least the extras the budget runs measured beyond the plan, so
    for every plant of the table the planned day, the recordings and those
    extras stay at or below 0.6 q (with the reserve 0.005 a plant at the
    target reached 654)."""
    assert O_RESERVE * Q >= MEASURED_EXTRAS
    counts = plant(circuits, water, zones=zones)
    plan = apply_read_plan(STANDARD_O, counts, Q)
    assert _load(plan, counts) + recordings_per_day(plan) + MEASURED_EXTRAS <= 0.6 * Q


def test_oa_u35_the_largest_plant_reads_its_main_readings_every_20_minutes() -> None:
    """OA-U-35 (plan 3.9, table "Erwarteter Verbrauch"; RV-OA-5a K6): 4
    circuits + hot water with 51 main readings is above the target at 15
    minutes and runs at 20; the slow readings and the containers are
    shortened back below their longest once the main readings were
    stretched."""
    counts = plant(4, 1)
    assert counts[PollGroup.FAST] + counts[PollGroup.CONTROL] + 1 == 51
    assert _load(STANDARD_O, counts) > polling_target(STANDARD_O, Q)
    plan = apply_read_plan(STANDARD_O, counts, Q)
    assert plan.intervals[PollGroup.FAST] == timedelta(minutes=20)
    assert _day(plan, counts) <= 0.6 * Q
    assert all(
        plan.intervals[group] < STANDARD_O.intervals[group] * 4
        for group in (*SLOW_GROUPS, *EXTRA_GROUPS)
    )


@pytest.mark.parametrize("circuits", [1, 2, 3, 4])
@pytest.mark.parametrize("water", [0, 1, 2])
def test_oa_p01_p03_a_day_in_o_stays_at_or_below_six_tenths_of_q(
    circuits: int, water: int
) -> None:
    """OA-P-01/OA-P-03 (planning part): a day of the computed plan of a K40
    or K30 plant up to 4 circuits + 2 hot water circuits needs at most
    0.6 q (the K30 plant has the same groups, Vermutung until S3b); the
    gate's own 24-h limit (0.8 q) is never reached by the plan alone."""
    counts = plant(circuits, water)
    for profile in ("standard", "cloud_friendly"):
        plan = apply_read_plan(open_web_api_read_plan(profile, local=False), counts, Q)
        assert _day(plan, counts) <= 0.6 * Q


@pytest.mark.parametrize("circuits", [1, 2])
def test_oa_p02_a_day_in_ol_stays_at_or_below_a_quarter_of_q(circuits: int) -> None:
    """OA-P-02 (planning part): a day of the OL plan needs at most 0.25 q with
    the recordings and the reserve, also when every path counts (the
    source leaves the paired readings out, tests/test_open_web_api_source)."""
    counts = plant(circuits, 1)
    plan = apply_read_plan(STANDARD_OL, counts, Q)
    assert _day(plan, counts) <= 0.25 * Q


def test_oa_5a_s01_a_plan_without_a_quota_share_runs_as_written() -> None:
    """OA-5a-S01: the app plan runs as written without a quota and refuses
    one; a quota share outside the quota and a zero quota are refused."""
    assert apply_read_plan(APP_READ_PLAN, plant(1, 1), None) is APP_READ_PLAN
    with pytest.raises(NotImplementedError):
        apply_read_plan(APP_READ_PLAN, plant(1, 1), Q)
    with pytest.raises(ValueError, match="positive"):
        apply_read_plan(STANDARD_O, plant(1, 1), 0)
    from dataclasses import replace

    with pytest.raises(ValueError, match="within the quota"):
        replace(STANDARD_O, quota_share=1.5)
    with pytest.raises(ValueError, match="within the quota share"):
        replace(STANDARD_O, quota_reserve=0.6)
    with pytest.raises(ValueError, match="longer than zero"):
        replace(STANDARD_O, event_spacing=timedelta(0))
    assert daily_requests(STANDARD_O.intervals, {PollGroup.FAST: 0}, 10) == 0
