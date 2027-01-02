"""Test rule TL-20 (plan 8.1, catalog AR-12) and the multi-day test level.

A test whose docstring names a catalog ID of the Open Web API work (OA-...,
a self-test ID of a package such as OA-T0-S.., OA-1b-S.., OA-4b-S10b,
OA-5a-N2-S.., R8-S.. or I194-.., AR-.., CH-.., MOD-..) keeps to the rule:

- at most 20 s wall time for its call (checked in the report: a slower
  test fails with its time). The time the test's thread waited for a free
  CPU (a loaded machine running several large test runs at once; on Linux
  from /proc/thread-self/schedstat) is no time of the test and is left out;
  a sleep, a wait for I/O or another process counts in full (FIX-TH
  Laststabilität). On an overbooked machine part of that wait can come
  from the test's own executor threads or child processes taking the CPUs
  (RV-FIX-TH K8); they are few, so the share is small. The multi-day
  simulations are their own level and are exempt from this limit (see
  makereport), and so are the tests that run the released code in its
  own process (marker "old_code_process") and the long model runs
  (marker "chaos" and a model ID MOD-.. while BBH_HYPOTHESIS_PROFILE is
  "chaos"; in the profile "ci" of every suite they keep the limit, and so
  does any other chaos test);
- no real wait over 0.1 s: asyncio.sleep and time.sleep longer than that
  fail the test (clock jumps go through tests/helpers/fake_clock.py).

Multi-day runs (7 and 31 days as a simulation) carry the marker "multiday"
and run only with --multiday or BBH_MULTIDAY=1, never in every suite.

BBH_TEST_TIMES=<file> appends one line per test call (node ID, wall time,
CPU time of the process, catalog IDs, seconds waited for a free CPU) for the
runtime report; summarize()
adds the lines up (the rule: all new tests together at most ~10 min CPU).
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import pytest

# Every form of an ID of the test catalog (RV-W3 K3, KAT-W5): the self-tests
# of the packages (OA-T0-S01, OA-4b-S10b, OA-5a-N2-S01, R8-S01, I194-01), the
# catalog rows (OA-U-01, OA-UX-14, OA-RES-01, OA-5a-FIX, AR-12, CH-03, MOD-02,
# GateBudget, FIX-GB). Not part of a longer name (M-OA-RES-3, RV-OA-5a-S1).
ID_PATTERN: Final = re.compile(
    r"(?<![\w-])("
    r"OA-[0-9A-Za-z]+(?:-[0-9A-Za-z]+)*?-S\d+[a-z]?"
    r"|OA-[A-Z]{1,3}-\d+[a-z]?"
    r"|OA-\d+[a-z]?-FIX"
    r"|R\d+[a-z]?-S\d+"
    r"|I\d{3}-\d+"
    r"|AR-\d+|CH-\d+|MOD-\d+|GateBudget|FIX-GB"
    r")(?![\w-])"
)
MAX_WALL_SECONDS: Final = 20.0
MAX_REAL_WAIT: Final = 0.1
MAX_TOTAL_CPU_SECONDS: Final = 600.0
MULTIDAY: Final = "multiday"
OLD_CODE: Final = "old_code_process"
CHAOS: Final = "chaos"
MODEL_ID: Final = re.compile(r"MOD-\d+")
_real_asyncio_sleep = asyncio.sleep
_real_time_sleep = time.sleep
# Kept at import, inside a dict: a frozen clock (freezer) replaces time.monotonic
# and every module attribute that refers to it.
_REAL = {"monotonic": time.monotonic}
# The run queue statistics of the calling thread (Linux): CPU time, time spent
# waiting for a CPU, time slices, in nanoseconds.
SCHEDSTAT: Final = Path("/proc/thread-self/schedstat")
# The attribute of a test item that holds the seconds its call waited for a
# free CPU (set by call, read by makereport).
CPU_WAIT: Final = "bbh_cpu_wait"


def cpu_wait() -> float | None:
    """Seconds the calling thread has waited for a free CPU so far, None
    where the system does not tell (not Linux)."""
    try:
        return int(SCHEDSTAT.read_text(encoding="ascii").split()[1]) / 1e9
    except OSError, ValueError, IndexError:
        return None


def catalog_ids(item: pytest.Item) -> tuple[str, ...]:
    """The catalog IDs the test names in its docstring."""
    function = getattr(item, "function", None)
    doc = getattr(function, "__doc__", None) or ""
    return tuple(dict.fromkeys(ID_PATTERN.findall(doc)))


def addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--multiday",
        action="store_true",
        default=False,
        help="also run the 7- and 31-day simulations (marker multiday)",
    )


def configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "multiday: a 7- or 31-day simulation; runs only with --multiday or "
        "BBH_MULTIDAY=1",
    )
    config.addinivalue_line(
        "markers",
        "old_code_process: runs the released code in a pytest process of its "
        "own; exempt from the 20 s limit of TL-20",
    )


def multiday_enabled(config: pytest.Config) -> bool:
    return bool(config.getoption("--multiday", default=False)) or (
        os.environ.get("BBH_MULTIDAY") == "1"
    )


def setup(item: pytest.Item) -> None:
    if item.get_closest_marker(MULTIDAY) and not multiday_enabled(item.config):
        pytest.skip("multi-day simulation: run with --multiday or BBH_MULTIDAY=1")


class RealWaitError(AssertionError):
    """A test of the rule waited in real time."""


def _check(seconds: Any, what: str) -> None:
    try:
        value = float(seconds)
    except TypeError, ValueError:
        return
    if value > MAX_REAL_WAIT and threading.current_thread() is threading.main_thread():
        raise RealWaitError(
            f"{what}({value:g}) waits in real time; at most {MAX_REAL_WAIT} s "
            "(TL-20): move the test clock instead"
        )


async def _guarded_asyncio_sleep(delay: float, result: Any = None) -> Any:
    _check(delay, "asyncio.sleep")
    return await _real_asyncio_sleep(delay, result)


def _guarded_time_sleep(seconds: float) -> None:
    _check(seconds, "time.sleep")
    _real_time_sleep(seconds)


@contextmanager
def no_real_waits() -> Iterator[None]:
    """asyncio.sleep and time.sleep over 0.1 s fail (in the test thread)."""
    asyncio.sleep = _guarded_asyncio_sleep  # type: ignore[assignment]
    time.sleep = _guarded_time_sleep
    try:
        yield
    finally:
        asyncio.sleep = _real_asyncio_sleep
        time.sleep = _real_time_sleep


def call(item: pytest.Item) -> Iterator[None]:
    """Hook body of pytest_runtest_call (wrapper): guard and measure."""
    ids = catalog_ids(item)
    wall, cpu = _REAL["monotonic"](), time.process_time()
    waited = cpu_wait()
    try:
        if ids:
            with no_real_waits():
                yield
        else:
            yield
    finally:
        now = cpu_wait()
        lost = None if waited is None or now is None else max(0.0, now - waited)
        if lost is not None:
            setattr(item, CPU_WAIT, lost)
        # Also for a failed test: the runtime report needs exactly those.
        record(item, ids, _REAL["monotonic"]() - wall, time.process_time() - cpu, lost)


def record(
    item: pytest.Item,
    ids: tuple[str, ...],
    wall: float,
    cpu: float,
    waited: float | None = None,
) -> None:
    """One line of the times file; the fifth field: the seconds the call
    waited for a free CPU (empty where the system does not tell)."""
    target = os.environ.get("BBH_TEST_TIMES")
    if not target:
        return
    lost = "" if waited is None else f"{waited:.3f}"
    with Path(target).open("a", encoding="utf-8") as handle:
        handle.write(f"{item.nodeid}\t{wall:.3f}\t{cpu:.3f}\t{','.join(ids)}\t{lost}\n")


def is_long_model_run(item: pytest.Item) -> bool:
    """A model test of plan 8.4 (marker chaos, ID MOD-..) in the profile chaos."""
    return (
        _marked(item, CHAOS)
        and os.environ.get("BBH_HYPOTHESIS_PROFILE") == CHAOS
        and any(MODEL_ID.fullmatch(found) for found in catalog_ids(item))
    )


def is_multiday(item: pytest.Item) -> bool:
    return _marked(item, MULTIDAY)


def _marked(item: pytest.Item, name: str) -> bool:
    marker = getattr(item, "get_closest_marker", None)
    return marker is not None and marker(name) is not None


def makereport(item: pytest.Item, report: pytest.TestReport) -> None:
    """A passed test of the rule fails when its call took over 20 s."""
    if report.when != "call" or not report.passed or not catalog_ids(item):
        return
    # The 7- and 31-day simulations are a level of their own (opt-in with
    # --multiday, never in every suite): they replay thousands of cycles and
    # take 10-15 s here, so a slower runner would cross the 20 s of a normal
    # test. They still may not wait in real time (no_real_waits applies).
    if is_multiday(item):
        return
    # The released code runs in a pytest process of its own (unpack the tag,
    # start Home Assistant, load the entry): on a cold cache and a slower
    # runner that alone takes over 20 s, none of it in this process.
    if _marked(item, OLD_CODE):
        return
    # A long model run (marker "chaos" in the profile "chaos", plan 8.4:
    # 2,000 examples) is opt-in like the multi-day level; in the profile "ci"
    # of every suite the same test keeps the limit (package OA-T1b).
    if is_long_model_run(item):
        return
    # The time the test waited for a free CPU is left out (a loaded machine);
    # never more than the call took.
    waited = min(float(getattr(item, CPU_WAIT, 0.0) or 0.0), report.duration)
    if report.duration - waited > MAX_WALL_SECONDS:
        report.outcome = "failed"
        report.longrepr = (
            f"TL-20: the call took {report.duration:.1f} s wall time"
            f" ({waited:.1f} s of it waiting for a free CPU); "
            f"at most {MAX_WALL_SECONDS:.0f} s for a test with a catalog ID"
        )


def summarize(path: str | Path, *, only_ids: bool = True) -> dict[str, float]:
    """Totals of a BBH_TEST_TIMES file (all tests or those with an ID)."""
    wall = cpu = 0.0
    slowest = 0.0
    count = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        _nodeid, seconds, process, ids = line.split("\t")[:4]
        if only_ids and not ids:
            continue
        count += 1
        wall += float(seconds)
        cpu += float(process)
        slowest = max(slowest, float(seconds))
    return {"tests": count, "wall": wall, "cpu": cpu, "slowest": slowest}
