"""The wallbox settings, per wallbox (X118, P48B).

Three settings belong to a wallbox: authentication before a start, the
optional authentication name and reading the charging history. Each wallbox
keeps them in its own block under ``wallboxes`` in the entry options, keyed
by an opaque hash of its gateway ID (never the ID itself), also when the
entry has a single wallbox. A wallbox without a block, such as one added
later, has the defaults (all off, no name).

Up to 0.9.3 the entry options held the three settings once, on the top
level, for every wallbox of the entry. At the first start with this version
they move once into the block of each wallbox the entry already had (one
with an entity of this entry in the entity registry, see
``async_migrate_wallbox_settings``) and leave the top level; a wallbox that
appears later does not take them over.

The block holds the same values as the top level did; like them it is never
put into the diagnostics.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .log_helpers import log_failure

if TYPE_CHECKING:
    from .wallbox import WallboxCoordinator

_LOGGER = logging.getLogger(__name__)

OPTION_AUTHENTICATE: Final = "wallbox_authentication"
OPTION_AUTHENTICATION_NAME: Final = "wallbox_authentication_name"
OPTION_WALLBOX_HISTORY: Final = "wallbox_history"
# The blocks of the single wallboxes, keyed by ``wallbox_key``.
OPTION_WALLBOXES: Final = "wallboxes"
SETTINGS: Final = frozenset(
    {OPTION_AUTHENTICATE, OPTION_AUTHENTICATION_NAME, OPTION_WALLBOX_HISTORY}
)
# The unique IDs of all wallbox entities: ``<gateway ID>:wallbox:cp0:<key>``.
_WALLBOX_UNIQUE_ID: Final = re.compile(r"(?P<gateway>[^:]+):wallbox:cp0:.+")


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
    """The settings of a wallbox: only its own block, never another one."""
    return own_block(options, key) if key is not None else {}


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


def stored_blocks(options: Mapping[str, object]) -> dict[str, Any]:
    """A copy of the stored blocks; a broken ``wallboxes`` value gives none."""
    stored = options.get(OPTION_WALLBOXES)
    if not isinstance(stored, Mapping):
        return {}
    return {key: value for key, value in stored.items() if isinstance(key, str)}


def migrated_options(
    options: Mapping[str, object], gateway_ids: Iterable[str]
) -> dict[str, object] | None:
    """The options with the settings of the entry moved into the blocks of
    these wallboxes; None when the top level holds none of them.

    A setting of the entry wins over the one a block already has: blocks and
    settings of the entry exist together only after a way back to 0.9.3,
    which keeps the blocks and saves the settings set there again on the top
    level, so those are the newer ones. A setting only the block has stays.
    Without any wallbox the settings of the entry are dropped: they belong to
    no wallbox, and one that appears later starts with the defaults.
    """
    legacy = {name: options[name] for name in SETTINGS if name in options}
    if not legacy:
        return None
    result = {name: value for name, value in options.items() if name not in SETTINGS}
    blocks = stored_blocks(options)
    for gateway_id in sorted(set(gateway_ids)):
        key = wallbox_key(gateway_id)
        blocks[key] = {**own_block(options, key), **legacy}
    if blocks:
        result[OPTION_WALLBOXES] = blocks
    else:
        result.pop(OPTION_WALLBOXES, None)
    return result


@callback
def registered_wallboxes(hass: HomeAssistant, entry_id: str) -> set[str]:
    """The gateway IDs of the wallboxes this entry has entities of."""
    found: set[str] = set()
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        if entity.platform != DOMAIN:
            continue
        if match := _WALLBOX_UNIQUE_ID.fullmatch(entity.unique_id):
            found.add(match["gateway"])
    return found


@callback
def async_migrate_wallbox_settings(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> None:
    """Once: move the wallbox settings of the entry to the wallboxes it has.

    Runs at the start of the entry before any wallbox reads its settings.
    The wallboxes the entry already had are those with an entity in the
    entity registry; this does not depend on the cloud answering at this
    start, and a deselected wallbox keeps its entities and so its settings.
    Never keeps the entry from starting; a failure leaves the top level for
    the next start (until then the wallboxes have the defaults).
    """
    try:
        options = migrated_options(
            entry.options, registered_wallboxes(hass, entry.entry_id)
        )
        if options is None:
            return
        hass.config_entries.async_update_entry(entry, options=options)
    except Exception as err:  # optional: the entry starts in any case
        log_failure(
            _LOGGER,
            logging.WARNING,
            "The wallbox settings could not be moved to the wallboxes",
            error=err,
        )
