"""The variable electricity tariff of an iCom gateway, read only (0.9.2).

An iCom gateway reports whether its tariff optimisation is on
(``/application/tbso/enable``, ``on``/``off`` in any case) and the number of
the chosen tariff (``/application/tbso/electricity/tariffID``). The tariff's
name comes from a separate cloud service of the manufacturer and is never
asked for, so only the number is shown. A number counts as a chosen tariff
only when it is neither 0 (the factory setting, "no tariff chosen") nor 5
(what the HomeCom Easy app writes when it signs the tariff off) and lies
within the limits the gateway reports (``tariff_selected``). A number with
decimals counts as its whole part, like the apps read it. On a heat pump
with the optimisation on and a tariff chosen, the same service tells the
optimised hours of the day (``tbso_hours``).

Both paths are probed once during discovery, only on an iCom gateway, and
read every hour afterwards (since 0.9.3), so a change made in the app shows
without a restart; a reading not renewed within three hours is not shown. A
refusal, a missing path or a server error counts as "not there" and changes
nothing else. The tariff number is never written: setting a tariff takes
several requests and changes the heating circuits as well. The optimisation
itself can be switched (``tbso_control``). While it is on, a new operating
mode of a heating circuit switches it off first; the setpoints of a heating
circuit are not changed in the hours whose tariff status is known.

The tariff settings of a K30/K40 (``/system/variableTariff/*``) are read since
0.9.0; since 0.9.3 the ones the gateway reports as writable can be changed
(``variable_tariff_controls``). Expected, untested on a real installation.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Final

from .pointt import Resource, WriteValidationError

TARIFF_ENABLE_PATH: Final = "/application/tbso/enable"
TARIFF_ID_PATH: Final = "/application/tbso/electricity/tariffID"
# Probed once during discovery, only on an iCom gateway.
ICOM_TARIFF_PATHS: Final = (TARIFF_ENABLE_PATH, TARIFF_ID_PATH)
# The tariff number of the factory setting: no tariff chosen.
NO_TARIFF_ID: Final = 0
# The tariff number the HomeCom Easy app writes when it signs the tariff off.
SIGNED_OFF_TARIFF_ID: Final = 5
# P11.1: the settings of a heating circuit that are not changed while the
# tariff optimisation is on: the operating mode and the room setpoints (also
# the off with 0 of an iCom circuit). Temperature levels, the summer/winter
# switching, the cooling side and hot water stay free. The one rule for every
# control, the heating-circuit climate included.
_LOCKED_WRITE = re.compile(
    r"/heatingCircuits/[^/]+/(?:operationMode|manualRoomSetpoint|temporaryRoomSetpoint)"
)
# The reason shown (``write_lock``) and the key of the message.
TARIFF_LOCK: Final = "tbso"
TARIFF_ACTIVE_KEY: Final = "tbso_active"


class TariffOptimisationActive(WriteValidationError):
    """P11.1: the tariff optimisation of an iCom gateway is on; the operating
    mode and the setpoints of a heating circuit are not changed."""


def tariff_locks_write(path: str) -> bool:
    """Whether a write of this path waits until the optimisation is off."""
    return _LOCKED_WRITE.fullmatch(path) is not None


def tariff_enabled(resource: Resource | None) -> bool | None:
    """``on``/``off`` in any upper or lower case as a state; anything else
    (also a value with spaces) is unknown."""
    if resource is None or not resource.has_value:
        return None
    return {"on": True, "off": False}.get(
        resource.value.casefold() if isinstance(resource.value, str) else ""
    )


def tariff_id(resource: Resource | None) -> int | None:
    """A non-negative tariff number, decimals cut off like the apps do (3.7
    is 3); anything else (also a negative or not finite number) is unknown."""
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
    ):
        return None
    return int(value)


def tariff_selected(resource: Resource | None) -> bool | None:
    """Whether the tariff number names a chosen tariff: not 0, not 5 and
    within the reported limits (a missing limit does not count); None
    without a readable number."""
    number = tariff_id(resource)
    if number is None or resource is None:
        return None
    if number in (NO_TARIFF_ID, SIGNED_OFF_TARIFF_ID):
        return False
    # The limits apply to the number as reported (the apps compare it so).
    value = float(resource.value)  # type: ignore[arg-type]
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    if minimum is not None and math.isfinite(minimum) and value < minimum:
        return False
    return not (maximum is not None and math.isfinite(maximum) and value > maximum)


def diagnostics(
    resources: Mapping[str, Resource], probed: Iterable[str]
) -> dict[str, str]:
    """Per tariff path only whether it is there and its type; no value."""
    probed_paths = set(probed)
    result: dict[str, str] = {}
    for key, path in (("enable", TARIFF_ENABLE_PATH), ("tariff_id", TARIFF_ID_PATH)):
        resource = resources.get(path)
        if resource is not None:
            result[key] = resource.metadata.resource_type or "unknown_type"
        else:
            result[key] = "missing" if path in probed_paths else "not_probed"
    return result
