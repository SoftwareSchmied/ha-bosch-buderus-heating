"""The information message of a Bacon unit (topic ``topics/info``).

Every field is optional and read on its own (S-41): a message without a
usable ``timestamp`` is not ordered but still read, one without a usable
``online`` keeps the online state known before. The fault comes from
``errorInfo`` (F-06; ``error`` is read only when ``errorInfo`` is not in
the message): an object is a fault with its display code, cause code and
error class; null or no fault field means no fault, as the vendor's app shows
it. A malformed fault field leaves the fault unknown.

Versions and the radio signal (L-36) are kept as sent; a field the message
does not carry keeps its last value. The network name, the MAC address and
serial numbers are never read.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

# Longest text kept from a version or code field; a longer one is no value.
MAX_TEXT: Final = 64
# Error class ranges and the severity they stand for; a missing, unknown or
# higher class is a general fault.
SEVERITIES: Final = (
    (range(1, 7), "locking"),
    (range(7, 13), "blocking"),
    (range(13, 17), "warning"),
    (range(17, 21), "maintenance"),
)
GENERAL: Final = "general"
SEVERITY_OPTIONS: Final = (*(name for _, name in SEVERITIES), GENERAL)


@dataclass(frozen=True, slots=True)
class Fault:
    """A reported fault; each part None when the unit does not send it."""

    display_code: str | int | None
    cause_code: str | int | None
    error_class: int | None

    @property
    def severity(self) -> str:
        return severity(self.error_class)


def severity(error_class: int | None) -> str:
    """The severity of an error class (1-6 locking, 7-12 blocking, 13-16
    warning, 17-20 maintenance, anything else general)."""
    if error_class is not None:
        for classes, name in SEVERITIES:
            if error_class in classes:
                return name
    return GENERAL


def text(value: object) -> str | None:
    """A short printable text, stripped; anything else is no value."""
    if not isinstance(value, str):
        return None
    result = value.strip()
    return result if 0 < len(result) <= MAX_TEXT and result.isprintable() else None


def code(value: object) -> str | int | None:
    """A code as the unit sends it: a whole number or a short text."""
    if type(value) is int:
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return text(value)


def whole_number(value: object) -> int | None:
    """A whole number, also sent as a float without fraction or as digits."""
    if type(value) is int:
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def fault(data: dict[str, Any]) -> tuple[bool | None, Fault | None]:
    """Whether the message reports a fault, and the fault.

    ``(False, None)`` without a fault, ``(True, Fault)`` with one and
    ``(None, None)`` for a malformed fault field.
    """
    key = "errorInfo" if "errorInfo" in data else "error"
    value = data.get(key)
    if value is None:
        return False, None
    if not isinstance(value, dict):
        return None, None
    return True, Fault(
        code(value.get("displayCode")),
        code(value.get("causeCode")),
        whole_number(value.get("errorClass")),
    )


def signal(value: object) -> int | float | str | None:
    """A signal value as sent: a finite number or a short text."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return value if math.isfinite(value) else None
    return text(value)


def _part(data: dict[str, Any], section: str) -> dict[str, Any] | None:
    value = data.get(section)
    return value if isinstance(value, dict) else None


# Device attribute -> (section, field, reader) of the information message.
DETAILS: Final = {
    "firmware_version": ("appliance", "firmwareVersion", text),
    "hardware_version": ("gateway", "hardwareVersion", text),
    "gateway_firmware": ("gateway", "firmwareVersion", text),
    "signal_strength": ("network", "signalStrength", signal),
    "signal_quality": ("network", "signalQuality", signal),
}


def details(data: dict[str, Any]) -> dict[str, object]:
    """The detail fields the message carries (a null value clears one)."""
    result: dict[str, object] = {}
    for attribute, (section, name, reader) in DETAILS.items():
        part = _part(data, section)
        if part is not None and name in part:
            result[attribute] = reader(part[name])
    return result
