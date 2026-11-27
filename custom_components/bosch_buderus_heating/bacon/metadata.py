"""Shared field declarations in Bacon device metadata."""

from __future__ import annotations

from typing import Any

from ..unit_contracts import TEMPERATURE_UNITS
from .models import Device


def is_celsius(unit: object) -> bool:
    """Degrees Celsius in any spelling of the shared unit table ("C", "degC",
    "°C", "ºC", "Celsius", also in another letter case)."""
    return isinstance(unit, str) and TEMPERATURE_UNITS.get(unit) == "°C"


def is_fahrenheit(unit: object) -> bool:
    """Degrees Fahrenheit in a spelling of the shared unit table ("degF",
    "°F", "ºF", "Fahrenheit", also in another letter case); a bare "F" stays
    unknown for these devices."""
    return (
        isinstance(unit, str)
        and unit.strip().casefold() != "f"
        and TEMPERATURE_UNITS.get(unit) == "°F"
    )


def metadata(device: Device, section: str, key: str) -> dict[str, Any] | None:
    """Distinguish an empty field declaration from an absent field."""
    value: Any = device.metadata
    for part in ("shadows", "state") if section == "state" else ("topics", "sensor"):
        value = value.get(part) if isinstance(value, dict) else None
    value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else None


def writable(meta: dict[str, Any] | None) -> bool:
    """Read-only is the wire contract's default."""
    return meta is not None and meta.get("ro") is False
