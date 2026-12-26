"""Stored accesses and bindings this version cannot use as stored.

X119: a later version may add a kind of local access with a marker of its own.
Going back to this version, the loader keeps such an access as stored but
unused (``StoredConnection.unknown_access``), the runtime never starts it, and
a repair note per access names what happened. The other accesses keep working.

Plan 6.6 (one mechanism for the unknown): the same holds for an access of a
kind this version does not know (a cloud of a later version) and for a
binding of a role it does not know (``plant_access.KNOWN_ROLES``): kept as
stored, never started, one note per access or binding (prefix
``unknown_access_``). And for two active clouds of one plant (after going
back to an older version or restoring a backup): the senior kind serves, the
other binding rests, a note per resting binding that no fix can resolve
(``two_cloud_accesses_``, Plan 3.4); changing the cloud access ends it.
Every note is worked out again from the stored configuration; nothing is
stored.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from .access_types import access_type
from .configuration import ConfigurationSnapshot
from .const import DOMAIN
from .plant_access import TWO_CLOUDS, binding_role, plant_access
from .repair_scope import repair_data, repair_id

UNKNOWN_ACCESS_ISSUE_PREFIX: Final = "unknown_local_access_"
UNKNOWN_KIND_ISSUE_PREFIX: Final = "unknown_access_"
TWO_CLOUDS_ISSUE_PREFIX: Final = "two_cloud_accesses_"
# The translation key of the notes of each prefix.
_TRANSLATION_KEYS: Final = MappingProxyType(
    {
        UNKNOWN_ACCESS_ISSUE_PREFIX: "unknown_local_access",
        UNKNOWN_KIND_ISSUE_PREFIX: "unknown_access",
        TWO_CLOUDS_ISSUE_PREFIX: TWO_CLOUDS,
    }
)


def _notes(
    entry: ConfigEntry[Any], snapshot: ConfigurationSnapshot
) -> dict[str, tuple[str, str, str | None]]:
    """Issue ID -> (prefix, access, binding) of every note the stored
    configuration needs now."""
    found: dict[str, tuple[str, str, str | None]] = {}
    for key, connection in snapshot.connections.items():
        if connection.unknown_access is not None:
            prefix = UNKNOWN_ACCESS_ISSUE_PREFIX
        elif access_type(connection.kind) is None:
            prefix = UNKNOWN_KIND_ISSUE_PREFIX
        else:
            continue
        found[repair_id(prefix, entry, key)] = (prefix, key, None)
    settings = snapshot.to_options()["bindings"]
    for key, binding in snapshot.bindings.items():
        setting = settings.get(key) if isinstance(settings, dict) else None
        if isinstance(setting, dict) and binding_role(setting) is None:
            prefix = UNKNOWN_KIND_ISSUE_PREFIX
            found[repair_id(prefix, entry, binding.connection_id, key)] = (
                prefix,
                binding.connection_id,
                key,
            )
    for access in plant_access(snapshot).values():
        for item in access.dormant if access.conflict else ():
            if item.reason != "conflict":
                continue
            connection_id = snapshot.bindings[item.binding_id].connection_id
            issue_id = repair_id(
                TWO_CLOUDS_ISSUE_PREFIX, entry, connection_id, item.binding_id
            )
            found[issue_id] = (TWO_CLOUDS_ISSUE_PREFIX, connection_id, item.binding_id)
    return found


def sync_unknown_access_issues(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    raised: set[str],
) -> set[str]:
    """Raise the notes the stored configuration needs and remove the notes
    of what no longer is (``raised``: the notes raised before). Returns the
    notes raised now."""
    current = _notes(entry, snapshot)
    for issue_id in raised - current.keys():
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, (prefix, connection_id, binding_id) in current.items():
        if issue_id in raised:
            continue
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=_TRANSLATION_KEYS[prefix],
            translation_placeholders={"title": entry.title},
            data=repair_data(entry, connection_id, binding_id),
        )
    return set(current)
