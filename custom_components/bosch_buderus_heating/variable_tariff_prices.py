"""The prices and the support status of the variable tariff of a K30/K40.

Pure data without Home Assistant entities, like ``variable_tariff_controls``.

- ``/system/variableTariff/priceInfo`` (F-07) lists the prices of the day,
  each entry with ``validFrom``, ``validTo``, ``price``, ``indication`` and
  ``status``. Each part shows the entry that is valid now (``validFrom`` <=
  now < ``validTo``), no value without one. ``indication`` reads like the
  app: -1 low, 1 high, any other number neutral; no value without a number.
  ``status`` is ``ok``, ``missing``, ``out_of_range``, ``not_processed``, any
  other text ``unknown``. The price shows the list of the day as an
  attribute (not recorded). A time without an offset counts in the time zone
  of Home Assistant. Besides the regular reading, the list of the current day
  is read once a day with ``?interval=<day>`` like the app (``PriceDay``);
  that answer counts while it is for today.
- ``/system/variableTariff/currentPriceCatagorization`` (L-44) is a number;
  a second sensor shows it as low, neutral or high with the same rule, no
  value without a number. The number keeps its sensor and statistics.
- ``/system/variableTariff/supportStatus`` (L-45) lists ``vta_gateway``,
  ``blocked``, ``in_evaluation`` and ``not_supported``. The state: ``vta_gateway``
  when it is listed, else ``blocked``, else ``in_evaluation``, else
  ``not_supported``; the older states ``active`` and ``supported`` stay
  known. Attributes: whether the tariff is offered (``vta_gateway`` or
  ``blocked`` listed) and the known entries. Unknown entries drop out like
  in the app; a list of only unknown entries shows its first one.

Expected, confirmed only on the form of one real K40 answer.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime, tzinfo
from typing import Final

from homeassistant.util import dt as dt_util

from .numbers import finite_number_or_text
from .pointt import Resource

PRICE_INFO_PATH: Final = "/system/variableTariff/priceInfo"
PRICE_LEVEL_PATH: Final = "/system/variableTariff/currentPriceCatagorization"
SUPPORT_STATUS_PATH: Final = "/system/variableTariff/supportStatus"

PRICE_KEY: Final = "price"
INDICATION_KEY: Final = "indication"
STATUS_KEY: Final = "status"
VALID_FROM_KEY: Final = "validFrom"
VALID_TO_KEY: Final = "validTo"
# The parts of an entry, in the order of the sensors.
ENTRY_KEYS: Final = (
    PRICE_KEY,
    INDICATION_KEY,
    STATUS_KEY,
    VALID_FROM_KEY,
    VALID_TO_KEY,
)
TIME_KEYS: Final = frozenset({VALID_FROM_KEY, VALID_TO_KEY})

LEVELS: Final = ("low", "neutral", "high")
STATUSES: Final = ("ok", "missing", "out_of_range", "not_processed", "unknown")
UNKNOWN_STATUS: Final = "unknown"
# The level of the current price as a separate sensor (subkey of its ID).
LEVEL_SUBKEY: Final = "price_level"
LEVEL_TRANSLATION_KEY: Final = "price_level"
INDICATION_TRANSLATION_KEY: Final = "price_indication"
STATUS_TRANSLATION_KEY: Final = "price_status"
# The attribute of the price with the entries of the day.
DAY_ATTRIBUTE: Final = "prices_today"

AVAILABLE: Final = "vta_gateway"
BLOCKED: Final = "blocked"
IN_EVALUATION: Final = "in_evaluation"
NOT_SUPPORTED: Final = "not_supported"
SUPPORT_ORDER: Final = (AVAILABLE, BLOCKED, IN_EVALUATION, NOT_SUPPORTED)
# The states of earlier releases, kept as options.
LEGACY_SUPPORT: Final = ("supported", "active")
SUPPORT_OPTIONS: Final = (*SUPPORT_ORDER, *LEGACY_SUPPORT)


def _number(value: object) -> float | None:
    """A finite number, also as a short text (a string map sends text)."""
    if isinstance(value, bool):
        return None
    return finite_number_or_text(value, max_length=32)


def level(value: object) -> str | None:
    """-1 low, 1 high, any other number neutral; None without a number
    (also a number as text, as the gateway may send it)."""
    if isinstance(value, bool):
        return None
    number = _number(value)
    if number is None:
        return None
    if math.isclose(number, -1.0):
        return "low"
    if math.isclose(number, 1.0):
        return "high"
    return "neutral"


def status(value: object) -> str | None:
    """The status of an entry; ``unknown`` for any other text, None
    without one."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    return text if text in STATUSES else UNKNOWN_STATUS


def parse_time(value: object, zone: tzinfo) -> datetime | None:
    """A time of an entry; one without an offset counts in ``zone``."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt_util.parse_datetime(value.strip())
    except ValueError:
        parsed = None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed


def entries(resource: Resource | None) -> tuple[Mapping[str, object], ...]:
    """The entries of the list (objects only)."""
    if resource is None:
        return ()
    found = [item for item in resource.values if isinstance(item, Mapping)]
    if not found and isinstance(resource.value, list):
        found = [item for item in resource.value if isinstance(item, Mapping)]
    return tuple(found)


def current_entry(
    items: Iterable[Mapping[str, object]], now: datetime, zone: tzinfo
) -> Mapping[str, object] | None:
    """The entry valid at ``now`` (``validFrom`` <= now < ``validTo``)."""
    for item in items:
        start = parse_time(item.get(VALID_FROM_KEY), zone)
        end = parse_time(item.get(VALID_TO_KEY), zone)
        if start is not None and end is not None and start <= now < end:
            return item
    return None


def part_value(
    item: Mapping[str, object] | None, key: str, zone: tzinfo
) -> str | float | datetime | None:
    """The value of one part of the current entry as its sensor shows it."""
    if item is None:
        return None
    value = item.get(key)
    if key == INDICATION_KEY:
        return level(value)
    if key == STATUS_KEY:
        return status(value)
    if key in TIME_KEYS:
        return parse_time(value, zone)
    if key == PRICE_KEY:
        return None if isinstance(value, bool) else _number(value)
    if isinstance(value, (bool, list, dict)):
        return None
    return value if isinstance(value, (str, int, float)) else None


def day_list(
    items: Iterable[Mapping[str, object]], zone: tzinfo
) -> list[dict[str, object]]:
    """The entries of the day for the attribute: start, end and price."""
    result: list[dict[str, object]] = []
    for item in items:
        start = parse_time(item.get(VALID_FROM_KEY), zone)
        end = parse_time(item.get(VALID_TO_KEY), zone)
        price = item.get(PRICE_KEY)
        result.append(
            {
                "start": start.isoformat() if start is not None else None,
                "end": end.isoformat() if end is not None else None,
                "price": None if isinstance(price, bool) else _number(price),
            }
        )
    return result


def support_entries(resource: Resource | None) -> tuple[str, ...]:
    """The known entries of the support status, in the order reported."""
    if resource is None:
        return ()
    known = set(SUPPORT_OPTIONS)
    return tuple(
        dict.fromkeys(
            item.strip()
            for item in resource.values
            if isinstance(item, str) and item.strip() in known
        )
    )


def support_state(resource: Resource | None) -> str | None:
    """The state of the support status (see the module); None without an
    entry."""
    if resource is None:
        return None
    found = support_entries(resource)
    for state in (*SUPPORT_ORDER, *LEGACY_SUPPORT):
        if state in found:
            return state
    return next(
        (
            item.strip()
            for item in resource.values
            if isinstance(item, str) and item.strip()
        ),
        None,
    )


def support_attributes(resource: Resource | None) -> dict[str, object]:
    """Whether the variable tariff is offered and the known entries."""
    found = support_entries(resource)
    return {
        "offered": AVAILABLE in found or BLOCKED in found,
        "entries": list(found),
    }
