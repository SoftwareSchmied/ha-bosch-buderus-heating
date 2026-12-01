"""X115: a trace of the last changes for the diagnostics.

Every write transaction of a gateway (a setting, a structured change such as a
program, a name, an event or the clock, a holiday, a weekly program, and the
live reads of a change made of several writes) leaves one entry: what it
concerned (a kind and the masked path), its way, the requests it sent with the
answer of each (a fixed outcome, the HTTP status and the duration), how many
read-backs followed the write and how it ended. Like the holiday trace of
X57.2 it never holds a value, a date, a name, a gateway or another
identifier. It lives in memory only and starts empty with Home Assistant.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from .pointt.redaction import diagnostic_resource_path
from .pointt.transport import WriteScope
from .write_attempts import _write_result
from .writes import WriteDeadlineExceeded

# The changes the diagnostics keep, the latest last.
RECENT_WRITE_TRACES: Final = 10
# The kinds of a write transaction (fixed codes).
KIND_SETTING: Final = "setting"
KIND_OPERATION: Final = "operation"
KIND_HOLIDAY: Final = "holiday"
KIND_SWITCH_PROGRAM: Final = "switch_program"
KIND_READ_LIVE: Final = "read_live"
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
    ) -> None:
        """One write transaction ended (``error`` None: without an error)."""
        steps = [dict(step) for step in scope.steps] if scope is not None else []
        writes = 0
        for step in steps:
            if step.get("type") == "write":
                writes += 1
                step["phase"] = "send"
            else:
                step["phase"] = "read_back" if writes else "check"
        sent = sent or writes > 0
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
                "steps_dropped": scope.steps_dropped if scope is not None else 0,
                "result": trace_result(kind, route, sent, error),
                "error": type(error).__name__ if error is not None else None,
            }
        )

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


def _copy(item: Mapping[str, object]) -> dict[str, object]:
    return {
        key: [dict(step) for step in value] if isinstance(value, list) else value
        for key, value in item.items()
    }
