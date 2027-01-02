"""The switch-off time of a cloud gateway's LEDs as a number (R-35).

Pure data without Home Assistant imports, like ``write_policies``.

Where the gateway reports ``/gateway/leds/inactivityTimeout`` as a
writable number, it also becomes a number: a configuration entity, disabled
by default, within the limits and the step the gateway reports (without a
step, whole numbers; without limits, 0 to 180 as the app offers: it writes
180 to switch the LEDs on and 0 to switch them off). The value is written
as a whole number, once, and read back. No unit is assumed: the number
shows the unit the gateway reports, none without one. The reading of the
value stays as it is. Only through the cloud: a local access never writes
below ``/gateway``.

Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from typing import Final

from .write_policies import NumberWritePolicy

LED_TIMEOUT_PATH: Final = "/gateway/leds/inactivityTimeout"
LED_TIMEOUT_KEY: Final = "gateway_led_switch_off_time"
# The values the app writes: 180 for on, 0 for off.
APP_LED_BOUNDS: Final = (0.0, 180.0)

LED_TIMEOUT_POLICY: Final = NumberWritePolicy(
    rf"^{re.escape(LED_TIMEOUT_PATH)}$",
    "",
    1.0,
    enabled_by_default=False,
    live_step=True,
    wire_integer=True,
    free_unit=True,
    fallback_bounds=APP_LED_BOUNDS,
    resource_types=frozenset({"integerValue", "floatValue"}),
)
NUMBER_POLICIES: Final = (LED_TIMEOUT_POLICY,)


def number_key(path: str) -> str | None:
    """The translation key of the LED switch-off time, else None."""
    return LED_TIMEOUT_KEY if path == LED_TIMEOUT_PATH else None
