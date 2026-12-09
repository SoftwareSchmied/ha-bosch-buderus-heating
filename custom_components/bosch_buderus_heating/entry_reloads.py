"""GA96 (Q9): why and when an entry was last set up, for the diagnostics.

Home Assistant sets an entry up anew (reloads it) for several reasons; for
the integration they look alike. To tell a short outage of every entity
from a reload, the diagnostics name the last setups of the entry since Home
Assistant started, each with its time and a fixed reason:

* ``start``: the first setup while Home Assistant starts;
* ``entity_change``: an entity of the entry was enabled (Home Assistant
  reloads the entry about 30 seconds later);
* ``options``: the settings of the entry were changed;
* ``reauth``: the cloud sign-in was renewed;
* ``unknown``: any other reload (for example one started in the user
  interface, or an entry added while Home Assistant runs).

A noted cause explains a setup within ``PENDING_SECONDS``. No name, no
entity ID, no identifier and no setting is kept: only the reason and the
time.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from homeassistant.core import CoreState, Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

START: Final = "start"
ENTITY_CHANGE: Final = "entity_change"
OPTIONS: Final = "options"
REAUTH: Final = "reauth"
UNKNOWN: Final = "unknown"
REASONS: Final = (START, ENTITY_CHANGE, OPTIONS, REAUTH, UNKNOWN)
# A noted cause explains a setup this many seconds later at most (Home
# Assistant reloads an entry 30 seconds after one of its entities was
# enabled).
PENDING_SECONDS: Final = 120.0
# The setups of an entry the diagnostics show, the last one last.
MAX_RECENT: Final = 5


@dataclass(slots=True)
class _Record:
    setups: int = 0
    recent: list[dict[str, str]] = field(default_factory=list)
    pending: tuple[str, float] | None = None


_RECORDS: HassKey[dict[str, _Record]] = HassKey(f"{DOMAIN}.entry_setups")


def _records(hass: HomeAssistant) -> dict[str, _Record]:
    return hass.data.setdefault(_RECORDS, {})


def _fresh(pending: tuple[str, float] | None, now: float) -> bool:
    return pending is not None and 0 <= now - pending[1] <= PENDING_SECONDS


def setup_reason(
    *, first: bool, starting: bool, pending: tuple[str, float] | None, now: float
) -> str:
    """The reason of a setup: a fresh noted cause, else the start of Home
    Assistant for the first setup, else unknown."""
    if pending is not None and _fresh(pending, now):
        return pending[0]
    if first and starting:
        return START
    return UNKNOWN


@callback
def note_cause(
    hass: HomeAssistant, entry_id: str, reason: str, *, replace: bool = True
) -> None:
    """Note why the entry will be set up anew; ``replace`` false keeps a
    fresh cause noted before."""
    record = _records(hass).setdefault(entry_id, _Record())
    if not replace and _fresh(record.pending, monotonic()):
        return
    record.pending = (reason if reason in REASONS else UNKNOWN, monotonic())


@callback
def note_setup(hass: HomeAssistant, entry_id: str) -> str:
    """Note a setup of the entry now; returns its reason."""
    record = _records(hass).setdefault(entry_id, _Record())
    reason = setup_reason(
        first=record.setups == 0,
        starting=hass.state is not CoreState.running,
        pending=record.pending,
        now=monotonic(),
    )
    record.pending = None
    record.setups += 1
    at = dt_util.utcnow().replace(microsecond=0).isoformat()
    record.recent = [*record.recent, {"reason": reason, "at": at}][-MAX_RECENT:]
    return reason


@callback
def forget(hass: HomeAssistant, entry_id: str) -> None:
    """A removed entry: nothing of it is kept."""
    _records(hass).pop(entry_id, None)


def diagnostics(hass: HomeAssistant, entry_id: str) -> dict[str, object]:
    """The setups of the entry since Home Assistant started: their number,
    the last one and the recent ones (reason and time only)."""
    record = _records(hass).get(entry_id)
    recent = [dict(item) for item in record.recent] if record is not None else []
    return {
        "setups_since_start": record.setups if record is not None else 0,
        "last": recent[-1] if recent else None,
        "recent": recent,
    }


@callback
def async_listen_entity_changes(hass: HomeAssistant) -> Callable[[], None]:
    """Note an enabled entity of an entry of this integration: Home
    Assistant reloads the entry afterwards."""
    registry = er.async_get(hass)

    @callback
    def wanted(data: Mapping[str, Any]) -> bool:
        changes = data.get("changes")
        return (
            data.get("action") == "update"
            and isinstance(changes, Mapping)
            and "disabled_by" in changes
        )

    @callback
    def changed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        entity = registry.async_get(event.data["entity_id"])
        if (
            entity is None
            or entity.platform != DOMAIN
            or entity.config_entry_id is None
            or entity.disabled_by is not None
        ):
            return
        note_cause(hass, entity.config_entry_id, ENTITY_CHANGE)

    return hass.bus.async_listen(
        er.EVENT_ENTITY_REGISTRY_UPDATED, changed, event_filter=wanted
    )
