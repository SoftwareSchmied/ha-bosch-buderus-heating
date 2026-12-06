"""P91: a heating circuit switched off with its summer/winter switching.

Some heating circuits offer only the operating modes ``auto`` and ``manual``
but report their summer/winter switching (``suWiSwitchMode``) writable with
the value ``off`` (seen on K30/K40 gateways). Their climate offers "off"
there: it writes ``suWiSwitchMode`` ``off``, and heat or auto write the
previous value of the switching back. The climate reads its state from this
setting, not from the circuit's status (``currentSuWiMode``).

The rule is narrow: never on an iCom gateway (its circuits are switched off
with the setpoint 0, P10.3), never on a room controller (its contracts),
never while the plant reports the central season switching
(``/system/seasonOptimizer/mode``, which of the two settings wins is not
known), and only while the switching also offers a value that switches the
circuit on again (``automatic`` or ``forced``).

Pure data and checks without Home Assistant imports. Expected, untested on a
real installation.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from .circuit_controls import SUMMER_WINTER_MODE

SWITCH_LEAF: Final = SUMMER_WINTER_MODE
# The value that switches the circuit off.
SWITCH_OFF: Final = "off"
# The values that switch it on again, in the order of the fallback: the
# automatic switching first (the heating limit decides, as usual), heating
# only after it. Cooling only is never a value to switch the heating on.
RESTORE_VALUES: Final = ("automatic", "forced")
# The central season switching; while a plant reports it, its circuits are
# not switched off with their own switching.
CENTRAL_SEASON_PATH: Final = "/system/seasonOptimizer/mode"
# The restored data of the climate: the last value that switched it on.
STORE_KEY: Final = "last_switch_mode"


def offered(options: Iterable[str]) -> bool:
    """Whether the advertised options switch a circuit off and on again."""
    values = set(options)
    return SWITCH_OFF in values and any(value in values for value in RESTORE_VALUES)


def switches(value: object) -> bool:
    """Whether a current value of the switching is one the climate's off
    and on handle: "off" or a value that switches on again (not cooling
    only)."""
    return value == SWITCH_OFF or value in RESTORE_VALUES


def remembered(value: object) -> str | None:
    """A value of the switching worth keeping to switch on again, else None."""
    return value if isinstance(value, str) and value in RESTORE_VALUES else None


def restore_value(last: object, options: Iterable[str]) -> str | None:
    """The value that switches the circuit on again: the last one kept while
    the switching still offers it, else the first offered of
    ``RESTORE_VALUES``; None without one."""
    values = set(options)
    if (kept := remembered(last)) is not None and kept in values:
        return kept
    return next((value for value in RESTORE_VALUES if value in values), None)
