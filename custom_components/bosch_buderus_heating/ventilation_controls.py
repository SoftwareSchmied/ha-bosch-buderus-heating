"""Controls of a ventilation unit: operating mode, filter run time, the
summer bypass, the air flow of each level and the demand sensitivity.

The operating mode is written as one
string on ``/ventilation/<zone>/operationMode``, chosen from the values the
device advertises. The fan level is read from ``exhaustFanLevel`` (a sensor)
and changed through the operating mode, because the unit keeps the level
itself read-only.

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from .write_policies import EnumWritePolicy, NumberWritePolicy

# The known operating modes, in their usual order. Only the advertised ones
# are offered; ``exhaustOnly`` (exhaust air only, bypass) is never offered.
VENTILATION_OPERATION_MODES: Final = (
    "time",
    "off",
    "min",
    "red",
    "nom",
    "max",
    "dem",
    "party",
    "powerVent",
    "fireplace",
    "fallAsleep",
    "freefct",
)

# Created enabled, as an explicit exception to the disabled default of new
# controls. ``off`` and ``fireplace`` stop or change the air supply of the
# whole unit (see docs/heating-controls.md).
VENTILATION_OPERATION_MODE_POLICY: Final = EnumWritePolicy(
    r"^/ventilation/zone[^/]+/operationMode$",
    frozenset({"stringValue"}),
    frozenset(VENTILATION_OPERATION_MODES),
    known_only=True,
)

# The filter run time limit in months. Its limits are required (a number
# entity needs them); the unit is the one the device reports. Disabled by
# default. The filter itself is never reset.
FILTER_RUN_TIME_UNITS: Final = frozenset({"month", "months"})
FILTER_RUN_TIME_POLICY: Final = NumberWritePolicy(
    r"^/ventilation/zone[^/]+/filter/maxRunTime$",
    "month",
    1.0,
    enabled_by_default=False,
    live_step=True,
    accepted_units=FILTER_RUN_TIME_UNITS,
    ui_unit_override="mo",
)

# P22.2: the summer bypass of a ventilation unit. ``enable`` is the manual
# release of the bypass (the text "yes" or "no"), not the position of its
# flap: the flap can stand open while the release reads "no" (the flap
# position is ``flapPower``, a reading of the local access). ``duration``
# is how long a release lasts, in the unit the device reports (hours, 1 to
# 12 on the known units), in whole steps from the minimum. Each only where
# the gateway reports it writable: the switch with exactly "yes" and "no",
# the number with both limits. Disabled by default. Expected, untested on a
# real installation.
SUMMER_BYPASS_ENABLE_POLICY: Final = EnumWritePolicy(
    r"^/ventilation/zone[^/]+/summerBypass/enable$",
    frozenset({"stringValue"}),
    frozenset({"yes", "no"}),
    known_only=True,
    enabled_by_default=False,
    options_rule="exact",
    on_value="yes",
    off_value="no",
)
SUMMER_BYPASS_DURATION_POLICY: Final = NumberWritePolicy(
    r"^/ventilation/zone[^/]+/summerBypass/duration$",
    "mins",
    1.0,
    enabled_by_default=False,
    strict_grid=True,
)
SUMMER_BYPASS_SWITCH_KEY: Final = "ventilation_summer_bypass"
SUMMER_BYPASS_DURATION_KEY: Final = "ventilation_summer_bypass_duration"


# R-28: the air flow of each ventilation level (``ventilationLevels/max``,
# ``min``, ``red`` and the others) as a number, within the limits and in the
# step the unit reports (else whole steps), in the unit it reports (%, on
# some units m³/h, or none). Only a level the gateway reports writable with
# both limits; disabled by default. The readings stay sensors.
VENTILATION_LEVEL_PATTERN: Final = r"^/ventilation/zone[^/]+/ventilationLevels/[^/]+$"
_AIR_FLOW_UNITS: Final = frozenset({"%", "m3/h", "m³/h", ""})
VENTILATION_LEVEL_POLICY: Final = NumberWritePolicy(
    VENTILATION_LEVEL_PATTERN,
    "%",
    1.0,
    enabled_by_default=False,
    live_step=True,
    accepted_units=_AIR_FLOW_UNITS,
    resource_types=frozenset({"floatValue", "integerValue"}),
)
VENTILATION_LEVEL_KEY: Final = "ventilation_level_air_flow"

# R-28: how sensitively the demand ventilation reacts to the air quality and
# to the humidity (``demand/indoorAirQuality``, ``demand/relativeHumidity``):
# a selection over the values the unit advertises, whatever their codes (at
# least two, the current one among them). Disabled by default.
DEMAND_AIR_QUALITY_PATTERN: Final = r"^/ventilation/zone[^/]+/demand/indoorAirQuality$"
DEMAND_HUMIDITY_PATTERN: Final = r"^/ventilation/zone[^/]+/demand/relativeHumidity$"


def _demand(pattern: str) -> EnumWritePolicy:
    return EnumWritePolicy(
        pattern,
        frozenset({"stringValue"}),
        frozenset(),
        enabled_by_default=False,
        min_options=2,
        current_required=True,
    )


DEMAND_AIR_QUALITY_POLICY: Final = _demand(DEMAND_AIR_QUALITY_PATTERN)
DEMAND_HUMIDITY_POLICY: Final = _demand(DEMAND_HUMIDITY_PATTERN)
ENUM_POLICIES: Final = (DEMAND_AIR_QUALITY_POLICY, DEMAND_HUMIDITY_POLICY)
NUMBER_POLICIES: Final = (VENTILATION_LEVEL_POLICY,)
_SELECTIONS: Final = (
    (DEMAND_AIR_QUALITY_POLICY, "ventilation_demand_air_quality"),
    (DEMAND_HUMIDITY_POLICY, "ventilation_demand_humidity"),
)


def switch_key(policy: object) -> str | None:
    """The translation key of the summer bypass switch, else None."""
    return SUMMER_BYPASS_SWITCH_KEY if policy is SUMMER_BYPASS_ENABLE_POLICY else None


def number_identity(path: str) -> tuple[str, str] | None:
    """The translation key and the German name of the summer bypass
    duration or of the air flow of a level, else None."""
    if re.fullmatch(SUMMER_BYPASS_DURATION_POLICY.path_pattern, path):
        return SUMMER_BYPASS_DURATION_KEY, "Dauer Sommer-Bypass"
    if re.fullmatch(VENTILATION_LEVEL_PATTERN, path):
        return VENTILATION_LEVEL_KEY, "Lüftungsstufe"
    return None


def selection_key(policy: object) -> str | None:
    """The translation key of a demand selection, else None."""
    return next((key for item, key in _SELECTIONS if item is policy), None)


def is_selection_path(path: str) -> bool:
    """Whether a path is one of the demand selections."""
    return any(
        re.fullmatch(pattern, path)
        for pattern in (DEMAND_AIR_QUALITY_PATTERN, DEMAND_HUMIDITY_PATTERN)
    )


def level_unit(unit: str | None) -> str | None:
    """The unit the air flow of a level shows: %, m³/h or none."""
    text = (unit or "").strip()
    if text == "%":
        return "%"
    return "m³/h" if text in {"m3/h", "m³/h"} else None


# P17.6 (B-24): a ventilation unit on an iCom gateway or on a ModBus bus is
# read only, like the app shows it: its readings stay, but no mode
# selection, no filter run time, no summer bypass (P22.2), no level air flow
# or demand sensitivity (R-28) and no schedule editing is offered.
VENTILATION_READ_ONLY: Final = "icom_ventilation_read_only"
_VENTILATION_CONTROLS: Final = re.compile(
    r"/ventilation/zone[^/]+/"
    r"(?:operationMode|filter/maxRunTime|summerBypass/(?:enable|duration)"
    r"|ventilationLevels/[^/]+|demand/(?:indoorAirQuality|relativeHumidity))"
)


def read_only_ventilation(family: str | None, bus: str | None) -> bool:
    """Whether the ventilation of this device family or bus is read only."""
    return family == "icom" or bus == "MODBUS"


def ventilation_lock(path: str, family: str | None, bus: str | None) -> str | None:
    """The refusal token of a ventilation control that is read only here."""
    if read_only_ventilation(family, bus) and _VENTILATION_CONTROLS.fullmatch(path):
        return VENTILATION_READ_ONLY
    return None


# The select an earlier version created on the exhaust fan level. The unit
# keeps the level read-only, so it is a sensor only and the select is removed.
_RETIRED_FAN_SELECT: Final = re.compile(
    r"^(?P<gateway>[^:]+):ventilation:[^:]+:exhaustFanLevel:control$"
)


def is_retired_fan_level_select(
    domain: str, unique_id: str, gateway_ids: Iterable[str]
) -> bool:
    """Whether a registry entry is the former exhaust fan level select of one
    of these gateways; no other entity matches."""
    match = _RETIRED_FAN_SELECT.fullmatch(unique_id)
    return (
        domain == "select"
        and match is not None
        and match.group("gateway") in set(gateway_ids)
    )
