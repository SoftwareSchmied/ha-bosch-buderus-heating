"""P17.2 (L-08): iCom systems on an EMS1 or CAN bus.

Older boilers and heat pumps behind an iCom gateway use paths and codes of
their own, chosen by the bus the gateway reports (``/system/bus``: ``EMS1_0``
or ``CAN``). These policies apply only to an iCom gateway on that bus
(``family_controls``); EMS2 systems and every other gateway keep theirs.

Every control appears only where the gateway reports the path as writable
with matching values or limits, is enabled by default (X67) and is read
fresh, sent once and read back on the iCom schedule. A changed temperature level is the
stored level itself (no temporary override). Expected, untested on a real
installation.

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from typing import Final

from .pointt import Resource
from .write_policies import EnumWritePolicy, NumberWritePolicy

# The buses with paths and codes of their own.
LEGACY_BUSES: Final = frozenset({"EMS1_0", "CAN"})
BUS_CAN: Final = "CAN"
BUS_EMS1: Final = "EMS1_0"
# P17b (P17.2 c): the summary alarm of a CAN system. Only the exact value
# "ON" is an active alarm: one fault without a code.
SUMMARY_ALARM_PATH: Final = "/systemStates/summaryAlarm"
SUMMARY_ALARM_ON: Final = "ON"
_TEXT: Final = frozenset({"stringValue"})
_NUMBERS: Final = frozenset({"floatValue", "integerValue"})

# P17b (P17.2 a, b, d, i, j, k): the further readings of a CAN system.
CAN_OUTDOOR_PATH: Final = "/system/sensors/outdoorTemperatures/t1"
COMPRESSOR_PATH: Final = "/systemStates/compressor"
APPLIANCE_TYPE_PATH: Final = "/system/appliance/type"
EXTRA_DHW_ACTIVE_SUFFIX: Final = "/extraDhw/activationStatus"
EXTRA_DHW_STOP_SUFFIX: Final = "/extraDhw/stopTemp"
EXTRA_DHW_TIME_SUFFIX: Final = "/extraDhw/time"
ACTIVE_DHW_PROGRAM_SUFFIX: Final = "/activeDhwTimeProgram"
DHW_PROGRAMS_SUFFIX: Final = "/dhwTimePrograms"
HOLIDAY_PERIOD_SUFFIX: Final = "/holidayMode/startStop"
HOLIDAY_ACTIVATED_SUFFIX: Final = "/holidayMode/activated"
_HEATING_CIRCUIT: Final = re.compile(r"/heatingCircuits/hc[1-9][0-9]{0,2}")
_DHW_CIRCUIT: Final = re.compile(r"/dhwCircuits/dhw[1-9][0-9]{0,2}")
# A program name as the gateway lists it; never a guessed one.
_PROGRAM_NAME: Final = re.compile(r"[A-Za-z0-9_]{1,32}")
EXTRA_DHW_ACTIVE: Final = re.compile(
    r"/dhwCircuits/dhw[1-9][0-9]{0,2}/extraDhw/activationStatus"
)
EXTRA_DHW_STOP: Final = re.compile(r"/dhwCircuits/dhw[1-9][0-9]{0,2}/extraDhw/stopTemp")
CAN_DHW_PROGRAM: Final = re.compile(
    r"/dhwCircuits/dhw[1-9][0-9]{0,2}/dhwTimePrograms/[A-Za-z0-9_]{1,32}"
)
ACTIVE_DHW_PROGRAM: Final = re.compile(
    r"/dhwCircuits/dhw[1-9][0-9]{0,2}/activeDhwTimeProgram"
)
CAN_HOLIDAY_PERIOD: Final = re.compile(
    r"/heatingCircuits/hc[1-9][0-9]{0,2}/holidayMode/startStop"
)


# Readings shown without a category, like the usual outdoor temperature.
PRIMARY_READINGS: Final = frozenset({CAN_OUTDOOR_PATH, COMPRESSOR_PATH})


def extra_dhw_active(resource: Resource) -> bool | None:
    """Whether extra hot water runs: "ON" on, "OFF" off; anything else
    unknown. N-11: deliberately more tolerant than the app, which takes only
    the exact upper-case "ON"/"OFF" and reads anything else as off: here any
    letter case and surrounding spaces count, and an unknown value stays
    unknown instead of off."""
    value = resource.value if resource.has_value else None
    if not isinstance(value, str):
        return None
    token = value.strip().casefold()
    return True if token == "on" else False if token == "off" else None


def can_discovery_reads(resources: Mapping[str, Resource]) -> tuple[str, ...]:
    """The paths a discovery reads once on an iCom gateway on a CAN bus.

    They lie outside the usual tree or are not always listed: the outdoor
    temperature, the compressor, the appliance type, per heating circuit
    its holiday and per hot water circuit the extra hot water, the active
    program and that program (by the name the gateway reports). Nothing
    is read on another bus; the caller checks the bus.
    """
    paths: list[str] = [CAN_OUTDOOR_PATH, COMPRESSOR_PATH, APPLIANCE_TYPE_PATH]
    for path in sorted(resources):
        if _HEATING_CIRCUIT.fullmatch(path):
            paths += (
                f"{path}{HOLIDAY_PERIOD_SUFFIX}",
                f"{path}{HOLIDAY_ACTIVATED_SUFFIX}",
            )
        elif _DHW_CIRCUIT.fullmatch(path):
            paths += (
                f"{path}{EXTRA_DHW_ACTIVE_SUFFIX}",
                f"{path}{EXTRA_DHW_STOP_SUFFIX}",
                f"{path}{EXTRA_DHW_TIME_SUFFIX}",
                f"{path}{ACTIVE_DHW_PROGRAM_SUFFIX}",
            )
            active = resources.get(f"{path}{ACTIVE_DHW_PROGRAM_SUFFIX}")
            program = active_program_path(
                f"{path}{ACTIVE_DHW_PROGRAM_SUFFIX}",
                active.value if active is not None else None,
            )
            if program is not None:
                paths.append(program)
    return tuple(paths)


def active_program_path(active_path: str, name: object) -> str | None:
    """The hot water program a CAN circuit's ``activeDhwTimeProgram``
    (`active_path`) names with `name`; None for another path or a name the
    gateway cannot report (never a guessed one)."""
    if (
        ACTIVE_DHW_PROGRAM.fullmatch(active_path) is None
        or not isinstance(name, str)
        or _PROGRAM_NAME.fullmatch(name) is None
    ):
        return None
    circuit = active_path.removesuffix(ACTIVE_DHW_PROGRAM_SUFFIX)
    return f"{circuit}{DHW_PROGRAMS_SUFFIX}/{name}"


# P17b (P17.2 l): the parts of a CAN system in the diagnostics.
_PARTS: Final = (
    ("outdoor_temperature", re.compile(re.escape(CAN_OUTDOOR_PATH))),
    ("compressor", re.compile(re.escape(COMPRESSOR_PATH))),
    ("appliance_type", re.compile(re.escape(APPLIANCE_TYPE_PATH))),
    ("summary_alarm", re.compile(re.escape(SUMMARY_ALARM_PATH))),
    ("extra_hot_water", re.compile(r"/dhwCircuits/[^/]+/extraDhw/[^/]+")),
    ("active_program", ACTIVE_DHW_PROGRAM),
    ("program", CAN_DHW_PROGRAM),
    ("holiday", re.compile(r"/heatingCircuits/[^/]+/holidayMode/[^/]+")),
)


def _entity_key(path: str) -> str:
    return path.strip("/").replace("/", ":")


def can_diagnostics(
    resources: Mapping[str, Resource], registered: Collection[str]
) -> dict[str, dict[str, int]]:
    """Per part of a CAN system: the paths read for it, those the gateway
    answered, those it did not, and the entities registered for them
    (`registered`: the unique IDs after the gateway). Counts only."""
    expected = (*can_discovery_reads(resources), SUMMARY_ALARM_PATH)
    keys = tuple(registered)
    result: dict[str, dict[str, int]] = {}
    for part, pattern in _PARTS:
        paths = [path for path in expected if pattern.fullmatch(path)]
        read = [path for path in paths if path in resources]
        result[part] = {
            "expected": len(paths),
            "read": len(read),
            "missing": len(paths) - len(read),
            "entities": sum(
                key == _entity_key(path) or key.startswith(f"{_entity_key(path)}:")
                for path in read
                for key in keys
            ),
        }
    return result


# The modes of a heating circuit. "heating_off" is shown, never offered.
EMS1_HC_MODES: Final = (
    "night",
    "day",
    "auto",
    "permanentlyFrost",
    "permanentlyLow",
    "permanentlyHigh",
)
CAN_HC_MODES: Final = ("exception", "normal", "automatic")
# The modes of hot water.
EMS1_DHW_MODES: Final = ("off", "on", "auto")
CAN_DHW_MODES: Final = ("Always_Off", "Always_On", "Automatic")
# The levels a CAN system activates for hot water.
CAN_DHW_ACTIVATED_LEVELS: Final = ("supersaver", "eco", "comfort")


def _mode(pattern: str, modes: tuple[str, ...]) -> EnumWritePolicy:
    return EnumWritePolicy(
        pattern,
        _TEXT,
        frozenset(modes),
        known_only=True,
    )


EMS1_HC_MODE_POLICY: Final = _mode(
    r"^/heatingCircuits/hc[0-9]+/operationMode$", EMS1_HC_MODES
)
CAN_HC_MODE_POLICY: Final = _mode(
    r"^/heatingCircuits/hc[0-9]+/operationMode$", CAN_HC_MODES
)
EMS1_DHW_MODE_POLICY: Final = _mode(
    r"^/dhwCircuits/dhw[0-9]+/operationMode$", EMS1_DHW_MODES
)
CAN_DHW_MODE_POLICY: Final = _mode(
    r"^/dhwCircuits/dhw[0-9]+/operationMode$", CAN_DHW_MODES
)
CAN_ACTIVATED_LEVEL_POLICY: Final = _mode(
    r"^/dhwCircuits/dhw[0-9]+/activatedTemperatureLevel$", CAN_DHW_ACTIVATED_LEVELS
)


def _level(pattern: str, *, enabled: bool = True) -> NumberWritePolicy:
    """A temperature level in °C with the limits and step the gateway
    reports; changing it changes the stored level."""
    return NumberWritePolicy(
        pattern,
        "C",
        0.5,
        enabled_by_default=enabled,
        live_step=True,
    )


# L-07: the levels of the permanent modes of an EMS1 circuit (frost, low,
# high), writable like day and night. Disabled by default where the circuit
# reports day or night as well; enabled where it reports neither (I194,
# ``permanent_levels_enabled``).
PERMANENT_HC_LEVELS: Final = ("frost", "low", "high")
# The temperature levels of a heating circuit on an EMS1 or CAN bus; each
# has a name of its own (``name_part_level_<level>``).
HC_LEVEL_NAMES: Final = ("day", "night", "normal", "exception", "frost", "low", "high")
# One policy per level.
HC_LEVEL_POLICIES: Final = {
    level: _level(
        rf"^/heatingCircuits/hc[0-9]+/temperatureLevels/{level}$",
        enabled=level not in PERMANENT_HC_LEVELS,
    )
    for level in HC_LEVEL_NAMES
}
EMS1_HC_LEVELS: Final = ("day", "night", "frost", "low", "high")
CAN_HC_LEVELS: Final = ("normal", "exception")

# I194: a heating circuit level by circuit and name, in any letter case.
_HC_LEVEL: Final = re.compile(
    r"(/heatingCircuits/hc[0-9]+)/temperatureLevels/([^/]+)", re.IGNORECASE
)
_DAY_NIGHT: Final = frozenset({"day", "night"})
# The list of the temperature levels of a heating circuit.
_HC_LEVEL_LIST: Final = re.compile(
    r"/heatingCircuits/hc[0-9]+/temperatureLevels", re.IGNORECASE
)


def reported_levels(*sources: Mapping[str, Resource]) -> frozenset[str]:
    """I194: the heating circuit levels the plant reports, for
    ``permanent_levels_enabled``.

    The levels among the discovered resources and those the list of a
    circuit's levels (``hcN/temperatureLevels``) names. A level the list
    names counts even while its own reading failed or is not current, so a
    failed read of day never enables frost, low and high.
    """
    found: set[str] = set()
    for source in sources:
        for path, resource in source.items():
            if _HC_LEVEL.fullmatch(path) is not None:
                found.add(path)
            elif _HC_LEVEL_LIST.fullmatch(path) is not None:
                found.update(reference.path for reference in resource.references)
    return frozenset(found)


def permanent_levels_enabled(path: str, paths: Iterable[str]) -> bool:
    """I194: whether the levels of the permanent modes (frost, low, high) of
    the heating circuit of `path` are enabled by default.

    Only where that circuit itself lists neither day nor night among its
    temperature levels (for example a controller FW100 with high, low and
    frost alone): then they are its only levels. Each circuit decides by its
    own levels; the letter case of the path does not matter.
    """
    match = _HC_LEVEL.fullmatch(path)
    if match is None:
        return False
    circuit = match[1].casefold()
    return not any(
        (other := _HC_LEVEL.fullmatch(item)) is not None
        and other[1].casefold() == circuit
        and other[2].casefold() in _DAY_NIGHT
        for item in paths
    )


# L-14: the hot water levels of an EMS1 system ("on" and, where reported,
# "off"), with the gateway's limits and step, enabled like day and night.
EMS1_DHW_LEVEL_POLICIES: Final = {
    level: _level(rf"^/dhwCircuits/dhw[0-9]+/temperatureLevels/{level}$")
    for level in ("on", "off")
}
# The hot water levels of a CAN system (any level the gateway lists).
CAN_DHW_LEVEL_POLICY: Final = _level(r"^/dhwCircuits/dhw[0-9]+/dhwSpLevels/[^/]+$")
# Extra hot water of a CAN system in whole hours; 0 ends it. The state
# (activationStatus) and the stop temperature are readings only.
EXTRA_DHW_HOURS: Final = frozenset({"h", "hour", "hours", ""})
CAN_EXTRA_DHW_POLICY: Final = NumberWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/extraDhw/time$",
    "h",
    1.0,
    wire_integer=True,
    accepted_units=EXTRA_DHW_HOURS,
    ui_unit_override="h",
    plausible_range=(0.0, 48.0),
    resource_types=_NUMBERS,
)
# R-07: the active hot water program of a CAN system, chosen among the names
# the gateway allows (at least two), like the app; read fresh, sent once and
# read back. Expected, untested on a real installation.
CAN_ACTIVE_DHW_PROGRAM_POLICY: Final = EnumWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/activeDhwTimeProgram$",
    _TEXT,
    frozenset(),
    min_options=2,
    current_required=True,
    ignored_options=frozenset({""}),
)
