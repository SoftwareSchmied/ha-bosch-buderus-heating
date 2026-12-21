"""Further settings of a heating circuit and of the season switching (0.9.2).

Each function below has its own policy and its own gate. A control exists
only when the gateway reports the path, as writable and with the data the
policy needs; without that path nothing is created.

- Boost of a heating circuit: the switch ``boostMode`` (only with an
  advertised list of exactly the values ``on`` and ``off``) and the numbers
  ``boostDuration`` and ``boostTemperature`` (only with minimum and maximum).
  A room controller has its own boost (``rrc_boost``); there these paths stay
  readings.
- The cooling operating mode of a circuit (``cooling/operationMode``) as a
  selection, with the advertised list of the known modes.
- The heating limit of the season switching (``seasonOptimizer/
  heatingThreshold``) and, only when found, the cooling thresholds
  (``seasonOptimizer/coolingThreshold`` and ``suWiCoolingThreshold``).
- The setpoint optimization of a circuit and, only when found, its open
  window detection, as switches. L-04: a setpoint optimization that
  advertises exactly ``yes`` and ``no`` instead is a switch as well
  (``yes`` is on); the advertised value is written.
- P90: the heating curve of a circuit, its base point (``heatCurveMin``) and
  end point (``heatCurveMax``), and its room influence (``roomInfluence``)
  as numbers, within the limits and on the step the gateway reports. The
  base point never goes above the end point: a write reads the other point
  again with it and is refused unsent when it would cross it (equal is
  allowed, as on a room controller).
- P90: the control type of a circuit (``controlType``) as a selection over
  the values the gateway advertises, except single room control (``ISRC``),
  which needs a room controller and would lock every circuit setting here.
- L-12: the release of time program B (``switchPrograms/enableB``) as a
  selection over the values the gateway advertises, disabled by default.

All of them are created enabled, except the open window detection of a
circuit, which stays disabled (X67), and the control type, which stays
disabled (P90, the user's decision: it changes how the circuit is
controlled; the climate entity and the circuit settings follow the new value
with the next reading). They are settings of the heating
circuit itself; a room controller's circuit keeps its contracts. Pure data
without Home Assistant imports. Expected, untested on a real installation.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Final

from . import setting_tables
from .pointt import Resource
from .pointt.models import JsonScalar
from .unit_contracts import TEMPERATURE_UNITS
from .write_policies import EnumWritePolicy, NumberWritePolicy

_STRING: Final = frozenset({"stringValue"})
_ON_OFF: Final = frozenset({"on", "off"})
_YES_NO: Final = frozenset({"yes", "no"})
_CIRCUIT: Final = r"^/heatingCircuits/[^/]+/"

BOOST_MODE_PATTERN: Final = _CIRCUIT + r"boostMode$"
BOOST_DURATION_PATTERN: Final = _CIRCUIT + r"boostDuration$"
BOOST_TEMPERATURE_PATTERN: Final = _CIRCUIT + r"boostTemperature$"
COOLING_MODE_PATTERN: Final = _CIRCUIT + r"cooling/operationMode$"
SETPOINT_OPTIMIZATION_PATTERN: Final = _CIRCUIT + r"setpointOptimization$"
WINDOW_DETECTION_PATTERN: Final = _CIRCUIT + r"openWindowDetection/enabled$"
HEATING_THRESHOLD_PATTERN: Final = r"^/system/seasonOptimizer/heatingThreshold$"
COOLING_THRESHOLD_PATTERN: Final = r"^/system/seasonOptimizer/coolingThreshold$"
CIRCUIT_COOLING_THRESHOLD_PATTERN: Final = _CIRCUIT + r"suWiCoolingThreshold$"
HEAT_CURVE_MIN_PATTERN: Final = _CIRCUIT + r"heatCurveMin$"
HEAT_CURVE_MAX_PATTERN: Final = _CIRCUIT + r"heatCurveMax$"
ROOM_INFLUENCE_PATTERN: Final = _CIRCUIT + r"roomInfluence$"
CONTROL_TYPE_PATTERN: Final = _CIRCUIT + r"controlType$"
PROGRAM_B_RELEASE_PATTERN: Final = _CIRCUIT + r"switchPrograms/enableB$"

# P90: the two points of the heating curve; each is ordered against the other.
_CURVE_POINTS: Final = {"heatCurveMin": "heatCurveMax", "heatCurveMax": "heatCurveMin"}
_CURVE_LEAF: Final = re.compile(r"^(/heatingCircuits/[^/]+)/(heatCurveM(?:in|ax))$")
# The refusal of a base point above the end point (also its translation key).
CURVE_ORDER_REFUSAL: Final = "heat_curve_order"
# Single room control: never a target of the selection (a room controller
# runs the circuit then, and no circuit setting is changed here any more).
ROOM_CONTROLLER_TYPE: Final = "ISRC"
# The control types the sensor and the selection translate (wire codes).
CONTROL_TYPES: Final = (
    "room",
    "outdoor",
    "wdc",
    "wdcoptimized",
    "wdcsimplified",
    "mpc",
    "roomflowtemp",
    "roompower",
    "constants",
    "valvefbcntrl",
    "vbh",
    "external",
)

# The modes of the cooling operation, as the circuit's heating modes.
COOLING_MODES: Final = ("off", "manual", "auto")


def _circuit_guard(
    resource: Resource, value: JsonScalar, readings: Mapping[str, Resource]
) -> str | None:
    """No change while a room controller runs the circuit, as the other
    circuit settings (``circuit_controls``, imported late: it imports this
    module)."""
    from .circuit_controls import _circuit_check

    return _circuit_check(resource, value, readings)


def _switch(
    pattern: str, *, guarded: bool = False, enabled: bool = True
) -> EnumWritePolicy:
    """A switch over exactly ``on`` and ``off``: the gateway has to advertise
    exactly these two values, else there is no control. Without any
    ``allowedValues`` key, a current value ``on`` or ``off`` stands for both;
    other advertised values are never mapped to on or off (the diagnostics
    list them, ``switch_diagnostics``)."""
    return EnumWritePolicy(
        pattern,
        _STRING,
        _ON_OFF,
        known_only=True,
        options_rule="exact",
        on_value="on",
        off_value="off",
        enabled_by_default=enabled,
        value_check=_circuit_guard if guarded else None,
        fallback_options=("on", "off"),
    )


def _temperature(
    pattern: str, step: float, *, guarded: bool = False
) -> NumberWritePolicy:
    return NumberWritePolicy(
        pattern,
        "C",
        step,
        strict_grid=True,
        value_check=_circuit_guard if guarded else None,
    )


def curve_counterpart(path: str) -> str | None:
    """The other point of the heating curve of the same circuit, else None."""
    match = _CURVE_LEAF.fullmatch(path)
    if match is None:
        return None
    return f"{match[1]}/{_CURVE_POINTS[match[2]]}"


def curve_role(path: str) -> str | None:
    """``"lower"`` for the base point and ``"upper"`` for the end point of a
    circuit's heating curve, else None (the write order of the dialog)."""
    match = _CURVE_LEAF.fullmatch(path)
    if match is None:
        return None
    return "lower" if match[2] == "heatCurveMin" else "upper"


def room_influence_unit(unit: str | None) -> str | None:
    """The unit the room influence shows: a temperature difference, so K
    also for a Celsius spelling; none without a unit or with "other"."""
    if unit == "K" or TEMPERATURE_UNITS.get(unit or "") == "°C":
        return "K"
    return None


def room_influence_off(resource: Resource) -> bool:
    """GA96 (Q6): a room influence of 0 means "no room influence" (the apps
    name it so), shown as "off" like a setpoint off; whether 0 can be
    written is left to the gateway's limits."""
    return (
        re.match(ROOM_INFLUENCE_PATTERN, resource.path) is not None
        and _number(resource) == 0
    )


def _number(resource: Resource) -> float | None:
    value = resource.value
    if (
        not resource.has_value
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def _curve_check(
    resource: Resource, value: JsonScalar, readings: Mapping[str, Resource]
) -> str | None:
    """The room controller rule, then the order of the two points: the base
    point at or below the end point. A circuit without the other point keeps
    only the limits of the gateway; one whose other point has no valid
    number refuses (the order cannot be checked)."""
    if (reason := _circuit_guard(resource, value, readings)) is not None:
        return reason
    other_path = curve_counterpart(resource.path)
    other = readings.get(other_path) if other_path is not None else None
    if other is None or isinstance(value, bool) or not isinstance(value, int | float):
        return None
    bound = _number(other)
    if bound is None:
        return CURVE_ORDER_REFUSAL
    lower = resource.path.endswith("/heatCurveMin")
    if (value > bound) if lower else (value < bound):
        return CURVE_ORDER_REFUSAL
    return None


BOOST_MODE_POLICY: Final = _switch(BOOST_MODE_PATTERN, guarded=True)
SETPOINT_OPTIMIZATION_POLICY: Final = _switch(
    SETPOINT_OPTIMIZATION_PATTERN, guarded=True
)
# L-04: the same setting on a gateway that advertises exactly "yes" and
# "no" (#467): a switch over these two values, "yes" on. Only with exactly
# this list; without a list the on/off switch above stays the rule.
SETPOINT_OPTIMIZATION_YES_NO_POLICY: Final = EnumWritePolicy(
    SETPOINT_OPTIMIZATION_PATTERN,
    _STRING,
    _YES_NO,
    known_only=True,
    options_rule="exact",
    on_value="yes",
    off_value="no",
    value_check=_circuit_guard,
)
# X67: no installation is known to report it; it stays disabled.
WINDOW_DETECTION_POLICY: Final = _switch(
    WINDOW_DETECTION_PATTERN, guarded=True, enabled=False
)

# The duration unit comes from the gateway (hours on the known ones); a
# whole step counted from the minimum, as the advertised one else.
BOOST_DURATION_POLICY: Final = NumberWritePolicy(
    BOOST_DURATION_PATTERN,
    "mins",
    1.0,
    strict_grid=True,
    value_check=_circuit_guard,
)
BOOST_TEMPERATURE_POLICY: Final = _temperature(
    BOOST_TEMPERATURE_PATTERN, 0.5, guarded=True
)
HEATING_THRESHOLD_POLICY: Final = _temperature(HEATING_THRESHOLD_PATTERN, 1.0)
COOLING_THRESHOLD_POLICY: Final = _temperature(COOLING_THRESHOLD_PATTERN, 1.0)
CIRCUIT_COOLING_THRESHOLD_POLICY: Final = _temperature(
    CIRCUIT_COOLING_THRESHOLD_PATTERN, 1.0, guarded=True
)

# P90: the heating curve points, in whole degrees without an advertised step
# (the advertised step else, counted from the minimum); enabled, because on a
# weather-compensated circuit without a room sensor they are often the only
# setting that changes the heat.
HEAT_CURVE_MIN_POLICY: Final = NumberWritePolicy(
    HEAT_CURVE_MIN_PATTERN, "C", 1.0, strict_grid=True, value_check=_curve_check
)
HEAT_CURVE_MAX_POLICY: Final = NumberWritePolicy(
    HEAT_CURVE_MAX_PATTERN, "C", 1.0, strict_grid=True, value_check=_curve_check
)
# P90: the room influence is a temperature difference (K on the iCom
# gateways); a Celsius spelling, no unit or "other" are taken as well, like
# the app shows the number. Never a temperature device class.
ROOM_INFLUENCE_POLICY: Final = NumberWritePolicy(
    ROOM_INFLUENCE_PATTERN,
    "",
    1.0,
    strict_grid=True,
    accepted_units=frozenset({"K", "", "other", "C"}),
    value_check=_circuit_guard,
)
CURVE_POLICIES: Final = (HEAT_CURVE_MIN_POLICY, HEAT_CURVE_MAX_POLICY)

# P90: the control type over the advertised values (any code, unknown ones
# shown as reported), at least two of them; never single room control, which
# is left out of the options and so never written. No change while a room
# controller runs the circuit. Disabled by default.
CONTROL_TYPE_POLICY: Final = EnumWritePolicy(
    CONTROL_TYPE_PATTERN,
    _STRING,
    frozenset(CONTROL_TYPES),
    enabled_by_default=False,
    ignored_options=frozenset({ROOM_CONTROLLER_TYPE, ""}),
    min_options=2,
    value_check=_circuit_guard,
)

# Only the known modes; at least two of them. A current mode that is not
# known or not advertised stays shown as unknown; only the known advertised
# modes are written.
COOLING_MODE_POLICY: Final = EnumWritePolicy(
    COOLING_MODE_PATTERN,
    _STRING,
    frozenset(COOLING_MODES),
    known_only=True,
    min_options=2,
    value_check=_circuit_guard,
)

# L-12: the release of a circuit's time program B, a selection over the two
# (or more) values the gateway advertises, as reported; disabled by default
# and a configuration entity. The active program is read again afterwards
# (``write_follow_up``). Like the other circuit settings: no change while a
# room controller runs the circuit, none on a room controller plant and
# none before the room controller check. Expected, untested on a real
# installation.
PROGRAM_B_RELEASE_VALUES: Final = ("on", "off", "true", "false")
PROGRAM_B_RELEASE_POLICY: Final = EnumWritePolicy(
    PROGRAM_B_RELEASE_PATTERN,
    _STRING,
    frozenset(PROGRAM_B_RELEASE_VALUES),
    enabled_by_default=False,
    ignored_options=frozenset({""}),
    min_options=2,
    value_check=_circuit_guard,
)

ENUM_POLICIES: Final = (
    BOOST_MODE_POLICY,
    SETPOINT_OPTIMIZATION_POLICY,
    WINDOW_DETECTION_POLICY,
    COOLING_MODE_POLICY,
    CONTROL_TYPE_POLICY,
    PROGRAM_B_RELEASE_POLICY,
)
NUMBER_POLICIES: Final = (
    BOOST_DURATION_POLICY,
    BOOST_TEMPERATURE_POLICY,
    HEATING_THRESHOLD_POLICY,
    COOLING_THRESHOLD_POLICY,
    CIRCUIT_COOLING_THRESHOLD_POLICY,
    HEAT_CURVE_MIN_POLICY,
    HEAT_CURVE_MAX_POLICY,
    ROOM_INFLUENCE_POLICY,
)
# The switches of this module (the entities of ``switch``).
SWITCH_POLICIES: Final = (
    BOOST_MODE_POLICY,
    SETPOINT_OPTIMIZATION_POLICY,
    SETPOINT_OPTIMIZATION_YES_NO_POLICY,
    WINDOW_DETECTION_POLICY,
)


def policy_variant(
    policy: EnumWritePolicy | NumberWritePolicy | None, resource: Resource
) -> EnumWritePolicy | NumberWritePolicy | None:
    """L-04: the yes/no setpoint optimization for a reading that advertises
    exactly ``yes`` and ``no``; every other policy and reading keep the
    policy found by the path."""
    if policy is SETPOINT_OPTIMIZATION_POLICY and (
        frozenset(resource.metadata.allowed_values) == _YES_NO
        and len(resource.metadata.allowed_values) == len(_YES_NO)
    ):
        return SETPOINT_OPTIMIZATION_YES_NO_POLICY
    return policy


# The circuit settings of a plant without a room controller: its circuits
# follow the contracts there (``circuit_controls.GENERIC_ONLY_POLICIES``); the
# they also refuse a circuit run by a room controller.
GENERIC_ONLY_POLICIES: Final = frozenset(
    {
        BOOST_MODE_POLICY,
        BOOST_DURATION_POLICY,
        BOOST_TEMPERATURE_POLICY,
        SETPOINT_OPTIMIZATION_POLICY,
        SETPOINT_OPTIMIZATION_YES_NO_POLICY,
        WINDOW_DETECTION_POLICY,
        COOLING_MODE_POLICY,
        CIRCUIT_COOLING_THRESHOLD_POLICY,
        HEAT_CURVE_MIN_POLICY,
        HEAT_CURVE_MAX_POLICY,
        ROOM_INFLUENCE_POLICY,
        CONTROL_TYPE_POLICY,
        PROGRAM_B_RELEASE_POLICY,
    }
)
# All of them check the circuit's control type (``_circuit_guard``).
CIRCUIT_GUARDED_POLICIES: Final = GENERIC_ONLY_POLICIES

_HEAT_SOURCE_KIND: Final = re.compile(r"^/heatSources/[^/]+/(?:heatPumpType|type)$")
_NO_HEAT_PUMP_TYPES: Final = frozenset(
    {"", "none", "not_available", "undefined", "unknown"}
)


def has_heat_pump(readings: Mapping[str, Resource]) -> bool:
    """Whether a heat source reads as a heat pump (as ``device`` names it): a
    known heat pump type, or the source type ``heatPump``."""
    for path, reading in readings.items():
        if _HEAT_SOURCE_KIND.fullmatch(path) is None or not isinstance(
            reading.value, str
        ):
            continue
        text = reading.value.strip().casefold()
        if path.endswith("/heatPumpType"):
            if text not in _NO_HEAT_PUMP_TYPES:
                return True
        elif re.sub(r"[^a-z]", "", text) in {"heatpump", "waermepumpe"}:
            return True
    return False


def plant_has_heat_pump(coordinator: object) -> bool:
    """``has_heat_pump`` over a coordinator's readings: the current values,
    else the resources found by the discovery."""
    readings: dict[str, Resource] = {
        path: resource
        for path, resource in (getattr(coordinator, "resources", None) or {}).items()
        if isinstance(resource, Resource)
    }
    for path, snapshot in (getattr(coordinator, "data", None) or {}).items():
        resource = getattr(snapshot, "resource", None)
        if isinstance(resource, Resource):
            readings[path] = resource
    return has_heat_pump(readings)


def offered(path: str, heat_sources: Mapping[str, Resource]) -> bool:
    """Whether a control of ``path`` is offered: the boost temperature only
    on a plant without a heat pump. A
    plant that reads no heat source type keeps it."""
    if re.fullmatch(BOOST_TEMPERATURE_PATTERN, path):
        return not has_heat_pump(heat_sources)
    return True


# Switch policy -> translation key.
_SWITCHES: Final = (
    (BOOST_MODE_POLICY, "heating_circuit_boost"),
    (SETPOINT_OPTIMIZATION_POLICY, "heating_circuit_setpoint_optimization"),
    (SETPOINT_OPTIMIZATION_YES_NO_POLICY, "heating_circuit_setpoint_optimization"),
    (WINDOW_DETECTION_POLICY, "heating_circuit_window_detection"),
)
# Number pattern -> (translation key, German name).
_NUMBERS: Final = (
    (BOOST_DURATION_PATTERN, "heating_circuit_boost_duration", "Boost-Dauer"),
    (
        BOOST_TEMPERATURE_PATTERN,
        "heating_circuit_boost_temperature",
        "Boost-Temperatur",
    ),
    (
        HEATING_THRESHOLD_PATTERN,
        "season_heating_threshold",
        "Heizgrenze Außentemperatur",
    ),
    (
        COOLING_THRESHOLD_PATTERN,
        "season_cooling_threshold",
        "Kühlbeginn Außentemperatur",
    ),
    (
        CIRCUIT_COOLING_THRESHOLD_PATTERN,
        "circuit_cooling_threshold",
        "Kühlbeginn Außentemperatur",
    ),
    (HEAT_CURVE_MIN_PATTERN, "heating_circuit_heat_curve_min", "Heizkurve Fußpunkt"),
    (HEAT_CURVE_MAX_PATTERN, "heating_circuit_heat_curve_max", "Heizkurve Endpunkt"),
    (ROOM_INFLUENCE_PATTERN, "heating_circuit_room_influence", "Raumeinfluss"),
)


_SAFE_TOKEN: Final = re.compile(r"[A-Za-z0-9_-]{1,32}")


def switch_diagnostics(resource: Resource, policy: object) -> dict[str, object] | None:
    """For the diagnostics of a switch: the advertised values other than
    ``on`` and ``off`` as plain tokens (at most 8), so that values a gateway
    uses instead can be told apart and mapped later; never the current
    value. ``None`` for any other policy."""
    if policy not in SWITCH_POLICIES:
        return None
    known = _YES_NO if policy is SETPOINT_OPTIMIZATION_YES_NO_POLICY else _ON_OFF
    other = sorted(
        {
            value
            for value in resource.metadata.allowed_values
            if isinstance(value, str)
            and value not in known
            and _SAFE_TOKEN.fullmatch(value)
        }
    )
    return {
        "other_advertised_options": other[:8],
        "allowed_values_missing": resource.metadata.allowed_values_missing,
    }


def switch_key(policy: object) -> str | None:
    """The translation key of one of the switches, else None."""
    return next((key for item, key in _SWITCHES if item is policy), None)


def number_identity(path: str) -> tuple[str, str] | None:
    """The translation key and the German name of one of the numbers."""
    return setting_tables.number_identity(_NUMBERS, path)


# The icon of each setting; the entities take the same from icons.json.
_ICONS: Final = (
    (BOOST_MODE_PATTERN, "mdi:rocket-launch-outline"),
    (SETPOINT_OPTIMIZATION_PATTERN, "mdi:tune-vertical"),
    (WINDOW_DETECTION_PATTERN, "mdi:window-open"),
    (BOOST_DURATION_PATTERN, "mdi:timer-outline"),
    (BOOST_TEMPERATURE_PATTERN, "mdi:thermometer-high"),
    (HEATING_THRESHOLD_PATTERN, "mdi:sun-thermometer-outline"),
    (COOLING_THRESHOLD_PATTERN, "mdi:snowflake-thermometer"),
    (CIRCUIT_COOLING_THRESHOLD_PATTERN, "mdi:snowflake-thermometer"),
    (COOLING_MODE_PATTERN, "mdi:snowflake"),
    (HEAT_CURVE_MIN_PATTERN, "mdi:chart-bell-curve-cumulative"),
    (HEAT_CURVE_MAX_PATTERN, "mdi:chart-bell-curve-cumulative"),
    (ROOM_INFLUENCE_PATTERN, "mdi:home-thermometer-outline"),
    (CONTROL_TYPE_PATTERN, "mdi:tune-variant"),
    (PROGRAM_B_RELEASE_PATTERN, "mdi:calendar-check-outline"),
)


def icon(path: str) -> str | None:
    """The icon of a setting of this module, else None."""
    return setting_tables.icon(_ICONS, path)


# Diagnostics: one entry per function with the pattern of its path.
_FUNCTIONS: Final = (
    ("boost_mode", BOOST_MODE_PATTERN),
    ("boost_duration", BOOST_DURATION_PATTERN),
    ("boost_temperature", BOOST_TEMPERATURE_PATTERN),
    ("cooling_mode", COOLING_MODE_PATTERN),
    ("heating_threshold", HEATING_THRESHOLD_PATTERN),
    ("cooling_threshold", COOLING_THRESHOLD_PATTERN),
    ("circuit_cooling_threshold", CIRCUIT_COOLING_THRESHOLD_PATTERN),
    ("setpoint_optimization", SETPOINT_OPTIMIZATION_PATTERN),
    ("window_detection", WINDOW_DETECTION_PATTERN),
    ("heat_curve_min", HEAT_CURVE_MIN_PATTERN),
    ("heat_curve_max", HEAT_CURVE_MAX_PATTERN),
    ("room_influence", ROOM_INFLUENCE_PATTERN),
    ("control_type", CONTROL_TYPE_PATTERN),
    ("program_b_release", PROGRAM_B_RELEASE_PATTERN),
)


def diagnostics(resources: Mapping[str, Resource]) -> dict[str, dict[str, int]]:
    """Counts only, per function: how many paths the gateway reports, how many
    are writable, and how many advertise a list or limits. No paths, no
    values."""
    return setting_tables.diagnostics(_FUNCTIONS, resources)
