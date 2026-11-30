"""The empty value of a free iCom holiday slot, kept for a full calendar.

A slot whose gateway has no delete resource is deleted by setting its dates
to the empty value of a free slot (``legacy_holiday_writes``). With every
slot taken there is none to read, so the empty value last seen on the
gateway is kept in a private file per entry and gateway, only for an iCom
gateway with such slots. It holds one of the three known empty values and
nothing else; its name holds the entry ID and a hash of the gateway, never
the gateway ID. The file of a removed entry goes with it (``store_cleanup``).
"""

from __future__ import annotations

import hashlib
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .legacy_holidays import ICOM_EMPTY_PERIODS

ICOM_HOLIDAY_MARKER_VERSION = 1


def icom_holiday_marker_key(entry_id: str, gateway_id: str) -> str:
    """The name of the file of one gateway, without its identifier."""
    digest = hashlib.sha256(gateway_id.encode()).hexdigest()[:16]
    return f"{DOMAIN}.icom_holiday_marker.{entry_id}.{digest}"


def icom_holiday_marker_store(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> Store[dict[str, Any]]:
    return Store(
        hass,
        ICOM_HOLIDAY_MARKER_VERSION,
        icom_holiday_marker_key(entry_id, gateway_id),
        private=True,
    )


async def async_load_icom_holiday_marker(store: Store[dict[str, Any]]) -> str | None:
    """The kept empty value; any other content counts as none."""
    data = await store.async_load()
    marker = data.get("marker") if isinstance(data, dict) else None
    return marker if isinstance(marker, str) and marker in ICOM_EMPTY_PERIODS else None


async def async_remove_icom_holiday_marker(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> None:
    """Delete the file of one gateway of a removed entry; none is fine."""
    await icom_holiday_marker_store(hass, entry_id, gateway_id).async_remove()
