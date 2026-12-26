"""I194: a change that was sent but not confirmed in time.

A change is confirmed only by a reading that shows it (C32, C33). A gateway
on a slow bus (an iCom gateway on an EMS bus, a room controller) often takes
it a few seconds after the read-back has given up. Before, its control was
unavailable until the next regular cycle read the setting (up to a minute,
X66), and the reading of the setting with it.

Now the last reading stays shown, marked as awaiting confirmation (the
attribute ``awaiting_confirmation`` of the control), and the setting alone
is read again about 5, 15 and 30 seconds after the change
(``LATE_READ_DELAYS``), through the urgent reads of a regular cycle. The
safety rule of C33 stays: the stored reading is not current until a reading
arrives, so nothing takes it as confirmed; a further change reads the
setting live on the gateway before it sends anything, as every change does.

This is the late confirmation of the room controller writes (CT-C07,
``rrc_write.RrcWriteStats``) for every change: the check of the requested
value is kept with the path, and the next reading of the path decides.

- A reading that shows the requested value confirms the change late
  (``late_confirmed``).
- A reading after the last planned read that still shows another value ends
  the wait (``unchanged``): that reading is the value that applies, and a
  notice says that the change has not been taken over so far (not for a
  room controller contract, whose own message says that it may take it over
  late). A later regular reading that shows the requested value still
  counts it as confirmed late and removes the notice.
- Without any reading by ``GIVE_UP_SECONDS`` the wait ends as well
  (``not_read``); the setting is then unavailable as before until a
  regular cycle reads it.

The outcome goes into the trace of the change (``write_traces``) as a fixed
code, never a value. Pure: no Home Assistant import.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from .pointt import Resource

# The reads of the setting after an unconfirmed change, in seconds after it.
LATE_READ_DELAYS: Final = (5.0, 15.0, 30.0)
# Without any reading by then (seconds after the change), the wait ends.
GIVE_UP_SECONDS: Final = 60.0
# How a wait ended (fixed codes, also in the trace of the change).
LATE_CONFIRMED: Final = "late_confirmed"
UNCHANGED: Final = "unchanged"
NOT_READ: Final = "not_read"
OUTCOMES: Final = (LATE_CONFIRMED, UNCHANGED, NOT_READ)
# The attribute of a control while its change awaits confirmation.
AWAITING_ATTRIBUTE: Final = "awaiting_confirmation"


@dataclass(slots=True)
class Awaiting:
    """One unconfirmed change of a setting.

    ``check``: whether a reading shows the requested value; ``hint``: a
    fixed code for the notice when it is not taken over (for example
    ``frost_above_reduced``); ``final``: the last planned read is due, so
    its reading decides; ``notify``: a notice when it is not taken over.
    """

    check: Callable[[Resource], bool]
    since: float
    hint: str | None = None
    final: bool = False
    notify: bool = True


class AwaitingConfirmations:
    """The unconfirmed changes of one gateway, by path, and their outcomes."""

    def __init__(self, delays: tuple[float, ...] = LATE_READ_DELAYS) -> None:
        if not delays or any(delay <= 0 for delay in delays):
            raise ValueError("Late reads need positive delays")
        self.delays = delays
        self._waiting: dict[str, Awaiting] = {}
        self._outcomes: Counter[str] = Counter()

    def start(
        self,
        path: str,
        check: Callable[[Resource], bool],
        now: float,
        *,
        hint: str | None = None,
        notify: bool = True,
    ) -> None:
        """A sent change of ``path`` stayed unconfirmed; it replaces an
        earlier one of the same path."""
        self._waiting[path] = Awaiting(check, now, hint, notify=notify)

    def awaiting(self, path: str) -> bool:
        """Whether a change of ``path`` awaits confirmation."""
        return path in self._waiting

    def awaiting_below(self, root: str) -> bool:
        """Whether a change of a path below ``root`` awaits confirmation."""
        prefix = root.rstrip("/") + "/"
        return any(path.startswith(prefix) for path in self._waiting)

    def due(self, path: str, index: int) -> bool:
        """The planned read ``index`` of ``path`` is due; False when its
        change no longer waits. From the last one on, a reading decides."""
        entry = self._waiting.get(path)
        if entry is None:
            return False
        if index >= len(self.delays) - 1:
            entry.final = True
        return True

    def observe(self, resource: Resource) -> tuple[str, Awaiting] | None:
        """A reading of a path arrived; the outcome when it ends the wait."""
        entry = self._waiting.get(resource.path)
        if entry is None:
            return None
        if entry.check(resource):
            outcome = LATE_CONFIRMED
        elif entry.final:
            outcome = UNCHANGED
        else:
            return None
        del self._waiting[resource.path]
        self._outcomes[outcome] += 1
        return outcome, entry

    def revise_unchanged(self) -> None:
        """A change counted ``unchanged`` was taken over after all (a
        later regular reading shows it): count it as confirmed late."""
        if self._outcomes[UNCHANGED] > 0:
            self._outcomes[UNCHANGED] -= 1
            self._outcomes[LATE_CONFIRMED] += 1

    def give_up(self, path: str) -> Awaiting | None:
        """No reading by ``GIVE_UP_SECONDS``: the wait ends unread."""
        entry = self._waiting.pop(path, None)
        if entry is not None:
            self._outcomes[NOT_READ] += 1
        return entry

    def end(self, path: str) -> bool:
        """A later change of ``path`` was confirmed or ended otherwise; the
        wait ends without an outcome. True when one waited."""
        return self._waiting.pop(path, None) is not None

    def diagnostics(self) -> dict[str, object]:
        """Counts only: the changes awaiting confirmation and how the waits
        ended."""
        return {
            "awaiting": len(self._waiting),
            "read_delays": list(self.delays),
            **{outcome: self._outcomes[outcome] for outcome in OUTCOMES},
        }


def awaiting_attributes(
    coordinator: object, path: str, *, below: bool = False
) -> dict[str, object] | None:
    """The attribute of a control whose change awaits confirmation, else
    None; ``below``: of any setting below ``path`` (an entity of several
    settings, such as a water heater)."""
    confirmations = getattr(coordinator, "write_confirmations", None)
    if not isinstance(confirmations, AwaitingConfirmations):
        return None
    found = (
        confirmations.awaiting_below(path) if below else confirmations.awaiting(path)
    )
    return {AWAITING_ATTRIBUTE: True} if found else None
