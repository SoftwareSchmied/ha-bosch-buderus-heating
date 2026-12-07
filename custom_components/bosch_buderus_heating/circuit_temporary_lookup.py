"""A heating circuit's temporary setpoint may follow its mode (P93).

Some controllers (reported for a K40) answer the temporary setpoint of a
heating circuit (``temporaryRoomSetpoint``) only in the mode ``auto`` and
"not found" (404) in ``manual``, while the manual setpoint answers the other
way round. A discovery in ``manual`` does not find the temporary setpoint, so
the climate offered no target in ``auto`` until the next start.

When a circuit's mode is ``auto`` (written here or seen in a reading) and its
temporary setpoint is not known or answered "not found", the coordinator reads
it once (GET only, ``LOOKUP_DELAYS``); a found setpoint is polled from then on
and the climate takes targets at once. One read per change: the circuit is
not asked again while the mode stays ``auto`` (once more only when the read
got no answer); a change to another mode allows the next. While the cloud
pauses, the read waits for a later poll. The budget below bounds the reads
of an automation that switches often. Nothing is written for this; a room
controller's circuits are left out (their zones have setpoints of their own).
"""

from __future__ import annotations

import re
from typing import Final

from .zone_setpoint_recovery import RecoveryBudget, required_mode

_CIRCUIT: Final = r"/heatingCircuits/[^/]+"
_MODE: Final = re.compile(rf"^({_CIRCUIT})/operationMode$")
_TEMPORARY: Final = re.compile(rf"^({_CIRCUIT})/temporaryRoomSetpoint$")

# One read, a few seconds after the change, so a controller that offers the
# setpoint only once the change is done has it ready.
LOOKUP_DELAYS: Final = (10.0,)
# At most this many reads per circuit and per hour, this many in all, and
# this long between two reads of the same circuit.
LOOKUPS_PER_TARGET: Final = 4
LOOKUPS_TOTAL: Final = 12
LOOKUP_GAP_SECONDS: Final = 60.0
# A lookup without an answer (an error, a pause at the time of the read) may
# be asked this many more times within one change of the mode.
LOOKUP_RETRIES_WITHOUT_ANSWER: Final = 1
# The reading of a setpoint the controller does not offer in its mode.
NOT_FOUND_CATEGORY: Final = "http_404"


def is_circuit_temporary(path: str) -> bool:
    return _TEMPORARY.fullmatch(path) is not None


def circuit_temporary_path(mode_path: str) -> str | None:
    """The temporary setpoint of a heating circuit's mode path."""
    match = _MODE.fullmatch(mode_path)
    return f"{match.group(1)}/temporaryRoomSetpoint" if match is not None else None


def target_mode(setpoint_path: str) -> str:
    """The mode in which a setpoint is looked for: ``auto`` for a circuit's
    temporary setpoint, else the zone rule (a circuit's manual setpoint:
    ``manual``)."""
    return (
        "auto" if is_circuit_temporary(setpoint_path) else required_mode(setpoint_path)
    )


def lookup_budget() -> RecoveryBudget:
    return RecoveryBudget(
        per_target=LOOKUPS_PER_TARGET,
        total=LOOKUPS_TOTAL,
        gap=LOOKUP_GAP_SECONDS,
    )
