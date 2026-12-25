"""Constants for Bosch/Buderus Home Comfort."""

from collections.abc import Mapping
from enum import StrEnum
from typing import Any, Final

from homeassistant.const import Platform

DOMAIN: Final = "bosch_buderus_heating"
NAME: Final = "Bosch/Buderus Home Comfort"

CONF_BRAND: Final = "brand"
# The manufacturer of every device without a reported brand.
DEFAULT_MANUFACTURER: Final = "Bosch Thermotechnology"
CONF_GATEWAY_IDS: Final = "gateway_ids"
CONF_POLLING_PROFILE: Final = "polling_profile"
CONF_FAULT_NOTIFICATIONS: Final = "fault_notifications"
# Also show warnings and maintenance in the bell notification (default off).
CONF_NOTIFY_NOTICES: Final = "notify_warnings_and_maintenance"
CONF_REDIRECT_URL: Final = "redirect_url"

CONF_ACCESS_TOKEN: Final = "access_token"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_EXPIRES_AT: Final = "expires_at"
CONF_TOKEN_TYPE: Final = "token_type"
CONF_SCOPE: Final = "scope"


class PollingProfile(StrEnum):
    """Supported cloud-friendly polling profiles."""

    STANDARD = "standard"
    CLOUD_FRIENDLY = "cloud_friendly"


DEFAULT_POLLING_PROFILE: Final = PollingProfile.STANDARD
RATE_LIMIT_ISSUE_PREFIX: Final = "repeated_rate_limit_"
FIRMWARE_ISSUE_PREFIX: Final = "incompatible_firmware_"
GATEWAY_EXCHANGE_ISSUE_PREFIX: Final = "gateway_exchange_"
PRECONDITION_ISSUE_PREFIX: Final = "gateway_precondition_"
# B01: the local start check keeps failing on an unusable answer.
LOCAL_START_ISSUE_PREFIX: Final = "local_start_failed_"
# The gateway of a local access answers at a new address (after a DHCP change).
LOCAL_ADDRESS_ISSUE_PREFIX: Final = "local_address_moved_"
# X39: SingleKey ID rejected the sign-in after its renewal answer was lost.
SIGN_IN_ANSWER_LOST_ISSUE_PREFIX: Final = "sign_in_answer_lost_"
# L-05: the gateway is still loading or has not detected its heating system
# (the prefix is followed by the notice, then the entry).
SYSTEM_NOTICE_ISSUE_PREFIX: Final = "system_notice_"
# X149: controls of a gateway missing for more than an hour.
MISSING_CONTROLS_ISSUE_PREFIX: Final = "missing_controls_"


def polling_profile_from_options(options: Mapping[str, Any]) -> PollingProfile:
    """Read a persisted profile while tolerating older or invalid entries."""
    value = options.get(CONF_POLLING_PROFILE)
    if not isinstance(value, str):
        return DEFAULT_POLLING_PROFILE
    try:
        return PollingProfile(value)
    except ValueError:
        return DEFAULT_POLLING_PROFILE


PLATFORMS: Final = (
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
