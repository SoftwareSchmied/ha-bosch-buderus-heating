"""Test infrastructure of the Open Web API work (OA-T0, plan 8.1).

The test clock, the test rule TL-20 (AR-12) with the multi-day level, the
mutation scaffold, the marker channels, the inventory of texts that treat
the cloud access as the app account and the open_web_api fixture.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval

from tests.helpers import (
    background,
    cloud_access_texts,
    fake_clock,
    hang_guard,
    mutation,
    privacy_markers,
    runtime_rule,
)
from tests.helpers.fake_clock import LoopBridge, SteadyClock
from tests.helpers.open_web_api_server import DEFAULT_KEY

MARK = "PRIVACYMARK-7"


# --------------------------------------------------------------------- clock
def test_the_steady_clock_runs_timers_and_jumps_only_the_wall_clock() -> None:
    """OA-T0-S14: advance moves both times and runs due timers in order; a
    cancelled timer does not run; jump moves only the wall clock (also back)
    and is recorded; steady time never goes back."""
    clock = SteadyClock()
    ran: list[tuple[str, float]] = []
    clock.call_later(5, lambda: ran.append(("b", clock.monotonic())))
    clock.call_later(2, lambda: ran.append(("a", clock.monotonic())))
    clock.call_later(3, lambda: ran.append(("x", 0))).cancel()
    clock.advance(10)
    assert ran == [("a", 1002.0), ("b", 1005.0)]
    assert clock.now() == datetime(2026, 12, 25, 1, 0, 10, tzinfo=UTC)
    clock.jump(-3600)
    assert clock.monotonic() == 1010.0 and clock.jumps == [-3600]
    assert clock.now() == datetime(2026, 12, 25, 0, 0, 10, tzinfo=UTC)
    clock.set_wall(datetime(2027, 1, 1, tzinfo=UTC))
    assert clock.now().year == 2027 and clock.monotonic() == 1010.0
    with pytest.raises(ValueError):
        clock.advance(-1)
    with pytest.raises(ValueError):
        SteadyClock(datetime(2026, 1, 1))


async def test_the_clock_sleeps_without_real_waiting() -> None:
    """OA-T0-S14: an hour of clock sleep takes no real time."""
    clock = SteadyClock()
    started = time.monotonic()
    await clock.sleep(3600)
    assert clock.monotonic() == 4600.0
    assert time.monotonic() - started < 0.1


async def test_the_loop_bridge_moves_home_assistant_timers(hass: HomeAssistant) -> None:
    """OA-T0-S15: a Home Assistant interval timer of 60 s runs once per step
    of the bridge, and the steps add up across calls. The recorder is a
    callback: it runs inside the timer, not as a task the bridge may not
    have awaited yet under load (RV-OA-T1c W6)."""
    clock = SteadyClock()
    calls: list[datetime] = []
    unsub = async_track_time_interval(
        hass, callback(lambda now: calls.append(now)), timedelta(seconds=60)
    )
    # The bridge counts from its creation: after the timer was set.
    bridge = LoopBridge(hass, clock)
    await bridge.advance(180, step=60)
    await bridge.advance(120, step=60)
    unsub()
    assert len(calls) == 5
    assert clock.monotonic() == 1300.0 and bridge.elapsed == 300.0


async def _start_request(simulator: Any) -> asyncio.Task[int]:
    """A request to the simulator in a task of its own (as a source loop of
    the integration: not awaited by async_block_till_done), with a timeout
    timer of 30 s on the loop; returns once the exchange is in flight."""
    session = simulator.counted_session(aiohttp.ClientSession())

    async def get() -> int:
        try:
            async with session.request(
                "GET",
                simulator.gateway_url() + "/system/basicInfo",
                headers={"x-api-key": DEFAULT_KEY},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                await response.read()
                return response.status
        finally:
            await session.close()

    task = asyncio.create_task(get())
    while simulator.in_flight == 0:  # noqa: ASYNC110
        await asyncio.sleep(0)
    return task


async def test_the_bridge_lets_a_request_in_flight_finish_before_a_step(
    hass: HomeAssistant, open_web_api, steady_clock
) -> None:
    """OA-T0-S30 (FIX-TH): a request to the simulator that is in flight when
    the bridge steps 60 s gets its answer: the step waits until the exchange
    ended, so its timeout timer (30 s) is gone before Home Assistant's
    time-changed helper runs every due loop timer. Before, the step fired
    the timer of the running request (RequestTimeout of the gateway list in
    the mode harness with the source switched on)."""
    bridge = LoopBridge(hass, steady_clock, busy=(open_web_api.busy,))
    task = await _start_request(open_web_api)
    await bridge.advance(60)
    assert open_web_api.in_flight == 0 and bridge.elapsed == 60.0
    outcome = await asyncio.gather(task, return_exceptions=True)
    assert outcome == [200], outcome


async def test_the_bridge_still_times_out_a_request_the_simulator_holds(
    hass: HomeAssistant, open_web_api, steady_clock
) -> None:
    """OA-T0-S31 (FIX-TH): a request the simulator holds on purpose (hang) is
    not waited for; the step of 60 s fires its timeout timer of 30 s as
    before, so no time check gets weaker."""
    bridge = LoopBridge(hass, steady_clock, busy=(open_web_api.busy,))
    open_web_api.hang = True
    task = await _start_request(open_web_api)
    while open_web_api.held == 0:  # noqa: ASYNC110
        await asyncio.sleep(0)
    await bridge.advance(60)
    with pytest.raises(TimeoutError):
        await task
    assert open_web_api.in_flight == 0 and bridge.elapsed == 60.0
    open_web_api.release()


async def test_the_bridge_fails_on_a_request_that_never_ends(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S32 (FIX-TH): a request still in flight after the real-time
    limit fails the step by name instead of timing out on the next step;
    without busy checks the bridge steps as before."""
    monkeypatch.setattr(fake_clock, "QUIET_TIMEOUT", 0.02)
    bridge = LoopBridge(hass, SteadyClock(), busy=(lambda: True,))
    with pytest.raises(AssertionError, match="still in flight"):
        await bridge.advance(60)
    assert bridge.elapsed == 0.0
    plain = LoopBridge(hass, SteadyClock())
    await plain.advance(60)
    assert plain.elapsed == 60.0


async def test_until_waits_for_background_work_block_till_done_misses(
    hass: HomeAssistant, freezer: Any
) -> None:
    """OA-T0-S37 (FIX-TH R2-W4): async_block_till_done does not wait for a
    background task (as the connection loops and sources of an entry run);
    until lets the loop run until the work is done, also with a frozen
    clock, and fails by name after its real-time limit."""
    done: list[int] = []

    async def work() -> None:
        for _ in range(50):
            await asyncio.sleep(0)
        done.append(1)

    hass.async_create_background_task(work(), "fix_th_background_work")
    await hass.async_block_till_done()
    assert done == []  # what the tests of a source cannot rely on
    await background.until(hass, lambda: done, "the background work")
    assert done == [1]
    with pytest.raises(AssertionError, match=r"never: not within 0\.02 s"):
        await background.until(hass, lambda: False, "never", seconds=0.02)


async def test_the_limit_of_a_wait_follows_the_load_of_the_machine(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S38 (FIX-TH Laststabilität): the limit of a wait for real work
    (until, the bridge, the closes of the harness) counts the CPU time the
    loop's thread got, at least as many real seconds: a loaded machine,
    where the loop runs 1 s of 20, does not end the wait early; a wait that
    never ends still fails, at the latest after REAL_CAP real seconds however
    little the process ran, never before its seconds of real time."""
    clock = {"wall": 0.0, "cpu": 0.0}
    monkeypatch.setitem(background._REAL, "monotonic", lambda: clock["wall"])
    monkeypatch.setitem(background._REAL, "thread_time", lambda: clock["cpu"])
    patience = background.Patience(10.0)
    clock.update(wall=30.0, cpu=2.0)
    assert not patience.spent()
    clock["cpu"] = 10.0
    assert patience.spent()
    assert "cap" not in patience.describe()
    patience = background.Patience(10.0)
    clock.update(wall=30.0 + 9.9, cpu=40.0)  # CPU alone: not before 10 s
    assert not patience.spent()
    clock["wall"] = 100.0
    patience = background.Patience(10.0)
    clock["wall"] = 100.0 + background.REAL_CAP - 0.5
    assert not patience.spent()
    clock["wall"] = 100.0 + background.REAL_CAP
    assert patience.spent()

    # until: work that needs 40 real seconds of a loaded machine is waited
    # for; work that never ends fails at the cap.
    def tick() -> None:
        clock["wall"] += 1.0
        clock["cpu"] += 0.05

    turns: list[int] = []
    await background.until(
        hass, lambda: tick() or turns.append(1) or len(turns) > 40, "slow work"
    )
    started = clock["wall"]
    with pytest.raises(AssertionError, match="never: not within 10 s") as error:
        await background.until(hass, lambda: tick(), "never")
    assert clock["wall"] - started <= background.REAL_CAP + 1.0
    # The failure says that the cap ended the wait (RV-FIX-TH K5).
    assert "cap of 60 s real time reached" in str(error.value)


async def test_a_held_call_runs_only_once_the_test_waits_for_it(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S46 (FIX-TH, RV-FIX-TH round 6 W1): hold_until_waited holds
    every call of a coroutine function until the condition of until releases
    it with released: a check right after the start sees nothing done, the
    wait sees it done, without a real sleep; with hold=False nothing is held
    and the function stays as it is."""
    ran: list[int] = []

    async def load(value: int) -> int:
        ran.append(value)
        return value

    owner = SimpleNamespace(load=load)
    held = background.hold_until_waited(monkeypatch, owner, "load", hold=True)
    assert owner.load is not load
    task = hass.async_create_background_task(owner.load(7), "fix_th_held_call")
    for _ in range(20):
        await asyncio.sleep(0)
    await hass.async_block_till_done()
    assert ran == [] and not task.done()  # what a check without a wait sees
    await background.until(
        hass,
        lambda: background.released(held) and task.done(),
        "the held call",
        seconds=2.0,
    )
    assert ran == [7] and task.result() == 7
    free = SimpleNamespace(load=load)
    event = background.hold_until_waited(monkeypatch, free, "load", hold=False)
    assert event.is_set() and free.load is load


# --------------------------------------------------------------- TL-20 rule
async def test_a_test_with_a_catalog_id_cannot_wait_in_real_time() -> None:
    """AR-12: inside a test with a catalog ID, asyncio.sleep over 0.1 s fails;
    a short wait passes."""
    await asyncio.sleep(0.01)
    with pytest.raises(runtime_rule.RealWaitError):
        await asyncio.sleep(0.2)


def test_a_test_with_a_catalog_id_cannot_sleep_in_real_time() -> None:
    """AR-12: time.sleep over 0.1 s fails as well."""
    time.sleep(0.01)
    with pytest.raises(runtime_rule.RealWaitError):
        time.sleep(0.5)


def test_the_runtime_rule_finds_ids_and_fails_slow_tests() -> None:
    """AR-12: catalog IDs come from the docstring; a passed call over 20 s
    becomes a failure, a slow test without an ID stays as it is."""

    def with_id() -> None:
        """OA-M-05 and AR-12, OA-T0-S03."""

    def without_id() -> None:
        """No catalog reference."""

    item = SimpleNamespace(function=with_id)
    assert runtime_rule.catalog_ids(item) == ("OA-M-05", "AR-12", "OA-T0-S03")
    assert runtime_rule.catalog_ids(SimpleNamespace(function=without_id)) == ()
    report = SimpleNamespace(
        when="call", passed=True, duration=20.5, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(item, report)
    assert report.outcome == "failed" and "TL-20" in report.longrepr
    fast = SimpleNamespace(
        when="call", passed=True, duration=19.9, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(item, fast)
    assert fast.outcome == "passed"
    slow = SimpleNamespace(
        when="call", passed=True, duration=99, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(SimpleNamespace(function=without_id), slow)
    assert slow.outcome == "passed"


def test_the_runtime_rule_leaves_out_the_wait_for_a_free_cpu(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """OA-T0-S40 (AR-12, FIX-TH Laststabilität): TL-20 leaves out the time
    the test's thread waited for a free CPU (a loaded machine), never more
    than the call took; a test that took over 20 s of its own still fails.
    The wait is the second field of the run queue statistics of the thread
    (the first is its CPU time), where the system has them (Linux); the
    hook stores the difference over the call."""

    def with_id() -> None:
        """AR-12."""

    loaded = SimpleNamespace(function=with_id, **{runtime_rule.CPU_WAIT: 8.0})
    report = SimpleNamespace(
        when="call", passed=True, duration=26.0, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(loaded, report)
    assert report.outcome == "passed"
    slow = SimpleNamespace(function=with_id, **{runtime_rule.CPU_WAIT: 5.0})
    report = SimpleNamespace(
        when="call", passed=True, duration=26.0, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(slow, report)
    assert report.outcome == "failed"
    assert "26.0 s wall time (5.0 s of it waiting for a free CPU)" in report.longrepr
    # Never more than the call took is left out.
    over = SimpleNamespace(function=with_id, **{runtime_rule.CPU_WAIT: 60.0})
    report = SimpleNamespace(
        when="call", passed=True, duration=50.0, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(over, report)
    assert report.outcome == "passed"
    # Field 2 of the statistics is the wait, field 1 the CPU time (RV-FIX-TH
    # W1); a file the system does not have, or cannot be read, tells nothing.
    stats = tmp_path / "schedstat"
    stats.write_text("5000000000 2000000000 7\n", encoding="ascii")
    with monkeypatch.context() as patched:
        patched.setattr(runtime_rule, "SCHEDSTAT", stats)
        assert runtime_rule.cpu_wait() == 2.0
        for broken in ("", "5000000000\n", "5000000000 waiting 7\n"):
            stats.write_text(broken, encoding="ascii")
            try:
                found = runtime_rule.cpu_wait()
            except (ValueError, IndexError) as error:  # it never raises
                pytest.fail(f"cpu_wait raised on {broken!r}: {error!r}")
            assert found is None, broken
        patched.setattr(runtime_rule, "SCHEDSTAT", tmp_path / "missing")
        assert runtime_rule.cpu_wait() is None
    # The hook stores and writes the wait over the call: from 1.0 to 3.5 s.
    times = tmp_path / "times.tsv"
    monkeypatch.setenv("BBH_TEST_TIMES", str(times))
    for readings, stored, field in (
        ([1.0, 3.5], 2.5, "2.500"),
        ([None, 3.5], None, ""),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(runtime_rule, "cpu_wait", iter(readings).__next__)
            measured = SimpleNamespace(function=with_id, nodeid="t")
            hook = runtime_rule.call(measured)  # type: ignore[arg-type]
            next(hook)
            with pytest.raises(StopIteration):
                next(hook)
        assert getattr(measured, runtime_rule.CPU_WAIT, None) == stored
        last = times.read_text(encoding="utf-8").splitlines()[-1]
        assert last.split("\t")[4] == field
    # The hook of the call measures the wait of the test's thread.
    monkeypatch.delenv("BBH_TEST_TIMES", raising=False)
    item = SimpleNamespace(function=lambda: None)
    hook = runtime_rule.call(item)  # type: ignore[arg-type]
    next(hook)
    with pytest.raises(StopIteration):
        next(hook)
    if runtime_rule.SCHEDSTAT.exists():
        assert runtime_rule.cpu_wait() is not None
        assert getattr(item, runtime_rule.CPU_WAIT, -1.0) >= 0.0
    else:
        assert runtime_rule.cpu_wait() is None
        assert not hasattr(item, runtime_rule.CPU_WAIT)


def test_self_test_ids_of_every_package_count_like_catalog_ids() -> None:
    """OA-T1c-S19 (RV-W3 K3): the self-test IDs of every package (OA-1b-S10,
    OA-2b-S07, OA-T1c-S03) are found like catalog IDs, so their tests keep
    the 20 s limit; a reference without a number is none."""

    def self_tests() -> None:
        """OA-1b-S10, OA-2b-S07 and OA-T1c-S03; OA-RES-11; not OA-T1c-S."""

    item = SimpleNamespace(function=self_tests)
    assert runtime_rule.catalog_ids(item) == (
        "OA-1b-S10",
        "OA-2b-S07",
        "OA-T1c-S03",
        "OA-RES-11",
    )

    def only_a_self_test() -> None:
        """OA-T1c-S01."""

    report = SimpleNamespace(
        when="call", passed=True, duration=20.5, outcome="passed", longrepr=None
    )
    runtime_rule.makereport(SimpleNamespace(function=only_a_self_test), report)
    assert report.outcome == "failed" and "TL-20" in report.longrepr


# The forms of the IDs of the test catalog (TESTKATALOG.md, section 1), one
# example each (KAT-W5), and names that only look alike.
_CATALOG_FORMS = (
    "OA-U-01",
    "OA-UX-14",
    "OA-RES-01",
    "OA-D-01",
    "OA-F-25",
    "OA-I-27",
    "OA-M-08",
    "OA-P-03",
    "OA-T-14",
    "OA-T0-S01",
    "OA-1-S01",
    "OA-2a-S08",
    "OA-1b-S10",
    "OA-T1b-S31",
    "OA-T1c-S03",
    "OA-4b-S10b",
    "OA-5a-N2-S01",
    "OA-5a-FIX",
    "R8-S01",
    "I194-01",
    "AR-12",
    "CH-03",
    "MOD-02",
    "GateBudget",
    "FIX-GB",
)
_NO_CATALOG_IDS = ("M-OA-RES-3", "RV-OA-5a-S1", "OA-5a", "FIX-TH", "R2-W4", "OA-T1c-S")
# What a test file names like a self-test ID: OA-...-S<n>, R<n>-...-S<n>,
# I<nnn>-<n>.
_SELF_TEST_SHAPE = re.compile(
    r"(?<![\w-])(?:(?:OA|R\d+[a-z]?)(?:-[A-Za-z0-9]+)*-S\d+[a-z]?|I\d{3}-\d+)(?![\w-])"
)


def _unrecognized(text: str) -> set[str]:
    """What the text names like a self-test ID and the rule does not find."""
    named = set(_SELF_TEST_SHAPE.findall(text))
    return named - set(runtime_rule.ID_PATTERN.findall(text)) if named else set()


# Every name of the families of catalog IDs (OA-..., R<n>-..., I<nnn>-...,
# AR-..., CH-..., MOD-...) a docstring of a test carries is a test ID the
# rule finds or the name of a package, a step or a review finding (OA-5a,
# OA-5a-N2, OA-T0, OA-R9, OA-RES, OA-UX1, OA-ON, OA-DOC, R2-W4, R3-K1):
# a new form of a catalog ID fails here (RV-FIX-TH round 6 K16).
_ID_FAMILY = re.compile(
    r"(?<![\w-])(?:OA|R\d+[a-z]?|I\d{3}|AR|CH|MOD)-[\w-]*\w(?![\w-])"
)
_NOT_A_TEST_ID = re.compile(
    r"OA-(?:\d+[a-z]?(?:-N\d+)?|T\d+[a-z]?|R\d+|RES[a-z]?|UX\d|ON|GUIDE|DOC)"
    r"|R\d+[a-z]?-[KW]\d+"
)


def _unknown_names(doc: str) -> set[str]:
    """The names of a docstring from the families of catalog IDs that are
    neither a test ID the rule finds nor a name of a package or finding."""
    left = set(_ID_FAMILY.findall(doc)) - set(runtime_rule.ID_PATTERN.findall(doc))
    return {name for name in left if not _NOT_A_TEST_ID.fullmatch(name)}


def _test_docstrings(text: str) -> list[tuple[str, str]]:
    """The docstrings of the tests of a file, with their names (none without
    a name from the families of catalog IDs)."""
    if not _ID_FAMILY.search(text):
        return []
    tree = ast.parse(text)
    return [
        (node.name, ast.get_docstring(node) or "")
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name.startswith("test")
    ]


def test_every_form_of_a_catalog_id_keeps_the_rule() -> None:
    """OA-T0-S45 (FIX-TH, KAT-W5): the runtime rule (TL-20, AR-12) finds
    every form of a catalog ID and no name that only looks alike; every
    self-test ID a file of the tests names (in a docstring or elsewhere) is
    one it finds (OA-5a-N2-S01, I194-01, R8-S01 and OA-4b-S10b were missed,
    their tests kept no limit); every name from the families of catalog IDs
    in a test docstring is one it finds or a name of a package or finding
    (RV-FIX-TH round 6 K16)."""
    for form in _CATALOG_FORMS:
        assert runtime_rule.ID_PATTERN.findall(f"({form}, ...)") == [form], form
    for name in _NO_CATALOG_IDS:
        assert runtime_rule.ID_PATTERN.findall(f"({name}, ...)") == [], name
    # A form the rule does not know (written in two parts: not in this file).
    unknown = "R8-X1" + "-S01"
    assert _unrecognized(f"({unknown}, OA-5a-N2-S01)") == {unknown}
    # Every name from the families of catalog IDs in a test docstring
    # (RV-FIX-TH round 6 K16); a new form is reported (in two parts: not in
    # a docstring of this file).
    new_form = "OA-Q9" + "-01"
    names = f"{new_form}, OA-5a, OA-5a-N2, OA-T1c, R2-W4, OA-I-27, OA-P-01/OA-P-03"
    assert _unknown_names(names) == {new_form}
    sample = f'async def test_x():\n    """{new_form}: new."""\n'
    found = [(test, _unknown_names(doc)) for test, doc in _test_docstrings(sample)]
    assert found == [("test_x", {new_form})]
    missed, unknown_names = {}, {}
    for path in sorted(Path(__file__).parent.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if left := _unrecognized(text):
            missed[path.name] = sorted(left)
        for test, doc in _test_docstrings(text):
            if found := _unknown_names(doc):
                unknown_names[f"{path.name}::{test}"] = sorted(found)
    assert missed == {}
    assert unknown_names == {}


def test_multiday_simulations_are_exempt_from_the_wall_limit() -> None:
    """AR-12: a multi-day simulation (marker multiday) with a catalog ID may
    take over 20 s; the same test without the marker fails."""

    def simulation() -> None:
        """OA-T0-S27."""

    marked = SimpleNamespace(
        function=simulation,
        get_closest_marker=lambda name: object() if name == "multiday" else None,
    )
    plain = SimpleNamespace(function=simulation, get_closest_marker=lambda name: None)
    for item, outcome in ((marked, "passed"), (plain, "failed")):
        report = SimpleNamespace(
            when="call", passed=True, duration=25.0, outcome="passed", longrepr=None
        )
        runtime_rule.makereport(item, report)
        assert report.outcome == outcome


def test_the_old_code_process_is_exempt_from_the_wall_limit(pytestconfig) -> None:
    """AR-12: a test that runs the released code in a process of its own
    (marker old_code_process) may take over 20 s; the same test without the
    marker, or with another marker, fails."""

    def downgrade() -> None:
        """OA-M-06."""

    def marked_with(wanted: str) -> SimpleNamespace:
        return SimpleNamespace(
            function=downgrade,
            get_closest_marker=lambda name: object() if name == wanted else None,
        )

    for item, outcome in (
        (marked_with("old_code_process"), "passed"),
        (marked_with("chaos"), "failed"),
        (SimpleNamespace(function=downgrade), "failed"),
    ):
        report = SimpleNamespace(
            when="call", passed=True, duration=25.0, outcome="passed", longrepr=None
        )
        runtime_rule.makereport(item, report)
        assert report.outcome == outcome
    assert any(
        line.startswith("old_code_process:") for line in pytestconfig.getini("markers")
    )


def test_a_failed_test_is_recorded_in_the_times_file(tmp_path, monkeypatch) -> None:
    """AR-12: the times file also gets a line for a test that fails."""

    def failing() -> None:
        """AR-12."""

    times = tmp_path / "times.tsv"
    monkeypatch.setenv("BBH_TEST_TIMES", str(times))
    item = SimpleNamespace(function=failing, nodeid="t.py::failing")
    hook = runtime_rule.call(item)
    next(hook)
    with pytest.raises(AssertionError, match="boom"):
        hook.throw(AssertionError("boom"))
    assert times.read_text(encoding="utf-8").startswith("t.py::failing\t")


def test_multiday_runs_need_the_option(pytestconfig, monkeypatch) -> None:
    """AR-12: the multi-day level runs only on request (--multiday or
    BBH_MULTIDAY=1); the times file adds up the rule's tests."""
    monkeypatch.delenv("BBH_MULTIDAY", raising=False)
    assert runtime_rule.multiday_enabled(pytestconfig) is bool(
        pytestconfig.getoption("--multiday")
    )
    monkeypatch.setenv("BBH_MULTIDAY", "1")
    assert runtime_rule.multiday_enabled(pytestconfig)
    assert any(line.startswith("multiday:") for line in pytestconfig.getini("markers"))


def test_the_times_file_is_summed(tmp_path: Path) -> None:
    """AR-12: summarize() adds up wall and CPU time of the tests with an ID."""
    times = tmp_path / "times.tsv"
    times.write_text(
        "a\t1.5\t1.0\tAR-12\nb\t30\t30\t\nc\t2.5\t0.5\tOA-M-05\n", encoding="utf-8"
    )
    assert runtime_rule.summarize(times) == {
        "tests": 2,
        "wall": 4.0,
        "cpu": 1.5,
        "slowest": 2.5,
    }
    assert runtime_rule.summarize(times, only_ids=False)["tests"] == 3


# ----------------------------------------------------------- mutation tool
def _project(root: Path, *, git: bool = False) -> None:
    (root / "pkg").mkdir(parents=True)
    # The test plugins of this environment need these (as in pyproject.toml).
    (root / "pytest.ini").write_text(
        "[pytest]\nasyncio_mode = auto\n"
        "asyncio_default_fixture_loop_scope = function\n",
        encoding="utf-8",
    )
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "calc.py").write_text(
        "def double(x):\n    return x * 2\n\n\ndef half(x):\n    return x / 2\n",
        encoding="utf-8",
    )
    (root / "test_calc.py").write_text(
        "from pkg.calc import double, half\n\n\n"
        "def test_double():\n    assert double(2) == 4\n\n\n"
        "def test_half_runs():\n    half(2)\n",
        encoding="utf-8",
    )
    if git:
        (root / ".git").mkdir()


def _mutant(**changes: object) -> mutation.Mutant:
    base = {
        "id": "M-T1",
        "package": "OA-T0",
        "file": "pkg/calc.py",
        "search": "return x * 2",
        "replace": "return x * 3",
        "killers": ("test_calc.py::test_double",),
    }
    return mutation.Mutant(**{**base, **changes})


def test_the_mutation_tool_counts_only_assertion_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S16: a mutant that fails an assertion is killed; one that the
    killers do not notice survives; one that crashes the import is invalid,
    and so is one whose killer fails with another exception (a TypeError);
    the file is restored byte for byte after each mutant. The pytest
    processes of the killers load no plugin of this environment on their
    own (the small project needs only pytest-asyncio, for its settings):
    three cold starts with Home Assistant's plugins took over 20 s on a
    loaded machine (TL-20, FIX-TH Laststabilität). The tool itself runs as
    in a real run of mutants."""
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p pytest_asyncio.plugin")
    _project(tmp_path)
    original = (tmp_path / "pkg" / "calc.py").read_bytes()
    outcomes = mutation.run(
        tmp_path,
        [
            _mutant(),
            _mutant(
                id="M-T2",
                search="return x / 2",
                replace="return x / 3",
                killers=("test_calc.py::test_half_runs",),
            ),
            _mutant(id="M-T3", search="def double(x):", replace="def double(x) oops:"),
            _mutant(id="M-T4", replace="return x * None"),
        ],
    )
    assert [(o.mutant, o.result) for o in outcomes] == [
        ("M-T1", "killed"),
        ("M-T2", "survived"),
        ("M-T3", "invalid"),
        ("M-T4", "invalid"),
    ]
    assert (tmp_path / "pkg" / "calc.py").read_bytes() == original


def test_the_mutation_tool_stops_loudly(tmp_path: Path) -> None:
    """OA-T0-S16: a missing or doubled search text and a target with .git
    stop the run before anything is changed."""
    _project(tmp_path)
    with pytest.raises(mutation.MutationError, match="found 0 times"):
        mutation.apply(tmp_path, _mutant(search="return x * 4"))
    with pytest.raises(mutation.MutationError, match="found 2 times"):
        mutation.apply(tmp_path, _mutant(search="return x"))
    git = tmp_path / "clone"
    _project(git, git=True)
    with pytest.raises(mutation.MutationError, match=r"has \.git"):
        mutation.run(git, [_mutant()])


def test_the_mutation_tool_counts_a_hang_as_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-T0-S43 (FIX-TH, RV-FIX-TH W2): a killer that hangs past its
    time-out and is ended by the backstop (no report, the line of the
    backstop in the output) counts as killed, as the time-out of the signal
    (a pytest failure) does; killers still running at the deadline of the
    tool are invalid instead of stopping the whole run. Only the line of the
    backstop itself counts (RV-FIX-TH K11): at the start of a line of
    stderr, and only when the report is missing; the same words printed by
    a killer elsewhere, or a run with its report, are judged as before."""
    assert mutation.BACKSTOP_BANNER == hang_guard.BANNER
    _project(tmp_path)
    line = f"{hang_guard.BANNER} test_calc.py::test_double still runs 30 s"

    def ended(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            command, 1, stdout=b"+++ Timeout +++\n", stderr=f"\n{line}\n".encode()
        )

    monkeypatch.setattr(mutation.subprocess, "run", ended)
    outcome = mutation.run_killers(tmp_path, _mutant())
    assert (outcome.result, outcome.failures) == ("killed", [line])

    def printed(stdout: str, stderr: str, *, report: bool) -> Any:
        def run(command: list[str], **_kwargs: Any) -> subprocess.CompletedProcess:
            if report:
                (junit,) = (part for part in command if part.startswith("--junitxml="))
                Path(junit.split("=", 1)[1]).write_text(
                    '<testsuites><testsuite><testcase classname="test_calc"'
                    ' name="test_double"/></testsuite></testsuites>',
                    encoding="utf-8",
                )
            return subprocess.CompletedProcess(
                command, 0 if report else 1, stdout.encode(), stderr.encode()
            )

        return run

    for stdout, stderr, report, result in (
        (f"{line}\n", "", False, "invalid"),
        ("", f"E   {line}\n", False, "invalid"),
        ("", f"{line}\n", True, "survived"),
    ):
        monkeypatch.setattr(
            mutation.subprocess, "run", printed(stdout, stderr, report=report)
        )
        outcome = mutation.run_killers(tmp_path, _mutant())
        assert outcome.result == result, (stdout, stderr, report, outcome)

    def over(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(mutation.subprocess, "run", over)
    try:
        outcome = mutation.run_killers(tmp_path, _mutant(), timeout=5)
    except subprocess.TimeoutExpired as error:  # it never stops the run
        pytest.fail(f"the deadline stopped the run: {error!r}")
    assert (outcome.result, outcome.detail) == (
        "invalid",
        "the killers still ran after 5 s",
    )


_HANGS = """
import signal
import time


def test_a_lost_failure():
    # As a loop that keeps running takes the failure of the time-out: the
    # signal does nothing here.
    signal.signal(signal.SIGALRM, signal.SIG_IGN)
    while True:
        time.sleep(0.01)
"""

_SLEEPS = """
import pathlib
import re
import signal
import threading
import time


def test_sleeps():
    time.sleep(60)


def test_after():
    left = [t.name for t in threading.enumerate() if "::test_sleeps" in t.name]
    assert not left, left
    # The backstop of this test blocks SIGALRM (its bit in SigBlk).
    mine = [t for t in threading.enumerate() if t.name.endswith("::test_after")]
    task = pathlib.Path(f"/proc/self/task/{mine[0].native_id}/status")
    blocked = re.search(r"SigBlk:\\s*([0-9a-f]+)", task.read_text()).group(1)
    assert int(blocked, 16) >> (signal.SIGALRM - 1) & 1, blocked
"""


def _pytest_alone(
    path: Path, backstop: float, cap: float
) -> subprocess.CompletedProcess[str]:
    """pytest on one file with only pytest-timeout (1 s) and the backstop
    (``backstop`` s); never longer than ``cap`` s."""
    env = {
        **os.environ,
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONPATH": str(Path(__file__).parents[1]),
        hang_guard.BACKSTOP_ENV: f"{backstop:g}",
    }
    env.pop("PYTEST_ADDOPTS", None)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    command += ["-p", "pytest_timeout", "-p", "tests.helpers.hang_guard"]
    command += ["-o", "timeout=1", path.name]
    try:
        done = subprocess.run(
            command,
            cwd=path.parent,
            env=env,
            capture_output=True,
            text=True,
            timeout=cap,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        pytest.fail(f"{path.name} still ran after {cap:g} s: {error.output!r}")
    return done


@pytest.mark.skipif(
    not hasattr(signal, "SIGALRM") or not Path("/proc/self/task").is_dir(),
    reason="no SIGALRM or no /proc (the test reads the threads from /proc)",
)
def test_a_hang_the_signal_does_not_end_still_ends(tmp_path: Path) -> None:
    """OA-T0-S42 (FIX-TH, RV-FIX-TH W2): pytest-timeout (method signal)
    raises its failure in the main thread; a loop that keeps running takes
    it and the test hangs on. The backstop ends such a test after its
    time-out: the line naming the test, the stacks of the threads, a failed
    run. A sleeping hang still ends by the signal with a normal failure, the
    run goes on and the backstop of the ended test is stopped.

    Load (RV-OA-7-N K-N4): the thread of the backstop blocks SIGALRM, so the
    signal of the time-out always goes to a thread that ends the test; the
    sleeping hang runs with the backstop of the suite."""
    hangs = tmp_path / "test_hangs.py"
    hangs.write_text(_HANGS, encoding="utf-8")
    # The backstop of 1 s ends it about 2 s after the start of the process
    # (under load 4 s), the one of the suite only after 31 s; TL-20 gives the
    # whole test 20 s.
    done = _pytest_alone(hangs, 1, cap=15)
    assert done.returncode == 1, done.stdout + done.stderr
    assert (
        f"{hang_guard.BANNER} test_hangs.py::test_a_lost_failure still runs 1 s"
        " after its time-out of 1 s"
    ) in done.stderr, done.stdout + done.stderr
    assert "in test_a_lost_failure" in done.stdout, done.stdout
    sleeps = tmp_path / "test_sleeps.py"
    sleeps.write_text(_SLEEPS, encoding="utf-8")
    # The backstop of the suite, not 1 s: between the signal and the stop of
    # the backstop the process must run, and a process without CPU for a
    # second around the time-out (a loaded machine) would be ended by a
    # backstop of 1 s first (margin, K-N4). A backstop that is not stopped is
    # still found: test_after sees its thread.
    done = _pytest_alone(sleeps, hang_guard.BACKSTOP_SECONDS, cap=60)
    assert "Failed: Timeout" in done.stdout, done.stdout + done.stderr
    assert "1 failed, 1 passed" in done.stdout, done.stdout + done.stderr
    assert hang_guard.BANNER not in done.stdout + done.stderr, done.stderr


def test_the_refactor_mutant_data_is_valid() -> None:
    """OA-T0-S16: the scaffold of the 13 refactor mutants: every planned ID
    belongs to an R package; written mutants load without error, each carries
    a planned ID (or one with a "-<n>" suffix) or is an extra check of its
    own package ("M-<package>-<n>", for packages the catalogue gives no
    mutant, also "M-<package>-<n>-<n>"), and belongs to an R package, a
    package of the Open Web API ("OA-<name>"), whose feature mutants of the
    catalogue are named M-<nn> (also with "-<n>"), a fix package of the
    build ("FIX-<name>", FIX-TH) or a package of an issue ("I<nnn>", I201)."""
    data = json.loads((mutation.DATA_DIR / "refactor.json").read_text(encoding="utf-8"))
    assert sorted(data["planned"]) == sorted(
        [
            "M-R1a",
            "M-R1c",
            "M-R2",
            "M-R2b",
            "M-R3",
            "M-R3b",
            "M-R5",
            "M-R5b",
            "M-R6",
            "M-R7",
            "M-R8",
            "M-R8b",
            "M-R9",
        ]
    )
    assert all(package.startswith("R") for package in data["planned"].values())
    written = mutation.load()
    # From W3 the OA packages add their feature mutants of the catalogue
    # (M-01 … M-98, also with "-<n>") in files of their own.
    strays = [
        (m.id, m.package)
        for m in written
        if (
            mutation.planned_id(m.id, data["planned"]) is None
            and not re.fullmatch(rf"M-{re.escape(m.package)}-\d+(-\d+)?", m.id)
            and not (
                m.package.startswith("OA-") and re.fullmatch(r"M-\d{2}(-\d+)?", m.id)
            )
        )
        or not (
            re.fullmatch(r"R\d+[a-z]?|OA-[A-Z0-9]+[a-z]?|FIX-[A-Z]+", m.package)
            or re.fullmatch(r"I\d{3}", m.package)
        )
    ]
    assert not strays


def _search_counts(root: Path, mutants: list[mutation.Mutant]) -> dict[str, int]:
    """How often the search text of each mutant is in its file."""
    texts: dict[str, str] = {}
    found = {}
    for mutant in mutants:
        if mutant.file not in texts:
            # As the tool reads it (apply): bytes, no newline translation.
            texts[mutant.file] = (root / mutant.file).read_bytes().decode("utf-8")
        found[mutant.id] = texts[mutant.file].count(mutant.search)
    return found


def test_every_written_mutant_finds_its_text_exactly_once(tmp_path: Path) -> None:
    """OA-T0-S44 (FIX-TH): the search text of every mutant in
    tests/mutants/*.json is in its file exactly once, as a run of the tool
    needs; a change to a file that a mutant targets updates the mutant with
    it (M-OA-T1c-15 was lost when the harness wait changed). A text that is
    missing or there twice is found; the file is read as the tool reads it
    (bytes, a CRLF line stays CRLF; RV-FIX-TH K13)."""
    found = _search_counts(Path(__file__).parents[1], mutation.load())
    assert found, "no mutant data"
    assert {key: n for key, n in found.items() if n != 1} == {}
    _project(tmp_path)
    assert _search_counts(
        tmp_path,
        [
            _mutant(id="M-T1"),
            _mutant(id="M-T2", search="return x * 4"),
            _mutant(id="M-T3", search="return x"),
        ],
    ) == {"M-T1": 1, "M-T2": 0, "M-T3": 2}
    (tmp_path / "pkg" / "crlf.py").write_bytes(
        b"def double(x):\r\n    return x * 2\r\n"
    )
    crlf = _mutant(id="M-T4", file="pkg/crlf.py", search="x * 2\n")
    assert _search_counts(tmp_path, [crlf]) == {"M-T4": 0}
    with pytest.raises(mutation.MutationError, match="found 0 times"):
        mutation.apply(tmp_path, crlf)


def test_the_mutant_data_may_name_the_package_once(tmp_path: Path) -> None:
    """OA-T0-S16: both spellings of the data format load: the package per row
    or once for the file, the explanation as note or description; a row
    without any package stops loudly."""
    row = {
        "id": "M-R9-1",
        "file": "x.py",
        "search": "a",
        "replace": "",
        "killers": ["t.py"],
    }
    per_file = tmp_path / "file.json"
    per_file.write_text(
        json.dumps({"package": "R9", "mutants": [{**row, "description": "d"}]}),
        encoding="utf-8",
    )
    per_row = tmp_path / "row.json"
    per_row.write_text(
        json.dumps({"mutants": [{**row, "id": "M-R8", "package": "R8", "note": "n"}]}),
        encoding="utf-8",
    )
    loaded = mutation.load([per_file, per_row])
    assert [(m.id, m.package, m.note) for m in loaded] == [
        ("M-R9-1", "R9", "d"),
        ("M-R8", "R8", "n"),
    ]
    assert mutation.planned_id("M-R9-1", ["M-R9"]) == "M-R9"
    assert mutation.planned_id("M-R9b", ["M-R9"]) is None
    bare = tmp_path / "bare.json"
    bare.write_text(json.dumps({"mutants": [row]}), encoding="utf-8")
    with pytest.raises(mutation.MutationError, match="package"):
        mutation.load([bare])


# ----------------------------------------------------------- marker channels
async def test_each_open_web_api_channel_finds_a_marker(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-T0-S17: the log (aiohttp and exception texts included), repairs,
    flow placeholders, exception chains, the stored request gate, the cloud
    pause rows and the gate diagnostics each report a marker."""
    privacy_markers.capture_all_logs(caplog)
    logging.getLogger("aiohttp.client").debug("request to %s", "/path?" + MARK)
    try:
        raise RuntimeError("outer") from ValueError(MARK)
    except RuntimeError as error:
        logging.getLogger("custom_components.x").debug("failed", exc_info=True)
        chained = error
    ir.async_create_issue(
        hass,
        privacy_markers.DOMAIN,
        "owa_test",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="x",
        translation_placeholders={"key": MARK},
    )
    storage = {
        privacy_markers.REQUEST_GATE_STORE + ".entry": {
            "version": 1,
            "data": {"k": MARK},
        },
        privacy_markers.CLOUD_PAUSES_STORE: {
            "version": 1,
            "data": {"pauses": [{"id": MARK}]},
        },
    }
    channels = privacy_markers.open_web_api_channels(
        hass=hass,
        storage=storage,
        caplog=caplog,
        flows=[{"description_placeholders": {"why": MARK}}],
        errors=[chained],
        diagnostics={"entry": {"request_gate": {"last": MARK}}},
    )
    for name, text in channels.items():
        with pytest.raises(pytest.fail.Exception, match=name):
            privacy_markers.assert_no_markers({name: text}, MARK)
    clean = privacy_markers.open_web_api_channels(flows=[{"errors": {"base": "x"}}])
    privacy_markers.assert_no_markers(clean, MARK)


# ------------------------------------------------- cloud access = app account
def test_the_list_of_cloud_access_texts_is_current() -> None:
    """OA-T0-S18: every sentence that treats the cloud access as the app
    account is in tests/fixtures/open_web_api/cloud_access_texts.json and
    every listed one still exists (update with --write after a decision)."""
    found = cloud_access_texts.scan()
    listed = cloud_access_texts.stored()
    key = lambda row: json.dumps(row, sort_keys=True)  # noqa: E731
    new = sorted({key(r) for r in found} - {key(r) for r in listed})
    gone = sorted({key(r) for r in listed} - {key(r) for r in found})
    assert not new, f"new texts treat the cloud access as the app account: {new[:3]}"
    assert not gone, f"listed texts changed or left (run --write): {gone[:3]}"
    assert len(listed) > 50


@pytest.mark.parametrize(
    ("sentence", "listed"),
    [
        ("A second parallel cloud sign-in is not supported yet.", True),
        ("Die Cloud-Anmeldung ist nicht mehr gültig.", True),
        ("The cloud account was removed.", True),
        ("Das Cloud-Konto fehlt.", True),
        ("Sign in again to restore the cloud access.", True),
        ("Die Cloud-Verbindung braucht die App.", True),
        ("The cloud access reads the gateway.", False),
        ("Die Cloud-Verbindung ist unterbrochen.", False),
    ],
)
def test_an_account_variant_of_the_cloud_term_is_enough(
    sentence: str, listed: bool
) -> None:
    """OA-T0-S18: a cloud term that is itself the account ("cloud sign-in",
    "Cloud-Konto") lists the sentence; a neutral term ("cloud access",
    "Cloud-Verbindung") only with an account word elsewhere."""
    assert bool(cloud_access_texts.flagged(sentence)) is listed


# ---------------------------------------------------------- the fixture
async def test_the_open_web_api_fixture_serves_and_checks(
    open_web_api, steady_clock
) -> None:
    """OA-T0-S19: the fixture runs the simulator on the injected clock; after
    the test it checks the contract, the key and the positive list."""
    assert open_web_api.clock is steady_clock
    async with (
        aiohttp.ClientSession() as session,
        session.get(
            open_web_api.gateway_url() + "/system/basicInfo",
            headers={"x-api-key": DEFAULT_KEY},
        ) as response,
    ):
        assert response.status == 200
    steady_clock.advance(86.4)
    assert open_web_api.default_state()[0] == 1000
