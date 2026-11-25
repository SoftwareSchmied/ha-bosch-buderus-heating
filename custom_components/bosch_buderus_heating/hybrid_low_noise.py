"""The low-noise mode of a hybrid system on a room controller (P11.11).

An RRC 2.0 room controller (EasyControl, MyMode) of a hybrid system has the
structure ``/heatSources/hybrid/lowNoise/shortcut``: a list whose first
element holds ``mode`` and ``duration`` (hours). The modes are ``inactive``,
``active_low`` (noise reduction) and ``active_off`` (the heat pump off, the
boiler heats alone). A start sends ``[{"duration": N, "mode": "active_low"}]``
(or ``active_off``) with N from 1 to 24; an end sends ``inactive`` with the
duration read just before. The controller ends the mode itself after the
duration.

The path is probed only on a room controller whose heat source type is a
hybrid (``Hybrid``, ``Hybrid_Gas`` or ``Hybrid_Oil``, in any case). The
first element is read from ``value`` or ``values``; another shape has no
mode and offers no control. Pure: no Home Assistant import. Expected,
untested on a real installation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from .pointt import Resource
from .pointt.models import JsonValue

PATH: Final = "/heatSources/hybrid/lowNoise/shortcut"
PATTERN: Final = r"^/heatSources/hybrid/lowNoise/shortcut$"
HEAT_SOURCE_TYPE: Final = "/heatSources/type"
INACTIVE: Final = "inactive"
NOISE_REDUCTION: Final = "active_low"
HEAT_PUMP_OFF: Final = "active_off"
MODES: Final = (INACTIVE, NOISE_REDUCTION, HEAT_PUMP_OFF)
START_MODES: Final = (NOISE_REDUCTION, HEAT_PUMP_OFF)
MIN_DURATION: Final = 1
MAX_DURATION: Final = 24
# The start duration while none was read or set (my own choice).
DEFAULT_DURATION: Final = 1
# The heat source types of a hybrid (compared without case).
_HYBRID_TYPES: Final = frozenset({"hybrid", "hybrid_gas", "hybrid_oil"})
UNSUPPORTED_SHAPE: Final = "hybrid_low_noise_unsupported_shape"


@dataclass(frozen=True, slots=True)
class Shortcut:
    """The first element of the structure."""

    mode: str
    duration: int

    @property
    def state(self) -> str | None:
        """The mode if it is one of the known ones."""
        return self.mode if self.mode in MODES else None

    def body(self) -> JsonValue:
        """The value of the PUT, like the app."""
        return [{"duration": self.duration, "mode": self.mode}]

    def shows(self, target: Shortcut, *, duration: bool) -> bool:
        """Whether this reading shows the written mode (and duration)."""
        return self.mode == target.mode and (
            not duration or self.duration == target.duration
        )


def is_hybrid(resource: Resource | None) -> bool:
    """Whether the heat source type is one of the hybrids, in any case."""
    value = resource.value if resource is not None else None
    return isinstance(value, str) and value.casefold() in _HYBRID_TYPES


def probe_paths(resource: Resource) -> tuple[str, ...]:
    """The path to read once the heat source type shows a hybrid."""
    return (PATH,) if resource.path == HEAT_SOURCE_TYPE and is_hybrid(resource) else ()


def _items(resource: Resource) -> tuple[object, ...] | None:
    if isinstance(resource.value, list):
        return tuple(resource.value)
    if resource.has_values or resource.values:
        return tuple(resource.values)
    return None


def _duration(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if isinstance(value, float) and (
        not math.isfinite(value) or not value.is_integer()
    ):
        return None
    return int(value)


def shape(resource: Resource | None) -> str:
    """The form of a reading, for the diagnostics (no value)."""
    if resource is None:
        return "missing"
    items = _items(resource)
    if items is None:
        return "no_list"
    if not items:
        return "empty_list"
    first = items[0]
    if not isinstance(first, Mapping):
        return "no_object"
    mode = first.get("mode")
    if not isinstance(mode, str) or not mode:
        return "no_mode"
    if _duration(first.get("duration")) is None:
        return "no_whole_duration"
    return "ok" if mode in MODES else "other_mode"


def parse(resource: Resource | None) -> Shortcut | None:
    """The first element of a reading of the path; None for another shape."""
    if resource is None or resource.path != PATH:
        return None
    if shape(resource) not in ("ok", "other_mode"):
        return None
    items = _items(resource)
    assert items is not None  # checked by shape
    first = items[0]
    assert isinstance(first, Mapping)
    duration = _duration(first.get("duration"))
    assert duration is not None
    return Shortcut(str(first["mode"]), duration)


def writable(resource: Resource | None) -> bool:
    """A reading the controls may change: reported as writable and readable."""
    return (
        resource is not None
        and resource.metadata.writable
        and resource.metadata.available is not False
        and parse(resource) is not None
    )


def valid_duration(value: float) -> bool:
    """A whole number of hours from 1 to 24."""
    return (
        math.isfinite(value)
        and float(value).is_integer()
        and MIN_DURATION <= value <= MAX_DURATION
    )


def start_duration(shortcut: Shortcut | None) -> int:
    """The start duration without a preset: the one read if it is 1 to 24,
    else one hour."""
    if shortcut is not None and valid_duration(shortcut.duration):
        return shortcut.duration
    return DEFAULT_DURATION


def diagnostics(resources: Mapping[str, Resource]) -> Mapping[str, object]:
    """Whether the path is there, its form and whether it is writable."""
    resource = resources.get(PATH)
    return {
        "low_noise": {
            "present": resource is not None,
            "shape": shape(resource),
            "writable": bool(resource is not None and resource.metadata.writable),
        }
    }
