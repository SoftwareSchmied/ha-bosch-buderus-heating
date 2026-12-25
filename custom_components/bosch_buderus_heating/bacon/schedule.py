"""L-35: the schedule of a Bacon air purifier, shown read only.

The unit keeps its schedule in a shadow of its own (``shadows/schedule``),
asked for with ``shadows/schedule/get`` and answered on ``.../get/accepted``;
a change shows on ``.../update/accepted``. The configuration says whether
the schedule is switched on (``on``), which schedule is active (``idx``)
and lists the schedules with their mode and days. The integration asks for it
with each round of state reads, only for air purifiers, and shows it on one
binary sensor (``schedule_entities``); the switch points stay as sent,
without names. Writing the schedule is not offered: how the switch points of
a day are encoded is not established. Expected, untested on a real device.
"""

from __future__ import annotations

import math
from typing import Any, Final

from . import purifier
from .models import Device

GET: Final = "shadows/schedule/get"
UPDATE: Final = "shadows/schedule/update"
TOPICS: Final = frozenset({GET + "/accepted", UPDATE + "/accepted"})
# The fields of the configuration that are kept.
FIELDS: Final = ("env", "type", "tz", "on", "idx", "schedules")
# Limits of what is shown of the switch points.
MAX_DEPTH: Final = 6
MAX_ITEMS: Final = 64
MAX_TEXT: Final = 48
# Never shown: a schedule's own name is a user title.
_PRIVATE: Final = frozenset({"name"})


def offered(device: Device) -> bool:
    """Only air purifiers are asked for their schedule."""
    return purifier.family(device) is not None


def configuration(data: dict[str, Any]) -> dict[str, Any] | None:
    """The known fields of a schedule answer: a shadow (its reported state)
    or the configuration itself; None for a malformed shadow."""
    source: object = data
    if "state" in data:
        state = data["state"]
        if not isinstance(state, dict):
            return None
        source = state.get("reported", {})
        if not isinstance(source, dict):
            return None
    assert isinstance(source, dict)
    return {key: source[key] for key in FIELDS if key in source}


def switched_on(config: dict[str, Any] | None) -> bool | None:
    value = config.get("on") if config is not None else None
    return value if type(value) is bool else None


def active_index(config: dict[str, Any]) -> int | None:
    value = config.get("idx")
    return value if type(value) is int and value >= 0 else None


def _plain(value: object, depth: int = 0) -> object:
    """The value with only plain data, bounded in depth and size."""
    if depth > MAX_DEPTH:
        return None
    if isinstance(value, dict):
        return {
            key: _plain(item, depth + 1)
            for key, item in list(value.items())[:MAX_ITEMS]
            if isinstance(key, str) and len(key) <= MAX_TEXT and key not in _PRIVATE
        }
    if isinstance(value, list):
        return [_plain(item, depth + 1) for item in value[:MAX_ITEMS]]
    if isinstance(value, bool | int) or value is None:
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value if len(value) <= MAX_TEXT and value.isprintable() else None
    return None


def schedules(config: dict[str, Any]) -> list[object]:
    """Each schedule's mode and days as sent, without its name."""
    items = config.get("schedules")
    if not isinstance(items, list):
        return []
    return [
        {key: _plain(item[key], 1) for key in ("mode", "days") if key in item}
        for item in items[:MAX_ITEMS]
        if isinstance(item, dict)
    ]
