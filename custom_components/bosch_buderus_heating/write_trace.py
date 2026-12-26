"""X115: a trace of the last changes for the diagnostics.

Every write transaction of a gateway (a setting, a structured change such as a
program, a name, an event or the clock, a holiday, a weekly program, and the
live reads of a change made of several writes) leaves one entry: what it
concerned (a kind and the masked path), its way, the requests it sent with the
answer of each (a fixed outcome, the HTTP status and the duration), how many
read-backs followed the write and how it ended. Like the holiday trace of
X57.2 it never holds a value, a date, a name, a gateway or another
identifier. It lives in memory only and starts empty with Home Assistant.

P51b: wallboxes, air conditioners of the PointT cloud and the devices of the
additional cloud (Bacon) keep the same trace of their own changes.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Final

from .pointt.redaction import diagnostic_resource_path
from .pointt.transport import WriteScope
from .write_attempts import _write_result
from .writes import WriteDeadlineExceeded

if TYPE_CHECKING:
    from .write_window import SendWindow

# The changes the diagnostics keep, the latest last.
RECENT_WRITE_TRACES: Final = 10
# The kinds of a write transaction (fixed codes).
KIND_SETTING: Final = "setting"
KIND_OPERATION: Final = "operation"
KIND_HOLIDAY: Final = "holiday"
KIND_SWITCH_PROGRAM: Final = "switch_program"
KIND_READ_LIVE: Final = "read_live"
# P51b: a command of a wallbox or of a device of the additional cloud (start,
# pause, a charging limit, a reset), not a stored setting.
KIND_COMMAND: Final = "command"
KIND_OTHER: Final = "other"


@dataclass(slots=True)
class WriteTraces:
    """The traces of the last write transactions of one gateway."""

    total: int = 0
    recent: deque[dict[str, object]] = field(
        default_factory=lambda: deque(maxlen=RECENT_WRITE_TRACES)
    )

    def add(
        self,
        *,
        kind: str,
        path: str | None,
        route: str,
        started: datetime,
        seconds: float,
        scope: WriteScope | None,
        sent: bool,
        error: BaseException | None,
        steps: list[dict[str, object]] | None = None,
        steps_dropped: int = 0,
        result: str | None = None,
        extra: Mapping[str, object] | None = None,
        mask: Callable[[str], str] | None = None,
    ) -> None:
        """One write transaction ended (``error`` None: without an error).

        P51b: a transaction outside the PointT transport gives its own
        ``steps`` (a step with a ``phase`` of its own keeps it), a
        ``result`` of its own and fixed codes of its device (``extra``);
        ``mask`` hides a part of its paths the gateway rules keep (the
        program of an air conditioner).
        """
        if scope is not None:
            steps, steps_dropped = scope.steps, scope.steps_dropped
        steps = [dict(step) for step in steps or ()]
        writes = 0
        for step in steps:
            if step.get("type") == "write":
                writes += 1
                step.setdefault("phase", "send")
            else:
                step.setdefault("phase", "read_back" if writes else "check")
        if scope is not None:
            # A transaction with steps of its own (the additional cloud)
            # says itself whether its message reached the connection.
            sent = sent or writes > 0
        if mask is not None:
            path = mask(path) if path else path
            for step in steps:
                if isinstance(step.get("path"), str):
                    step["path"] = mask(str(step["path"]))
        self.total += 1
        self.recent.append(
            {
                "kind": kind,
                "path": diagnostic_resource_path(path) if path else None,
                "route": route,
                "started": started.isoformat(timespec="seconds"),
                "seconds": round(max(0.0, seconds), 1),
                "sent": sent,
                "requests": len(steps),
                "writes": writes,
                "read_backs": sum(step["phase"] == "read_back" for step in steps),
                "steps": steps,
                "steps_dropped": max(0, steps_dropped),
                "result": result or trace_result(kind, route, sent, error),
                "error": type(error).__name__ if error is not None else None,
                **(extra or {}),
            }
        )

    def note_late(self, path: str, outcome: str) -> None:
        """I194: how the wait after the last unconfirmed change of ``path``
        ended (``write_confirmation``: a fixed code such as
        ``late_confirmed`` or ``unchanged``), on its trace as ``late_check``."""
        masked = diagnostic_resource_path(path)
        for item in reversed(self.recent):
            if item.get("kind") == KIND_SETTING and item.get("path") == masked:
                if item.get("result") != "confirmed":
                    item["late_check"] = outcome
                return

    def as_dict(self) -> dict[str, object]:
        return {
            "total": self.total,
            "recent": [_copy(item) for item in self.recent],
        }


def trace_result(kind: str, route: str, sent: bool, error: BaseException | None) -> str:
    """A fixed code of how a write transaction ended; ``sent``: a request
    that may change the gateway went out."""
    if error is None:
        if kind == KIND_READ_LIVE:
            return "read"
        return "confirmed" if sent or route != "cloud" else "nothing_sent"
    if isinstance(error, WriteDeadlineExceeded):
        return "deadline"
    return _write_result(error)


@dataclass(slots=True)
class TracedTransaction:
    """P51b: what a traced transaction learns while it runs: its send window
    (requests, answers, whether one went out) once it is open."""

    window: SendWindow | None = None


@contextmanager
def traced_transaction(
    traces: WriteTraces,
    *,
    kind: str,
    path: str | None,
    route: str = "cloud",
    result: Callable[[bool, BaseException | None], str | None] | None = None,
    mask: Callable[[str], str] | None = None,
) -> Iterator[TracedTransaction]:
    """P51b: trace one write transaction of a wallbox or an air conditioner
    like a gateway change; the body sets the send window it opens.
    ``result`` may give a code of its own for an outcome of the device."""
    run = TracedTransaction()
    started_at = datetime.now(UTC)
    started = monotonic()
    error: BaseException | None = None
    try:
        yield run
    except BaseException as err:
        error = err
        raise
    finally:
        window = run.window
        sent = window is not None and window.sent
        traces.add(
            kind=kind,
            path=path,
            route=route,
            started=started_at,
            seconds=monotonic() - started,
            scope=window.scope if window is not None else None,
            sent=sent,
            error=error,
            result=result(sent, error) if result is not None else None,
            mask=mask,
        )


def _copy(item: Mapping[str, object]) -> dict[str, object]:
    return {
        key: [dict(step) if isinstance(step, Mapping) else step for step in value]
        if isinstance(value, list)
        else value
        for key, value in item.items()
    }
