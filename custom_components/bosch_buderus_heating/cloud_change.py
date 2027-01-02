"""The command ``cloud_change`` of one plant (Plan 4.2, 4.5, 6.4; package OA-7).

A thin command layer for the dialog (OA-UX2): ``async_cloud_change`` moves
exactly one plant from its cloud to another (or to none) with one save
(``access_commands.plan_cloud_change`` through
``ConfigurationManagement.cloud_change``). Up to the save nothing is stored.

Right before the save, without an await in between (Plan 4.5 step 5):

- the lock of the entry the local setup and the key replacement take
  (``entry_locks``, mutant M-52);
- G8: no write in flight for the plant: the command takes the write lock of
  the plant (``write_service.write_locked``, held by every write of the
  Open Web API, OA-6), then the write locks of the plant's cloud sources
  (``_poll_yield``, also taken by the writes of the app), in the order of
  the write path; it waits for all of them at most ``WRITE_LOCK_TIMEOUT``
  (75 s) in all and holds them over the save; a lock not free by then
  refuses the change (``write_in_flight``);
- G5: no running token renewal and no open setup dialog of another cloud;
- G3: no other entry holds the gateway; G4 (``CloudChangeEdit``), G1, G2
  in the command, G6 in the save.

After the save the runtime takes the change in its generation fence; the
view of the old binding goes to the plant (target_views, Plan 3.14). When the
new cloud has published nothing by ``FIRST_VALUES_LIMIT``, the note
``cloud_change_no_values`` (not fixable) names the way back through the
access menu; nothing is rolled back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from time import monotonic
from typing import Any, Final, Protocol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.util.hass_dict import HassKey

from .access_commands import CloudChangeRequest, cloud_bindings, plant_gateway_id
from .auth_lifecycle import entry_refresh_in_progress, forget_connection_auth
from .cloud_change_notes import NO_VALUES, NO_VALUES_PREFIX, no_values_issue_id
from .cloud_configuration import gateway_held_elsewhere, other_cloud_setup_open
from .configuration import ConfigurationError, ConfigurationSnapshot
from .configuration_management import CloudChangeEdit, ConfigurationManagement
from .const import DOMAIN
from .entry_locks import entry_lock
from .entry_runtime import runtime_of
from .plant_access import plant_access
from .repair_scope import repair_data
from .write_policies import WRITE_LOCK_TIMEOUT, lock_wait
from .write_service import write_locked
from .writes import WriteBusy

# The note of a plant whose new cloud published nothing in time
# (cloud_change_notes, also read by the repair specs).
__all__ = [
    "NO_VALUES",
    "NO_VALUES_PREFIX",
    "async_cloud_change",
    "plant_write_yields",
    "watch_first_values",
]

WRITE_IN_FLIGHT: Final = "write_in_flight"  # G8
REFRESH_RUNNING: Final = "authentication_in_progress"  # G5
SETUP_OPEN: Final = "cloud_setup_in_progress"  # G5
# Plan 4.5 step 10: the new cloud publishes within this time (the validity
# of the first reading; OA-5a works it out of the read plan).
FIRST_VALUES_LIMIT: Final = timedelta(hours=1)
# The pending wait for the first values per (entry, plant): a later change of
# the same plant ends the earlier wait (RV-OA-7 K1).
_WATCHES: HassKey[dict[tuple[str, str], CALLBACK_TYPE]] = HassKey(
    f"{DOMAIN}.cloud_change_watches"
)
# The (entry, plant) pairs whose wait an unload of the entry ends: registered
# once per pair, not once per change (RV-OA-7 K-R2-6).
_UNLOAD_HOOKED: HassKey[set[tuple[str, str]]] = HassKey(
    f"{DOMAIN}.cloud_change_unload_hooked"
)


class WriteYield(Protocol):
    """The write lock of one source (PollYield of a coordinator)."""

    async def acquire_for_write(self, seconds: float) -> None: ...

    def release_write(self) -> None: ...


def _runtime(entry: ConfigEntry[Any]) -> Any:
    return getattr(runtime_of(entry), "connections", None)


def plant_write_yields(
    entry: ConfigEntry[Any], snapshot: ConfigurationSnapshot, target_id: str
) -> tuple[WriteYield, ...]:
    """The write locks of the running cloud sources of a plant (G8)."""
    runtime = _runtime(entry)
    if runtime is None:
        return ()
    found: list[WriteYield] = []
    for key in cloud_bindings(snapshot, target_id):
        source = runtime.source_data(key)
        lock = getattr(source, "_poll_yield", None)
        if lock is not None and hasattr(lock, "release_write"):
            found.append(lock)
    return tuple(found)


@asynccontextmanager
async def _plant_write_locked(
    hass: HomeAssistant, target_id: str
) -> AsyncIterator[None]:
    """G8 (RV-OA-6 W5): hold the write lock of the plant over the save. It
    comes before the write locks of the sources, as in the write path of the
    Open Web API (plant lock, then the coordinator's): the other order lets a
    write that holds the plant lock and the change that holds a source wait
    for each other until the limit. A lock not free within
    WRITE_LOCK_TIMEOUT (WriteBusy) refuses the change: write_in_flight."""
    async with AsyncExitStack() as stack:
        try:
            await stack.enter_async_context(write_locked(hass, target_id))
        except WriteBusy:
            raise ConfigurationError(WRITE_IN_FLIGHT) from None
        yield


@asynccontextmanager
async def _writes_held(
    yields: Iterable[WriteYield], seconds: float
) -> AsyncIterator[None]:
    """G8: hold the write lock of every source of the plant over the save;
    a write in flight holds it at most WRITE_TRANSACTION_DEADLINE, the
    command waits at most ``seconds`` in all."""
    held: list[WriteYield] = []
    deadline = monotonic() + seconds
    try:
        for lock in yields:
            try:
                await lock.acquire_for_write(max(0.0, deadline - monotonic()))
            except TimeoutError:
                raise ConfigurationError(WRITE_IN_FLIGHT) from None
            held.append(lock)
        yield
    finally:
        for lock in reversed(held):
            lock.release_write()


async def async_cloud_change(
    hass: HomeAssistant,
    management: ConfigurationManagement,
    edit: CloudChangeEdit,
    request: CloudChangeRequest,
    *,
    flow_id: str | None = None,
    write_yields: Callable[[ConfigurationSnapshot], Iterable[WriteYield]] | None = None,
    clock: Callable[[], float] = monotonic,
) -> ConfigurationSnapshot:
    """Move one plant to the cloud of ``request`` with one save (module
    docstring); ``ConfigurationError`` before anything is stored."""
    entry = management.entry
    async with entry_lock(hass, entry.entry_id):
        before = management.current()
        if write_yields is None:
            yields = plant_write_yields(entry, before, request.target_id)
        else:
            yields = tuple(write_yields(before))
        # The plant lock first; the sources only get what is left of the one
        # limit (lock_wait; the second item is built after the first holds).
        async with (
            _plant_write_locked(hass, request.target_id),
            _writes_held(yields, lock_wait(WRITE_LOCK_TIMEOUT)),
        ):
            if entry_refresh_in_progress(hass, entry.entry_id):
                raise ConfigurationError(REFRESH_RUNNING)
            if other_cloud_setup_open(hass, flow_id):
                raise ConfigurationError(SETUP_OPEN)
            snapshot = management.current()
            gateway = (
                plant_gateway_id(snapshot, request.target_id)
                if request.target_id in snapshot.targets
                else None
            )
            held = (
                request.to_kind is not None
                and gateway is not None
                and gateway_held_elsewhere(hass, entry.entry_id, gateway)
            )
            removed = {
                snapshot.bindings[key].connection_id
                for key in cloud_bindings(snapshot, request.target_id)
            }
            result = management.cloud_change(
                edit, replace(request, held_elsewhere=held, now=clock())
            )
    if request.remove_old_access:
        for connection_id in removed - set(result.connections):
            forget_connection_auth(hass, entry.entry_id, connection_id)
    _clear_no_values(hass, entry, request.target_id)
    _cancel_watch(hass, entry, request.target_id)
    if request.to_kind is not None:
        watch_first_values(hass, entry, request.target_id)
    return result


def _issue_id(entry: ConfigEntry[Any], target_id: str) -> str:
    return no_values_issue_id(entry.entry_id, target_id)


@callback
def _clear_no_values(
    hass: HomeAssistant, entry: ConfigEntry[Any], target_id: str
) -> None:
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry, target_id))


@callback
def watch_first_values(
    hass: HomeAssistant, entry: ConfigEntry[Any], target_id: str
) -> None:
    """Plan 4.5 step 10: name a plant whose new cloud published nothing by
    FIRST_VALUES_LIMIT (``cloud_change_no_values``, not fixable)."""

    watches = hass.data.setdefault(_WATCHES, {})
    key = (entry.entry_id, target_id)
    _cancel_watch(hass, entry, target_id)  # the latest change counts (K1)

    @callback
    def check(_now: Any) -> None:
        watches.pop(key, None)
        runtime = _runtime(entry)
        if runtime is None or runtime.snapshot is None:
            return
        access = plant_access(runtime.snapshot).get(target_id)
        active = None if access is None else access.active_cloud
        if active is None or runtime.source_data(active) is not None:
            _clear_no_values(hass, entry, target_id)
            return
        connection_id = runtime.snapshot.bindings[active].connection_id
        ir.async_create_issue(
            hass,
            DOMAIN,
            _issue_id(entry, target_id),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=NO_VALUES,
            translation_placeholders={"title": entry.title},
            data={**repair_data(entry, connection_id), "target_id": target_id},
        )

    watches[key] = async_call_later(hass, FIRST_VALUES_LIMIT.total_seconds(), check)
    hooked = hass.data.setdefault(_UNLOAD_HOOKED, set())
    if key not in hooked:
        hooked.add(key)
        entry.async_on_unload(lambda: _unload_watch(hass, entry, target_id))


@callback
def _unload_watch(hass: HomeAssistant, entry: ConfigEntry[Any], target_id: str) -> None:
    """The unload of the entry ends the wait of the plant; the next change
    after a new start registers anew."""
    hass.data.get(_UNLOAD_HOOKED, set()).discard((entry.entry_id, target_id))
    _cancel_watch(hass, entry, target_id)


@callback
def _cancel_watch(hass: HomeAssistant, entry: ConfigEntry[Any], target_id: str) -> None:
    """End the wait of an earlier change of the plant (RV-OA-7 K1)."""
    cancel = hass.data.get(_WATCHES, {}).pop((entry.entry_id, target_id), None)
    if cancel is not None:
        cancel()
