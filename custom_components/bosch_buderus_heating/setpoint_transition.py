"""X142 (#155): a room setpoint of 0 °C at a switch point of the program.

At a switch point of its program a heating circuit of a PointT controller can
report its current room setpoint (``currentRoomSetpoint``) as 0 °C for a few
minutes before the new level (a K30 RF: 0 °C from 22:55 to 23:01, then
16 °C). That is no target. While the circuit runs in the mode ``auto`` (its
season neither summer "off" nor cooling), a reading of exactly 0 °C there

* shows the last valid setpoint instead, for at most ``HOLD_SECONDS`` from the
  first 0 of the run, when that value was shown at most ``HOLD_SECONDS``
  before;
* otherwise (a longer run, no recent value, e.g. right after a start) counts
  as the setpoint "off" (P10.2): the sensor and the thermostat show no target,
  with ``reported_state: off``. A K40 declares exactly this 0 as "off" in the
  state list of the reading; the K30 RF does not.

In the modes off and manual, with an unknown mode, in summer mode, on a
cooling circuit and on an iCom gateway (P10.3, its own rule for 0) nothing
changes. Display only: the stored readings, the writes and the diagnostics of
the readings keep the reported value.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from .unit_contracts import TEMPERATURE_UNITS

if TYPE_CHECKING:
    from .coordinator import ResourceSnapshot
    from .pointt import Resource

_CIRCUIT_SETPOINT: Final = re.compile(r"^(/heatingCircuits/[^/]+)/currentRoomSetpoint$")
# The observed run lasted 6 minutes (read every 60 s); a run that lasts this
# long is a real "off", for example a setback that switches the circuit off.
HOLD_SECONDS: Final = 15 * 60.0
OFF_VALUE: Final = 0.0
_AUTO: Final = "auto"
# Seasons in which the heating side of the circuit is not running.
_SEASONS_WITHOUT_HEATING: Final = frozenset({"off", "cooling"})


def circuit_root(path: str) -> str | None:
    """The heating circuit whose current room setpoint ``path`` is, else None."""
    if not path.endswith("/currentRoomSetpoint"):
        return None
    match = _CIRCUIT_SETPOINT.fullmatch(path)
    return match[1] if match is not None else None


def runs_in_auto(mode: object, season: object) -> bool:
    """The circuit heats on its program: the mode reads ``auto`` and the
    season, where reported, is neither summer "off" nor cooling."""
    return mode == _AUTO and season not in _SEASONS_WITHOUT_HEATING


def _celsius(resource: Resource) -> float | None:
    """A finite number in °C, else None."""
    value = resource.value
    if (
        not resource.has_value
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or TEMPERATURE_UNITS.get(resource.metadata.unit or "") != "°C"
    ):
        return None
    return float(value)


def is_zero(resource: Resource) -> bool:
    """The reading is exactly 0 °C."""
    return _celsius(resource) == OFF_VALUE


def _valid(resource: Resource) -> bool:
    """A setpoint worth holding: a number in °C other than 0 and other than
    a declared "off"."""
    value = _celsius(resource)
    return (
        value is not None
        and value != OFF_VALUE
        and value not in resource.metadata.off_values
    )


def as_off(snapshot: ResourceSnapshot) -> ResourceSnapshot:
    """The reading with 0 declared as its "off" (P10.2)."""
    resource = snapshot.resource
    metadata = resource.metadata
    if OFF_VALUE in metadata.off_values:
        return snapshot
    return replace(
        snapshot,
        resource=replace(
            resource,
            metadata=replace(
                metadata, off_values=tuple(sorted({*metadata.off_values, OFF_VALUE}))
            ),
        ),
    )


@dataclass(slots=True)
class _Run:
    """One run of readings of 0 °C."""

    since: float
    held: ResourceSnapshot | None
    state: str | None = None


class SetpointTransitions:
    """The last valid setpoint of each circuit and the current run of 0 °C.

    ``shown`` is asked by every display of the reading; the same reading
    gives the same answer, so it may be asked several times in one pass.
    """

    __slots__ = ("_last", "_runs", "ended_within_hold", "held", "runs", "shown_off")

    def __init__(self) -> None:
        self._last: dict[str, tuple[ResourceSnapshot, float]] = {}
        self._runs: dict[str, _Run] = {}
        # Value-free counters for the diagnostics.
        self.runs = 0
        self.held = 0
        self.ended_within_hold = 0
        self.shown_off = 0

    def shown(
        self,
        path: str,
        snapshot: ResourceSnapshot | None,
        *,
        applies: bool,
        now: float,
    ) -> ResourceSnapshot | None:
        """The snapshot to display for the current room setpoint ``path``.

        ``applies``: the circuit runs in ``auto`` (``runs_in_auto``) on a
        gateway the rule is for; ``now``: a monotonic time.
        """
        from .coordinator import Freshness

        if (
            snapshot is None
            or not snapshot.available
            or snapshot.freshness is not Freshness.FRESH
        ):
            return snapshot
        resource = snapshot.resource
        if not applies or not is_zero(resource):
            run = self._runs.pop(path, None)
            if run is not None and run.state == "held" and _valid(resource):
                self.ended_within_hold += 1
            if _valid(resource):
                self._last[path] = (snapshot, now)
            return snapshot
        run = self._runs.get(path)
        if run is None:
            last = self._last.get(path)
            run = self._runs[path] = _Run(
                since=now,
                held=last[0]
                if last is not None and now - last[1] <= HOLD_SECONDS
                else None,
            )
            self.runs += 1
        if run.held is not None and now - run.since <= HOLD_SECONDS:
            if run.state is None:
                run.state = "held"
                self.held += 1
            return replace(
                run.held,
                last_success=snapshot.last_success,
                last_attempt=snapshot.last_attempt,
            )
        if run.state != "off":
            run.state = "off"
            self.shown_off += 1
        return as_off(snapshot)

    def diagnostics(self) -> dict[str, object]:
        """Counts only, no values."""
        return {
            "hold_seconds": int(HOLD_SECONDS),
            "zero_runs": self.runs,
            "held": self.held,
            "ended_within_hold": self.ended_within_hold,
            "shown_off": self.shown_off,
        }
