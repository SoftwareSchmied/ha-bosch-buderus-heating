"""Network and administrative readings of a cloud gateway (R-39, L-46).

Pure data without Home Assistant imports.

- The signal strength, the IPv4 and IPv6 address and the MAC address of the
  gateway's Wi-Fi, the acceptance of the terms of use and the system time
  are opt-in diagnostic sensors: created disabled by default and never
  stored with their values in the discovery inventory. The signal strength
  (a measurement) and the system time change all the time and are read
  every 15 minutes, like the gateway's clock; the others are read once at
  the start like the serial number. Like every private value they never reach the
  diagnostics. The network name (SSID) and the list of access points, the
  license text, radio identifiers and keys stay without an entity.
- The steps of the setup wizard the gateway has completed
  (``/gateway/wizardStepsDone``, a list of texts) are a disabled
  diagnostic text: the steps joined by commas. It is never written: the
  list only tells the app which of its setup wizards ran, and an empty list
  starts them again.
"""

from __future__ import annotations

from typing import Final

from .pointt import Resource

WIFI_SIGNAL_PATH: Final = "/gateway/wifi/rssi"
# The signal units shown as reported (no other unit is guessed).
SIGNAL_UNITS: Final = frozenset({"dB", "dBm"})
NETWORK_PATHS: Final = (
    WIFI_SIGNAL_PATH,
    "/gateway/wifi/ip/ipv4",
    "/gateway/wifi/ip/ipv6",
    "/gateway/wifi/mac",
)
SYSTEM_TIME_PATH: Final = "/system/dateTime"
ADMIN_PATHS: Final = ("/gateway/tosAccepted", SYSTEM_TIME_PATH)
OPT_IN_PATHS: Final = frozenset({*NETWORK_PATHS, *ADMIN_PATHS})
# Read with the slow readings (15 minutes) instead of once at the start.
CHANGING_PATHS: Final = frozenset({WIFI_SIGNAL_PATH, SYSTEM_TIME_PATH})

WIZARD_STEPS_PATH: Final = "/gateway/wizardStepsDone"
# Home Assistant keeps at most 255 characters of a state.
_MAX_STATE_LENGTH: Final = 255


def wizard_steps_text(resource: Resource | None) -> str | None:
    """The completed steps joined by commas, in the reported order.

    An empty list reads as an empty text (no step completed). Anything but
    a list of printable texts reads as unknown; a text longer than a state
    may be is cut at the last whole step that fits (a first step longer than
    that shows its start).
    """
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    if not isinstance(value, list):
        return None
    steps = [item for item in value if isinstance(item, str) and item.isprintable()]
    if len(steps) != len(value):
        return None
    shown = ""
    for item in (step.strip() for step in steps):
        if not item:
            continue
        joined = f"{shown}, {item}" if shown else item
        if len(joined) > _MAX_STATE_LENGTH:
            if not shown:  # one step longer than a state: its start
                shown = item[:_MAX_STATE_LENGTH]
            break
        shown = joined
    return shown
