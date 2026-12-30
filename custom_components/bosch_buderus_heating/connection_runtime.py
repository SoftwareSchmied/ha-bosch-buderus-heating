"""Independent connection sessions and per-target source lifecycles."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Coroutine,
    Iterable,
    Mapping,
)
from contextlib import suppress
from dataclasses import dataclass, field, replace
from enum import IntEnum, StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .access_types import (
    access_type,
    adapter_type,
    is_heating_cloud,
    reauthenticates,
)
from .configuration import (
    CLOUD_KIND,
    LOCAL_KIND,
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
    StoredBinding,
    StoredConnection,
)
from .configuration_changes import ConfigurationRuns, RequestGeneration
from .configuration_management import ConfigurationManagement, section
from .const import DOMAIN
from .gateway_identity import GatewayNamespace, IdentityContext
from .local_state import LocalCondition, LocalSourceState
from .log_helpers import log_failure
from .plant_access import (
    BINDING_STATES,
    NO_ACCESS,
    NO_HEALTH,
    SHOWN_ALONE,
    BindingState,
    PlantAccess,
    PlantHealth,
    plant_access,
    plant_gateway,
    resting_bindings,
)
from .pointt import AuthenticationError, RateLimited
from .pointt.retry_after import (
    DEFAULT_CLOUD_PAUSE_SECONDS,
    MAX_CLOUD_PAUSE_SECONDS,
    MIN_CLOUD_PAUSE_SECONDS,
)
from .repair_scope import repair_data, repair_id
from .source_restarts import StartHistory, StartReason
from .target_views import (
    LOCAL_READINGS_CHANGED,
    cloud_moves,
    local_changes,
    removed_handovers,
)
from .unknown_access import sync_unknown_access_issues

if TYPE_CHECKING:
    from .capabilities import ViewFlags
    from .connection_inventory import RetainedEntity

_LOGGER = logging.getLogger(__name__)
CLOSE_TIMEOUT = 5.0
# R1 (P49b): the releasing key of a target view, and the pause before a failed
# target view is built again. NUL cannot occur in a target identifier.
_TARGET_KEY = "\0target:"
TARGET_RETRY_SECONDS = 300.0
# B04: failed attempts in a row of the same source or connection wait longer
# each time, from one minute up to 30 minutes; a successful start resets it.
RETRY_BASE_SECONDS = 60.0
RETRY_MAX_SECONDS = 1800.0
# B08: wording of the log lines, without identifiers.
_SOURCE_KINDS = {"pointt": "cloud", "bacon": "additional devices", LOCAL_KIND: "local"}
_CONNECTION_KINDS = {CLOUD_KIND: "cloud", LOCAL_KIND: "local"}

# B-076: the fixable note of an access whose new sign-in waits while another
# access of the entry signs in again first (only with accesses of two kinds).
REAUTH_WAITING_PREFIX: Final = "reauth_waiting_"
REAUTH_WAITING_KEY: Final = "reauth_waiting"


def _arbitration(
    accesses: Mapping[str, PlantAccess],
) -> dict[str, tuple[str | None, str | None, str]]:
    """What decides which sources run and what a plant shows: the active
    cloud, the local binding and the view mode of each plant (R9: only a
    change of these counts the epoch up)."""
    return {
        target_id: (access.active_cloud, access.local, access.view_mode)
        for target_id, access in accesses.items()
    }


def _source_subject(adapter: str) -> str:
    return _SOURCE_KINDS.get(adapter, "unsupported") + " source"


def shown_per_plant(adapter: str) -> bool:
    """Plan 3.14: whether the entities of bindings with this adapter show
    what their plant shows (``display_for``). A local access's own entities
    stay with their binding; an adapter this version does not know counts
    as a cloud (it runs like today)."""
    known = adapter_type(adapter)
    access = None if known is None else access_type(known[0])
    return access is None or access.role_in_plant != "local"


def _shows(data: object, path: str) -> bool:
    """Whether a view has a value of ``path`` (its data maps paths)."""
    values = getattr(data, "data", None)
    return isinstance(values, Mapping) and path in values


class RuntimeChange(StrEnum):
    """C68: what a runtime notification carries.

    ``LOCAL_VALUES``: only new readings of a running local source; its phase,
    its condition and whether it is published stay the same. ``STATE``:
    anything else (phases, configuration, published or kept sources and
    views). Listeners that follow only phases or the configuration skip
    ``LOCAL_VALUES``.
    """

    LOCAL_VALUES = "local_values"
    STATE = "state"


class RepeatedFailure:
    """C61: the first failure of a series as one line with the error class
    only; its traceback and all repetitions at debug level.

    Never the error message: it may contain a value or a path. A series is
    kept per ``key`` (for example per source); ``succeeded`` ends it, so a
    later failure is logged again.
    """

    def __init__(
        self, logger: logging.Logger, message: str, *, level: int = logging.WARNING
    ) -> None:
        self._logger, self._message, self._level = logger, message, level
        self._failing: dict[str, set[str]] = {}

    def failed(self, error: BaseException, key: str = "") -> None:
        name = type(error).__name__
        logged = self._failing.setdefault(key, set())
        if name in logged:
            self._logger.debug("%s again (%s)", self._message, name, exc_info=error)
            return
        logged.add(name)
        self._logger.log(
            self._level,
            "%s (%s); further failures are logged at debug level",
            self._message,
            name,
        )
        self._logger.debug("Details: %s", self._message, exc_info=error)

    def succeeded(self, key: str = "") -> None:
        if self._failing:
            self._failing.pop(key, None)


class SourceMode(StrEnum):
    """How the source of a binding runs (Plan 3.4 start rule).

    ``NORMAL``: it reads and publishes to its plant. ``PROBE``: the mode
    of a binding the backup access displaced (RESERVE.md 6.1): it publishes
    nothing to the plant and sends only the return probes. Today every
    running binding runs ``NORMAL``.
    """

    NORMAL = "normal"
    PROBE = "probe"


class DisplayRank(IntEnum):
    """Plan 3.14: what the entities of a plant show, in this order."""

    # The data the plant's active cloud binding published (or another
    # running cloud binding of the plant).
    CLOUD = 1
    # A view kept for a cloud binding of the plant: the binding's own view
    # kept for local readings, or the previous binding's view handed to it
    # until it publishes.
    RETAINED = 2
    # The plant's view from its local readings alone (no cloud).
    LOCAL = 3


@dataclass(frozen=True, slots=True)
class TargetDisplay:
    """What a plant shows now: the view, its rank and its binding (None for
    the plant's local view)."""

    rank: DisplayRank
    data: object
    binding_id: str | None


class ConnectionPhase(StrEnum):
    CONNECTING = "connecting"
    READY = "ready"
    UNAVAILABLE = "unavailable"
    AUTH_REQUIRED = "auth_required"
    DISABLED = "disabled"
    UNSUPPORTED = "unsupported"
    IDLE = "idle"
    STOPPED = "stopped"


class CachedConfiguration(ConfigurationManagement):
    """Parse the entry's configuration once per stored version.

    Home Assistant replaces ``data`` and ``options`` with new objects on every
    entry update, so the parsed snapshot is kept while both objects (and the
    stored revision and versions) are the same ones. ``invalidate`` drops it
    explicitly on every update notice.
    """

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
        super().__init__(hass, entry)
        self._cached: tuple[object, object, object, ConfigurationSnapshot] | None = None

    def invalidate(self) -> None:
        self._cached = None

    def current(self) -> ConfigurationSnapshot:
        entry = self.entry
        data, options = entry.data, entry.options
        key = (
            entry.version,
            entry.minor_version,
            data.get("revision") if isinstance(data, Mapping) else None,
        )
        cached = self._cached
        if (
            cached is not None
            and cached[0] is data
            and cached[1] is options
            and cached[2] == key
            and self.hass.config_entries.async_get_entry(entry.entry_id) is entry
        ):
            return cached[3]
        snapshot = super().current()
        # Only read-only mappings: a plain dict could change in place.
        self._cached = (
            (data, options, key, snapshot)
            if isinstance(data, MappingProxyType)
            and isinstance(options, MappingProxyType)
            else None
        )
        return snapshot


class SourceFailure(Exception):
    """Transport adapters report a fixed category, never a private error body."""

    def __init__(
        self,
        phase: ConnectionPhase = ConnectionPhase.UNAVAILABLE,
        *,
        retry_after: float = 60,
    ) -> None:
        if phase not in (
            ConnectionPhase.UNAVAILABLE,
            ConnectionPhase.AUTH_REQUIRED,
            ConnectionPhase.UNSUPPORTED,
        ):
            raise ValueError("Invalid source failure category")
        self.phase = phase
        self.retry_after = (
            min(MAX_CLOUD_PAUSE_SECONDS, max(MIN_CLOUD_PAUSE_SECONDS, retry_after))
            if math.isfinite(retry_after)
            else DEFAULT_CLOUD_PAUSE_SECONDS
        )
        super().__init__(phase.value)


# B08: failures an adapter reports or the runtime maps itself; any other
# exception is unexpected and logged once per series as a warning.
_EXPECTED_FAILURES = (SourceFailure, AuthenticationError, RateLimited)


@dataclass(slots=True)
class FailureSeries:
    """B04/B08: failed attempts of one source or connection.

    Only counts, the exception class and fixed codes: never a message, value
    or identifier.
    """

    total: int = 0
    consecutive: int = 0
    last_error: str | None = None
    last_stage: str | None = None
    last_phase: ConnectionPhase | None = None
    retry_seconds: float | None = None
    # The current attempt started (published or connected).
    started: bool = False
    # This series was logged as a warning; its end is logged as info.
    warned: bool = False

    def failed(self, error: Exception, failure: SourceFailure, stage: str) -> float:
        """Count a failure; return the pause before the next attempt."""
        self.total += 1
        self.consecutive += 1
        self.last_error = type(error).__name__
        self.last_stage = stage
        self.last_phase = failure.phase
        growing = RETRY_BASE_SECONDS * (1 << min(self.consecutive - 1, 10))
        delay = max(failure.retry_after, min(RETRY_MAX_SECONDS, growing))
        self.retry_seconds = (
            delay if failure.phase is ConnectionPhase.UNAVAILABLE else None
        )
        return delay

    def succeeded(self) -> int:
        """A successful start ends the series; returns its failures."""
        self.started = True
        ended, self.consecutive, self.retry_seconds = self.consecutive, 0, None
        return ended

    def diagnostics(self) -> dict[str, object]:
        return {
            "failures": self.total,
            "consecutive_failures": self.consecutive,
            "last_failure": self.last_error,
            "last_failure_stage": self.last_stage,
            "last_failure_phase": None
            if self.last_phase is None
            else self.last_phase.value,
            "retry_seconds": self.retry_seconds,
        }


class SourceDriver(Protocol):
    async def run(self, context: SourceContext) -> None:
        """Use the existing adapter cadence and check context before every publish."""

    async def close(self) -> None:
        """Close only this source's resources, without closing the shared session."""


class ConnectionDriver(Protocol):
    async def connect(self) -> None:
        """Open or authenticate this connection, independently of its peers."""

    def source(self, binding_id: str, binding: StoredBinding) -> SourceDriver:
        """Create an independently stoppable source sharing this connection."""

    async def close(self) -> None:
        """Close the connection's owned resources after its sources stop."""


type DriverFactory = Callable[[str, StoredConnection], ConnectionDriver]
type RuntimeListener = Callable[[], None]


class PlantViewBuilder(Protocol):
    """Plan 3.14: builds the view of a plant shown from its local readings
    alone, for every kind of access (the cloud factories build none)."""

    async def build(self, target_id: str, gateway_id: str) -> Any:
        """The plant's view, not kept yet; None when nothing can show it."""


@dataclass(frozen=True, slots=True)
class SourceContext:
    """Capture provenance before starting a request or a long-running source."""

    runtime: ConnectionRuntime = field(repr=False)
    generation: RequestGeneration = field(repr=False)
    # How the source runs (``SourceMode``); views built for a binding that
    # does not run use the default.
    mode: SourceMode = field(default=SourceMode.NORMAL, repr=False)

    @property
    def current(self) -> bool:
        return self.runtime.current_source(self)

    @property
    def configuration_current(self) -> bool:
        """Active provenance, independent of the local source's health."""
        return self.runtime.current_source_configuration(self)

    @callback
    def publish_local(self, state: LocalSourceState) -> bool:
        return self.runtime.publish_local(self, state)

    def identity_context(self, namespace: GatewayNamespace) -> IdentityContext:
        return IdentityContext(
            namespace,
            self.runtime.snapshot.owner_id,
            self.generation.connection_id,
            self.generation.connection_generation,
        )

    @callback
    def publish(self, data: object) -> bool:
        """Drop late data before notifying entities or updating their inventory."""
        return self.runtime.publish(self, data)


@dataclass(slots=True)
class _SourceRun:
    generation: RequestGeneration
    mode: SourceMode = SourceMode.NORMAL
    task: asyncio.Task[None] | None = None
    driver: SourceDriver | None = None


@dataclass(slots=True)
class _ConnectionRun:
    identifier: str
    generation: RequestGeneration
    record: StoredConnection
    task: asyncio.Task[None] | None = None
    driver: ConnectionDriver | None = None
    connected: bool = False
    sources: dict[str, _SourceRun] = field(default_factory=dict)


class ConnectionRuntime:
    """Keep the owner online while connections authenticate, retry or stop.

    Factories are explicit adapter contracts. Unknown kinds stay unsupported;
    configuration data cannot select arbitrary imports or invent a transport.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry[Any],
        factories: Mapping[str, DriverFactory],
        *,
        plant_views: PlantViewBuilder | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.hass = hass
        self.entry = entry
        # Plan 3.14: the builder of the views of plants shown alone; without
        # one no such view is built.
        self._plant_views = plant_views
        self.management = CachedConfiguration(hass, entry)
        self.snapshot = self.management.current()
        # The decoded options of ``snapshot``, read-only (``_options``).
        self._options_cache: tuple[ConfigurationSnapshot, JsonObject] | None = None
        # Plan 3.4: how each plant is reached, for the snapshot and the iCom
        # switch it was worked out for, with the bindings no plant starts.
        # The key is the snapshot, the iCom switch and the generation of the
        # runtime facts (``PlantHealth``, hook R9).
        self._plants: (
            tuple[
                ConfigurationSnapshot,
                tuple[bool, int],
                Mapping[str, PlantAccess],
                frozenset[str],
            ]
            | None
        ) = None
        self._arbiter_epoch = 0
        self._health: PlantHealth = NO_HEALTH
        self._health_generation = 0
        # Plan 4.2: bindings whose state is not "ok" (none today).
        self._binding_states: dict[str, BindingState] = {}
        # B-076: the access whose reauthentication was started last, the
        # accesses whose dialog ended without a new sign-in (oldest first) and
        # the notes of the waiting accesses.
        self._reauth_offered: str | None = None
        self._reauth_preferred: str | None = None
        self._reauth_declined: dict[str, None] = {}
        self._waiting_issues: set[str] = set()
        self._generations = ConfigurationRuns(self.snapshot)
        self._factories = dict(factories)
        self._sleep = sleep
        self._runs: dict[str, _ConnectionRun] = {}
        self._connection_phases: dict[str, ConnectionPhase] = {}
        self._source_phases: dict[str, ConnectionPhase] = {}
        self._data: dict[str, object] = {}
        # P40: data of a stopped cloud source that local readings keep showing
        # (sign-in required, cloud switched off, restarting), with its context.
        self._retained: dict[str, tuple[object, SourceContext]] = {}
        # Views of removed cloud bindings on their way to the plant's new
        # binding while one synchronize runs (Plan 3.14, OA-7).
        self._handing: frozenset[str] = frozenset()
        # P49: bindings whose dormant view is being built.
        self._dormant: set[str] = set()
        # P49b: releases of retained views still finishing (fault baseline),
        # so the next view of the binding never reads an older baseline.
        self._releasing: dict[str, asyncio.Task[None]] = {}
        # R1 (P49b): source tasks of removed bindings that still save their
        # fault baseline while they stop.
        self._stopping: dict[str, asyncio.Task[None]] = {}
        # R1: per-target local plant views of systems whose cloud access was
        # removed, the builds in progress, their generations and the removed
        # bindings each build waits for.
        self._target_views: dict[str, Any] = {}
        self._target_building: set[str] = set()
        self._target_generations: dict[str, int] = {}
        self._target_waits: dict[str, set[str]] = {}
        self._target_retry: asyncio.Task[None] | None = None
        self._local_states: dict[str, LocalSourceState] = {}
        # C68: each listener with whether it wants local readings alone.
        self._listeners: list[tuple[RuntimeListener, bool]] = []
        # C61: listeners whose last call failed, with the error classes
        # already logged.
        self._failing_listeners: dict[RuntimeListener, set[str]] = {}
        # C64: bindings whose view without a cloud failed to build (warned
        # once), and the pending retries of these builds.
        self._dormant_warned: set[str] = set()
        self._dormant_retries: dict[str, asyncio.Task[None]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        # Dormant and target view builds, cancelled when the runtime closes.
        self._builds: set[asyncio.Task[None]] = set()
        self._connection_locks: dict[str, asyncio.Lock] = {}
        self._source_locks: dict[str, asyncio.Lock] = {}
        self._contexts: dict[str, SourceContext] = {}
        # B04/B08: failed attempts per binding and per connection.
        self._source_failures: dict[str, FailureSeries] = {}
        self._connection_failures: dict[str, FailureSeries] = {}
        # Why each access and source started, recent starts with their time.
        self._connection_starts = StartHistory()
        self._source_starts = StartHistory()
        # X119: the repair notes of local accesses of an unknown kind.
        self._unknown_access_issues: set[str] = set()
        self._closed = False
        self._started = False
        self._unsubscribe: list[Callable[[], None]] = []

    @callback
    def start(self) -> None:
        """Attach the HA listener before starting any independent network task."""
        if self._closed or self._started:
            raise RuntimeError("Runtime cannot be started twice")
        snapshot = self.management.current()
        self._started = True
        self._unsubscribe.append(self.management.subscribe(self.synchronize))

        async def updated(hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
            self.management.invalidate()
            if not self._closed:
                try:
                    self.synchronize(self.management.current())
                except ConfigurationError:
                    self._reject_configuration()

        self._unsubscribe.append(self.entry.add_update_listener(updated))
        self.synchronize(snapshot)

    @callback
    def subscribe(
        self, listener: RuntimeListener, *, local_values: bool = True
    ) -> Callable[[], None]:
        """Call ``listener`` on every notification; with ``local_values``
        false not on those that carry only new local readings (C68)."""
        item = (listener, local_values)
        self._listeners.append(item)

        def unsubscribe() -> None:
            self._listeners.remove(item)
            self._failing_listeners.pop(listener, None)

        return unsubscribe

    def _notify(self, change: RuntimeChange = RuntimeChange.STATE) -> None:
        values_only = change is RuntimeChange.LOCAL_VALUES
        if not values_only and (
            self._waiting_issues or self._reauth_declined or self._reauth_preferred
        ):
            self._end_waiting()
        for listener, local_values in tuple(self._listeners):
            if values_only and not local_values:
                continue
            try:
                listener()
            except Exception as error:
                self._listener_failed(listener, error)
            else:
                if self._failing_listeners:
                    self._failing_listeners.pop(listener, None)

    def _listener_failed(self, listener: RuntimeListener, error: Exception) -> None:
        """C61: once per listener and error class an error naming both; the
        traceback and repetitions at debug level. A success ends it."""
        name = type(error).__name__
        where = getattr(listener, "__qualname__", type(listener).__qualname__)
        logged = self._failing_listeners.setdefault(listener, set())
        if name in logged:
            _LOGGER.debug(
                "A connection state listener failed again (%s in %s)",
                name,
                where,
                exc_info=error,
            )
            return
        logged.add(name)
        _LOGGER.error(
            "A connection state listener failed (%s in %s); further failures of "
            "it are logged at debug level",
            name,
            where,
        )
        _LOGGER.debug("Details of the listener failure", exc_info=error)

    def _task(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task: asyncio.Task[None] = self.hass.async_create_background_task(
            work, "home_comfort_connection", eager_start=False
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _options(self) -> JsonObject:
        """The current snapshot's options, decoded once; never modify them."""
        snapshot, cached = self.snapshot, self._options_cache
        if cached is None or cached[0] is not snapshot:
            cached = self._options_cache = (snapshot, snapshot.to_options())
        return cached[1]

    def _build(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = self._task(work)
        self._builds.add(task)
        task.add_done_callback(self._builds.discard)
        return task

    def _bindings(
        self, connection_id: str
    ) -> dict[str, tuple[StoredBinding, SourceMode]]:
        """The bindings of an access that run, each with how its source runs
        (Plan 3.4, start rule: switched on and not resting; a resting binding
        sends no request). Every one runs ``NORMAL`` today; a binding the
        backup access displaced will run as ``PROBE`` (RESERVE.md 6.1)."""
        options = section(self._options(), "bindings")
        self.plant_accesses()
        assert self._plants is not None
        resting = self._plants[3]
        return {
            key: (binding, SourceMode.NORMAL)
            for key, binding in self.snapshot.bindings.items()
            if binding.connection_id == connection_id
            and options[key]["enabled"]
            and key not in resting
        }

    def _cloud_bindings(self, target_id: str) -> list[tuple[str, StoredBinding, bool]]:
        """The cloud bindings of a plant that do not rest, in stored order,
        each with whether it is the cloud of a heating plant. A binding of an
        adapter this version does not know counts as a cloud (it runs like
        today); local bindings never do."""
        resting = resting_bindings(self.plant_accesses())
        found: list[tuple[str, StoredBinding, bool]] = []
        for key, binding in self.snapshot.bindings.items():
            if binding.target_id != target_id or key in resting:
                continue
            adapter = binding.adapter
            if shown_per_plant(adapter):
                found.append((key, binding, is_heating_cloud(adapter)))
        return found

    def display_for(
        self,
        target_id: str,
        path: str | None = None,
        *,
        skip: Collection[DisplayRank] = (),
    ) -> TargetDisplay | None:
        """Plan 3.14: what the entities of a plant show now, or None.

        In this order: the data the plant's active cloud binding published
        (then another running cloud binding of the plant); a view kept for a
        cloud binding of the plant (its own view kept for local readings, or
        the previous binding's view handed to the plant until the new one
        publishes); the plant's view from its local readings alone. With
        ``path``, only a view that has the path counts (each path may come
        from another rank); ``skip`` leaves ranks out (none by default).
        """
        for display in self._displays(target_id, skip):
            if path is None or _shows(display.data, path):
                return display
        return None

    def unavailable_entities(
        self, items: Iterable[RetainedEntity]
    ) -> dict[tuple[str, str], tuple[str, str]]:
        """Plan 3.14: the recorded entities that show nothing now (platform,
        unique ID), each with what decides it: its plant (``display_for``),
        or the binding of a local access's own entity (it has no data, no
        kept view and its plant is not shown alone, as before)."""
        shown = self.target_views()
        plants: dict[str, bool] = {}
        gone: dict[tuple[str, str], tuple[str, str]] = {}
        for item in items:
            target_id = item.target_id
            if shown_per_plant(item.adapter):
                if target_id not in plants:
                    plants[target_id] = self.display_for(target_id) is None
                if plants[target_id]:
                    gone[item.platform, item.unique_id] = ("target", target_id)
            elif (
                target_id not in shown
                and self.source_phase(item.binding_id) is not ConnectionPhase.READY
                and self.display_data(item.binding_id) is None
            ):
                gone[item.platform, item.unique_id] = ("binding", item.binding_id)
        return gone

    def _displays(
        self, target_id: str, skip: Collection[DisplayRank]
    ) -> list[TargetDisplay]:
        active = self.plant_access(target_id).active_cloud
        keys = sorted(
            (key for key, _, _ in self._cloud_bindings(target_id)),
            key=lambda key: key != active,
        )
        found: list[TargetDisplay] = []
        if DisplayRank.CLOUD not in skip:
            for key in keys:
                if (data := self.source_data(key)) is not None:
                    found.append(TargetDisplay(DisplayRank.CLOUD, data, key))
        if DisplayRank.RETAINED not in skip:
            for key in keys:
                if self.source_data(key) is None and (
                    (data := self.display_data(key)) is not None
                ):
                    found.append(TargetDisplay(DisplayRank.RETAINED, data, key))
        view = self._target_views.get(target_id)
        if DisplayRank.LOCAL not in skip and view is not None:
            found.append(TargetDisplay(DisplayRank.LOCAL, view, None))
        return found

    def plant_accesses(self) -> Mapping[str, PlantAccess]:
        """Plan 3.4: how each plant is reached now (``plant_access``).

        Worked out in the generation fence (``synchronize``), again only when
        the snapshot, the switch of the iCom view or the runtime facts
        (``reevaluate``) changed since. An answer with another active cloud,
        local binding or view mode of a plant counts ``arbiter_epoch`` up.
        """
        from . import icom_source

        key = (icom_source.LOCAL_PLANT_TREE, self._health_generation)
        cached = self._plants
        if cached is None or cached[0] is not self.snapshot or cached[1] != key:
            accesses = plant_access(
                self.snapshot, self._options(), icom_tree=key[0], health=self._health
            )
            if cached is None or _arbitration(cached[2]) != _arbitration(accesses):
                self._arbiter_epoch += 1
            cached = (self.snapshot, key, accesses, resting_bindings(accesses))
            self._plants = cached
        return cached[2]

    @callback
    def reevaluate(self, target_id: str, health: PlantHealth | None = None) -> bool:
        """RESERVE.md 6.1 (hook R9): work the plants out again after a runtime
        fact changed, without a new snapshot and without saving anything.

        ``health``: the new runtime facts (None: the same ones). The epoch
        counts up only for a changed active cloud, local binding or view mode;
        then only the runs of the bindings of the changed plants follow, the
        views are handed over and listeners hear of it. Returns whether
        anything followed. No caller today: the backup access calls it for
        ``target_id`` when a fact of that plant changed.
        """
        if self._closed:
            return False
        if health is not None and health != self._health:
            self._health = health
            self._health_generation += 1
        before = self._plants[2] if self._plants is not None else None
        epoch = self._arbiter_epoch
        after = self.plant_accesses()
        if before is None or self._arbiter_epoch == epoch:
            return False
        old, new = _arbitration(before), _arbitration(after)
        changed = {
            key for key in old.keys() | new.keys() if old.get(key) != new.get(key)
        }
        changed.add(target_id)
        affected = {
            binding.connection_id
            for binding in self.snapshot.bindings.values()
            if binding.target_id in changed
        }
        for key in affected:
            run = self._runs.get(key)
            if run is not None and run.connected:
                self._synchronize_sources(run)
        self._hand_over_views(before)
        self._synchronize_target_views()
        self._notify()
        return True

    def plant_access(self, target_id: str) -> PlantAccess:
        """How one plant is reached now; an unknown target by nothing."""
        return self.plant_accesses().get(target_id, NO_ACCESS)

    @property
    def arbiter_epoch(self) -> int:
        """The epoch of the plant accesses worked out last (in the generation
        fence, or on demand after the switch of the iCom view changed); it
        counts each changed answer. It starts anew with every runtime, so it
        is comparable only within one instance."""
        return self._arbiter_epoch

    @callback
    def synchronize(self, snapshot: ConfigurationSnapshot) -> None:
        if self._closed:
            return
        changes = self._generations.update(snapshot)
        for key, binding in self.snapshot.bindings.items():
            if key not in snapshot.bindings:
                # R1: a view of the target waits until these have stopped.
                self._target_waits.setdefault(binding.target_id, set()).add(key)
        for key in changes.bindings:
            self._source_starts.note(key, StartReason.CONFIGURATION)
        before = self._plants[2] if self._plants is not None else None
        self.snapshot = snapshot
        # Worked out early, so that the epoch stands before anything starts or
        # stops; later reads of the same snapshot use the cache.
        self.plant_accesses()
        # Plan 3.14, 4.5 step 8: the view of a cloud binding the change
        # removes goes to the plant before the binding is released.
        handed = (
            frozenset()
            if before is None
            else removed_handovers(
                cloud_moves(before, self.plant_accesses()), snapshot.bindings
            )
        )
        for key in handed:
            # INV-28 (AK-07): the view of the old cloud keeps its values and
            # its entities until the new cloud of the plant publishes (K-4).
            hand_over = getattr(self._data.get(key), "hand_over", None)
            if callable(hand_over):
                hand_over()
            self._retain(key, self._contexts.get(key))
        self._handing = handed
        for key in changes.connections:
            self._stop_connection(key, retain=True)
        for key in changes.bindings:
            if key not in handed:
                self._release(key)
            self._data.pop(key, None)
            self._local_states.pop(key, None)
            self._source_phases.pop(key, None)
        for key in tuple(self._retained):
            if key not in snapshot.bindings and key not in handed:
                self._release(key)
        for key in tuple(self._connection_phases):
            if key not in snapshot.connections:
                self._connection_phases.pop(key)
        for failures, current in (
            (self._source_failures, snapshot.bindings),
            (self._connection_failures, snapshot.connections),
        ):
            for key in tuple(failures):
                if key not in current:
                    del failures[key]
        self._source_starts.keep(snapshot.bindings)
        self._connection_starts.keep(snapshot.connections)
        for key in tuple(self._binding_states):
            if key not in snapshot.bindings:
                del self._binding_states[key]
        options = section(snapshot.to_options(), "connections")
        for key, connection in snapshot.connections.items():
            enabled = options[key]["enabled"]
            # An access becomes idle only without a binding that runs in any
            # mode (RESERVE.md 6.1: one whose bindings are all displaced keeps
            # its phase, also "sign-in required").
            if not enabled or not self._bindings(key):
                # A switched-off access keeps local-backed data; a deselected
                # system does not.
                self._stop_connection(key, retain=not enabled)
                self._connection_phases[key] = (
                    ConnectionPhase.DISABLED if not enabled else ConnectionPhase.IDLE
                )
                if not enabled:
                    self._hold_without_cloud(key)
                    self._start_dormant(key, connection)
                continue
            if (
                connection.kind not in self._factories
                # X119: a local access of a later version is kept, never run.
                or connection.unknown_access is not None
            ):
                self._connection_phases[key] = ConnectionPhase.UNSUPPORTED
                continue
            run = self._runs.get(key)
            if run is None:
                run = _ConnectionRun(key, self._generations.capture(key), connection)
                self._runs[key] = run
                self._connection_phases[key] = ConnectionPhase.CONNECTING
                run.task = self._task(self._connect(run))
            elif run.connected:
                self._synchronize_sources(run)
        self._unknown_access_issues = sync_unknown_access_issues(
            self.hass, self.entry, snapshot, self._unknown_access_issues
        )
        if before is not None:
            self._hand_over_views(before)
        self._handing = frozenset()
        for key in handed:
            if key in self._retained:
                self._release(key)  # nothing to hand: the new one publishes
        if before is not None:
            # O <-> OL: the cloud of the plant reads its plan anew (Plan 3.9).
            for key in local_changes(before, self.plant_accesses()):
                self._rebuild_read_plan(key)
        self._synchronize_target_views()
        self._notify()

    def _hand_over_views(self, before: Mapping[str, PlantAccess]) -> None:
        """Plan 3.14: the active cloud of a plant changed from one binding to
        another: the view kept for the previous binding goes to the new one
        at once and shows until that publishes (like the view of a plant
        shown alone when its cloud access is added again, R1). The plant is
        the owner of the view, not the binding. Nothing is stored."""
        for target_id, access in self.plant_accesses().items():
            old = before.get(target_id, NO_ACCESS).active_cloud
            new = access.active_cloud
            if old is None or new is None or old == new:
                continue
            item = self._retained.get(old)
            if (
                item is None
                or new in self._retained
                # The new binding already publishes (it ran before, e.g. after
                # a later re-evaluation of the plant, R9): nothing to hand.
                or self.source_data(new) is not None
            ):
                continue
            check = getattr(item[0], "retain_for_local", None)
            if check is None or not check():
                continue
            binding = self.snapshot.bindings[new]
            del self._retained[old]
            self._retained[new] = (
                item[0],
                SourceContext(self, self._generations.peek(binding.connection_id, new)),
            )

    # ----------------------------------- R1: systems without a cloud access

    def target_view_gateways(self) -> dict[str, str]:
        """Targets shown from their local readings without a cloud, with
        their gateway (view modes ``local_plant`` and ``icom_tree``).

        R1 (P49b): with the explicit mark set when the cloud access was
        removed, no cloud binding of the target and an enabled local access.
        X152: also an iCom system whose cloud access is switched off while its
        local access is on; it is read in full like a system whose cloud
        access was removed.
        """
        targets = self.snapshot.targets
        result: dict[str, str] = {}
        for target_id, access in self.plant_accesses().items():
            if access.view_mode not in SHOWN_ALONE:
                continue
            target = targets[target_id]
            gateway = plant_gateway(target.kind, target.to_data())
            if gateway is not None:
                result[target_id] = gateway
        return result

    # ---------- X152: an iCom system with its cloud access switched off

    def cloud_state(self, target_id: str) -> str | None:
        """X152: "on", "off" (switched off) or None (see ``PlantAccess``)."""
        return self.plant_access(target_id).cloud_state

    def _icom_tree(self, target_id: str) -> bool:
        """Whether the target can be read in full through an enabled iCom
        access (P16b.1)."""
        from .icom_plant import icom_plant_target

        return (
            icom_plant_target(self, target_id)
            and self.plant_access(target_id).local is not None
        )

    def switched_off_tree(self, target_id: str) -> bool:
        """X152: an iCom system whose cloud access is switched off and whose
        local access is on is read in full through it, like one whose cloud
        access was removed: the same entities, controls and fault list, only
        the sign-in stays. Never a K30/K40 system (their view is unchanged)."""
        access = self.plant_access(target_id)
        return access.cloud_state == "off" and access.view_mode == "icom_tree"

    def tree_handover_allowed(self, target_id: str) -> bool:
        """X152: the cloud access of such a system was switched on again: its
        view keeps reading the gateway until the cloud publishes."""
        return self.cloud_state(target_id) == "on" and self._icom_tree(target_id)

    def tree_handover(self, target_id: str) -> object | None:
        """X152: the view of the target kept for its cloud switched on again
        (until that publishes), if any."""
        for binding_id, (data, _) in self._retained.items():
            binding = self.snapshot.bindings.get(binding_id)
            if (
                binding is not None
                and binding.target_id == target_id
                and getattr(data, "reads_gateway_tree", False) is True
            ):
                return data
        return None

    def local_tree_target(self, target_id: str) -> bool:
        """X152: whether the iCom access of a target with a cloud binding
        reads for the system's view: the cloud access is switched off, or the
        view is handed to the cloud switched on again (``IcomSource``)."""
        return (
            self.switched_off_tree(target_id)
            or self.tree_handover(target_id) is not None
        )

    def _hand_to_tree(self, target_id: str) -> None:
        """X152: the view of a switched-off cloud binding ends before the
        target's full view starts; the build waits until it saved its fault
        baseline (like the bindings of a removed cloud access, R1)."""
        # A resting binding never started: nothing to wait for.
        for key, _, heating in self._cloud_bindings(target_id):
            if not heating:
                continue
            self._target_waits.setdefault(target_id, set()).add(key)
            retained = self._retained.get(key)
            if retained is not None and (
                getattr(retained[0], "reads_gateway_tree", False) is not True
            ):
                self._release(key)

    def _settle_tree_handovers(self, eligible: Mapping[str, str]) -> None:
        """X152: a view handed to the cloud switched on again goes back to
        its target when the cloud is switched off again before it published;
        one no longer wanted (the local access off) ends."""
        for binding_id, (data, _) in tuple(self._retained.items()):
            if getattr(data, "reads_gateway_tree", False) is not True:
                continue
            binding = self.snapshot.bindings.get(binding_id)
            target_id = binding.target_id if binding is not None else None
            if (
                target_id is not None
                and target_id in eligible
                and target_id not in self._target_views
                and target_id not in self._target_building
            ):
                del self._retained[binding_id]
                self._target_views[target_id] = data
                continue
            check = getattr(data, "retain_for_local", None)
            if check is None or not check():
                self._release(binding_id)

    def target_views(self) -> dict[str, object]:
        return dict(self._target_views)

    def _synchronize_target_views(self) -> None:
        eligible = self.target_view_gateways()
        self._settle_tree_handovers(eligible)
        for target_id, view in tuple(self._target_views.items()):
            if (
                getattr(view, "for_switched_off_cloud", False) is True
                and self.cloud_state(target_id) is None
            ):
                # P85 (P74 4A): the switched-off cloud access was removed; one
                # added again later starts anew, like after any removal (X152:
                # only a cloud access switched on again takes the view over).
                flagged = cast("ViewFlags", view)
                flagged.view_capabilities = replace(
                    flagged.view_capabilities, switched_off_cloud=False
                )
            outdated = getattr(view, "outdated", None)
            if target_id not in eligible:
                self._end_target_view(target_id)
            elif callable(outdated) and outdated():
                # P16b.2: built for another choice of the owner: built anew.
                self._end_target_view(target_id, move=False)
        for target_id in tuple(self._target_building):
            if target_id not in eligible:
                self._next_target_generation(target_id)  # the build is dropped
        for target_id, gateway_id in eligible.items():
            if target_id not in self._target_views:
                self._hand_to_tree(target_id)
                self._start_target_view(target_id, gateway_id)

    def _next_target_generation(self, target_id: str) -> int:
        generation = self._target_generations.get(target_id, 0) + 1
        self._target_generations[target_id] = generation
        return generation

    def _start_target_view(self, target_id: str, gateway_id: str) -> None:
        if self._closed or target_id in self._target_building:
            return
        views = self._plant_views
        if views is None:
            return
        self._target_building.add(target_id)
        generation = self._next_target_generation(target_id)
        self._build(
            self._build_target_view(views.build, target_id, gateway_id, generation)
        )

    def _target_current(self, target_id: str, generation: int) -> bool:
        return (
            not self._closed
            and self._target_generations.get(target_id) == generation
            and target_id not in self._target_views
            and target_id in self.target_view_gateways()
        )

    async def _build_target_view(
        self,
        build: Callable[..., Awaitable[Any]],
        target_id: str,
        gateway_id: str,
        generation: int,
    ) -> None:
        view: Any = None
        try:
            keys = self._target_waits.pop(target_id, set())
            waits = [
                task
                for task in (
                    *(self._releasing.get(key) for key in keys),
                    *(self._stopping.get(key) for key in keys),
                    # An earlier view of the target (local access off, on).
                    self._releasing.get(_TARGET_KEY + target_id),
                )
                if task is not None and not task.done()
            ]
            if waits:
                # The removed views save their fault baseline first.
                await asyncio.wait(waits, timeout=2 * CLOSE_TIMEOUT)
            if not self._target_current(target_id, generation):
                return
            view = await build(target_id, gateway_id)
            if view is None:
                return
            if self._target_current(target_id, generation):
                # Kept on its local readings before it is offered.
                await view.async_stop_source(retain=True)
            if not self._target_current(target_id, generation):
                # Changed while building: this view never writes anything.
                view.faults.discard()
                if view.local_retained:
                    await view.async_release_retention()
                else:
                    await view.async_stop_source()
                return
            self._target_views[target_id] = view
            self._notify()
        except asyncio.CancelledError:
            if view is not None and self._target_views.get(target_id) is not view:
                # Cancelled while building (unload): never writes or listens.
                view.faults.discard()
                with suppress(Exception):
                    async with asyncio.timeout(CLOSE_TIMEOUT):
                        if view.local_retained:
                            await view.async_release_retention()
                        else:
                            await view.async_stop_source()
            raise
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "A system's local readings could not be shown; retrying",
                error=err,
            )
            if view is not None:
                # Never writes and never listens any more.
                view.faults.discard()
                with suppress(Exception):
                    await view.async_stop_source()
            retry = self._target_retry
            if not self._closed and (retry is None or retry.done()):
                # One pending retry at most, however many builds fail.
                self._target_retry = self._task(self._retry_target_views())
        finally:
            self._target_building.discard(target_id)
        if (
            not self._closed
            and target_id not in self._target_views
            and self._target_generations.get(target_id) != generation
            and (gateway := self.target_view_gateways().get(target_id)) is not None
        ):
            self._start_target_view(target_id, gateway)  # changed meanwhile

    async def _retry_target_views(self) -> None:
        """A failed build is tried again after a pause (or the next change).

        The current configuration decides: an invalid one is rejected, a
        changed one is applied, never the snapshot from before the pause.
        """
        await self._sleep(TARGET_RETRY_SECONDS)
        self._target_retry = None
        if self._closed:
            return
        try:
            current = self.management.current()
        except ConfigurationError:
            self._reject_configuration()
            return
        # Also with an unchanged snapshot: after a rejected configuration that
        # became valid again, this restarts the connections as well.
        self.synchronize(current)

    def _cancel_target_retry(self) -> None:
        retry, self._target_retry = self._target_retry, None
        if retry is not None and not retry.done():
            retry.cancel()

    def _end_target_view(self, target_id: str, *, move: bool = True) -> None:
        """The target is no longer shown alone: the cloud access was added
        again (the view continues as that binding's retained view until the
        cloud publishes), or the local access is gone."""
        view = self._target_views.pop(target_id)
        self._next_target_generation(target_id)
        options = section(self.snapshot.to_options(), "bindings")
        # The cloud binding that serves the target, or one of a switched-off
        # access; never a resting one (it never starts or publishes).
        binding_id = self.plant_access(target_id).active_cloud or next(
            (
                key
                for key, _, heating in self._cloud_bindings(target_id)
                if heating and options[key]["enabled"]
            ),
            None,
        )
        check = getattr(view, "retain_for_local", None)
        if (
            move
            and binding_id is not None
            and binding_id not in self._retained
            and check is not None
            and check()
        ):
            binding = self.snapshot.bindings[binding_id]
            # Like a dormant view: the new source takes its fault baseline
            # over and releases it with its first publication.
            self._retained[binding_id] = (
                view,
                SourceContext(
                    self, self._generations.peek(binding.connection_id, binding_id)
                ),
            )
            return
        release = getattr(view, "async_release_retention", None)
        if release is not None and not self._closed:
            task = self._task(release())
            key = _TARGET_KEY + target_id
            self._releasing[key] = task

            def done(finished: asyncio.Task[None]) -> None:
                if self._releasing.get(key) is finished:
                    del self._releasing[key]

            task.add_done_callback(done)

    def _synchronize_sources(self, run: _ConnectionRun) -> None:
        assert run.driver is not None
        bindings = self._bindings(run.identifier)
        for key, source in tuple(run.sources.items()):
            if (
                key not in bindings
                or not self._generations.accepts(source.generation)
                # Another mode: the source starts anew in its new mode.
                or source.mode is not bindings[key][1]
            ):
                self._source_starts.note(key, StartReason.CONFIGURATION)
                if source.task is not None and not source.task.cancelling():
                    source.task.cancel()
                run.sources.pop(key)
                if key not in self._handing:
                    self._release(key)
                self._data.pop(key, None)
                self._local_states.pop(key, None)
                self._source_phases.pop(key, None)
        for key, (binding, mode) in bindings.items():
            if key not in run.sources:
                source = _SourceRun(
                    self._generations.capture(run.identifier, key), mode
                )
                run.sources[key] = source
                self._source_phases[key] = ConnectionPhase.CONNECTING
                source.task = self._task(self._run_source(run, key, binding, source))

    def _stop_connection(self, key: str, *, retain: bool = False) -> None:
        run = self._runs.pop(key, None)
        if run is not None:
            # Stopped from outside its own loop: by the configuration.
            self._connection_starts.note(key, StartReason.CONFIGURATION)
            if run.task is not None and not run.task.cancelling():
                run.task.cancel()
            for binding_id, source in run.sources.items():
                self._source_starts.note(binding_id, StartReason.CONFIGURATION)
                if source.task is not None and not source.task.cancelling():
                    source.task.cancel()
                if source.task is not None and not source.task.done():
                    self._track_stopping(binding_id, source.task)
                if retain:
                    self._retain(binding_id, self._contexts.get(binding_id))
                self._data.pop(binding_id, None)
                self._local_states.pop(binding_id, None)
                self._source_phases.pop(binding_id, None)

    def _rebuild_read_plan(self, binding_id: str) -> None:
        """A cloud binding whose plant gained or lost its local access: an
        access with a read plan (the Open Web API) computes it anew."""
        binding = self.snapshot.bindings.get(binding_id)
        run = None if binding is None else self._runs.get(binding.connection_id)
        rebuild = getattr(getattr(run, "driver", None), "rebuild_read_plan", None)
        if callable(rebuild):
            rebuild(binding_id, LOCAL_READINGS_CHANGED)

    def _track_stopping(self, binding_id: str, task: asyncio.Task[None]) -> None:
        self._stopping[binding_id] = task

        def done(finished: asyncio.Task[None]) -> None:
            if self._stopping.get(binding_id) is finished:
                del self._stopping[binding_id]

        task.add_done_callback(done)

    def _active(self, run: _ConnectionRun) -> bool:
        return (
            not self._closed
            and self._runs.get(run.identifier) is run
            and self.accepts(run.generation)
        )

    def _reject_configuration(self) -> None:
        """Invalid ownership cannot continue with the last valid target routing."""
        for key in tuple(self._runs):
            self._stop_connection(key)
        for key in tuple(self._retained):
            self._release(key)
        self._cancel_target_retry()
        for target_id in tuple(self._target_views):
            self._end_target_view(target_id, move=False)
        for target_id in tuple(self._target_building):
            self._next_target_generation(target_id)  # the build is dropped
        self._data.clear()
        self._local_states.clear()
        self._contexts.clear()
        self._connection_phases = {
            key: ConnectionPhase.UNAVAILABLE for key in self.snapshot.connections
        }
        self._notify()

    @staticmethod
    def _failure(error: Exception) -> SourceFailure:
        if isinstance(error, SourceFailure):
            return error
        if isinstance(error, AuthenticationError):
            return SourceFailure(ConnectionPhase.AUTH_REQUIRED)
        if isinstance(error, RateLimited):
            return SourceFailure(retry_after=error.retry_after or 300)
        return SourceFailure()

    async def _close_driver(self, driver: ConnectionDriver | SourceDriver) -> None:
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await driver.close()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.ERROR,
                "A connection resource could not be closed",
                error=err,
            )

    async def _connect(self, run: _ConnectionRun) -> None:
        # A replacement waits for its own predecessor, never for another access.
        async with self._connection_locks.setdefault(run.identifier, asyncio.Lock()):
            await self._connection_loop(run)

    def _failed(
        self,
        series: FailureSeries,
        error: Exception,
        failure: SourceFailure,
        *,
        subject: str,
        stage: str,
    ) -> float:
        """B04/B08: count and log a failed attempt; return the next pause.

        The first unexpected failure of a series is a warning with the error
        class only, its traceback and all further failures are debug messages.
        """
        delay = series.failed(error, failure, stage)
        retry = (
            f"the next attempt follows in {delay:.0f} seconds"
            if failure.phase is ConnectionPhase.UNAVAILABLE
            else "no automatic attempt follows"
        )
        expected = isinstance(error, _EXPECTED_FAILURES)
        if expected or series.warned:
            _LOGGER.debug(
                "A %s failed while %s (%s, %s); %s",
                subject,
                stage,
                type(error).__name__,
                failure.phase.value,
                retry,
                exc_info=None if expected else error,
            )
            return delay
        series.warned = True
        _LOGGER.warning(
            "A %s failed while %s (%s, %s); %s. Further failures in a row are "
            "logged at debug level",
            subject,
            stage,
            type(error).__name__,
            failure.phase.value,
            retry,
        )
        _LOGGER.debug("Details of the %s failure", subject, exc_info=error)
        return delay

    @staticmethod
    def _started_again(series: FailureSeries | None, subject: str) -> None:
        """B04/B08: a successful start ends a series of failed attempts."""
        if series is None:
            return
        warned, series.warned = series.warned, False
        if (ended := series.succeeded()) and warned:
            _LOGGER.info("A %s works again after %d failed attempts", subject, ended)
        elif ended:
            _LOGGER.debug("A %s works again after %d failed attempts", subject, ended)

    def source_failures(self, binding_id: str) -> dict[str, object]:
        """Failed attempts of a source, for diagnostics."""
        return self._source_failures.get(binding_id, FailureSeries()).diagnostics()

    def connection_failures(self, connection_id: str) -> dict[str, object]:
        """Failed attempts of a connection, for diagnostics."""
        series = self._connection_failures.get(connection_id, FailureSeries())
        return series.diagnostics()

    def source_starts(self, binding_id: str) -> dict[str, object]:
        """Recent starts of a source and why, for diagnostics."""
        return self._source_starts.diagnostics(binding_id)

    def connection_starts(self, connection_id: str) -> dict[str, object]:
        """Recent starts of an access and why, for diagnostics."""
        return self._connection_starts.diagnostics(connection_id)

    async def _connection_loop(self, run: _ConnectionRun) -> None:
        subject = _CONNECTION_KINDS.get(run.record.kind, "unsupported") + " access"
        failed: Exception | None = None
        while self._active(run):
            driver: ConnectionDriver | None = None
            delay = RETRY_BASE_SECONDS
            series = self._connection_failures.setdefault(
                run.identifier, FailureSeries()
            )
            series.started = False
            if failed is None:
                self._connection_starts.started(run.identifier)
            else:
                self._connection_starts.started(
                    run.identifier, StartReason.FAILURE, failure=type(failed).__name__
                )
            try:
                driver = self._factories[run.record.kind](run.identifier, run.record)
                run.driver = driver
                await driver.connect()
                if not self._active(run):
                    return
                run.connected = True
                self._started_again(series, subject)
                self._connection_phases[run.identifier] = ConnectionPhase.READY
                self._synchronize_sources(run)
                self._notify()
                await asyncio.Future[None]()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if not self._active(run):
                    return
                failed = error
                failure = self._failure(error)
                delay = self._failed(
                    series,
                    error,
                    failure,
                    subject=subject,
                    stage="running" if series.started else "connecting",
                )
                self._connection_phases[run.identifier] = failure.phase
                self._notify()
                if failure.phase in (
                    ConnectionPhase.AUTH_REQUIRED,
                    ConnectionPhase.UNSUPPORTED,
                ):
                    return
            finally:
                run.connected = False
                tasks = [
                    source.task
                    for source in run.sources.values()
                    if source.task is not None
                ]
                for task in tasks:
                    if not task.cancelling():
                        task.cancel()
                for key in run.sources:
                    self._source_starts.note(key, StartReason.ACCESS)
                if tasks:
                    await asyncio.wait(tasks, timeout=CLOSE_TIMEOUT)
                run.sources.clear()
                if driver is not None:
                    await asyncio.shield(self._task(self._close_driver(driver)))
            await self._sleep(delay)

    async def _run_source(
        self,
        run: _ConnectionRun,
        binding_id: str,
        binding: StoredBinding,
        source: _SourceRun,
    ) -> None:
        async with self._source_locks.setdefault(binding_id, asyncio.Lock()):
            await self._source_loop(run, binding_id, binding, source)

    async def _source_loop(
        self,
        run: _ConnectionRun,
        binding_id: str,
        binding: StoredBinding,
        source: _SourceRun,
    ) -> None:
        restart: tuple[StartReason, str | None] | None = None
        while (
            self._active(run)
            and self.accepts(source.generation)
            and self.connection_phase(run.identifier) is ConnectionPhase.READY
        ):
            context = SourceContext(self, source.generation, source.mode)
            self._contexts[binding_id] = context
            driver: SourceDriver | None = None
            delay = RETRY_BASE_SECONDS
            series = self._source_failures.setdefault(binding_id, FailureSeries())
            series.started = False
            if restart is None:
                self._source_starts.started(binding_id)
            else:
                self._source_starts.started(binding_id, restart[0], failure=restart[1])
            ended = False
            try:
                assert run.driver is not None
                driver = run.driver.source(binding_id, binding)
                source.driver = driver
                await driver.run(context)
                if context.current:
                    ended = True
                    raise SourceFailure()
                return
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if not self._active(run) or not context.current:
                    return
                restart = (
                    (StartReason.ENDED, None)
                    if ended
                    else (StartReason.FAILURE, type(error).__name__)
                )
                failure = self._failure(error)
                delay = self._failed(
                    series,
                    error,
                    failure,
                    subject=_source_subject(binding.adapter),
                    stage="running" if series.started else "starting",
                )
                if binding.adapter != LOCAL_KIND:
                    # INV-28 (AK-07), RV-ON-2 W-1: the view handed to this
                    # binding ends its hand-over at once, wherever the runtime
                    # keeps it (``view_holder``); one the stop below replaced
                    # was released with it.
                    handed = self._retained.get(binding_id)
                    self._retain(binding_id, context)
                    if handed is not None:
                        self.end_hand_over(binding_id, handed[0])
                self._data.pop(binding_id, None)
                if binding.adapter == LOCAL_KIND and binding_id in self._local_states:
                    self._local_states[binding_id] = replace(
                        self._local_states[binding_id],
                        condition=LocalCondition.AUTH_REQUIRED
                        if failure.phase is ConnectionPhase.AUTH_REQUIRED
                        else LocalCondition.UNAVAILABLE,
                        identity_confirmed=False,
                    )
                self._source_phases[binding_id] = failure.phase
                if failure.phase is ConnectionPhase.AUTH_REQUIRED:
                    self._connection_phases[run.identifier] = failure.phase
                    for key, sibling in run.sources.items():
                        self._retain(key, self._contexts.get(key))
                        self._data.pop(key, None)
                        self._source_phases[key] = failure.phase
                        if (
                            sibling is not source
                            and sibling.task is not None
                            and not sibling.task.cancelling()
                        ):
                            sibling.task.cancel()
                    self._notify()
                    if run.task is not None and not run.task.cancelling():
                        run.task.cancel()
                    return
                self._notify()
                if failure.phase is ConnectionPhase.UNSUPPORTED:
                    return
            finally:
                if self._contexts.get(binding_id) is context:
                    self._contexts.pop(binding_id)
                if driver is not None:
                    await asyncio.shield(self._task(self._close_driver(driver)))
            await self._sleep(delay)

    def accepts(self, generation: RequestGeneration) -> bool:
        """Observe external HA changes before accepting a result from an await."""
        if self._closed:
            return False
        try:
            current = self.management.current()
        except ConfigurationError:
            self._reject_configuration()
            return False
        if current is not self.snapshot and current != self.snapshot:
            self.synchronize(current)
        return self._generations.accepts(generation)

    def current_source_configuration(self, context: SourceContext) -> bool:
        generation = context.generation
        return self._contexts.get(
            generation.binding_id or ""
        ) is context and self.accepts(generation)

    @callback
    def publish_local(self, context: SourceContext, state: LocalSourceState) -> bool:
        binding_id = context.generation.binding_id
        if binding_id is None or not context.configuration_current:
            return False
        binding = self.snapshot.bindings.get(binding_id)
        if (
            binding is None
            or binding.adapter != LOCAL_KIND
            or state.context != context.identity_context(GatewayNamespace.K40_LOCAL)
            or (
                state.condition is LocalCondition.READY
                and self.connection_phase(context.generation.connection_id)
                is not ConnectionPhase.READY
            )
        ):
            return False
        previous = self._local_states.get(binding_id)
        self._local_states[binding_id] = state
        phase = {
            LocalCondition.INITIALIZING: ConnectionPhase.CONNECTING,
            LocalCondition.READY: ConnectionPhase.READY,
            LocalCondition.PAUSED: ConnectionPhase.UNAVAILABLE,
            LocalCondition.UNAVAILABLE: ConnectionPhase.UNAVAILABLE,
            LocalCondition.AUTH_REQUIRED: ConnectionPhase.AUTH_REQUIRED,
            LocalCondition.CERTIFICATE_CHANGED: ConnectionPhase.AUTH_REQUIRED,
        }[state.condition]
        # C68: only new readings when neither the phase, the condition nor
        # whether the binding's data is published changes.
        values_only = (
            previous is not None
            and previous.condition is state.condition
            and self._source_phases.get(binding_id) is phase
            and (binding_id in self._data) is (phase is ConnectionPhase.READY)
        )
        self._source_phases[binding_id] = phase
        # A non-ready snapshot is available to recovery/diagnostics only.
        # It does not become ordinary fresh source data.
        if phase is ConnectionPhase.READY:
            self._data[binding_id] = state
            self._started_again(
                self._source_failures.get(binding_id), _source_subject(LOCAL_KIND)
            )
        else:
            self._data.pop(binding_id, None)
        self._notify(RuntimeChange.LOCAL_VALUES if values_only else RuntimeChange.STATE)
        return True

    def local_state(self, binding_id: str) -> LocalSourceState | None:
        context = self._contexts.get(binding_id)
        if context is None or not context.configuration_current:
            return None
        state = self._local_states.get(binding_id)
        if state is None or state.context != context.identity_context(
            GatewayNamespace.K40_LOCAL
        ):
            return None
        return state

    def current_source(self, context: SourceContext) -> bool:
        generation = context.generation
        return (
            self._contexts.get(generation.binding_id or "") is context
            and self.accepts(generation)
            and self.connection_phase(generation.connection_id) is ConnectionPhase.READY
        )

    def capture_connection(self, connection_id: str) -> RequestGeneration:
        return self._generations.capture(connection_id)

    def current_connection(self, generation: RequestGeneration) -> bool:
        return self.accepts(generation) and self.connection_phase(
            generation.connection_id
        ) in (ConnectionPhase.CONNECTING, ConnectionPhase.READY)

    @callback
    def publish(self, context: SourceContext, data: object) -> bool:
        generation = context.generation
        binding_id = generation.binding_id
        if binding_id is None or not context.current:
            return False
        retained = self._retained.get(binding_id)
        if retained is not None and retained[0] is not data:
            if (
                getattr(retained[0], "reads_gateway_tree", False) is True
                and getattr(data, "last_update_success", True) is not True
            ):
                # X152 (P83): the view of an iCom system kept for its cloud
                # switched on again reads on until the cloud delivers values;
                # a start from the stored inventory (the cloud fails for now)
                # delivers none. P86: the running attempt says that the cloud
                # does not answer, so the access shows "not reachable", not
                # "starting"; the view keeps the entities' local values.
                if self._source_phases.get(binding_id) is not (
                    ConnectionPhase.UNAVAILABLE
                ):
                    self._source_phases[binding_id] = ConnectionPhase.UNAVAILABLE
                    self._notify()
                return False
            self._release(binding_id)
        self._data[binding_id] = data
        self._source_phases[binding_id] = ConnectionPhase.READY
        binding = self.snapshot.bindings.get(binding_id)
        self._started_again(
            self._source_failures.get(binding_id),
            _source_subject(binding.adapter if binding else ""),
        )
        self._notify()
        return True

    def source_data(self, binding_id: str) -> object | None:
        binding = self.snapshot.bindings.get(binding_id)
        if (
            binding is None
            or self._source_phases.get(binding_id) is not ConnectionPhase.READY
        ):
            return None
        run = self._runs.get(binding.connection_id)
        source = run.sources.get(binding_id) if run else None
        context = self._contexts.get(binding_id)
        if source is None or context is None or not context.current:
            return None
        return self._data.get(binding_id)

    # ------------------------------------------------- P40: local-backed data

    def _retain(self, binding_id: str, context: SourceContext | None) -> None:
        """Keep a stopping cloud source's data if local readings can show it."""
        data = self._data.get(binding_id)
        check = getattr(data, "retain_for_local", None)
        if data is None or context is None or check is None or not check():
            return
        previous = self._retained.get(binding_id)
        if previous is not None and previous[0] is not data:
            self._release(binding_id)
        self._retained[binding_id] = (data, context)

    def retain_startup(self, context: SourceContext, data: object) -> bool:
        """A source that cannot sign in starts local-backed from its inventory.

        Also called while the failed source closes (siblings of a shared
        sign-in), so only the configuration generation must still be valid.
        An existing retained view is kept.
        """
        binding_id = context.generation.binding_id
        check = getattr(data, "retain_for_local", None)
        if (
            binding_id is None
            or self._closed
            or binding_id in self._retained
            or binding_id not in self.snapshot.bindings
            or not self._generations.accepts(context.generation)
            or check is None
            or not check()
        ):
            return False
        self._retained[binding_id] = (data, context)
        self._notify()
        return True

    def view_changed(self) -> None:
        """A kept view changed on its own (A1): listeners look again."""
        if not self._closed:
            self._notify()

    def _hold_without_cloud(self, connection_id: str) -> None:
        """A1: views kept for local readings of a switched-off access.

        A running source stopped by switching the access off (or one already
        kept after a sign-in failure or an outage) continues without a cloud,
        like a dormant view: its local error list decides the faults.
        """
        for binding_id, (data, _) in tuple(self._retained.items()):
            binding = self.snapshot.bindings.get(binding_id)
            hold = getattr(data, "hold_without_cloud", None)
            if (
                binding is None
                or binding.connection_id != connection_id
                # X152: read in full instead; this view ends.
                or self.switched_off_tree(binding.target_id)
            ):
                continue
            if hold is not None:
                try:
                    hold()
                except Exception as err:
                    log_failure(
                        _LOGGER,
                        logging.ERROR,
                        "A view could not continue without the cloud",
                        error=err,
                    )

    # ------------------------------------------- P49: switched off at start

    def _start_dormant(self, connection_id: str, connection: StoredConnection) -> None:
        """A switched-off access shows local-backed data also after a restart.

        Without a running source there is nothing to keep, so the factory builds
        a never-polling view from the stored inventory (P49). Bindings that
        already have a view, or whose build is running, are skipped, and so
        are resting bindings (``PlantAccess.dormant``, never shown).

        "Dormant" here is the view of a switched-off access (P49); a binding
        that rests in ``PlantAccess.dormant`` (Plan 3.4) is another thing.
        """
        factory = self._factories.get(connection.kind)
        build = getattr(factory, "dormant_view", None)
        if build is None:
            return
        options = section(self._options(), "bindings")
        resting = resting_bindings(self.plant_accesses())
        for binding_id, binding in self.snapshot.bindings.items():
            if (
                binding.connection_id != connection_id
                or not options[binding_id]["enabled"]
                or binding_id in resting
                or binding_id in self._retained
                or binding_id in self._dormant
                # X152: the system is read in full through its iCom access.
                or self.switched_off_tree(binding.target_id)
                # Plan 3.14: another cloud binding serves the plant; one view
                # decides per plant.
                or self.plant_access(binding.target_id).active_cloud
                not in (None, binding_id)
            ):
                continue
            context = SourceContext(
                self, self._generations.peek(connection_id, binding_id)
            )
            self._dormant.add(binding_id)
            self._build(self._build_dormant(build, binding_id, binding, context))

    async def _build_dormant(
        self,
        build: Callable[..., Awaitable[None]],
        binding_id: str,
        binding: StoredBinding,
        context: SourceContext,
        *,
        local_plant: bool = False,
    ) -> None:
        try:
            releasing = [
                task
                for task in (
                    self._releasing.get(binding_id),
                    # X152: the full view of the system (its local access off).
                    self._releasing.get(_TARGET_KEY + binding.target_id),
                )
                if task is not None
            ]
            if releasing:
                # The released view saves its fault baseline first (P49b).
                await asyncio.wait(releasing, timeout=CLOSE_TIMEOUT)
            await build(binding_id, binding, context)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            # C64: like a target view, a warning and a retry after a pause.
            if binding_id in self._dormant_warned:
                _LOGGER.debug(
                    "A view without the cloud could not be built again (%s)",
                    type(error).__name__,
                    exc_info=error,
                )
            else:
                self._dormant_warned.add(binding_id)
                _LOGGER.warning(
                    "A system's local readings could not be shown without the "
                    "cloud (%s); retrying in %.0f seconds. Further failures are "
                    "logged at debug level",
                    type(error).__name__,
                    TARGET_RETRY_SECONDS,
                )
                _LOGGER.debug("View build without the cloud failed", exc_info=error)
            self._retry_dormant(build, binding_id, binding, context, local_plant)
        else:
            self._dormant_warned.discard(binding_id)
        finally:
            self._dormant.discard(binding_id)
        generation = context.generation
        connection = self.snapshot.connections.get(generation.connection_id)
        if (
            not self._closed
            and connection is not None
            and binding_id not in self._retained
            and binding_id in self.snapshot.bindings
            and self.connection_phase(generation.connection_id)
            is ConnectionPhase.DISABLED
            and generation
            != self._generations.peek(generation.connection_id, binding_id)
        ):
            # Changed while building (for example switched on and off again).
            self._start_dormant(generation.connection_id, connection)

    def retain_dormant(self, context: SourceContext, data: object) -> bool:
        """Keep a dormant view of a switched-off access (P49)."""
        if not self._dormant_acceptable(context, data):
            return False
        binding_id = context.generation.binding_id
        assert binding_id is not None
        self._retained[binding_id] = (data, context)
        self._notify()
        return True

    def retain_local_plant(self, context: SourceContext, data: object) -> bool:
        """Keep the local plant view of a switched-off access (P49b).

        The same checks as a dormant view; it never replaces a retained view
        (a dormant view is replaced only by ``expire_dormant``, which releases
        it first), so two views of a binding never both create entities.
        """
        if getattr(data, "read_only_view", False) is not True:
            return False
        return self.retain_dormant(context, data)

    def expire_dormant(self, binding_id: str, data: object) -> bool:
        """End a retained dormant view and build the binding's view again.

        For example once its inventory passed its age limit (P49b): the new
        build waits until the old view saved its fault baseline. A view handed
        to another binding of the plant counts for that binding.
        """
        binding_id = self.view_holder(binding_id, data) or binding_id
        binding = self.snapshot.bindings.get(binding_id)
        connection = (
            self.snapshot.connections.get(binding.connection_id)
            if binding is not None
            else None
        )
        if (
            self._closed
            or binding is None
            or connection is None
            or not self.is_retained(binding_id, data)
        ):
            return False
        phase = self.connection_phase(binding.connection_id)
        if phase is ConnectionPhase.DISABLED:
            self._release(binding_id)
            self._notify()
            self._start_dormant(binding.connection_id, connection)
            return True
        # 2A: a cloud that is not available (sign-in required, outage): the
        # local plant view replaces the expired view until the cloud answers.
        build = getattr(self._factories.get(connection.kind), "local_plant_view", None)
        # The source's phase: a failed source of a ready connection counts.
        if build is None or self.source_phase(binding_id) not in (
            ConnectionPhase.AUTH_REQUIRED,
            ConnectionPhase.UNAVAILABLE,
        ):
            return False
        context = self._retained[binding_id][1]
        self._release(binding_id)
        self._notify()
        self._dormant.add(binding_id)
        self._build(
            self._build_dormant(build, binding_id, binding, context, local_plant=True)
        )
        return True

    def _retry_dormant(
        self,
        build: Callable[..., Awaitable[None]],
        binding_id: str,
        binding: StoredBinding,
        context: SourceContext,
        local_plant: bool,
    ) -> None:
        """C64: one pending retry per binding after a failed build."""
        pending = self._dormant_retries.get(binding_id)
        if self._closed or (pending is not None and not pending.done()):
            return
        task = self._build(
            self._retry_dormant_after(build, binding_id, binding, context, local_plant)
        )
        self._dormant_retries[binding_id] = task

        def done(finished: asyncio.Task[None]) -> None:
            if self._dormant_retries.get(binding_id) is finished:
                del self._dormant_retries[binding_id]

        task.add_done_callback(done)

    async def _retry_dormant_after(
        self,
        build: Callable[..., Awaitable[None]],
        binding_id: str,
        binding: StoredBinding,
        context: SourceContext,
        local_plant: bool,
    ) -> None:
        """Build the view again after a pause, if it is still wanted.

        The current state decides, never the one before the pause: a
        switched-off access builds its dormant view anew (as after every
        change); a cloud still not available (2A) builds its local plant view
        again with the same provenance while that is still current.
        """
        await self._sleep(TARGET_RETRY_SECONDS)
        generation = context.generation
        connection = self.snapshot.connections.get(generation.connection_id)
        if (
            self._closed
            or connection is None
            or self.snapshot.bindings.get(binding_id) != binding
            or binding_id in self._retained
            or binding_id in self._dormant
        ):
            return
        if self.connection_phase(generation.connection_id) is ConnectionPhase.DISABLED:
            self._start_dormant(generation.connection_id, connection)
        elif (
            local_plant
            and self._generations.accepts(generation)
            and self.source_phase(binding_id)
            in (ConnectionPhase.AUTH_REQUIRED, ConnectionPhase.UNAVAILABLE)
        ):
            self._dormant.add(binding_id)
            self._build(
                self._build_dormant(
                    build, binding_id, binding, context, local_plant=True
                )
            )

    def _dormant_acceptable(self, context: SourceContext, data: object) -> bool:
        generation = context.generation
        binding_id = generation.binding_id
        binding = self.snapshot.bindings.get(binding_id or "")
        options = self._options()
        check = getattr(data, "retain_for_local", None)
        return not (
            binding_id is None
            or binding is None
            or self._closed
            or binding_id in self._retained
            or binding.connection_id != generation.connection_id
            or generation.connection_id not in self.snapshot.connections
            # X152: the system is read in full through its iCom access.
            or self.switched_off_tree(binding.target_id)
            # Not after an invalid configuration was rejected.
            or self.connection_phase(generation.connection_id)
            is not ConnectionPhase.DISABLED
            or section(options, "connections")[generation.connection_id]["enabled"]
            or not section(options, "bindings")[binding_id]["enabled"]
            or generation
            != self._generations.peek(generation.connection_id, binding_id)
            or check is None
            or not check()
        )

    async def async_settle_faults(
        self, binding_id: str, owner: object | None = None
    ) -> object | None:
        """Before a new source of a binding loads its fault baseline (P49b).

        A view still being released saves its baseline first; a retained
        view that keeps a baseline of its own (the local plant view) hands it
        over now, while it keeps showing local readings until the new source
        publishes. Without either, nothing happens. Returns the view that
        handed its baseline over: if the new source never publishes, it
        gives the baseline back (``async_resume_faults``).
        """
        if (releasing := self._releasing.get(binding_id)) is not None:
            await asyncio.wait((releasing,), timeout=CLOSE_TIMEOUT)
        item = self._retained.get(binding_id)
        hand_over = getattr(item[0], "async_hand_over_faults", None) if item else None
        if hand_over is None:
            return None
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await hand_over(owner)
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.ERROR,
                "A fault baseline could not be handed over",
                error=err,
            )
        assert item is not None
        return item[0]

    def retained_data(self, binding_id: str) -> object | None:
        """The retained view of a binding, if any (P49b)."""
        item = self._retained.get(binding_id)
        return item[0] if item is not None else None

    def is_retained(self, binding_id: str, data: object) -> bool:
        item = self._retained.get(binding_id)
        return item is not None and item[0] is data

    def view_holder(self, binding_id: str, data: object) -> str | None:
        """The binding the runtime keeps the view ``data`` of ``binding_id``
        for: that binding, or the binding of the same plant the view was
        handed to (Plan 3.14); None once it keeps it no more."""
        if self.is_retained(binding_id, data):
            return binding_id
        bindings = self.snapshot.bindings
        binding = bindings.get(binding_id)
        for key, item in self._retained.items():
            held = bindings.get(key)
            if (
                item[0] is data
                and held is not None
                # INV-28: the binding a cloud change removed handed its view
                # to the new cloud of its plant (the very same view).
                and (binding is None or held.target_id == binding.target_id)
            ):
                return key
        return None

    def end_hand_over(self, binding_id: str, data: object) -> None:
        """RV-ON-2 K-1: the view ``data`` handed over by ``binding_id`` holds
        no valid value any more or reached the limit of a hand-over before
        the next source of its plant published: it ends as when that source
        failed."""
        holder = self.view_holder(binding_id, data)
        if holder is not None:
            self._end_hand_over(holder)

    def _end_hand_over(self, binding_id: str) -> None:
        """INV-28 (AK-07): the next source of the plant failed before it
        published: the view handed to it ends its hand-over as a cloud that
        stopped now (kept for the local readings, P40, or released)."""
        item = self._retained.get(binding_id)
        end = getattr(item[0], "async_end_hand_over", None) if item else None
        if item is None or not callable(end):
            return
        data = item[0]

        async def ended() -> None:
            kept = await end()
            if not kept and self.retained_data(binding_id) is data:
                self._release(binding_id)
            self._notify()

        self._task(ended())

    def holds_view(self, binding_id: str, data: object) -> bool:
        """Whether the runtime still keeps the view of ``binding_id`` for
        its plant (also after it was handed to another binding)."""
        return self.view_holder(binding_id, data) is not None

    def _release(self, binding_id: str) -> None:
        item = self._retained.pop(binding_id, None)
        release = getattr(item[0], "async_release_retention", None) if item else None
        if release is not None and not self._closed:
            task = self._task(release())
            self._releasing[binding_id] = task

            def done(finished: asyncio.Task[None]) -> None:
                if self._releasing.get(binding_id) is finished:
                    del self._releasing[binding_id]

            task.add_done_callback(done)

    def display_data(self, binding_id: str) -> object | None:
        """Current source data, else retained data that local readings back."""
        data = self.source_data(binding_id)
        if data is not None:
            return data
        item = self._retained.get(binding_id)
        if item is None or binding_id not in self.snapshot.bindings:
            return None
        check = getattr(item[0], "retain_for_local", None)
        return item[0] if check is not None and check() else None

    def display_context(self, binding_id: str) -> SourceContext | None:
        if self.source_data(binding_id) is not None:
            return self.source_context(binding_id)
        item = self._retained.get(binding_id)
        return item[1] if item is not None and self.display_data(binding_id) else None

    def source_context(self, binding_id: str) -> SourceContext | None:
        """Return provenance only for the currently published source."""
        if self.source_data(binding_id) is None:
            return None
        return self._contexts.get(binding_id)

    def source_driver(self, binding_id: str) -> SourceDriver | None:
        """The running driver of a configured source, for owner-internal hints."""
        binding = self.snapshot.bindings.get(binding_id)
        run = self._runs.get(binding.connection_id) if binding is not None else None
        source = run.sources.get(binding_id) if run is not None else None
        context = self._contexts.get(binding_id)
        if source is None or context is None or not context.configuration_current:
            return None
        return source.driver

    def connection_driver(self, connection_id: str) -> ConnectionDriver | None:
        """Expose only an active owned driver for read-only diagnostics."""
        run = self._runs.get(connection_id)
        return run.driver if run is not None and self._active(run) else None

    @callback
    def restart_source(
        self, context: SourceContext, *, keep_view: bool = False
    ) -> None:
        """Rediscover one currently published source after explicit repair.

        ``keep_view`` (RV-OA-5a-N4 K-4, a new read plan of the same plant):
        the view of the stopping source stays shown with its local readings
        until the new source publishes (P40), so the new start leaves no
        entity unavailable for a moment."""
        key = context.generation.binding_id
        if key is None or self.source_context(key) is not context:
            raise ConfigurationError("binding_unavailable")
        run = self._runs[context.generation.connection_id]
        self._source_starts.note(key, StartReason.REQUESTED)
        self._generations.invalidate_binding(key)
        if keep_view:
            self._retain(key, context)
        self._data.pop(key, None)
        # The view kept for the new source is not released by the stop.
        handing = self._handing
        self._handing = handing | ({key} & self._retained.keys())
        try:
            self._synchronize_sources(run)
        finally:
            self._handing = handing
        self._notify()

    @property
    def pending_reauthentication(self) -> tuple[str, ...]:
        return tuple(
            key
            for key in self.snapshot.connections
            if self._connection_phases.get(key) is ConnectionPhase.AUTH_REQUIRED
        )

    # ------------------------------------- B-076: the order of new sign-ins

    @callback
    def next_reauthentication(self, *, in_progress: bool) -> str | None:
        """The access whose reauthentication starts now, or None.

        Only accesses of a kind Home Assistant renews (``reauthenticates``)
        count; ``in_progress``: a reauthentication or reconfiguration dialog
        of the entry is open. With waiting accesses of one kind it is the
        first in stored order, as before. With accesses of two kinds waiting
        (an app account next to an Open Web API access): first the one that
        serves the active cloud of a heating plant (primary role), then one
        serving any plant, then stored order; one whose dialog ended without a
        new sign-in waits behind the others, so the waiting one starts next,
        and each access that waits gets a fixable note. Nothing is stored.
        """
        if self._closed:
            return None
        connections = self.snapshot.connections
        pending = [
            key
            for key in self.pending_reauthentication
            if reauthenticates(connections[key].kind)
        ]
        for key in tuple(self._reauth_declined):
            if key not in pending:
                del self._reauth_declined[key]
        mixed = len({connections[key].kind for key in pending}) > 1
        offered = self._reauth_offered
        if in_progress and offered is not None and offered == self._reauth_preferred:
            # The dialog the user chose is open; a later abort counts again.
            self._reauth_preferred = None
        if not in_progress and offered is not None:
            self._reauth_offered = None
            if mixed and offered in pending and offered != self._reauth_preferred:
                # The dialog ended without a new sign-in (it was aborted).
                self._reauth_declined.pop(offered, None)
                self._reauth_declined[offered] = None
        if mixed:
            pending.sort(key=self._reauthentication_rank)
        chosen = pending[0] if pending and not in_progress else None
        if chosen is not None:
            self._reauth_offered = chosen
        current = chosen or self._reauth_offered
        if current not in pending:
            # A dialog opened before two kinds waited: the first in stored order.
            current = min(pending, key=list(connections).index, default=None)
        self._sync_waiting_issues(
            [key for key in pending if key != current] if mixed else []
        )
        return chosen

    @callback
    def prefer_reauthentication(self, connection_id: str) -> bool:
        """B-076: the user chose to sign in to a waiting access now (its note);
        the access whose dialog is open waits behind it. False for an access
        that does not wait."""
        if connection_id not in self.pending_reauthentication:
            return False
        offered = self._reauth_offered
        if offered is not None and offered != connection_id:
            self._reauth_declined.pop(offered, None)
            self._reauth_declined[offered] = None
        self._reauth_declined.pop(connection_id, None)
        self._reauth_offered = self._reauth_preferred = connection_id
        return True

    def _end_waiting(self) -> None:
        """B-076: once accesses of two kinds no longer wait, the order and the
        notes of the waiting accesses end (one kind: stored order again)."""
        connections = self.snapshot.connections
        kinds = {
            connections[key].kind
            for key in self.pending_reauthentication
            if reauthenticates(connections[key].kind)
        }
        if len(kinds) < 2:
            self._reauth_declined.clear()
            self._reauth_offered = self._reauth_preferred = None
            self._sync_waiting_issues(())

    def _reauthentication_rank(self, key: str) -> tuple[int, int, int, int]:
        declined = list(self._reauth_declined)
        serving = 2
        for target_id, access in self.plant_accesses().items():
            for binding_id, binding, heating in self._cloud_bindings(target_id):
                if binding_id == access.active_cloud and binding.connection_id == key:
                    serving = min(serving, 0 if heating else 1)
        return (
            0 if key == self._reauth_preferred else 1,
            declined.index(key) + 1 if key in declined else 0,
            serving,
            list(self.snapshot.connections).index(key),
        )

    def _sync_waiting_issues(self, waiting: Iterable[str]) -> None:
        wanted = {
            repair_id(REAUTH_WAITING_PREFIX, self.entry, key): key for key in waiting
        }
        for issue_id in self._waiting_issues - wanted.keys():
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for issue_id, key in wanted.items():
            if issue_id not in self._waiting_issues:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=True,
                    is_persistent=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=REAUTH_WAITING_KEY,
                    translation_placeholders={"title": self.entry.title},
                    data=repair_data(self.entry, key),
                )
        self._waiting_issues = set(wanted)

    # ------------------------------------------- plan 4.2: binding states

    def binding_state(self, binding_id: str) -> BindingState:
        """The state of a binding at gateway errors; "ok" unless an access
        reported another one (``note_binding_state``)."""
        return self._binding_states.get(binding_id, "ok")

    @callback
    def note_binding_state(self, binding_id: str, state: BindingState) -> None:
        """An access reports the state of one of its bindings (plan 3.12);
        only that binding changes (INV-35). No access reports one today."""
        if state not in BINDING_STATES:
            raise ValueError(state)
        if binding_id not in self.snapshot.bindings or state == self.binding_state(
            binding_id
        ):
            return
        if state == "ok":
            del self._binding_states[binding_id]
        else:
            self._binding_states[binding_id] = state
        self._notify()

    def connection_phase(self, connection_id: str) -> ConnectionPhase:
        return self._connection_phases.get(connection_id, ConnectionPhase.STOPPED)

    def source_phase(self, binding_id: str) -> ConnectionPhase:
        binding = self.snapshot.bindings.get(binding_id)
        if binding is None:
            return ConnectionPhase.STOPPED
        connection = self.connection_phase(binding.connection_id)
        if connection is not ConnectionPhase.READY:
            return connection
        if not section(self._options(), "bindings")[binding_id]["enabled"]:
            return ConnectionPhase.DISABLED
        return self._source_phases.get(binding_id, ConnectionPhase.STOPPED)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_target_retry()  # never waits for its pause
        # Views still being built end with the runtime; a view a build already
        # kept is released below with the others.
        builds = tuple(self._builds)
        for task in builds:
            task.cancel()
        if builds:
            await asyncio.wait(builds, timeout=CLOSE_TIMEOUT)
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for key in tuple(self._runs):
            self._stop_connection(key)
        retained = [item[0] for item in self._retained.values()]
        retained.extend(self._target_views.values())
        self._retained.clear()
        self._target_views.clear()
        self._data.clear()
        self._local_states.clear()
        self._contexts.clear()
        self._source_phases.clear()
        self._binding_states.clear()
        self._sync_waiting_issues(())
        self._connection_phases = {
            key: ConnectionPhase.STOPPED for key in self.snapshot.connections
        }
        self._notify()
        for data in retained:
            release = getattr(data, "async_release_retention", None)
            if release is not None:
                try:
                    async with asyncio.timeout(CLOSE_TIMEOUT):
                        await release()
                except Exception as err:
                    log_failure(
                        _LOGGER,
                        logging.ERROR,
                        "A connection resource could not be closed",
                        error=err,
                    )
        if self._tasks:
            await asyncio.wait(tuple(self._tasks), timeout=2 * CLOSE_TIMEOUT)
