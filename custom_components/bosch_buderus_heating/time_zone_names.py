"""The IANA time zone names of this system, read once outside the event loop.

The time zone selections (the gateway, R-34; a room controller, L-21) offer
these names where the device lists none. They are read once in the executor
(``async_load_zone_names``, before the selections are built) and then
kept; before that, no names are known and no such selection offers any.
"""

from __future__ import annotations

import zoneinfo
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_MAX_NAME_LENGTH: Final = 64

# The IANA names, read once in the executor (``async_load_zone_names``).
_ZONE_NAMES: list[tuple[str, ...]] = []
_ZONE_NAME_SET: list[tuple[tuple[str, ...], frozenset[str]]] = []


def valid_name(value: object) -> bool:
    """A printable text of at most 64 characters without outer blanks."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= _MAX_NAME_LENGTH
        and value.isprintable()
        and value == value.strip()
    )


def _read_zone_names() -> tuple[str, ...]:
    """Every IANA name of the time zone database, sorted (disk access)."""
    try:
        names = zoneinfo.available_timezones()
    except OSError:
        return ()
    return tuple(sorted(name for name in names if valid_name(name)))


async def async_load_zone_names(hass: HomeAssistant) -> tuple[str, ...]:
    """The IANA names; read once in the executor, then kept."""
    if not _ZONE_NAMES:
        _ZONE_NAMES.append(await hass.async_add_executor_job(_read_zone_names))
    return _ZONE_NAMES[0]


def loaded_zone_names() -> tuple[str, ...]:
    """The IANA names once loaded, else none."""
    return _ZONE_NAMES[0] if _ZONE_NAMES else ()


def loaded_zone_name_set() -> frozenset[str]:
    """The IANA names once loaded as a set (kept per loaded tuple)."""
    names = loaded_zone_names()
    if not _ZONE_NAME_SET or _ZONE_NAME_SET[0][0] is not names:
        _ZONE_NAME_SET[:] = [(names, frozenset(names))]
    return _ZONE_NAME_SET[0][1]
