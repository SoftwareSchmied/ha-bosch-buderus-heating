"""The wallbox settings, per wallbox (X118).

Three settings belong to a wallbox: authentication before a start, the
optional authentication name and reading the charging history. The entry
options hold them on the top level (the setting of the entry). With more than
one wallbox, each wallbox can have its own block under ``wallboxes``, keyed
by an opaque hash of its gateway ID (never the ID itself). A setting missing
in that block falls back to the setting of the entry, so a wallbox without a
block, such as one added later, follows the entry.

The block holds the same values as the top level; like them it is never put
into the diagnostics.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from .wallbox import WallboxCoordinator

OPTION_AUTHENTICATE: Final = "wallbox_authentication"
OPTION_AUTHENTICATION_NAME: Final = "wallbox_authentication_name"
OPTION_WALLBOX_HISTORY: Final = "wallbox_history"
# The blocks of the single wallboxes, keyed by ``wallbox_key``.
OPTION_WALLBOXES: Final = "wallboxes"
SETTINGS: Final = frozenset(
    {OPTION_AUTHENTICATE, OPTION_AUTHENTICATION_NAME, OPTION_WALLBOX_HISTORY}
)


def wallbox_key(gateway_id: str) -> str:
    """An opaque local key instead of the cloud identifier of the wallbox."""
    return hashlib.sha256(gateway_id.encode()).hexdigest()[:24]


def own_block(options: Mapping[str, object] | None, key: str) -> dict[str, object]:
    """The settings stored for one wallbox; empty without (or with a broken)
    block."""
    blocks = options.get(OPTION_WALLBOXES) if options is not None else None
    block = blocks.get(key) if isinstance(blocks, Mapping) else None
    if not isinstance(block, Mapping):
        return {}
    return {name: value for name, value in block.items() if name in SETTINGS}


def settings_for_key(
    options: Mapping[str, object] | None, key: str | None
) -> dict[str, object]:
    """The settings of a wallbox: its own block over the entry setting."""
    merged = {
        name: options[name]
        for name in SETTINGS
        if options is not None and name in options
    }
    if key is not None:
        merged.update(own_block(options, key))
    return merged


def wallbox_settings(
    options: Mapping[str, object] | None, gateway_id: str
) -> dict[str, object]:
    """The settings that apply to the wallbox with this gateway ID."""
    return settings_for_key(options, wallbox_key(gateway_id))


def coordinator_settings(coordinator: WallboxCoordinator) -> dict[str, object]:
    """The settings that apply to the wallbox of this coordinator."""
    entry = coordinator.config_entry
    if entry is None:
        return {}
    return wallbox_settings(entry.options, coordinator.gateway.gateway_id)
