"""X51: the steps of a write the coordinator sends: one attempt on a way,
what its result means, and whether a guard reading changed before it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .pointt import Resource, WriteNotConfirmed, WriteRefused, WriteValidationError
from .rrc import flag_state
from .write_window import SendWindow
from .writes import WriteBusy, confirms_value


def _cloud_only_write(path: str) -> bool:
    """Structured writes that stay with the cloud (holiday periods, time
    programs); their readings are not read for the controls locally."""
    return path.startswith("/system/holidayModes/") or "/switchPrograms/" in path


@dataclass(slots=True)
class _WayAttempt:
    """P16c: one way of a change; ``window`` records whether a request of
    the change went out on it."""

    window: SendWindow | None = None

    @property
    def sent(self) -> bool:
        return self.window is not None and self.window.sent


def _write_result(error: BaseException) -> str:
    """P16c: a fixed code of a change's outcome for the diagnostics."""
    if isinstance(error, WriteRefused):
        return "refused"
    if isinstance(error, WriteNotConfirmed):
        return "not_confirmed"
    if isinstance(error, WriteBusy):
        return "busy"
    if isinstance(error, WriteValidationError):
        return "not_sent"
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    return "failed"


def _guard_changed(
    before: Resource, reading: Resource, by_value: frozenset[str]
) -> bool:
    """Whether ``reading`` differs from the guard ``before`` of a write.

    The written setting itself and a coupled level (``by_value``) count as
    changed only when their value or what their ``used`` and ``available``
    flags say changed: new limits (for example after a confirmed write of
    the level that bounds them) are checked on the current reading instead.
    """
    if before.path not in by_value:
        return reading != before
    return (
        reading.path != before.path
        or reading.has_value != before.has_value
        or not confirms_value(None, reading.value, before.value)
        or flag_state(reading) != flag_state(before)
    )
