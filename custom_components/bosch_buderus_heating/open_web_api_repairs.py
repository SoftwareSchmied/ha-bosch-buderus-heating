"""The repair notes of the Open Web API accesses (Plan 6.6; package OA-UX3).

Four notes per access with a key, each worked out again from what is stored
and what the running access says; the notes themselves are not stored:

- ``open_web_api_key_expires_soon_`` (access, fixable): the stored expiry date
  of the key is near (30 days before, 14 for a validity of at most 90 days,
  3 for 7 days; ``reminder_due``). It ends once a new key is saved or the
  date is unknown.
- ``open_web_api_key_read_only_`` (access, fixable): the key may only read
  (the first 403 on a PUT, ``permission``). Every key entry ends it (the
  permission is unknown again).
- ``open_web_api_gateway_not_supported_`` (binding): the Open Web API does
  not serve a gateway (422 and failed checks after 15 min, 1 h and 6 h; the
  provider decides when the note is due). It ends with a good answer or
  when the system is deselected.
- ``open_web_api_access_ended_`` (access): every path answered 404 in two
  searches an hour apart and the list of the key confirmed it (F-59 c), or
  a new key of an access refused for an hour was refused too (F-59 b). It
  ends with the first good answer.

A fact the running access does not know yet (a fresh provider after a
reload or a restart without a stored state) leaves its note as raised; the
provider's facts outlast a reload and a restart in the store of the request
gate (ON-2 P10).

Both fixable notes open one flow, "Replace key" (repairs.py). The notes
follow the runtime of the entry (every notification, and once an hour for
the date) only while the entry has an access with a key; an entry without
one never starts the hourly check. Texts hold only the title of the entry,
a count of days and the last characters of a gateway (B-083); lists appear
only in a flow.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .configuration import ConfigurationSnapshot
from .configuration_management import section
from .const import DOMAIN
from .managed_open_web_api import OPEN_WEB_API_KIND, OpenWebApiConnection
from .open_web_api_key_entry import bound_gateways, reminder_due
from .repair_scope import repair_data, repair_id

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime

EXPIRES_SOON_PREFIX: Final = "open_web_api_key_expires_soon_"
READ_ONLY_PREFIX: Final = "open_web_api_key_read_only_"
NOT_SUPPORTED_PREFIX: Final = "open_web_api_gateway_not_supported_"
ACCESS_ENDED_PREFIX: Final = "open_web_api_access_ended_"
# The translation key of the notes of each prefix.
TRANSLATION_KEYS: Final[Mapping[str, str]] = MappingProxyType(
    {
        EXPIRES_SOON_PREFIX: "open_web_api_key_expires_soon",
        READ_ONLY_PREFIX: "open_web_api_key_read_only",
        NOT_SUPPORTED_PREFIX: "open_web_api_gateway_not_supported",
        ACCESS_ENDED_PREFIX: "open_web_api_access_ended",
    }
)
# The notes with the flow "Replace key".
FIXABLE: Final = frozenset({EXPIRES_SOON_PREFIX, READ_ONLY_PREFIX})
_SEVERITY: Final[Mapping[str, ir.IssueSeverity]] = MappingProxyType(
    {
        EXPIRES_SOON_PREFIX: ir.IssueSeverity.WARNING,
        READ_ONLY_PREFIX: ir.IssueSeverity.WARNING,
        NOT_SUPPORTED_PREFIX: ir.IssueSeverity.WARNING,
        ACCESS_ENDED_PREFIX: ir.IssueSeverity.ERROR,
    }
)
# The date of the reminder is looked at again this often.
CHECK_INTERVAL: Final = timedelta(hours=1)
READ_ONLY: Final = "read_only"


@dataclass(frozen=True, slots=True)
class AccessFacts:
    """What a running access with a key says: what its key may do, whether
    the Open Web API ended for it and the gateways whose note is due."""

    permission: str | None = None
    # ON-2 P10: None while not known (a fresh provider without a stored
    # state); its note then stays as raised.
    ended: bool | None = None
    unsupported: frozenset[str] = frozenset()
    # The gateways whose state is not known yet: their notes stay as raised.
    unknown: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Note:
    """One note the stored configuration and the running access need now."""

    prefix: str
    connection_id: str
    binding_id: str | None = None
    placeholders: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )


def access_facts(driver: object, gateways: Iterable[str]) -> AccessFacts | None:
    """The facts of a running access with a key; None while it has no
    provider (switched off, connecting, stopped). Reads only; sends nothing."""
    if not isinstance(driver, OpenWebApiConnection) or driver.provider is None:
        return None
    provider = driver.provider
    states = {gateway: provider.unsupported_known(gateway) for gateway in gateways}
    return AccessFacts(
        permission=provider.permission,
        ended=provider.access_ended,
        unsupported=frozenset(gateway for gateway, due in states.items() if due),
        unknown=frozenset(gateway for gateway, due in states.items() if due is None),
    )


def days_left(settings: Mapping[str, object], today: date) -> int | None:
    """The days until the stored expiry date of a key (0 once it passed);
    None without a readable date."""
    expiry = settings.get("key_expiry")
    if not isinstance(expiry, str):
        return None
    try:
        return max(0, (date.fromisoformat(expiry) - today).days)
    except ValueError:
        return None


def wanted_notes(
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    facts: Mapping[str, AccessFacts | None],
    today: date,
    raised: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, Note]:
    """Issue ID -> note of every note the accesses with a key need now; a
    switched-off access needs none. While an access has no facts (None: not
    connected yet, starting after a reload) its notes of the running access
    raised before (``raised``) stay as they are: unknown is not resolved,
    and a note the user ignored stays ignored (RV-OA-UX3 K-1)."""
    kept = raised or {}
    options = snapshot.to_options()
    accesses = section(options, "connections")
    switches = section(options, "bindings")
    title = {"title": entry.title}
    found: dict[str, Note] = {}

    def add(prefix: str, key: str, binding: str | None = None, **extra: str) -> None:
        found[repair_id(prefix, entry, key, binding)] = Note(
            prefix, key, binding, MappingProxyType({**title, **extra})
        )

    def keep(key: str, binding: str | None, *prefixes: str) -> None:
        for prefix in prefixes:
            issue_id = repair_id(prefix, entry, key, binding)
            if issue_id in kept:
                found[issue_id] = Note(
                    prefix, key, binding, MappingProxyType(dict(kept[issue_id]))
                )

    for key, connection in snapshot.connections.items():
        settings = accesses.get(key, {})
        if connection.kind != OPEN_WEB_API_KIND or settings.get("enabled") is False:
            continue
        if reminder_due(settings, today):
            add(EXPIRES_SOON_PREFIX, key, days=str(days_left(settings, today)))
        fact = facts.get(key)
        switched_on = [
            (binding, gateway)
            for binding, gateway in sorted(bound_gateways(snapshot, key).items())
            if switches.get(binding, {}).get("enabled")
        ]
        if fact is None:
            keep(key, None, READ_ONLY_PREFIX, ACCESS_ENDED_PREFIX)
            for binding, _gateway in switched_on:
                keep(key, binding, NOT_SUPPORTED_PREFIX)
            continue
        if fact.permission == READ_ONLY:
            add(READ_ONLY_PREFIX, key)
        if fact.ended:
            add(ACCESS_ENDED_PREFIX, key)
        elif fact.ended is None:
            # Not known yet (RV-OA-UX3 W-1): unknown is not resolved.
            keep(key, None, ACCESS_ENDED_PREFIX)
        for binding, gateway in switched_on:
            if gateway in fact.unsupported:
                add(NOT_SUPPORTED_PREFIX, key, binding, gateway=f"…{gateway[-4:]}")
            elif gateway in fact.unknown:
                keep(key, binding, NOT_SUPPORTED_PREFIX)
    return found


def raised_notes(hass: HomeAssistant, entry_id: str) -> dict[str, Mapping[str, str]]:
    """The active notes of these prefixes an entry has in the registry now
    (also from before a reload), with their placeholders. After a restart
    Home Assistant keeps a note only as inactive with its "ignored" state;
    raising it again makes it active and keeps that state."""
    registry = ir.async_get(hass)
    return {
        issue_id: MappingProxyType(dict(issue.translation_placeholders or {}))
        for (domain, issue_id), issue in tuple(registry.issues.items())
        if domain == DOMAIN
        and issue.active
        and issue_id.startswith(tuple(TRANSLATION_KEYS))
        and (issue.data or {}).get("entry_id") == entry_id
    }


def sync_notes(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    wanted: Mapping[str, Note],
    raised: Mapping[str, Mapping[str, str]],
) -> dict[str, Mapping[str, str]]:
    """Raise the notes needed now (again when a placeholder changed) and
    remove the notes raised before that are no longer needed. Returns the
    notes raised now."""
    for issue_id in raised.keys() - wanted.keys():
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    for issue_id, note in wanted.items():
        if raised.get(issue_id) == note.placeholders:
            continue
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=note.prefix in FIXABLE,
            severity=_SEVERITY[note.prefix],
            translation_key=TRANSLATION_KEYS[note.prefix],
            translation_placeholders=dict(note.placeholders),
            data=repair_data(entry, note.connection_id, note.binding_id),
        )
    return {issue_id: note.placeholders for issue_id, note in wanted.items()}


class OpenWebApiNotes:
    """Follows the runtime of one entry and keeps its notes of the accesses
    with a key up to date; the hourly check of the date runs only while the
    entry has such an access."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: ConnectionRuntime,
        today: Callable[[], date] | None = None,
    ) -> None:
        self.hass, self.entry, self.runtime = hass, entry, runtime
        self._today = today or (lambda: dt_util.now().date())
        self._timer: Callable[[], None] | None = None
        self._unsubscribe: Callable[[], None] | None = None

    def start(self) -> Callable[[], None]:
        """Follow the runtime and work the notes out once at once (a note of
        the date needs no notification); returns the call that stops it."""
        self._unsubscribe = self.runtime.subscribe(self.refresh, local_values=False)
        self.refresh()
        return self.stop

    @callback
    def stop(self) -> None:
        """Stop following; the notes stay (worked out again with the next
        start, a note a user ignored stays ignored)."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._stop_timer()

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer()
            self._timer = None

    @callback
    def _tick(self, _now: datetime) -> None:
        self.refresh()

    @callback
    def refresh(self) -> None:
        """Work the notes out again from the snapshot and the running
        accesses (a runtime notification or the hourly check)."""
        snapshot = self.runtime.snapshot
        keys = [
            key
            for key, connection in snapshot.connections.items()
            if connection.kind == OPEN_WEB_API_KIND
        ]
        if keys and self._timer is None:
            self._timer = async_track_time_interval(
                self.hass, self._tick, CHECK_INTERVAL, cancel_on_shutdown=True
            )
        elif not keys:
            self._stop_timer()
        # Read from the registry each time (RV-OA-UX3 KL-5): a repair flow
        # removes its note itself, and a note still needed is raised again.
        raised = raised_notes(self.hass, self.entry.entry_id)
        if not keys and not raised:
            return
        facts = {
            key: access_facts(
                self.runtime.connection_driver(key),
                bound_gateways(snapshot, key).values(),
            )
            for key in keys
        }
        sync_notes(
            self.hass,
            self.entry,
            wanted_notes(self.entry, snapshot, facts, self._today(), raised),
            raised,
        )


def watch_open_web_api_notes(
    hass: HomeAssistant, entry: ConfigEntry[Any], runtime: ConnectionRuntime
) -> Callable[[], None]:
    """Start the notes of the accesses with a key of an entry; returns the
    call that stops them (with the unload of the entry)."""
    return OpenWebApiNotes(hass, entry, runtime).start()
