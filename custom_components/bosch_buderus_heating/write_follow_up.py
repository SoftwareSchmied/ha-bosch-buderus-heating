"""Readings to read again shortly after a confirmed write (P03.4, P03.6).

A change of a heating circuit's mode, room setpoint (heating or cooling
side) or summer/winter switching changes readings the heating system
derives from it (the active setpoint, the season mode, the program mode and,
with a variable tariff, its status); they are read once
about five seconds later instead of with their group. With a variable tariff
in use, a new mode other than manual heating and a tariff status other than
off, they are read exactly once more about ten seconds after that first
reading came in, when Home Assistant allows the next requested refresh. A
planned regeneration of a water softener reads the time until the next one
again. A hot water boost reads the thermal disinfection mode again and a new
hot water mode the learning week (L-33, L-34). L-15: a confirmed change of a
hot water circuit's mode, temperature level, boost, boost temperature or
boost duration reads the readings derived from it once (the active level,
the current setpoint, the remaining boost time and the hot water status of
a variable tariff); with a variable tariff in use and its hot water status
not off, once more like a heating circuit's mode. A changed release of time
program B (L-12) reads the circuit's active program again. R-04: the energy
price reminder of a hybrid plant reads its date again. R-07: a switch of the
active hot water program of a CAN system reads the program now active once
(``program_after_switch``), in the same request as the name again, so a
lone failure of the program read fails no cycle. Only discovered paths are
read, and that program; pure logic without Home Assistant imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .legacy_bus_controls import ACTIVE_DHW_PROGRAM, active_program_path
from .pointt.models import Resource
from .switch_programs import is_switch_program_path

# The second reading after a mode change with a variable tariff in use. Home
# Assistant runs a requested refresh at most once in ten seconds (the cooldown
# of its refresh requests); an earlier request only waits for that cooldown.
SECOND_PASS_DELAY: Final = 10.0

_CIRCUIT_CHANGE = re.compile(
    r"^(/heatingCircuits/hc[0-9]+)/"
    r"(operationMode|cooling/operationMode|manualRoomSetpoint|temporaryRoomSetpoint"
    # X94: the cooling targets the climate writes on the cooling side.
    r"|cooling/roomTempSetpoint|cooling/temperatureLevels/on"
    # P91: the summer/winter switching (the climate's off on some circuits).
    r"|suWiSwitchMode)$"
)
_CIRCUIT_READINGS: Final = (
    "currentRoomSetpoint",
    "heatCoolMode",
    "currentSuWiMode",
    "switchProgramMode",
    "activeSwitchProgram",
    "operationMode",
    "manualRoomSetpoint",
    "temporaryRoomSetpoint",
)
TARIFF_ID_PATH: Final = "/system/variableTariff/tariffId"
TARIFF_STATUS_PATH: Final = "/system/variableTariff/ch/status"
TARIFF_OPTIMIZATION_PATH: Final = "/system/variableTariff/ch/optimization"
_REMINDER_ENABLE: Final = "/heatSources/hybrid/reminderEnable"
_REMINDER_DATE: Final = "/heatSources/hybrid/reminderDate"
_SOFTENER_PLAN = re.compile(r"^(/swCircuits/[^/]+/regeneration)/singleRegAppoint$")
# L-33: a hot water boost (charge) reads the thermal disinfection mode again;
# L-34: a new hot water mode reads the learning week (of the smart mode).
_DHW_CHANGE = re.compile(
    r"^(/dhwCircuits/dhw[0-9]+)/"
    r"(charge|operationMode|temperatureLevels/[^/]+|singleChargeSetpoint"
    r"|chargeDuration)$"
)
_DHW_READINGS: Final = {"charge": "tdMode", "operationMode": "learningWeek"}
# L-15: the readings of the circuit that follow every hot water change.
_DHW_DERIVED: Final = (
    "currentTemperatureLevel",
    "currentSetpoint",
    "chargeRemainingTime",
)
DHW_TARIFF_STATUS_PATH: Final = "/system/variableTariff/dhw/status"
# L-12: the release of time program B may change the active program.
_PROGRAM_B_RELEASE = re.compile(r"^(/heatingCircuits/hc[0-9]+)/switchPrograms/enableB$")


def after_write_paths(path: str) -> tuple[str, ...]:
    """The readings to read again after a confirmed write of ``path``;
    empty for every other path."""
    if (match := _CIRCUIT_CHANGE.fullmatch(path)) is not None:
        root = match.group(1)
        return (
            *(f"{root}/{leaf}" for leaf in _CIRCUIT_READINGS),
            TARIFF_STATUS_PATH,
            TARIFF_OPTIMIZATION_PATH,
        )
    if (match := _SOFTENER_PLAN.fullmatch(path)) is not None:
        return (f"{match.group(1)}/timeUntilNext",)
    if (match := _DHW_CHANGE.fullmatch(path)) is not None:
        root, leaf = match.group(1), match.group(2)
        own = _DHW_READINGS.get(leaf)
        return (
            *((f"{root}/{own}",) if own is not None else ()),
            *(f"{root}/{item}" for item in _DHW_DERIVED),
            DHW_TARIFF_STATUS_PATH,
        )
    if (match := _PROGRAM_B_RELEASE.fullmatch(path)) is not None:
        return (f"{match.group(1)}/activeSwitchProgram",)
    if path == _REMINDER_ENABLE:
        return (_REMINDER_DATE,)
    if is_program_switch(path):
        # R-07: the name once more, with the program it names (the caller).
        return (path,)
    return ()


def is_program_switch(path: str) -> bool:
    """R-07: a switch of the active hot water program of a CAN circuit."""
    return ACTIVE_DHW_PROGRAM.fullmatch(path) is not None


def program_after_switch(
    path: str, confirmed: Resource, before: Resource | None
) -> str | None:
    """R-07: the hot water program a confirmed switch of a CAN circuit's
    ``activeDhwTimeProgram`` (`path`) made active, to be read once.

    Only the name the gateway answered with, when it lists that name (the
    names of the answer, else those reported before the switch) and it is a
    program name it can report; None for any other path or name.
    """
    if not is_program_switch(path) or not confirmed.has_value:
        return None
    name = confirmed.value
    listed = confirmed.metadata.allowed_values or (
        before.metadata.allowed_values if before is not None else ()
    )
    if not isinstance(name, str) or name not in listed:
        return None
    program = active_program_path(path, name)
    return program if program is not None and is_switch_program_path(program) else None


def second_pass_candidate(path: str, value: object) -> bool:
    """A mode change that may need the second reading: any new mode of a
    circuit except manual heating (manual cooling counts); L-15 every hot
    water change of ``after_write_paths``."""
    if _DHW_CHANGE.fullmatch(path) is not None:
        return True
    match = _CIRCUIT_CHANGE.fullmatch(path)
    if match is None or not match.group(2).endswith("operationMode"):
        return False
    return match.group(2) == "cooling/operationMode" or value != "manual"


def second_pass_status_path(path: str) -> str:
    """The tariff status that decides about the second reading of a change:
    the hot water one for a hot water change (L-15), else the heating
    circuit one."""
    if _DHW_CHANGE.fullmatch(path) is not None:
        return DHW_TARIFF_STATUS_PATH
    return TARIFF_STATUS_PATH


def second_pass_due(
    readings: Mapping[str, Resource | None], status_path: str = TARIFF_STATUS_PATH
) -> bool:
    """A variable tariff is in use (a tariff ID) and its status (of the
    heating circuits, or ``status_path``) is reported and not off."""
    tariff = readings.get(TARIFF_ID_PATH)
    status = readings.get(status_path)
    return (
        tariff is not None
        and isinstance(tariff.value, str)
        and bool(tariff.value.strip())
        and status is not None
        and isinstance(status.value, str)
        and bool(status.value.strip())
        and status.value.strip().casefold() != "off"
    )


@dataclass(slots=True)
class SecondPass:
    """The second reading a mode change may need, once its first came in."""

    paths: tuple[str, ...]
    # The first reading was requested (its timer fired).
    armed: bool = False
    # L-15: the tariff status that decides about it.
    status_path: str = TARIFF_STATUS_PATH
