"""F-05: the temperatures of the uses of a WDDW2 water heater.

``/dhwCircuits/<circuit>/operationSetpoints`` (a ``stringMap``) lists a
temperature per use (bath, dishWash, eco, handWash, max, shower and others).
The values come either as one object (``{"bath": "43", ...}``) or as a list
of entries with ``key`` and ``value`` (and further fields such as
``validFrom``), as the vendor's app reads it. Both give one disabled,
read-only sensor per use in °C with a whole number; a value that is no whole
number is unknown. Nothing is written. Pure logic without Home Assistant
imports.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Final

from .pointt import Resource

_PATH: Final = re.compile(r"^/dhwCircuits/[^/]+/operationSetpoints$")
_KEY: Final = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}")


def is_operation_setpoints(path: str) -> bool:
    return _PATH.fullmatch(path) is not None


def whole_degrees(value: object) -> int | None:
    """A whole number of degrees, also as text ("43", "43.0")."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return None


def _pairs(item: Mapping[str, object]) -> list[tuple[object, object]]:
    """A list entry (its key and value) or the uses of an object."""
    if "key" in item and "value" in item:
        return [(item["key"], item["value"])]
    return list(item.items())


def setpoints(resource: Resource) -> dict[str, int | None]:
    """Each use and its temperature (None when it is no whole number), in
    the order the gateway lists them; the first entry of a use counts."""
    result: dict[str, int | None] = {}
    for item in resource.values:
        if not isinstance(item, dict):
            continue
        for key, value in _pairs(item):
            if isinstance(key, str) and _KEY.fullmatch(key) and key not in result:
                result[key] = whole_degrees(value)
    return result
