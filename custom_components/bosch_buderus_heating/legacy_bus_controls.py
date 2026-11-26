"""P17.2 (L-08): iCom systems on an EMS1 or CAN bus.

Older boilers and heat pumps behind an iCom gateway use paths and codes of
their own, chosen by the bus the gateway reports (``/system/bus``: ``EMS1_0``
or ``CAN``). These policies apply only to an iCom gateway on that bus
(``family_controls``); EMS2 systems and every other gateway keep theirs.

Every control appears only where the gateway reports the path as writable
with matching values or limits, is created disabled and is read fresh, sent
once and read back on the iCom schedule. A changed temperature level is the
stored level itself (no temporary override). Expected, untested on a real
installation.

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

from typing import Final

from .write_policies import EnumWritePolicy, NumberWritePolicy

# The buses with paths and codes of their own.
LEGACY_BUSES: Final = frozenset({"EMS1_0", "CAN"})
_TEXT: Final = frozenset({"stringValue"})
_NUMBERS: Final = frozenset({"floatValue", "integerValue"})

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
        enabled_by_default=False,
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


def _level(pattern: str) -> NumberWritePolicy:
    """A temperature level in °C with the limits and step the gateway
    reports; changing it changes the stored level."""
    return NumberWritePolicy(
        pattern,
        "C",
        0.5,
        enabled_by_default=False,
        live_step=True,
    )


# The temperature levels of a heating circuit, one policy per level (each
# has a name of its own).
HC_LEVEL_POLICIES: Final = {
    level: _level(rf"^/heatingCircuits/hc[0-9]+/temperatureLevels/{level}$")
    for level in ("day", "night", "normal", "exception")
}
EMS1_HC_LEVELS: Final = ("day", "night")
CAN_HC_LEVELS: Final = ("normal", "exception")
# The hot water levels of a CAN system (any level the gateway lists).
CAN_DHW_LEVEL_POLICY: Final = _level(r"^/dhwCircuits/dhw[0-9]+/dhwSpLevels/[^/]+$")
# Extra hot water of a CAN system in whole hours; 0 ends it. The state
# (activationStatus) and the stop temperature are readings only.
EXTRA_DHW_HOURS: Final = frozenset({"h", "hour", "hours", ""})
CAN_EXTRA_DHW_POLICY: Final = NumberWritePolicy(
    r"^/dhwCircuits/dhw[0-9]+/extraDhw/time$",
    "h",
    1.0,
    enabled_by_default=False,
    strict_grid=True,
    wire_integer=True,
    accepted_units=EXTRA_DHW_HOURS,
    ui_unit_override="h",
    plausible_range=(0.0, 48.0),
    resource_types=_NUMBERS,
)
