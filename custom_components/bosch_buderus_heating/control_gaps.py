"""Shared timing logic for conditionally missing controls."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import datetime
from typing import Final


def gaps_from(
    gaps: Mapping[str, datetime],
    explained: Mapping[str, datetime],
) -> dict[str, datetime]:
    """Count gaps from the last time their absence was explained."""
    return {
        path: max(since, explained.get(path, since)) for path, since in gaps.items()
    }


# #182: the sides whose mode decides about their setpoints: the heating and
# the cooling side of a heating circuit and each side of a zone.
_CIRCUIT: Final = r"/heatingCircuits/hc[0-9]+"
_SIDE: Final = rf"{_CIRCUIT}(?:/cooling)?|/zones/zone[0-9]+/(?:heating|cooling)"
_MODE: Final = re.compile(rf"^({_SIDE})/operationMode$")
_SETPOINT: Final = re.compile(
    rf"^({_SIDE})/(?:manualRoomSetpoint|temporaryRoomSetpoint|roomTempSetpoint)$"
)
_CIRCUIT_COOLING: Final = re.compile(rf"^{_CIRCUIT}/cooling$")
_ZONE_COOLING: Final = re.compile(r"^/zones/zone[0-9]+/cooling$")
_MANUAL: Final = "manualRoomSetpoint"
_TEMPORARY: Final = "temporaryRoomSetpoint"
_COOLING_SETPOINTS: Final = ("roomTempSetpoint", _MANUAL, _TEMPORARY)
# A circuit's cooling control type without room temperature control.
_COOLING_CONSTANT: Final = "constant"

type Rule = tuple[tuple[str, ...], tuple[str, ...]]


def is_side_mode(path: str) -> bool:
    """Whether a path is the operating mode of a side these rules follow."""
    return _MODE.fullmatch(path) is not None


def setpoint_gap_explanations(
    fresh: Callable[[str], object],
    reported: Collection[str],
    gaps: Iterable[str],
    *,
    icom: bool = False,
    last_mode: Callable[[str], object] | None = None,
) -> tuple[set[str], set[str]]:
    """#182: the setpoints whose absence the current modes explain, and the
    setpoints the current modes use.

    ``fresh`` gives the value of a current reading (None: none), ``reported``
    holds every path with a reading and ``gaps`` the parts missing now.
    ``last_mode`` gives, for an operating mode that is not current now, the
    value last read since the start (None: never read, or no longer
    offered): such a mode counts as unchanged, so a failed read neither
    explains a setpoint nor starts its grace period again.
    These rules only explain: a setpoint neither explained nor used counts
    as before, and a used one counts from its last explanation.

    - Heating side of a circuit or of a zone: ``manual`` uses the manual
      setpoint, ``auto`` the temporary one; ``off`` and a mode that is
      unknown, not reported or not read since the start use none.
    - A circuit in ``auto`` whose status is read for sure and is not
      heating (idle, cooling; ``circuit_season``) uses no temporary setpoint.
    - Cooling side of a zone: only ``manual`` uses a setpoint (the manual).
    - Cooling side of a circuit: only ``manual`` with room temperature
      control uses its setpoints; ``off``, ``auto``, ``on``, the control
      type ``constant`` and, as on the heating side, a cooling mode that is
      unknown, not reported or not read since the start use none.
    """
    roots = {
        match.group(1)
        for path in reported
        if path.endswith("/operationMode") and (match := _MODE.fullmatch(path))
    }
    roots.update(
        match.group(1) for path in gaps if (match := _SETPOINT.fullmatch(path))
    )
    explained: set[str] = set()
    required: set[str] = set()
    for root in roots:
        hidden, used = _side_rule(root, fresh, reported, icom=icom, last=last_mode)
        explained.update(f"{root}/{leaf}" for leaf in hidden)
        required.update(f"{root}/{leaf}" for leaf in used)
    return explained, required


def _side_rule(
    root: str,
    fresh: Callable[[str], object],
    reported: Collection[str],
    *,
    icom: bool,
    last: Callable[[str], object] | None = None,
) -> Rule:
    """The setpoints of one side its mode hides and the ones it uses."""
    path = f"{root}/operationMode"
    mode = fresh(path)
    if mode is None and last is not None:
        # Not current now: the mode last read since the start still holds.
        mode = last(path)
    if _CIRCUIT_COOLING.fullmatch(root):
        return _circuit_cooling_rule(root, mode, fresh)
    if mode == "manual":
        return (_TEMPORARY,), (_MANUAL,)
    if mode == "auto" and not _ZONE_COOLING.fullmatch(root):
        if root.startswith("/heatingCircuits/") and _not_heating(
            root, fresh, reported, icom=icom
        ):
            return (_MANUAL, _TEMPORARY), ()
        return (_MANUAL,), (_TEMPORARY,)
    # off, unknown, not reported or not read since the start; a zone's
    # cooling in auto.
    return (_MANUAL, _TEMPORARY), ()


def _circuit_cooling_rule(
    root: str, mode: object, fresh: Callable[[str], object]
) -> Rule:
    control = fresh(f"{root}/controlType")
    value = mode.lower() if isinstance(mode, str) else None
    constant = isinstance(control, str) and control.lower() == _COOLING_CONSTANT
    if value == "manual" and not constant:
        return (), _COOLING_SETPOINTS
    # off, auto, on, constant; unknown, not reported or not read since the
    # start (rule 1).
    return _COOLING_SETPOINTS, ()


def _not_heating(
    root: str,
    fresh: Callable[[str], object],
    reported: Collection[str],
    *,
    icom: bool,
) -> bool:
    """The circuit's status is read for sure and is not heating."""
    # Imported here: the season module reads the coordinator's snapshots.
    from .derived_activity import HEATING_SEASON, circuit_season

    su_wi = fresh(f"{root}/currentSuWiMode")
    if not isinstance(su_wi, str):
        return False
    path = f"{root}/heatCoolMode"
    heat_cool = fresh(path)
    if path in reported and not isinstance(heat_cool, str):
        return False
    season = circuit_season(su_wi, heat_cool, icom=icom)
    return season is not None and season != HEATING_SEASON
