"""L-05: further cases in which a heating circuit counts as off.

The calculated activity of a heating circuit (``derived_activity``) is
``off`` while the circuit's mode is off, its summer/winter status is off or
an iCom circuit is switched off with 0. Like the app, the heating side also
counts as off while the circuit

- runs in the mode manual with its manual setpoint (or in the mode auto with
  its temporary setpoint) on the "off" entry of the state list the gateway
  reports for that value (``setpoint_off.declared_off``);
- runs in the mode auto and the point of its active time program in effect
  now is "off" (a level "off" or a switched-off temperature "0.0"), on the
  clock of the gateway's time zone;
- follows a holiday now whose heating mode is "off" (any case): a holiday
  slot of an iCom gateway (``holiday_off``) or a holiday period of the
  holiday list.

None of these applies while the circuit idles (its season is idle); the
setpoint and program rules apply to the heating side only, the holiday rule
also while it cools. A reading that is not current never counts. The app's
rules for a MID controller are left out. Expected, untested on a real
installation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from .derived_inputs import Trace, read
from .setpoint_off import declared_off, setpoint_of_mode
from .switch_program_selection import further_value_active, program_path
from .switch_programs import assess_switch_program, is_level_key

if TYPE_CHECKING:
    from datetime import datetime

    from .coordinator import BoschBuderusDataUpdateCoordinator
    from .pointt import Resource

_AUTO: Final = "auto"
_OFF: Final = "off"
COOLING_SEASON: Final = "cooling"
IDLE_SEASON: Final = "idle"


def _setpoint_off(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    mode: object,
    trace: Trace,
) -> bool:
    path = setpoint_of_mode(root, mode)
    setpoint = read(coordinator, path) if path is not None else None
    if setpoint is None or setpoint.resource is None:
        return False
    if not declared_off(setpoint.resource):
        return False
    trace.note(setpoint)
    return True


def point_off(level: object) -> bool:
    """A point of a time program that switches off: the level "off" (any
    case) or a switched-off temperature (0)."""
    if not isinstance(level, str):
        return False
    text = level.strip()
    if text.casefold() == _OFF:
        return True
    if is_level_key(text):
        return False
    try:
        return float(text) == 0.0
    except ValueError:
        return False


def _program_clock(coordinator: BoschBuderusDataUpdateCoordinator) -> datetime:
    from homeassistant.util import dt as dt_util

    from .holidays import holiday_timezone

    zone = holiday_timezone(
        coordinator.resources,
        dt_util.get_default_time_zone(),
        timezones=getattr(coordinator, "holiday_timezones", None),
    )
    return dt_util.utcnow().astimezone(zone)


def _program_off(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    trace: Trace,
) -> bool:
    active = read(coordinator, root + "/activeSwitchProgram")
    if (
        active is None
        or active.resource is None
        or not isinstance(active.value, str)
        or not active.value.strip()
        or further_value_active(active.resource)
    ):
        return False
    program = read(
        coordinator, program_path(root + "/activeSwitchProgram", active.value.strip())
    )
    if program is None or program.resource is None:
        return False
    assessment = assess_switch_program(program.resource)
    if not assessment.supported:
        return False
    now = _program_clock(coordinator)
    if not point_off(
        assessment.active_level(now.weekday(), now.hour * 60 + now.minute)
    ):
        return False
    trace.note(active)
    trace.note(program)
    return True


def _holiday_off(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    trace: Trace,
) -> bool:
    from . import holiday_off

    def reader(path: str) -> Resource | None:
        found = read(coordinator, path)
        return found.resource if found is not None else None

    if holiday_off.holiday_off(root, reader) is True:
        trace.note(read(coordinator, root + holiday_off.ACTIVATED_SUFFIX))
        return True
    return _listed_holiday_off(coordinator, root)


def _listed_holiday_off(
    coordinator: BoschBuderusDataUpdateCoordinator, root: str
) -> bool:
    """A holiday of the holiday list applies to the circuit now and names the
    heating mode "off"."""
    resources_of = getattr(coordinator, "displayed_holiday_resources", None)
    if not callable(resources_of):
        return False
    from homeassistant.util import dt as dt_util

    from .holidays import circuit_holiday_state

    now_of = getattr(coordinator, "holiday_now", None)
    holiday = circuit_holiday_state(
        resources_of(),
        root.rsplit("/", 1)[-1],
        fallback_timezone=dt_util.get_default_time_zone(),
        timezones=getattr(coordinator, "holiday_timezones", None),
        gateway_now=now_of() if callable(now_of) else None,
    )
    values = holiday.period.write_values if holiday.period is not None else None
    mode = values.heating_mode if values is not None else None
    return (
        holiday.active is True
        and isinstance(mode, str)
        and mode.strip().casefold() == _OFF
    )


def circuit_off(
    coordinator: BoschBuderusDataUpdateCoordinator,
    root: str,
    mode: object,
    season: str | None,
    trace: Trace,
) -> bool:
    """Whether one of the cases above applies to the circuit now (``mode``:
    its operating mode; ``season``: its season, None while unclear)."""
    if season == IDLE_SEASON:
        return False
    if season != COOLING_SEASON and (
        _setpoint_off(coordinator, root, mode, trace)
        or (mode == _AUTO and _program_off(coordinator, root, trace))
    ):
        return True
    return _holiday_off(coordinator, root, trace)
