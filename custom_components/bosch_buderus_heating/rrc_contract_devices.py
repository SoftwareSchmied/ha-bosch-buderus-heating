"""RRC 2.0 contract of the radio devices: details and settings.

Owned by work package W6 (CT-E04, CT-E05, CT-E09). See
``docs/dev/rrc-packages.md`` for what each table does and
``rrc_device_settings`` for the leaves and their shapes.

- Child lock: a generic switch over the exact strings "true"/"false" (S2).
- Temperature offset and open window sensitivity: numbers within the
  advertised limits and step; their entities live in
  ``rrc_device_setting_entities`` (the offset only while the device uses it,
  the sensitivity as a selection of the levels its limits allow).
- Valve opening, its maximum, the temperature at the valve and the valve
  state: read-only generic sensors, disabled by default.
- Whisper mode (R-14): a generic switch over the exact strings
  "true"/"false" like the child lock, disabled by default; another value
  format gets no switch. Its reading stays a disabled diagnostic sensor.
- Valve problem: a binary sensor from ``etrv/status``.
- Child lock: a generic switch over the exact strings "true"/"false",
  enabled by default like the child lock of a zone (X67).
- Repeater function of a plug-in repeater (P12.2): a generic switch over
  the same exact strings, disabled by default.
- Valve calibration (P12.1): a button of its own in
  ``rrc_device_setting_entities``, disabled by default, only for a writable
  trigger; its reading is a disabled diagnostic mirror.
"""

from __future__ import annotations

from types import MappingProxyType

from .poll_group import PollGroup
from .rrc_contract_base import RRC_ID, RrcContract
from .rrc_device_settings import (
    CHILD_LOCK,
    DEVICE_LEAVES,
    FALLBACK_SENSITIVITY_BOUNDS,
    MAX_VALVE_POSITION,
    OFFSET,
    REPEATER,
    REPEATER_TOGGLE,
    SENSITIVITY,
    STATUS,
    VALVE_CALIBRATION,
    VALVE_POSITION,
    VALVE_STATE,
    VALVE_TEMPERATURE,
    WHISPER_MODE,
    diagnostics,
    leaf_pattern,
    sensitivity_check,
)
from .unit_contracts import TEMPERATURE_UNITS
from .write_policies import EnumWritePolicy, NumberWritePolicy

CHILD_LOCK_PATTERN = leaf_pattern(CHILD_LOCK)
OFFSET_PATTERN = leaf_pattern(OFFSET)
SENSITIVITY_PATTERN = leaf_pattern(SENSITIVITY, valve_only=True)
STATUS_PATTERN = leaf_pattern(STATUS, valve_only=True)
VALVE_POSITION_PATTERN = leaf_pattern(VALVE_POSITION, valve_only=True)
MAX_VALVE_POSITION_PATTERN = leaf_pattern(MAX_VALVE_POSITION, valve_only=True)
VALVE_TEMPERATURE_PATTERN = leaf_pattern(VALVE_TEMPERATURE, valve_only=True)
VALVE_STATE_PATTERN = leaf_pattern(VALVE_STATE, valve_only=True)
WHISPER_MODE_PATTERN = leaf_pattern(WHISPER_MODE, valve_only=True)
VALVE_CALIBRATION_PATTERN = leaf_pattern(VALVE_CALIBRATION, valve_only=True)
REPEATER_PATTERN = leaf_pattern(REPEATER_TOGGLE, subfolder=REPEATER)
# Leaves with the strings "true"/"false", shown as on or off like the
# readings of the switches (the whisper mode through its switch, R-14; the
# calibration trigger only through its button).
TRUE_FALSE_READINGS = (WHISPER_MODE_PATTERN, VALVE_CALIBRATION_PATTERN)
# Every leaf this contract reads below a listed device.
DEVICE_SETTING_PATTERN = (
    rf"^/devices/device{RRC_ID}/(?:etrv|wth|bwth|thermostat)/"
    r"(?:childLock/enabled|offset|openWindowDetection/sensitivity|status"
    r"|valvePosition|maxValvePosition|temperatureActual|valveState"
    r"|whisperMode/enabled)$"
)

# S1, S2: only a writable string resource with exactly "true" and "false";
# without allowedValues the current value must be one of them.
# X67: enabled by default like the child lock of a zone.
CHILD_LOCK_POLICY = EnumWritePolicy(
    CHILD_LOCK_PATTERN,
    frozenset({"stringValue"}),
    frozenset({"true", "false"}),
    options_rule="exact",
    fallback_options=("true", "false"),
    on_value="true",
    off_value="false",
)
# R-14: the whisper mode by the rule of the child lock, disabled by default.
WHISPER_MODE_POLICY = EnumWritePolicy(
    WHISPER_MODE_PATTERN,
    frozenset({"stringValue"}),
    frozenset({"true", "false"}),
    enabled_by_default=False,
    options_rule="exact",
    fallback_options=("true", "false"),
    on_value="true",
    off_value="false",
)
# P12.2: the repeater function, the same exact strings as the child lock.
REPEATER_POLICY = EnumWritePolicy(
    REPEATER_PATTERN,
    frozenset({"stringValue"}),
    frozenset({"true", "false"}),
    enabled_by_default=False,
    options_rule="exact",
    fallback_options=("true", "false"),
    on_value="true",
    off_value="false",
)
# X96: both settings are temperature differences, so °C, K and a missing
# unit count alike, like the offset of the controller itself. The unit "K"
# of the policy keeps the absolute plausibility check of °C away from them;
# a difference in °F is refused (it would be shown as °C). Limits beyond a
# few kelvin (such as 5 to 30) are no difference.
DIFFERENCE_RANGE = (-10.0, 10.0)
DIFFERENCE_UNITS = frozenset(
    {
        "",
        *(unit for unit, native in TEMPERATURE_UNITS.items() if native in {"°C", "K"}),
    }
)
# S3, S4: limits and step only from the metadata (the step counted from
# minValue, off-grid values refused); no number entity of the generic
# platform, see rrc_device_setting_entities.
OFFSET_POLICY = NumberWritePolicy(
    OFFSET_PATTERN,
    "K",
    0.5,
    enabled_by_default=False,
    create_entity=False,
    strict_grid=True,
    accepted_units=DIFFERENCE_UNITS,
    plausible_range=DIFFERENCE_RANGE,
)
# S-19: without reported limits those of the app (0.5 to 2.5).
SENSITIVITY_POLICY = NumberWritePolicy(
    SENSITIVITY_PATTERN,
    "K",
    0.5,
    enabled_by_default=False,
    create_entity=False,
    fallback_bounds=FALLBACK_SENSITIVITY_BOUNDS,
    strict_grid=True,
    value_check=sensitivity_check,
    accepted_units=DIFFERENCE_UNITS,
    plausible_range=DIFFERENCE_RANGE,
)

CONTRACT = RrcContract(
    name="devices",
    enum_policies=(CHILD_LOCK_POLICY, REPEATER_POLICY, WHISPER_MODE_POLICY),
    number_policies=(OFFSET_POLICY, SENSITIVITY_POLICY),
    # P20, CT-H01: radio devices, batteries and valves at most every 15 min.
    poll_groups=MappingProxyType(
        {
            DEVICE_SETTING_PATTERN: PollGroup.SLOW,
            # P12.1: the trigger only tells whether it is writable.
            VALVE_CALIBRATION_PATTERN: PollGroup.HOURLY,
            REPEATER_PATTERN: PollGroup.SLOW,
        }
    ),
    names=MappingProxyType(
        {
            CHILD_LOCK_PATTERN: ("Kindersicherung", "Child lock"),
            OFFSET_PATTERN: ("Temperatur-Offset", "Temperature offset"),
            SENSITIVITY_PATTERN: (
                "Empfindlichkeit Fenster-offen-Erkennung",
                "Open window detection sensitivity",
            ),
            STATUS_PATTERN: ("Ventilproblem", "Valve problem"),
            VALVE_POSITION_PATTERN: ("Ventilöffnung", "Valve opening"),
            MAX_VALVE_POSITION_PATTERN: (
                "Maximale Ventilöffnung",
                "Maximum valve opening",
            ),
            VALVE_TEMPERATURE_PATTERN: (
                "Temperatur am Ventil",
                "Temperature at the valve",
            ),
            VALVE_STATE_PATTERN: ("Ventilzustand", "Valve state"),
            WHISPER_MODE_PATTERN: ("Flüstermodus", "Whisper mode"),
            VALVE_CALIBRATION_PATTERN: ("Ventilkalibrierung", "Valve calibration"),
            REPEATER_PATTERN: ("Repeater-Funktion", "Repeater function"),
        }
    ),
    entity_keys=MappingProxyType(
        {
            CHILD_LOCK_PATTERN: MappingProxyType({"switch": "rrc_child_lock"}),
            OFFSET_PATTERN: MappingProxyType({"number": "rrc_temperature_offset"}),
            SENSITIVITY_PATTERN: MappingProxyType({"select": "rrc_window_sensitivity"}),
            STATUS_PATTERN: MappingProxyType({"binary_sensor": "rrc_valve_problem"}),
            VALVE_POSITION_PATTERN: MappingProxyType({"sensor": "rrc_valve_position"}),
            MAX_VALVE_POSITION_PATTERN: MappingProxyType(
                {"sensor": "rrc_max_valve_position"}
            ),
            VALVE_TEMPERATURE_PATTERN: MappingProxyType(
                {"sensor": "rrc_valve_temperature"}
            ),
            VALVE_STATE_PATTERN: MappingProxyType({"sensor": "rrc_valve_state"}),
            WHISPER_MODE_PATTERN: MappingProxyType(
                {"sensor": "rrc_whisper_mode", "switch": "rrc_whisper_mode"}
            ),
            VALVE_CALIBRATION_PATTERN: MappingProxyType(
                {"button": "rrc_valve_calibration"}
            ),
            REPEATER_PATTERN: MappingProxyType({"switch": "rrc_repeater"}),
        }
    ),
    # The generic sensor of each setting becomes a disabled diagnostic one.
    read_only_mirrors=(
        CHILD_LOCK_PATTERN,
        OFFSET_PATTERN,
        SENSITIVITY_PATTERN,
        VALVE_CALIBRATION_PATTERN,
        REPEATER_PATTERN,
        WHISPER_MODE_PATTERN,
    ),
    device_leaves=DEVICE_LEAVES,
    diagnostics=diagnostics,
    # The status list stays "observed": it is a list, which no generic
    # entity reads; its binary sensor is the package's own.
    understood=(
        CHILD_LOCK_PATTERN,
        OFFSET_PATTERN,
        SENSITIVITY_PATTERN,
        VALVE_POSITION_PATTERN,
        MAX_VALVE_POSITION_PATTERN,
        VALVE_TEMPERATURE_PATTERN,
        VALVE_STATE_PATTERN,
        WHISPER_MODE_PATTERN,
        VALVE_CALIBRATION_PATTERN,
        REPEATER_PATTERN,
    ),
    default_enabled=MappingProxyType(
        {
            VALVE_POSITION_PATTERN: False,
            MAX_VALVE_POSITION_PATTERN: False,
            VALVE_TEMPERATURE_PATTERN: False,
            VALVE_STATE_PATTERN: False,
            WHISPER_MODE_PATTERN: False,
        }
    ),
    categories=MappingProxyType(
        {
            CHILD_LOCK_PATTERN: "config",
            OFFSET_PATTERN: "config",
            SENSITIVITY_PATTERN: "config",
            MAX_VALVE_POSITION_PATTERN: "diagnostic",
            VALVE_STATE_PATTERN: "diagnostic",
            # R-14: the switch; its reading is a diagnostic mirror.
            WHISPER_MODE_PATTERN: "config",
            VALVE_CALIBRATION_PATTERN: "config",
            REPEATER_PATTERN: "config",
        }
    ),
    icons=MappingProxyType(
        {
            CHILD_LOCK_PATTERN: "mdi:lock",
            OFFSET_PATTERN: "mdi:thermometer-plus",
            SENSITIVITY_PATTERN: "mdi:window-open-variant",
            VALVE_POSITION_PATTERN: "mdi:valve",
            MAX_VALVE_POSITION_PATTERN: "mdi:valve-open",
            VALVE_STATE_PATTERN: "mdi:valve",
            WHISPER_MODE_PATTERN: "mdi:volume-low",
            VALVE_CALIBRATION_PATTERN: "mdi:tune-variant",
            REPEATER_PATTERN: "mdi:access-point-network",
        }
    ),
)
