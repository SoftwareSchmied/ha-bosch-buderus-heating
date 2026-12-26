"""The one lock per entry of the commands that must never save at the same
time (Plan 4.5 step 5, 6.3): the local setup (local_handover), the
replacement of an Open Web API key (open_web_api_key_entry.apply_key) and
the cloud change of a plant (cloud_change). Two of them never interleave
their check and their save (mutant M-52)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final, cast

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

# The place of the locks in hass.data (named after the first command that
# took it, Plan 4.5).
LOCKS: Final = f"{DOMAIN}.local_handover_locks"


def entry_lock(hass: HomeAssistant, entry_id: str) -> asyncio.Lock:
    """The lock of the entry's access commands (module docstring)."""
    locks = cast(dict[str, asyncio.Lock], hass.data.setdefault(LOCKS, {}))
    return locks.setdefault(entry_id, asyncio.Lock())
