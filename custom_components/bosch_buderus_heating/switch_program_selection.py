"""Z1: selecting the active weekly program (A or B) of an EMS/iCom circuit.

``/heatingCircuits/hcN/activeSwitchProgram`` (and, P06.7, the hot water
circuit's ``/dhwCircuits/dhwN/activeSwitchProgram`` where the gateway
reports it) is offered as a selection with every value the gateway allows
(``allowedValues``), the current one among them, and at least two of them. A
program ``A`` or ``B`` is offered only when it has been read as a program (type
``switchProgram``), the current one also without (S-10, selecting it is
refused); a further value, such as ``HP_OPTIMIZED`` (no time program), is
offered as it is reported and selected without reading a program. The
gateway runs the selected program on its own, so its form is checked only
for showing and changing it (``switch_programs``). A gateway with one value
gets no selection. The program type (``switchProgramMode``, its own confirmed
step in the schedule dialog, P06.6) and the program names are never written
here.

Pure: no Home Assistant import.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .pointt.models import JsonScalar, Resource
from .write_policies import EnumWritePolicy

ACTIVE_PATTERN: Final = (
    r"^/(?:heatingCircuits/hc|dhwCircuits/dhw)[1-9][0-9]?/activeSwitchProgram$"
)
PROGRAMS: Final = ("A", "B")
# The refusal token (and error text) of a program that cannot be read.
PROGRAM_NOT_READABLE: Final = "switch_program_not_readable"


def is_active_program_path(path: str) -> bool:
    return re.fullmatch(ACTIVE_PATTERN, path) is not None


def program_path(path: str, program: str) -> str:
    """The program a selection value names, e.g. ``.../switchPrograms/B``."""
    return f"{path.removesuffix('/activeSwitchProgram')}/switchPrograms/{program}"


def name_path(path: str, program: str) -> str | None:
    """The name of a heating circuit's program; a hot water circuit's
    programs have no names (P06.7)."""
    if not path.startswith("/heatingCircuits/"):
        return None
    return f"{path.removesuffix('/activeSwitchProgram')}/switchPrograms/name{program}"


def is_dhw_selection(path: str) -> bool:
    """P06.7: the selection of a hot water circuit."""
    return path.startswith("/dhwCircuits/")


def program_readable(
    path: str, program: object, readings: Mapping[str, Resource]
) -> bool:
    """Whether the program ``program`` has been read as a program."""
    if not isinstance(program, str) or program not in PROGRAMS:
        return False
    resource = readings.get(program_path(path, program))
    return (
        resource is not None
        and resource.metadata.resource_type == "switchProgram"
        and not resource.references
    )


def _value_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """Never select a program without a current, valid reading; a further
    value the gateway allows (no program behind it) needs none."""
    if value not in PROGRAMS or program_readable(resource.path, value, related):
        return None
    return PROGRAM_NOT_READABLE


ACTIVE_SWITCH_PROGRAM_POLICY: Final = EnumWritePolicy(
    ACTIVE_PATTERN,
    frozenset({"stringValue"}),
    frozenset(PROGRAMS),
    # P06.1: every value the gateway allows, like the app.
    known_only=False,
    options_rule="any",
    min_options=2,
    current_required=True,
    value_check=_value_check,
)


def offered_programs(
    options: tuple[str, ...], path: str, readings: Mapping[str, Resource]
) -> tuple[str, ...]:
    """The advertised values of an eligible selection: ``A`` and ``B`` first,
    then every further value in alphabetical order, at least two of them.

    S-10: a program A/B that has not been read as a program is left out;
    the other values stay. The current program stays as the current value
    even when it cannot be read; selecting it is refused (``_value_check``).
    """
    current = readings.get(path)
    active = current.value if current is not None and current.has_value else None
    programs = tuple(
        program
        for program in PROGRAMS
        if program in options
        and (program == active or program_readable(path, program, readings))
    )
    further = sorted(
        {
            value
            for value in options
            if value not in PROGRAMS and value and value.isprintable()
        }
    )
    offered = (*programs, *further)
    return offered if len(offered) >= 2 else ()


def is_program(value: object) -> bool:
    """Whether a selection value names a weekly program (A or B)."""
    return isinstance(value, str) and value in PROGRAMS


def further_value_active(active: Resource | None) -> bool:
    """Whether a reading of ``activeSwitchProgram`` holds a text value other
    than the programs A and B (such as ``HP_OPTIMIZED``): then neither
    program runs."""
    return (
        active is not None
        and active.has_value
        and isinstance(active.value, str)
        and bool(active.value)
        and active.value not in PROGRAMS
    )


def program_name(resource: Resource | None) -> str | None:
    """A program name the gateway reports (``switchPrograms/nameA``), if set.

    TP-05: decoded as its ``valueConfig`` says (a Base64 name is shown as
    text); a name that cannot be decoded is not shown.
    """
    # Imported here: the write policies import this module.
    from .program_names import display_name

    return display_name(resource)
