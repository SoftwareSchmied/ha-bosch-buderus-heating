"""P84: the search for missing parts in long random series (simulated time).

The schedule of DiscoveryRecovery is driven minute by minute for three days
the way the coordinator drives it, with random answers: found, nothing,
refused, no answer, rate limit, outages of the gateway and parts that age out
of the inventory. Invariants: a missing part known before waits at most an
hour (an hourly search without an answer the whole hour), the diagnostics never show a negative or (with such a part) a longer
wait, a part known before never ends unless found or aged out, and parts
never read keep to the seven steps per series. Every value is synthetic.
"""

from __future__ import annotations

import random

from hypothesis import given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.discovery_inventory import (
    HOURLY_RECOVERY_SECONDS,
    RECOVERY_SCHEDULE,
    DiscoveryRecovery,
)

MINUTE = 60
KNOWN = ("/system/sensors/temperatures/outdoor_t1", "/heatSources/actualModulation")
NEVER = ("/late/one", "/programs")


def _run(seed: int, minutes: int = 72 * 60) -> None:
    rng = random.Random(seed)
    # Outages of the gateway: none, rare or frequent.
    restart_rate = rng.choice((0.0, 0.0002, 0.004))
    known = tuple(path for path in KNOWN if rng.random() < 0.8)
    never = tuple(path for path in NEVER if rng.random() < 0.6)
    if not known and not never:
        known = KNOWN[:1]
    recovery = DiscoveryRecovery()
    recovery.plan(
        {path: "http_404" for path in (*known, *never)},
        10,
        0.0,
        late=never[:1],
        known=known,
    )
    gone: set[str] = set()  # found or aged out: allowed to leave
    never_steps = 0
    expired: set[str] = set()
    for minute in range(1, minutes + 1):
        now = float(minute * MINUTE)
        roll = rng.random()
        if roll < restart_rate:
            # The gateway answers again after an outage.
            if recovery.restart(now):
                never_steps = 0
        elif roll > 0.999 and recovery.known:
            # A part known before was not seen for 30 days.
            path = rng.choice(sorted(recovery.known))
            expired.add(path)
        if recovery.known and recovery.due(now):
            # As the coordinator: before each due search.
            aged = [path for path in recovery.missing if path in expired]
            recovery.expire(aged)
            gone.update(aged)
        if recovery.due(now):
            roots = recovery.roots(now)
            outcome = rng.choices(
                ("found", "nothing", "refused", "unanswered", "limited"),
                (0.05, 0.6, 0.1, 0.15, 0.1),
            )[0]
            if outcome == "unanswered":
                hourly = recovery.state == "hourly"
                recovery.postpone(now)
                if hourly:
                    # No new series of short retries in the hourly search.
                    assert recovery.due(now + HOURLY_RECOVERY_SECONDS - 1) is False
                    assert recovery.due(now + HOURLY_RECOVERY_SECONDS)
            elif outcome == "limited":
                recovery.postpone()
            else:
                if any(path in roots for path in never):
                    never_steps += 1
                found = (
                    [path for path in roots if rng.random() < 0.5]
                    if outcome == "found"
                    else []
                )
                gone.update(found)
                if found:
                    result = "success"
                elif outcome == "nothing":
                    result = "nothing_found"
                else:
                    result = "http_403"
                recovery.finish(found, now, result=result)
        report = recovery.diagnostics(now)
        wait = report["next_attempt_in_seconds"]
        state = report["state"]
        assert wait is None or wait >= 0
        if state in ("pending", "hourly"):
            assert recovery.missing and wait is not None, (seed, minute, report)
        else:
            assert wait is None, (seed, minute, report)
        known_missing = [path for path in recovery.missing if path in recovery.known]
        assert report["known_missing"] == len(known_missing)
        if state == "hourly":
            # Only parts known before go on every hour.
            assert len(known_missing) == len(recovery.missing), (seed, minute)
        if known_missing and state in ("pending", "hourly"):
            assert wait is not None and wait <= HOURLY_RECOVERY_SECONDS, (
                seed,
                minute,
                report,
            )
        # A part known before ends only when found or aged out.
        for path in known:
            if path not in gone and path not in expired:
                assert path in recovery.missing, (seed, minute, path, report)
        # Parts never read keep to the steps of one series.
        assert never_steps <= len(RECOVERY_SCHEDULE), (seed, minute, never_steps)
        assert set(recovery.since) == set(recovery.missing)


@settings(max_examples=40, deadline=None, derandomize=True, database=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_random_three_day_series_keep_the_rules(seed: int) -> None:
    _run(seed)
