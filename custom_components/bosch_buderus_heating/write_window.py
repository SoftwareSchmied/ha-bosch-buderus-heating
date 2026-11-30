"""D25: the time a write transaction has left to send a request.

The coordinator opens a window with the deadline of each write transaction.
A write service calls ``ensure_send_window`` right before each request that
may change the gateway. When the time left no longer covers one request and
its read-back, nothing is sent: a request is never cut off by the deadline
while it is on its way, which would leave its outcome unknown. The window
also records whether a request of the transaction went out, so an abort
before the first one changes no reading.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .pointt.const import WRITE_TOTAL_TIMEOUT
from .pointt.transport import WriteScope, write_deadline
from .writes import WriteBusy, WriteDeadlineExceeded


@dataclass(slots=True)
class SendWindow:
    """The deadline of one write transaction (loop time)."""

    deadline: float
    # The task that runs the transaction (``WriteScope``): a timer or task
    # planned inside the window keeps a copy of it, but is not part of it.
    scope: WriteScope
    sent: bool = False

    def remaining(self) -> float:
        return self.deadline - _now()


_WINDOW: ContextVar[SendWindow | None] = ContextVar(
    "home_comfort_send_window", default=None
)


def _now() -> float:
    return asyncio.get_running_loop().time()


@contextmanager
def send_window(seconds: float) -> Iterator[SendWindow]:
    """Open the window of a transaction that ends in ``seconds``.

    P03.1: every request inside it, reads included, gets the write timeout
    and at most the time the window has left.
    """
    deadline = _now() + seconds
    with write_deadline(deadline) as scope:
        window = SendWindow(deadline, scope)
        token = _WINDOW.set(window)
        try:
            yield window
        finally:
            _WINDOW.reset(token)


def current_window() -> SendWindow | None:
    """The send window of the running task's write transaction, if any."""
    window = _WINDOW.get()
    if window is None or not window.scope.applies():
        return None
    return window


def send_budget(
    read_back_seconds: float, request_seconds: float | None = None
) -> float:
    """The time one request and its read-back need: the request's time limit
    (the cloud's write timeout unless the way has its own) and the
    read-back waits."""
    limit = WRITE_TOTAL_TIMEOUT if request_seconds is None else request_seconds
    return limit + read_back_seconds


def ensure_send_window(
    read_back_seconds: float, request_seconds: float | None = None
) -> None:
    """Allow the next request, or refuse before anything is sent.

    The time left must cover the request's time limit (``request_seconds``,
    the cloud's write timeout unless the way has its own, such as the local
    access of an iCom gateway) and the read-back waits
    (``read_back_seconds``). Before the first request the refusal is
    ``WriteBusy`` (nothing was sent, the change may be tried again); after a
    request of the same transaction went out it is ``WriteDeadlineExceeded``
    (not confirmed, nothing more is sent). Outside a transaction this is a
    no-op, also for work the transaction only planned (a timer, a task).
    """
    window = current_window()
    if window is None:
        return
    if window.remaining() < send_budget(read_back_seconds, request_seconds):
        if window.sent:
            raise WriteDeadlineExceeded(
                "The time of the change ran out; nothing more is sent"
            )
        raise WriteBusy("The change could not start in time; it was not sent")
    window.sent = True
