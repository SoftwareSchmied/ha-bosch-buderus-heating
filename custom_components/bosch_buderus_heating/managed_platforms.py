"""Attach native entity objects to independently replaceable source attempts."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import EntityPlatform

from .access_types import inventory_family
from .aircon import AirconCoordinator
from .bacon.models import device_key
from .configuration import ConfigurationError
from .configuration_migration import legacy_cloud_connection_id
from .connection_inventory import RetainedEntity
from .connection_runtime import RepeatedFailure, SourceContext
from .const import DOMAIN, PLATFORMS
from .coordinator import BoschBuderusDataUpdateCoordinator
from .entity_scheme import LOCAL_ONLY_PART, moves_entries, sourceless_entities
from .entity_use import entity_use
from .local_only_cleanup import remove_orphaned_connection_entities
from .managed_bacon import BaconDeviceAccess
from .platform_scope import EntityBuilder, Listener, PlatformScope
from .state_twins import READ_PLATFORMS, note_entity
from .storage_compat import LEGACY_CLOUD_ADAPTER
from .wallbox import WallboxCoordinator

if TYPE_CHECKING:
    from .managed_entry import ManagedEntry
    from .pointt.metrics import RequestMetrics

_LOGGER = logging.getLogger(__name__)
# P49b: a read-only view (local readings alone) offers no controls.
# R1: the longest wait for a replaced source's entities to be removed.
_PREFIX_WAIT_SECONDS = 30.0
# C57: the longest wait for running attachments before the platforms unload.
_SUSPEND_WAIT_SECONDS = 5.0
_READ_ONLY_PLATFORMS = frozenset(
    {Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT}
)
# K-E3: the most loop turns a reading platform lets the other platforms of a
# source build first (they only need their turn; nothing is waited for).
_CONTROL_TURNS = 20


@dataclass(slots=True)
class _Source:
    value: object
    scope: PlatformScope
    prefix: str
    context: SourceContext | None = None
    # Plan 3.16 (OA-11a), rule of existence: the unique-ID prefix of the
    # registered entities this source stands in for while it does not build
    # them (a view from local readings alone: all of its plant; any other
    # view of a plant: its local single entities, LO-3); on a platform a
    # view offers nothing for, it builds only those stand-ins.
    stand_in_prefix: str | None = None
    builds: bool = True
    # K-R2-1 of RV-OA-11b: under the app (a way that moves entries) also the
    # registered entities of its plant whose inventory row another binding
    # of the plant wrote last (a source of the plant delivered them, the app
    # does not); any other entity the app does not build stays a restored
    # placeholder Home Assistant lets the user delete.
    carried: bool = False
    # K-R2-1: the plant of a view from its local readings alone; its entities
    # are recorded for the plant with its local binding (``record_view``).
    view_of: str | None = None


@dataclass(slots=True)
class _Attachment:
    source: _Source
    listeners: list[Listener] = field(default_factory=list)
    entities: list[Entity] = field(default_factory=list)
    pending: list[Entity] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    active: bool = True
    # Rule of existence: the stand-ins by unique ID, and whether they were
    # worked out (once, when the attachment first adds).
    stand_ins: dict[str, Entity] = field(default_factory=dict)
    stood_in: bool = False

    def invalidate(self) -> None:
        self.active = False
        self.pending.clear()
        for remove in self.listeners:
            remove()
        self.listeners.clear()


def _gap_value(value: object, path: str | None) -> bool:
    """0f no. 26: whether a cloud view shows the reading of ``path`` from the
    local access only (``local_gap_fill``); False for any other source."""
    gaps = getattr(value, "local_gaps", None)
    return path is not None and callable(gaps) and path in gaps()


def _plant_view_of(runtime: object, target_id: str, view: object) -> str | None:
    """K-R2-1 of RV-OA-11b: the plant a view records inventory rows for:
    only the view of a plant from its local readings (``target_views``),
    never a gateway tree a cloud source hands over."""
    views = getattr(runtime, "target_views", None)
    return target_id if views is not None and views().get(target_id) is view else None


class ManagedPlatforms:
    """Coordinate platforms without changing the owner or restarting peers."""

    def __init__(self, owner: ManagedEntry) -> None:
        self.owner = owner
        self._platforms: dict[Platform, _Platform] = {}
        self._closed = False
        # K-E3: every platform registered (or their setups ran).
        self._registered = asyncio.Event()

    def register(self, name: Platform, build: EntityBuilder) -> None:
        if self._closed or name in self._platforms:
            raise RuntimeError("Platform lifecycle is not ready for registration")
        platform = entity_platform.async_get_current_platform()
        controller = _Platform(self.owner, name, platform, build)
        self._platforms[name] = controller
        self.owner.entry.async_on_unload(controller.stop)
        if name is Platform.SENSOR:
            # B-080 (plan 3.16): the entities of a removed access go with it,
            # never one in use; at each start, before the sources build.
            entry_id = self.owner.entry.entry_id
            remove_orphaned_connection_entities(
                self.owner.hass,
                entry_id,
                tuple(self.owner.connections.snapshot.connections),
                legacy_cloud_connection_id(entry_id),
            )
        controller.changed()
        if set(PLATFORMS) <= set(self._platforms):
            self._registered.set()

    def platforms_forwarded(self) -> None:
        """Every platform setup ran (one that failed never registers)."""
        self._registered.set()

    async def controls_first(self, key: str) -> None:
        """K-E3: the other platforms of source ``key`` build their entities
        before a reading platform adds its own, so that a reading knows
        whether a control of its value exists (its name then says "(state)")
        before Home Assistant writes its first state. Only the platforms'
        own turns are given; a platform that does not build in them does
        not hold the readings back (the name follows when it comes)."""
        await self._registered.wait()
        for _ in range(_CONTROL_TURNS):
            if all(
                controller.built(key)
                for name, controller in tuple(self._platforms.items())
                if name not in READ_PLATFORMS
            ):
                return
            await asyncio.sleep(0)

    async def suspend(self) -> None:
        """C57: before Home Assistant unloads the platforms, no source adds an
        entity any more; running attachments end first (bounded).

        The entities stay: unloading the platforms removes them.
        """
        self._registered.set()
        for controller in self._platforms.values():
            controller.suspend()
        jobs = [
            job
            for controller in self._platforms.values()
            for job in controller.jobs
            if not job.done()
        ]
        if jobs:
            await asyncio.wait(jobs, timeout=_SUSPEND_WAIT_SECONDS)

    def resume(self, unloaded: Collection[Platform] = ()) -> None:
        """The platforms were not all unloaded: attach the sources again where
        the platform is still set up; one already unloaded stays stopped.

        ``unloaded`` names the platforms whose unload succeeded; Home
        Assistant before 2026.10 still lists them afterwards."""
        loaded = entity_platform.async_get_platforms(self.owner.hass, DOMAIN)
        for name, controller in self._platforms.items():
            if name not in unloaded and any(
                platform is controller.platform for platform in loaded
            ):
                controller.resume()
            else:
                controller.stop()

    async def close(self) -> None:
        self._closed = True
        self._registered.set()
        for controller in self._platforms.values():
            controller.stop()
        await asyncio.gather(*(p.close() for p in self._platforms.values()))


class _Platform:
    """Serialize replacement per binding while other bindings keep running."""

    def __init__(
        self,
        owner: ManagedEntry,
        name: Platform,
        platform: EntityPlatform,
        build: EntityBuilder,
    ) -> None:
        self.owner, self.name, self.platform, self.build = owner, name, platform, build
        self._active: dict[str, _Attachment] = {}
        self._jobs: dict[str, asyncio.Task[None]] = {}
        self._closed = False
        # C57: while Home Assistant unloads the platform, nothing is added.
        self._suspended = False
        # C60: the inventory and registry problems already logged.
        self._record_logged: set[str] = set()
        self._attach_failure = RepeatedFailure(
            _LOGGER,
            f"A source's native entities could not be attached to the {name} platform",
            level=logging.ERROR,
        )
        # C68: the attached sources follow phases and the configuration;
        # local readings reach the entities through their coordinators.
        self._unsubscribe = owner.connections.subscribe(
            self.changed, local_values=False
        )

    @property
    def jobs(self) -> tuple[asyncio.Task[None], ...]:
        return tuple(self._jobs.values())

    def built(self, key: str) -> bool:
        """K-E3: whether this platform built its entities of source ``key``
        (or has none to build)."""
        if self._closed or self._suspended:
            return True
        desired = self._sources().get(key)
        if desired is None:
            return True
        attached = self._active.get(key)
        return attached is not None and attached.source.value is desired.value

    def _sources(self) -> dict[str, _Source]:
        if self._closed:
            return {}
        runtime = self.owner.connections
        sources: dict[str, _Source] = {}
        # X152: the full view of an iCom system kept for its cloud switched on
        # again stays attached as its target's view until the cloud publishes.
        trees: dict[str, object] = {}
        for key, binding in tuple(runtime.snapshot.bindings.items()):
            # P40: a stopped cloud source stays attached while local readings
            # back it, so its entities keep showing local values.
            value = runtime.display_data(key)
            context = runtime.display_context(key)
            if value is None or context is None:
                continue
            if (
                getattr(value, "reads_gateway_tree", False) is True
                and runtime.source_data(key) is None
            ):
                trees[binding.target_id] = value
                continue

            def current(key: str = key, value: object = value) -> bool:
                return not self._closed and runtime.display_data(key) is value

            scope = PlatformScope(
                self.owner.entry.entry_id, lambda _: None, current=current
            )
            stand_in: str | None = None
            builds = True
            carried = False
            if isinstance(value, BoschBuderusDataUpdateCoordinator):
                read_only = getattr(value, "read_only_view", False) is True
                builds = not read_only or self.name in _READ_ONLY_PLATFORMS
                scope.coordinators = (value,)
                prefix = value.gateway.gateway_id + ":"
                # LO-2, 3.16: a cloud whose way moves no entry (no 8C-c) offers
                # its paths only; every other registered entity of the plant
                # stays an object without a source (the app's own controls
                # under the Open Web API). Under the app only the local single
                # entities, and what another source of the plant delivered
                # last (``carried``; OA-11b, K-R2-1 of RV-OA-11b).
                whole = read_only or not moves_entries(value)
                stand_in = prefix if whole else prefix + LOCAL_ONLY_PART
                carried = not whole
                # The request counts of the app's PointT client; a client
                # without them (the Open Web API: its own request and quota
                # sensors are OA-UX1) adds no metric source.
                metrics = getattr(value.app_client, "metrics", None)
                if self.name is Platform.SENSOR and metrics is not None:
                    connection = binding.connection_id
                    namespace = self.owner.entry.entry_id
                    if connection != legacy_cloud_connection_id(namespace):
                        namespace += ":connection:" + connection
                    metric_scope = PlatformScope(
                        namespace,
                        lambda _: None,
                        metrics=metrics,
                        metric_updates=runtime.subscribe,
                        current=partial(self._metrics_current, connection, metrics),
                    )
                    # NUL cannot occur in a binding identifier.
                    sources["\0metrics:" + connection] = _Source(
                        metrics, metric_scope, namespace + ":request_metrics:"
                    )
            elif isinstance(value, WallboxCoordinator):
                scope.wallboxes = (value,)
                prefix = value.gateway.gateway_id + ":"
            elif isinstance(value, AirconCoordinator):
                scope.aircons = (value,)
                prefix = value.gateway.gateway_id + ":"
            elif isinstance(value, BaconDeviceAccess):
                if value.client.subject is None:
                    continue
                scope.bacon = value
                prefix = device_key(value.client.subject, value.source.serial) + ":"
            else:
                continue
            sources[key] = _Source(
                value, scope, prefix, context, stand_in, builds, carried
            )
        # R1 (P49b): systems whose cloud access was removed, shown from their
        # local readings. No context: nothing is recorded for a binding.
        for target_id, view in {**trees, **runtime.target_views()}.items():
            if not isinstance(view, BoschBuderusDataUpdateCoordinator):
                continue
            # P16b.2: an iCom system with local control offers controls.
            view_builds = self.name in _READ_ONLY_PLATFORMS or (
                getattr(view, "offers_controls", False) is True
            )
            read_only = getattr(view, "read_only_view", False) is True
            if not view_builds and not read_only:
                continue

            def shown(target_id: str = target_id, value: object = view) -> bool:
                return not self._closed and (
                    runtime.target_views().get(target_id) is value
                    or runtime.tree_handover(target_id) is value
                )

            scope = PlatformScope(
                self.owner.entry.entry_id, lambda _: None, current=shown
            )
            scope.coordinators = (view,)
            # NUL cannot occur in a target identifier.
            prefix = view.gateway.gateway_id + ":"
            sources["\0target:" + target_id] = _Source(
                view,
                scope,
                prefix,
                stand_in_prefix=prefix if read_only else prefix + LOCAL_ONLY_PART,
                builds=view_builds,
                view_of=_plant_view_of(runtime, target_id, view),
            )
        return sources

    def _wake_after(self, key: str, _finished: asyncio.Task[None]) -> None:
        if not self._closed:
            self._wake(key)

    async def _others_removed(self, key: str, attached: _Attachment) -> bool:
        """Wait until no other attachment that is going away holds entities
        of the same unique-ID prefix (R1: binding view and target view).

        False when this attachment is no longer wanted, or when the other one
        is still not removed after a bounded time: then nothing is added now;
        the entities stay pending and are added once the other one is gone.
        """
        prefix = attached.source.prefix
        deadline = asyncio.get_running_loop().time() + _PREFIX_WAIT_SECONDS
        while attached.active:
            desired = self._sources()
            waiting = []
            for other, previous in tuple(self._active.items()):
                if other == key or previous.source.prefix != prefix:
                    continue
                wanted = desired.get(other)
                if (
                    previous.active
                    and wanted is not None
                    and wanted.value is previous.source.value
                ):
                    continue  # still shown: not one to wait for
                self._wake(other)
                job = self._jobs.get(other)
                if job is not None and job is not asyncio.current_task():
                    waiting.append(job)
            if not waiting:
                return True
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                _LOGGER.debug("Entities of a replaced source are still attached")
                for job in waiting:
                    # Try again once the other source is gone.
                    job.add_done_callback(partial(self._wake_after, key))
                return False
            await asyncio.wait(waiting, timeout=remaining)
        return False

    def _metrics_current(self, connection: str, metrics: RequestMetrics) -> bool:
        if self._closed:
            return False
        runtime = self.owner.connections
        return any(
            binding.connection_id == connection
            and isinstance(
                value := runtime.source_data(key), BoschBuderusDataUpdateCoordinator
            )
            and getattr(value.app_client, "metrics", None) is metrics
            for key, binding in tuple(runtime.snapshot.bindings.items())
        )

    def changed(self) -> None:
        if self._suspended:
            return
        sources = self._sources()
        for key in self._active.keys() | sources.keys():
            attached, desired = self._active.get(key), sources.get(key)
            if attached is not None and (
                desired is None or attached.source.value is not desired.value
            ):
                attached.invalidate()
            if (
                attached is None
                or desired is None
                or not attached.active
                or attached.source.value is not desired.value
                or attached.pending
            ):
                self._wake(key)

    def suspend(self) -> None:
        """C57: no attachment adds entities any more; they stay attached
        until the platform removes them."""
        self._suspended = True
        for attached in self._active.values():
            attached.invalidate()

    def resume(self) -> None:
        """The platform stays loaded: replace the suspended attachments."""
        if self._closed or not self._suspended:
            return
        self._suspended = False
        self.changed()

    def _wake(self, key: str) -> None:
        if self._suspended:
            return
        old = self._jobs.get(key)
        if old is not None and not old.done():
            return
        task = self.owner.hass.async_create_background_task(
            self._run(key), "home_comfort_entity_source", eager_start=False
        )
        self._jobs[key] = task

        def done(finished: asyncio.Task[None]) -> None:
            if self._jobs.get(key) is finished:
                self._jobs.pop(key)
            if finished.cancelled():
                return
            if (error := finished.exception()) is not None:
                # C61: once per series with the error class, details at debug.
                self._attach_failure.failed(error, key)
            else:
                self._attach_failure.succeeded(key)

        task.add_done_callback(done)

    async def _run(self, key: str) -> None:
        try:
            await self._reconcile(key)
        except BaseException:
            # A partial attachment must not retain listeners or prevent a later
            # source update from retrying through the same registry identity.
            if attached := self._active.get(key):
                await self._remove(attached)
                self._active.pop(key, None)
            raise

    async def _remove(self, attached: _Attachment) -> frozenset[str]:
        """Remove the attachment's entities; the unique IDs it removed."""
        attached.invalidate()
        entities = [
            item
            for item in attached.entities
            if item.entity_id and self.platform.entities.get(item.entity_id) is item
        ]
        await asyncio.gather(*(item.async_remove() for item in entities))
        attached.entities.clear()
        attached.stand_ins.clear()
        return frozenset(item.unique_id for item in entities if item.unique_id)

    async def _stand_in_for(self, key: str, removed: frozenset[str]) -> None:
        """Rule of existence across sources (plan 3.16, OA-11a-N1 KL-1): an
        entity a replaced attachment removed that its successor under the same
        key does not build (outside its unique-ID prefix; the key gone) stays
        an object: a stand-in of another active attachment whose prefix covers
        it, until a real entity of any attachment takes its unique ID
        (``_give_way``). Example: the local plant view of a plant leaves when
        the app access joins, and the app reads a circuit only later."""
        if self._suspended or self._closed or not removed:
            return
        desired = self._sources().get(key)
        left = {
            unique_id
            for unique_id in removed
            if desired is None or not unique_id.startswith(desired.prefix)
        }
        present = {
            entity.unique_id
            for entity in self.platform.entities.values()
            if entity.unique_id
        }
        for attached in tuple(self._active.values()):
            if not left:
                return
            if not attached.active or not attached.source.scope.current():
                continue
            prefix = attached.source.prefix
            covered = {unique_id for unique_id in left if unique_id.startswith(prefix)}
            if not covered:
                continue
            found = [
                entity
                for entity in sourceless_entities(
                    self.owner.hass,
                    self.owner.entry.entry_id,
                    self.name,
                    prefix,
                    present,
                )
                if entity.unique_id in covered
            ]
            left -= covered
            if not found:
                continue
            for entity in found:
                assert entity.unique_id is not None
                attached.stand_ins[entity.unique_id] = entity
                present.add(entity.unique_id)
            attached.entities.extend(found)
            await self.platform.async_add_entities(found)

    async def _reconcile(self, key: str) -> None:
        while True:
            if self._suspended:
                return  # the platform unloads; it removes the entities
            desired = self._sources().get(key)
            attached = self._active.get(key)
            if attached is not None and (
                not attached.active
                or desired is None
                or attached.source.value is not desired.value
            ):
                removed = await self._remove(attached)
                self._active.pop(key, None)
                await self._stand_in_for(key, removed)
                # Removing entity listeners can yield; re-read current ownership.
                continue
            if desired is None:
                return
            if attached is None:
                attached = _Attachment(desired)
                desired.scope.async_on_unload = attached.listeners.append
                self._active[key] = attached

                def add(
                    new_entities: Iterable[Entity],
                    update_before_add: bool = False,
                    *,
                    config_subentry_id: str | None = None,
                    attached: _Attachment = attached,
                ) -> None:
                    if update_before_add or config_subentry_id is not None:
                        raise ValueError(
                            "Managed entities use their source's current data"
                        )
                    if not attached.active or not attached.source.scope.current():
                        return
                    use = entity_use(self.owner.hass, self.owner.entry)
                    for entity in new_entities:
                        identity = entity.unique_id
                        if not identity or not identity.startswith(
                            attached.source.prefix
                        ):
                            raise ConfigurationError("entity_source_identity_conflict")
                        # G3/O51: also an entity the registry keeps disabled.
                        use.note(self.name, entity)
                        # K-E3: a reading next to a control says "(state)".
                        note_entity(self.name, entity)
                        if identity not in attached.seen:
                            attached.seen.add(identity)
                            attached.pending.append(entity)
                    self._wake(key)

                try:
                    if desired.builds:
                        self.build(desired.scope, add)
                except Exception:
                    attached.invalidate()
                    self._active.pop(key, None)
                    raise
            if not attached.pending and (
                attached.stood_in or attached.source.stand_in_prefix is None
            ):
                return
            if not await self._others_removed(key, attached):
                if attached.active:
                    return  # pending; added once the other source is gone
                continue
            if self.name in READ_PLATFORMS:
                # K-E3: the controls of the source first (state_twins).
                await self.owner.platforms.controls_first(key)
            entities, attached.pending = attached.pending, []
            if not attached.active or not attached.source.scope.current():
                continue
            # C60: a problem of one entity never blocks the others.
            entities = [
                entity for entity in entities if self._record(entity, attached.source)
            ]
            entities += self._stand_ins(attached, entities)
            await self._give_way(attached, entities)
            if not entities:
                continue
            attached.entities.extend(entities)
            await self.platform.async_add_entities(entities)
            await self.owner.inventory.save()

    def _stand_ins(self, attached: _Attachment, entities: list[Entity]) -> list[Entity]:
        """Plan 3.16: once, when a source first adds, a stand-in for each
        registered entity under its stand-in prefix on this platform that no
        source built (no object would show "no longer provided")."""
        prefix = attached.source.stand_in_prefix
        if attached.stood_in or prefix is None:
            return []
        attached.stood_in = True
        present = {
            entity.unique_id
            for entity in (*self.platform.entities.values(), *entities)
            if entity.unique_id
        } | attached.seen
        # KL-1: a stand-in another attachment holds (``_stand_in_for``) counts as
        # present, also while it is still being added.
        held = {
            unique_id
            for other in self._active.values()
            for unique_id in other.stand_ins
        }
        present |= held
        found = sourceless_entities(
            self.owner.hass,
            self.owner.entry.entry_id,
            self.name,
            prefix,
            present,
        )
        if carried := self._carried(attached.source):
            present |= {entity.unique_id for entity in found if entity.unique_id}
            found += [
                entity
                for entity in sourceless_entities(
                    self.owner.hass,
                    self.owner.entry.entry_id,
                    self.name,
                    attached.source.prefix,
                    present,
                )
                if entity.unique_id in carried
            ]
        for entity in found:
            assert entity.unique_id is not None
            # One stand-in per unique ID across the attachments (KL-1).
            assert entity.unique_id not in held, entity.unique_id
            attached.stand_ins[entity.unique_id] = entity
        return list(found)

    def _carried(self, source: _Source) -> frozenset[str]:
        """K-R2-1 of RV-OA-11b: the unique IDs on this platform under the
        source's prefix whose inventory row another binding of its plant
        wrote last (plan 3.14: a binding takes over the rows it delivers),
        so a source of the plant delivered them and this one does not (a
        circuit of the local plant view or the Open Web API the app plant
        lacks; OA-T1d 10a(b)). Empty unless the source carries them."""
        context = source.context
        if not source.carried or context is None:
            return frozenset()
        binding_id = context.generation.binding_id
        binding = context.runtime.snapshot.bindings.get(binding_id or "")
        if binding is None:
            return frozenset()
        # Also a binding removed since (the local access of the plant view):
        # what it delivered last stays an object (rule of existence).
        return frozenset(
            item.unique_id
            for item in self.owner.inventory.entities
            if item.platform == self.name
            and item.target_id == binding.target_id
            and item.binding_id != binding_id
            and item.unique_id.startswith(source.prefix)
        )

    async def _give_way(self, attached: _Attachment, entities: list[Entity]) -> None:
        """A stand-in leaves before the real entity of its unique ID is added
        (the registry entry, so the entity ID and history, stays), whichever
        attachment holds it (``_stand_in_for``)."""
        holders = (
            attached,
            *(item for item in self._active.values() if item is not attached),
        )
        leaving: list[tuple[_Attachment, Entity]] = []
        for entity in entities:
            if getattr(entity, "sourceless", False) or not entity.unique_id:
                continue
            for holder in holders:
                if (
                    stand_in := holder.stand_ins.pop(entity.unique_id, None)
                ) is not None:
                    leaving.append((holder, stand_in))
                    break
        for holder, stand_in in leaving:
            if stand_in in holder.entities:
                holder.entities.remove(stand_in)
            if (
                stand_in.entity_id
                and self.platform.entities.get(stand_in.entity_id) is stand_in
            ):
                await stand_in.async_remove()

    def _record(self, entity: Entity, source: _Source) -> bool:
        """Record an entity before it is added; False: it is not added.

        An entity whose registry entry belongs to another entry is skipped,
        never claimed. The inventory is optional: an entity it cannot record
        (for example at its limit) is added anyway. Each problem is logged
        once per platform with its code, then at debug level.
        """
        assert entity.unique_id is not None
        registry = er.async_get(self.owner.hass)
        if identity := registry.async_get_entity_id(
            self.name, DOMAIN, entity.unique_id
        ):
            existing = registry.async_get(identity)
            assert existing is not None
            if existing.config_entry_id != self.owner.entry.entry_id:
                self._record_problem(
                    "entity_registry_owner_conflict",
                    "An entity registered for another entry is skipped",
                )
                return False
        context = source.context
        if context is None:
            if source.view_of is not None:
                self._record_view(entity, source.view_of)
            # Account statistics belong to a connection, never to an appliance target.
            return True
        binding_id = context.generation.binding_id
        assert binding_id is not None
        binding = context.runtime.snapshot.bindings[binding_id]
        description = getattr(entity, "entity_description", None)
        path = getattr(description, "resource_path", None)
        # ON-2-T5 (0f no. 26, plan 3.14): a reading only the local access has,
        # shown under the app's entity (``local_gap_fill``), is delivered by
        # the plant's local binding and recorded with it, so after the local
        # access is gone it still counts as delivered by another source of the
        # plant (``_carried``): a stand-in, never a restored placeholder.
        if (
            source.carried
            and _gap_value(source.value, path)
            and self._record_view(entity, binding.target_id, take_over=binding_id)
        ):
            return True
        try:
            self.owner.inventory.record(
                RetainedEntity(
                    self.name,
                    entity.unique_id,
                    binding.target_id,
                    binding_id,
                    # OA-U-19: the resource family, as the released code reads
                    # it (the Open Web API's bindings belong to "pointt"); an
                    # unknown adapter has none and is refused by the record.
                    inventory_family(binding.adapter) or "",
                    entity.unique_id,
                    path,
                ),
                context,
            )
        except ConfigurationError as error:
            self._record_problem(
                str(error),  # a static code
                "An entity could not be recorded in the entity inventory; it is "
                "added anyway",
            )
        return True

    def _record_view(
        self, entity: Entity, target_id: str, *, take_over: str | None = None
    ) -> bool:
        """K-R2-1 of RV-OA-11b: an entity of the view of a plant from its
        local readings, recorded for the plant with its local binding
        (``ConnectionInventory.record_view``), so after a new start under the
        app it still counts as delivered by another source of the plant
        (``_carried``). The view's coordinator reads the plant's resources.
        ON-2-T5: also a gap value shown under the app's entity, whose row
        the app's binding (``take_over``) may have written. False: the plant
        has no local binding."""
        assert entity.unique_id is not None
        local = self.owner.connections.plant_access(target_id).local
        if local is None:
            return False
        description = getattr(entity, "entity_description", None)
        try:
            self.owner.inventory.record_view(
                RetainedEntity(
                    self.name,
                    entity.unique_id,
                    target_id,
                    local,
                    # The view's coordinator reads PointT resources, the
                    # family of the cloud adapter of a plant.
                    inventory_family(LEGACY_CLOUD_ADAPTER) or "",
                    entity.unique_id,
                    getattr(description, "resource_path", None),
                ),
                take_over=take_over,
            )
        except ConfigurationError as error:
            self._record_problem(
                str(error),  # a static code
                "An entity could not be recorded in the entity inventory; it is "
                "added anyway",
            )
        return True

    def _record_problem(self, code: str, message: str) -> None:
        if code in self._record_logged:
            _LOGGER.debug("%s (%s, %s)", message, code, self.name)
            return
        self._record_logged.add(code)
        _LOGGER.warning(
            "%s (%s, %s); further cases are logged at debug level",
            message,
            code,
            self.name,
        )

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._unsubscribe()
        for attached in self._active.values():
            attached.invalidate()
        self.changed()

    async def close(self) -> None:
        self.stop()
        while self._jobs:
            await asyncio.gather(*tuple(self._jobs.values()), return_exceptions=True)
