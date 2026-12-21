"""The SmartGrid tariff optimisation (TBSO) of an iCom gateway as a control (R-29).

Pure data without Home Assistant imports, like ``write_policies``. The
switch (``tbso_switch``) writes ``/application/tbso/enable`` with the
advertised value that reads ``on`` or ``off`` in any case, read back like
every control and never repeated. Switching off is always possible.
Switching on follows the most cautious form of the apps: only with a chosen
tariff (``variable_tariff.tariff_selected``) and while every heating
circuit the gateway reports, on any bus, reads exactly ``manual``; the
integration never changes a heating circuit for it and never writes the
tariff number. Both are checked on the readings read in the same request as
the switch.

A new operating mode of a heating circuit switches the optimisation off
first (``switches_off_first``, ``tbso_control``). Expected, untested on
a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

from .pointt import Resource
from .pointt.models import JsonScalar
from .variable_tariff import TARIFF_ENABLE_PATH, TARIFF_ID_PATH, tariff_selected
from .write_policies import EnumWritePolicy

ON: Final = "on"
OFF: Final = "off"
# The operating mode of a heating circuit, on any bus.
_CIRCUIT_MODE: Final = re.compile(r"^/heatingCircuits/[^/]+/operationMode$")
MANUAL: Final = "manual"
# The refusals of switching on (translation keys of the message).
NO_TARIFF: Final = "tbso_no_tariff"
CIRCUITS_NOT_MANUAL: Final = "tbso_circuits_not_manual"


def wire_value(resource: Resource | None, on: bool) -> str | None:
    """The advertised value that reads ``on`` (or ``off``) in any case."""
    if resource is None:
        return None
    wanted = ON if on else OFF
    return next(
        (
            value
            for value in resource.metadata.allowed_values
            if isinstance(value, str) and value.casefold() == wanted
        ),
        None,
    )


def is_circuit_mode(path: str) -> bool:
    """Whether a path is the operating mode of a heating circuit."""
    return _CIRCUIT_MODE.fullmatch(path) is not None


def circuit_modes(paths: Iterable[str]) -> tuple[str, ...]:
    """The operating modes of the heating circuits among these paths."""
    return tuple(sorted(path for path in paths if is_circuit_mode(path)))


def switch_on_refusal(
    readings: Mapping[str, Resource], circuits: Iterable[str]
) -> str | None:
    """Why the optimisation may not be switched on with these readings, or
    None: a chosen tariff, and every one of ``circuits`` (at least one)
    reads exactly ``manual``."""
    if tariff_selected(readings.get(TARIFF_ID_PATH)) is not True:
        return NO_TARIFF
    paths = tuple(circuits)
    if not paths:
        return CIRCUITS_NOT_MANUAL
    for path in paths:
        resource = readings.get(path)
        if resource is None or not resource.has_value or resource.value != MANUAL:
            return CIRCUITS_NOT_MANUAL
    return None


def _check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """The rule of a write: off always; on as ``switch_on_refusal`` over the
    readings of the request (every heating circuit mode among them)."""
    if not isinstance(value, str) or value.casefold() != ON:
        return None
    return switch_on_refusal(related, circuit_modes(related))


# Written only through the switch of ``tbso_switch`` and before a new
# operating mode (``tbso_control``); never a generic selection.
SWITCH_POLICY: Final = EnumWritePolicy(
    r"^/application/tbso/enable$",
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    create_entity=False,
    value_check=_check,
)
ENUM_POLICIES: Final = (SWITCH_POLICY,)
PATH: Final = TARIFF_ENABLE_PATH


def switches_off_first(path: str) -> bool:
    """R-30: a new operating mode of a heating circuit switches the
    optimisation off first, like the apps; the setpoints do not."""
    return is_circuit_mode(path)
