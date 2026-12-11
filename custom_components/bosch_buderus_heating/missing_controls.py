"""X149: a repair notice for controls that stay missing after a start.

A control (select, number, switch, climate or water heater) whose reading the
gateway answered before but no longer reports after a start (seen after a
power cut: HTTP 404 for the auxiliary heater mode) stays unavailable while the
search goes on (X148). Missing for at least ``MISSING_CONTROLS_DELAY`` in this
run, it is named in a repair notice of its gateway with the time it was first
missed. The notice is not fixable, comes in numbered parts of ``PAGE`` controls
(like X129) and goes away by itself once the control is back; a short gap
raises nothing. Readings without a control (sensors) are left out, and so are
disabled entities.

R111 (#111): the notice does not depend on the inventory alone. A select,
number or switch still in the registry whose setting the start-up discovery
asked for and the gateway answered as not there (404, 403 or another answer
about the path, also for a part above it) is named the same way after the
same delay, once Home Assistant shows it as no longer provided. An inventory
that stopped expecting the setting (a search series that ended, the age
limit) no longer hides it. No answer in time names nothing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_RESTORED
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .const import DOMAIN, MISSING_CONTROLS_ISSUE_PREFIX
from .entity_keys import semantic_key
from .repair_scope import repair_data, repair_id

MISSING_CONTROLS_DELAY: Final = timedelta(hours=1)
ISSUE_KEY: Final = "missing_controls"
# Controls per notice; more come in numbered parts.
PAGE: Final = 50
# The end of the unique ID of each kind of control, and its platforms.
_SUFFIXES: Final = (
    (":control", frozenset({"select", "number", "switch"})),
    (":climate", frozenset({"climate"})),
    (":water_heater", frozenset({"water_heater"})),
)
# Controls named after their root whose mode decides whether they exist.
_ROOT_CONTROLS: Final = frozenset({"climate", "water_heater"})
# R111: the controls of one setting each, whose path follows from their key.
_SETTING_CONTROLS: Final = frozenset({"select", "number", "switch"})

type MissingControl = tuple[str, str, datetime]


def _control_key(item: er.RegistryEntry, gateway_id: str) -> str | None:
    """The key of the reading a control of this gateway changes, or None."""
    prefix = f"{gateway_id}:"
    if item.platform != DOMAIN or not item.unique_id.startswith(prefix):
        return None
    rest = item.unique_id.removeprefix(prefix)
    for suffix, platforms in _SUFFIXES:
        if item.domain in platforms and rest.endswith(suffix):
            return rest.removesuffix(suffix)
    return None


def _belongs(key: str, platform: str, path: str) -> bool:
    """The missing path is the control's reading, a part above it or, for a
    climate or water heater, the operation mode of its root."""
    missing = semantic_key(path, None)
    return (
        key == missing
        or key.startswith(f"{missing}:")
        or (platform in _ROOT_CONTROLS and missing == f"{key}:operationMode")
    )


def unoffered_settings(
    hass: HomeAssistant,
    entry_id: str,
    gateway_id: str,
    refused: Mapping[str, bool],
) -> frozenset[str]:
    """R111: the paths of the settings of enabled controls in the registry
    that the gateway answered as not there.

    ``refused``: for each path the discovery asked for, whether the gateway
    answered that it does not offer it (true) or gave it or no answer (false).
    The path of a control is its key; without an answer for it, the nearest
    part above it with one decides.
    """
    found: set[str] = set()
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        if item.disabled_by is not None or item.domain not in _SETTING_CONTROLS:
            continue
        key = _control_key(item, gateway_id)
        if key is None:
            continue
        path = "/" + key.replace(":", "/")
        part = path
        while part:
            if part in refused:
                if refused[part]:
                    found.add(path)
                break
            part = part.rpartition("/")[0]
    return frozenset(found)


def _provided(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether an entity shows a state of its own; Home Assistant marks the
    state of a registry entry that no entity claims as restored."""
    state = hass.states.get(entity_id)
    return state is not None and not state.attributes.get(ATTR_RESTORED, False)


def missing_controls(
    hass: HomeAssistant,
    entry_id: str,
    gateway_id: str,
    missing: Mapping[str, datetime],
    now: datetime,
    unoffered: Mapping[str, datetime] | None = None,
) -> list[MissingControl]:
    """Name, entity ID and first missed time of each enabled control of the
    gateway whose reading has been missing for at least the delay.

    ``unoffered`` (R111): settings the gateway answered as not there, with
    the time they were first noticed; they name only controls that are no
    longer provided.
    """
    overdue = {
        path: since
        for path, since in missing.items()
        if now - since >= MISSING_CONTROLS_DELAY
    }
    refused = {
        path: since
        for path, since in (unoffered or {}).items()
        if now - since >= MISSING_CONTROLS_DELAY
    }
    if not overdue and not refused:
        return []
    found: list[MissingControl] = []
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry_id):
        if item.disabled_by is not None:
            continue
        key = _control_key(item, gateway_id)
        if key is None:
            continue
        times = [
            since for path, since in overdue.items() if _belongs(key, item.domain, path)
        ]
        if refused and not _provided(hass, item.entity_id):
            times += [
                since
                for path, since in refused.items()
                if _belongs(key, item.domain, path)
            ]
        if times:
            name = item.name or item.original_name or item.entity_id
            found.append((name, item.entity_id, min(times)))
    return sorted(found, key=lambda control: (control[2], control[1]))


def _line(control: MissingControl) -> str:
    name, entity_id, since = control
    return f"{name} ({entity_id}): {dt_util.as_local(since):%Y-%m-%d %H:%M}"


class MissingControlsNotice:
    """The repair notice of one gateway's missing controls."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        connection_id: str | None,
        gateway_id: str,
    ) -> None:
        self._hass = hass
        self._data = repair_data(entry, connection_id or "")
        self._first = repair_id(
            MISSING_CONTROLS_ISSUE_PREFIX, entry, connection_id or "", gateway_id
        )
        if entry.version != 4:
            # One notice per gateway also where the ID has no gateway part.
            digest = hashlib.sha256(gateway_id.encode()).hexdigest()[:12]
            self._first += f"_{digest}"
        self._shown: tuple[MissingControl, ...] = ()
        self._pages = 0

    @property
    def count(self) -> int:
        """The controls the notice names now."""
        return len(self._shown)

    def _issue_id(self, number: int) -> str:
        return self._first if number == 1 else f"{self._first}_{number}"

    def update(self, controls: Sequence[MissingControl]) -> None:
        """Show these controls; none removes the notice."""
        shown = tuple(controls)
        if shown == self._shown:
            return
        pages = [shown[start : start + PAGE] for start in range(0, len(shown), PAGE)]
        for number, page in enumerate(pages, 1):
            placeholders = {
                "count": str(len(shown)),
                "entities": "; ".join(_line(control) for control in page),
            }
            if len(pages) > 1:
                placeholders |= {"page": str(number), "pages": str(len(pages))}
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                self._issue_id(number),
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.WARNING,
                # Removing the entry removes its notices.
                data=self._data,
                translation_key=ISSUE_KEY if len(pages) == 1 else f"{ISSUE_KEY}_pages",
                translation_placeholders=placeholders,
            )
        for number in range(len(pages) + 1, self._pages + 1):
            ir.async_delete_issue(self._hass, DOMAIN, self._issue_id(number))
        self._shown, self._pages = shown, len(pages)

    def clear(self) -> None:
        """The gateway stops: its notice goes (a new start shows it again)."""
        self.update(())
