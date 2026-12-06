"""P92: the uses of a WDDW2 with a Tronic control panel and its manual mode.

A WDDW2 water heater with a Tronic control panel (model code
``ewi-dna-mpp``) lists the uses hand wash, shower, bath and dish wash next
to ``manual`` in the values of its mode (``dishWash`` only while the
safety temperature is off). Each use is a fixed temperature
(``temperatureLevels/<use>``), shown as a disabled sensor. The device has a
single setpoint: choosing a use sets it to the temperature of the use, and
the device reports ``manual`` whenever the setpoint matches no use. It
ignores a written ``manual`` (as reported for such a device).

So on such a device "manual" is not written as a mode. While it reports a use,
choosing "manual" writes the last manual temperature seen instead, once, to
its manual setpoint, and reads it back (the write contract). Without a known
manual temperature nothing is sent and the message points to the manual
temperature. A device without uses, or one already in its manual mode, writes
the mode as before. Expected, untested on a real device.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final
from weakref import WeakKeyDictionary

from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .control import async_set_control, cloud_down_error, refuse_in_hold
from .device_family import FAMILY_WDDW2
from .entity_resources import fresh_resource
from .pointt import Resource, WriteValidationError
from .wddw2_controls import (
    WDDW2_MANUAL_SETPOINT_POLICY,
    WDDW2_OPERATION_MODE_POLICY,
    WDDW2_PRESET_MODES,
)
from .write_policies import ContractRejected, EnumWritePolicy, context_of
from .writes import assess_control

MANUAL: Final = "manual"
# The refusal, also the translation key of its message.
MANUAL_UNKNOWN: Final = "wddw2_manual_temperature_unknown"
_SETPOINTS: Final = ("manualsetpoint", "manualSetpoint")
# The last manual temperature seen, per coordinator and hot water circuit.
_MEMORY: WeakKeyDictionary[Any, dict[str, float]] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class ManualWrite:
    """ "Manual" on a device with uses: its manual setpoint, the value to
    write and the mode reading the write depends on."""

    setpoint: Resource
    value: float
    mode: Resource


# The uses that only a Tronic control panel lists; "bath" alone is no proof
# (a device may list it next to its eco, smart or scheduling modes).
_TRONIC_ONLY: Final = frozenset(WDDW2_PRESET_MODES) - {"bath"}


def offers_uses(mode: Resource | None) -> bool:
    """Whether a mode reading lists a use only a Tronic panel has."""
    if mode is None:
        return False
    listed = mode.metadata.allowed_values or ()
    return any(value in _TRONIC_ONLY for value in listed)


def _wddw2(coordinator: object) -> bool:
    return context_of(coordinator).family == FAMILY_WDDW2


def _root(mode_path: str) -> str:
    return mode_path.rsplit("/", 1)[0]


def _value(resource: Resource | None) -> float | None:
    """A finite number in degrees Celsius, or None."""
    if (
        resource is None
        or resource.references
        or not resource.has_value
        or resource.metadata.resource_type != "floatValue"
        or resource.metadata.unit not in ("C", "°C")
    ):
        return None
    value = resource.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def setpoint_paths(mode_path: str) -> tuple[str, ...]:
    """The manual setpoint of a mode path, in both spellings."""
    root = _root(mode_path)
    return tuple(f"{root}/{suffix}" for suffix in _SETPOINTS)


def manual_by_setpoint(mode: Resource, raw: object) -> bool:
    """Whether "manual" is set by the manual temperature on this device: a
    mode with uses that reports another mode now."""
    return raw == MANUAL and mode.value != MANUAL and offers_uses(mode)


def _setpoint(coordinator: Any, root: str) -> Resource | None:
    for suffix in _SETPOINTS:
        resource = fresh_resource(coordinator, f"{root}/{suffix}")
        if resource is not None and not resource.references:
            return resource
    return None


def remember(coordinator: Any) -> None:
    """Keep the manual temperature of every WDDW2 hot water circuit with uses
    that reports its manual mode now (current readings only).

    A temperature equal to the one of a use is not kept: the device would
    report that use, so the reading belongs to a change still under way."""
    if not _wddw2(coordinator):
        return
    data: Mapping[str, Any] = coordinator.data or {}
    for path in data:
        if not path.startswith("/dhwCircuits/") or not path.endswith("/operationMode"):
            continue
        mode = fresh_resource(coordinator, path)
        if mode is None or mode.value != MANUAL or not offers_uses(mode):
            continue
        root = _root(path)
        value = _value(_setpoint(coordinator, root))
        if value is None:
            continue
        uses = {
            _value(fresh_resource(coordinator, f"{root}/temperatureLevels/{use}"))
            for use in WDDW2_PRESET_MODES
        }
        if value in uses:
            continue
        _MEMORY.setdefault(coordinator, {})[root] = value


def restore(coordinator: Any, root: str, value: object) -> None:
    """The temperature kept over a restart, unless a newer one is known."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return
    if not math.isfinite(value):
        return
    _MEMORY.setdefault(coordinator, {}).setdefault(root, float(value))


def last_manual(coordinator: Any, root: str) -> float | None:
    """The last manual temperature seen for a hot water circuit."""
    return _MEMORY.get(coordinator, {}).get(root)


def manual_write(coordinator: Any, mode: Resource, raw: object) -> ManualWrite | None:
    """The write that stands for "manual" on a WDDW2 with uses, or None when
    the mode is written as usual.

    Raises ``ContractRejected(MANUAL_UNKNOWN)`` without a known manual
    temperature, and a plain ``WriteValidationError`` when the manual
    setpoint has no current reading or is not writable now; nothing is sent
    then."""
    if not _wddw2(coordinator) or not manual_by_setpoint(mode, raw):
        return None
    remember(coordinator)
    root = _root(mode.path)
    value = last_manual(coordinator, root)
    if value is None:
        raise ContractRejected(MANUAL_UNKNOWN)
    setpoint = _setpoint(coordinator, root)
    if (
        setpoint is None
        or assess_control(setpoint, context_of(coordinator)).policy
        is not WDDW2_MANUAL_SETPOINT_POLICY
    ):
        raise WriteValidationError("The manual setpoint cannot be written now")
    return ManualWrite(setpoint, value, mode)


async def async_set_mode(
    coordinator: Any,
    mode: Resource,
    raw: str,
    policy: EnumWritePolicy,
    *,
    expected: tuple[Resource, ...] = (),
) -> None:
    """Write a mode through ``async_set_control``; "manual" on a WDDW2 with
    uses as its manual temperature (``manual_write``)."""
    plan = None
    if policy is WDDW2_OPERATION_MODE_POLICY:
        # A change during a held cloud blip is refused as usual, first.
        refuse_in_hold(coordinator)
        try:
            plan = manual_write(coordinator, mode, raw)
        except ContractRejected as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err
        except WriteValidationError as err:
            if (down := cloud_down_error(coordinator)) is not None:
                raise down from err
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="write_validation_failed"
            ) from err
    if plan is None:
        await async_set_control(coordinator, mode.path, raw, policy, expected=expected)
        return
    await async_set_control(
        coordinator,
        plan.setpoint.path,
        plan.value,
        WDDW2_MANUAL_SETPOINT_POLICY,
        expected=(plan.mode,),
    )
