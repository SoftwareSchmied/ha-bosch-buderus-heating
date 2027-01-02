"""HA owner lifecycle for independently managed connections and retained inventory."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any, cast

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlowContext,
)
from homeassistant.core import HassJob, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

# The driver factories of access_behaviors.DRIVER_FACTORIES: loaded here, with
# the integration in Home Assistant's import executor, never in the event loop.
from . import (  # noqa: F401
    managed_cloud,
    managed_local,
    managed_open_web_api,
    rrc_platforms,
)
from .access_types import reauthenticates
from .configuration import ConfigurationError
from .configuration_management import section, sync_not_found_issues
from .connection_inventory import ConnectionInventory
from .connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
    DriverFactory,
    PlantViewBuilder,
)
from .const import DOMAIN, PLATFORMS
from .log_helpers import log_failure
from .managed_platforms import ManagedPlatforms
from .managed_services import ManagedServices
from .open_web_api_repairs import watch_open_web_api_notes
from .plant_access import PRIMARY_ROLE, RESERVE_ROLE
from .storage_compat import BINDING_ROLE

_LOGGER = logging.getLogger(__name__)


# P49b step 7: the repair note of an entry without any access.
SETUP_ISSUE_PREFIX = "setup_unfinished_"


def delete_setup_issue(hass: HomeAssistant, entry_id: str) -> None:
    ir.async_delete_issue(hass, DOMAIN, SETUP_ISSUE_PREFIX + entry_id)


def sync_setup_issue(hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
    """Raise the note for an entry without any access; remove it otherwise."""
    connections = entry.data.get("connections") if entry.version == 4 else None
    if entry.version != 4 or connections:
        delete_setup_issue(hass, entry.entry_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        SETUP_ISSUE_PREFIX + entry.entry_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="setup_unfinished",
        translation_placeholders={"title": entry.title},
    )


class ManagedEntry:
    """Load known ownership before starting independently managed connections."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        factories: Mapping[str, DriverFactory] | None = None,
        plant_views: PlantViewBuilder | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        if factories is None:
            from .access_behaviors import driver_factories
            from .managed_local_plant import PlantViewFactory

            factories = driver_factories(hass, entry, lambda: self.connections)
            plant_views = PlantViewFactory(hass, entry, lambda: self.connections)
        self.connections = ConnectionRuntime(
            hass, entry, factories, plant_views=plant_views
        )
        self.inventory = ConnectionInventory(hass, entry)
        self.platforms = ManagedPlatforms(self)
        self.services = ManagedServices(self)
        self._platforms_started = False
        self._unsubscribe: list[Callable[[], None]] = []
        self._unavailable: set[tuple[str, str]] = set()
        self._closed = False

    async def start(self) -> None:
        from .derived_store import derived_store
        from .discovery_inventory import discovery_inventory

        # O64: the files load side by side; each keeps its own error handling.
        # N1 (RV-J8-DEV-NAME): the saved calculated values too, whose plant
        # row names the entities of a local plant view before its first
        # reading (``plant_inputs.known_heat_source_types``).
        results = await asyncio.gather(
            self.inventory.load(),
            discovery_inventory(self.hass, self.entry.entry_id).async_load(),
            derived_store(self.hass).async_load(),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        self.inventory.restore_unavailable()
        self._keep_templates()
        # C68: follows phases and the configuration, not local readings.
        self._unsubscribe.append(
            self.connections.subscribe(self._state_changed, local_values=False)
        )
        self.connections.start()
        # OA-UX3 (Plan 6.6): the repair notes of the accesses with a key,
        # once the accesses started (RV-OA-UX3 K-1; an access still without
        # facts keeps its notes).
        self._unsubscribe.append(
            watch_open_web_api_notes(self.hass, self.entry, self.connections)
        )
        # X134b: a stop of Home Assistant takes back open commands of the
        # cloud devices before it ends their connections.
        self._unsubscribe.append(
            self.hass.async_add_shutdown_job(
                HassJob(self.withdraw_open_commands, "home_comfort_open_commands")
            )
        )
        if not self.entry.data.get("connections") and any(
            flow["context"].get("source") == "user"
            for flow in self.hass.config_entries.flow.async_progress_by_handler(
                self.entry.domain
            )
        ):
            return  # a new entry: its setup dialog continues (P49b step 7)
        self._sync_setup_issue(create=True)

    async def start_platforms(self) -> None:
        if self._closed or self._platforms_started:
            raise RuntimeError("Native platforms cannot be started twice")
        self._platforms_started = True
        # #122: a source's platform setup must not import in the event loop.
        await rrc_platforms.async_load_trackers(self.hass)
        try:
            await self.hass.config_entries.async_forward_entry_setups(
                self.entry, PLATFORMS
            )
        finally:
            # K-E3: the readings no longer wait for platforms still to come.
            self.platforms.platforms_forwarded()

    @callback
    def _state_changed(self) -> None:
        # Plan 3.14: per plant, never per recorded binding (a local access's
        # own entities stay with their binding).
        gone = self.connections.unavailable_entities(self.inventory.entities)
        unavailable = set(gone.values())
        if changed := unavailable - self._unavailable:
            self.inventory.restore_unavailable(
                records={record for record, key in gone.items() if key in changed}
            )
        self._unavailable = unavailable
        self._sync_setup_issue()
        self._sync_not_found_issues()
        self.schedule_reauthentication()
        self._keep_templates()

    @callback
    def _sync_not_found_issues(self) -> None:
        """A system a sign-in did not find is no longer named once it delivers."""
        if self._closed:
            return
        sync_not_found_issues(
            self.hass,
            self.entry,
            self.connections.snapshot,
            found=lambda key: (
                self.connections.source_phase(key) is ConnectionPhase.READY
            ),
        )

    @callback
    def _keep_templates(self) -> None:
        """1A (P49b): descriptions only for selected systems' gateways."""
        from .discovery_inventory import discovery_inventory

        inventory = discovery_inventory(self.hass, self.entry.entry_id)
        if self._closed or not inventory.loaded:
            return
        try:
            # Per plant: its selected cloud bindings and (6B-a) a system whose
            # cloud access was removed, shown from its local readings (R1).
            kept: set[str] = set()
            for access in self.connections.plant_accesses().values():
                kept.update(access.keep_descriptions)
            inventory.keep_templates(kept)
        except Exception as err:  # descriptions are optional; never block the entry
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Stored descriptions could not be tidied up",
                error=err,
            )

    @callback
    def _sync_setup_issue(self, *, create: bool = False) -> None:
        """P49b step 7: the repair note of an entry without any access. It is
        raised at a start without an access (not during the setup dialog of a
        new entry) and ends as soon as an access exists."""
        if self._closed:
            return
        if self.connections.snapshot.connections:
            delete_setup_issue(self.hass, self.entry.entry_id)
        elif create:
            sync_setup_issue(self.hass, self.entry)

    @callback
    def schedule_reauthentication(self) -> None:
        if self._closed:
            return
        pending = tuple(
            key
            for key in self.connections.pending_reauthentication
            if reauthenticates(self.connections.snapshot.connections[key].kind)
            and not self._reserve_only(key)
        )
        in_progress = any(
            self.entry.async_get_active_flows(
                self.hass, {SOURCE_REAUTH, SOURCE_RECONFIGURE}
            )
        )
        connections = self.connections.snapshot.connections
        if len({connections[key].kind for key in pending}) > 1:
            # B-076: accesses of two kinds wait; the runtime keeps their order.
            pending = tuple(
                key
                for key in (
                    self.connections.next_reauthentication(in_progress=in_progress),
                )
                if key is not None
            )
        pending = tuple(key for key in pending if not self._reserve_only(key))
        if not pending or in_progress:
            return
        self.entry.async_start_reauth(
            self.hass, context=cast(ConfigFlowContext, {"connection_id": pending[0]})
        )

    def _reserve_only(self, connection_id: str) -> bool:
        """OA-RES hook (Plan RESERVE.md): an access whose bindings all have the
        reserve role starts no reauthentication of Home Assistant."""
        snapshot = self.connections.snapshot
        options = section(snapshot.to_options(), "bindings")
        roles = [
            options[key].get(BINDING_ROLE, PRIMARY_ROLE)
            for key, binding in snapshot.bindings.items()
            if binding.connection_id == connection_id
        ]
        return bool(roles) and all(role == RESERVE_ROLE for role in roles)

    async def unload(self) -> bool:
        """Report platform unload failure without discarding the live owner."""
        if self._platforms_started:
            # C57: no source adds an entity while the platforms are unloaded.
            await self.platforms.suspend()
            # One unload per platform: Home Assistant before 2026.10 keeps an
            # unloaded platform listed, so only these results tell which went.
            try:
                results = await asyncio.gather(
                    *(
                        self.hass.config_entries.async_unload_platforms(
                            self.entry, (platform,)
                        )
                        for platform in PLATFORMS
                    ),
                    return_exceptions=True,
                )
            except BaseException:
                self.platforms.resume()
                raise
            unloaded = {
                platform
                for platform, result in zip(PLATFORMS, results, strict=True)
                if result is True
            }
            if len(unloaded) < len(PLATFORMS):
                self.platforms.resume(unloaded)
                for result in results:
                    if isinstance(result, BaseException):
                        raise result
                return False
            self._platforms_started = False
        await self.close()
        return True

    async def withdraw_open_commands(self) -> None:
        """X134b: before an unload or a stop of Home Assistant, the open fields
        of running commands of the additional cloud devices are taken back
        while their sources still send. Best effort, at most about two
        seconds; it never fails or holds up the stop."""
        from .bacon.session import withdraw_open_commands
        from .managed_cloud import CloudConnection

        try:
            accounts = []
            for key in tuple(self.connections.snapshot.connections):
                driver = self.connections.connection_driver(key)
                if isinstance(driver, CloudConnection) and (
                    account := driver.additional.account
                ):
                    accounts.append(account)
            await withdraw_open_commands(accounts)
        except Exception:  # never fail an unload or a stop
            _LOGGER.debug("Open commands were not taken back", exc_info=True)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # X134b: first, while the sources still send.
        await self.withdraw_open_commands()
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        await self.connections.close()
        await self.services.close()
        await self.platforms.close()
        if self._platforms_started:
            await self.hass.config_entries.async_unload_platforms(self.entry, PLATFORMS)
        # Whole-entry deletion can precede the unload callback.
        with suppress(ConfigurationError):
            self.inventory.restore_unavailable()
        await self.inventory.save()

    async def remove(self) -> None:
        delete_setup_issue(self.hass, self.entry.entry_id)
        await self.close()
        self.services.remove_owner()
        await self.inventory.remove_owner()


async def async_setup_managed_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    factories: Mapping[str, DriverFactory] | None = None,
) -> ManagedEntry:
    """Start the owner without waiting for the cloud or a local appliance."""
    runtime = ManagedEntry(hass, entry, factories)
    entry.runtime_data = runtime
    try:
        await runtime.start()
        await runtime.start_platforms()
    except BaseException:
        await runtime.close()
        raise
    return runtime
