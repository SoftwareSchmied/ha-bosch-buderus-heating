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
  window detection, as switches.

All of them are created enabled, except the open window detection of a
circuit, which stays disabled (X67). They are settings of the heating
circuit itself; a room controller's circuit keeps its contracts. Pure data
without Home Assistant imports. Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .pointt import Resource
from .pointt.models import JsonScalar
from .write_policies import EnumWritePolicy, NumberWritePolicy

_STRING: Final = frozenset({"stringValue"})
_ON_OFF: Final = frozenset({"on", "off"})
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


BOOST_MODE_POLICY: Final = _switch(BOOST_MODE_PATTERN, guarded=True)
SETPOINT_OPTIMIZATION_POLICY: Final = _switch(
    SETPOINT_OPTIMIZATION_PATTERN, guarded=True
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

ENUM_POLICIES: Final = (
    BOOST_MODE_POLICY,
    SETPOINT_OPTIMIZATION_POLICY,
    WINDOW_DETECTION_POLICY,
    COOLING_MODE_POLICY,
)
NUMBER_POLICIES: Final = (
    BOOST_DURATION_POLICY,
    BOOST_TEMPERATURE_POLICY,
    HEATING_THRESHOLD_POLICY,
    COOLING_THRESHOLD_POLICY,
    CIRCUIT_COOLING_THRESHOLD_POLICY,
)
# The switches of this module (the entities of ``switch``).
SWITCH_POLICIES: Final = (
    BOOST_MODE_POLICY,
    SETPOINT_OPTIMIZATION_POLICY,
    WINDOW_DETECTION_POLICY,
)
# The circuit settings of a plant without a room controller: its circuits
# follow the contracts there (``circuit_controls.GENERIC_ONLY_POLICIES``); the
# they also refuse a circuit run by a room controller.
GENERIC_ONLY_POLICIES: Final = frozenset(
    {
        BOOST_MODE_POLICY,
        BOOST_DURATION_POLICY,
        BOOST_TEMPERATURE_POLICY,
        SETPOINT_OPTIMIZATION_POLICY,
        WINDOW_DETECTION_POLICY,
        COOLING_MODE_POLICY,
        CIRCUIT_COOLING_THRESHOLD_POLICY,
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
)


_SAFE_TOKEN: Final = re.compile(r"[A-Za-z0-9_-]{1,32}")


def switch_diagnostics(resource: Resource, policy: object) -> dict[str, object] | None:
    """For the diagnostics of a switch: the advertised values other than
    ``on`` and ``off`` as plain tokens (at most 8), so that values a gateway
    uses instead can be told apart and mapped later; never the current
    value. ``None`` for any other policy."""
    if policy not in SWITCH_POLICIES:
        return None
    other = sorted(
        {
            value
            for value in resource.metadata.allowed_values
            if isinstance(value, str)
            and value not in _ON_OFF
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
    for pattern, key, name in _NUMBERS:
        if re.fullmatch(pattern, path):
            return key, name
    return None


def is_generic_only(policy: object) -> bool:
    """Whether a policy belongs to the settings of this module that a room
    controller's circuits do not take."""
    return policy in GENERIC_ONLY_POLICIES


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
)


def icon(path: str) -> str | None:
    """The icon of a setting of this module, else None."""
    return next((icon for pattern, icon in _ICONS if re.fullmatch(pattern, path)), None)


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
)


def diagnostics(resources: Mapping[str, Resource]) -> dict[str, dict[str, int]]:
    """Counts only, per function: how many paths the gateway reports, how many
    are writable, and how many advertise a list or limits. No paths, no
    values."""
    result: dict[str, dict[str, int]] = {}
    for name, pattern in _FUNCTIONS:
        counts = {"present": 0, "writable": 0, "with_options": 0, "with_limits": 0}
        for path, resource in resources.items():
            if re.fullmatch(pattern, path) is None:
                continue
            metadata = resource.metadata
            counts["present"] += 1
            counts["writable"] += bool(metadata.writable)
            counts["with_options"] += bool(metadata.allowed_values)
            counts["with_limits"] += (
                metadata.minimum is not None and metadata.maximum is not None
            )
        result[name] = counts
    return result
