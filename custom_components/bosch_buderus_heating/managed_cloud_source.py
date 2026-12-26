"""The family-neutral runtime source of a cloud binding (Plan 3.3).

``ManagedCloudSource`` runs one cloud binding of a plant: gateway list,
coordinator start (live, from the stored inventory, or the plant's local
readings), publication, and the handover of the fault baseline and of the
kept views. It never branches on the kind of access; what differs per
provider are the hooks a subclass supplies (``PointTSource`` for the app
cloud): the client, the coordinator of a gateway, what a found or missing
gateway means, why a start failed and what a publication tells.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, Protocol, TypeGuard, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .configuration import StoredBinding
from .connection_runtime import ConnectionPhase, SourceContext, SourceFailure
from .discovery import error_category
from .discovery_inventory import DiscoveryInventory, discovery_inventory
from .local_selection import LocalSelection
from .log_helpers import log_failure
from .pointt import Gateway
from .pointt.exceptions import (
    AuthenticationError,
    PointTError,
    RateLimited,
    SourceStopped,
)
from .storage_shape import JsonObject

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime
    from .faults import FaultTracker
    from .managed_pointt import ManagedPointTCoordinator

_LOGGER = logging.getLogger(__name__)
# P49b (S1): a switched-off access shows its stored inventory for up to 30
# days (P49), afterwards the plant's full local entities (read-only). Only for
# a switched-off access; a sign-in or start-up failure keeps the P40/P47 view.
# A switch, so it can be turned off without touching the views.
LOCAL_PLANT_VIEW = True
# P49: an outdated inventory of a switched-off access is reported once.
_OLD_INVENTORY_REPORTED: set[str] = set()


class SourceConnection(Protocol):
    """What the runtime source uses of the connection of its binding."""

    @property
    def hass(self) -> HomeAssistant: ...

    @property
    def entry(self) -> ConfigEntry[Any]: ...

    @property
    def runtime(self) -> ConnectionRuntime: ...

    @property
    def connection_id(self) -> str | None: ...

    async def gateways(self) -> tuple[Gateway, ...]:
        """The gateways the access lists now (shared by its sources)."""
        ...

    def startup_finished(self, binding_id: str) -> None:
        """The start of this binding's source is over (successful or not)."""
        ...


class ManagedCloudSource:
    """Reuse normal discovery, polling and confirmed writes for one exact gateway."""

    def __init__(
        self, connection: SourceConnection, binding_id: str, binding: StoredBinding
    ) -> None:
        self.connection, self.binding_id, self.binding = connection, binding_id, binding
        self.context: SourceContext | None = None
        self.coordinator: Any = None
        self._auth_failed = asyncio.Event()
        self._closed = False
        self._gateway_id: str | None = None
        self._inventory: DiscoveryInventory | None = None
        self._remove_listener: Callable[[], None] | None = None
        # P49b: the retained view that handed its fault baseline to this
        # attempt, and whether this attempt published (took over).
        self._faults_from: object | None = None
        # The fault tracker of this attempt's own coordinator (review P49b).
        self._attempt_faults: FaultTracker | None = None
        self._published = False
        # RV-OA-5a K2: the background tasks of this source (the first read,
        # the list of gateways); cancelled when it stops.
        self._tasks: set[asyncio.Task[Any]] = set()

    def _background(
        self, coroutine: Coroutine[Any, Any, Any], name: str
    ) -> asyncio.Task[Any]:
        """A background task of this source, cancelled when the source stops;
        its error is taken (each owner reports its own)."""
        task = self.connection.hass.async_create_background_task(
            coroutine, name, eager_start=False
        )
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            task.exception()

    # ------------------------------------------------------ provider hooks

    def _client(self, gateway_id: str) -> Any:
        """The resource client of the gateway, guarded by this source."""
        raise NotImplementedError

    def _coordinator(self, client: Any, gateway: Gateway) -> Any:
        """The live coordinator of the gateway (a plant or a fixed device)."""
        raise NotImplementedError

    def _plant_coordinator(
        self, coordinator: object
    ) -> TypeGuard[ManagedPointTCoordinator]:
        """Whether the coordinator is that of a plant: discovery, a fault
        baseline, a start from the inventory and a view kept for local
        readings (a fixed device has none of them)."""
        raise NotImplementedError

    def _inventory_view(
        self, gateway_id: str, gateway: Gateway
    ) -> ManagedPointTCoordinator | None:
        """A never-polling view of the gateway from its stored inventory, or
        None for a device without one."""
        raise NotImplementedError

    def _gateway_found(self, gateway: Gateway, *, listed: bool) -> None:
        """The binding's gateway was found, in the answered list (``listed``)
        or in the stored inventory."""

    async def _gateway_not_listed(
        self, gateways: tuple[Gateway, ...], inventory: DiscoveryInventory
    ) -> None:
        """The answered list does not name the binding's gateway."""

    def _startup_failed(self, coordinator: Any) -> None:
        """The first read failed and no start from the inventory helps: raise
        the failure of the start, or return to go on with the coordinator."""
        raise SourceFailure()

    async def _gateways(
        self, gateway_id: str, inventory: DiscoveryInventory
    ) -> tuple[Gateway, ...]:
        """The gateways the start looks for the binding's gateway in."""
        return await self.connection.gateways()

    async def _publication_observer(self, coordinator: Any) -> Callable[[], None]:
        """Called once before the first publication; the result runs after
        each publication."""
        return lambda: None

    # ------------------------------------------------------------ runtime

    def current(self) -> bool:
        return (
            not self._closed
            and not self._auth_failed.is_set()
            and self.context is not None
            and self.context.current
        )

    def ensure_current(self) -> None:
        if not self.current():
            raise SourceStopped()

    @property
    def owns_baseline(self) -> bool:
        """P86: this attempt took over a fault baseline handed to it (it
        published) or may still do so (it has not ended). The view that
        handed it over keeps its fault display unchanged meanwhile, however
        long the cloud fails or answers slowly, also while that view is
        still being released after the publication; an attempt that ended
        without publishing gives the baseline back."""
        return self._published or not self._closed

    def publish_partial(self, coordinator: ManagedPointTCoordinator) -> None:
        """A first discovery shows what it found so far: its entities appear
        now, the rest follows through the coordinator's listeners."""
        if self.context is not None and self.context.publish(coordinator):
            self._published = True

    def authentication_failed(self) -> None:
        if self.current():
            self._auth_failed.set()

    def _locator_gateway(self) -> str:
        locator = cast(JsonObject, self.binding.to_data()["locator"])
        return cast(str, locator["value"])

    async def run(self, context: SourceContext) -> None:
        from . import _start_from_inventory, _temporary

        self.context = context
        connection = self.connection
        gateway_id = self._locator_gateway()
        inventory = discovery_inventory(connection.hass, connection.entry.entry_id)
        await inventory.async_load()
        self._gateway_id, self._inventory = gateway_id, inventory
        # P40: the inventory of a gateway whose cloud access was removed stays
        # until its age limit, so adding the access again can start with it.
        # P47: a temporary cloud failure starts with the stored inventory, so
        # the source's entities exist (unavailable) instead of waiting for a
        # source retry while "not provided".
        inventory_reason: str | None = None
        rate_limit: RateLimited | None = None
        gateway_error: PointTError | None = None
        try:
            try:
                gateways = await self._gateways(gateway_id, inventory)
            except SourceStopped:
                raise
            except AuthenticationError:
                # P40: with a local access, start from the stored inventory so
                # local readings are shown until the sign-in is renewed.
                await self._retain_from_inventory(context, gateway_id, inventory)
                raise
            except PointTError as err:
                stored = inventory.startup_gateways((gateway_id,))
                temporary = _temporary(error_category(err))
                if stored is None and temporary and LOCAL_PLANT_VIEW:
                    # 2A: without a usable inventory, the local readings show
                    # the plant until the cloud answers; retries go on.
                    await self._retain_local_plant(
                        context, gateway_id, inventory, startup=True
                    )
                if stored is None or not temporary:
                    raise
                gateways = stored
                inventory_reason = f"gateway_list_{error_category(err)}"
                rate_limit = err if isinstance(err, RateLimited) else None
                gateway_error = err
            self.ensure_current()
            gateway = next(
                (item for item in gateways if item.gateway_id == gateway_id), None
            )
            if gateway is None and inventory_reason is None:
                # P50: perhaps the gateway was exchanged; decided from this
                # list alone, without another request.
                await self._gateway_not_listed(gateways, inventory)
                # START-4: an answered list without this gateway (also an
                # empty one) is shown like a list that did not answer: with
                # the stored inventory, or else with the local readings. The
                # age limit of the inventory and the exchange question cover
                # a gateway that is really gone.
                stored = inventory.startup_gateways((gateway_id,))
                if stored is None:
                    if LOCAL_PLANT_VIEW:
                        await self._retain_local_plant(
                            context, gateway_id, inventory, startup=True
                        )
                    raise SourceFailure()
                self.ensure_current()
                gateways = stored
                inventory_reason = "gateway_not_listed"
                gateway = next(
                    (item for item in gateways if item.gateway_id == gateway_id),
                    None,
                )
            if gateway is None:
                raise SourceFailure()
            self._gateway_found(gateway, listed=inventory_reason is None)
            coordinator = self._coordinator(self._client(gateway_id), gateway)
            self.coordinator = coordinator
            plant = self._plant_coordinator(coordinator)
            if self._plant_coordinator(coordinator):
                # Reuse exact registry-path recovery without its cleanup paths.
                from . import _restore_registered_startup_paths

                _restore_registered_startup_paths(
                    connection.hass, connection.entry, coordinators=(coordinator,)
                )
                coordinator.inventory = inventory
                # A first start (nothing stored for the gateway) shows its
                # entities step by step; with an inventory it does as before.
                coordinator.progressive_discovery = not inventory.resources(gateway_id)
                # A retained view of this binding saves its fault baseline
                # first, so the cloud continues from it (review P49b).
                self._faults_from = await connection.runtime.async_settle_faults(
                    self.binding_id, self
                )
                self._attempt_faults = coordinator.faults
                await coordinator.async_load_fault_state()
            self.ensure_current()
            if inventory_reason is not None and self._plant_coordinator(coordinator):
                if not _start_from_inventory(
                    coordinator, inventory, inventory_reason, rate_limit=rate_limit
                ):
                    if gateway_error is None:
                        # START-4: not listed and no stored resources to show.
                        raise SourceFailure()
                    # Keep the runtime's handling of the original error, for
                    # example its Retry-After pause.
                    raise gateway_error
            elif (
                plant
                and coordinator.read_plan.start_from_inventory
                and _start_from_inventory(
                    coordinator, inventory, "start_from_inventory", announce=False
                )
            ):
                # Plan 3.9: the start never waits for the cloud; every group
                # without a value is due, the first read runs in the background.
                self._background(coordinator.async_refresh(), "home_comfort_first_read")
            else:
                # Sources can start after the owner is already LOADED. The HA
                # first-setup helper is reserved for global entry setup.
                await coordinator.async_refresh()
            if not coordinator.last_update_success and (
                coordinator.startup_mode == "live" if plant else True
            ):
                if self._auth_failed.is_set():
                    raise SourceFailure(ConnectionPhase.AUTH_REQUIRED)
                # A source stopped meanwhile is no start-up failure.
                self.ensure_current()
                reason = (
                    coordinator.discovery_diagnostics.stop_reason
                    if self._plant_coordinator(coordinator)
                    else None
                )
                if not (
                    self._plant_coordinator(coordinator)
                    and _temporary(reason)
                    and _start_from_inventory(
                        coordinator, inventory, f"discovery_{reason}"
                    )
                ):
                    self._startup_failed(coordinator)
        finally:
            connection.startup_finished(self.binding_id)
        self.ensure_current()
        observe = await self._publication_observer(coordinator)
        self.ensure_current()

        @callback
        def updated() -> None:
            if getattr(coordinator, "local_refreshing", False):
                # Only paired local readings changed: the runtime already
                # notified about them, and the cloud data is unchanged.
                return
            if self.current():
                if context.publish(coordinator):
                    self._published = True
                observe()

        self._remove_listener = coordinator.async_add_listener(updated)
        updated()
        await self._auth_failed.wait()
        raise SourceFailure(ConnectionPhase.AUTH_REQUIRED)

    async def run_dormant(self, context: SourceContext) -> None:
        """P49: start a switched-off access from its stored inventory.

        Never requests anything: the connection is dormant and the context is
        never current. Kept only if a local access can show the readings.
        """
        self.context = context
        if not LocalSelection(
            self.connection.runtime, self.binding.target_id
        ).has_local_access:
            return  # nothing could show the readings; build nothing
        gateway_id = self._locator_gateway()
        inventory = discovery_inventory(
            self.connection.hass, self.connection.entry.entry_id
        )
        await inventory.async_load()
        if inventory.startup_gateways((gateway_id,)) is None:
            if LOCAL_PLANT_VIEW:
                await self._retain_local_plant(context, gateway_id, inventory)
                await self.close()
                return
            if gateway_id not in _OLD_INVENTORY_REPORTED:
                _OLD_INVENTORY_REPORTED.add(gateway_id)
                _LOGGER.warning(
                    "The cloud access is switched off and no inventory of the "
                    "last 30 days is stored; switch the cloud access on once to "
                    "show local readings after a restart"
                )
            return
        await self._retain_from_inventory(
            context, gateway_id, inventory, reason="cloud_switched_off"
        )
        # Like a stopped source: kept for local readings, or stopped entirely.
        await self.close()

    async def _retain_from_inventory(
        self,
        context: SourceContext,
        gateway_id: str,
        inventory: DiscoveryInventory,
        *,
        reason: str = "sign_in_required",
    ) -> None:
        from . import _announce_inventory_start, _start_from_inventory

        stored = inventory.startup_gateways((gateway_id,))
        gateway = next(
            (item for item in stored or () if item.gateway_id == gateway_id), None
        )
        if stored is None and reason != "cloud_switched_off" and LOCAL_PLANT_VIEW:
            # 2A: a sign-in is required and the inventory is older than its
            # age limit: the local readings show the plant until it is renewed.
            await self._retain_local_plant(context, gateway_id, inventory, startup=True)
            return
        if gateway is None:
            return
        coordinator = self._inventory_view(gateway_id, gateway)
        if coordinator is None:
            return
        # Never polls: the cloud needs a new sign-in first.
        coordinator.update_interval = None
        # Shown from the stored inventory alone, until its age limit (2A).
        coordinator.inventory_view = True
        coordinator.inventory = inventory
        runtime = self.connection.runtime
        retain = (
            runtime.retain_dormant
            if reason == "cloud_switched_off"
            else runtime.retain_startup
        )
        if (
            not coordinator.retain_for_local()
            or not _start_from_inventory(coordinator, inventory, reason, announce=False)
            or not retain(context, coordinator)
        ):
            await coordinator.async_stop_source()
            return
        self.coordinator = coordinator
        if reason == "cloud_switched_off":
            # 5A: without a cloud, the local error list alone decides the
            # faults. Loaded once the view holds the binding's slot, so a
            # released predecessor has saved its baseline (review P49b).
            coordinator.faults.local_authority = True
            await coordinator.async_load_fault_state()
        # Announced only once the view is really kept (review P49).
        _announce_inventory_start(reason, coordinator.startup_age_seconds)

    async def run_local_plant(self, context: SourceContext) -> None:
        """2A: replace an expired inventory view of a cloud that is not
        available (sign-in required, outage) by the local plant view.

        Never requests anything: the connection is dormant.
        """
        self.context = context
        gateway_id = self._locator_gateway()
        inventory = discovery_inventory(
            self.connection.hass, self.connection.entry.entry_id
        )
        await inventory.async_load()
        await self._retain_local_plant(context, gateway_id, inventory, startup=True)
        await self.close()

    async def _retain_local_plant(
        self,
        context: SourceContext,
        gateway_id: str,
        inventory: DiscoveryInventory,
        *,
        startup: bool = False,
    ) -> None:
        """P49b: the plant's entities from its local readings alone.

        Never requests anything. Readings of paths the cloud offered (the
        recorded entities of this binding and the stored inventory) keep the
        cloud's IDs; registered local-only sensors keep theirs.
        """
        from .managed_local_plant import async_build_local_plant

        runtime = self.connection.runtime
        if runtime.retained_data(self.binding_id) is not None:
            return  # a view exists (for example from an earlier retry)
        coordinator = await async_build_local_plant(self, gateway_id, inventory)
        if coordinator is None:
            return
        retain = runtime.retain_startup if startup else runtime.retain_local_plant
        if not coordinator.retain_for_local() or not retain(context, coordinator):
            # Never writes the baseline another view of the binding keeps.
            coordinator.faults.discard()
            await coordinator.async_stop_source()
            return
        self.coordinator = coordinator
        if startup:
            _LOGGER.warning(
                "The cloud is not available and no inventory of the last 30 "
                "days is stored; showing the plant's local readings until it "
                "answers again"
            )
        else:
            _LOGGER.info(
                "The cloud access is switched off and no recent inventory is "
                "stored; showing the plant's local readings"
            )

    async def close(self) -> None:
        try:
            await self._stop()
        finally:
            await self._resume_faults()

    async def _resume_faults(self) -> None:
        """An attempt that never published gives the fault baseline back.

        Runs after this attempt's own coordinator saved its copy, so the
        retained view's save is the last write (review P49b).
        """
        view, self._faults_from = self._faults_from, None
        attempt, self._attempt_faults = self._attempt_faults, None
        resume = getattr(view, "async_resume_faults", None)
        if resume is None or self._published:
            return
        try:
            if attempt is not None:
                # Even if this attempt's stop failed or timed out: its copy
                # is saved now and never written again, so it cannot replace
                # the view's baseline later.
                await attempt.async_hand_over()
            await resume(self)
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.ERROR,
                "A fault baseline could not be taken back",
                error=err,
            )

    async def _stop(self) -> None:
        self._closed = True
        current = asyncio.current_task()
        for task in tuple(self._tasks):
            if task is not current:
                task.cancel()
        if self._remove_listener is not None:
            self._remove_listener()
            self._remove_listener = None
        coordinator = self.coordinator
        runtime = self.connection.runtime
        connection_id = self.connection.connection_id
        if (
            coordinator is None
            and self.context is not None
            and self._inventory is not None
            and self._gateway_id is not None
            and connection_id is not None
            and runtime.connection_phase(connection_id) is ConnectionPhase.AUTH_REQUIRED
        ):
            # A sibling stopped by the shared sign-in failure before it could
            # start from its inventory (review P40).
            await self._retain_from_inventory(
                self.context, self._gateway_id, self._inventory
            )
            coordinator = self.coordinator
        if coordinator is None:
            return
        # Plan 3.14: also a view handed to another binding of the plant.
        if self._plant_coordinator(coordinator) and runtime.holds_view(
            self.binding_id, coordinator
        ):
            await coordinator.async_stop_source(retain=True)
            if (
                LOCAL_PLANT_VIEW
                and coordinator.inventory_view
                and runtime.holds_view(self.binding_id, coordinator)
            ):
                # S1/2A: after its 30 days the local plant view takes over.
                coordinator.schedule_inventory_expiry()
        else:
            await coordinator.async_stop_source()
