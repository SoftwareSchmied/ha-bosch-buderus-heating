"""The entities of a plant from its local readings, without a cloud (P49b).

Without a working cloud a plant keeps its full local entities: every readable
local reading becomes an entity (``local_plant_view``). Readings of the pair
catalog and of paths the cloud offered keep the cloud's form and unique IDs,
so their history continues; all others are local-only sensors under the P45
rules. The view is read-only: it never writes, never requests anything from
the cloud and offers no controls.

``LocalPlantCoordinator`` reuses the lifecycle of a dormant cloud view (P49):
a dormant connection, the retained slot of the cloud binding and the managed
platforms. Its data is rebuilt from the local readings on every publication:

- The entity set only grows: an entity once offered stays, unavailable while
  its reading is not current, so a missing reading never removes it.
- Values are shown regardless of the ``local_values`` option.
- Counters follow the counter rule: without stored history a counter stays
  unavailable, and it never shows a number below the last one shown. A
  counter the cloud never offered for the system (a plant set up with the
  local access only) starts from its first local reading (X75).
- The local error list alone decides the fault state.
- The entities follow a changed view at most once per five seconds (P76,
  like the local readings of a cloud view, P71); a changed fault state at
  once.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import replace
from functools import cache
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, cast

from homeassistant.components.sensor import SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .capabilities import LOCAL_READINGS_VIEW
from .connection_runtime import RepeatedFailure
from .const import PollingProfile
from .coordinator import (
    COUNTER_HELD_CATEGORY,
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from .discovery_partial import fact_paths, names_waiting, waits_for_names
from .entry_runtime import runtime_of
from .local_only_sensor import UNIQUE_ID_PART
from .local_plant_view import (
    build_local_plant_view,
    cloud_form,
    from_template,
    local_reading,
    registered_paths,
)
from .managed_pointt import ManagedPointTCoordinator
from .observations import canonical_unit
from .pointt import Gateway, PointTClient
from .pointt.exceptions import SourceStopped
from .pointt.metrics import RequestMetrics
from .pointt.models import Resource
from .pointt.transport import RateLimitBackoff
from .startup_data import StartupSession

if TYPE_CHECKING:
    from .connection_runtime import ConnectionRuntime
    from .discovery_inventory import DiscoveryInventory
    from .local_api.models import LocalObservation
    from .local_only import LocalOnlyDefinition
    from .local_state import LocalSourceState
    from .managed_pointt import PointTSource
    from .observations import Observation

_LOGGER = logging.getLogger(__name__)

LOCAL_PLANT_MODE = "local_plant"
# A reading of the view that the local access does not supply right now.
LOCAL_NOT_CURRENT_CATEGORY = "local_not_current"
# P76: what the pacer gathers for a changed view (it has no paths of its own).
_VIEW_CHANGED: Final = frozenset({"local_plant_view"})
_COUNTER_CLASSES = frozenset(
    {SensorStateClass.TOTAL, SensorStateClass.TOTAL_INCREASING}
)


@cache
def _local_facts() -> frozenset[str]:
    """DEV-NAME: the facts of the names among the reads of the local
    interface (the type of each heat source it documents)."""
    from .local_polling.policy import candidates

    return fact_paths(request.path for request in candidates())


def registered_local_only_paths(
    hass: HomeAssistant, entry_id: str, gateway_id: str
) -> frozenset[str]:
    """Paths of the registered local-only sensors (P45) of one gateway."""
    prefix = f"{gateway_id}{UNIQUE_ID_PART}"
    registry = er.async_get(hass)
    return frozenset(
        "/" + entity.unique_id.removeprefix(prefix).replace(":", "/")
        for entity in er.async_entries_for_config_entry(registry, entry_id)
        if entity.domain == "sensor" and entity.unique_id.startswith(prefix)
    )


class _DefaultProfile:
    def polling_profile(self) -> PollingProfile:
        return PollingProfile.STANDARD


class TargetHost:
    """R1 (P49b): what a local plant view needs from a cloud source, for a
    system whose cloud access was removed. Detached from any connection: it
    never requests, never signs in and registers no request resources."""

    binding_id: str | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: ConnectionRuntime,
        target_id: str,
        gateway_id: str,
    ) -> None:
        from .managed_cloud import _DormantTokens

        self.connection = SimpleNamespace(
            hass=hass,
            entry=entry,
            runtime=runtime,
            connection_id=None,
            configuration=_DefaultProfile(),
            startup=StartupSession((gateway_id,)),
            tokens=_DormantTokens(),
            backoff=RateLimitBackoff(),
            resources=SimpleNamespace(
                metrics=RequestMetrics(), semaphore=asyncio.Semaphore(1)
            ),
        )
        self.binding = SimpleNamespace(target_id=target_id)

    def current(self) -> bool:
        return False

    def ensure_current(self) -> None:
        raise SourceStopped()

    def authentication_failed(self) -> None:
        """There is no sign-in to renew."""


class PlantViewFactory:
    """Plan 3.14: the view of a plant shown from its local readings alone,
    for every kind of access (``ConnectionRuntime`` asks it; no cloud
    factory builds such a view)."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        runtime: Callable[[], ConnectionRuntime],
    ) -> None:
        self.hass, self.entry, self.runtime = hass, entry, runtime

    async def build(self, target_id: str, gateway_id: str) -> Any:
        """R1: the local plant view of a system whose cloud access was
        removed (X152: or, for an iCom system, switched off). Detached from
        any connection: no request resources are registered, nothing is
        requested and no sign-in is used."""
        from .discovery_inventory import discovery_inventory
        from .icom_plant import async_build_icom_plant, icom_plant_target

        runtime = self.runtime()
        if icom_plant_target(runtime, target_id):
            # P16b.1: an iCom system is read in full from its gateway; X152:
            # also while its cloud access is only switched off.
            return await async_build_icom_plant(
                self.hass,
                self.entry,
                runtime,
                target_id,
                gateway_id,
                for_switched_off_cloud=runtime.cloud_state(target_id) == "off",
            )
        inventory = discovery_inventory(self.hass, self.entry.entry_id)
        await inventory.async_load()
        host = TargetHost(self.hass, self.entry, runtime, target_id, gateway_id)
        target = runtime.snapshot.targets.get(target_id)
        details = target.to_data().get("local_details") if target else None
        details = details if isinstance(details, dict) else {}
        model, brand = details.get("model"), details.get("brand")
        device_type = details.get("device_type")
        return await async_build_local_plant(
            host,
            gateway_id,
            inventory,
            # Step 7: what the local setup read; never an identifier.
            model=model if isinstance(model, str) else None,
            brand=brand if isinstance(brand, str) else None,
            # P16.1: an iCom plant set up without a cloud reads its faults
            # by the iCom rules.
            device_type=device_type if device_type == "icom" else None,
        )


async def async_build_local_plant(
    host: Any,
    gateway_id: str,
    inventory: DiscoveryInventory,
    *,
    model: str | None = None,
    brand: str | None = None,
    device_type: str | None = None,
) -> LocalPlantCoordinator | None:
    """Build and load a local plant view of the host's target, not kept yet.

    ``None`` when nothing could show the readings (no enabled local access)
    or for a wallbox; then nothing is built, loaded or written.
    """
    from .aircon import is_aircon_gateway
    from .local_selection import LocalSelection
    from .wallbox import is_wallbox

    connection = host.connection
    target_id = host.binding.target_id
    if not LocalSelection(connection.runtime, target_id).has_local_access:
        return None
    stored = inventory.gateway(gateway_id)
    # The stored gateway at any age: its name and model, never a request.
    gateway = (
        stored.gateway
        if stored is not None
        else Gateway(gateway_id, model=model, device_type=device_type)
    )
    if is_wallbox(gateway) or is_aircon_gateway(gateway):
        return None
    # D1/1A: descriptions kept beyond the age limit, and the resources within
    # it (with their shape); used only where they fit a reading.
    templates = {
        **inventory.templates(gateway_id),
        **inventory.resources(gateway_id),
    }
    owner = runtime_of(connection.entry)
    records = getattr(getattr(owner, "inventory", None), "entities", ())
    # Every recorded cloud entity of the target, also of a removed access.
    cloud_paths = {
        item.resource_path
        for item in records
        if item.target_id == target_id
        and item.adapter == "pointt"
        and item.resource_path is not None
    } | templates.keys()
    # The view never requests: a detached host gets a dormant client, a
    # cloud source hands over its own resource client (the app's PointT
    # client or that of the Open Web API, which has no sign-in tokens).
    client = (
        PointTClient(
            async_get_clientsession(connection.hass),
            connection.tokens,
            metrics=connection.resources.metrics,
            backoff=connection.backoff,
            request_semaphore=connection.resources.semaphore,
            request_guard=host.ensure_current,
            gateway_id=gateway_id,
        )
        if isinstance(host, TargetHost)
        else host._client(gateway_id)
    )
    coordinator = LocalPlantCoordinator(
        host,
        client,
        gateway,
        cloud_paths=cloud_paths,
        local_only_paths=registered_local_only_paths(
            connection.hass, connection.entry.entry_id, gateway_id
        ),
        templates=templates,
    )
    coordinator.brand_hint = brand
    try:
        await coordinator.async_load_fault_state()
        coordinator.refresh_view()
    except Exception:
        # A half-built view never writes and never listens.
        coordinator.faults.discard()
        await coordinator.async_stop_source()
        raise
    return coordinator


def _signature_part(observation: LocalObservation) -> tuple[object, ...]:
    """What decides an entity's shape: never the value itself."""
    document = observation.document
    data = observation.data
    value = getattr(data, "value", None)
    parts = getattr(data, "values", None)
    names: tuple[str, ...] = ()
    if isinstance(parts, tuple | list):
        names = tuple(
            sorted(
                str(name)
                for item in parts
                if isinstance(item, Mapping)
                for name in item
            )
        )
    allowed = document.get("allowedValues")
    return (
        observation.request.path,
        observation.type,
        str(document.get("unitOfMeasure", document.get("unit"))),
        tuple(str(item) for item in allowed) if isinstance(allowed, list) else None,
        type(data).__name__,
        type(value).__name__,
        names,
    )


def _same_current(
    before: Mapping[str, LocalObservation], after: Mapping[str, LocalObservation]
) -> bool:
    """The same current readings with the same answers, read anew or not."""
    from .local_selection import same_answer

    return before.keys() == after.keys() and all(
        same_answer(before[path], item) for path, item in after.items()
    )


def _part_names(resource: Resource) -> set[str] | None:
    names: set[str] = set()
    for item in resource.values:
        if not isinstance(item, Mapping):
            return None
        names.update(item)
    return names


def _fits(current: Resource, shape: Resource) -> bool:
    """A new reading fits the entity created from the first one.

    Plan 3.16 (ON-2 P8): a reading without a type or a unit of its own fits
    the shape that has them (taken from the stored cloud description,
    ``template_compatible``); a type or unit of its own must match."""
    ours, theirs = current.metadata, shape.metadata
    unit = canonical_unit(ours.unit)
    if (
        (ours.resource_type is not None and ours.resource_type != theirs.resource_type)
        or (unit is not None and unit != canonical_unit(theirs.unit))
        or isinstance(current.value, Mapping) != isinstance(shape.value, Mapping)
    ):
        return False
    if current.values and shape.values:
        # An array may be empty now; parts of a collection must stay the same.
        return _part_names(current) == _part_names(shape)
    return True


class LocalPlantCoordinator(ManagedPointTCoordinator):
    """A read-only plant view whose data comes from the local readings."""

    view_capabilities = LOCAL_READINGS_VIEW

    def __init__(
        self,
        source: PointTSource | TargetHost,
        client: PointTClient,
        gateway: Gateway,
        *,
        cloud_paths: Collection[str] = (),
        local_only_paths: Collection[str] = (),
        templates: Mapping[str, Resource] | None = None,
    ) -> None:
        # A target host offers what the view uses of a source (R1).
        super().__init__(cast("PointTSource", source), client, gateway)
        # Never polls and never requests: the cloud is not used.
        self.update_interval = None
        self.startup_mode = LOCAL_PLANT_MODE
        self.faults.local_authority = True
        # C61 (PRIV-2): a failure on every reading is logged once.
        self._view_failure = RepeatedFailure(
            _LOGGER, "The local plant view could not be updated"
        )
        self._fault_list_failure = RepeatedFailure(
            _LOGGER, "The local error list could not be applied"
        )
        self._cloud_paths = frozenset(cloud_paths)
        self._local_only_paths = frozenset(local_only_paths)
        # D1: cloud resources of the stored inventory (within its age rules)
        # as templates; used only when compatible.
        self._templates = dict(templates or {})
        self._sensors: dict[str, LocalOnlyDefinition] = {}
        self._current: dict[str, LocalObservation] = {}
        self._shape_signature: dict[str, tuple[object, ...]] | None = None
        # Per path: the reading whose shape was worked out, and that shape.
        self._shape_parts: dict[str, tuple[LocalObservation, tuple[object, ...]]] = {}
        self._value_marker: dict[str, LocalObservation] | None = None
        # Per path: the reading last interpreted for a local-only sensor.
        self._readings: dict[str, tuple[LocalObservation, Observation | None]] = {}
        self._counter_paths: frozenset[str] = frozenset()
        # DEV-NAME (option 1b): the roots of the paths whose names wait for a
        # fact the local access has not answered yet (``_names_waiting``);
        # None once every fact is answered (they stay answered).
        self._waiting: frozenset[str] | None = frozenset()
        self.data = {}
        self.last_update_success = False

    # ------------------------------------------------------------ view

    def local_plant_sensors(self) -> dict[str, LocalOnlyDefinition]:
        """Local-only sensors of the view by path; only grows."""
        return dict(self._sensors)

    def local_only_reading(self, path: str) -> Observation | None:
        """The current reading of one local-only sensor of the view.

        Interpreted once per reading: the sensor asks for it several times
        in every update pass.
        """
        observation = self._current.get(path) if path in self._sensors else None
        if observation is None:
            return None
        cached = self._readings.get(path)
        if cached is not None and cached[0] is observation:
            return cached[1]
        reading = local_reading(observation)
        self._readings[path] = (observation, reading)
        return reading

    @property
    def counter_paths(self) -> frozenset[str]:
        return self._counter_paths

    def refresh_view(self) -> bool:
        """Rebuild the view from the current local states; True if changed."""
        selection = self.local_selection
        states = selection.local_states() if selection is not None else ()
        shape: dict[str, LocalObservation] = {}
        current: dict[str, LocalObservation] = {}
        for state in states:
            if state is None:
                continue
            for observation in getattr(state, "last_observations", ()) or ():
                shape.setdefault(observation.request.path, observation)
            for observation in state.current_observations:
                current[observation.request.path] = observation
        shape.update(current)
        signature = {path: self._shape_part(item) for path, item in shape.items()}
        # The parts of readings no longer offered are not kept.
        for path in self._shape_parts.keys() - shape.keys():
            del self._shape_parts[path]
        grown = False
        waiting = self._waiting
        if waiting is not None:
            self._waiting = self._names_waiting(states)
        if signature != self._shape_signature or self._waiting != waiting:
            self._shape_signature = signature
            grown = self._grow(shape.values())
        self._current = current
        for path in self._readings.keys() - current.keys():
            del self._readings[path]
        # A new read with the same answer changes nothing shown (G1).
        unchanged = self._value_marker is not None and _same_current(
            self._value_marker, current
        )
        self._value_marker = current
        if not grown and unchanged:
            return False
        self.data = self._snapshots(current)
        self.last_update_success = bool(current)
        return True

    def _shape_part(self, observation: LocalObservation) -> tuple[object, ...]:
        """The shape of one reading, worked out once per reading."""
        path = observation.request.path
        cached = self._shape_parts.get(path)
        if cached is not None and cached[0] is observation:
            return cached[1]
        part = _signature_part(observation)
        self._shape_parts[path] = (observation, part)
        return part

    def _registered_form(self, path: str) -> str | None:
        from .local_only_sensor import registered_form

        return registered_form(self.hass, self.gateway.gateway_id, path)

    def _names_waiting(
        self, states: Iterable[LocalSourceState | None]
    ) -> frozenset[str] | None:
        """DEV-NAME: the roots of the paths whose names wait for a fact of
        ``discovery_partial._EVIDENCE`` the local access has not answered
        yet (read with a value or any problem, a passing one too: a 503, a
        429 or a timeout counts as an answer, so the name then is "Heat
        generator" and keeps its bound, as some gateways answer a missing
        path with a lasting 5xx, P80; while its search goes on, also one it
        has not asked yet); None once none can wait any more.
        The local reads come one by one: the search asks the readings of the
        heat sources before their types."""
        facts = _local_facts()
        answered: set[str] = set()
        recorded: set[str] = set()
        seen = searching = False
        for state in states:
            views = getattr(state, "resources", None)
            if state is None or (
                views is not None
                and not views
                and not getattr(state, "current_observations", ())
            ):
                # A state without reads (the condition of the access alone, as
                # at a new start before the first read) tells nothing of the
                # search: it neither answers a fact nor ends the wait (P3: a
                # new start adds no row the running entry held back).
                continue
            seen = True
            # As local_selection reads a state: one of another form reports
            # no search and is looked through as a whole.
            searching = searching or not getattr(state, "discovery_exhausted", True)
            for view in views or ():
                if (path := view.request.path) in facts:
                    recorded.add(path)
                    if view.observation is not None or view.problem is not None:
                        answered.add(path)
        if answered >= facts or (seen and not searching and recorded <= answered):
            return None
        # While the search goes on, a fact it has not asked yet is open too.
        return names_waiting((facts if searching or not seen else recorded) - answered)

    def _grow(self, observations: Iterable[LocalObservation]) -> bool:
        view = build_local_plant_view(
            observations,
            templates=self._templates,
            cloud_paths=self._cloud_paths | self.resources.keys(),
            # A registered or already offered local-only sensor keeps its ID.
            local_only_paths=self._local_only_paths | self._sensors.keys(),
            registered=self._registered_form,
        )
        held = self._held_for_names(
            path
            for path in (*view.resources, *(item.path for item in view.local_sensors))
            if path not in self.resources and path not in self._sensors
        )
        added = False
        for path, resource in view.resources.items():
            if path not in self.resources and path not in self._sensors:
                if path in held:
                    continue  # DEV-NAME: named once the facts of its name are known
                self.resources[path] = resource
                added = True
        for sensor in view.local_sensors:
            if sensor.path not in self._sensors and sensor.path not in self.resources:
                if sensor.path in held:
                    continue
                self._sensors[sensor.path] = sensor.definition
                added = True
        if added:
            self._counter_paths = self._find_counters()
        return added

    def _held_for_names(self, new: Iterable[str]) -> frozenset[str]:
        """DEV-NAME: the new paths whose names wait for a fact the local access
        has not answered yet (``_names_waiting``). A path with a registered
        entity keeps its object, its entity ID is fixed (P3): one of the local
        form (``local_plant_view.registered_paths``, also a local-only
        sensor) or of the cloud's under its usual name or legacy key
        (``managed_open_web_api.registered_paths``)."""
        waiting = self._waiting
        if not waiting:
            return frozenset()
        candidates = {path for path in new if waits_for_names(path, waiting)}
        if not candidates:
            return frozenset()
        from .managed_open_web_api import registered_paths as registered_entities

        entry_id, gateway_id = self._config_entry.entry_id, self.gateway.gateway_id
        candidates -= registered_paths(self.hass, entry_id, gateway_id)
        candidates.difference_update(
            registered_entities(self.hass, entry_id, gateway_id, candidates)
        )
        return frozenset(candidates)

    def _find_counters(self) -> frozenset[str]:
        from .local_selection import counter_path
        from .sensor import build_sensor_descriptions

        paths = {path for path in self.resources if counter_path(path)}
        paths.update(
            item.resource_path
            for item in build_sensor_descriptions(self.resources)
            if item.state_class in _COUNTER_CLASSES
        )
        return frozenset(paths)

    def _snapshots(
        self, current: Mapping[str, LocalObservation]
    ) -> dict[str, ResourceSnapshot]:
        now = dt_util.utcnow()
        previous = self.data or {}
        data: dict[str, ResourceSnapshot] = {}
        for path, shape in self.resources.items():
            observation = current.get(path)
            resource = (
                self._current_resource(observation, shape)
                if observation is not None
                else None
            )
            if observation is not None and resource is not None:
                data[path] = ResourceSnapshot(
                    resource,
                    True,
                    observation.observed_at,
                    source=SnapshotSource.LOCAL,
                    freshness=Freshness.FRESH,
                )
                continue
            # Kept, but unavailable: never a last value shown as current.
            last = previous.get(path)
            data[path] = ResourceSnapshot(
                last.resource if last is not None else shape,
                False,
                last.last_success if last is not None else now,
                source=SnapshotSource.LOCAL,
                freshness=Freshness.STALE,
                last_error_category=LOCAL_NOT_CURRENT_CATEGORY,
                ended=True,
            )
        return data

    @staticmethod
    def _current_resource(
        observation: LocalObservation, shape: Resource
    ) -> Resource | None:
        resource, _ = cloud_form(observation, cloud_path=True)
        if resource is None or not _fits(resource, shape):
            return None
        return from_template(resource, shape)

    # ------------------------------------------------------ publication

    @callback
    def _local_updated(self) -> None:
        selection = self.local_selection
        if selection is None or not (self.source.current() or self.local_retained):
            return
        changed = False
        try:
            changed = self.refresh_view()
        except Exception as error:
            # A broken reading must not stop the fault list or later readings.
            # Logged once with the error class; details at debug level.
            self._view_failure.failed(error)
        else:
            self._view_failure.succeeded()
        faults_changed = False
        try:
            faults_changed = self._local_faults_updated(selection)
        except Exception as error:
            self._fault_list_failure.failed(error)
        else:
            self._fault_list_failure.succeeded()
        if faults_changed:
            # A changed fault state shows at once and takes a waiting pass
            # along (as with the readings of a cloud view, P71).
            self._local_passes.changed(None)
        elif changed:
            # P76 (#150): the first change after a quiet spell at once, later
            # ones together, at most one pass per 5 s; nothing is lost, the
            # view itself is already up to date.
            self._local_passes.changed(_VIEW_CHANGED)

    @callback
    def _local_pass(self, paths: frozenset[str] | None) -> None:
        """The update pass of a changed view: every entity looks again (the
        view has no narrowing by path)."""
        if self.local_selection is None or not (
            self.source.current() or self.local_retained
        ):
            return  # ended while a combined pass waited
        self.async_update_listeners()

    def display_snapshot(self, path: str) -> ResourceSnapshot | None:
        if path in self._counter_paths:
            # Decided once per update; never shown before the rule decided.
            return self._counter_views.get(path)
        return (self.data or {}).get(path)

    def displayed_cloud_snapshot(self, path: str) -> ResourceSnapshot | None:
        return self.display_snapshot(path)

    def source_snapshot(self, path: str, source: str) -> ResourceSnapshot | None:
        if source == "cloud":
            return None  # there is no cloud reading (P18 per-source entities)
        return super().source_snapshot(path, source)

    def _refresh_counter_views(self) -> None:
        """Local counters under the counter rule: the cloud set the baseline.

        X75: a counter without any cloud entity or cloud description for this
        system (set up with the local access only) never gets a cloud count;
        its first local reading sets the baseline instead. Where the cloud
        showed the counter, its count stays the baseline.
        """
        guard = self.counter_guard
        if guard is None:
            return
        views: dict[str, ResourceSnapshot | None] = {}
        for path in self._counter_paths:
            snapshot = (self.data or {}).get(path)
            if snapshot is None:
                continue
            # The local access is the sole source: a reading lacking some
            # parts (for example the consumption parts) may continue.
            chosen = guard.decide(
                path,
                (("local", snapshot),),
                partial=True,
                local_baseline=path not in self._cloud_paths,
            )
            views[path] = (
                chosen
                if chosen is not None
                else replace(
                    snapshot,
                    available=False,
                    freshness=Freshness.STALE,
                    last_error_category=COUNTER_HELD_CATEGORY,
                )
            )
        self._counter_views = views

    @callback
    def _schedule_validity_refresh(self) -> None:
        """Local readings carry their own currency: no expiry timer."""

    async def _async_update_data(self) -> dict[str, ResourceSnapshot]:
        return dict(self.data or {})

    async def async_refresh(self) -> None:
        """Nothing to request: local readings arrive by themselves."""

    async def async_request_refresh(self) -> None:
        """Nothing to request: local readings arrive by themselves."""

    async def async_stop_source(self, *, retain: bool = False) -> None:
        """``retain`` keeps the view on its local readings (no cloud to stop)."""
        if not retain:
            self._end_view()
            await super().async_stop_source()
            return
        self.local_retained = True
        await self.async_shutdown()
        if not self.local_retained:
            return  # released while stopping; the release closed everything
        self.refresh_view()
        self.async_update_listeners()

    async def async_release_retention(self) -> None:
        if self.local_retained:
            self._end_view()
        await super().async_release_retention()

    async def async_hand_over_faults(self, owner: object | None = None) -> None:
        """The cloud starts again: it loads the fault baseline this view kept
        (review P49b). Local values stay until the cloud publishes."""
        await self.faults.async_hand_over(owner)

    async def async_resume_faults(self, owner: object | None = None) -> None:
        """The cloud did not take over: this view keeps the baseline again.

        Until then this view shows the handed-over faults unchanged and only
        the starting cloud processes the local list, so a change in that
        short window is announced once (A1).
        """
        await self.faults.async_resume(owner)

    def _end_view(self) -> None:
        """The view ends: nothing it showed stays available."""
        self.data = {
            path: replace(
                item,
                available=False,
                freshness=Freshness.STALE,
                last_error_category=LOCAL_NOT_CURRENT_CATEGORY,
                ended=True,
            )
            for path, item in (self.data or {}).items()
        }
        self._current = {}
        self._value_marker = None
        self._counter_views = dict.fromkeys(self._counter_paths)
        if self.counter_guard is not None:
            self.counter_guard.forget_shown()
        self.last_update_success = False
