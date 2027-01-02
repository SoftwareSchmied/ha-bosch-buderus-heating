"""A backstop for the time-out of pytest-timeout (FIX-TH, RV-FIX-TH W2).

pytest-timeout ends a hanging test with SIGALRM (method "signal", the
default on Linux): the handler raises pytest's failure in the main thread,
where the event loop of the test runs. A test that hangs in a loop that
keeps running (tasks that yield with ``asyncio.sleep(0)``, as a wait on
``hass.async_block_till_done``) gets the failure in whichever task the
loop was stepping: asyncio stores it in that task, the loop runs on and
the test never ends (a time-out of 15 s, still running after 100 s).

The signal stays the first means: a sleeping hang ends with a normal
failure and the run goes on. A test still running ``backstop_seconds()``
after its time-out ends as with the method "thread" of pytest-timeout: the
stacks of all threads, then the process exits; under xdist the worker is
replaced and the test reported as crashed (its coverage data are lost with
it, so the coverage limit may fail as well; RV-FIX-TH K12). The waits of the tests for
background work end before the time-out (``background.Patience``, at the
latest after ``REAL_CAP``). Tests that choose the method "thread"
themselves keep it unchanged.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
from typing import Any, Final

import pytest

# Seconds after the time-out of pytest-timeout (pyproject: 120 s).
BACKSTOP_SECONDS: Final = 30.0
# Another value for a run of its own (the self-test); 0 switches it off.
BACKSTOP_ENV: Final = "BBH_TIMEOUT_BACKSTOP"
BANNER: Final = "Timeout backstop:"
_TIMER: Final = "bbh_timeout_backstop"


def backstop_seconds() -> float:
    return float(os.environ.get(BACKSTOP_ENV) or BACKSTOP_SECONDS)


@pytest.hookimpl(tryfirst=True, optionalhook=True)
def pytest_timeout_set_timer(item: pytest.Item, settings: Any) -> bool | None:
    """The timer of pytest-timeout and, with the method "signal", the
    backstop after it."""
    seconds = backstop_seconds()
    if settings.method != "signal" or seconds <= 0:
        return None
    import pytest_timeout

    pytest_timeout.pytest_timeout_set_timer(item, settings)
    timer = threading.Timer(settings.timeout + seconds, _end, (item, settings))
    timer.name = f"timeout backstop {item.nodeid}"
    timer.daemon = True
    setattr(item, _TIMER, timer)
    # The backstop never takes the SIGALRM of the time-out: the kernel gives
    # it to any thread that does not block it, and taken by this thread it
    # leaves the main thread asleep until the backstop ends the test without
    # the failure of the time-out (measured after stops of the process,
    # RV-OA-7-N K-N4). A new thread gets the mask of the thread that starts it.
    unblocked = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    try:
        timer.start()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, unblocked)
    return True


@pytest.hookimpl(tryfirst=True, optionalhook=True)
def pytest_timeout_cancel_timer(item: pytest.Item) -> None:
    """Stop the backstop; pytest-timeout then stops its own timer."""
    timer = getattr(item, _TIMER, None)
    if timer is not None:
        timer.cancel()
        timer.join()
        delattr(item, _TIMER)


def _end(item: pytest.Item, settings: Any) -> None:
    import pytest_timeout

    capture = item.config.pluginmanager.getplugin("capturemanager")
    if capture is not None:
        capture.suspend_global_capture()
    # The real stderr, not the captured one of the test: an xdist worker
    # shows it too (its stdout carries the channel to the controller).
    sys.stderr.write(
        f"\n{BANNER} {item.nodeid} still runs {backstop_seconds():g} s after its"
        f" time-out of {settings.timeout:g} s (a loop that keeps running took"
        " the failure); the stacks follow and the process ends\n"
    )
    sys.stderr.flush()
    pytest_timeout.timeout_timer(item, settings)
