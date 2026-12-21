"""Write policies of air conditioners on a PointT gateway (``airConditioning``).

Pure data without Home Assistant imports, like ``write_policies``. The
generic write registry (``writes``) lists these policies, so every write goes
through the same validated transaction: fresh reading, exactly one PUT,
read-back, no retry. The paths exist only on air-conditioner gateways
(``deviceType`` ``rac``), never on a heating gateway.

The rules describe the expected behaviour of the unit; nothing here is
confirmed on a real installation yet.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace
from typing import Final

from .pointt import Resource
from .pointt.models import JsonScalar
from .write_policies import EnumWritePolicy, NumberWritePolicy

BASE: Final = "/airConditioning"
AC_CONTROL: Final = f"{BASE}/acControl"
OPERATION_MODE: Final = f"{BASE}/operationMode"
TEMPERATURE_SETPOINT: Final = f"{BASE}/temperatureSetpoint"
ROOM_TEMPERATURE: Final = f"{BASE}/roomTemperature"
FAN_SPEED: Final = f"{BASE}/fanSpeed"
AIR_FLOW_VERTICAL: Final = f"{BASE}/airFlowVertical"
AIR_FLOW_HORIZONTAL: Final = f"{BASE}/airFlowHorizontal"
QUICK_AIR_FLOWS: Final = f"{BASE}/quickAirFlows"
ECO_MODE: Final = f"{BASE}/ecoMode"
FULL_POWER_MODE: Final = f"{BASE}/fullPowerMode"
SLEEP_MODE: Final = f"{BASE}/sleepMode"
SETBACK_MODE: Final = f"{BASE}/setbackMode"
AIR_PURIFICATION_MODE: Final = f"{BASE}/airPurificationMode"
TIMER_ON: Final = f"{BASE}/timers/on"
TIMER_OFF: Final = f"{BASE}/timers/off"
SCHEDULE_BASE: Final = f"{BASE}/switchPrograms"
SCHEDULE_ENABLED: Final = f"{BASE}/switchPrograms/enabled"
ACTIVE_PROGRAM: Final = f"{BASE}/switchPrograms/activeProgram"
SCHEDULE_CONFIGURATION: Final = f"{BASE}/switchPrograms/configuration"
TEMPORARY_SETTING: Final = f"{BASE}/switchPrograms/temporarySetting/enabled"
STANDARD_FUNCTIONS: Final = f"{BASE}/standardFunctions"
ADVANCED_FUNCTIONS: Final = f"{BASE}/advancedFunctions"
SCHEDULE_LIST: Final = f"{BASE}/switchPrograms/list"
PV_ENABLE: Final = "/pv/enable"
PV_LIST: Final = "/pv/list"
# R-25: the state of the solar commissioning (pairing with an inverter), shown
# only. Its settings (``params``, with address and port of the inverter) and
# ``inverterInfo`` are never read; the pairing is set up in the app.
PV_COMMISSIONING_STATE: Final = "/pv/commissioning/state"
PV_COMMISSIONING_ENABLE: Final = "/pv/commissioning/enable"
PV_COMMISSIONING_PATHS: Final = (PV_COMMISSIONING_STATE, PV_COMMISSIONING_ENABLE)

# The extra functions switched over PointT, one path each; the path
# is never put together from a free name (only these five).
ADVANCED_FUNCTION_PATHS: Final = (
    FULL_POWER_MODE,
    SLEEP_MODE,
    SETBACK_MODE,
    AIR_PURIFICATION_MODE,
    ECO_MODE,
)

# The functions ``standardFunctions`` lists.
STANDARD_FUNCTION_PATHS: Final = frozenset(
    {
        AC_CONTROL,
        OPERATION_MODE,
        TEMPERATURE_SETPOINT,
        FAN_SPEED,
        AIR_FLOW_VERTICAL,
        AIR_FLOW_HORIZONTAL,
        QUICK_AIR_FLOWS,
    }
)

STRING_TYPES: Final = frozenset({"stringValue"})
# RAC-D12: an empty value of the louvres is "none" in the apps.
NO_SETTING: Final = frozenset({""})
ON_OFF: Final = frozenset({"on", "off"})
OPERATION_MODES: Final = frozenset({"auto", "cool", "heat", "dry", "fanOnly"})
# These modes are not allowed while the unit runs on solar power.
PV_BLOCKED_MODES: Final = frozenset({"auto", "heat"})
FAN_SPEEDS: Final = frozenset({"auto", "quiet", "low", "mid", "high", "turbo"})
VERTICAL_AIR_FLOWS: Final = frozenset(
    {"on", "off", "auto", "swing", *(f"angle{index}" for index in range(1, 6))}
)
HORIZONTAL_AIR_FLOWS: Final = frozenset(
    {"on", "off", "auto", "swing", "left", "center", "right", "wide", "ultraWide"}
    | {"fixed"}
)
QUICK_AIR_FLOW_VALUES: Final = frozenset(
    {"on", "off"}
    | {
        f"{row}{column}"
        for row in ("top", "bottom")
        for column in ("Left", "Center", "Right")
    }
)
# The program number is the last character of its ID.
PROGRAM_IDS: Final = frozenset(f"program{index}" for index in range(1, 10))
# RAC-D16: the programs the apps read and show (the unit has two).
READ_PROGRAM_IDS: Final = ("program1", "program2")

# S-40: the range of a room unit's setpoint where the unit reports no limits;
# reported limits are used as they are (a reported minimum or maximum alone
# replaces its own end of this range).
PLAUSIBLE_SETPOINT_C: Final = (10.0, 40.0)
# Timers are set in steps of 30 minutes.
TIMER_STEP_MIN: Final = 30.0
# A running timer counts down between the PUT and the read-back.
TIMER_READ_BACK_TOLERANCE_MIN: Final = 2.0

# Refusal tokens; each is the translation key of the error shown.
PV_MODE_BLOCKED: Final = "aircon_pv_mode_blocked"
VALUE_NOT_ALLOWED: Final = "aircon_value_not_allowed"


def _reading(related: Mapping[str, Resource], path: str) -> object:
    resource = related.get(path)
    return resource.value if resource is not None and resource.has_value else None


def operation_mode_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """A mode change is refused for auto and heat while solar operation is
    on. RAC-D06: like the apps, the mode is also sent to a switched-off unit
    (the climate entity switches the unit on afterwards, see
    ``AirconClimate.async_set_hvac_mode``).

    A unit with a solar state whose reading the write could not get is
    refused before this check (``AirconCoordinator.async_write``)."""
    if value in PV_BLOCKED_MODES and _reading(related, PV_ENABLE) == "on":
        return PV_MODE_BLOCKED
    return None


def setpoint_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """A room temperature in Celsius within the reported limits, in whole
    degrees.

    S-40: the fixed range applies only where the unit reports no limit
    (``setpoint_range``). RAC-D14: the apps send whole degrees only (they do
    not read the unit's step); a reported finer step does not allow half
    degrees here either."""
    low, high = setpoint_range(resource)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not low <= value <= high
        or not float(value).is_integer()
    ):
        return VALUE_NOT_ALLOWED
    return None


def setpoint_range(resource: Resource) -> tuple[float, float]:
    """S-40: the reported minimum and maximum; the fixed range only for an end
    the unit does not report."""
    low, high = PLAUSIBLE_SETPOINT_C
    minimum, maximum = resource.metadata.minimum, resource.metadata.maximum
    return (
        float(minimum) if minimum is not None and math.isfinite(minimum) else low,
        float(maximum) if maximum is not None and math.isfinite(maximum) else high,
    )


def timer_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """0 stops a timer; any other value lies on the 30-minute grid counted
    from the reported minimum."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return VALUE_NOT_ALLOWED
    if value == 0:
        return None
    minimum = resource.metadata.minimum
    if minimum is None:
        return VALUE_NOT_ALLOWED
    ticks = (value - minimum) / TIMER_STEP_MIN
    if not math.isclose(ticks, round(ticks), abs_tol=1e-7):
        return VALUE_NOT_ALLOWED
    return None


def timer_confirmed(read: object, requested: JsonScalar) -> bool:
    """A running timer has counted down a little by the read-back."""
    if (
        isinstance(read, bool)
        or not isinstance(read, int | float)
        or isinstance(requested, bool)
        or not isinstance(requested, int | float)
    ):
        return False
    if requested == 0:
        return bool(read == 0)
    return requested - TIMER_READ_BACK_TOLERANCE_MIN <= read <= requested


def temporary_setting_check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """A temporary change of the schedule can only be ended."""
    return None if value == "off" else VALUE_NOT_ALLOWED


def _switch(path: str) -> EnumWritePolicy:
    return EnumWritePolicy(
        f"^{path}$",
        STRING_TYPES,
        ON_OFF,
        known_only=True,
        on_value="on",
        off_value="off",
        min_options=2,
    )


AC_CONTROL_POLICY: Final = _switch(AC_CONTROL)
# P17.7 (L-76): solar operation, only where the unit reports it as writable.
# /pv/enable also exists on heating gateways with a PV module, so this
# policy is chosen only for an air conditioner (``family_controls``, family
# "rac") and never by its path alone. Expected, untested on a real unit.
# Exactly the values on and off. X67: it stays disabled by default, the
# other controls of the unit are enabled.
AIRCON_PV_POLICY: Final = replace(
    _switch(PV_ENABLE), options_rule="exact", enabled_by_default=False
)
ADVANCED_FUNCTION_POLICIES: Final = {
    path: _switch(path) for path in ADVANCED_FUNCTION_PATHS
}
SCHEDULE_ENABLED_POLICY: Final = _switch(SCHEDULE_ENABLED)
OPERATION_MODE_POLICY: Final = EnumWritePolicy(
    f"^{OPERATION_MODE}$",
    STRING_TYPES,
    OPERATION_MODES,
    known_only=True,
    value_check=operation_mode_check,
)
FAN_SPEED_POLICY: Final = EnumWritePolicy(
    f"^{FAN_SPEED}$", STRING_TYPES, FAN_SPEEDS, known_only=True, min_options=2
)
AIR_FLOW_VERTICAL_POLICY: Final = EnumWritePolicy(
    f"^{AIR_FLOW_VERTICAL}$",
    STRING_TYPES,
    VERTICAL_AIR_FLOWS,
    known_only=True,
    min_options=2,
    # RAC-D12: "" is the "none" of the apps, never an option to write.
    ignored_options=NO_SETTING,
)
AIR_FLOW_HORIZONTAL_POLICY: Final = EnumWritePolicy(
    f"^{AIR_FLOW_HORIZONTAL}$",
    STRING_TYPES,
    HORIZONTAL_AIR_FLOWS,
    known_only=True,
    min_options=2,
    # RAC-D12: "" is the "none" of the apps, never an option to write.
    ignored_options=NO_SETTING,
)
QUICK_AIR_FLOWS_POLICY: Final = EnumWritePolicy(
    f"^{QUICK_AIR_FLOWS}$",
    STRING_TYPES,
    QUICK_AIR_FLOW_VALUES,
    known_only=True,
    min_options=2,
    # RAC-D12: "" is the "none" of the apps, never an option to write.
    ignored_options=NO_SETTING,
)
ACTIVE_PROGRAM_POLICY: Final = EnumWritePolicy(
    f"^{ACTIVE_PROGRAM}$",
    STRING_TYPES,
    PROGRAM_IDS,
    known_only=True,
    min_options=2,
)
TEMPORARY_SETTING_POLICY: Final = EnumWritePolicy(
    f"^{TEMPORARY_SETTING}$",
    STRING_TYPES,
    ON_OFF,
    known_only=True,
    value_check=temporary_setting_check,
)
# RAC-D09/D10: like the apps, a setpoint or timer without a unit counts in
# degrees Celsius or minutes; a reported other unit still gives no control.
SETPOINT_UNITS: Final = frozenset({"", "C"})
TIMER_UNITS: Final = frozenset({"", "m", "min", "mins", "minutes"})
SETPOINT_POLICY: Final = NumberWritePolicy(
    f"^{TEMPERATURE_SETPOINT}$",
    "C",
    1.0,
    accepted_units=SETPOINT_UNITS,
    strict_grid=True,
    create_entity=False,
    value_check=setpoint_check,
)
TIMER_POLICY: Final = NumberWritePolicy(
    rf"^{BASE}/timers/(?:on|off)$",
    "mins",
    TIMER_STEP_MIN,
    accepted_units=TIMER_UNITS,
    sentinel_value=0.0,
    value_check=timer_check,
    confirm_if=timer_confirmed,
)

AIRCON_ENUM_POLICIES: Final[tuple[EnumWritePolicy, ...]] = (
    AC_CONTROL_POLICY,
    OPERATION_MODE_POLICY,
    FAN_SPEED_POLICY,
    AIR_FLOW_VERTICAL_POLICY,
    AIR_FLOW_HORIZONTAL_POLICY,
    QUICK_AIR_FLOWS_POLICY,
    *ADVANCED_FUNCTION_POLICIES.values(),
    SCHEDULE_ENABLED_POLICY,
    ACTIVE_PROGRAM_POLICY,
    TEMPORARY_SETTING_POLICY,
)
AIRCON_NUMBER_POLICIES: Final[tuple[NumberWritePolicy, ...]] = (
    SETPOINT_POLICY,
    TIMER_POLICY,
)

# What a write reads together with its own path right before the PUT and
# needs: a unit with a solar state that cannot be read now gets no mode change.
WRITE_GUARDS: Final[Mapping[str, tuple[str, ...]]] = {
    OPERATION_MODE: (PV_ENABLE,),
}
# What a write reads along without needing it (RAC-D06: the on/off state, so
# the climate entity knows whether to switch the unit on after a mode; like
# the apps, a mode change is never refused because of it).
WRITE_READ_ALONG: Final[Mapping[str, tuple[str, ...]]] = {
    OPERATION_MODE: (AC_CONTROL,),
}

# #187: the functions each list carries, as the apps read them: the apps
# never read one of these paths on its own, they take value, unit, limits,
# options and writability from the list's references (some units refuse the
# single reading with 403). A function the readable list does not name is not
# offered by the unit.
#
# RAC-D17/D01: the schedule state and the solar state come from their lists as
# well (``switchPrograms/list``, ``/pv/list``); these two lists do not
# decide which functions the unit offers (``OFFERING_LISTS``): a member they
# do not carry is read on its own.
LIST_MEMBERS: Final[Mapping[str, tuple[str, ...]]] = {
    STANDARD_FUNCTIONS: (
        AC_CONTROL,
        OPERATION_MODE,
        TEMPERATURE_SETPOINT,
        ROOM_TEMPERATURE,
        FAN_SPEED,
        AIR_FLOW_HORIZONTAL,
        AIR_FLOW_VERTICAL,
        QUICK_AIR_FLOWS,
    ),
    ADVANCED_FUNCTIONS: (*ADVANCED_FUNCTION_PATHS, TIMER_ON, TIMER_OFF),
    SCHEDULE_LIST: (
        SCHEDULE_ENABLED,
        ACTIVE_PROGRAM,
        SCHEDULE_CONFIGURATION,
        TEMPORARY_SETTING,
    ),
    PV_LIST: (PV_ENABLE,),
}
OFFERING_LISTS: Final = frozenset({STANDARD_FUNCTIONS, ADVANCED_FUNCTIONS})
FUNCTION_LISTS: Final = tuple(LIST_MEMBERS)
# Every function a list carries, in reading order.
LISTED_PATHS: Final = tuple(path for paths in LIST_MEMBERS.values() for path in paths)
# The list each function belongs to.
LIST_OF: Final[Mapping[str, str]] = {
    path: listing for listing, paths in LIST_MEMBERS.items() for path in paths
}

NOTIFICATIONS: Final = "/notifications"
# Read in one bulk request per cycle, as the apps read the unit: the two
# function lists, the schedule list and the solar list (each with the values
# of its members) and the notifications; R-25: of the solar commissioning only
# its state (and its switch where the unit answers it), shown and never
# written; never its settings with the inverter's address. A member is read
# on its own only where its list carries no value for it or the unit has no
# readable list (``AirconCoordinator._read``).
POLL_PATHS: Final = (
    STANDARD_FUNCTIONS,
    ADVANCED_FUNCTIONS,
    SCHEDULE_LIST,
    PV_LIST,
    # P01.7: the unit's notifications, read along (no request of their own).
    NOTIFICATIONS,
    # R-25: the state of the solar commissioning, read along.
    *PV_COMMISSIONING_PATHS,
)
