"""The platform list of each tag, copied by build.py (the only loader part
that differs: v0.9.6-beta.1 added Platform.DATE). Do not edit."""

# ruff: noqa
from typing import Final

from homeassistant.const import Platform

# v0.9.5 const.py
PLATFORMS_V0_9_5: Final = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.CLIMATE,
    Platform.EVENT,
    Platform.FAN,
    Platform.HUMIDIFIER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    # Weekly program names (disabled by default) and the wallbox display name.
    Platform.TEXT,
    # W3 (RRC): the disinfection time; no entity on other gateways.
    Platform.TIME,
    # F1: the read-only gateway firmware entity.
    Platform.UPDATE,
    Platform.WATER_HEATER,
)

# v0.9.6-beta.1 const.py
PLATFORMS_V0_9_6_BETA_1: Final = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.CLIMATE,
    # R-04: the energy price reminder date of a hybrid plant (disabled).
    Platform.DATE,
    Platform.EVENT,
    Platform.FAN,
    Platform.HUMIDIFIER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    # Weekly program names (disabled by default) and the wallbox display name.
    Platform.TEXT,
    # W3 (RRC): the disinfection time; no entity on other gateways.
    Platform.TIME,
    # F1: the read-only gateway firmware entity.
    Platform.UPDATE,
    Platform.WATER_HEATER,
)
