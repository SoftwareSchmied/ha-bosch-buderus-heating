"""X119: a stored local access of a kind this version does not know.

A later version may add a kind of local access with a marker of its own. Going
back to this version, the loader keeps such an access as stored but unused
(``StoredConnection.unknown_access``), the runtime never starts it, and a
repair note per access names what happened. The other accesses keep working.
"""

from __future__ import annotations

from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .configuration import ConfigurationSnapshot
from .const import DOMAIN
from .repair_scope import repair_data, repair_id

UNKNOWN_ACCESS_ISSUE_PREFIX: Final = "unknown_local_access_"


def sync_unknown_access_issues(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    raised: set[str],
) -> set[str]:
    """Raise a note per local access of an unknown kind and remove the notes
    of accesses that no longer are (``raised``: the notes raised before).
    Returns the notes raised now."""
    current = {
        repair_id(UNKNOWN_ACCESS_ISSUE_PREFIX, entry, key): key
        for key, connection in snapshot.connections.items()
        if connection.unknown_access is not None
    }
    for issue_id in raised - current.keys():
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, key in current.items():
        if issue_id in raised:
            continue
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="unknown_local_access",
            translation_placeholders={"title": entry.title},
            data=repair_data(entry, key),
        )
    return set(current)
